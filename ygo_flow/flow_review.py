# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
"""Review-side flow lifecycle tools (read/list/polish/persist/modify/delete).

Two storage tiers:
  * per-duel sandbox: data/flow_work/<sid>/   (flow_work; persists across turns)
  * long-term library: <revision_root>/decks/<Deck>/flows/ (flow_library)

A host review flow can list the current duel's and historical sandboxes, read a file, get
line-numbered compile errors, polish the JSON, promote it to the long-term
library (optionally tagging the axis-based experience id), and update/delete
saved library flows.  This module is a pure facade: no LLM calls and no game
state access.  An optional host review worker uses flow_work.list_all/read_session_file
directly or calls inventory()/compile_work_file() here.
"""
import os

from . import flow_compile
from . import flow_library
from . import flow_work

INVENTORY_SCHEMA = "ygo-flow-review-inventory/1"


def _sid_root(data_dir, session_id):
    return os.path.join(flow_work.flow_work_base(data_dir), flow_work.safe_sid(session_id))


def inventory(data_dir, session_id=None, include_history=True, limit=40):
    """List the current duel's + historical sandbox flow files (metadata only).

    Returns {schema, current_session, sessions:[{session,current,files,...}],
             count, historical_count}.
    """
    cur = flow_work.safe_sid(session_id) if session_id else None
    sessions = []
    seen = set()
    if cur and os.path.isdir(_sid_root(data_dir, cur)):
        files = flow_work.list_files(_sid_root(data_dir, cur))
        if files:
            sessions.append({"session": cur, "current": True, "files": files,
                             "newest_mtime": max(int(f.get("mtime") or 0) for f in files)})
            seen.add(cur)
    if include_history:
        for s in flow_work.list_sessions(data_dir, limit=limit):
            if s.get("session") in seen:
                continue
            s = dict(s)
            s["current"] = False
            sessions.append(s)
    historical = [s for s in sessions if not s.get("current")]
    return {"schema": INVENTORY_SCHEMA, "current_session": cur,
            "sessions": sessions, "count": sum(len(s.get("files") or []) for s in sessions),
            "historical_count": sum(len(s.get("files") or []) for s in historical)}


def list_work_files(data_dir, session_id):
    """List one session's sandbox files."""
    root = _sid_root(data_dir, session_id)
    return flow_work.list_files(root)


def read_work_file(data_dir, session_id, path):
    """Read a sandbox file (current or historical session) for review."""
    return flow_work.read_session_file(data_dir, session_id, path)


def load_work_doc(data_dir, session_id, path):
    """Return {ok, session, path, flow|None, text|None, error}."""
    s = flow_work.safe_sid(session_id)
    root = _sid_root(data_dir, s)
    full, rel = flow_work.resolve_path(root, path)
    if not os.path.isfile(full):
        return {"ok": False, "session": s, "path": rel, "error": "not_found",
                "flow": None, "text": None}
    with open(full, "r", encoding="utf-8") as f:
        text = f.read()
    try:
        import json as _json
        doc = _json.loads(text)
    except Exception as exc:
        return {"ok": False, "session": s, "path": rel, "error": "invalid_json",
                "flow": None, "text": text,
                "detail": str(exc)[:160]}
    return {"ok": True, "session": s, "path": rel, "flow": doc, "text": text}


def compile_work_file(data_dir, session_id, path, deck=None, card_db=None,
                      deck_ids=None, obs=None):
    """Compile a sandbox flow file with 1-based line/snippet/reason errors."""
    s = flow_work.safe_sid(session_id)
    out = flow_compile.compile_flow_file(_sid_root(data_dir, s), path, deck=deck,
                                         card_db=card_db, deck_ids=deck_ids, obs=obs)
    out["session"] = s
    return out


def write_work_flow(data_dir, session_id, path, flow_doc):
    """Polish/replace a sandbox flow file (review edit before promotion)."""
    root = flow_work.work_root(data_dir, session_id)
    return flow_work.write_file(root, path, mode="replace", content=flow_doc)


def promote_work_file_to_library(data_dir, session_id, work_path, revision_root, deck,
                                 source="review", origin=None, axis=None, priority=50,
                                 card_db=None, deck_ids=None, obs=None, now=None):
    """Compile a sandbox file and save it to the long-term flow library.

    Returns {ok, entry?, error?, errors?, path, session, flow_id}.
    """
    s = flow_work.safe_sid(session_id)
    comp = compile_work_file(data_dir, s, work_path, deck=deck, card_db=card_db,
                             deck_ids=deck_ids, obs=obs)
    if not comp.get("ok"):
        return {"ok": False, "error": "flow_compile_failed", "errors": comp.get("errors") or [],
                "path": comp.get("path"), "session": s, "flow_id": comp.get("flow_id")}
    ld = load_work_doc(data_dir, s, work_path)
    if not ld.get("ok") or not isinstance(ld.get("flow"), dict):
        return {"ok": False, "error": ld.get("error") or "load_failed",
                "errors": [ld.get("detail") or ld.get("error") or "load_failed"],
                "path": ld.get("path"), "session": s, "flow_id": comp.get("flow_id")}
    origin = dict(origin or {})
    origin.setdefault("work_session", s)
    origin.setdefault("work_path", comp.get("path"))
    try:
        entry = flow_library.save_flow(revision_root, deck, ld["flow"], source=source,
                                       origin=origin, axis=axis, priority=priority,
                                       now=now, validate=False, card_db=card_db,
                                       deck_ids=deck_ids, origin_obs=obs)
    except flow_library.FlowLibraryError as exc:
        return {"ok": False, "error": str(exc), "errors": list(exc.errors),
                "path": comp.get("path"), "session": s, "flow_id": comp.get("flow_id")}
    return {"ok": True, "entry": entry, "path": comp.get("path"), "session": s,
            "flow_id": comp.get("flow_id")}


def save_flow_to_library(revision_root, deck, flow_doc, **kwargs):
    """Direct (modify/replace) save facade; see flow_library.save_flow."""
    return flow_library.save_flow(revision_root, deck, flow_doc, **kwargs)


def list_library_flows(revision_root, deck, include_retired=False):
    return flow_library.list_flows(revision_root, deck, include_retired=include_retired)


def read_library_flow(revision_root, deck, flow_id):
    return flow_library.read_flow(revision_root, deck, flow_id)


def delete_library_flow(revision_root, deck, flow_id, hard=True):
    return flow_library.delete_flow(revision_root, deck, flow_id, hard=hard)
