# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
"""Tri-state flow predicates shared by the ygo-flow/1 validator and compiler.

This module is the condition-evaluation subset of YgoPlayer's ``policy.py``.
The full deck response-policy engine (pass / ask / respond rules) is
intentionally not part of this package.  Only the observation predicates used
by ``flow.check_when`` and ``flow_check._when_status`` are kept here.

Every predicate returns True, False, or None ("unknown"):

* True  - the observation proves the condition holds;
* False - the observation proves that it does not hold;
* None  - the observation lacks the field needed to decide.

Callers treat None as "not satisfied" when executing a flow (safe side) and
as a warning (never an error) in the static compiler.
"""
import re
LIST_CONDITIONS = ("phase_in", "timing_in", "offer_names_any",
                   "offer_name_contains_any", "offer_name_contains_none",
                   "offer_names_all_within", "offer_kinds_all",
                   "offer_types_any", "chain_has_any")
INT_CONDITIONS = ("offer_count_gte", "offer_count_lte",
                  "you_lp_gte", "you_lp_lte", "opponent_lp_gte", "opponent_lp_lte",
                  "you_hand_count_gte", "you_hand_count_lte",
                  "opponent_monster_count_gte", "opponent_monster_count_lte")
BOOL_CONDITIONS = ("any_forced", "you_field_empty", "opponent_field_empty", "chain_empty")
STR_CONDITIONS = ("prompt", "turn_player")
CONDITION_KEYS = set(LIST_CONDITIONS + INT_CONDITIONS + BOOL_CONDITIONS + STR_CONDITIONS)


def _offer_is_chain(o):
    return str(o.get("kind") or "") != "no" and o.get("id") != "no"


def offer_name(o):
    """Card name for a live offer or the normalized P3/P4 evidence shape."""
    if isinstance(o.get("name"), str) and o.get("name"):
        return o["name"]
    card = o.get("card")
    if isinstance(card, dict) and isinstance(card.get("name"), str) and card.get("name"):
        return card["name"]
    label = str(o.get("label") or "")
    m = re.match(r"^\s*连锁\s*\d+\s*[:：]\s*(.+?)(?:\s*\[|\s+desc=|\s+效果文本约:)", label)
    if m:
        return m.group(1).strip()
    return ""


def _offer_types(o):
    card = o.get("card")
    if isinstance(card, dict) and isinstance(card.get("types"), list):
        return [str(x) for x in card["types"]]
    if isinstance(o.get("types"), list):
        return [str(x) for x in o["types"]]
    return None


def _ctx(prompt, params, offers, obs):
    chain_offers = [o for o in (offers or []) if isinstance(o, dict) and _offer_is_chain(o)]
    names = [offer_name(o) for o in chain_offers]
    return {"prompt": prompt, "params": params or {}, "offers": offers or [],
            "obs": obs or {}, "chain_offers": chain_offers, "names": names,
            "ids": set(o.get("id") for o in (offers or []) if isinstance(o, dict))}


def _obs_side(ctx, side):
    val = (ctx["obs"] or {}).get(side)
    return val if isinstance(val, dict) else None


def _field_empty(ctx, side):
    d = _obs_side(ctx, side)
    if d is None or "monster_zones" not in d:
        return None
    mz = d.get("monster_zones")
    sz = d.get("spell_zones")
    if not isinstance(mz, list):
        return None
    if sz is not None and not isinstance(sz, list):
        return None
    return (len(mz) == 0) and (sz is None or len(sz) == 0)


def _lp(ctx, side):
    d = _obs_side(ctx, side)
    if d is None:
        return None
    v = d.get("lp")
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _cond(key, spec, ctx):
    """Tri-state condition: True / False / None (unknown)."""
    p = ctx["params"]
    obs = ctx["obs"]
    names = ctx["names"]
    if key == "prompt":
        return ctx["prompt"] == spec
    if key == "any_forced":
        return bool(p.get("any_forced")) == bool(spec)
    if key == "turn_player":
        tp = obs.get("turn_player")
        if tp not in ("you", "opponent"):
            return None
        return tp == spec
    if key == "phase_in":
        ph = obs.get("phase")
        if not isinstance(ph, str):
            return None
        return ph in spec
    if key == "timing_in":
        if "timing" not in p:
            return None
        try:
            return int(p.get("timing")) in [int(x) for x in spec]
        except (TypeError, ValueError):
            return None
    if key == "offer_names_any":
        return any(n and n in spec for n in names)
    if key == "offer_name_contains_any":
        return any(n and any(s in n for s in spec) for n in names)
    if key == "offer_name_contains_none":
        return not any(n and any(s in n for s in spec) for n in names)
    if key == "offer_names_all_within":
        if not names or not all(names):
            return None
        return all(n in spec for n in names)
    if key == "offer_kinds_all":
        if not ctx["chain_offers"]:
            return None
        return all(str(o.get("kind") or "") in spec for o in ctx["chain_offers"])
    if key == "offer_types_any":
        ts = []
        for o in ctx["chain_offers"]:
            t = _offer_types(o)
            if t is not None:
                ts.extend(t)
        if not ts:
            return None
        return any(t in spec for t in ts)
    if key == "offer_count_gte":
        return len(ctx["chain_offers"]) >= spec
    if key == "offer_count_lte":
        return len(ctx["chain_offers"]) <= spec
    if key == "you_field_empty":
        v = _field_empty(ctx, "you")
        return None if v is None else (v == bool(spec))
    if key == "opponent_field_empty":
        v = _field_empty(ctx, "opponent")
        return None if v is None else (v == bool(spec))
    if key == "chain_empty":
        ch = obs.get("chain")
        if not isinstance(ch, list):
            return None
        return (len(ch) == 0) == bool(spec)
    if key == "chain_has_any":
        ch = obs.get("chain")
        if not isinstance(ch, list):
            return None
        return any(str(x) in spec for x in ch if x)
    if key in ("you_lp_gte", "you_lp_lte", "opponent_lp_gte", "opponent_lp_lte"):
        side = "you" if key.startswith("you_") else "opponent"
        lp = _lp(ctx, side)
        if lp is None:
            return None
        return lp >= spec if key.endswith("_gte") else lp <= spec
    if key in ("you_hand_count_gte", "you_hand_count_lte"):
        d = _obs_side(ctx, "you")
        hand = None if d is None else d.get("hand")
        if not isinstance(hand, list):
            return None
        return len(hand) >= spec if key.endswith("_gte") else len(hand) <= spec
    if key in ("opponent_monster_count_gte", "opponent_monster_count_lte"):
        d = _obs_side(ctx, "opponent")
        mz = None if d is None else d.get("monster_zones")
        if not isinstance(mz, list):
            return None
        return len(mz) >= spec if key.endswith("_gte") else len(mz) <= spec
    return None
