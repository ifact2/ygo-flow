# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
"""Runtime mechanism config loader (thresholds / card-name matches / card facts).

This module is NOT an experience store: strategy knowledge lives in the p6
revision ``experience.json`` (axes + premise).  This file only reads
``knowledge/playbook/guards.json``: filters and numeric card facts used by
pilot/lethal/policy so the controller code stays generic.
"""
import json
import os
import threading

_LOCK = threading.RLock()
_CACHE = {"key": None, "doc": None}


def _candidate_files():
    out = []
    env_file = os.environ.get("YGO_PLAYBOOK_FILE")
    if env_file:
        out.append(env_file)
    roots = []
    env_dir = os.environ.get("YGO_KNOWLEDGE_DIR")
    if env_dir:
        roots.append(env_dir)
    here = os.path.dirname(os.path.abspath(__file__))
    # optional knowledge mirror inside the build context
    roots.append(os.path.normpath(os.path.join(here, "..", "knowledge")))
    # repo-level knowledge tree (canonical)
    roots.append(os.path.normpath(os.path.join(here, "..", "..", "knowledge")))
    roots.append("/app/knowledge")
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
    """Config-driven wall predicate (时械神 / ATK >= threshold)."""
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


def gift_lp_table():
    """[(name_contains, lp_gain), ...] for cards that give the opponent LP."""
    out = []
    for item in card_facts("gift_lp") or []:
        if not isinstance(item, dict):
            continue
        pats = item.get("name_contains")
        if isinstance(pats, str):
            pats = [pats]
        try:
            gain = int(item.get("lp_gain") or 0)
        except (TypeError, ValueError):
            gain = 0
        for p in pats or []:
            if p:
                out.append((str(p), gain))
    return out


def trigger_matches(guard_name, label):
    cfg = guard(guard_name)
    return _contains(label, cfg.get("trigger_name_contains") or [])


def hopt_flags():
    """Optional per-card HOPT state flags recorded by the controller."""
    doc = load()
    g = doc.get("guards") if isinstance(doc, dict) else None
    v = g.get("hopt_flags") if isinstance(g, dict) else None
    return v if isinstance(v, list) else []
