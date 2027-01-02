# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
"""Runtime mechanism config loader (thresholds / card-name matches / card facts).

This module is NOT an experience store: it only reads a BYO
``knowledge/playbook/guards.json`` (filters and numeric card facts) so that
the response-policy engine stays generic.  Point it at your own data with
``YGO_FLOW_PLAYBOOK_FILE`` (a guards.json path) or
``YGO_FLOW_KNOWLEDGE_DIR`` (a root containing playbook/guards.json).
Missing data is not an error: ``load()`` returns ``{}``.
"""
import json
import os
import threading

_LOCK = threading.RLock()
_CACHE = {"key": None, "doc": None}


def _candidate_files():
    out = []
    env_file = os.environ.get("YGO_FLOW_PLAYBOOK_FILE")
    if env_file:
        out.append(env_file)
    roots = []
    env_dir = os.environ.get("YGO_FLOW_KNOWLEDGE_DIR")
    if env_dir:
        roots.append(env_dir)
    # BYO knowledge root: <root>/playbook/guards.json under the current directory
    roots.append(os.path.normpath(os.path.join(os.getcwd(), "knowledge")))
    for root in roots:
        out.append(os.path.join(root, "playbook", "guards.json"))
    return out


def load(force=False):
    """Load and cache guards.json.  Returns {} when no file is available."""
    with _LOCK:
        for path in _candidate_files():
            try:
                key = (os.path.abspath(path), os.path.getmtime(path))
            except Exception:
                continue
            if not force and _CACHE.get("key") == key:
                return _CACHE.get("doc") or {}
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    doc = json.load(fh)
            except Exception:
                continue
            if not isinstance(doc, dict):
                continue
            _CACHE["key"] = key
            _CACHE["doc"] = doc
            return doc
        return _CACHE.get("doc") or {}


def reset_cache():
    with _LOCK:
        _CACHE["key"] = None
        _CACHE["doc"] = None


def guard(name):
    doc = load()
    g = doc.get("guards") if isinstance(doc, dict) else None
    if not isinstance(g, dict):
        return {}
    v = g.get(name)
    return v if isinstance(v, dict) else {}


def card_facts(name):
    v = guard("card_facts")
    x = v.get(name) if isinstance(v, dict) else None
    return x if isinstance(x, list) else []


def _contains(name, patterns):
    name = str(name or "")
    if not name:
        return False
    for p in patterns or []:
        p = str(p or "")
        if p and p in name:
            return True
    return False


def name_matches(name, patterns):
    return _contains(name, patterns)


def is_wall_monster(card):
    """Config-driven wall predicate (configured name patterns / ATK >= threshold)."""
    if not isinstance(card, dict):
        return False
    cfg = guard("walls")
    nm = str(card.get("name") or "")
    if _contains(nm, cfg.get("name_contains") or []):
        return True
    try:
        return int(card.get("atk")) >= int(cfg.get("atk_gte", 3000))
    except (TypeError, ValueError):
        return False
