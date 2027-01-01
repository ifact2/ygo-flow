# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
"""Declarative select_chain response policy engine.

A policy is JSON data (schema ygo-response-policy/1), one default per deck in
app/policies/<deck>.json.  It is consulted when WindBot offers select_chain:

    pass  -> handled immediately with choice ["no"], no LLM call
    ask   -> call the LLM (rule/context is appended to its prompt)
    respond -> call the LLM, with recommended card names to prefer

Anything the policy is not sure about falls through to the LLM (default ask).
The LLM can revise the session policy through the controlled /v1/policy API
(validated here) or by returning a policy_patch in its answer; revisions are
recorded in the session policy timeline and event log.
"""
import copy
import re

from . import playbook

SCHEMA = "ygo-response-policy/1"
ACTIONS = ("pass", "ask", "respond")
MAX_RULES = 60

LIST_CONDITIONS = ("phase_in", "timing_in", "offer_names_any",
                   "offer_name_contains_any", "offer_name_contains_none",
                   "offer_names_all_within", "offer_kinds_all",
                   "offer_types_any", "chain_has_any",
                   "opponent_archetype_in",
                   # 0.7.3.5 flow-library precondition guards (state-based, tri-state
                   # unknown -> False -> never matches an unguarded flow).
                   "you_gy_names_any", "you_gy_spell_names_any",
                   "you_hand_names_any", "you_hand_names_all", "you_extra_names_any",
                   "you_field_names_any", "opponent_field_names_any",
                   "opponent_gy_names_any")
INT_CONDITIONS = ("offer_count_gte", "offer_count_lte",
                  "you_lp_gte", "you_lp_lte", "opponent_lp_gte", "opponent_lp_lte",
                  "you_hand_count_gte", "you_hand_count_lte",
                  "opponent_monster_count_gte", "opponent_monster_count_lte",
                  "interrupt_count_gte", "interrupt_count_lte",
                  "opponent_interrupt_count_gte", "opponent_interrupt_count_lte",
                  "interrupt_delta_gte", "interrupt_delta_lte",
                  "you_gy_spell_count_gte", "you_gy_spell_count_lte",
                  "you_gy_count_gte", "opponent_gy_count_gte",
                  "you_deck_count_gte", "you_deck_count_lte",
                  "turn_gte", "turn_lte")
BOOL_CONDITIONS = ("any_forced", "you_field_empty", "opponent_field_empty", "chain_empty",
                   "you_main_monster_empty", "opponent_main_monster_empty")
STR_CONDITIONS = ("prompt", "turn_player")
CONDITION_KEYS = set(LIST_CONDITIONS + INT_CONDITIONS + BOOL_CONDITIONS + STR_CONDITIONS)
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,59}$")


class PolicyError(Exception):
    """Invalid policy data (messages never contain secrets)."""

    def __init__(self, errors):
        if isinstance(errors, str):
            errors = [errors]
        self.errors = [str(e)[:300] for e in errors]
        Exception.__init__(self, "; ".join(self.errors[:8])[:800])


def validate_policy(doc, deck=None):
    """Raise PolicyError when invalid; also enforces pass-rule safety."""
    errors = []
    if not isinstance(doc, dict):
        raise PolicyError(["policy must be a JSON object"])
    if doc.get("schema") != SCHEMA:
        errors.append("schema must be %r" % SCHEMA)
    if not isinstance(doc.get("deck"), str) or not doc.get("deck"):
        errors.append("deck must be a non-empty string")
    elif deck is not None and doc.get("deck") != deck:
        errors.append("deck mismatch: policy is for %r, session deck is %r" % (doc.get("deck"), deck))
    if doc.get("default_action", "ask") != "ask":
        errors.append("default_action must be \"ask\" (uncertain -> LLM)")
    rules = doc.get("rules")
    if not isinstance(rules, list):
        errors.append("rules must be a list")
        rules = []
    if len(rules) > MAX_RULES:
        errors.append("too many rules (max %d)" % MAX_RULES)
    seen = set()
    for i, rule in enumerate(rules):
        where = "rules[%d]" % i
        if not isinstance(rule, dict):
            errors.append(where + " must be an object")
            continue
        rid = rule.get("id")
        if not isinstance(rid, str) or not _ID_RE.match(rid):
            errors.append(where + ".id must match %s" % _ID_RE.pattern)
        elif rid in seen:
            errors.append(where + ".id duplicate: " + rid)
        else:
            seen.add(rid)
            where = "rule " + rid
        action = rule.get("action")
        if action not in ACTIONS:
            errors.append(where + ".action must be one of " + "/".join(ACTIONS))
        when = rule.get("when")
        if not isinstance(when, dict) or not when:
            errors.append(where + ".when must be a non-empty object")
            continue
        for k, v in when.items():
            if k not in CONDITION_KEYS:
                errors.append(where + ".when has unknown key " + str(k))
                continue
            if k == "prompt" and v != "select_chain":
                errors.append(where + ".when.prompt only supports select_chain")
            if k == "turn_player" and v not in ("you", "opponent"):
                errors.append(where + ".when.turn_player must be you/opponent")
            if k == "opponent_archetype_in":
                if (not isinstance(v, list) or not v
                        or any(not isinstance(x, str) or not x for x in v)):
                    errors.append(where + ".when." + k + " must be a non-empty list[str]")
                elif len(set(v)) != len(v):
                    errors.append(where + ".when." + k + " must be unique")
                continue
            if k in LIST_CONDITIONS:
                if not isinstance(v, list) or not v:
                    errors.append(where + ".when." + k + " must be a non-empty list")
            elif k in INT_CONDITIONS:
                if isinstance(v, bool) or not isinstance(v, int):
                    errors.append(where + ".when." + k + " must be an int")
            elif k in BOOL_CONDITIONS:
                if not isinstance(v, bool):
                    errors.append(where + ".when." + k + " must be a bool")
            elif k in STR_CONDITIONS:
                if not isinstance(v, str) or not v:
                    errors.append(where + ".when." + k + " must be a string")
        if action == "pass" and when.get("any_forced") is not False:
            errors.append(where + ": a pass rule must explicitly require when.any_forced=false")
        if action == "respond":
            rn = rule.get("recommend_names")
            if not isinstance(rn, list) or not rn or not all(isinstance(x, str) and x for x in rn):
                errors.append(where + ": respond rules need a non-empty recommend_names list")
        note = rule.get("note")
        if note is not None and (not isinstance(note, str) or len(note) > 400):
            errors.append(where + ".note must be a string <= 400 chars")
    rpa = doc.get("repeat_pass_after_no")
    if rpa is not None:
        if not isinstance(rpa, list) or not all(isinstance(x, str) for x in rpa):
            errors.append("repeat_pass_after_no must be a list of rule ids")
        elif any(x not in seen for x in rpa):
            errors.append("repeat_pass_after_no references an unknown rule id")
    rpamin = doc.get("repeat_pass_after_no_min", 2)
    if isinstance(rpamin, bool) or not isinstance(rpamin, int) or not (1 <= rpamin <= 5):
        errors.append("repeat_pass_after_no_min must be an int 1..5")
    if errors:
        raise PolicyError(errors)
    return doc


def apply_patch(policy, patch):
    """Return a validated copy with add_rules/remove_rules applied."""
    if not isinstance(patch, dict):
        raise PolicyError(["policy_patch must be an object"])
    unknown = [k for k in patch if k not in ("add_rules", "remove_rules")]
    if unknown:
        raise PolicyError(["policy_patch has unknown keys: " + ",".join(map(str, unknown[:5]))])
    new = copy.deepcopy(policy)
    rules = list(new.get("rules") or [])
    for rid in patch.get("remove_rules") or []:
        if not isinstance(rid, str):
            raise PolicyError(["remove_rules entries must be strings"])
        kept = [r for r in rules if isinstance(r, dict) and r.get("id") != rid]
        if len(kept) == len(rules):
            raise PolicyError(["remove_rules: no such rule %r" % rid])
        rules = kept
    add = patch.get("add_rules") or []
    if not isinstance(add, list):
        raise PolicyError(["add_rules must be a list"])
    ids = set(r.get("id") for r in rules if isinstance(r, dict))
    for r in add:
        if isinstance(r, dict) and r.get("id") in ids:
            raise PolicyError(["add_rules: duplicate rule id %r" % r.get("id")])
        rules.append(r)
    new["rules"] = rules
    validate_policy(new, deck=new.get("deck"))
    return new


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


def _ctx(prompt, params, offers, obs, archetype=None, interrupt=None):
    chain_offers = [o for o in (offers or []) if isinstance(o, dict) and _offer_is_chain(o)]
    names = [offer_name(o) for o in chain_offers]
    return {"prompt": prompt, "params": params or {}, "offers": offers or [],
            "obs": obs or {}, "chain_offers": chain_offers, "names": names,
            "ids": set(o.get("id") for o in (offers or []) if isinstance(o, dict)),
            "archetype": archetype, "interrupt": interrupt}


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


def _cards_in(ctx, side, zone):
    """List of card dicts in one observation zone, or None when the obs lacks it."""
    d = _obs_side(ctx, side)
    if d is None:
        return None
    v = d.get(zone)
    return v if isinstance(v, list) else None


def _card_names(cards):
    out = []
    for c in cards or []:
        if isinstance(c, dict) and c.get("name"):
            out.append(str(c.get("name")))
    return out


def _field_names(ctx, side):
    out = []
    got = False
    for zone in ("monster_zones", "spell_zones"):
        cards = _cards_in(ctx, side, zone)
        if cards is None:
            continue
        got = True
        out.extend(_card_names(cards))
    return out if got else None


def _gy_spell_count(ctx, side):
    cards = _cards_in(ctx, side, "graveyard")
    if cards is None:
        return None
    if not cards:
        return 0
    typed = 0
    count = 0
    for c in cards:
        if not isinstance(c, dict):
            continue
        ts = c.get("types")
        if isinstance(ts, list):
            typed += 1
            if "spell" in [str(x) for x in ts]:
                count += 1
    return count if typed else None


def _cond(key, spec, ctx):
    """Tri-state condition: True / False / None (unknown)."""
    p = ctx["params"]
    obs = ctx["obs"]
    names = ctx["names"]
    if key == "opponent_archetype_in":
        a = ctx.get("archetype")
        if not a:
            return None  # unknown archetype -> tri-state None -> never matches
        return a in spec
    if key in ("interrupt_count_gte", "interrupt_count_lte",
               "opponent_interrupt_count_gte", "opponent_interrupt_count_lte",
               "interrupt_delta_gte", "interrupt_delta_lte"):
        intr = ctx.get("interrupt")
        if not isinstance(intr, dict):
            return None
        if key in ("interrupt_delta_gte", "interrupt_delta_lte"):
            v = intr.get("delta_known")
        elif key.startswith("opponent_interrupt_"):
            d = intr.get("opponent") if isinstance(intr.get("opponent"), dict) else {}
            v = d.get("known_available", d.get("available"))
        else:
            d = intr.get("you") if isinstance(intr.get("you"), dict) else {}
            v = d.get("available")
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return None
        return v >= spec if key.endswith("_gte") else v <= spec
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
    if key in ("you_main_monster_empty", "opponent_main_monster_empty"):
        _side = "you" if key.startswith("you_") else "opponent"
        _d = _obs_side(ctx, _side)
        _mz = None if _d is None else _d.get("monster_zones")
        if not isinstance(_mz, list):
            return None
        _main = [m for m in _mz if not isinstance(m, dict) or m.get("seq") is None or int(m.get("seq")) <= 4]
        return (len(_main) == 0) == bool(spec)
    if key == "opponent_wall_monster":
        _d2 = _obs_side(ctx, "opponent")
        _mz2 = None if _d2 is None else _d2.get("monster_zones")
        if not isinstance(_mz2, list):
            return None
        _wall = False
        for _m2 in _mz2:
            if not isinstance(_m2, dict):
                continue
            _nm2 = str(_m2.get("name") or "")
            try:
                _atk2 = int(_m2.get("atk") or 0)
            except Exception:
                _atk2 = 0
            if playbook.is_wall_monster(_m2):
                # 0.7.40: a negated *low-ATK* wall (米奇恩 ATK0) can be beaten and
                # attacked profitably. A negated 桑达伊恩 (ATK4000) is STILL lethal
                # to attack into (round-28 de41: 零露2000 -> took 2000, 燎里3300 -> 700).
                if _m2.get("disabled") and _atk2 <= 0:
                    continue
                _wall = True
                break
        return _wall == bool(spec)
    if key == "opponent_nonwall_monster":
        # 0.7.42: true when the opponent controls a non-wall monster (a legal
        # profitable attack target) — lets flow attack through a wall+nonwall board.
        _d3 = _obs_side(ctx, "opponent")
        _mz3 = None if _d3 is None else _d3.get("monster_zones")
        if not isinstance(_mz3, list):
            return None
        _nonwall = False
        for _m3 in _mz3:
            if not isinstance(_m3, dict):
                continue
            _nm3 = str(_m3.get("name") or "")
            try:
                _atk3 = int(_m3.get("atk") or 0)
            except Exception:
                _atk3 = 0
            _iswall3 = (playbook.is_wall_monster(_m3)
                        and not (_m3.get("disabled") and _atk3 <= 0))
            if not _iswall3:
                _nonwall = True
                break
        return _nonwall == bool(spec)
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
    if key in ("you_deck_count_gte", "you_deck_count_lte"):
        d = _obs_side(ctx, "you")
        dc = None if d is None else d.get("deck_count")
        if isinstance(dc, bool) or not isinstance(dc, (int, float)):
            return None
        return dc >= spec if key.endswith("_gte") else dc <= spec
    if key in ("opponent_monster_count_gte", "opponent_monster_count_lte"):
        d = _obs_side(ctx, "opponent")
        mz = None if d is None else d.get("monster_zones")
        if not isinstance(mz, list):
            return None
        return len(mz) >= spec if key.endswith("_gte") else len(mz) <= spec
    if key in ("you_gy_spell_count_gte", "you_gy_spell_count_lte"):
        n = _gy_spell_count(ctx, "you")
        if n is None:
            return None
        return n >= spec if key.endswith("_gte") else n <= spec
    if key in ("you_gy_count_gte", "opponent_gy_count_gte"):
        side = "you" if key.startswith("you_") else "opponent"
        cards = _cards_in(ctx, side, "graveyard")
        if cards is None:
            return None
        return len(cards) >= spec
    if key in ("turn_gte", "turn_lte"):
        t = obs.get("turn")
        if isinstance(t, bool) or not isinstance(t, (int, float)):
            return None
        return t >= spec if key.endswith("_gte") else t <= spec
    if key in ("you_gy_names_any", "opponent_gy_names_any"):
        side = "you" if key.startswith("you_") else "opponent"
        cards = _cards_in(ctx, side, "graveyard")
        if cards is None:
            return None
        return any(n in spec for n in _card_names(cards))
    if key == "you_gy_spell_names_any":
        cards = _cards_in(ctx, "you", "graveyard")
        if cards is None:
            return None
        names = []
        for c in cards:
            ts = c.get("types") if isinstance(c, dict) else None
            if isinstance(ts, list) and "spell" in [str(x) for x in ts] and c.get("name"):
                names.append(str(c.get("name")))
        return any(n in spec for n in names)
    if key == "you_hand_names_any":
        cards = _cards_in(ctx, "you", "hand")
        if cards is None:
            return None
        return any(n in spec for n in _card_names(cards))
    if key == "you_hand_names_all":
        # 0.7.43: every listed name must be in hand (AND semantics for
        # starter-specific branches, e.g. 连刀 + 抓锚).
        cards = _cards_in(ctx, "you", "hand")
        if cards is None:
            return None
        if not isinstance(spec, list) or not spec:
            return None
        have = _card_names(cards)
        return all(n in have for n in spec)
    if key == "you_extra_names_any":
        cards = _cards_in(ctx, "you", "extra_deck")
        if cards is None:
            return None
        return any(n in spec for n in _card_names(cards))
    if key in ("you_field_names_any", "opponent_field_names_any"):
        side = "you" if key.startswith("you_") else "opponent"
        names = _field_names(ctx, side)
        if names is None:
            return None
        return any(n in spec for n in names)
    return None


def evaluate(policy, prompt, params, offers, obs, archetype=None, interrupt=None):
    """Return {decision: pass|ask|respond, rule_id, reason, recommend}.

    The first rule whose conditions are all True wins.  Unknown condition
    values never match, so an uncertain window falls through to "ask".
    """
    params = params or {}
    out_ask = {"decision": "ask", "rule_id": None, "reason": "default_ask",
               "recommend": [], "uncertain": False}
    if prompt != "select_chain":
        return out_ask
    if bool(params.get("any_forced")):
        return {"decision": "ask", "rule_id": None, "reason": "any_forced",
                "recommend": [], "uncertain": False}
    ctx = _ctx(prompt, params, offers, obs, archetype=archetype, interrupt=interrupt)
    rules = (policy or {}).get("rules") or []
    for rule in rules:
        when = rule.get("when") or {}
        matched = True
        unknown = None
        for k, spec in when.items():
            try:
                st = _cond(k, spec, ctx)
            except Exception:
                st = None
            if st is None:
                unknown = k
                matched = False
                break
            if not st:
                matched = False
                break
        if not matched:
            continue
        action = rule.get("action") or "ask"
        if action not in ACTIONS:
            action = "ask"
        outcome = {"decision": action, "rule_id": rule.get("id"),
                   "reason": rule.get("note") or "",
                   "recommend": list(rule.get("recommend_names") or []),
                   "uncertain": False}
        if action == "pass" and "no" not in ctx["ids"]:
            outcome["decision"] = "ask"
            outcome["reason"] = "pass_rule_without_no_offer"
        return outcome
    return out_ask


def repeat_signature(turn, phase, offers, rule_id=""):
    """Memo key for repeat-pass memory: same turn+phase+rule+offer-name set."""
    names = sorted(set(offer_name(o) for o in (offers or [])
                       if isinstance(o, dict) and _offer_is_chain(o) and offer_name(o)))
    return "%s|%s|%s|%s" % (turn, phase, rule_id, ",".join(names))


def context_lines(policy, outcome, max_rules=8):
    """Compact policy context appended to the LLM decision prompt."""
    policy = policy or {}
    lines = ["响应策略 deck=%s 判定=%s%s" % (
        policy.get("deck"), (outcome or {}).get("decision"),
        (" rule=" + str(outcome.get("rule_id"))) if (outcome or {}).get("rule_id") else "")]
    rec = (outcome or {}).get("recommend") or []
    if rec:
        lines.append("建议优先评估: " + ", ".join(rec[:10]))
    why = (outcome or {}).get("reason") or ""
    if why and (outcome or {}).get("rule_id"):
        lines.append("命中说明: " + str(why)[:240])
    rules = policy.get("rules") or []
    for r in rules[:max_rules]:
        note = str(r.get("note") or "")[:110]
        lines.append("- %s [%s] %s" % (r.get("id"), r.get("action"), note))
    return lines
