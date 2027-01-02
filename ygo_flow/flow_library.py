# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
"""Long-term flow library operations (<revision_root>/decks/<Deck>/flows).

The persistent library is the ygo-flow-library/1 index + flows/<id>.json files
that the host knowledge loader reads as flow candidates.  This module is the shared
storage layer for the review lifecycle:

    list_flows(revision_root, deck)          -> entries
    read_flow(revision_root, deck, flow_id)  -> (doc, entry)
    save_flow(...)                           -> entry (same id = replace/update)
    delete_flow(revision_root, deck, flow_id)-> {"ok", "deleted", ...}

revision_root is a host-provided directory (for a staging or committed revision), or a
committed revision directory.  Writes are atomic (tmp + os.replace).

Axis-based experience hook: every entry can carry an optional "axis" (the
review side passes the axis id from the new axis knowledge schema) and the
entry "source" is one of builtin/p5_archive/review/review_work.  Nothing here
interprets the axis taxonomy itself; it is stored verbatim for the knowledge
layer/companion schema to consume.
"""
import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone

SCHEMA = "ygo-flow-library/1"
ALLOWED_SOURCES = ("builtin", "p5_archive", "review", "review_work")
FLOW_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,59}$")
# Axis-id shape shared with the host schema (entry.axis is validated there).
AXIS_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{1,63}$")
CN_TZ = timezone(timedelta(hours=8))


class FlowLibraryError(Exception):
    def __init__(self, message, errors=None):
        Exception.__init__(self, message)
        self.errors = list(errors or [message])


def _iso():
    return datetime.now(CN_TZ).isoformat(timespec="seconds")


def _safe_deck(deck):
    d = str(deck or "")
    if not d or "/" in d or "\\" in d or ".." in d or ":" in d or len(d) > 80:
        raise FlowLibraryError("invalid_deck")
    return d


def flows_root(revision_root, deck):
    return os.path.join(str(revision_root), "decks", _safe_deck(deck), "flows")


def library_path(revision_root, deck):
    return os.path.join(flows_root(revision_root, deck), "index.json")


def flow_file_path(revision_root, deck, flow_id):
    """Canonical flow file: decks/<Deck>/flows/<id>.json.

    The library index lives at decks/<Deck>/flows/index.json and each entry's
    ``file`` is relative to the deck dir (e.g. ``flows/<id>.json``); this is the
    layout the host knowledge loader and schemas expect.
    """
    if not isinstance(flow_id, str) or not FLOW_ID_RE.match(flow_id):
        raise FlowLibraryError("invalid_flow_id")
    return os.path.join(flows_root(revision_root, deck), flow_id + ".json")


def _atomic_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)


def _read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def flow_sha256(doc):
    return hashlib.sha256(json.dumps(doc, sort_keys=True).encode("utf-8")).hexdigest()


def default_library(deck, revision_id=None, epoch=None):
    return {"schema": SCHEMA, "deck": deck, "revision_id": revision_id,
            "epoch": epoch, "flows": []}


def load_library(revision_root, deck, revision_id=None, epoch=None):
    """Load index.json; missing file -> empty library (never creates dirs)."""
    d = _safe_deck(deck)
    path = library_path(revision_root, d)
    if not os.path.isfile(path):
        return default_library(d, revision_id, epoch)
    try:
        lib = _read_json(path)
    except Exception as exc:
        raise FlowLibraryError("flow_library_unreadable: " + type(exc).__name__)
    if not isinstance(lib, dict):
        raise FlowLibraryError("flow_library_not_object")
    if lib.get("schema") != SCHEMA:
        raise FlowLibraryError("flow_library_schema_mismatch")
    if not isinstance(lib.get("flows"), list):
        lib["flows"] = []
    return lib


def _save_library(revision_root, deck, lib):
    lib["schema"] = SCHEMA
    lib["deck"] = _safe_deck(deck)
    lib["flows"] = sorted(lib.get("flows") or [], key=lambda x: str(x.get("id") or ""))
    _atomic_json(library_path(revision_root, deck), lib)


def list_flows(revision_root, deck, include_retired=False, include_deprecated=False):
    lib = load_library(revision_root, deck)
    out = []
    for e in lib.get("flows") or []:
        if not isinstance(e, dict):
            continue
        if not include_retired and e.get("status") == "retired":
            continue
        if not include_deprecated and (e.get("status") == "deprecated" or e.get("deprecated")):
            continue
        out.append(dict(e))
    return out


def get_entry(revision_root, deck, flow_id):
    # Lifecycle lookups (restore / explicit read) must see deprecated entries;
    # runtime catalog/install paths use list_flows default or flow_candidates.
    lib = load_library(revision_root, deck)
    for e in lib.get("flows") or []:
        if isinstance(e, dict) and e.get("id") == flow_id:
            return e
    return None


def read_flow(revision_root, deck, flow_id):
    """Return (flow_doc, entry); raises FlowLibraryError(flow_not_found)."""
    entry = get_entry(revision_root, deck, flow_id)
    if entry is None:
        raise FlowLibraryError("flow_not_found")
    rel = str(entry.get("file") or "").replace("\\", "/")
    # entry.file is relative to the deck dir ("flows/<id>.json"); resolve it
    # inside the deck's flows/ dir and refuse any path that escapes it.
    if rel.startswith("flows/"):
        rel = rel[len("flows/"):]
    root = os.path.realpath(flows_root(revision_root, deck))
    path = os.path.realpath(os.path.join(root, rel))
    if not (path == root or path.startswith(root + os.sep)):
        raise FlowLibraryError("flow_file_escapes_library")
    if not os.path.isfile(path):
        raise FlowLibraryError("flow_file_missing")
    try:
        doc = _read_json(path)
    except Exception as exc:
        raise FlowLibraryError("flow_file_unreadable: " + type(exc).__name__)
    return doc, entry


def validate_flow_doc(flow_doc, deck=None, card_db=None, deck_ids=None, origin_obs=None):
    """flow.validate_flow + flow_check without raising (review-side helper)."""
    from . import flow as flow_engine
    from . import flow_check
    out = {"ok": False, "errors": [], "warnings": [],
           "sha256": flow_sha256(flow_doc) if isinstance(flow_doc, dict) else None}
    try:
        flow_engine.validate_flow(flow_doc, deck=deck, card_db=card_db, deck_ids=deck_ids)
    except flow_engine.FlowError as exc:
        out["errors"] = list(exc.errors or ["flow_invalid"])
        return out
    except Exception as exc:
        out["errors"] = ["validate_exception: " + type(exc).__name__]
        return out
    try:
        res = flow_check.analyze_flow(flow_doc, origin_obs or {}, card_db=card_db)
    except Exception as exc:
        out["errors"] = ["flow_check_exception: " + type(exc).__name__]
        return out
    out["errors"] = list(res.get("errors") or [])
    out["warnings"] = list(res.get("warnings") or [])
    out["ok"] = not out["errors"]
    return out


def save_flow(revision_root, deck, flow_doc, source="review_work", origin=None,
              axis=None, priority=50, now=None, status="validated",
              validation=None, stats=None, revision_id=None, epoch=None,
              validate=True, card_db=None, deck_ids=None, origin_obs=None,
              source_round=None, game_version=None, created_at=None):
    """Insert or replace a flow in the persistent library; returns its entry.

    Same flow id -> the index entry is replaced in place (id/file/sha256/status/
    source/origin/validation/stats/priority/axis all refreshed; file rewritten).
    Raises FlowLibraryError on invalid flow/source/id; library JSON/IO errors too.
    """
    d = _safe_deck(deck)
    if not isinstance(flow_doc, dict):
        raise FlowLibraryError("flow_not_object")
    # Library entries are pure plan templates: a submission-time resume/entry
    # marker never belongs in the persisted library (2027-01-01 RFC 5.2).
    flow_doc = dict(flow_doc)
    _resume_stripped = "resume" in flow_doc
    if _resume_stripped:
        flow_doc.pop("resume", None)
    fid = flow_doc.get("id")
    if not isinstance(fid, str) or not FLOW_ID_RE.match(fid):
        raise FlowLibraryError("invalid_flow_id", ["flow.id must match ^[A-Za-z0-9][A-Za-z0-9_.-]{0,59}$"])
    if source not in ALLOWED_SOURCES:
        raise FlowLibraryError("invalid_source", ["source must be one of " + "/".join(ALLOWED_SOURCES)])
    if axis is not None and (not isinstance(axis, str) or not AXIS_ID_RE.match(axis)):
        raise FlowLibraryError("invalid_axis",
                               ["axis must match ^[a-z0-9][a-z0-9_.-]{1,63}$ (no 'axis:' prefix)"])
    if not isinstance(priority, int) or isinstance(priority, bool) or not (0 <= priority <= 999):
        raise FlowLibraryError("invalid_priority")
    if status not in ("validated", "quarantined", "retired"):
        raise FlowLibraryError("invalid_status")
    if flow_doc.get("deck") != d:
        raise FlowLibraryError("deck_mismatch", ["flow.deck must equal library deck " + d])
    now = now or _iso()
    v = {"errors": [], "warnings": [], "ok": True, "sha256": flow_sha256(flow_doc)}
    # 2027-01-01 T1: header meta is optional (untagged allowed) but a present
    # meta must be valid.  Softness governs absence only.
    try:
        if isinstance(flow_doc.get("meta"), dict):
            from . import flow as flow_engine
            m_errs = flow_engine.validate_flow_meta(
                flow_doc.get("meta"), card_db=card_db, strict=False)
            if m_errs:
                raise FlowLibraryError("flow_invalid_meta", [str(x)[:300] for x in m_errs[:20]])
    except FlowLibraryError:
        raise
    except Exception:
        pass
    if validate:
        v = validate_flow_doc(flow_doc, deck=d, card_db=card_db, deck_ids=deck_ids,
                              origin_obs=origin_obs)
        if not v["ok"]:
            raise FlowLibraryError("flow_invalid", [str(x)[:300] for x in v["errors"][:20]])
        if status == "validated" and not validation:
            validation = {"at": now, "validate_flow": "ok",
                          "flow_check": ("ok_with_warnings" if v["warnings"] else "ok"),
                          "warnings": [str(x)[:300] for x in v["warnings"][:20]]}
    validation = validation or {"at": now, "validate_flow": "ok",
                                "flow_check": "ok", "warnings": []}
    if _resume_stripped:
        validation = dict(validation)
        _warns = list(validation.get("warnings") or [])
        if "resume_metadata_stripped" not in _warns:
            _warns.append("resume_metadata_stripped")
        validation["warnings"] = [str(x)[:300] for x in _warns[:20]]
    lib = load_library(revision_root, d, revision_id=revision_id, epoch=epoch)
    old = None
    for e in lib.get("flows") or []:
        if isinstance(e, dict) and e.get("id") == fid:
            old = e
            break
    rel = "flows/%s.json" % fid
    entry = {"id": fid, "file": rel, "sha256": v.get("sha256") or flow_sha256(flow_doc),
             "status": status, "source": source,
             "origin": origin if isinstance(origin, dict) else (old or {}).get("origin") or {},
             "validation": validation,
             "stats": stats if isinstance(stats, dict) else (old or {}).get("stats")
             or {"uses": 0, "completed": 0, "interrupted": 0, "abandoned": 0},
             "priority": priority}
    # 2027-01-01 lifecycle metadata (additive; old entries get now/None).
    entry["created_at"] = created_at or (old or {}).get("created_at") or now
    if source_round is None and isinstance(old, dict):
        source_round = old.get("source_round")
    if game_version is None and isinstance(old, dict):
        game_version = old.get("game_version")
    entry["source_round"] = source_round
    entry["game_version"] = game_version
    # additive meta cache (doc is still authoritative; sha covers meta)
    _mdoc = flow_doc.get("meta") if isinstance(flow_doc.get("meta"), dict) else None
    if _mdoc:
        entry["meta_kind"] = _mdoc.get("kind")
        _mc = _mdoc.get("cards") if isinstance(_mdoc.get("cards"), list) else []
        entry["meta_cards"] = [c for c in _mc if isinstance(c, int) and not isinstance(c, bool)][:24]
        entry["meta_schema"] = _mdoc.get("schema")
    else:
        entry.pop("meta_kind", None)
        entry.pop("meta_cards", None)
        entry.pop("meta_schema", None)
    # 2027-01-02 sub-flow RFC §4.1: def-bearing assets cache their def names in
    # the index (the doc stays authoritative; sha covers defs).
    _defs = flow_doc.get("defs") if isinstance(flow_doc.get("defs"), dict) else None
    if _defs:
        entry["def_names"] = sorted(str(k) for k in _defs.keys())[:64]
    else:
        entry.pop("def_names", None)
    # A replace/promote is a new active version: clear any old deprecated block.
    entry.pop("deprecated", None)
    ax = axis if axis is not None else (old or {}).get("axis")
    if ax is not None:
        entry["axis"] = ax
    _atomic_json(flow_file_path(revision_root, d, fid), flow_doc)
    flows = [e for e in (lib.get("flows") or [])
             if not (isinstance(e, dict) and e.get("id") == fid)]
    flows.append(entry)
    lib["flows"] = flows
    if revision_id is not None:
        lib["revision_id"] = revision_id
    if epoch is not None:
        lib["epoch"] = epoch
    _save_library(revision_root, d, lib)
    return dict(entry)


def deprecate_flow(revision_root, deck, flow_id, reason, at, review_id=None,
                   by=None, replaced_by=None):
    """Soft-delete a flow: keep the file + entry, mark status=deprecated.

    Runtime/catalog/list_flows exclude it; read_flow still resolves it for
    traceability.  Restore (or replace) brings it back.
    """
    d = _safe_deck(deck)
    if not isinstance(flow_id, str) or not FLOW_ID_RE.match(flow_id):
        raise FlowLibraryError("invalid_flow_id")
    if not isinstance(reason, str) or not reason.strip():
        raise FlowLibraryError("deprecate_reason_required")
    lib = load_library(revision_root, d)
    found = None
    for e in lib.get("flows") or []:
        if isinstance(e, dict) and e.get("id") == flow_id:
            found = e
            break
    if found is None:
        raise FlowLibraryError("flow_not_found")
    if found.get("status") == "deprecated" or found.get("deprecated"):
        raise FlowLibraryError("flow_already_deprecated")
    block = {"at": str(at), "reason": str(reason)[:300]}
    if review_id:
        block["review_id"] = str(review_id)[:160]
    if by:
        block["by"] = str(by)[:160]
    if replaced_by:
        block["replaced_by"] = str(replaced_by)
    block["previous_status"] = found.get("status") or "validated"
    found["deprecated"] = block
    found["status"] = "deprecated"
    _save_library(revision_root, d, lib)
    return {"ok": True, "flow_id": flow_id, "entry": dict(found),
            "deprecated": dict(block)}


def restore_flow(revision_root, deck, flow_id, reason, at, review_id=None, by=None):
    d = _safe_deck(deck)
    if not isinstance(flow_id, str) or not FLOW_ID_RE.match(flow_id):
        raise FlowLibraryError("invalid_flow_id")
    if not isinstance(reason, str) or not reason.strip():
        raise FlowLibraryError("restore_reason_required")
    lib = load_library(revision_root, d)
    found = None
    for e in lib.get("flows") or []:
        if isinstance(e, dict) and e.get("id") == flow_id:
            found = e
            break
    if found is None:
        raise FlowLibraryError("flow_not_found")
    block = found.get("deprecated") if isinstance(found.get("deprecated"), dict) else None
    if found.get("status") != "deprecated" and not block:
        raise FlowLibraryError("flow_not_deprecated")
    prev = (block or {}).get("previous_status") or "validated"
    if prev not in ("validated", "quarantined", "retired"):
        prev = "validated"
    if prev == "validated" and not (
            (found.get("validation") or {}).get("validate_flow") == "ok"):
        prev = "quarantined"
    found["status"] = prev
    found.pop("deprecated", None)
    found["restored_at"] = str(at)
    _save_library(revision_root, d, lib)
    return {"ok": True, "flow_id": flow_id, "entry": dict(found),
            "previous_status": prev,
            "previous_deprecated": block or {}}


def update_flow(revision_root, deck, flow_id, flow_doc, **kwargs):
    """Replace an existing flow (keeps id; flow_doc.id must equal flow_id)."""
    if not isinstance(flow_doc, dict):
        raise FlowLibraryError("flow_not_object")
    if flow_doc.get("id") != flow_id:
        raise FlowLibraryError("flow_id_mismatch")
    if get_entry(revision_root, deck, flow_id) is None:
        raise FlowLibraryError("flow_not_found")
    kwargs.setdefault("source", "review")
    return save_flow(revision_root, deck, flow_doc, **kwargs)


def delete_flow(revision_root, deck, flow_id, hard=True):
    """Delete an entry from index.json and (hard) its flows/<id>.json file."""
    d = _safe_deck(deck)
    if not isinstance(flow_id, str) or not FLOW_ID_RE.match(flow_id):
        return {"ok": False, "deleted": False, "flow_id": flow_id, "error": "invalid_flow_id"}
    lib = load_library(revision_root, d)
    keep = []
    found = None
    for e in lib.get("flows") or []:
        if isinstance(e, dict) and e.get("id") == flow_id:
            found = e
            continue
        keep.append(e)
    if found is None:
        return {"ok": False, "deleted": False, "flow_id": flow_id, "error": "flow_not_found"}
    rel = found.get("file") or ("flows/%s.json" % flow_id)
    path = None
    try:
        path = flow_file_path(revision_root, d, flow_id)
    except FlowLibraryError:
        path = None
    if hard:
        lib["flows"] = keep
        _save_library(revision_root, d, lib)
        if path and os.path.isfile(path):
            try:
                os.remove(path)
            except OSError as exc:
                return {"ok": False, "deleted": False, "flow_id": flow_id,
                        "error": "file_delete_failed: " + type(exc).__name__,
                        "index_updated": True}
    else:
        found["status"] = "retired"
        lib["flows"] = [found if (isinstance(e, dict) and e.get("id") == flow_id) else e
                        for e in (lib.get("flows") or [])]
        _save_library(revision_root, d, lib)
        return {"ok": True, "deleted": False, "retired": True, "flow_id": flow_id,
                "path": path, "entry": dict(found)}
    return {"ok": True, "deleted": True, "flow_id": flow_id, "path": path}
