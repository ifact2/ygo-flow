# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
# -*- coding: utf-8 -*-
"""Compile-time `spsummon` declaration macro (RFC 20270101) — Python only.

The macro is parsed by flow_text into a temporary node
    {"op": "spsummon", "card": "…" | "card_id": 123, "follow": [ … ]}
and is expanded (before flow.validate_flow / dryrun / install) into the
existing canonical ops (select_card / place / effect_yes / effect_no / chain /
chain_pass).  Runtime (flow.py, TS dryrun, sidecar) never sees the macro.

Engine-guided expansion (the only installable form):
  * one snapshot is fetched and reused for all candidate dryruns;
  * candidate dimensions are small: absorb the SpecialSummon target select_card
    or not, keep the declared block `place` or not, answer the trigger window
    as effect_yes+chain / effect_yes+inline body / plain chain / effect_no /
    chain_pass / nothing;
  * each candidate is dry-run in conservative mode (optimistic_unknown=False);
  * a candidate is accepted only when the whole flow compiles, introduces no
    optimistic assumption and every macro-derived step actually executed;
  * two accepted candidates whose executed trace differs => ambiguous;
  * attempts/time are bounded (YGO_SPSUMMON_MAX_EXPANSION_ATTEMPTS default 8,
    YGO_SPSUMMON_EXPANSION_BUDGET_MS default 4000).

Without a snapshot only a static preview is produced (verified=False);
submission/install must reject it with spsummon_unverified.

The legacy flat gate (authoring sources only, never canonical library flows)
rejects select_card/chain/effect_* sequences that this macro can express with
engine (or contract) proof and emits an actionable rewrite suggestion.
"""
import copy
import hashlib
import json
import re
import time

from . import core_dryrun

MACRO_OP = 'spsummon'
MACRO_OPS = frozenset((MACRO_OP,))
_LIST_KEYS = ('follow', 'then', 'else', 'steps')
_BODY_OPS = frozenset(('place', 'chain', 'chain_pass', 'effect_yes', 'effect_no'))
_TRIGGER_OPS = frozenset(('chain', 'chain_pass', 'effect_yes', 'effect_no'))
_CHAIN_EFFECT_OPS = frozenset(('effect_yes', 'effect_no'))

# ---------------------------------------------------------------------------
# line_map helpers / in-process expansion line-map registry
# ---------------------------------------------------------------------------
# engine error annotation (flow_locate.annotate_errors) re-parses the authoring
# SOURCE text; for a macro source that gives paths of the unexpanded doc.  The
# expansion registers its remapped line_map keyed by (source text sha, expanded
# doc sha) so annotation of engine errors lands on the original macro/body line.
_LINE_MAP_CACHE = {}
_LINE_MAP_CACHE_MAX = 64


def _text_sha(text):
    if not isinstance(text, str):
        return ''
    try:
        return hashlib.sha256(text.encode('utf-8')).hexdigest()
    except Exception:
        return ''


def doc_sha(doc):
    try:
        return hashlib.sha256(json.dumps(doc, sort_keys=True, ensure_ascii=False
                                          ).encode('utf-8')).hexdigest()
    except Exception:
        return ''


def register_line_map(text, doc, line_map):
    if not isinstance(line_map, dict) or not line_map:
        return
    sha = _text_sha(text)
    dsha = doc_sha(doc)
    if not sha or not dsha:
        return
    _LINE_MAP_CACHE[(sha, dsha)] = line_map
    if len(_LINE_MAP_CACHE) > _LINE_MAP_CACHE_MAX:
        for k in list(_LINE_MAP_CACHE.keys())[:-_LINE_MAP_CACHE_MAX]:
            _LINE_MAP_CACHE.pop(k, None)


def cached_line_map(text, doc):
    sha = _text_sha(text)
    dsha = doc_sha(doc)
    if not sha or not dsha:
        return None
    lm = _LINE_MAP_CACHE.get((sha, dsha))
    return lm if isinstance(lm, dict) and lm else None


def lookup_loc(line_map, path):
    """1-based (line, column) for a path, walking up like flow_text.lookup_location."""
    if not isinstance(line_map, dict) or not isinstance(path, str):
        return None
    p = path
    while p:
        loc = line_map.get(p)
        if isinstance(loc, (tuple, list)) and loc:
            return int(loc[0]), (int(loc[1]) if len(loc) > 1 else 1)
        if isinstance(loc, int):
            return int(loc), 1
        if p.endswith(']') and '[' in p:
            p = p[:p.rfind('[')]
        elif '.' in p:
            p = p.rsplit('.', 1)[0]
        else:
            break
    return None


def _snippet(text, line):
    try:
        lines = str(text or '').splitlines()
        if 1 <= int(line) <= len(lines):
            return lines[int(line) - 1].strip()[:200]
    except Exception:
        pass
    return ''


def _mkerr(code, message, path=None, line_map=None, text=None, **extra):
    out = {'code': code, 'message': message, 'reason': message, 'path': path}
    loc = lookup_loc(line_map, path) if path else None
    if loc:
        out['line'] = loc[0]
        out['column'] = loc[1]
        out['snippet'] = _snippet(text, loc[0])
        if not str(message).startswith('第 '):
            out['message'] = '第 %d 行第 %d 列：%s' % (loc[0], loc[1], message)
            out['reason'] = message
    for k, v in extra.items():
        if v is not None:
            out[k] = v
    return out


def _mkwarn(code, message, path=None, line_map=None, text=None, **extra):
    out = _mkerr(code, message, path, line_map, text, **extra)
    return out


# ---------------------------------------------------------------------------
# traversal
# ---------------------------------------------------------------------------
def _child_lists(step):
    for key in _LIST_KEYS:
        v = step.get(key)
        if isinstance(v, list):
            yield key, None, v
    if step.get('op') == 'branch' and isinstance(step.get('cases'), list):
        for ci, case in enumerate(step['cases']):
            if isinstance(case, dict) and isinstance(case.get('steps'), list):
                yield 'cases', ci, case['steps']


def iter_macro_nodes(steps=None, path='steps', _action=None):
    """Yield (path, step) for macro-shaped `spsummon` nodes.

    2027-01-01 rename: the macro op is now `spsummon`, which collides with the
    primitive select_idle special summon.  A macro is only a `spsummon` inside
    an enclosing activate/chain (its effect{} / follow); a top-level (or
    control-flow) `spsummon` is the primitive and is NOT a macro.
    """
    for i, st in enumerate(steps or []):
        if not isinstance(st, dict):
            continue
        p = '%s[%d]' % (path, i)
        if st.get('op') == MACRO_OP and _action is not None:
            yield p, st
        nxt = st if st.get('op') in ('activate', 'chain') else _action
        for key, ci, child in _child_lists(st):
            if ci is None:
                for item in iter_macro_nodes(child, p + '.' + key, nxt):
                    yield item
            else:
                for item in iter_macro_nodes(child, '%s.cases[%d].steps' % (p, ci), nxt):
                    yield item


def has_macros(doc):
    if not isinstance(doc, dict):
        return False
    for _ in iter_macro_nodes(doc.get('steps') or []):
        return True
    return False


def macro_paths(doc):
    if not isinstance(doc, dict):
        return []
    return [p for p, _ in iter_macro_nodes(doc.get('steps') or [])]


def assert_no_macros(doc):
    """Return the macro paths still present (empty list = clean)."""
    return macro_paths(doc)


def _walk_with_action(steps, path, action, out):
    for i, st in enumerate(steps or []):
        if not isinstance(st, dict):
            continue
        p = '%s[%d]' % (path, i)
        if st.get('op') == MACRO_OP:
            out.append((p, st, action))
        nxt = st if st.get('op') in ('activate', 'chain') else action
        for key, ci, child in _child_lists(st):
            if ci is None:
                _walk_with_action(child, p + '.' + key, nxt, out)
            else:
                _walk_with_action(child, '%s.cases[%d].steps' % (p, ci), nxt, out)


def macro_contexts(doc):
    """[(macro path, macro node, nearest enclosing activate/chain step)]"""
    out = []
    if isinstance(doc, dict):
        _walk_with_action(doc.get('steps') or [], 'steps', None, out)
    return out


# ---------------------------------------------------------------------------
# card identity helpers
# ---------------------------------------------------------------------------
def _db_get(card_db, cid):
    if card_db is None or cid is None:
        return None
    try:
        return card_db.get(int(cid))
    except Exception:
        return None


def _db_by_name(card_db, name):
    if card_db is None or not name:
        return None
    try:
        return card_db.by_name(str(name))
    except Exception:
        return None


def _db_by_name_all(card_db, name):
    if card_db is None or not name:
        return []
    fn = getattr(card_db, 'by_name_all', None)
    if fn is None:
        return []
    try:
        return list(fn(str(name)) or [])
    except Exception:
        return []


def _card_identity(sel, card_db, strict=True, allow_multi=False):
    """Resolve a step's card selector to (cid, name, error_code).

    allow_multi=True is for advisory lookups (outer action card contract):
    alternate-art ids share a name and the same wording; take the first.
    The macro target itself keeps strict ambiguity detection (RFC: same-name
    multiple ids require an explicit card id).
    """
    if not isinstance(sel, dict):
        return None, None, None
    cid = sel.get('card_id')
    name = sel.get('card')
    if cid is not None:
        if isinstance(cid, bool) or not isinstance(cid, int):
            return None, None, 'bad_card_id'
        info = _db_get(card_db, cid)
        if info and not name:
            name = info.get('name')
        return int(cid), (name or (info or {}).get('name')), None
    if isinstance(name, str) and name:
        allc = _db_by_name_all(card_db, name)
        if len(allc) > 1 and not allow_multi:
            return None, name, 'ambiguous'
        info = allc[0] if allc else _db_by_name(card_db, name)
        if info:
            return int(info.get('id')), name, None
        if card_db is not None and strict:
            return None, name, 'unknown'
        return None, name, None
    return None, None, 'missing'


def _selector_for(cid, name):
    if cid is not None:
        return {'card_id': int(cid)}
    return {'card': name}


# ---------------------------------------------------------------------------
# static node validation
# ---------------------------------------------------------------------------
def _validate_node(node, path, card_db, line_map, text, warnings=None):
    errors = []
    name = node.get('card')
    cid = node.get('card_id')
    if cid is None and not name:
        errors.append(_mkerr('text_spsummon_missing_card',
                             'spsummon 必须写具体卡：spsummon <整数卡号|完整卡名> { ... }（或 card_id=<整数> / card="<卡名>"）；'                             '不能是空/通配/列表。不知道召谁时用普通 select_card 写法。',
                             path, line_map, text))
        return errors, {'cid': None, 'name': None}
    if cid is not None and (isinstance(cid, bool) or not isinstance(cid, int)):
        errors.append(_mkerr('text_spsummon_card_invalid',
                             'spsummon 的卡号必须是整数', path, line_map, text))
        return errors, {'cid': None, 'name': name}
    if cid is None:
        allc = _db_by_name_all(card_db, name)
        if len(allc) > 1:
            ids = [c.get('id') for c in allc]
            errors.append(_mkerr('text_spsummon_card_ambiguous',
                                 '卡名 %r 在卡库中对应多张卡 %s；请改用整数卡号（spsummon <卡号>）' % (name, ids),
                                 path, line_map, text, candidates=ids))
            return errors, {'cid': None, 'name': name}
        info = allc[0] if allc else _db_by_name(card_db, name)
        if info:
            cid = int(info.get('id'))
            name = info.get('name') or name
        elif card_db is not None:
            errors.append(_mkerr('text_spsummon_card_unknown',
                                 '卡名 %r 在卡库中查不到；请改用精确卡名或整数卡号（card_id）' % (name,),
                                 path, line_map, text))
            return errors, {'cid': None, 'name': name}
    else:
        info = _db_get(card_db, cid)
        if info and not name:
            name = info.get('name')
    follow = node.get('follow')
    if follow is None:
        follow = []
    if not isinstance(follow, list):
        errors.append(_mkerr('text_spsummon_bad_body',
                             'spsummon 的块体必须是语句序列', path, line_map, text))
        return errors, {'cid': cid, 'name': name}
    places = 0
    has_pass = False
    has_other_trigger = False
    for j, st in enumerate(follow):
        bp = '%s.follow[%d]' % (path, j)
        if not isinstance(st, dict):
            errors.append(_mkerr('text_spsummon_bad_body',
                                 'spsummon 块内只能是 place / pass / effect_yes / effect_no / chain <目标卡> { ... }',
                                 bp, line_map, text))
            continue
        op = st.get('op')
        if op not in _BODY_OPS:
            errors.append(_mkerr('spsummon_scope_violation',
                                 'spsummon 块内只允许 place / pass / effect_yes / effect_no / chain <被召唤卡> { effect { ... } }；'                                 '%s 等步骤属于被召唤卡效果的结算，请写进 chain <被召唤卡> 的 effect{} 里（外层特召源自己的步骤写在宏外面/宏之前）' % (op,),
                                 bp, line_map, text, op=op))
            continue
        if op == 'place':
            places += 1
        elif op == 'chain_pass':
            has_pass = True
        elif op in _CHAIN_EFFECT_OPS:
            has_other_trigger = True
        elif op == 'chain':
            has_other_trigger = True
            ccid, cname, cerr = _card_identity(st, card_db)
            if cerr == 'missing':
                errors.append(_mkerr('spsummon_scope_violation',
                                     'spsummon 块内的 chain 必须写明与宏相同的被召唤卡（chain <被召唤卡> { effect { ... } }）',
                                     bp, line_map, text))
            elif cid is not None and ccid is not None and int(ccid) != int(cid):
                errors.append(_mkerr('spsummon_scope_violation',
                                     '块内 chain 的卡 %r 不是宏声明的被召唤卡 %r；块内只回答被召唤卡自己的登场诱发/效果，其他卡的步骤请用显式通用写法' % (cname, name),
                                     bp, line_map, text, expected=name, got=cname))
            elif cid is None and ccid is not None:
                cid = int(ccid)
            elif name and cname and cid is None and ccid is None and str(name) != str(cname):
                # no card_db context: identical literal names only
                errors.append(_mkerr('spsummon_scope_violation',
                                     '块内 chain 的卡 %r 不是宏声明的被召唤卡 %r；块内只回答被召唤卡自己的登场诱发/效果' % (cname, name),
                                     bp, line_map, text, expected=name, got=cname))
    if places > 1:
        errors.append(_mkerr('text_spsummon_place_duplicate',
                             'spsummon 块内只能写一条 place 落位步骤（落位是声明，不是多次断言）',
                             path, line_map, text))
    if has_pass and has_other_trigger:
        errors.append(_mkerr('text_spsummon_contradiction',
                             'pass 表示不发动全部可选登场诱发，不能与 chain/effect_yes/effect_no 同写；要发动就别写 pass（显式 effect_no 也不能与 pass 同写）',
                             path, line_map, text))
    if errors:
        return errors, {'cid': cid, 'name': name}
    return errors, {'cid': cid, 'name': name}


# ---------------------------------------------------------------------------
# expansion variants and rebuild
# ---------------------------------------------------------------------------
def _body_parts(node):
    follow = node.get('follow') if isinstance(node.get('follow'), list) else []
    chains = [(j, s) for j, s in enumerate(follow) if isinstance(s, dict) and s.get('op') == 'chain']
    explicit = [(j, s) for j, s in enumerate(follow)
                if isinstance(s, dict) and s.get('op') in _CHAIN_EFFECT_OPS]
    places = [(j, s) for j, s in enumerate(follow) if isinstance(s, dict) and s.get('op') == 'place']
    passes = [(j, s) for j, s in enumerate(follow)
              if isinstance(s, dict) and s.get('op') == 'chain_pass']
    return follow, chains, explicit, places, passes


def _macro_variants(node):
    follow, chains, explicit, places, passes = _body_parts(node)
    has_place = bool(places)
    decline = bool(passes) or (not chains and not explicit)
    out = []
    # Ordering: absorb target select / keep declared place first (the common
    # declaration), then walk the trigger-window shapes so the attempt budget
    # explores all runtime prompt shapes before dropping steps.
    if decline:
        for sel in (True, False):
            for keep_place in ((True, False) if has_place else (False,)):
                for answer in ('effect_no', 'chain_pass', None):
                    out.append({'select': sel, 'place': keep_place, 'answer': answer,
                                'synth_yes': False, 'inline': []})
        return out
    n = len(chains)
    masks = list(range(1 << n))
    # Prefer inlining the chain (trigger activated without a select_chain
    # window) before keeping an explicit chain step; then by mask value.
    masks.sort(key=lambda m: (-bin(m).count('1'), m))
    for sel in (True, False):
        for keep_place in ((True, False) if has_place else (False,)):
            for mask in masks:
                inline = [bool(mask & (1 << k)) for k in range(n)]
                for synth in ((True, False) if (chains and not explicit) else (False,)):
                    out.append({'select': sel, 'place': keep_place, 'answer': None,
                                'synth_yes': synth, 'inline': inline})
    return out


def _variant_label(opt):
    if opt.get('answer') is not None or (opt.get('answer') is None and not opt.get('synth_yes')
                                        and not any(opt.get('inline') or [])):
        pass
    parts = ['select_card' if opt.get('select') else 'no_select_card',
             'place' if opt.get('place') else 'no_place']
    if opt.get('answer') is not None:
        parts.append(str(opt['answer']))
    elif opt.get('synth_yes'):
        parts.append('effect_yes' + ('+' + '|'.join('inline' if x else 'chain' for x in opt.get('inline') or [])))
    elif opt.get('inline'):
        parts.append('+' .join('inline' if x else 'chain' for x in opt.get('inline') or []))
    return '/'.join(parts)


def _rebuild_step(step, old_path, new_path, choices, card_db, old_line_map, new_line_map,
                  text, collector, macro_steps, src_meta, path_meta=None, macro_old=None,
                  synth=False):
    if collector is not None:
        collector.append(new_path)
    if path_meta is not None:
        path_meta[new_path] = {'macro': macro_old, 'origin': old_path,
                               'op': step.get('op'), 'synth': bool(synth)}
    out = {}
    for k, v in step.items():
        if k in _LIST_KEYS and isinstance(v, list):
            out[k] = _rebuild_list(v, old_path + '.' + k, new_path + '.' + k, choices,
                                   card_db, old_line_map, new_line_map, text,
                                   collector, macro_steps, src_meta, path_meta, macro_old)
        elif k == 'cases' and isinstance(v, list):
            ncases = []
            for ci, case in enumerate(v):
                if isinstance(case, dict) and isinstance(case.get('steps'), list):
                    nc = dict(case)
                    nc['steps'] = _rebuild_list(case['steps'], '%s.cases[%d].steps' % (old_path, ci),
                                                '%s.cases[%d].steps' % (new_path, ci), choices,
                                                card_db, old_line_map, new_line_map, text,
                                                collector, macro_steps, src_meta, path_meta,
                                                macro_old)
                    ncases.append(nc)
                else:
                    ncases.append(copy.deepcopy(case))
            out['cases'] = ncases
        elif k in ('opponent_plan',):
            out[k] = copy.deepcopy(v)
        else:
            out[k] = copy.deepcopy(v) if isinstance(v, (list, dict)) else v
    return out


def _expand_entries(node, old_path, opt, info, card_db):
    """Return [(kind, step, old_origin_path)] for one macro variant."""
    follow, chains, explicit, places, passes = _body_parts(node)
    sel = _selector_for(info.get('cid'), info.get('name'))
    entries = []
    if opt.get('select'):
        st = {'op': 'select_card'}
        st.update(sel)
        entries.append(('synth', st, old_path))
    if opt.get('place'):
        for j, s in places:
            entries.append(('copy', copy.deepcopy(s), '%s.follow[%d]' % (old_path, j)))
    if opt.get('answer') is not None:
        entries.append(('synth', {'op': opt['answer']}, old_path))
        return entries
    if opt.get('answer') is None and not chains and not explicit:
        return entries
    chain_slot = 0
    yes_inserted = False
    for j, s in enumerate(follow):
        if not isinstance(s, dict):
            continue
        op = s.get('op')
        if op == 'place' or op == 'chain_pass':
            continue
        if op in _CHAIN_EFFECT_OPS:
            entries.append(('copy', copy.deepcopy(s), '%s.follow[%d]' % (old_path, j)))
            continue
        if op == 'chain':
            if opt.get('synth_yes') and not yes_inserted:
                entries.append(('synth', {'op': 'effect_yes'}, old_path))
                yes_inserted = True
            _inl = opt.get('inline') or []
            inl = bool(_inl[chain_slot]) if chain_slot < len(_inl) else False
            chain_slot += 1
            if inl:
                body = s.get('follow') if isinstance(s.get('follow'), list) else []
                for t, b in enumerate(body):
                    if isinstance(b, dict):
                        entries.append(('inline', copy.deepcopy(b),
                                        '%s.follow[%d].follow[%d]' % (old_path, j, t)))
            else:
                entries.append(('keep', copy.deepcopy(s), '%s.follow[%d]' % (old_path, j)))
    return entries


def _rebuild_list(steps, old_base, new_base, choices, card_db, old_line_map,
                  new_line_map, text, collector, macro_steps, src_meta,
                  path_meta=None, macro_old=None):
    out = []
    for i, st in enumerate(steps or []):
        old_path = '%s[%d]' % (old_base, i)
        if not isinstance(st, dict):
            out.append(st)
            continue
        if st.get('op') == MACRO_OP:
            opt = choices.get(old_path) or {}
            info = src_meta.get(old_path) or {}
            entries = _expand_entries(st, old_path, opt, info, card_db)
            mine = []
            macro_loc = lookup_loc(old_line_map, old_path)
            for kind, step, origin in entries:
                new_path = '%s[%d]' % (new_base, len(out))
                if kind in ('synth', 'copy'):
                    out.append(step)
                    mine.append(new_path)
                    if collector is not None:
                        collector.append(new_path)
                    if path_meta is not None:
                        path_meta[new_path] = {'macro': old_path, 'origin': origin,
                                               'op': step.get('op'), 'synth': kind == 'synth'}
                else:
                    out.append(_rebuild_step(step, origin, new_path, choices, card_db,
                                             old_line_map, new_line_map, text,
                                             mine, macro_steps, src_meta, path_meta,
                                             old_path, False))
                loc = lookup_loc(old_line_map, origin) or macro_loc
                if loc and new_line_map is not None:
                    new_line_map[new_path] = loc
            macro_steps[old_path] = list(mine)
            if opt:
                macro_steps.setdefault('_chosen', {})[old_path] = opt
        else:
            new_path = '%s[%d]' % (new_base, len(out))
            out.append(_rebuild_step(st, old_path, new_path, choices, card_db,
                                     old_line_map, new_line_map, text,
                                     collector, macro_steps, src_meta, path_meta,
                                     macro_old, False))
            loc = lookup_loc(old_line_map, old_path)
            if loc and new_line_map is not None:
                new_line_map[new_path] = loc
    return out


def _rebuild_doc(doc, choices, src_meta, card_db, old_line_map, text):
    new_line_map = {} if isinstance(old_line_map, dict) else None
    macro_steps = {}
    path_meta = {}
    new_doc = copy.deepcopy(doc)
    new_doc['steps'] = _rebuild_list(doc.get('steps') or [], 'steps', 'steps', choices,
                                     card_db, old_line_map, new_line_map, text,
                                     None, macro_steps, src_meta, path_meta, None)
    return new_doc, new_line_map, macro_steps, path_meta


# ---------------------------------------------------------------------------
# static preview expansion
# ---------------------------------------------------------------------------
def expand_static(doc, card_db=None, text=None, line_map=None, warnings=None):
    """No-snapshot preview expansion (verified=False, never installable)."""
    warnings = list(warnings or [])
    macros = macro_contexts(doc)
    if not macros:
        return {'ok': True, 'doc': doc, 'line_map': line_map, 'verified': False,
                'errors': [], 'warnings': warnings, 'macro_expansion': None}
    errors = []
    src_meta = {}
    choices = {}
    for path, node, _action in macros:
        errs, info = _validate_node(node, path, card_db, line_map, text, warnings)
        errors.extend(errs)
        src_meta[path] = info
        if not errs:
            variants = _macro_variants(node)
            choices[path] = variants[0] if variants else {'select': True, 'place': False,
                                                          'answer': None, 'synth_yes': False, 'inline': []}
    if errors:
        return {'ok': False, 'doc': None, 'line_map': None, 'verified': False,
                'errors': errors, 'warnings': warnings, 'macro_expansion': None}
    try:
        new_doc, new_line_map, macro_steps, _pm = _rebuild_doc(doc, choices, src_meta, card_db,
                                                               line_map, text)
    except Exception as exc:
        return {'ok': False, 'doc': None, 'line_map': None, 'verified': False,
                'errors': [_mkerr('spsummon_unresolved',
                                  '宏静态预览展开失败: %s' % (type(exc).__name__,), None, line_map, text)],
                'warnings': warnings, 'macro_expansion': None}
    warn = _mkwarn('spsummon_static_preview',
                   'spsummon 当前只是无快照静态预览展开（未由真实引擎确认 prompt 序列），'
                   '不能提交/安装；请在有当前对局快照的 compile/dryrun 中验证，或改用显式 '
                   'select_card/place/effect_*/chain 写法', None, None, None)
    warnings.append(warn)
    for path, node, _action in macros:
        loc = lookup_loc(line_map, path)
        if loc:
            warn2 = dict(warn)
            warn2['path'] = path
            warn2['line'] = loc[0]
            warn2['column'] = loc[1]
            warn2['snippet'] = _snippet(text, loc[0])
            warnings.append(warn2)
            break
    if isinstance(new_line_map, dict):
        register_line_map(text, new_doc, new_line_map)
    evidence = {'schema': 'ygo-spsummon-macro-expansion/1', 'verified': False,
                'strategy': 'static_preview', 'attempts': 0, 'needs_engine': True,
                'chosen': {p: {'variant': _variant_label(choices[p]),
                               'steps': macro_steps.get(p)} for p in choices},
                'warnings': ['spsummon_static_preview']}
    return {'ok': True, 'doc': new_doc, 'line_map': new_line_map, 'verified': False,
            'errors': [], 'warnings': warnings, 'macro_expansion': evidence}


# ---------------------------------------------------------------------------
# contract helpers (advisory only; the real engine is authoritative)
# ---------------------------------------------------------------------------
def _load_contract(cid):
    if cid is None:
        return None
    try:
        from . import card_contracts as _cc
        return _cc.load_contract(int(cid))
    except (TypeError, ValueError):
        return None


def _contract_summary(cid):
    c = _load_contract(cid)
    base = {'known': False, 'complete': False, 'calibrated': False,
            'special_summon': False, 'special_summon_targets': 0,
            'special_summon_places': 0, 'multi_target': False,
            'summon_triggers': [], 'trigger_count': 0, 'trigger_optional': None}
    if not isinstance(c, dict):
        return base
    ex = c.get('extraction') or {}
    cal = c.get('calibration') or {}
    targets, places, metas, trig = [], [], [], []
    for p in (c.get('prompts') or []):
        if not isinstance(p, dict):
            continue
        pn = p.get('prompt')
        if pn == 'select_card' and (p.get('special_summon_target')
                                    or p.get('hint') == 'HINTMSG_SPSUMMON'):
            targets.append(p)
        if pn == 'select_place' and (p.get('special_summon_place')
                                     or str(p.get('api') or '').startswith('Duel.SpecialSummon')):
            places.append(p)
    for t in (c.get('timings') or []):
        if not isinstance(t, dict):
            continue
        if t.get('spsummon'):
            metas.append(t)
        if 'EVENT_SPSUMMON_SUCCESS' in (t.get('events') or []):
            trig.append(t)
    multi = any(isinstance(t.get('max'), int) and not isinstance(t.get('max'), bool)
                and t.get('max') > 1 for t in targets)
    optional = None
    if trig:
        optional = not any(t.get('forced') is True for t in trig)
    out = dict(base)
    out.update({'known': True,
                'complete': str(ex.get('status') or '') == 'complete',
                'calibrated': bool(str(cal.get('status') or '') in ('verified', 'calibrated', 'complete')
                                   or cal.get('calibrated')),
                'special_summon': bool(targets or places or metas),
                'special_summon_targets': len(targets),
                'special_summon_places': len(places),
                'multi_target': bool(multi),
                'summon_triggers': [t.get('effect') for t in trig],
                'trigger_count': len(trig),
                'trigger_optional': optional})
    return out


def _outer_contract(action, card_db):
    ocid, oname, _ = (_card_identity(action or {}, card_db, allow_multi=True)
                      if action else (None, None, None))
    return ocid, oname, _contract_summary(ocid)


def _contract_checks(macros, outer_actions, src_meta, card_db, line_map, text,
                     strict, evidence):
    errors, warnings = [], []
    for path, node, action in macros:
        info = src_meta.get(path) or {}
        ocid, oname, outer = _outer_contract(action, card_db)
        target = _contract_summary(info.get('cid'))
        evidence['contract_check'][path] = {
            'outer_card': oname or ocid,
            'target_card': info.get('name') or info.get('cid'),
            'outer': {k: outer.get(k) for k in ('known', 'complete', 'calibrated', 'special_summon', 'multi_target')},
            'target': {k: target.get(k) for k in ('known', 'complete', 'calibrated', 'trigger_count', 'trigger_optional')},
        }
        if outer.get('known') and outer.get('complete') and not outer.get('special_summon'):
            msg = ('契约显示外层 %s 的效果没有效果特殊召唤目标/落位 prompt，但声明了 spsummon %s；契约仅辅助，若真实引擎可展开以引擎为准' % (oname or ocid, info.get('name') or info.get('cid')))
            if strict and outer.get('calibrated'):
                errors.append(_mkerr('spsummon_contract_mismatch', msg, path, line_map, text))
            else:
                warnings.append(_mkwarn('spsummon_contract_mismatch', msg, path, line_map, text))
        if not outer.get('known') or not outer.get('complete'):
            warnings.append(_mkwarn('spsummon_contract_unverified',
                                    '外层 %s 的卡牌契约缺失或不完整（静态提取未覆盖）；编译器不据此拒绝，以真实引擎展开为准' % (oname or ocid,),
                                    path, line_map, text))
        if outer.get('multi_target') and outer.get('complete'):
            errors.append(_mkerr('spsummon_multi_target',
                                 '契约显示外层效果的特召目标选择是多选（min/max>1）：spsummon v1 只吸收单目标；请改用显式 select_card [..] count=N + place + 各自 chain 的通用写法',
                                 path, line_map, text))
        if target.get('known') and target.get('complete') and target.get('trigger_count', 0) <= 0:
            warnings.append(_mkwarn('spsummon_contract_mismatch',
                                    '契约未发现 %s 的特殊召唤成功诱发；若引擎仍问登场触发窗口，宏会按声明处理（引擎为准）' % (info.get('name') or info.get('cid'),),
                                    path, line_map, text))
    return errors, warnings


def _trace_step_events(dr):
    out = []
    try:
        for e in ((dr.get('baseline') or {}).get('trace') or []):
            if isinstance(e, dict) and e.get('event') == 'step':
                out.append(e)
    except Exception:
        pass
    return out


def _trace_answer_events(dr):
    """Trace answers in execution order (explicit steps only).

    2027-01-01 flow.auto removed: the canonical flow has explicit steps only;
    mechanical defaults do not belong to the author's plan and never conflict
    with the macro intent.  The macro ambiguity/semantic comparison therefore
    only compares executed step answers.
    """
    out = []
    try:
        for e in ((dr.get('baseline') or {}).get('trace') or []):
            if isinstance(e, dict) and e.get('event') == 'step':
                out.append(e)
    except Exception:
        pass
    return out


def _trace_auto_answer_events(dr):
    """Engine mechanic defaults in the trace (event='auto', any prompt).

    2027-01-01 flow.auto removed: these are engine policy, not authored steps,
    and _trace_answer_events stays step-only.  The macro candidates' semantic
    signature still compares EXECUTED answers: a synthesized step and the same
    answer produced by the unconditional mechanic default are the same answer
    (otherwise the `select_card` target-select / yn variants would be reported
    as a false spsummon_ambiguous).
    """
    out = []
    try:
        for e in ((dr.get('baseline') or {}).get('trace') or []):
            if isinstance(e, dict) and e.get('event') == 'auto':
                out.append(e)
    except Exception:
        pass
    return out


def _trace_mechanic_yes_events(dr):
    """Engine mechanic defaults that answered a y/n window with yes.

    2027-01-01 flow.auto removed: these are NOT author intent (they stay out of
    _trace_answer_events / the semantic signature), but for a macro's declared
    intent ("empty block = decline", "chain = activate") the executed answer
    still matters: an unopposed yes from the mechanic default activates the
    trigger and contradicts a decline macro.
    """
    out = []
    try:
        for e in ((dr.get('baseline') or {}).get('trace') or []):
            if not isinstance(e, dict) or e.get('event') != 'auto':
                continue
            if str(e.get('prompt') or '') not in ('select_effect_yn', 'select_yesno'):
                continue
            ch = e.get('choice') or []
            if ch and str(ch[0]).strip().lower() == 'yes':
                out.append(e)
    except Exception:
        pass
    return out


def _executed_paths(dr):
    return set(str(e.get('path')) for e in _trace_step_events(dr) if e.get('path'))


def _trace_signature(dr):
    sig = []
    for e in _trace_step_events(dr):
        ch = e.get('choice')
        sig.append((str(e.get('path') or ''), str(e.get('prompt') or ''),
                    tuple(str(x) for x in (ch or []))))
    return tuple(sig)


def _semantic_signature(dr):
    """Executed answers, ignoring author-declared `place` steps.

    The same engine decision answered by an explicit `place` step or by the
    mechanical select_place default is semantically the same expansion; when
    both candidates pass we keep the declared place (variant order prefers
    keep_place) instead of reporting a false ambiguity.  Everything else
    (target select, trigger answers, body steps) must match exactly.

    2027-01-01 flow.auto removed: only explicit step answers participate (see
    _trace_answer_events); mechanical defaults are engine policy, not authored
    intent.
    """
    sig = []
    # 2027-01-01: compare executed answers in trace order.  _trace_answer_events
    # stays step-only; engine mechanic defaults (event='auto') are folded in
    # here so a synthesized step and the same mechanic-default answer match.
    for e in ((dr.get('baseline') or {}).get('trace') or []):
        if not isinstance(e, dict) or e.get('event') not in ('step', 'auto'):
            continue
        if str(e.get('prompt') or '') == 'select_place':
            continue
        ch = e.get('choice')
        _p = str(e.get('prompt') or '')
        _ch = tuple(str(x) for x in (ch or []))
        # 2027-01-02 plan-driven yn: an explicit select_chain pass (choice no)
        # is semantically identical to the mechanical pass at that window and
        # does not change game state.  With active-flow yn windows now answered
        # by an explicit plan no, the effect_no and chain_pass macro decline
        # variants both pass but one carries an extra explicit chain pass ->
        # ignore pure chain passes in the semantic signature (actual chain

        # activations still differ).
        if _p == 'select_chain' and _ch == ('no',):
            continue
        sig.append((_p, _ch))
    return tuple(sig)


def _macro_intents(macros):
    """Declaration intent of each macro block (2027-01-01 user ruling).

    `chain` = activate the summoned card's trigger (implicit yes); empty block /
    pass = do not activate.  effect_yes/effect_no written explicitly are legacy
    engine-adapter syntax and keep their explicit meaning (no extra check).
    """
    out = {}
    for path, node, _action in (macros or []):
        try:
            follow, chains, explicit, places, passes = _body_parts(node)
        except Exception:
            continue
        if explicit:
            continue
        if bool(passes) or (not chains and not explicit):
            out[path] = 'decline'
        elif chains:
            out[path] = 'activate'
    return out


def _macro_intent_conflict(dr, intents, exp_steps):
    """Return a reason when executed answers contradict the macro's DSL intent.

    * decline (empty block/pass): no y/n window may be answered yes by an
      explicit step.
    * activate (chain written): some y/n answer must be yes or the macro's chain
      step itself must have executed (chain offer) -- a chain declaration must
      not silently end up declined.

    2027-01-01 flow.auto removed: there is no author auto mapping to conflict
    with; the macro intent is the only authored intent.
    """
    if not intents:
        return None
    try:
        answers = []
        chain_paths = set()
        for p, paths in (exp_steps or {}).items():
            if str(p).startswith('_'):
                continue
            for sp in (paths or []):
                chain_paths.add(str(sp))
        for e in _trace_answer_events(dr):
            pr = str(e.get('prompt') or '')
            ch = [str(x) for x in (e.get('choice') or [])]
            if pr in ('select_effect_yn', 'select_yesno') and ch:
                answers.append(ch[0])
            if (e.get('event') == 'step' and str(e.get('op') or '') == 'chain'
                    and str(e.get('path') or '') in chain_paths):
                answers.append('chain_offer')
        if _trace_mechanic_yes_events(dr):
            answers.append('yes')
        for p, kind in intents.items():
            if kind == 'decline':
                if any(a == 'yes' for a in answers):
                    return 'decline_but_activated'
            elif kind == 'activate':
                if not any(a in ('yes', 'chain_offer') for a in answers):
                    return 'activate_but_not_activated'
        return None
    except Exception:
        return None


def _candidate_verdict(dr, macro_steps):
    if not isinstance(dr, dict):
        return {'ok': False, 'reason': 'no_result'}
    try:
        if dr.get('assumptions') or dr.get('optimistic_unknown'):
            return {'ok': False, 'reason': 'assumption_dependent'}
    except Exception:
        pass
    try:
        good = bool(core_dryrun._dryrun_result_ok(dr))
    except Exception:
        good = bool(dr.get('ok'))
    if not good:
        res_errs = []
        try:
            res_errs = core_dryrun.resolution_errors(dr) or []
        except Exception:
            res_errs = []
        if res_errs:
            return {'ok': False, 'reason': 'pending', 'errors': list(dr.get('errors') or []),
                    'resolution_errors': res_errs}
        return {'ok': False, 'reason': 'error', 'errors': list(dr.get('errors') or [])}
    ex = _executed_paths(dr)
    missing = []
    for p, paths in (macro_steps or {}).items():
        if str(p).startswith('_'):
            continue
        for sp in (paths or []):
            if sp not in ex:
                missing.append(sp)
    if missing:
        return {'ok': False, 'reason': 'unexecuted', 'unexecuted': missing}
    return {'ok': True, 'reason': ''}


def expand_with_engine(settings, se, doc, *, text=None, line_map=None, snapshot=None,
                       card_db=None, max_attempts=None, budget_ms=None,
                       snapshot_sha=None, source_path=None):
    """Bounded engine-guided expansion on ONE snapshot (see module docstring)."""
    t0 = time.time()
    se = se if isinstance(se, dict) else {}
    evidence = {'schema': 'ygo-spsummon-macro-expansion/1', 'verified': False,
                'attempts': 0, 'chosen': {}, 'warnings': [], 'contract_check': {},
                'snapshot_sha': snapshot_sha, 'strategy': 'engine' if snapshot is not None else 'fetch',
                'source_path': source_path}
    macros = macro_contexts(doc)
    if not macros:
        evidence['verified'] = True
        return {'ok': True, 'doc': doc, 'line_map': line_map, 'verified': True,
                'errors': [], 'warnings': [], 'macro_expansion': evidence,
                'needs_engine': False}
    if card_db is None:
        try:
            from . import flow as _flow_engine
            wdb = getattr(settings, 'windbot_db', '') if settings is not None else ''
            if wdb:
                card_db = _flow_engine.CardDB(wdb)
        except Exception:
            card_db = None
    try:
        max_attempts = int(max_attempts if max_attempts is not None else
                           (getattr(settings, 'spsummon_max_expansion_attempts', 8) if settings is not None else 8))
    except Exception:
        max_attempts = 8
    try:
        budget_ms = float(budget_ms if budget_ms is not None else
                          (getattr(settings, 'spsummon_expansion_budget_ms', 4000) if settings is not None else 4000))
    except Exception:
        budget_ms = 4000.0
    max_attempts = max(1, min(32, max_attempts))
    budget_ms = max(200.0, min(60000.0, budget_ms))
    evidence['max_attempts'] = max_attempts
    evidence['budget_ms'] = budget_ms
    strict = bool(getattr(settings, 'spsummon_contract_strict', False)) if settings is not None else False
    errors, warnings = [], []
    src_meta = {}
    for path, node, _action in macros:
        errs, info = _validate_node(node, path, card_db, line_map, text)
        errors.extend(errs)
        src_meta[path] = info
    if errors:
        evidence['errors'] = len(errors)
        return {'ok': False, 'doc': None, 'line_map': None, 'verified': False,
                'errors': errors, 'warnings': warnings, 'macro_expansion': evidence,
                'needs_engine': False}
    cerrs, cwarns = _contract_checks(macros, {p: a for p, _n, a in macros}, src_meta,
                                      card_db, line_map, text, strict, evidence)
    errors.extend(cerrs)
    warnings.extend(cwarns)
    if errors:
        return {'ok': False, 'doc': None, 'line_map': None, 'verified': False,
                'errors': errors, 'warnings': warnings, 'macro_expansion': evidence,
                'needs_engine': False}
    snap = snapshot
    if snap is None:
        room = str(se.get('room') or '')
        name = str(se.get('name') or '').strip()
        if settings is not None and room and name and core_dryrun.configured(settings):
            try:
                snap = core_dryrun.fetch_snapshot(settings, room, name)
            except Exception:
                snap = None
    if not isinstance(snap, dict) or not snap.get('snapshot_b64'):
        evidence['needs_engine'] = True
        return {'ok': False, 'doc': None, 'line_map': None, 'verified': False,
                'errors': [], 'warnings': warnings, 'macro_expansion': evidence,
                'needs_engine': True}
    try:
        sm = core_dryrun.snapshot_meta(snap) or {}
        evidence['snapshot_sha'] = (sm.get('snapshot_sha256') or sm.get('sha256')
                                    or sm.get('sha') or evidence.get('snapshot_sha'))
        evidence['snapshot_bytes'] = sm.get('bytes')
    except Exception:
        pass
    evidence['strategy'] = 'engine'
    variants = {}
    order = []
    total = 1
    for path, node, _action in macros:
        vs = _macro_variants(node)
        variants[path] = vs
        order.append(path)
        total *= max(1, len(vs))
    evidence['candidates_total'] = total
    # 2027-01-01 user ruling: chain = activation intent, empty block = decline.
    # A candidate whose executed answers contradict the declared DSL intent is
    # not a valid expansion (e.g. an empty block whose trigger was activated by
    # a wrong expansion) -- the compiler keeps the intent-consistent expansion
    # instead of reporting a false ambiguity to the model.
    intents = _macro_intents(macros)
    import itertools
    attempts = 0
    accepted = []
    failures = []
    exhausted = False
    seen = 0
    iter_cap = max(64, max_attempts * 8)
    try:
        base_timeout = float(getattr(settings, 'core_dryrun_timeout_seconds', 5.0) or 5.0)
    except Exception:
        base_timeout = 5.0
    try:
        combos = itertools.product(*[variants[p] for p in order])
    except Exception:
        combos = []
    for combo in combos:
        if seen >= iter_cap or attempts >= max_attempts:
            exhausted = True
            break
        if (time.time() - t0) * 1000.0 >= budget_ms:
            exhausted = True
            break
        seen += 1
        choices = {p: opt for p, opt in zip(order, combo)}
        try:
            exp_doc, exp_lm, exp_steps, exp_paths = _rebuild_doc(doc, choices, src_meta,
                                                                  card_db, line_map, text)
        except Exception as exc:
            failures.append({'choice': choices, 'reason': 'expand_error',
                             'error': type(exc).__name__})
            continue
        remaining_s = max(0.05, (budget_ms - (time.time() - t0) * 1000.0) / 1000.0)
        to = max(0.05, min(base_timeout, remaining_s))
        attempts += 1
        try:
            dr = core_dryrun.dryrun_flow(settings, snap, exp_doc, flow_text=None,
                                         timeout=to, optimistic_unknown=False)
        except Exception as exc:
            failures.append({'choice': choices, 'reason': 'engine_unavailable',
                             'error': type(exc).__name__, 'detail': str(exc)[:200],
                             'doc': exp_doc, 'steps': exp_steps, 'paths': exp_paths})
            # Do NOT give up on the first failure: a just-started sidecar can
            # refuse/timeout the first request while warming up.  The attempt
            # and time caps bound the retries.
            continue
        v = _candidate_verdict(dr, exp_steps)
        if v.get('ok'):
            _conflict = _macro_intent_conflict(dr, intents, exp_steps)
            if _conflict:
                failures.append({'choice': choices, 'reason': 'intent_conflict',
                                 'detail': _conflict, 'result': dr,
                                 'doc': exp_doc, 'steps': exp_steps, 'paths': exp_paths})
                continue
            accepted.append({'choice': choices, 'doc': exp_doc, 'line_map': exp_lm,
                             'steps': exp_steps, 'paths': exp_paths, 'result': dr,
                             'sig': _semantic_signature(dr)})
        else:
            failures.append({'choice': choices, 'reason': v.get('reason'),
                             'errors': v.get('errors') or [],
                             'resolution_errors': v.get('resolution_errors') or [],
                             'unexecuted': v.get('unexecuted') or [], 'result': dr,
                             'doc': exp_doc, 'steps': exp_steps, 'paths': exp_paths})
    evidence['attempts'] = attempts
    evidence['candidates_tried'] = seen
    all_tried = seen >= total
    if accepted:
        sigs = set(a['sig'] for a in accepted)
        if len(sigs) > 1:
            evidence['ambiguous'] = True
            evidence['accepted_candidates'] = len(accepted)
            err = _mkerr('spsummon_ambiguous',
                         '有多个都被引擎接受、但实际作答序列不同的宏展开候选（例如一个合成 effect_no、另一个合成 effect_yes）。请显式写 effect_yes/effect_no；若同时触发其他卡/多目标，请改用显式 select_card/place/effect_*/chain 通用写法',
                         order[0] if order else None, line_map, text)
            return {'ok': False, 'doc': None, 'line_map': None, 'verified': False,
                    'errors': [err], 'warnings': warnings, 'macro_expansion': evidence,
                    'needs_engine': False}
        pick = accepted[0]
        # A declared block `place` step that no engine select_place prompt ever
        # asked for is ignored with a warning (not an error).
        try:
            _chosen_opts = pick.get('choice') or {}
            for _mp, _mn, _ma in macros:
                _has_place = any(isinstance(s, dict) and s.get('op') == 'place'
                                 for s in (_mn.get('follow') or []))
                if _has_place and not (_chosen_opts.get(_mp) or {}).get('place'):
                    warnings.append(_mkwarn('spsummon_place_unused',
                                            'spsummon 声明的 place 落位步骤在本次展开中没有被引擎采纳（引擎没有询问该 select_place，或唯一合法落位）：已忽略并沿用默认/唯一落位',
                                            _mp, line_map, text))
        except Exception:
            pass
        evidence['verified'] = True
        evidence['chosen'] = {}
        for p in order:
            opt = pick['choice'].get(p) or {}
            evidence['chosen'][p] = {'variant': _variant_label(opt),
                                     'steps': pick['steps'].get(p) or []}
        evidence['accepted_candidates'] = len(accepted)
        evidence['truncated'] = bool(exhausted and not all_tried)
        if evidence['truncated']:
            warnings.append(_mkwarn('spsummon_candidates_truncated',
                                    '宏展开在接受候选后因尝试/时间上限停止继续搜索；已接受候选由真实引擎验证，但歧义检查未覆盖全部候选（可显式写 effect_yes/effect_no 消除歧义）',
                                    order[0] if order else None, line_map, text))
        if isinstance(pick.get('line_map'), dict):
            register_line_map(text, pick['doc'], pick['line_map'])
        evidence['warnings'] = [str(w.get('code')) for w in warnings if isinstance(w, dict)]
        return {'ok': True, 'doc': pick['doc'], 'line_map': pick['line_map'],
                'verified': True, 'errors': [], 'warnings': warnings,
                'macro_expansion': evidence, 'needs_engine': False}
    if not all_tried:
        err = _mkerr('spsummon_unresolved',
                     '宏展开的尝试/时间预算耗尽（attempts=%d/%d，候选 %d/%d，%d ms）：没有找到通过真实引擎的展开。请显式写 effect_yes/effect_no/select_card，或用显式 select_card/place/effect_*/chain 通用写法' % (attempts, max_attempts, seen, total, int((time.time() - t0) * 1000)),
                     order[0] if order else None, line_map, text)
        evidence['unresolved'] = True
        return {'ok': False, 'doc': None, 'line_map': None, 'verified': False,
                'errors': [err], 'warnings': warnings, 'macro_expansion': evidence,
                'needs_engine': False}
    errs = _classify_failures(failures, macros, src_meta, order, card_db, line_map,
                              text, settings)
    evidence['unresolved'] = True
    evidence['failure_reasons'] = [str(f.get('reason')) for f in failures[:12]]
    return {'ok': False, 'doc': None, 'line_map': None, 'verified': False,
            'errors': errs, 'warnings': warnings, 'macro_expansion': evidence,
            'needs_engine': False}


def _err_path_for(paths, p):
    if not isinstance(paths, dict) or not p:
        return None, None
    cand = str(p)
    for _ in range(3):
        if cand in paths:
            return cand, paths.get(cand)
        if '.' in cand:
            cand = cand.rsplit('.', 1)[0]
        else:
            break
    return None, None


def _classify_failures(failures, macros, src_meta, order, card_db, line_map, text, settings):
    if not failures:
        return [_mkerr('spsummon_unresolved',
                       '宏展开没有可接受的候选（无失败详情）；请改用显式 select_card/place/effect_*/chain 写法',
                       order[0] if order else None, line_map, text)]
    def _score(f):
        n = (len(f.get('errors') or []) + len(f.get('resolution_errors') or []) + len(f.get('unexecuted') or []))
        ch = f.get('choice') or {}
        pref = 0 if all(bool(o.get('select')) for o in ch.values()) else 2
        return (n + pref, 0 if f.get('reason') != 'expand_error' else 1)
    best = sorted(failures, key=_score)[0]
    macro0 = order[0] if order else None
    path_meta = best.get('paths') or {}
    reason = best.get('reason')
    if reason == 'assumption_dependent':
        return [_mkerr('spsummon_assumption_dependent',
                       '宏展开只有依赖乐观假设（未知信息/条件）才成立；拒绝自动展开。等当前快照下信息已知后再编译，或改用显式 select_card/place/effect_*/chain 写法',
                       macro0, line_map, text)]
    rerrs = best.get('resolution_errors') or []
    if rerrs:
        r = rerrs[0] if isinstance(rerrs[0], dict) else {}
        prompt = str(r.get('prompt') or '?')
        rpath = str(r.get('path') or '')
        if prompt in ('select_effect_yn', 'select_yesno', 'select_chain'):
            return [_mkerr('spsummon_trigger_unanswered',
                           '被召唤卡（或该行动）的登场诱发窗口停在 %s，块内没有写它的发动/拒绝；空块只对可选诱发合成 effect_no，强制诱发不能拒绝。请在块内写 chain <被召唤卡> { effect { ... } } 覆盖其结算，或显式 effect_yes/effect_no；多诱发请按提问顺序写多条 effect_*/chain' % (prompt,),
                           rpath or macro0, line_map, text, prompt=prompt)]
        return [_mkerr('spsummon_trigger_unresolved',
                       '被召唤卡的登场诱发已发动/将结算，但其结算 prompt %s 没有被块内 chain 的 effect{} 覆盖；在 chain <被召唤卡> { effect { ... } } 里补上该 prompt 的步骤（select_card/place/option/…）' % (prompt,),
                       rpath or macro0, line_map, text, prompt=prompt)]
    errs = best.get('errors') or []
    if errs:
        e0 = errs[0] if isinstance(errs[0], dict) else {}
        ep = str(e0.get('path') or '')
        prompt = str(e0.get('prompt') or '')
        hit, meta = _err_path_for(path_meta, ep)
        origin = (meta or {}).get('origin') or ep or macro0
        mpath = (meta or {}).get('macro') or macro0
        op = (meta or {}).get('op') or ''
        info = src_meta.get(mpath) or {}
        if not meta:
            return [_mkerr('spsummon_unresolved',
                           '宏之外的 flow 步骤在真实引擎推演中先失败（%s：%s）；先修复该步骤或让它在宏位置之前结算，再重新编译宏' % (e0.get('code') or '?', str(e0.get('message') or '')[:200]),
                           ep or macro0, line_map, text)]
        if meta.get('synth') and op == 'select_card':
            if prompt == 'select_card':
                action = next((a for p, _n, a in macros if p == mpath), None)
                outer = _outer_contract(action, card_db)[2]
                if outer.get('special_summon'):
                    return [_mkerr('spsummon_target_not_offered',
                                   '在当前快照的效果特召目标 select_card prompt 上找不到可映射到 %s 的合法 offer：确认目标此刻在合法区域（额外/手牌/卡组/墓地）且可被该效果特殊召唤；若这个 select_card 其实是特召源自己的其他选卡（cost/检索/送墓），请把该步骤写在宏之前的外层 effect 里，不要用 spsummon 吸收它' % (info.get('name') or info.get('cid'),),
                                   mpath, line_map, text)]
                return [_mkerr('spsummon_unmodeled_prompt',
                               '宏位置遇到的真实 prompt 是 %s（不是对 %s 的效果特召目标选择）：把该 prompt 的步骤写在宏外对应位置，或改用显式 select_card 写法；宏只吸收“本效果对这张卡的效果特召目标选择”' % (prompt or '?', info.get('name') or info.get('cid')),
                               mpath, line_map, text)]
            return [_mkerr('spsummon_unmodeled_prompt',
                           '宏位置遇到的真实 prompt 是 %s（不是对 %s 的效果特召目标选择）：请把该 prompt 的步骤写在宏外（宏之前/之后的外层 effect），或改用显式 select_card 写法' % (prompt or '?', info.get('name') or info.get('cid')),
                           mpath, line_map, text)]
        if prompt in ('select_effect_yn', 'select_yesno', 'select_chain') and op in ('effect_yes', 'effect_no', 'chain', 'chain_pass'):
            return [_mkerr('spsummon_scope_violation',
                           '块内为被召唤卡写的 %s 无法映射当前的 %s prompt：可能同时触发了其他卡、目标没有登场、或该诱发不是这个 prompt 形态。块内只回答被召唤卡自己的登场触发窗口；同时触发的其他卡/多目标/foreign prompt 请把相应步骤移出宏，用显式 select_card/place/effect_*/chain 通用写法；若目标没有触发，检查它是否确被本效果特殊召唤' % (op, prompt),
                           origin, line_map, text, prompt=prompt)]
        return [_mkerr('spsummon_scope_violation',
                       '块内步骤 %s 落在 prompt %s 上无法映射：块内只应回答被召唤卡的登场触发结算（先 chain <被召唤卡> { effect { ... } } 或 effect_yes/effect_no），不要把外层特召源自己的结果步骤塞进宏里；外层步骤写在宏之前/之后' % (op or '?', prompt or '?'),
                       origin, line_map, text, prompt=prompt)]
    unex = best.get('unexecuted') or []
    if reason == 'unexecuted' and unex:
        up = None
        for u in unex:
            if u in path_meta:
                up = u
                break
        meta = path_meta.get(up) if up else None
        op = (meta or {}).get('op') or ''
        if op in ('chain', 'effect_yes', 'chain_pass', 'effect_no'):
            return [_mkerr('spsummon_trigger_unavailable',
                           '在宏位置没有等到被召唤卡的登场诱发 prompt（声明的 %s 没有被引擎采用）：确认目标确被本效果特殊召唤、且它在这个时点会触发可选/强制登场诱发；若触发条件不满足，块内不要写 chain/effect_yes/effect_no（例如空块就没有触发窗口）。仍是失败时请改用显式写法' % (op,),
                           macro0, line_map, text)]
        return [_mkerr('spsummon_unresolved',
                       '宏展开步骤 %s 没有被引擎执行（%s）：目标特召 prompt 可能不存在或是固定对象；请显式写 select_card/place/effect_*/chain 或确认当前快照确实会走到该效果特召' % (up or '?', op or '?'),
                       macro0, line_map, text)]
    if reason == 'engine_unavailable':
        return [_mkerr('spsummon_unverified',
                       '真实引擎/快照在宏展开时不可用（%s%s）：无快照静态预览不能安装，请在引擎可用后重新 compile/dryrun，或改用显式 select_card/place/effect_*/chain 写法' % (best.get('error') or '?', (':' + str(best.get('detail'))) if best.get('detail') else ''),
                       macro0, line_map, text)]
    e0 = (errs[0] if errs and isinstance(errs[0], dict) else {})
    return [_mkerr('spsummon_unresolved',
                   '宏展开没有通过真实引擎的候选（attempts=%s）；请改用显式 select_card/place/effect_*/chain；最后一个错误：%s' % (best.get('reason') or '?', str(e0.get('message') or '')[:200]),
                   macro0, line_map, text)]


def _iter_action_follows(doc):
    out = []

    def walk(steps, base):
        for i, st in enumerate(steps or []):
            if not isinstance(st, dict):
                continue
            p = '%s[%d]' % (base, i)
            if st.get('op') in ('activate', 'chain') and isinstance(st.get('follow'), list):
                out.append((p, st, p + '.follow'))
            for key, ci, child in _child_lists(st):
                if ci is None:
                    walk(child, p + '.' + key)
                else:
                    walk(child, '%s.cases[%d].steps' % (p, ci))
    walk(doc.get('steps') or [], 'steps')
    return out


def _single_select_identity(step, card_db):
    if not isinstance(step, dict):
        return None, None
    if any(k in step for k in ('card', 'card_id')):
        cid, name, _e = _card_identity(step, card_db)
        return cid, name
    names = step.get('names')
    if isinstance(names, list) and len(names) == 1:
        nm = names[0]
        if isinstance(nm, bool):
            return None, None
        if isinstance(nm, int):
            info = _db_get(card_db, nm)
            return int(nm), ((info or {}).get('name'))
        if isinstance(nm, str) and nm:
            info = _db_by_name(card_db, nm)
            cid = info.get('id') if info else None
            return cid, nm
    return None, None


def _legacy_patterns(doc, card_db):
    pats = []
    for apath, action, fbase in _iter_action_follows(doc):
        follow = action.get('follow') or []
        last_sel = None
        for j, st in enumerate(follow):
            if not isinstance(st, dict):
                continue
            op = st.get('op')
            if op == 'select_card':
                cid, name = _single_select_identity(st, card_db)
                last_sel = {'cid': cid, 'name': name, 'index': j} if (cid is not None or name) else None
                continue
            if op not in ('effect_yes', 'effect_no', 'chain'):
                continue
            if op == 'chain':
                cid, name, _e = _card_identity(st, card_db)
            else:
                if not last_sel:
                    continue
                cid, name = last_sel.get('cid'), last_sel.get('name')
            pats.append({'action_path': apath, 'action': action, 'follow_base': fbase,
                         'follow_index': j, 'step_path': '%s[%d]' % (fbase, j),
                         'step_op': op, 'card_id': cid, 'card': name,
                         'select_index': (last_sel or {}).get('index')})
    return pats


def _quote_card_name(name):
    s = str(name if name is not None else '')
    if not s:
        return s
    if re.search(r'[=#()\[\]{}/"\\]', s) or any(c.isspace() for c in s):
        return '"' + s.replace('\\', '\\\\').replace('"', '\\"') + '"'
    return s


def _suggest_macro_text(card_ref, action, follow_base, pat):
    action_card = action.get('card') if isinstance(action.get('card'), str) else None
    ac = _quote_card_name(action_card or (('id:%s' % action.get('card_id')) if action.get('card_id') else '<外层卡>'))
    ref_q = _quote_card_name(card_ref)
    lines = []
    lines.append('# 把旧平铺写法改写为 spsummon（宏只写被召唤卡自己的登场触发窗口）：')
    lines.append('activate %s' % ac)
    lines.append('effect {')
    if isinstance(action.get('follow'), list):
        for k, s in enumerate(action.get('follow') or []):
            if not isinstance(s, dict):
                continue
            if s.get('op') == 'place':
                if s.get('place') is not None:
                    lines.append('  place %s' % s.get('place'))
                elif s.get('zone'):
                    lines.append('  place zone=%s%s' % (s.get('zone'),
                                 (' column=%s' % s.get('column')) if s.get('column') is not None else ''))
                break
    lines.append('  # …特召源自己的其他选卡/步骤留在宏外（宏之前）…')
    lines.append('  spsummon %s {' % ref_q)
    tgt = _quote_card_name(pat.get('card') or card_ref)
    lines.append('    chain %s { effect { # 被召唤卡触发结算的步骤（原来的 chain effect / select_card 等）' % tgt)
    lines.append('    } }')
    lines.append('    # 不发动它的可选登场诱发：空块（spsummon %s { }）或 pass' % ref_q)
    lines.append('  }')
    lines.append('}')
    return '\n'.join(lines)


def check_legacy_flat(doc, *, text=None, line_map=None, card_db=None, snapshot=None,
                      settings=None, se=None, use_engine=True):
    """Reject macro-expressible flat trigger steps in authoring sources."""
    out = {'errors': [], 'warnings': [], 'evidence': []}
    if not isinstance(doc, dict) or has_macros(doc):
        return out
    pats = _legacy_patterns(doc, card_db)
    if not pats:
        return out
    trace_events = None
    final_obs = None
    if use_engine and isinstance(snapshot, dict) and snapshot.get('snapshot_b64'):
        try:
            dr = core_dryrun.dryrun_flow(settings, snapshot, doc, flow_text=None,
                                         timeout=(float(getattr(settings, 'core_dryrun_timeout_seconds', 5.0) or 5.0)
                                                  if settings is not None else 5.0),
                                         optimistic_unknown=False)
            if isinstance(dr, dict):
                trace_events = _trace_step_events(dr)
                final_obs = (dr.get('baseline') or {}).get('final_obs')
        except Exception:
            trace_events = None
    seen = set()
    for pat in pats:
        action = pat.get('action') or {}
        ocid, oname, outer = _outer_contract(action, card_db)
        target = _contract_summary(pat.get('card_id'))
        ev = {'action_path': pat.get('action_path'), 'step_path': pat.get('step_path'),
              'step_op': pat.get('step_op'), 'card_id': pat.get('card_id'),
              'card': pat.get('card'), 'outer_card': oname or ocid,
              'proof': None, 'skipped': None}
        if outer.get('known') and outer.get('complete') and not outer.get('special_summon'):
            ev['skipped'] = 'outer_contract_no_special_summon'
            out['evidence'].append(ev)
            continue
        if outer.get('multi_target') and outer.get('complete'):
            ev['skipped'] = 'multi_target_not_macro_expressible'
            out['evidence'].append(ev)
            continue
        explicit = any(isinstance(s, dict) and s.get('op') in ('effect_yes', 'effect_no')
                       for s in (action.get('follow') or []))
        if target.get('trigger_count', 0) > 1 and not explicit:
            ev['skipped'] = 'multiple_summon_triggers_need_explicit'
            out['evidence'].append(ev)
            continue
        if target.get('known') and target.get('trigger_count', 0) <= 0:
            ev['skipped'] = 'target_contract_no_summon_trigger'
            out['evidence'].append(ev)
            continue
        if target.get('trigger_optional') is False and pat.get('step_op') == 'effect_no':
            ev['skipped'] = 'forced_trigger_cannot_be_declined'
            out['evidence'].append(ev)
            continue
        static_ok = bool(outer.get('special_summon') and target.get('trigger_count', 0) >= 1)
        engine_ok = False
        if trace_events is not None:
            for e in trace_events:
                if e.get('path') == pat.get('step_path') and str(e.get('prompt')) in (
                        'select_effect_yn', 'select_yesno', 'select_chain'):
                    on_field = False
                    try:
                        mz = ((final_obs or {}).get('you') or {}).get('monster_zones') or []
                        ids = [z.get('id') for z in mz if isinstance(z, dict)]
                        names = [str(z.get('name')) for z in mz if isinstance(z, dict)]
                        if pat.get('card_id') is not None:
                            on_field = int(pat['card_id']) in [int(x) for x in ids if isinstance(x, int)]
                        if not on_field and pat.get('card'):
                            on_field = str(pat['card']) in names
                    except Exception:
                        on_field = False
                    if on_field and (outer.get('special_summon') or target.get('trigger_count', 0) >= 1):
                        engine_ok = True
                        break
        ev['proof'] = {'static_contract': static_ok, 'engine_trace': engine_ok}
        key = (pat.get('action_path'), pat.get('card_id') or pat.get('card'))
        if static_ok or engine_ok:
            ref = pat.get('card') or (('id:%s' % pat.get('card_id')) if pat.get('card_id') is not None else '<被召唤卡>')
            fallback = _card_identity({'card_id': pat.get('card_id')}, card_db)[1] if pat.get('card_id') is not None else None
            if fallback:
                ref = fallback
            suggestion = _suggest_macro_text(ref, action, pat.get('follow_base'), pat)
            msg = '检测到旧平铺写法（%s）：%s 的 effect 内直接写了被效果特召的 %s 的登场触发窗口步骤；这种写法可由 spsummon 表达，已硬拒。改写：把特召源自己的步骤留在宏外，在块内写 spsummon %s { place … / chain %s { effect { … } } }；不发动可选登场诱发写空块/ pass。整个特召源效果也可用显式 select_card/place/effect_*/chain 写法（多目标/同时触发其他卡/对手选择等宏不可表达的情况仍走显式通用写法）' % (pat.get('step_op'), oname or ocid or pat.get('action_path'), pat.get('card') or ref, ref, ref)
            err = _mkerr('spsummon_legacy_flat_rejected', msg, pat.get('step_path'),
                         line_map, text, suggestion=suggestion,
                         legacy_code='spsummon_required',
                         proof=ev.get('proof'))
            if key not in seen:
                seen.add(key)
                out['errors'].append(err)
            else:
                out['evidence'].append(ev)
        else:
            if key not in seen:
                seen.add(key)
                fallback = _card_identity({'card_id': pat.get('card_id')}, card_db)[1] if pat.get('card_id') is not None else None
                ref = fallback or pat.get('card') or ('id:%s' % pat.get('card_id'))
                suggestion = _suggest_macro_text(ref, action, pat.get('follow_base'), pat)
                out['warnings'].append(_mkwarn(
                    'spsummon_preferred',
                    '疑似旧平铺写法：%s 的 effect 内平铺了被效果特召的 %s 的登场触发窗口；无法在当前上下文证明它可由 spsummon 表达（缺契约/快照），先用 spsummon 更清晰：' % (oname or ocid or pat.get('action_path'), pat.get('card') or ref),
                    pat.get('step_path'), line_map, text, suggestion=suggestion))
        out['evidence'].append(ev)
    return out


# ---------------------------------------------------------------------------
# resolver for flow_compile
# ---------------------------------------------------------------------------
def make_resolver(settings, se, snapshot=None, card_db=None, legacy_gate=True,
                  source_path=None):
    """Return resolver(ctx) for compile_flow_text/file (single snapshot reuse)."""
    state = {'snapshot': snapshot, 'fetched': False, 'cache': {}}

    def resolver(ctx):
        ctx = ctx if isinstance(ctx, dict) else {}
        doc = ctx.get('doc')
        text = ctx.get('text')
        line_map = ctx.get('line_map')
        cdb = card_db if card_db is not None else ctx.get('card_db')
        gate = bool(legacy_gate)
        try:
            sp = str(source_path or ctx.get('path') or '').replace('\\', '/')
            if sp.startswith('library/'):
                gate = False
            if ctx.get('legacy_gate') is False:
                gate = False
        except Exception:
            pass
        out = {'ok': True, 'doc': doc, 'line_map': line_map, 'errors': [],
               'warnings': [], 'macro_expansion': None, 'verified': False}
        if not has_macros(doc):
            if gate:
                snap = state.get('snapshot')
                if snap is None and not state.get('fetched') and settings is not None:
                    state['fetched'] = True
                    room = str((se or {}).get('room') or '')
                    name = str((se or {}).get('name') or '').strip()
                    if room and name and core_dryrun.configured(settings):
                        try:
                            snap = core_dryrun.fetch_snapshot(settings, room, name)
                        except Exception:
                            snap = None
                    state['snapshot'] = snap
                lg = check_legacy_flat(doc, text=text, line_map=line_map, card_db=cdb,
                                       snapshot=snap, settings=settings, se=se, use_engine=True)
                out['warnings'] = list(lg.get('warnings') or [])
                if lg.get('evidence'):
                    out['legacy_flat'] = lg.get('evidence')
                if lg.get('errors'):
                    out['errors'] = list(lg.get('errors') or [])
                    out['ok'] = False
                    out['verified'] = True
                    return out
            out['verified'] = True
            return out
        snap = state.get('snapshot')
        if snap is None and not state.get('fetched') and settings is not None:
            state['fetched'] = True
            room = str((se or {}).get('room') or '')
            name = str((se or {}).get('name') or '').strip()
            if room and name and core_dryrun.configured(settings):
                try:
                    snap = core_dryrun.fetch_snapshot(settings, room, name)
                except Exception:
                    snap = None
            state['snapshot'] = snap
        eng = expand_with_engine(settings, se, doc, text=text, line_map=line_map,
                                 snapshot=snap, card_db=cdb,
                                 source_path=ctx.get('path') or source_path)
        out['warnings'] = list(eng.get('warnings') or [])
        if eng.get('ok'):
            out['ok'] = True
            out['doc'] = eng.get('doc')
            out['line_map'] = eng.get('line_map')
            out['macro_expansion'] = eng.get('macro_expansion')
            out['verified'] = bool(eng.get('verified'))
            return out
        if eng.get('needs_engine'):
            st = expand_static(doc, card_db=cdb, text=text, line_map=line_map, warnings=out['warnings'])
            out['doc'] = st.get('doc')
            out['line_map'] = st.get('line_map')
            out['errors'] = st.get('errors') or []
            out['warnings'] = st.get('warnings') or out['warnings']
            out['macro_expansion'] = st.get('macro_expansion')
            if isinstance(out['macro_expansion'], dict):
                out['macro_expansion']['needs_engine'] = True
                out['macro_expansion']['contract_check'] = (eng.get('macro_expansion') or {}).get('contract_check')
            out['ok'] = bool(st.get('ok'))
            out['verified'] = False
            return out
        out['ok'] = False
        out['errors'] = eng.get('errors') or []
        out['macro_expansion'] = eng.get('macro_expansion')
        out['verified'] = False
        return out
    return resolver


__all__ = ['MACRO_OP', 'MACRO_OPS', 'has_macros', 'macro_paths', 'iter_macro_nodes',
           'macro_contexts', 'assert_no_macros', 'expand_static', 'expand_with_engine',
           'check_legacy_flat', 'make_resolver', 'register_line_map', 'cached_line_map',
           'lookup_loc', 'doc_sha']
