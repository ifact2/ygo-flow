# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
"""0.7.13 flow work files: sandboxed flow working memory shared by decision and review.

A flow file is a JSON file under data/flow_work/<sid>/ (persists across decisions,
turns and fresh LLM contexts).  The playing agent's tools: flow_write (replace /
append_steps / append_text), flow_read, flow_list, flow_compile, flow_dryrun,
flow_delete, flow_install.  The final answer submits a path (flow_file /
flow_path, legacy flow_from_work) instead of an inline flow document; the
controller reads + compiles that file itself.

Security: every path is relative to the session sandbox, .json/.md/.flow/.flow.txt
only, no absolute paths, no "..", no drive/colon, and the realpath must stay inside
the sandbox (symlink escape rejected).  `.flow`/`.flow.txt` files may use the
compact ygo-flow-text/3.0 syntax (ygo_flow/flow_text.py); load_doc/compile auto-
detect JSON vs text from the content.

Review lifecycle: data/flow_work/ is durable.  list_sessions()/list_all() expose
this duel's and historical sandboxes to the review stage; review can compile
(flow_compile.compile_flow_text), polish and persist a flow into the long-term
flow library (flow_library) and modify/delete saved entries there.
"""
import hashlib
import json
import os
import re
import time

from . import flow_text

MAX_FILE_BYTES = 256 * 1024
MAX_FILES = 200
MAX_SESSIONS = 100
MAX_READ_CHARS = 20000
EXTENSIONS = (".json", ".md", ".flow", ".flow.txt")


def _is_text_flow(rel):
    """True for the compact text-flow extensions (.flow / .flow.txt)."""
    return isinstance(rel, str) and (rel.endswith(".flow") or rel.endswith(".flow.txt"))


class FlowWorkError(Exception):
    pass


def safe_sid(sid):
    return re.sub(r"[^A-Za-z0-9_.-]", "_", str(sid or "unknown"))[:80] or "unknown"


def flow_work_base(data_dir):
    return os.path.join(data_dir, "flow_work")


def work_root(data_dir, sid):
    root = os.path.join(flow_work_base(data_dir), safe_sid(sid))
    os.makedirs(root, exist_ok=True)
    return root


def resolve_path(root, path):
    """Resolve a sandbox-relative path or raise FlowWorkError(invalid_path)."""
    if not isinstance(path, str) or not path.strip():
        raise FlowWorkError("path_required")
    p = path.strip().replace("\\", "/")
    if "\x00" in p or p.startswith("/") or ":" in p:
        raise FlowWorkError("invalid_path")
    parts = p.split("/")
    if any(x in ("", ".", "..") for x in parts):
        raise FlowWorkError("invalid_path")
    if not re.match(r"^[A-Za-z0-9_][A-Za-z0-9_./-]{0,100}$", p):
        raise FlowWorkError("invalid_path")
    if not p.endswith(EXTENSIONS):
        raise FlowWorkError("path_must_end_with_.json_.md_or_.flow")
    base = os.path.realpath(root)
    full = os.path.realpath(os.path.join(base, p))
    if not (full == base or full.startswith(base + os.sep)):
        raise FlowWorkError("invalid_path")
    return full, p


def _flow_id_from_name(full):
    """File-stem flow id for 3.0 bare text (no id declaration in the body)."""
    name = os.path.basename(str(full or ""))
    low = name.lower()
    for ext in (".flow.txt", ".flow"):
        if low.endswith(ext):
            name = name[:len(name) - len(ext)]
            break
    return name


def _flow_meta(full):
    try:
        if os.path.getsize(full) > MAX_FILE_BYTES:
            return {"valid_json": False, "error": "too_large"}
        with open(full, "r", encoding="utf-8") as f:
            text = f.read()
        fmt = "json"
        if flow_text.is_text_dsl(text):
            fmt = "text"
            try:
                doc = flow_text.parse_flow_text(text, flow_id=_flow_id_from_name(full))
            except flow_text.FlowTextError as exc:
                return {"valid_json": False, "error": "text_syntax:" + exc.code}
        else:
            doc = json.loads(text)
        if isinstance(doc, dict):
            out = {"valid_json": True, "flow_id": doc.get("id"),
                   "schema": doc.get("schema"), "deck": doc.get("deck")}
            if fmt == "text":
                out["format"] = flow_text.text_version_of(text)
            return out
        return {"valid_json": True}
    except Exception as exc:
        return {"valid_json": False, "error": type(exc).__name__}


def list_files(root, limit=MAX_FILES, include_meta=True):
    """List sandbox files (path/bytes/mtime + flow_id/deck for JSON)."""
    out = []
    base = os.path.realpath(root)
    if not os.path.isdir(base):
        return out
    for dirpath, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(dirpath, d))]
        for fn in files:
            full = os.path.join(dirpath, fn)
            if os.path.islink(full):
                continue
            rel = os.path.relpath(full, base).replace("\\", "/")
            if not rel.endswith(EXTENSIONS):
                continue
            try:
                item = {"path": rel, "bytes": os.path.getsize(full),
                        "mtime": int(os.path.getmtime(full))}
            except OSError:
                continue
            if include_meta and (rel.endswith(".json") or _is_text_flow(rel)):
                item.update(_flow_meta(full))
            out.append(item)
    out.sort(key=lambda x: x["path"])
    return out[:limit]


def list_sessions(data_dir, limit=MAX_SESSIONS):
    """List every persisted session sandbox, newest first (review inventory)."""
    base = flow_work_base(data_dir)
    out = []
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return out
    for name in names:
        root = os.path.join(base, name)
        if not os.path.isdir(root) or os.path.islink(root):
            continue
        files = list_files(root)
        if not files:
            continue
        newest = max(int(f.get("mtime") or 0) for f in files)
        out.append({"session": name, "files": files, "newest_mtime": newest})
    out.sort(key=lambda x: x["newest_mtime"], reverse=True)
    return out[:limit]


def list_all(data_dir, limit=MAX_SESSIONS):
    """Alias used by the review worker: all session sandboxes, newest first."""
    return list_sessions(data_dir, limit=limit)


def read_session_file(data_dir, sid, path):
    """Read a file from a (current or historical) session sandbox for review."""
    s = safe_sid(sid)
    root = os.path.join(flow_work_base(data_dir), s)
    if not os.path.isdir(root):
        return {"ok": False, "session": s, "path": str(path), "error": "session_not_found"}
    out = read_file(root, path)
    out["session"] = s
    return out


def _write_text(full, text):
    if len(text.encode("utf-8")) > MAX_FILE_BYTES:
        raise FlowWorkError("file_too_large")
    os.makedirs(os.path.dirname(full), exist_ok=True)
    tmp = full + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, full)


def _parse_doc_text(text, flow_id=None, resume=None, entry=None):
    """JSON or ygo-flow-text/3.0 source -> flow dict (FlowWorkError on failure).

    resume/entry follow the shared submission matrix (dynamic entry included);
    the default (both None) keeps the historical parse for templates/old resume.
    """
    try:
        prepared = flow_text.prepare_doc_from_source(
            text, flow_id=flow_id, resume=resume, entry=entry)
        doc = prepared.get("doc")
        # 2027-01-01 phase End / end: the compiler expands a bare end into
        # [phase End, end]; files loaded for submission/execution (integrating host
        # flow_file, flow_tool install, exp_script install) must see the same
        # canonical steps before validate_flow / derive_entry_choice run.
        if isinstance(doc, dict):
            try:
                from . import flow as flow_engine
                flow_engine.expand_end_sugar(doc)
            except Exception:
                pass
        return doc
    except flow_text.FlowTextError as exc:
        err = exc.as_error()
        raise FlowWorkError("invalid_flow_text: [%s] line %s col %s: %s"
                            % (err.get("code"), err.get("line"), err.get("column"),
                               str(err.get("message") or "")[:160]))
    except Exception as exc:
        raise FlowWorkError("invalid_json: " + str(exc)[:160])


MACRO_CACHE_SUFFIX = ".macro"
MACRO_CACHE_SCHEMA = "ygo-spsummon-macro-cache/1"


def _sha_text(text):
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()


def macro_entry_sig(resume=None, entry=None):
    """Cache key for dynamic-entry instantiations of the same template."""
    if resume in (None, False, "") and entry in (None, ""):
        return "plain"
    try:
        raw = json.dumps({"resume": resume, "entry": entry}, sort_keys=True,
                         ensure_ascii=False, default=str)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    except Exception:
        return "sig"


def _macro_cache_full(full):
    return str(full) + MACRO_CACHE_SUFFIX


def _read_macro_cache_at(full, rel, source_text, resume=None, entry=None):
    path = _macro_cache_full(full)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return None
    if not isinstance(data, dict) or data.get("schema") != MACRO_CACHE_SCHEMA:
        return None
    if data.get("source_rel") != rel or data.get("source_sha256") != _sha_text(source_text):
        return None
    ent = (data.get("entries") or {}).get(macro_entry_sig(resume, entry))
    if isinstance(ent, dict) and isinstance(ent.get("expanded_doc"), dict):
        return ent
    return None


def write_macro_cache(root, rel, source_text, expanded_doc, evidence, line_map=None,
                      resume=None, entry=None):
    """Persist the engine-verified expansion for this source revision (side file)."""
    full, rel = resolve_path(root, rel)
    src_sha = _sha_text(source_text)
    path = _macro_cache_full(full)
    data = {}
    try:
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
    except Exception:
        data = {}
    if (not isinstance(data, dict) or data.get("schema") != MACRO_CACHE_SCHEMA
            or data.get("source_rel") != rel or data.get("source_sha256") != src_sha):
        data = {"schema": MACRO_CACHE_SCHEMA, "source_rel": rel,
                "source_sha256": src_sha, "entries": {}}
    entries = data.get("entries") if isinstance(data.get("entries"), dict) else {}
    sig = macro_entry_sig(resume, entry)
    try:
        exp_sha = hashlib.sha256(json.dumps(expanded_doc, sort_keys=True).encode("utf-8")).hexdigest()
    except Exception:
        exp_sha = None
    entries[sig] = {"expanded_doc": expanded_doc, "expanded_sha256": exp_sha,
                    "macro_expansion": evidence,
                    "line_map": line_map if isinstance(line_map, dict) else None,
                    "source_sha256": src_sha, "entry_sig": sig}
    if len(entries) > 8:
        for k in list(entries.keys())[:-8]:
            entries.pop(k, None)
    data["entries"] = entries
    data["macro_expansion"] = evidence
    data["verified"] = bool(isinstance(evidence, dict) and evidence.get("verified"))
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        pass
    return path


def read_macro_cache(root, rel, source_text, resume=None, entry=None):
    full, rel = resolve_path(root, rel)
    return _read_macro_cache_at(full, rel, source_text, resume=resume, entry=entry)




def work_file_has_macros(root, rel):
    """(bool has_macros, raw_text) for a sandbox work flow (raw source, not cache)."""
    try:
        full, rel = resolve_path(root, rel)
        with open(full, "r", encoding="utf-8") as f:
            text = f.read()
        doc = _parse_doc_text(text, flow_id=_flow_id_from_name(full))
        from . import flow_macro
        return bool(flow_macro.has_macros(doc)), text
    except Exception:
        return False, None

def macro_evidence(root, rel, source_text):
    """Top-level expansion evidence of a work file (or None) — review/promote gate."""
    try:
        full, rel = resolve_path(root, rel)
        path = _macro_cache_full(full)
        if not os.path.isfile(path):
            return None
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict) or data.get("schema") != MACRO_CACHE_SCHEMA:
            return None
        if source_text is not None and data.get("source_sha256") != _sha_text(source_text):
            return None
        ev = data.get("macro_expansion")
        if isinstance(ev, dict) and ev.get("verified"):
            return ev
    except Exception:
        return None
    return None


def _apply_macro_cache(full, rel, text, doc, resume=None, entry=None):
    """Swap a macro work doc for its engine-verified expanded doc (if cached)."""
    try:
        if not isinstance(doc, dict):
            return doc
        from . import flow_macro
        if not flow_macro.has_macros(doc):
            return doc
        ent = _read_macro_cache_at(full, rel, text, resume=resume, entry=entry)
        if not ent:
            return doc
        exp = ent.get("expanded_doc")
        if not isinstance(exp, dict):
            return doc
        lm = ent.get("line_map")
        if isinstance(lm, dict):
            try:
                flow_macro.register_line_map(text, exp, lm)
            except Exception:
                pass
        return exp
    except Exception:
        return doc


def _load_doc(full, resume=None, entry=None, rel=None):
    try:
        with open(full, "r", encoding="utf-8") as f:
            text = f.read()
    except FileNotFoundError:
        return None
    except Exception as exc:
        raise FlowWorkError("read_failed: " + type(exc).__name__)
    doc = _parse_doc_text(text, flow_id=_flow_id_from_name(full),
                          resume=resume, entry=entry)
    if rel:
        doc = _apply_macro_cache(full, rel, text, doc, resume=resume, entry=entry)
    return doc


def write_file(root, path, mode="replace", content=None, steps=None):
    full, rel = resolve_path(root, path)
    if rel.endswith(".md"):
        text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
        if mode == "append_text":
            old = ""
            if os.path.exists(full):
                with open(full, "r", encoding="utf-8") as f:
                    old = f.read()
            text = old + str(text or "")
        _write_text(full, str(text or ""))
        return {"ok": True, "path": rel, "bytes": len(str(text or "").encode("utf-8"))}
    text_mode = _is_text_flow(rel)
    if mode == "append_steps":
        doc = _load_doc(full)
        if doc is None:
            if isinstance(content, dict):
                doc = content
            else:
                doc = {"schema": "ygo-flow/1", "id": "draft", "deck": "", "steps": []}
        if not isinstance(doc, dict):
            raise FlowWorkError("append_steps needs a JSON object document")
        add = steps if isinstance(steps, list) else (content if isinstance(content, list) else None)
        if not isinstance(add, list):
            raise FlowWorkError("append_steps needs a steps list")
        doc.setdefault("steps", [])
        if not isinstance(doc["steps"], list):
            raise FlowWorkError("doc.steps is not a list")
        doc["steps"].extend(add)
        if text_mode:
            _write_text(full, flow_text.flow_to_text(doc))
        else:
            _write_text(full, json.dumps(doc, ensure_ascii=False, indent=1))
        return {"ok": True, "path": rel, "steps": len(doc["steps"]),
                "bytes": os.path.getsize(full)}
    if mode not in ("replace", ""):
        raise FlowWorkError("unknown_write_mode")
    if isinstance(content, str):
        if text_mode:
            _write_text(full, content)
            return {"ok": True, "path": rel, "json": False, "format": "text",
                    "bytes": os.path.getsize(full)}
        try:
            json.loads(content)
        except Exception:
            _write_text(full, content)
            return {"ok": True, "path": rel, "json": False, "bytes": os.path.getsize(full)}
        _write_text(full, content)
        return {"ok": True, "path": rel, "json": True, "bytes": os.path.getsize(full)}
    if content is None:
        raise FlowWorkError("content_required")
    if text_mode:
        if not isinstance(content, dict):
            raise FlowWorkError("text_flow_content_must_be_object")
        _write_text(full, flow_text.flow_to_text(content))
        return {"ok": True, "path": rel, "json": False, "format": "text",
                "bytes": os.path.getsize(full)}
    _write_text(full, json.dumps(content, ensure_ascii=False, indent=1))
    return {"ok": True, "path": rel, "json": True, "bytes": os.path.getsize(full)}


def read_file(root, path):
    full, rel = resolve_path(root, path)
    if not os.path.isfile(full):
        return {"ok": False, "path": rel, "error": "not_found"}
    with open(full, "r", encoding="utf-8") as f:
        text = f.read()
    truncated = len(text) > MAX_READ_CHARS
    return {"ok": True, "path": rel, "text": text[:MAX_READ_CHARS],
            "truncated": truncated, "bytes": len(text.encode("utf-8")),
            "lines": len(text.splitlines())}


def delete_file(root, path):
    """Delete one sandbox file.  Never deletes directories or follows symlinks."""
    full, rel = resolve_path(root, path)
    if not os.path.lexists(full):
        return {"ok": False, "path": rel, "error": "not_found"}
    if os.path.isdir(full):
        raise FlowWorkError("not_a_file")
    os.remove(full)
    return {"ok": True, "path": rel, "deleted": True}


def load_doc(root, path, resume=None, entry=None):
    full, rel = resolve_path(root, path)
    doc = _load_doc(full, resume=resume, entry=entry, rel=rel)
    if doc is None:
        raise FlowWorkError("not_found")
    return doc, rel


def load_doc_for_deck(root, path, deck=None):
    """load_doc + fill a missing flow.deck from the caller's deck context.

    ygo-flow-text/3.0 bare text carries no top-level deck/id declarations
    (parse_flow_text takes the id from the file stem); the compiled canonical
    document used by the play path gets the deck from the caller.  Review
    promotion / validation read the same work files, so fill only a MISSING
    deck and never overwrite a declared one (a declared mismatch still fails
    validation).
    """
    doc, rel = load_doc(root, path)
    if isinstance(doc, dict) and deck and not doc.get("deck"):
        doc = dict(doc)
        doc["deck"] = str(deck)
    return doc, rel


def load_doc_with_text(root, path, resume=None, entry=None):
    """Return (doc, rel, raw_text) for compile-with-line-numbers."""
    full, rel = resolve_path(root, path)
    if not os.path.isfile(full):
        raise FlowWorkError("not_found")
    try:
        with open(full, "r", encoding="utf-8") as f:
            text = f.read()
    except Exception as exc:
        raise FlowWorkError("read_failed: " + type(exc).__name__)
    if len(text.encode("utf-8")) > MAX_FILE_BYTES:
        raise FlowWorkError("file_too_large")
    doc = _parse_doc_text(text, flow_id=_flow_id_from_name(full),
                          resume=resume, entry=entry)
    doc = _apply_macro_cache(full, rel, text, doc, resume=resume, entry=entry)
    return doc, rel, text


def file_meta(root, path):
    full, rel = resolve_path(root, path)
    if not os.path.isfile(full):
        return {"ok": False, "path": rel, "error": "not_found"}
    out = {"ok": True, "path": rel, "bytes": os.path.getsize(full),
           "mtime": int(os.path.getmtime(full))}
    if rel.endswith(".json") or _is_text_flow(rel):
        out.update(_flow_meta(full))
    return out
