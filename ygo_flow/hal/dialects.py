# SPDX-License-Identifier: MIT
"""Effect-identifier dialects (``ygo-card-effect-numbers/2``) - reference skeleton.

An author writes ``effect=N`` (the 1-based card-text ordinal).  The engine id
behind that ordinal is per-backend dialect data (for the ocgcore/fluoro
lineage it is ``card_id * 16 + offset``).  Dialect ids are allocated by the
contract maintainer (H4); a backend cannot self-declare one.  Resolution is
fail-closed: missing data / conflicts / unmapped ordinals never fall back to
offer order.
"""
import copy
import hashlib
import json

from .vocabulary import (
    SCHEMA_EFFECT_NUMBERS_V1, SCHEMA_EFFECT_NUMBERS_V2,
)

TRIGGER_MODES = ("trigger_optional", "trigger_forced")

#: Dialect ids allocated by the ygo-flow contract maintainers (H4).
#: ``status`` is descriptive: reserved ids have no shipped data; consumers
#: resolve them against BYO contracts or fail closed.
EFFECT_DIALECTS = {
    "ocgcore-fluoro": {"family": "ocgcore", "lineage": "fluoro", "status": "reference"},
    "ocgcore-ignis": {"family": "ocgcore", "lineage": "ignis", "status": "reserved"},
    "rust-port": {"family": "rust", "lineage": "port", "status": "reserved"},
}


def registered_dialects():
    """Tuple of maintainer-allocated dialect ids (v1)."""
    return tuple(EFFECT_DIALECTS)


def is_registered(dialect):
    return isinstance(dialect, str) and dialect in EFFECT_DIALECTS


def dialect_info(dialect):
    info = EFFECT_DIALECTS.get(dialect) if isinstance(dialect, str) else None
    return dict(info) if info else None


def _effect_numbers_block(effect_numbers):
    if isinstance(effect_numbers, dict):
        inner = effect_numbers.get("effect_numbers")
        if isinstance(inner, dict):
            return inner
    return effect_numbers


def _entry_engine_id(entry, prefer_engine_id):
    if not isinstance(entry, dict):
        return None
    if prefer_engine_id:
        if entry.get("engine_id") is not None:
            return entry.get("engine_id")
        return entry.get("desc")
    if entry.get("desc") is not None:
        return entry.get("desc")
    return entry.get("engine_id")


def resolve_effect(effect_numbers, ordinal, dialect='ocgcore-fluoro'):
    """Resolve a 1-based card-text ordinal against an effect_numbers block.

    Accepts either the ``effect_numbers`` block or a full card-contract dict.
    Returns a result dict; ``ok`` is False with a stable ``reason`` code when
    the mapping is missing, stale, conflicting, unmapped or the dialect has
    no data.  Never raises for unknown cards / bad ordinals / bad contracts.
    """
    result = {"ok": False, "dialect": dialect, "engine_id": None, "mode": "",
              "trigger": False, "forced": None, "lua_effect": None,
              "number": None, "all_numbers": [], "all_engine_ids": [],
              "reason": "", "message": ""}

    def fail(reason, message):
        result["reason"] = reason
        result["message"] = message
        return result

    if not is_registered(dialect):
        return fail("effect_dialect_unknown",
                    "effect dialect %r is not allocated in the ygo-flow registry" % (dialect,))
    en = _effect_numbers_block(effect_numbers)
    if not isinstance(en, dict):
        return fail("effect_number_contract_missing",
                    "card contract carries no effect_numbers block")
    schema = en.get("schema")
    prefer_engine_id = False
    if schema == SCHEMA_EFFECT_NUMBERS_V2:
        prefer_engine_id = True
        default_dialect = en.get("default_dialect") or "ocgcore-fluoro"
        dialects = en.get("dialects") if isinstance(en.get("dialects"), dict) else {}
        block = dialects.get(dialect)
        if isinstance(block, dict):
            numbers = block.get("numbers")
            conflicts = block.get("conflicts", en.get("conflicts")) or []
            unmapped = block.get("unmapped", en.get("unmapped")) or []
        elif dialect == default_dialect and isinstance(en.get('numbers'), dict):
            numbers = en.get("numbers")
            conflicts = en.get("conflicts") or []
            unmapped = en.get("unmapped") or []
        else:
            return fail("effect_dialect_missing",
                        "card contract has no numbers for dialect %r (available: %s)"
                        % (dialect, ", ".join(sorted(dialects)) or "none"))
        if not isinstance(numbers, dict):
            return fail("effect_number_contract_stale",
                        "dialect %r numbers block is not an object" % (dialect,))
    elif schema in (SCHEMA_EFFECT_NUMBERS_V1, None):
        if dialect != "ocgcore-fluoro":
            return fail("effect_dialect_missing",
                        "ygo-card-effect-numbers/1 only defines ocgcore-fluoro; no data for %r" % (dialect,))
        numbers = en.get("numbers")
        conflicts = en.get("conflicts") or []
        unmapped = en.get("unmapped") or []
        if not isinstance(numbers, dict):
            return fail("effect_number_contract_stale",
                        "contract has no effect_numbers.numbers mapping")
    else:
        return fail("effect_number_contract_stale",
                    "unsupported effect_numbers schema %r" % (schema,))

    all_numbers = sorted(int(k) for k in numbers.keys() if str(k).isdigit())
    all_engine_ids = []
    for num in all_numbers:
        eid = _entry_engine_id(numbers.get(str(num)), prefer_engine_id)
        if eid is not None and eid not in all_engine_ids:
            all_engine_ids.append(eid)
    result["all_numbers"] = all_numbers
    result["all_engine_ids"] = all_engine_ids

    try:
        n = int(ordinal)
    except (TypeError, ValueError):
        n = None
    if isinstance(ordinal, bool) or n is None or n < 1:
        return fail("effect_selector_invalid",
                    "effect ordinal must be a positive integer (1-based card-text order), got %r" % (ordinal,))
    result["number"] = n
    entry = numbers.get(str(n))
    if not isinstance(entry, dict):
        hits = [c for c in conflicts if isinstance(c, dict) and str(c.get('number')) == str(n)]
        if hits:
            names = '/'.join(str(x) for x in (hits[0].get('effects') or []))
            return fail("effect_number_conflict",
                        "card-text effect %d maps to several engine effects (%s) in dialect %r; refusing to guess"
                        % (n, names or '?', dialect))
        unm = [u for u in unmapped if isinstance(u, dict)]
        labels = ', '.join(str(u.get('lua_effect') or '?') for u in unm[:8]) or 'none'
        return fail("effect_number_missing",
                    "card contract has no mapping for card-text effect %d in dialect %r (mapped: %s; unmapped script effects: %s)"
                    % (n, dialect, ','.join(str(x) for x in all_numbers) or 'none', labels))

    engine_id = _entry_engine_id(entry, prefer_engine_id)
    valid_int = isinstance(engine_id, int) and not isinstance(engine_id, bool)
    valid_str = isinstance(engine_id, str) and bool(engine_id)
    if not (valid_int or valid_str):
        return fail("effect_desc_unresolved",
                    "card-text effect %d resolves to no usable engine id in dialect %r (got %r)"
                    % (n, dialect, engine_id))
    mode = str(entry.get('mode') or '')
    result.update({
        "ok": True,
        "engine_id": engine_id,
        "mode": mode,
        "trigger": mode in TRIGGER_MODES,
        "forced": entry.get("forced") if isinstance(entry.get("forced"), bool) else None,
        "lua_effect": entry.get("lua_effect"),
        "message": "effect %d -> engine_id %r (%s, %s)" % (n, engine_id, mode or "unknown", dialect),
    })
    return result


def canonical_sha256(flow_doc):
    """sha256 of the canonical JSON serialization (transport decoration excluded)."""
    data = json.dumps(flow_doc, sort_keys=True, separators=(',', ':'),
                      ensure_ascii=False).encode('utf-8')
    return hashlib.sha256(data).hexdigest()


def decorate_flow(doc, contracts, *, dialect='ocgcore-fluoro', ordinal_field='effect'):
    """Return ``(decorated_copy, report)``; the input ``doc`` is never mutated.

    Only a transport copy gets decoration.  ``contracts`` maps card_id ->
    effect_numbers block (or a callable card_id -> block); data is BYO.  A
    chain step with an ordinal selector that cannot be resolved gets
    ``effect_unresolved=<reason>`` and stays unmatchable (fail closed).
    """
    decorated = copy.deepcopy(doc)
    report = {"dialect": dialect, "decorated": 0, "unresolved": []}

    def lookup(card_id):
        if callable(contracts):
            return contracts(card_id)
        if isinstance(contracts, dict):
            return contracts.get(card_id)
        return None

    def unresolved(step, path, cid, ordinal, reason):
        step["effect_unresolved"] = reason
        report["unresolved"].append({"path": path, "card_id": cid, "ordinal": ordinal, "reason": reason})

    def visit_step(step, path):
        if not isinstance(step, dict):
            return
        if step.get('op') == 'chain' and ordinal_field in step:
            if not any(k in step for k in ('effect_engine_id', 'effect_desc', 'effect_unresolved')):
                cid = step.get('card_id')
                ordinal = step.get(ordinal_field)
                if not isinstance(cid, int) or isinstance(cid, bool):
                    unresolved(step, path, cid, ordinal, 'effect_number_card_unknown')
                else:
                    resolved = resolve_effect(lookup(cid), ordinal, dialect)
                    if resolved.get('ok'):
                        eid = resolved['engine_id']
                        step['effect_engine_id'] = eid
                        step['effect_dialect'] = dialect
                        step['effect_trigger'] = bool(resolved.get('trigger'))
                        step['effect_engine_ids'] = list(resolved.get('all_engine_ids') or [])
                        if isinstance(eid, int) and not isinstance(eid, bool):
                            step['effect_desc'] = eid
                        if all(isinstance(x, int) and not isinstance(x, bool)
                               for x in (resolved.get('all_engine_ids') or [])):
                            step['effect_descs'] = list(resolved.get('all_engine_ids') or [])
                        report["decorated"] += 1
                    else:
                        unresolved(step, path, cid, ordinal, resolved.get('reason') or 'unresolved')
        for key in ("follow", "then", "else", "steps", "pre_steps", "default"):
            walk(step.get(key), path + '.' + key)
        cases = step.get('cases')
        if isinstance(cases, list):
            for i, case in enumerate(cases):
                if isinstance(case, dict):
                    walk(case.get('steps'), '%s.cases[%d].steps' % (path, i))

    def walk(steps, path):
        if not isinstance(steps, list):
            return
        for i, step in enumerate(steps):
            visit_step(step, '%s[%d]' % (path, i))

    if isinstance(decorated, dict):
        walk(decorated.get('steps'), 'steps')
        defs = decorated.get('defs')
        if isinstance(defs, dict):
            for name, dv in defs.items():
                if isinstance(dv, dict):
                    walk(dv.get('steps'), 'defs.%s.steps' % name)
    return decorated, report
