# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
# -*- coding: utf-8 -*-
"""ygo-flow-text/3.0: bare executable body text surface syntax for ygo-flow/1 docs.

Pure stdlib.  Parsing returns a plain JSON dict (existing flat action/follow
schema plus additive metadata: top-level "annotations", "returns" and
scope "opponent_plan").  Engine/validator/runtime ignore those metadata.

See the flow-text design notes and the archived v1.0
spec.  Public API:
  TEXT_VERSION, SCHEMA
  FlowTextError(code, message, reason, line, column, snippet, as_error())
  is_text_dsl(text) -> bool
  parse_flow_text(text) -> dict
  parse_flow_text_with_map(text) -> ParseResult(doc, line_map, annotation_lines)
  text_index(text) -> {path: (line, column)}
  flow_to_text(doc) -> str
  lookup_location(line_map, path), attach_locations(errors, text, line_map)
"""
import bisect
import hashlib
import json
import copy
import os
import re
try:
    from . import flow_subflow
except ImportError:
    # Standalone load (spectator scripts load flow_text.py via importlib with
    # no package context): load the pure-stdlib sibling module from the same
    # directory.  Deployments that copy flow_text.py next to the spectator
    # scripts must copy flow_subflow.py alongside it.
    import importlib.util as _ilu
    _sf_spec = _ilu.spec_from_file_location(
        "flow_subflow", os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                     "flow_subflow.py"))
    flow_subflow = _ilu.module_from_spec(_sf_spec)
    _sf_spec.loader.exec_module(flow_subflow)

LEGACY_TEXT_VERSION = "ygo-flow-text/2.0"
TEXT_VERSION = "ygo-flow-text/3.0"
SCHEMA = "ygo-flow/1"
_TEXT_VERSION_MODES = {"2": "legacy", "2.0": "legacy", "3": "bare", "3.0": "bare"}
_LEGACY_TOP_WORDS = frozenset(("schema", "id", "deck", "description", "steps", "when",
                               "require", "response", "phase_policy", "resolution_fallback",
                               "raw"))

_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_NUM_RE = re.compile(r"^-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?$")
_VERSION_RE = re.compile(r"^\s*#\s*ygo-flow-text/([A-Za-z0-9._-]+)")
_BARE_STOP = set(" \t\r\n#[\]{}()=,;:\"")
_HEADER_OPS = frozenset(("activate", "summon", "spsummon", "set_monster", "set_spell",
                         "reposition"))
_ACTION_KINDS = frozenset(("activate", "chain", "summon", "spsummon", "set_monster",
                           "set_spell", "reposition", "battle", "attack", "end_turn",
                           "any"))
_PLAIN_CARD_OPS = frozenset(("attack", "announce"))
_RESOLUTION_ACTIONS = frozenset(("activate", "summon", "spsummon"))
# 2027-01-01 phase-anchor primitive: `phase <name> { ... }` / `opp phase <name> { ... }`.
# Logical phase names (aliases of obs.phase engine values live in flow.PHASE_OBS_NAMES).
_PHASE_NAMES = ("Draw", "Standby", "Main1", "Battle", "Main2", "End")
# Prompt-step statements that are valid elsewhere but NOT directly inside a
# chain block; seeing one of these at chain-block level is the R4-1 mistake
# (`chain X { option 0 }`) and needs a specific reason, not "missing }}".
_CHAIN_UNSUPPORTED_STEP_WORDS = frozenset((
    "option", "select_card", "effect_yes", "effect_no", "position",
    "select_effect_yn", "select_yesno", "announce", "assert", "chain_pass",
    "raw", "if", "while", "branch", "phase",
))
_CHAIN_OUT_OF_ORDER_WORDS = frozenset(("cost", "effect", "chain", "resume", "opp"))
_AUTO_ONLY_FIELD = "resolution_fallback"
_AUTO_PROMPTS = frozenset(("select_card", "select_option", "select_effect_yn",
                           "select_yesno", "select_position", "select_chain"))
_COVER_OPS = frozenset(("activate", "announce", "chain", "chain_pass", "effect_no",
                        "effect_yes", "option", "place", "position", "select_card"))
# 2027-01-01 user ruling (scope syntax): settlement prompt steps answer a prompt
# produced while an action/chain resolves; they may only be written inside a
# resolution scope (an action/chain `cost {}` / `effect {}` block, or control
# flow nested in one).  `chain` / `chain_pass` are the action that opens a
# select_chain response window (OP_PROMPTS names select_chain, but the OP action
# kind is chain), so a top-level `chain 卡名 { ... }` / `chain_pass` stays legal
# (opponent_response short flow).  `return unknown` has the same scope rule: it
# marks the unknown produced inside that action's effect/cost resolution.
_SETTLEMENT_PROMPT_OPS = frozenset((
    "select_card", "effect_yes", "effect_no", "option", "position", "place",
    "announce",
))

# 2027-01-01 user ruling: the hand-written resume channel is CLOSED.  A flow
# file is a pure plan template; continuation is specified only at submission
# time (JSON resume:true + entry) so a template can be reused from any entry.
_RESUME_DYNAMIC_ONLY_MSG = (
    "resume 不能写在 flow 文件里（会把续写中断点焊死在模板里、模板无法复用）；"
    "续写请在提交 JSON 用 resume:true + entry:\"<定位器>\" 动态指定起点"
    "（例如 {\"flow_file\":\"draft.flow\",\"resume\":true,\"entry\":\"activate id:63166095\"}）；"
    "flow 文件保持纯计划，不写 resume")
_RESUME_DYNAMIC_ONLY_REASON = (
    "手写 resume 渠道已关闭（库 flow=纯计划模板，可任意复用）；续写用提交层动态 entry")

# 2027-01-01 injection framework T1: flow file-header document comments.
# A leading comment block is the document header only when it contains at least
# one "@key:" metadata line; otherwise leading comments keep their old meaning
# (ordinary annotations).  Text DSL header keys map to doc["meta"].
HEADER_META_KEYS = ("intent", "cards", "kind", "requires", "axis", "when")
FLOW_META_KINDS = ("card_template", "line", "response")
_HEADER_META_RE = re.compile(r"^@([A-Za-z_][A-Za-z0-9_]*)[ \t]*:(.*)$")


def resume_dynamic_only_error(line=1, column=1, snippet="", json_source=False):
    """The single FlowTextError for any hand-written resume source."""
    where = "flow JSON 的 resume 元数据" if json_source else "flow 文件里的 resume"
    msg = "第 %d 行第 %d 列：%s 已停用。%s" % (int(line or 1), int(column or 1), where,
                                             _RESUME_DYNAMIC_ONLY_MSG)
    return FlowTextError("resume_dynamic_only" if json_source else "text_resume_dynamic_only",
                         msg, line=line, column=column, snippet=snippet,
                         reason=_RESUME_DYNAMIC_ONLY_REASON)

# Environment variables (read-only; mirrors flow.STATE_CONDITIONS, 33 keys).
_NUMERIC_ENV = {
    "you_lp": ("you_lp_gte", "you_lp_lte"),
    "opponent_lp": ("opponent_lp_gte", "opponent_lp_lte"),
    "you_hand_count": ("you_hand_count_gte", "you_hand_count_lte"),
    "opponent_monster_count": ("opponent_monster_count_gte", "opponent_monster_count_lte"),
    "you_deck_count": ("you_deck_count_gte", "you_deck_count_lte"),
    "you_gy_spell_count": ("you_gy_spell_count_gte", "you_gy_spell_count_lte"),
    "you_gy_count": ("you_gy_count_gte", None),
    "opponent_gy_count": ("opponent_gy_count_gte", None),
    "turn": ("turn_gte", "turn_lte"),
}
_BOOL_ENV = frozenset(("chain_empty", "you_field_empty", "opponent_field_empty",
                       "you_main_monster_empty", "opponent_main_monster_empty",
                       "opponent_wall_monster", "opponent_nonwall_monster"))
_NAME_ENV = frozenset(("you_hand_names_any", "you_hand_names_all", "you_gy_names_any",
                       "you_gy_spell_names_any", "you_extra_names_any",
                       "you_field_names_any", "opponent_field_names_any",
                       "opponent_gy_names_any"))
_ALL_COND_KEYS = frozenset(
    [k for pair in _NUMERIC_ENV.values() for k in pair if k]
    + list(_BOOL_ENV) + ["turn_player", "phase_in"] + list(_NAME_ENV))


class FlowTextError(ValueError):
    def __init__(self, code, message, line=1, column=1, snippet="", reason="", path=None):
        self.code = str(code or "text_syntax")
        self.message = str(message or "")
        self.reason = str(reason or self.message)
        self.line = int(line or 1)
        self.column = int(column or 1)
        self.snippet = str(snippet or "")
        self.path = path
        super(FlowTextError, self).__init__(self.message)

    def as_error(self):
        out = {"code": self.code, "message": self.message, "reason": self.reason,
               "line": self.line, "column": self.column, "snippet": self.snippet}
        if self.path:
            out["path"] = self.path
        return out


class ParseResult(object):
    __slots__ = ("doc", "line_map", "annotation_lines", "resume_skeleton",
                 "resume_entry")

    def __init__(self, doc, line_map, annotation_lines=None, resume_skeleton=None,
                 resume_entry=None):
        self.doc = doc
        self.line_map = line_map
        self.annotation_lines = annotation_lines or []
        # Continuation files: the executed scope skeleton (headers only, with
        # source locations) written before the `resume { }` block.  It is
        # context, not part of the compiled doc; runtime validates it against
        # the previous plan's tail action chain.
        self.resume_skeleton = resume_skeleton or []
        # Dynamic entry metadata (mode=dynamic) or None for in-file resume.
        self.resume_entry = resume_entry


_SCOPE_ACTION_OPS = frozenset(("activate", "chain", "summon", "spsummon",
                               "set_monster", "set_spell", "reposition"))
_SCOPE_ID_FIELDS = ("card", "card_id", "name_contains", "text_contains")


def _scope_header(step):
    if not isinstance(step, dict):
        return None
    op = step.get("op")
    if op == "phase":
        # 2027-01-01 phase anchor: header identity = phase name + owner.
        desc = {"op": "phase", "phase": step.get("phase")}
        if (step.get("owner") or "you") == "opponent":
            desc["owner"] = "opponent"
        return desc
    if op not in _SCOPE_ACTION_OPS:
        return None
    desc = {"op": op}
    for k in _SCOPE_ID_FIELDS:
        if k in step and step.get(k) not in (None, ""):
            desc[k] = step.get(k)
    return desc


def tail_scope_chain(steps):
    """Header descriptors of the trailing nested action scope chain.

    Static, content-free view used for continuation skeleton validation.
    Only the last branch of a sequence is followed; executed cost/effect/
    sibling contents are irrelevant.  Control blocks are transparent here
    (only the action headers are compared).
    """
    def _prev_phase(items, idx):
        # 2027-01-01 instant phase: a declaration anchors its following
        # siblings in the same sequence (until the next declaration), so the
        # trailing action's phase context is the nearest preceding phase.
        for j in range(idx - 1, -1, -1):
            st = items[j]
            if isinstance(st, dict) and st.get("op") == "phase":
                hdr = _scope_header(st)
                if hdr is not None:
                    return hdr
        return None

    def rec(items):
        if not isinstance(items, list):
            return []
        for idx in range(len(items) - 1, -1, -1):
            st = items[idx]
            if not isinstance(st, dict):
                continue
            op = st.get("op")
            if op == "phase":
                hdr = _scope_header(st)
                if hdr is not None:
                    return [hdr] + rec(st.get("pre_steps") or [])
                return []
            hdr = _scope_header(st)
            if hdr is not None:
                ctx = _prev_phase(items, idx)
                return ([ctx] if ctx else []) + [hdr] + rec(st.get("follow") or [])
            if op == "scope":
                inner = rec(st.get("steps") or [])
                ctx = _prev_phase(items, idx)
                return (([ctx] if ctx else []) + inner) if inner else []
            if op == "if":
                inner = rec(st.get("then") or []) or rec(st.get("else") or [])
                ctx = _prev_phase(items, idx)
                return (([ctx] if ctx else []) + inner) if inner else []
            if op == "branch":
                cases = st.get("cases") or []
                inner = []
                for case in reversed(cases):
                    c = rec((case or {}).get("steps") or [])
                    if c:
                        inner = c
                        break
                if not inner:
                    inner = rec(st.get("default") or [])
                ctx = _prev_phase(items, idx)
                return (([ctx] if ctx else []) + inner) if inner else []
            if op in ("while", "repeat"):
                inner = rec(st.get("steps") or [])
                ctx = _prev_phase(items, idx)
                return (([ctx] if ctx else []) + inner) if inner else []
            return []
        return []

    return rec(steps)


def _strip_bom(text):
    if isinstance(text, str) and text.startswith("\ufeff"):
        return text[1:]
    return text


def _expand_card_array(val):
    """2027-01-01 single-card sugar for card-name/card-id array fields.

    In every card array position a lone card name (str) or card_id (non-bool
    int) expands to the canonical one-element array; multi-card arrays must
    stay written as lists.  Anything else is returned unchanged so the
    existing positional / validator diagnostics keep reporting their own
    type errors."""
    if isinstance(val, bool):
        return val
    if isinstance(val, (str, int)):
        return [val]
    return val


def is_text_dsl(text):
    if not isinstance(text, str):
        return False
    t = _strip_bom(text).lstrip(" \t\r\n")
    if not t:
        return False
    return t[0] not in "{["


def _snippet(text, line):
    try:
        rows = text.splitlines()
        if 1 <= line <= len(rows):
            return rows[line - 1][:300]
    except Exception:
        pass
    return ""


# ------------------------------------------------------------ entry API
# 2027-01-01 dynamic resume entry (submission-time entry; RFC
# the dynamic-resume design notes).  A template stays
# untouched; the entry step is located in the parsed tree, a virtual bare
# `resume` marker is inserted right before it, and the existing flatten rules
# produce the executable suffix.
_ENTRY_OPS = frozenset(("activate", "chain", "summon", "spsummon", "set_monster",
                        "set_spell", "reposition", "attack", "battle", "mp2",
                        "end_battle", "end", "chain_pass", "select_card",
                        "select_option", "option", "effect_yes", "effect_no",
                        "position", "place", "assert", "announce", "phase"))
_ENTRY_NO_LABEL_OPS = frozenset(("battle", "mp2", "end_battle", "end", "chain_pass",
                                 "select_option", "option", "position", "place",
                                 "effect_yes", "effect_no", "assert", "announce"))
_ENTRY_PHASE_NAMES = ("Draw", "Standby", "Main1", "Battle", "Main2", "End")
_ENTRY_PATH_RE = re.compile(
    r"^steps\[\d+\](?:(?:\.follow|\.then|\.else|\.steps|\.pre_steps|\.default)\[\d+\]|"
    r"\.cases\[\d+\]\.steps\[\d+\])*$")


def walk_resume_positions(doc):
    """Pre-order walk of every step dict with its resume/entry position info.

    Mirrors the historical resume walk exactly: action `follow` containers
    (and phase blocks) extend the scope-entry chain and are resume-allowed
    when no control/opp ancestor is present; if/while/repeat/branch/scope/opp
    descendants are never allowed.  Each record carries {path, step, parent,
    key, index, container, allowed, entries, in_control, in_opp}.
    """
    root = doc.get("steps") if isinstance(doc, dict) else None
    out = []
    if not isinstance(root, list):
        return out

    def walk(steps, prefix, entries, allowed, parent=None, key=None,
             in_control=False, in_opp=False, phase_ctx=None):
        if not isinstance(steps, list):
            return
        # 2027-01-01 instant phase: a phase declaration anchors its following
        # siblings in the same sequence (and their follow scopes), exactly like
        # the runtime phase frame.  Those anchors are phase CONTEXT for the
        # skeleton (display + phase surface + opp-scope guard), not enclosing
        # containers: they must not enter the flatten remainder slices.
        pctx = list(phase_ctx or [])
        for i, st in enumerate(steps):
            if not isinstance(st, dict):
                continue
            p = "%s[%d]" % (prefix, i)
            out.append({"path": p, "step": st, "parent": parent, "key": key,
                        "index": i, "container": steps, "allowed": bool(allowed),
                        "entries": list(entries), "phase_entries": list(pctx),
                        "in_control": in_control, "in_opp": in_opp})
            op = st.get("op")
            fol = st.get("follow")
            if isinstance(fol, list):
                entries2 = list(entries)
                if op in _SCOPE_ACTION_OPS:
                    entries2.append({"container": steps, "index": i, "step": st,
                                     "path": p, "key": "follow"})
                walk(fol, p + ".follow", entries2,
                     allowed=(allowed and not in_control and not in_opp
                              and op in _SCOPE_ACTION_OPS),
                     parent=st, key="follow", in_control=in_control, in_opp=in_opp,
                     phase_ctx=pctx)
            if op == "if":
                walk(st.get("then") or [], p + ".then", entries, False,
                     parent=st, key="then", in_control=True, in_opp=in_opp,
                     phase_ctx=pctx)
                walk(st.get("else") or [], p + ".else", entries, False,
                     parent=st, key="else", in_control=True, in_opp=in_opp,
                     phase_ctx=pctx)
            elif op in ("while", "repeat"):
                walk(st.get("steps") or [], p + ".steps", entries, False,
                     parent=st, key="steps", in_control=True, in_opp=in_opp,
                     phase_ctx=pctx)
            elif op == "branch":
                for ci, case in enumerate(st.get("cases") or []):
                    if isinstance(case, dict):
                        walk(case.get("steps") or [], "%s.cases[%d].steps" % (p, ci),
                             entries, False, parent=st,
                             key="cases[%d].steps" % ci, in_control=True,
                             in_opp=in_opp, phase_ctx=pctx)
                walk(st.get("default") or [], p + ".default", entries, False,
                     parent=st, key="default", in_control=True, in_opp=in_opp,
                     phase_ctx=pctx)
            elif op == "scope":
                walk(st.get("steps") or [], p + ".steps", entries, False,
                     parent=st, key="steps", in_control=True, in_opp=in_opp,
                     phase_ctx=pctx)
                plan = st.get("opponent_plan")
                if isinstance(plan, dict):
                    for key2 in ("cost", "effect"):
                        if isinstance(plan.get(key2), list):
                            walk(plan.get(key2), "%s.opponent_plan.%s" % (p, key2),
                                 entries, False, parent=st,
                                 key="opponent_plan.%s" % key2,
                                 in_control=True, in_opp=True, phase_ctx=pctx)
            elif op == "phase":
                entries2 = list(entries)
                ph_entry = None
                if _scope_header(st) is not None:
                    ph_entry = {"container": steps, "index": i, "step": st,
                                "path": p, "key": "pre_steps"}
                    entries2.append(ph_entry)
                walk(st.get("pre_steps") or [], p + ".pre_steps", entries2,
                     allowed=(allowed and not in_control and not in_opp),
                     parent=st, key="pre_steps", in_control=in_control, in_opp=in_opp,
                     phase_ctx=pctx)
                if ph_entry is not None:
                    # following siblings of this declaration are anchored to it
                    pctx = list(pctx) + [ph_entry]

    walk(root, "steps", [], True)
    return out


def scope_chain_entries(steps, base, line_map):
    """Historical _scope_chain_entries with source locations (module level)."""
    line_map = line_map if isinstance(line_map, dict) else {}
    if not isinstance(steps, list):
        return []
    for idx in range(len(steps) - 1, -1, -1):
        st = steps[idx]
        if not isinstance(st, dict):
            continue
        path = "%s[%d]" % (base, idx)
        hdr = _scope_header(st)
        if hdr is not None:
            line, col = line_map.get(path, (1, 1))
            entry = dict(hdr)
            entry["line"] = line
            entry["column"] = col
            if st.get("op") == "phase":
                return [entry] + scope_chain_entries(st.get("pre_steps") or [], path + ".pre_steps", line_map)
            return [entry] + scope_chain_entries(st.get("follow") or [], path + ".follow", line_map)
        op = st.get("op")
        if op == "scope":
            return scope_chain_entries(st.get("steps") or [], path + ".steps", line_map)
        if op == "if":
            return (scope_chain_entries(st.get("then") or [], path + ".then", line_map)
                    or scope_chain_entries(st.get("else") or [], path + ".else", line_map))
        if op == "branch":
            cases = st.get("cases") or []
            for ci in range(len(cases) - 1, -1, -1):
                case = cases[ci] or {}
                c = scope_chain_entries(case.get("steps") or [],
                                        "%s.cases[%d].steps" % (path, ci), line_map)
                if c:
                    return c
            return scope_chain_entries(st.get("default") or [], path + ".default", line_map)
        if op in ("while", "repeat"):
            return scope_chain_entries(st.get("steps") or [], path + ".steps", line_map)
        return []
    return []


def apply_resume_flatten(doc, line_map, src="", entry_mode=False, orig_paths=None,
                         marker_line=None):
    """Flatten a doc at its (virtual) bare resume marker, in place.

    Everything before the marker is context; the suffix (marker's own block
    remainder, then each outer block's remainder, then top-level remainder) is
    the executable flat `steps`.  Returns None when there is no marker.
    For entry_mode=True: no `doc['resume']` metadata is written and the
    skeleton comes ONLY from the marker's enclosing scope entries (never the
    flat tail-chain heuristic).  `orig_paths` ({id(step): original_path}) keeps
    line_map/path anchors right when a virtual marker was inserted before an
    existing step (entry mode).
    """
    if not isinstance(doc, dict):
        return None
    root_steps = doc.get("steps")
    if not isinstance(root_steps, list):
        return None
    if line_map is None:
        line_map = {}
    if src is None:
        src = ""
    if not isinstance(orig_paths, dict):
        orig_paths = {}

    def orig_of(step, computed):
        try:
            return orig_paths.get(id(step)) or computed
        except Exception:
            return computed

    found = []
    for rec in walk_resume_positions(doc):
        st = rec.get("step")
        if isinstance(st, dict) and st.get("op") == "__resume__":
            found.append(rec)
    if not found:
        return None
    found.sort(key=lambda x: line_map.get(x["path"], (0, 0))[0])
    if not entry_mode:
        # Hand-written resume is banned; only the internal virtual marker of a
        # submission-time dynamic entry (entry_mode=True) may be flattened.
        _ln, _cl = line_map.get(found[0]["path"], (1, 1))
        raise resume_dynamic_only_error(_ln, _cl, _snippet(src, int(_ln or 1)))
    if len(found) > 1:
        first_line = line_map.get(found[0]["path"], (1, 1))[0]
        second = found[1]
        line, col = line_map.get(second["path"], (1, 1))
        raise FlowTextError(
            "text_duplicate_resume",
            "第 %d 行第 %d 列：全文件只能有一个 resume（第 %d 行已经有一个）；resume 标记续写执行起点"
            % (line, col, first_line), line=line, column=col,
            snippet=_snippet(src, line),
            reason="续写入口唯一；把第二个 resume 删掉或在同一个 resume 后按顺序写续写")
    m = found[0]
    line, col = line_map.get(m["path"], (1, 1))
    if not entry_mode and not m.get("allowed"):
        raise FlowTextError(
            "resume_not_in_action_scope",
            "第 %d 行第 %d 列：resume 只能写在最外层 steps 或行动头（activate/chain/summon/...）"
            "的 follow 块内；if/while/branch/scope/opp 假设块内不支持"
            % (line, col), line=line, column=col, snippet=_snippet(src, line),
            reason="resume 表达当前嵌套行动作用域内的退出点；控制流块内的退出点不可定位")
    entries = list(m.get("entries") or [])
    root = root_steps
    cont_slices = []
    skeleton_entries = []
    meta_headers = []
    if entries:
        lv = len(entries)
        deep = entries[-1]
        deep_key = deep.get("key") or "follow"
        deep_prefix = deep["path"] + "." + deep_key
        deep_container = deep["step"].get(deep_key) or []
        deep_slice = [(deep_container[j],
                       orig_of(deep_container[j], "%s[%d]" % (deep_prefix, j)))
                      for j in range(m["index"] + 1, len(deep_container))]
        cont_slices.append(deep_slice)
        counts = [0] * (lv + 1)
        counts[lv] = len(deep_slice)
        for i in range(lv - 2, -1, -1):
            ent = entries[i]
            ekey = ent.get("key") or "follow"
            fol = ent["step"].get(ekey) or []
            nxt = entries[i + 1]
            pre = ent["path"] + "." + ekey
            sl = [(fol[j], orig_of(fol[j], "%s[%d]" % (pre, j)))
                  for j in range(nxt["index"] + 1, len(fol))]
            cont_slices.append(sl)
            counts[i + 1] = len(sl)
        e0 = entries[0]
        root_tail = [(root[j], orig_of(root[j], "steps[%d]" % j))
                     for j in range(e0["index"] + 1, len(root))]
        counts[0] = len(root_tail)
        cont_slices.append(root_tail)
        mode = "nested"
        for e in entries:
            hdr = _scope_header(e["step"])
            if hdr is None:
                continue
            opath = orig_of(e["step"], e["path"])
            ln, cl = line_map.get(opath, (1, 1))
            hdr = dict(hdr)
            hdr["line"] = ln
            hdr["column"] = cl
            if entry_mode:
                hdr["path"] = opath
            skeleton_entries.append(hdr)
        for e in entries:
            hdr = _scope_header(e["step"])
            if hdr is not None:
                meta_headers.append(dict(hdr))
    else:
        prefix = root[:m["index"]]
        deep_slice = [(root[j], orig_of(root[j], "steps[%d]" % j))
                      for j in range(m["index"] + 1, len(root))]
        cont_slices.append(deep_slice)
        counts = [len(deep_slice)]
        mode = "flat"
        if entry_mode:
            skeleton_entries = []
            meta_headers = []
        else:
            skeleton_entries = scope_chain_entries(prefix, "steps", line_map)
            meta_headers = [{k: v for k, v in e.items() if k not in ("line", "column")}
                            for e in skeleton_entries]
    cont = []
    for sl in cont_slices:
        cont.extend(sl)
    new_steps = [s for s, _p in cont]
    pmap = [(p, "steps[%d]" % i) for i, (_s, p) in enumerate(cont)]
    new_map = {}
    for orig, new in pmap:
        for key, loc in line_map.items():
            if key == orig or key.startswith(orig + ".") or key.startswith(orig + "["):
                new_map[new + key[len(orig):]] = loc
    for key, loc in line_map.items():
        if not (key == "steps" or key.startswith("steps.") or key.startswith("steps[")):
            new_map.setdefault(key, loc)
    line_map.clear()
    line_map.update(new_map)
    doc["steps"] = new_steps
    meta = {"mode": ("dynamic" if entry_mode else mode),
            "skeleton": skeleton_entries, "after": counts,
            "path_map": pmap,
            "path_map_rev": dict((new, orig) for orig, new in pmap),
            "marker_line": int(marker_line if marker_line is not None else line),
            "marker_column": int(col), "marker_path": m["path"]}
    if not entry_mode:
        doc["resume"] = {"mode": mode, "skeleton": meta_headers, "after": counts}
        meta["meta_skeleton"] = meta_headers
    return meta


def remap_annotations(doc, path_map):
    """Keep only annotations whose target survives the suffix; remap targets."""
    if not isinstance(doc, dict) or not isinstance(path_map, (list, tuple)):
        return
    anns = doc.get("annotations")
    if not isinstance(anns, list):
        return
    out = []
    for a in anns:
        if not isinstance(a, dict):
            continue
        target = str(a.get("target") or "")
        mapped = None
        for orig, new in path_map:
            if target == orig:
                mapped = new
                break
            if target.startswith(orig + ".") or target.startswith(orig + "["):
                mapped = new + target[len(orig):]
                break
        if mapped is None:
            continue
        item = dict(a)
        item["target"] = mapped
        out.append(item)
    if out:
        doc["annotations"] = out
    else:
        doc.pop("annotations", None)


def step_card_labels(step):
    """Human labels a step answers to (card/name/names/card_id/name_contains)."""
    if not isinstance(step, dict):
        return []
    out = []
    def _add(v):
        s = str(v or "").strip()
        if s and s not in out:
            out.append(s)
    for k in ("card", "name"):
        if isinstance(step.get(k), str):
            _add(step.get(k))
    names = step.get("names")
    if isinstance(names, list):
        for x in names:
            _add(x)
    if step.get("card_id") is not None:
        _add("id:%s" % step.get("card_id"))
    nc = step.get("name_contains")
    if isinstance(nc, list):
        for x in nc:
            _add(x)
    return out


def _entry_label_items(label):
    """Parse a card-label: plain name / id:<n> / [a,b] list."""
    s = str(label or "").strip()
    if s.startswith("id:"):
        return {"kind": "id", "value": s[3:].strip()}
    if s.startswith("[") and s.endswith("]"):
        inner = s[1:-1]
        items = []
        for part in inner.split(","):
            t = part.strip().strip('"').strip("'").strip()
            if t:
                items.append(t)
        return {"kind": "list", "items": items}
    return {"kind": "name", "value": s}


def locator_matches_step(step, op, label):
    """Does one walk step match an entry selector (op + optional label)?"""
    if not isinstance(step, dict):
        return False
    sop = step.get("op")
    if op == "pass" and sop == "chain_pass":
        sop = "pass"
    if sop != op:
        return False
    label = "" if label is None else str(label).strip()
    if op == "phase":
        # Opponent phase anchors are matched here so resolve_entry can report
        # the specific entry_scope_unsupported (Phase 1 only promises our side).
        if not label:
            return True
        return str(step.get("phase") or "").lower() == label.lower()
    if not label:
        return True
    spec = _entry_label_items(label)
    if spec["kind"] == "id":
        try:
            want = int(spec["value"])
        except Exception:
            return False
        cid = step.get("card_id")
        if cid is not None:
            try:
                if int(cid) == want:
                    return True
            except Exception:
                pass
        # 2027-01-02: bare-integer sugar stores the id in names=[<int>]; the id:
        # locator must match it too (sky-03 false-reject: entry "select_card
        # id:9726840" vs template "select_card 9726840" -> names=[9726840]).
        names = step.get("names")
        if isinstance(names, list):
            for x in names:
                try:
                    if int(x) == want:
                        return True
                except Exception:
                    continue
        for k in ("card", "name"):
            v = step.get(k)
            if isinstance(v, str) and v.isdigit() and int(v) == want:
                return True
        return False
    if spec["kind"] == "list":
        pool = []
        for k in ("name_contains", "names"):
            v = step.get(k)
            if isinstance(v, list):
                pool.extend(str(x) for x in v)
            elif isinstance(v, str):
                pool.append(v)
        if isinstance(step.get("card"), str):
            pool.append(step.get("card"))
        if isinstance(step.get("name"), str):
            pool.append(step.get("name"))
        return any(x in pool for x in spec["items"])
    val = spec["value"]
    if isinstance(step.get("card"), str) and step.get("card") == val:
        return True
    if isinstance(step.get("name"), str) and step.get("name") == val:
        return True
    names = step.get("names")
    if isinstance(names, list) and val in [str(x) for x in names]:
        return True
    if step.get("card_id") is not None and val == str(step.get("card_id")):
        return True
    return False


def parse_entry_locator(locator):
    """Parse an entry locator string into a structured selector.

    Forms: `op [card-label] [#N]`, `path:steps[i].follow[j]`, `n:<N>`.
    Raises FlowTextError for malformed locators (code entry_not_found /
    entry_path_invalid)."""
    if not isinstance(locator, str):
        raise FlowTextError("entry_invalid_type", "entry 必须是字符串定位器",
                            reason="entry 类型错误")
    raw = locator
    s = locator.strip()
    if not s:
        raise FlowTextError("entry_not_found", "entry 为空：请写动作选择器（如 activate 卡名）或 path:steps[i]",
                            reason="entry 不能为空")
    if s.startswith("path:"):
        p = s[5:].strip()
        if not p or not _ENTRY_PATH_RE.match(p):
            raise FlowTextError("entry_path_invalid",
                                "entry 的 path 定位器 '%s' 不合法：示例 path:steps[3] / path:steps[0].follow[1]" % s,
                                reason="path 必须是模板步骤树里的 step 路径（不能指向字段、控制块容器或 index 之外）")
        return {"kind": "path", "path": p, "raw": raw}
    m = re.match(r"^n:(\d+)$", s)
    if m:
        n = int(m.group(1))
        if n < 1:
            raise FlowTextError("entry_not_found", "entry 'n:%d' 的序号必须 >= 1" % n,
                                reason="n: 是 1-based 文档序")
        return {"kind": "index", "index": n, "raw": raw}
    occ = None
    occ_explicit = False
    m = re.search(r"#(\d+)$", s)
    if m:
        occ = int(m.group(1))
        occ_explicit = True
        s = s[:m.start()].strip()
    parts = s.split(None, 1)
    if not parts:
        raise FlowTextError("entry_not_found", "entry '%s' 无法解析" % raw,
                            reason="请写 op+卡名选择器或 path:steps[i]")
    op = parts[0].strip()
    label = parts[1].strip() if len(parts) > 1 else ""
    if op == "pass":
        op = "chain_pass"
    if op not in _ENTRY_OPS:
        raise FlowTextError("entry_not_found",
                            "entry '%s' 的 op '%s' 不是可定位的操作词（可用：activate/chain/summon/"
                            "select_card/phase 等，或 path:steps[i]）" % (raw, op),
                            reason="entry 选择器的 op 不在文本 DSL 操作词表内")
    if occ is not None and occ < 1:
        raise FlowTextError("entry_not_found", "entry '%s' 的 #N 必须 >= 1（1-based 文档序）" % raw,
                            reason="occurrence 是 1-based")
    if op in _ENTRY_NO_LABEL_OPS and label:
        raise FlowTextError("entry_not_found",
                            "entry '%s'：op '%s' 不接受卡名选择器；写成 '%s 卡名' 或直接用 op" % (raw, op, op),
                            reason="该 op 没有卡名身份，不能带卡名标签")
    if op == "phase" and not label:
        raise FlowTextError("entry_not_found", "entry '%s'：phase 选择器需要阶段名（如 phase Main1）" % raw,
                            reason="phase 的标签是阶段名")
    if op == "phase" and label.lower() not in [x.lower() for x in _ENTRY_PHASE_NAMES]:
        raise FlowTextError("entry_not_found",
                            "entry '%s'：未知阶段名 '%s'（可用 Draw/Standby/Main1/Battle/Main2/End）" % (raw, label),
                            reason="phase 名称不合法")
    return {"kind": "selector", "op": op, "label": label,
            "occurrence": occ, "occurrence_explicit": occ_explicit, "raw": raw}


def _entry_locator_context(line_map, path, src):
    if isinstance(line_map, dict) and path in line_map:
        line, col = line_map[path]
        return int(line), int(col), _snippet(src or "", int(line)), True
    return 1, 1, "", False


def _entry_error(code, message, line=1, column=1, snippet="", reason="", path=None):
    return FlowTextError(code, message, line=line, column=column, snippet=snippet,
                         reason=reason or message, path=path)


def _entry_step_card(step):
    op = step.get("op") if isinstance(step, dict) else None
    if op == "phase":
        return str(step.get("phase") or "")
    for k in ("card", "name"):
        v = step.get(k) if isinstance(step, dict) else None
        if isinstance(v, str) and v:
            return v
    names = step.get("names") if isinstance(step, dict) else None
    if isinstance(names, list) and names:
        return str(names[0])
    cid = step.get("card_id") if isinstance(step, dict) else None
    if cid is not None:
        return "id:%s" % cid
    return ""


def resolve_entry(doc, entry, line_map=None, src=None):
    """Locate the entry step in a template doc and return its metadata."""
    if not isinstance(doc, dict):
        raise FlowTextError("invalid_flow", "模板 flow 必须是 JSON 对象", reason="顶层必须是对象")
    loc = parse_entry_locator(entry)
    recs = [r for r in walk_resume_positions(doc)
            if isinstance(r.get("step"), dict)
            and r["step"].get("op") not in ("__resume__",)]
    chosen = None
    occurrence = None
    if loc["kind"] == "path":
        for r in recs:
            if r["path"] == loc["path"]:
                chosen = r
                break
        if chosen is None:
            raise _entry_error("entry_path_invalid",
                               "entry 的 path '%s' 在模板步骤树里不存在（必须是某个 step 的路径；"
                               "示例 steps[3] / steps[0].follow[1] / steps[2].steps[0]）" % loc["path"],
                               reason="path 没有落到模板的 step 上")
    elif loc["kind"] == "index":
        n = loc["index"]
        if n > len(recs):
            raise _entry_error("entry_not_found",
                               "entry 'n:%d' 超出模板步骤数（按文档序共 %d 个步骤）" % (n, len(recs)),
                               reason="文档序序号越界")
        chosen = recs[n - 1]
        occurrence = n
    else:
        cands = [r for r in recs
                 if locator_matches_step(r["step"], loc["op"], loc.get("label"))]
        if not cands:
            raise _entry_error("entry_not_found",
                               "entry '%s' 在模板里没有匹配的步骤（op=%s%s）" % (
                                   entry, loc["op"],
                                   (" label=" + str(loc.get("label"))) if loc.get("label") else ""),
                               reason="模板里找不到该操作/卡名；用 flow_tool read 核对模板，或改 path:")
        if len(cands) > 1 and not loc.get("occurrence_explicit"):
            shown = []
            for r in cands[:8]:
                ln, cl, sn, has = _entry_locator_context(line_map, r["path"], src)
                shown.append(("第 %d 行 (%s)" % (ln, r["path"])) if has
                             else "(%s)" % r["path"])
            ln0, cl0, sn0, has0 = _entry_locator_context(line_map, cands[0]["path"], src)
            raise _entry_error(
                "entry_ambiguous",
                "entry '%s' 匹配到 %d 个步骤：%s；请写 occurrence（如 '%s#2'）或 'path:%s'" % (
                    entry, len(cands), "、".join(shown), entry, cands[0]["path"]),
                line=ln0, column=cl0, snippet=sn0,
                reason="同一选择器匹配多个步骤；用 #N（1-based 文档序）或 path: 消歧")
        occ = loc.get("occurrence") or 1
        if occ > len(cands):
            raise _entry_error("entry_not_found",
                               "entry '%s' 指定 occurrence #%d，但只匹配到 %d 个步骤" % (
                                   entry, occ, len(cands)),
                               reason="occurrence 超过匹配数量")
        chosen = cands[occ - 1]
        occurrence = occ
    step = chosen["step"]
    line, col, snippet, has_loc = _entry_locator_context(line_map, chosen["path"], src)
    if not chosen.get("allowed"):
        msg = ("第 %d 行第 %d 列：entry '%s' 所在位置不允许续写起点（只允许最外层 steps、"
               "行动头 follow 与 phase 块内；if/while/branch/scope/opp 假设块内不支持）"
               % (line, col, entry)) if has_loc else (
               "entry '%s' 所在位置不允许续写起点（只允许最外层 steps、行动头 follow 与 phase 块内；"
               "if/while/branch/scope/opp 假设块内不支持）" % entry)
        raise _entry_error("entry_not_in_action_scope", msg, line=line, column=col,
                           snippet=snippet, path=chosen["path"],
                           reason="entry 必须位于 action/phase 作用域内的可续写位置")
    if step.get("op") == "phase" and (step.get("owner") or "you") == "opponent":
        raise _entry_error("entry_scope_unsupported",
                           "entry '%s' 位于 opp phase 块，Phase 1 不支持对方 phase 锚的动态 entry；"
                           "请改用 path: 或删掉 resume 重新规划" % entry,
                           line=line, column=col, snippet=snippet, path=chosen["path"],
                           reason="Phase 1 仅承诺我方 action/phase 作用域")
    for e in ((chosen.get("phase_entries") or [])
              + (chosen.get("entries") or [])):
        est = e.get("step") if isinstance(e, dict) else None
        if (isinstance(est, dict) and est.get("op") == "phase"
                and (est.get("owner") or "you") == "opponent"):
            raise _entry_error("entry_scope_unsupported",
                               "entry '%s' 的外层作用域含 opp phase，Phase 1 不支持；"
                               "请改用 path: 或删掉 resume 重新规划" % entry,
                               line=line, column=col, snippet=snippet, path=chosen["path"],
                               reason="Phase 1 仅承诺我方 action/phase 作用域")
    if not (chosen.get("entries") or []) and chosen["path"] == "steps[0]":
        raise _entry_error("entry_at_flow_start",
                           "entry '%s' 指向 flow 的第一个顶层步骤（前缀为空，不是续写）；"
                           "请直接整份提交（不带 resume/entry）" % entry,
                           line=line, column=col, snippet=snippet, path=chosen["path"],
                           reason="entry 前没有任何已执行上下文；不需要 resume")
    skeleton = []
    # 2027-01-01: `end` is the turn-end declaration itself (a bare end is
    # sugar-expanded to [phase End, end]).  Do not attach the preceding End
    # phase as entry context: a dynamic entry AT end (e.g. from Main1 with an
    # end offer) legitimately plays the End transition itself.
    _phase_ctx = ([] if str(step.get("op") or "") == "end"
                  else (chosen.get("phase_entries") or []))
    for e in (_phase_ctx + (chosen.get("entries") or [])):
        hdr = _scope_header(e.get("step"))
        if hdr is None:
            continue
        hdr = dict(hdr)
        hdr["path"] = e.get("path")
        if isinstance(line_map, dict) and e.get("path") in line_map:
            ln, cl = line_map[e.get("path")]
            hdr["line"] = int(ln)
            hdr["column"] = int(cl)
        else:
            # keep the historical skeleton shape (line/column present) for
            # callers that flatten a doc parsed without a line map
            hdr.setdefault("line", 1)
            hdr.setdefault("column", 1)
        skeleton.append(hdr)
    return {"kind": loc["kind"], "locator": entry, "path": chosen["path"],
            "line": line, "column": col, "op": step.get("op"),
            "card": _entry_step_card(step), "occurrence": occurrence,
            "skeleton": skeleton, "entries": chosen.get("entries") or [],
            "container": chosen["container"], "index": chosen["index"],
            "step": step}


def _entry_meta_from_resolved(resolved, meta, requested=True, locator=None):
    sk = list((meta or {}).get("skeleton") or [])
    out = {"mode": "dynamic", "requested": bool(requested),
           "locator": locator if locator is not None else resolved.get("locator"),
           "path": resolved.get("path"), "line": resolved.get("line"),
           "column": resolved.get("column"), "op": resolved.get("op"),
           "card": resolved.get("card"), "occurrence": resolved.get("occurrence"),
           "skeleton": sk, "skeleton_depth": len(sk), "skeleton_display": "",
           "skeleton_verified": None, "skeleton_evidence": [],
           "verified": None, "evidence": [], "suffix_verified": None,
           "suffix_card_diff": None,
           "template_sha256": None, "instantiated_sha256": None,
           "path_map": list((meta or {}).get("path_map") or []),
           "path_map_rev": dict((meta or {}).get("path_map_rev") or {}),
           "marker_line": (meta or {}).get("marker_line")}
    out["entry_resolved"] = {k: out.get(k) for k in
                              ("path", "line", "column", "op", "card", "occurrence")}
    return out


def flatten_entry_doc(doc, entry, line_map=None):
    """Return (instantiated_doc, entry_meta) for a dynamic resume entry.

    The template doc is not mutated.  The returned doc has no `resume`
    metadata and no virtual marker; its steps are the flattened suffix.
    """
    if not isinstance(doc, dict):
        raise FlowTextError("invalid_flow", "模板 flow 必须是 JSON 对象", reason="顶层必须是对象")
    if doc.get("resume") is not None:
        raise resume_dynamic_only_error(1, 1, snippet=None, json_source=True)
    template = copy.deepcopy(doc)
    recs = walk_resume_positions(template)
    for r in recs:
        if isinstance(r.get("step"), dict) and r["step"].get("op") == "__resume__":
            raise FlowTextError("resume_dynamic_only",
                                "模板步骤树含 __resume__ 标记；手写 resume 渠道已关闭，"
                                "模板必须不含 resume（内部 marker 只由运行时注入）",
                                line=1, column=1, reason=_RESUME_DYNAMIC_ONLY_REASON)
    resolved = resolve_entry(template, entry, line_map, src=None)
    orig_paths = {}
    for r in recs:
        try:
            orig_paths[id(r["step"])] = r["path"]
        except Exception:
            pass
    rec2 = None
    for r in walk_resume_positions(template):
        if r["path"] == resolved["path"]:
            rec2 = r
            break
    if rec2 is None:
        raise _entry_error("entry_not_found", "entry '%s' 定位后无法在模板中重新找到" % entry,
                           reason="内部路径定位失败")
    rec2["container"].insert(rec2["index"], {"op": "__resume__", "__entry__": True})
    lm = dict(line_map) if isinstance(line_map, dict) else {}
    meta = apply_resume_flatten(template, lm, "", entry_mode=True,
                                orig_paths=orig_paths,
                                marker_line=resolved.get("line"))
    if meta is None:
        raise _entry_error("entry_not_found", "entry '%s' 展平失败（模板里没有 marker）" % entry,
                           reason="内部展平失败")
    # 2027-01-01 instant phase: the entry skeleton is the enclosing scope chain
    # PLUS preceding phase context for sibling actions (resolve_entry knows
    # both; apply_resume_flatten only sees enclosing containers).  Always use
    # the resolved skeleton so dynamic-entry phase surface checks see the phase
    # header too.
    meta["skeleton"] = [dict(h) for h in (resolved.get("skeleton") or [])]
    remap_annotations(template, meta.get("path_map") or [])
    out = _entry_meta_from_resolved(resolved, meta, True, entry)
    return template, out


def _validate_entry_params(resume, entry):
    if resume is not None and not isinstance(resume, bool):
        raise FlowTextError("resume_invalid_type",
                            "resume 必须是 true/false 布尔值（实际类型 %s）" % type(resume).__name__,
                            reason="resume 类型错误")
    if entry is not None and not isinstance(entry, str):
        raise FlowTextError("entry_invalid_type",
                            "entry 必须是字符串定位器（实际类型 %s）" % type(entry).__name__,
                            reason="entry 类型错误")
    if isinstance(entry, str) and not entry.strip():
        raise FlowTextError("entry_invalid_type", "entry 必须是非空字符串定位器",
                            reason="entry 不能为空")
    if resume is True:
        if not isinstance(entry, str) or not entry.strip():
            raise FlowTextError("entry_required",
                                "resume=true 必须同时提供 entry 定位器：如 'activate 闪刀起动-连刀' 或 'path:steps[1]'"
                                "（Phase 1 不支持 entry:auto / 省略 entry）",
                                reason="动态续写必须指定开始执行的步骤")
        if entry.strip().lower() == "auto":
            raise FlowTextError("entry_auto_unsupported",
                                "entry:'auto' 属于 Phase 2，当前不支持；请写具体定位器（如 activate 卡名 / path:steps[i]）",
                                reason="Phase 1 不支持自动推导 entry")
    else:
        if entry is not None:
            raise FlowTextError("entry_without_resume",
                                "entry 只在 resume:true 时有效；请同时写 resume:true 或删掉 entry"
                                "（只换续写起点用动态 entry；整份执行不要带 entry）",
                                reason="entry 缺少 resume:true")


def _resume_marker_conflict_error(resume=None, entry=None, line=1, column=1, src=None):
    return FlowTextError(
        "resume_marker_conflict",
        ("第 %d 行第 %d 列：" % (line, column) if src else "") +
        "flow 正文已有裸 resume 标记，不能用 resume/entry 参数改成动态 entry 或取消它；"
        "继续用文内 marker 时省略参数（或 resume:true 不带 entry）；要动态 entry 请先删掉文内 resume"
        "（resume=%r, entry=%r）" % (resume, entry),
        line=line, column=column, snippet=_snippet(src or "", line),
        reason="文内 resume 与动态 entry 不能同时生效")


def walk_settlement_scope_violations(doc):
    """Canonical-JSON scan for the 2027-01-01 scope syntax rule.

    Returns [{code, path, op, message, reason}] for settlement prompt steps
    that are NOT inside a resolution scope.  Canonical JSON has no cost{} /
    effect{} wrappers: an action/chain's `follow` list is the canonical form
    of those blocks, so every follow list is a resolution scope (control flow
    inside it inherits the scope).  A top-level `if`/`while`/`branch`/`phase`
    body is NOT a resolution scope: a prompt step there is just a bare
    prompt answer, exactly what the text parser rejects with
    text_scope_violation.  `chain`/`chain_pass` are action-opening steps and
    `assert` is a checkpoint, so neither is a settlement prompt step.
    """
    out = []
    if not isinstance(doc, dict):
        return out
    prompt_ops = _SETTLEMENT_PROMPT_OPS

    def walk(steps, prefix, in_resolution):
        if not isinstance(steps, list):
            return
        for i, st in enumerate(steps):
            if not isinstance(st, dict):
                continue
            p = "%s[%d]" % (prefix, i)
            op = st.get("op")
            if op in ("try", "any") and in_resolution:
                out.append({
                    "code": "text_control_scope",
                    "path": p + ".op",
                    "op": op,
                    "message": (
                        "%s 是计划层控制节点，不能写在动作/连锁的结算作用域（follow）内；"
                        "可选/备选行动写在主 flow/def 体/phase 平级/if/while/branch 里" % op),
                    "reason": "try/any 不得出现在结算作用域",
                })
            if op in prompt_ops and not in_resolution:
                out.append({
                    "code": "text_scope_violation",
                    "path": p + ".op",
                    "op": op,
                    "message": (
                        "%s 是结算提示步骤，但它在顶层/没有外层动作结算作用域的 follow 内："
                        "select_card/effect_yes/effect_no/option/position/place/announce 只能写在触发它的 "
                        "activate/summon/spsummon/chain 等动作的 follow（文本 DSL 的 effect{}/cost{}）内。"
                        "如实写完整动作计划（activate <卡> 换行 effect { %s ... }）；结算中断后的续写只能用"
                        "提交层动态 entry（同一模板 flow_file + resume:true + entry:'<定位器>'；flow 文件不写 resume，"
                        "手写 resume 报 text_resume_dynamic_only）" % (op, op)),
                    "reason": ("结算提示步骤缺少外层动作/结算作用域；"
                               "文件头裸 select_card 式续写不再合法"),
                })
            if isinstance(st.get("follow"), list):
                walk(st.get("follow"), p + ".follow", True)
            if op == "if":
                walk(st.get("then") or [], p + ".then", in_resolution)
                walk(st.get("else") or [], p + ".else", in_resolution)
            elif op in ("while", "repeat"):
                walk(st.get("steps") or [], p + ".steps", in_resolution)
            elif op == "branch":
                for ci, case in enumerate(st.get("cases") or []):
                    if isinstance(case, dict):
                        walk(case.get("steps") or [], "%s.cases[%d].steps" % (p, ci),
                             in_resolution)
                walk(st.get("default") or [], p + ".default", in_resolution)
            elif op == "scope":
                walk(st.get("steps") or [], p + ".steps", in_resolution)
            elif op == "phase":
                walk(st.get("pre_steps") or [], p + ".pre_steps", in_resolution)
            elif op == "try":
                walk(st.get("steps") or [], p + ".steps", in_resolution)
            elif op == "any":
                for bi, b in enumerate(st.get("branches") or []):
                    if isinstance(b, dict) and isinstance(b.get("steps"), list):
                        walk(b["steps"], "%s.branches[%d].steps" % (p, bi),
                             in_resolution)
            if op == "scope" and isinstance(st.get("opponent_plan"), dict):
                plan = st.get("opponent_plan") or {}
                for key in ("cost", "effect"):
                    if isinstance(plan.get(key), list):
                        walk(plan.get(key), "%s.opponent_plan.%s" % (p, key), True)

    walk(doc.get("steps"), "steps", False)
    # 2027-01-02 sub-flow RFC §1: def bodies obey the same settlement scope rule.
    defs = doc.get("defs")
    if isinstance(defs, dict):
        for name, d in defs.items():
            if isinstance(d, dict):
                walk(d.get("steps"), "defs.%s.steps" % name, False)
    return out


def prepare_doc_from_source(text, flow_id=None, resume=None, entry=None, card_db=None):
    """Single source-preparation entry for compile/flow_work (RFC 3.4 matrix).

    Returns {doc, template_doc, resume_entry, line_map, annotation_lines,
    path_map, format}.  Raises FlowTextError on syntax/entry/conflict errors.
    """
    if not isinstance(text, str):
        raise FlowTextError("text_empty", "flow 源必须是字符串", reason="类型错误")
    if is_text_dsl(text):
        res = parse_flow_text_with_map(text, flow_id=flow_id, card_db=card_db)
        template_doc = res.doc
        if isinstance(template_doc, dict) and template_doc.get("resume"):
            # Defensive: the parser already rejects a bare resume statement.
            raise resume_dynamic_only_error(1, 1, _snippet(text, 1))
        _validate_entry_params(resume, entry)
        if resume is True:
            res2 = parse_flow_text_with_map(text, flow_id=flow_id, entry=entry,
                                            card_db=card_db)
            meta = dict(getattr(res2, "resume_entry", None) or {})
            return {"doc": res2.doc, "template_doc": template_doc,
                    "resume_entry": meta, "line_map": res2.line_map,
                    "annotation_lines": res2.annotation_lines or [],
                    "path_map": list(meta.get("path_map") or []),
                    "format": "text"}
        return {"doc": template_doc, "template_doc": template_doc,
                "resume_entry": None, "line_map": res.line_map,
                "annotation_lines": res.annotation_lines or [],
                "path_map": [], "format": "text"}
    # JSON source
    try:
        doc = json.loads(text)
    except Exception as exc:
        ln = int(getattr(exc, "lineno", 1) or 1)
        col = int(getattr(exc, "colno", 1) or 1)
        raise FlowTextError("json_syntax",
                            "第 %d 行第 %d 列 JSON 语法错误：%s" % (
                                ln, col, str(getattr(exc, "msg", None) or exc)),
                            line=ln, column=col, snippet=_snippet(text, ln),
                            reason="JSON 语法错误（检查该行的逗号/引号/括号）")
    if not isinstance(doc, dict):
        raise FlowTextError("invalid_flow", "flow must be a JSON object", line=1, column=1,
                            snippet=_snippet(text, 1), reason="顶层必须是 JSON 对象")
    template_doc = copy.deepcopy(doc)
    if doc.get("resume") is not None:
        # Canonical/JSON resume metadata is rejected at compile/install: the
        # old in-file resume channel let a continuation point be welded into a
        # template.  Dynamic entry is the only continuation route.
        raise resume_dynamic_only_error(1, 1, _snippet(text, 1), json_source=True)
    _validate_entry_params(resume, entry)
    if resume is True:
        inst, meta = flatten_entry_doc(template_doc, entry)
        return {"doc": inst, "template_doc": template_doc,
                "resume_entry": meta, "line_map": None,
                "annotation_lines": [], "path_map": list(meta.get("path_map") or []),
                "format": "json"}
    return {"doc": template_doc, "template_doc": template_doc,
            "resume_entry": None, "line_map": None,
            "annotation_lines": [], "path_map": [], "format": "json"}



class _Parser(object):
    def __init__(self, text, flow_id=None, entry=None, card_db=None):
        self.src = _strip_bom(text)
        self.n = len(self.src)
        self.i = 0
        self.line_starts = [0] + [m.end() for m in re.finditer("\n", self.src)]
        self.doc = {}
        self.line_map = {}
        self.comments = []
        self._capture = True
        self._terminated = False
        self._returns = False
        self._plan_depth = 0
        # 2027-01-01 scope syntax: >0 while parsing an action/chain cost{} or
        # effect{} block (control-flow blocks inherit the value).  Settlement
        # prompt steps and `return unknown` are only legal there.
        self._res_scope = 0
        self.nodes = {"": {"path": "", "start": 0, "end": self.n, "parent": None,
                           "children": []}}
        self.step_by_path = {}
        self.annotation_lines = []
        self.resume_skeleton = []
        self._pending_resume_skeleton = []
        self._bare = False
        self._resume_path_map = []
        self._nested_resume_info = None
        self.flow_id = flow_id
        self.entry = entry
        self._resume_entry_meta = None
        # Container path (e.g. steps[0].follow / steps[0].follow[0].then)
        # of the `return unknown` statement, recorded by _parse_steps so the
        # serializer can put it back inside the same effect{} scope.
        self._return_container = None
        # 2027-01-01 header meta (@intent/@cards/... at the top of a 3.0 file).
        self.card_db = card_db
        self.header_meta = None
        # 2027-01-01 spsummon macro: resolution-scope kind stack.
        # "effect" = action/chain effect{} (macro allowed), "cost" = cost{},
        # "macro_body" = direct body of spsummon (settlement/return steps
        # not allowed there).  Control-flow blocks are transparent.
        self._res_stack = []
        # 2027-01-02 sub-flow RFC §1: >0 while parsing a def body (phase/end
        # forbidden there; def is a single-phase reusable fragment).
        self._in_def = 0
        self._def_name = None

    def _push_res_scope(self, kind):
        self._res_stack.append(kind)
        self._res_scope += 1

    def _pop_res_scope(self):
        if self._res_stack:
            self._res_stack.pop()
        if self._res_scope > 0:
            self._res_scope -= 1

    # ------------------------------------------------------------ positions
    def _loc(self, pos=None):
        p = self.i if pos is None else pos
        idx = bisect.bisect_right(self.line_starts, p) - 1
        if idx < 0:
            idx = 0
        return idx + 1, p - self.line_starts[idx] + 1

    def _line_of(self, pos):
        return self._loc(pos)[0]

    def _snippet_at(self, line):
        start = self.line_starts[line - 1] if 0 < line <= len(self.line_starts) else 0
        end = self.src.find("\n", start)
        if end < 0:
            end = self.n
        return self.src[start:end].rstrip("\r")[:300]

    def _err(self, code, message, pos=None, reason=""):
        line, col = self._loc(self.i if pos is None else pos)
        raise FlowTextError(code, "第 %d 行第 %d 列：%s" % (line, col, message),
                            line=line, column=col,
                            snippet=self._snippet_at(line), reason=reason or message)

    def _settlement_scope_error(self, op, pos):
        """text_scope_violation for a settlement prompt outside a resolution scope."""
        if self._res_scope > 0:
            return
        self._err(
            "text_scope_violation",
            "%s 是结算提示步骤（引擎提问的选卡/是否/选项/位置/落位/声明），只能写在触发它的 "
            "activate/summon/spsummon/set_monster/set_spell/reposition/chain 等动作的 effect{}（cost 里的"
            "选卡写 cost{}），或这些块内的 if/while/branch 里；不能写在顶层语句序列或 phase 块的直接层。"
            "正确写法：activate <卡名> 换行 effect { %s }。若是效果结算中断后的续写：flow 文件不写 resume"
            "（手写 resume 已停用，报 text_resume_dynamic_only）；用提交层动态 entry（flow_file 指同一模板/库 ref + "
            "resume:true + entry 指向模板中能回答当前提示的步骤），或如实写完整动作计划。" % (op, op),
            pos,
            "结算提示步骤缺少外层动作/结算作用域（应写在 action/chain 的 cost{}/effect{} 内）")

    def _return_scope_error(self, pos):
        """text_scope_violation for `return unknown` outside a resolution scope."""
        if self._res_scope > 0:
            return
        self._err(
            "text_scope_violation",
            "return unknown 只能写在产生未知的行动的 effect{}（或 cost{}）块内，并作为该块最后一条"
            "可执行语句；不能写在文件顶层、phase 块、chain 块直接层或动作头之外。"
            "正确写法：activate <卡名> 换行 effect { ... 换行 return unknown }。"
            "若是结算中断续写：用提交层动态 entry（resume:true + entry；flow 文件不写 resume），"
            "不要用顶层 return unknown 结束文件，也不要在文件里手写 resume。",
            pos,
            "return unknown 缺少外层结算作用域（应写在产生未知的行动 effect{}/cost{} 内）")

    # ------------------------------------------------------------ scanning
    def _peek(self):
        return self.src[self.i] if self.i < self.n else ""

    def _collect_comment(self):
        start = self.i
        line, col = self._loc(start)
        j = self.src.find("\n", start)
        end = self.n if j < 0 else j
        body = self.src[start + 1:end]
        if body.startswith(" ") or body.startswith("\t"):
            body = body[1:]
        if self._capture:
            self.comments.append({"pos": start, "line": line, "col": col, "text": body})
        self.i = end

    def _skip_inline(self):
        while self.i < self.n:
            c = self.src[self.i]
            if c in " \t\r":
                self.i += 1
            elif c == "#":
                self._collect_comment()
            else:
                break

    def _skip_ws(self, newlines=False):
        while self.i < self.n:
            c = self.src[self.i]
            if c in " \t\r":
                self.i += 1
            elif c == "\n" and newlines:
                self.i += 1
            elif c == "#":
                self._collect_comment()
            else:
                break

    def _skip_separators(self):
        while True:
            self._skip_ws(True)
            if self.i < self.n and self.src[self.i] == ";":
                self.i += 1
                continue
            break

    def _read_ident(self):
        m = _IDENT_RE.match(self.src, self.i)
        if not m:
            self._err("text_syntax", "此处需要一个标识符（op/字段名/环境变量），实际是 %r"
                      % self.src[self.i:self.i + 12])
        self.i = m.end()
        return m.group(0)

    def _at_keyword(self, word):
        if not self.src.startswith(word, self.i):
            return False
        j = self.i + len(word)
        return j >= self.n or not (self.src[j].isalnum() or self.src[j] == "_")

    def _peek_ident_at(self, pos):
        m = _IDENT_RE.match(self.src, pos)
        return m.group(0) if m else ""

    def _peek_words(self, count=2):
        """Peek next identifiers after separators without consuming/capturing."""
        save_i, save_cap = self.i, self._capture
        self._capture = False
        out = []
        try:
            self._skip_separators()
            for _ in range(count):
                self._skip_inline()
                w = self._peek_ident_at(self.i)
                if not w:
                    break
                out.append(w)
                self.i += len(w)
        except Exception:
            pass
        self.i, self._capture = save_i, save_cap
        return out

    def _consume_word(self, word):
        self._skip_separators()
        if not self._at_keyword(word):
            self._err("text_syntax", "这里应为 %r" % word)
        self.i += len(word)

    # ------------------------------------------------------------ nodes
    def _add_node(self, path, parent, start):
        if path in self.nodes:
            self._err("text_duplicate_field", "节点路径重复：%s" % path, start)
        node = {"path": path, "start": start, "end": start, "parent": parent,
                "children": []}
        self.nodes[path] = node
        if parent is not None and parent in self.nodes:
            self.nodes[parent]["children"].append(path)
        line, col = self._loc(start)
        self.line_map[path] = (line, col)
        return node

    def _finish_node(self, path, end=None):
        self.nodes[path]["end"] = self.i if end is None else end

    def _register_step(self, path, step):
        if isinstance(step, dict):
            self.step_by_path[path] = step

    # ------------------------------------------------------------ values
    def _parse_quoted(self):
        start = self.i
        self.i += 1
        while self.i < self.n:
            c = self.src[self.i]
            if c == "\\":
                self.i += 2
                continue
            if c == "\"":
                self.i += 1
                break
            if c == "\n":
                self._err("text_unterminated_string", "字符串没有闭合（缺少结束的双引号）",
                          start, "字符串未闭合；含空格/括号/特殊字符的卡名请用双引号包住")
            self.i += 1
        else:
            self._err("text_unterminated_string", "字符串没有闭合（缺少结束的双引号）",
                      start, "字符串未闭合；含空格/括号/特殊字符的卡名请用双引号包住")
        token = self.src[start:self.i]
        try:
            return json.loads(token)
        except Exception as exc:
            self._err("text_syntax", "字符串转义不合法：%s" % str(exc)[:120], start,
                      "字符串使用 JSON 转义")

    def _parse_array(self):
        start = self.i
        self.i += 1
        out = []
        while True:
            self._skip_ws(True)
            if self.i >= self.n:
                self._err("text_unbalanced", "数组缺少 ]", start, "数组未闭合")
            if self.src[self.i] == "]":
                self.i += 1
                return out
            out.append(self._parse_value(True))
            self._skip_ws(True)
            if self.i < self.n and self.src[self.i] == ",":
                self.i += 1

    def _parse_json_object(self):
        start = self.i
        j = self.i
        depth = 0
        in_str = False
        esc = False
        while j < self.n:
            c = self.src[j]
            if in_str:
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
                elif c == "\"":
                    in_str = False
            else:
                if c == "\"":
                    in_str = True
                elif c == "{":
                    depth += 1
                elif c == "}":
                    depth -= 1
                    if depth == 0:
                        j += 1
                        break
            j += 1
        else:
            self._err("text_unbalanced", "JSON 对象缺少 }", start, "JSON 对象未闭合")
        sub = self.src[start:j]
        try:
            val = json.loads(sub)
        except Exception as exc:
            pos = start + int(getattr(exc, "pos", 0) or 0)
            self._err("text_bad_json_value", "嵌入的 JSON 对象不合法：%s"
                      % (getattr(exc, "msg", None) or str(exc))[:140], pos,
                      "花括号内必须是严格 JSON")
        self.i = j
        return val

    def _convert_bare(self, tok):
        if tok == "true":
            return True
        if tok == "false":
            return False
        if tok == "null":
            return None
        if _NUM_RE.match(tok):
            try:
                if any(ch in tok for ch in ".eE"):
                    return float(tok)
                return int(tok)
            except ValueError:
                pass
        return tok

    def _parse_value(self, allow_newlines=False):
        self._skip_ws(allow_newlines)
        if self.i >= self.n or (not allow_newlines and self.src[self.i] == "\n"):
            self._err("text_missing_value", "缺少值（= 之后或期望一个值）")
        c = self.src[self.i]
        if c == "\"":
            return self._parse_quoted()
        if c == "[":
            return self._parse_array()
        if c == "{":
            return self._parse_json_object()
        if c in "])},;:":
            self._err("text_syntax", "此处不应出现 %r" % c)
        if c == "=":
            self._err("text_missing_value",
                      "缺少值（遇到 =）：字符串/卡名含 = 等特殊字符请加双引号"
                      "（如 \"闪刀姬=零露\"），或改用 card_id <数字>"
                      "（如 select_card [76072561] / card_id=76072561；"
                      "单卡可写 select_card 76072561）",
                      None,
                      "裸词里的 = 被当成 key=value 分隔符；卡名/字符串含 =、空格、"
                      "ASCII 括号或 # 时必须加双引号，或改用整数 card_id")
        start = self.i
        while self.i < self.n and self.src[self.i] not in _BARE_STOP:
            self.i += 1
        tok = self.src[start:self.i]
        if not tok:
            self._err("text_syntax", "无法解析此处内容", start)
        return self._convert_bare(tok)

    # ------------------------------------------------------------ conditions
    def _at_cond_end(self, stop_words, stop_chars):
        if self.i >= self.n:
            return True
        if self.src[self.i] in stop_chars:
            return True
        for w in stop_words or ():
            if self._at_keyword(w):
                return True
        return False

    def _match_cond_op(self):
        for op in (">=", "<=", "==", ">", "<"):
            if self.src.startswith(op, self.i):
                self.i += len(op)
                return op
        self._err("text_bad_condition", "数值环境变量之后应为 >=、<=、>、< 或 ==")

    def _parse_cond_expr(self):
        self._skip_inline()
        if self._at_keyword("not"):
            self._read_ident()
            self._skip_inline()
            var = self._read_ident()
            if var not in _BOOL_ENV:
                self._err("text_bad_condition", "not 只适用于布尔环境变量（%s 不是）" % var)
            return {var: False}
        var = self._read_ident()
        if var in _NUMERIC_ENV:
            self._skip_inline()
            op = self._match_cond_op()
            self._skip_inline()
            val = self._parse_value(False)
            if isinstance(val, bool) or not isinstance(val, int):
                self._err("text_bad_condition", "%s 的比较值必须是整数" % var)
            gte, lte = _NUMERIC_ENV[var]
            if op == ">=":
                if not gte:
                    self._err("text_bad_condition", "%s 不支持 >=" % var)
                return {gte: val}
            if op == "<=":
                if not lte:
                    self._err("text_bad_condition", "%s 不支持 <=" % var)
                return {lte: val}
            if op == ">":
                if not gte:
                    self._err("text_bad_condition", "%s 不支持 >" % var)
                return {gte: val + 1}
            if op == "<":
                if not lte:
                    self._err("text_bad_condition", "%s 不支持 <" % var)
                return {lte: val - 1}
            if not (gte and lte):
                self._err("text_bad_condition", "%s 不支持 ==" % var)
            return {gte: val, lte: val}
        if var in _BOOL_ENV:
            self._skip_inline()
            if self.src.startswith("==", self.i):
                self.i += 2
                self._skip_inline()
                val = self._parse_value(False)
                if not isinstance(val, bool):
                    self._err("text_bad_condition", "布尔环境变量 %s 只能与 true/false 比较" % var)
                return {var: val}
            return {var: True}
        if var == "turn_player":
            self._skip_inline()
            if not self.src.startswith("==", self.i):
                self._err("text_bad_condition", "turn_player 请写成 turn_player == you|opponent")
            self.i += 2
            self._skip_inline()
            val = self._parse_value(False)
            if val not in ("you", "opponent"):
                self._err("text_bad_condition", "turn_player 只能是 you 或 opponent")
            return {"turn_player": val}
        if var == "phase":
            self._skip_inline()
            self._consume_word("in")
            self._skip_inline()
            val = self._parse_value(True)
            if not isinstance(val, list) or any(not isinstance(x, str) for x in val):
                self._err("text_bad_condition", "phase in [..] 需要阶段名列表")
            return {"phase_in": val}
        if var in _NAME_ENV:
            self._skip_inline()
            val = self._parse_value(True)
            # 2027-01-01 single-card sugar: a lone card name (no [..]) expands
            # to the canonical one-element names array.  This env variable only
            # accepts names, so ints still fall through to the type error.
            val = _expand_card_array(val)
            if not isinstance(val, list) or any(not isinstance(x, str) for x in val):
                self._err("text_bad_condition",
                          "%s 需要卡名列表 [..] 或单个卡名（如 %s 灰流丽；元素只接受卡名）"
                          % (var, var))
            return {var: val}
        self._err("text_bad_condition", "未知环境变量 %r（只支持只读环境变量清单，见规范 §7）" % var)

    def _parse_condition(self, stop_words=(), stop_chars="\n;{}"):
        self._skip_inline()
        cond = {}
        first = True
        while True:
            self._skip_inline()
            if self._at_cond_end(stop_words, stop_chars):
                break
            if not first:
                if self._at_keyword("and"):
                    self._read_ident()
                    self._skip_inline()
                else:
                    self._err("text_bad_condition",
                              "条件表达式之间只能用 and 连接（不支持 or/括号/算术）")
            expr = self._parse_cond_expr()
            for k, v in expr.items():
                if k in cond:
                    self._err("text_duplicate_field", "条件键 %s 重复" % k)
                cond[k] = v
            first = False
        if not cond:
            self._err("text_missing_condition", "缺少条件表达式（如 you_lp >= 5000）")
        return cond

    # ------------------------------------------------------------ statements
    def _end_statement(self, allow_brace=False):
        self._skip_inline()
        if self.i >= self.n:
            return
        c = self.src[self.i]
        if c in "\n;}":
            return
        if allow_brace and c == "{":
            return
        self._err("text_trailing", "语句结束后出现多余内容 %r" % self.src[self.i:self.i + 16])

    def _set_top(self, key, val, line, col, pos=None):
        if key in self.doc:
            self._err("text_duplicate_field", "顶层字段 %s 重复" % key, pos)
        self.doc[key] = val

    def _check_version(self):
        """Consume an optional version comment; return 'legacy'|'bare'|None."""
        t = self.src
        stripped = t.lstrip(" \t\r\n")
        lead = len(t) - len(stripped)
        m = _VERSION_RE.match(stripped)
        if not m:
            return None
        ver = m.group(1)
        mode = _TEXT_VERSION_MODES.get(ver)
        if mode != "bare":
            off = t.find("ygo-flow-text/")
            self._err("text_unsupported_version",
                      "不支持的文本 flow 版本 ygo-flow-text/%s（只支持 3 / 3.0 裸正文；"
                      "旧的带声明写法 2 / 2.0、steps 包裹、顶层 resume {}、when/require 已移除）" % ver,
                      off, "删掉声明外壳，直接写执行语句；续写用提交 JSON 的 resume:true+entry（flow 文件不写 resume）")
        # the version marker is a header, not an annotation comment
        end = self.src.find("\n", lead)
        self.i = self.n if end < 0 else end + 1
        return mode

    def _skip_comments_and_space(self, i):
        n = self.n
        src = self.src
        while i < n:
            c = src[i]
            if c in " \t\r\n;":
                i += 1
                continue
            if c == "#":
                j = src.find("\n", i)
                i = n if j < 0 else j + 1
                continue
            break
        return i

    def _detect_bare_mode(self):
        """No version line: legacy files start with a declaration / steps {;
        bare 3.0 files start directly with statements (an optional auto block
        may precede them)."""
        src = self.src
        n = self.n
        i = self._skip_comments_and_space(self.i)
        if i >= n:
            return True
        m = _IDENT_RE.match(src, i)
        if not m:
            return True
        w = m.group(0)
        j = m.end()
        while j < n and src[j] in " \t":
            j += 1
        if w == "auto" and j < n and src[j] == "{":
            depth = 0
            k = j
            in_str = False
            esc = False
            while k < n:
                ch = src[k]
                if in_str:
                    if esc:
                        esc = False
                    elif ch == "\\":
                        esc = True
                    elif ch == '"':
                        in_str = False
                else:
                    if ch == '"':
                        in_str = True
                    elif ch == "{":
                        depth += 1
                    elif ch == "}":
                        depth -= 1
                        if depth == 0:
                            k += 1
                            break
                k += 1
            i = self._skip_comments_and_space(k)
            if i >= n:
                return True
            m = _IDENT_RE.match(src, i)
            if not m:
                return True
            w = m.group(0)
            j = m.end()
            while j < n and src[j] in " \t":
                j += 1
        if w in _LEGACY_TOP_WORDS:
            return False
        if w in ("when", "require"):
            return False
        return True

    def parse(self):
        # 3.0 only: bare executable body; the legacy declaration shell / steps
        # wrapper / top-level resume {} / when/require are intentionally gone.
        self._check_version()
        self._parse_header_meta()
        self._bare = True
        self._parse_bare()
        # bare `resume` entry marker: flatten the tree after the marker into the
        # executable continuation sequence and keep the skeleton for rendering.
        if self.entry is not None:
            # 2027-01-01 dynamic entry: a virtual bare resume marker is inserted
            # right before the entry step in the parsed tree; the same flatten
            # rules then produce the executable suffix (no doc['resume']).
            _marks = [r for r in walk_resume_positions(self.doc)
                      if isinstance(r.get("step"), dict)
                      and r["step"].get("op") == "__resume__"]
            if _marks:
                _ln = int(self.line_map.get(_marks[0]["path"], (1, 1))[0] or 1)
                raise _resume_marker_conflict_error(None, self.entry, _ln, 1, self.src)
            _orig = {}
            for _r in walk_resume_positions(self.doc):
                try:
                    _orig[id(_r["step"])] = _r["path"]
                except Exception:
                    pass
            _resolved = resolve_entry(self.doc, self.entry, self.line_map, src=self.src)
            _resolved["container"].insert(
                _resolved["index"], {"op": "__resume__", "__entry__": True})
            _meta = apply_resume_flatten(
                self.doc, self.line_map, self.src, entry_mode=True,
                orig_paths=_orig, marker_line=_resolved.get("line"))
            if _meta is None:
                raise FlowTextError("entry_not_found",
                                    "entry '%s' 展平失败" % self.entry,
                                    reason="内部展平失败")
            self._resume_path_map = _meta.get("path_map") or []
            # 2027-01-01 instant phase: keep the resolved phase context in the
            # dynamic-entry skeleton (apply_resume_flatten only sees enclosing
            # containers, not preceding phase anchors for sibling actions).
            _meta["skeleton"] = [dict(h) for h in (_resolved.get("skeleton") or [])]
            self._resume_entry_meta = _entry_meta_from_resolved(
                _resolved, _meta, True, self.entry)
            self.resume_skeleton = []
            self._nested_resume_info = None
        elif self._nested_resume_info is None:
            self._resolve_nested_resume()
        if "id" not in self.doc:
            self.doc["id"] = self._flow_id_value()
        if not self.doc.get("steps") and not self.doc.get("defs"):
            raise FlowTextError("text_empty", "文本 flow 没有可执行语句", 1, 1, "",
                                "至少写一个执行语句（如 activate / summon / end）")
        # 2027-01-01 flow.auto removed: mechanical defaults are unconditional, so
        # the parser no longer injects synthetic resolution_fallback declarations
        # (they would also break round-trip of raw nested steps).
        self._resolve_annotations()
        self._remap_resume_annotations()
        if self._returns:
            _ret = {"reason": "unknown"}
            _rc = self._return_container
            if self._resume_path_map:
                # in-file resume / dynamic entry flatten: the executable suffix
                # is the flat top-level sequence and the return ends it.
                _rc = "steps"
            if isinstance(_rc, str) and _rc:
                _ret["container"] = _rc
            self.doc["returns"] = [_ret]
        return self.doc

    # ------------------------------------------------------ v3.0 bare body
    def _header_cards(self, raw, pos):
        """Split @cards into card ids (numeric) / names (deferred resolution)."""
        out = []
        for tok in re.split(r"[,，]", raw or ""):
            tok = tok.strip()
            if not tok or tok == "-":
                continue
            if re.fullmatch(r"[0-9]+", tok):
                out.append(int(tok))
                continue
            if self.card_db is not None:
                try:
                    hits = None
                    if hasattr(self.card_db, "by_name_all"):
                        hits = self.card_db.by_name_all(tok)
                    if hits is None:
                        info = self.card_db.by_name(tok)
                        hits = ([info] if info else [])
                except Exception:
                    hits = []
                if not hits:
                    self._err("text_meta_card_unknown",
                              "@cards 卡名解析失败：%r 不在 cards.cdb 中（写卡号或正确卡名；"
                              "line 可写 @cards: -）" % tok, pos,
                              "头注释 @cards 卡名无法解析（防过滤悄悄失效）")
                if len(hits) > 1:
                    self._err("text_meta_card_ambiguous",
                              "@cards 卡名有歧义：%r 匹配 %d 张卡，请改写成卡号" % (tok, len(hits)),
                              pos, "头注释 @cards 卡名歧义")
                info = hits[0] if isinstance(hits[0], dict) else {}
                if info.get("id") is None:
                    self._err("text_meta_card_unknown",
                              "@cards 卡名解析失败：%r 无卡号" % tok, pos,
                              "头注释 @cards 卡名无法解析")
                out.append(int(info.get("id")))
            else:
                out.append(tok)
        return out

    def _parse_header_meta(self):
        """Consume the leading document-comment block when it carries meta.

        2027-01-01 T1: every line is `# @key: value`; header meta is optional
        (user ruling: at duel time a flow may be untagged and still usable).
        Only an explicit metadata line turns the leading block into a header;
        plain leading comments keep their legacy annotation behaviour.  @note
        lines stay in the normal annotation channel.
        """
        src = self.src
        n = self.n
        save_i = self.i
        i = self.i
        block = []
        # collect the first contiguous block of blank lines / comment-only lines
        while i < n:
            line_start = i
            j = src.find("\n", i)
            line_end = n if j < 0 else j
            raw = src[line_start:line_end].rstrip("\r")
            stripped = raw.lstrip(" \t")
            if stripped.startswith("#"):
                indent = len(raw) - len(stripped)
                body = stripped[1:]
                if body.startswith(" ") or body.startswith("\t"):
                    body = body[1:]
                block.append((line_start + indent, line_start, body, line_end,
                              (line_end + 1) if j >= 0 else n))
                i = (line_end + 1) if j >= 0 else n
                continue
            if stripped == "":
                i = (line_end + 1) if j >= 0 else n
                continue
            break
        meta_lines = []
        for _pos, line_start, body, _le, _next in block:
            m = _HEADER_META_RE.match(body.strip())
            if m and m.group(1) != "note":
                meta_lines.append((_pos, line_start, body.strip(), m))
        if not meta_lines:
            self.i = save_i
            return
        # This leading block IS the document header: consume all its comment
        # lines (plain comments inside a header block are not annotations).
        end_i = save_i
        meta = {}
        seen = {}
        for pos, line_start, body, _le, next_i in block:
            end_i = max(end_i, next_i)
            sbody = body.strip()
            if sbody.startswith("@note:"):
                line, col = self._loc(pos)
                self.comments.append({"pos": pos, "line": line, "col": col,
                                      "text": sbody})
                continue
            m = _HEADER_META_RE.match(sbody)
            if not m:
                continue
            key = m.group(1)
            val = m.group(2).strip()
            line, col = self._loc(pos)
            if key not in HEADER_META_KEYS:
                self._err("text_meta_unknown_key",
                          "@%s 不是允许的头注释 key；允许集合：%s（@note 仍作普通注释）"
                          % (key, ", ".join("@" + k for k in HEADER_META_KEYS)),
                          pos, "头注释 key 未知")
            if key in seen:
                self._err("text_meta_duplicate_key",
                          "@%s 在文件头重复出现（首次在第 %d 行）" % (key, seen[key]), pos,
                          "头注释重复 key")
            seen[key] = line
            if val == "":
                self._err("text_meta_empty_value", "@%s 的值为空" % key, pos,
                          "头注释空值")
            if key == "cards":
                cards = self._header_cards(val, pos)
                if len(cards) > 24:
                    self._err("text_meta_cards_too_many",
                              "@cards 最多 24 张卡（当前 %d）" % len(cards), pos,
                              "头注释关联卡过多")
                meta[key] = cards
            elif key == "when":
                try:
                    wv = json.loads(val)
                except Exception as exc:
                    self._err("text_meta_when_invalid",
                              "@when 必须是 JSON 对象（现有 flow.when 条件语法）：%s"
                              % str(exc)[:120], pos, "头注释 @when JSON 解析失败")
                if not isinstance(wv, dict):
                    self._err("text_meta_when_invalid",
                              "@when 必须是 JSON 对象（例如 {\"phase_in\":[\"Main1\"]}）",
                              pos, "头注释 @when 必须是对象")
                meta[key] = wv
            elif key == "kind":
                if val not in FLOW_META_KINDS:
                    self._err("text_meta_kind_invalid",
                              "@kind 非法：%r；允许：%s（card_template=单卡模板，line=多步线，"
                              "response=响应模板）" % (val, " | ".join(FLOW_META_KINDS)),
                              pos, "头注释 @kind 非法")
                meta[key] = val
            elif key == "intent":
                if len(val) > 400:
                    self._err("text_meta_too_long", "@intent 最多 400 字", pos,
                              "头注释 @intent 过长")
                meta[key] = val.replace("\r", " ").replace("\n", " ").strip()
            elif key == "requires":
                if len(val) > 600:
                    self._err("text_meta_too_long", "@requires 最多 600 字", pos,
                              "头注释 @requires 过长")
                meta[key] = val.replace("\r", " ").replace("\n", " ").strip()
            elif key == "axis":
                if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,63}", val):
                    self._err("text_meta_axis_invalid",
                              "@axis 值非法：%r（小写字母/数字/._-，如 sky-striker）" % val,
                              pos, "头注释 @axis 非法")
                meta[key] = val
            self.line_map["meta." + key] = (line, col)
        # Required fields for a declared header (a present header must be
        # complete; flows with no header at all remain valid legacy/untagged).
        missing = [k for k in ("intent", "kind", "requires") if not meta.get(k)]
        if not meta.get("cards") and meta.get("kind") in ("card_template", "response"):
            missing.append("cards")
        if missing:
            self._err("text_meta_required",
                      "flow 头注释缺少必填项：%s（写全 @intent/@cards/@kind/@requires；"
                      "完全不用头注释的 flow 仍可编译=untagged）" % ", ".join("@" + x for x in missing),
                      meta_lines[0][0], "头注释必填项缺失")
        first_line, first_col = self._loc(meta_lines[0][0])
        self.line_map["meta"] = (first_line, first_col)
        self.header_meta = meta
        self.i = end_i

    def _auto_flow_id(self):
        payload = {"steps": self.doc.get("steps"), "auto": self.doc.get("auto")}
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return "flow-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:10]

    def _flow_id_value(self):
        """id from the caller's file name when given (flow_work/compile pass the
        file stem), else a deterministic content hash."""
        fid = self.flow_id
        if isinstance(fid, str):
            clean = re.sub(r"[^A-Za-z0-9_.-]", "-", fid.strip())[:60]
            if clean and re.match(r"^[A-Za-z0-9]", clean):
                return clean
        return self._auto_flow_id()

    def _parse_bare(self):
        """v3.0: optional auto block, then bare statements until EOF."""
        self.doc = {"schema": SCHEMA, "text_form": "bare"}
        if isinstance(self.header_meta, dict) and self.header_meta:
            self.doc["meta"] = self.header_meta
        # register the body container before leading comments are collected so
        # a comment before the first statement targets that statement (not the
        # container).
        # start on the previous line so a comment on the first body line still
        # lies strictly inside the container node.
        steps_start = max(0, self.i - 1)
        self._add_node("steps", "", steps_start)
        # optional leading mechanical declarations: auto { ... } and raw-JSON
        # response/phase_policy (not installation conditions).
        while True:
            self._skip_separators()
            words = self._peek_words(1)
            if not words:
                break
            w = words[0]
            save = self.i
            if w == "auto":
                self._consume_word("auto")
                self._skip_inline()
                if self._peek() != "{":
                    self.i = save
                    break
                self._err("text_auto_removed",
                          "auto 块已移除（2027-01-01）：机械默认由执行层无条件处理"
                          "（select_card count=min / select_option index=0 / "
                          "select_position face_up_attack / select_place 首个合法落位 / "
                           "select_yesno 默认 yes；select_effect_yn 仅无活跃 flow 覆盖时默认 yes，活跃 flow 未声明的可选诱发由计划主动答 no）；非机械决策请写显式步骤或 chain",
                          save, "flow.auto 不再存在")
            if w in ("response", "phase_policy"):
                self._consume_word(w)
                self._skip_inline()
                if self._peek() != ":":
                    self.i = save
                    break
                self.i += 1
                self._skip_inline()
                val = self._parse_value(False)
                self._add_node(w, "", save)
                self._set_top(w, val, *self._loc(save))
                self._finish_node(w)
                self._end_statement()
                continue
            break
        steps = self._parse_bare_steps()
        self.doc["steps"] = steps
        self._finish_node("steps")

    def _shift_top_paths_from(self, at):
        """Renumber top-level steps[i] paths >= at after inserting a step.

        Keeps line_map / node tree / annotations in sync with the parsed tree
        when the bare-`end` sugar inserts an implicit `phase End` step.
        """
        def shift_key(k):
            m = re.match(r"^steps\[(\d+)\](.*)$", str(k or ""))
            if not m:
                return k
            n = int(m.group(1))
            if n < at:
                return k
            return "steps[%d]%s" % (n + 1, m.group(2))
        self.line_map = dict((shift_key(k), v) for k, v in (self.line_map or {}).items())
        self.step_by_path = dict((shift_key(k), v)
                                 for k, v in (self.step_by_path or {}).items())
        new_nodes = {}
        for p, n in (self.nodes or {}).items():
            if not isinstance(n, dict):
                continue
            nn = dict(n)
            nn["path"] = shift_key(p)
            if isinstance(nn.get("parent"), str):
                nn["parent"] = shift_key(nn["parent"])
            if isinstance(nn.get("children"), list):
                nn["children"] = [shift_key(x) for x in nn["children"]]
            new_nodes[nn["path"]] = nn
        self.nodes = new_nodes
        anns = self.doc.get("annotations")
        if isinstance(anns, list):
            for a in anns:
                if isinstance(a, dict) and isinstance(a.get("target"), str):
                    a["target"] = shift_key(a["target"])

    def _parse_bare_steps(self):
        steps = []
        phase_ctx = None
        while True:
            self._skip_separators()
            if self.i >= self.n:
                break
            if self._terminated:
                self._err("text_syntax", "return unknown 之后不能再有可执行语句")
            if self._at_keyword("def"):
                # 2027-01-02 sub-flow RFC §1.1: top-level def block; registers
                # into doc["defs"], not a main-flow step.
                self._parse_def()
                continue
            idx = len(steps)
            path = "steps[%d]" % idx
            st = self._parse_stmt(path, "steps")
            if st is not None:
                if st.get("op") == "phase" and (st.get("owner") or "you") == "you":
                    phase_ctx = st.get("phase")
                    steps.append(st)
                elif st.get("op") == "end" and phase_ctx != "End":
                    # 2027-01-01 sugar: bare end without explicit phase End =
                    # implicit [phase End, end]; the common shorthand.
                    _line = self.line_map.get("steps[%d]" % idx, self._loc(0))
                    self._shift_top_paths_from(idx)
                    self.line_map["steps[%d]" % idx] = _line
                    steps.append({"op": "phase", "phase": "End"})
                    steps.append(st)
                    phase_ctx = "End"
                else:
                    steps.append(st)
        return steps

    # -------------------------------------------------- nested bare resume
    def _peek_bare_resume(self):
        """If the next token is a bare `resume` (not `resume {`), return its pos."""
        save_i, save_cap = self.i, self._capture
        self._capture = False
        try:
            self._skip_inline()
            if not self._at_keyword("resume"):
                return None
            m = _IDENT_RE.match(self.src, self.i)
            j = m.end()
            while j < self.n and self.src[j] in " \t\r":
                j += 1
            if j < self.n and self.src[j] == "{":
                return None
            return self.i
        finally:
            self.i, self._capture = save_i, save_cap

    def _parse_bare_resume_marker(self, path, parent, start, container_end, follow, tail_base):
        """Hand-written bare `resume` is rejected (2027-01-01 user ruling).

        The old in-place resume marker welded a continuation point into the
        flow file, so the template could not be reused.  Continuation is only
        submission-time dynamic entry (resume:true + entry)."""
        self._err("text_resume_dynamic_only", _RESUME_DYNAMIC_ONLY_MSG, start,
                  _RESUME_DYNAMIC_ONLY_REASON)

    def _resolve_nested_resume(self):
        """v3.0 bare `resume` entry marker (delegates to apply_resume_flatten)."""
        meta = apply_resume_flatten(self.doc, self.line_map, self.src, entry_mode=False)
        if meta is None:
            return
        self._resume_path_map = meta.get("path_map") or []
        self.resume_skeleton = meta.get("skeleton") or []
        self._nested_resume_info = self.doc.get("resume")

    def _remap_resume_annotations(self):
        if not self._resume_path_map:
            return
        anns = self.doc.get("annotations")
        if not isinstance(anns, list):
            return
        out = []
        for a in anns:
            if not isinstance(a, dict):
                continue
            target = str(a.get("target") or "")
            mapped = None
            for orig, new in self._resume_path_map:
                if target == orig:
                    mapped = new
                    break
                if target.startswith(orig + ".") or target.startswith(orig + "["):
                    mapped = new + target[len(orig):]
                    break
            if mapped is None:
                continue
            item = dict(a)
            item["target"] = mapped
            out.append(item)
        if out:
            self.doc["annotations"] = out
        else:
            self.doc.pop("annotations", None)

    # ------------------------------------------------------------ resume
    def _scope_chain_entries(self, steps, base):
        """Like tail_scope_chain(), but keep source paths/line numbers."""
        if not isinstance(steps, list):
            return []
        for idx in range(len(steps) - 1, -1, -1):
            st = steps[idx]
            if not isinstance(st, dict):
                continue
            path = "%s[%d]" % (base, idx)
            hdr = _scope_header(st)
            if hdr is not None:
                line, col = self.line_map.get(path, self._loc(0))
                entry = dict(hdr)
                entry["line"] = line
                entry["column"] = col
                if st.get("op") == "phase":
                    return [entry] + self._scope_chain_entries(
                        st.get("pre_steps") or [], path + ".pre_steps")
                return [entry] + self._scope_chain_entries(
                    st.get("follow") or [], path + ".follow")
            op = st.get("op")
            if op == "scope":
                return self._scope_chain_entries(st.get("steps") or [], path + ".steps")
            if op == "if":
                return (self._scope_chain_entries(st.get("then") or [], path + ".then")
                        or self._scope_chain_entries(st.get("else") or [], path + ".else"))
            if op == "branch":
                cases = st.get("cases") or []
                for ci in range(len(cases) - 1, -1, -1):
                    case = cases[ci] or {}
                    c = self._scope_chain_entries(
                        case.get("steps") or [], "%s.cases[%d].steps" % (path, ci))
                    if c:
                        return c
                return self._scope_chain_entries(st.get("default") or [], path + ".default")
            if op in ("while", "repeat"):
                return self._scope_chain_entries(st.get("steps") or [], path + ".steps")
            return []
        return []

    def _at_top_resume(self):
        save = self.i
        self._skip_inline()
        m = _IDENT_RE.match(self.src, self.i)
        if not m or m.group(0) != "resume":
            self.i = save
            return False
        j = m.end()
        while j < self.n and self.src[j] in " \t\r":
            j += 1
        if j >= self.n or self.src[j] != "{":
            self.i = save
            return False
        return True

    def _begin_resume(self):
        """Discard executable context; keep top-level plan metadata.

        A continuation file keeps the previous flow (and its `return unknown`
        cut) as human-readable context, then adds a top-level `resume { }`
        block.  The context steps are NOT compiled or replayed: only the
        `resume` block becomes the executable plan, starting at the current
        engine prompt.  Top-level directives (schema/id/deck/when/auto/...)
        stay in force unless the continuation edits them.
        """
        self._pending_resume_skeleton = self._scope_chain_entries(
            self.doc.get("steps") or [], "steps")
        self.doc.pop("steps", None)
        self._returns = False
        self._terminated = False
        self.step_by_path = {}
        self.comments = []
        self.nodes = {"": {"path": "", "start": 0, "end": self.n, "parent": None,
                           "children": []}}
        self.line_map = {k: v for k, v in self.line_map.items()
                         if k != "steps" and not k.startswith("steps.")}

    def _parse_resume_block(self):
        self._skip_inline()
        start = self.i
        line, col = self._loc(start)
        word = self._read_ident()
        if word != "resume":
            self._err("text_syntax", "这里应为 resume", start)
        self._skip_inline()
        if self._peek() != "{":
            self._err("text_syntax", "resume 之后必须跟 { ... } 块", start)
        self.i += 1
        self._begin_resume()
        self._add_node("steps", "", start)
        steps = self._parse_steps("steps", "steps", 0)
        self._expect_close_brace()
        self.doc["steps"] = steps
        self.resume_skeleton = list(self._pending_resume_skeleton)
        self._finish_node("steps")
        self._end_statement()

    def _parse_top(self):
        self._skip_inline()
        start = self.i
        line, col = self._loc(start)
        word = self._read_ident()
        self._skip_inline()
        if word in ("when", "require") and self._peek() != ":":
            self._add_node(word, "", start)
            cond = self._parse_condition(stop_chars="\n;")
            self._set_top(word, cond, line, col, start)
            self._end_statement()
            self._finish_node(word)
            return
        if word == "steps" and self._peek() == "{":
            self._add_node("steps", "", start)
            self.i += 1
            steps = self._parse_steps("steps", "steps", 0)
            self._expect_close_brace()
            self._set_top("steps", steps, line, col, start)
            self._finish_node("steps")
            self._end_statement()
            return
        if word == "auto" and self._peek() == "{":
            self._err("text_auto_removed",
                      "auto 块已移除（2027-01-01）：机械默认由执行层无条件处理；"
                      "非机械决策请写显式步骤或 chain", start, "flow.auto 不再存在")
        if word == "raw" and self._peek() != ":":
            val = self._parse_value(False)
            if not isinstance(val, dict):
                self._err("text_syntax", "顶层 raw 之后必须是 JSON 对象", self.i)
            for k, v in val.items():
                if isinstance(k, str):
                    self._set_top(k, v, line, col, start)
            self._end_statement()
            return
        if self._peek() != ":":
            self._err("text_unknown_directive",
                      "顶层指令 %r 需要写成 \"key: value\"，或用 steps { ... } / auto { ... } / when <条件> / raw {...}"
                      % word, start)
        self.i += 1
        self._skip_inline()
        val = self._parse_value(False)
        self._add_node(word, "", start)
        self._set_top(word, val, line, col, start)
        self._finish_node(word)
        self._end_statement()

    def _expect_close_brace(self):
        self._skip_separators()
        if self._peek() != "}":
            self._err("text_unbalanced", "缺少 }")
        self.i += 1

    def _parse_auto_block(self):
        auto = {}
        while True:
            self._skip_separators()
            if self.i >= self.n:
                self._err("text_unbalanced", "auto 块缺少 }")
            if self.src[self.i] == "}":
                return auto
            line, col = self._loc(self.i)
            key = self._read_ident()
            if key in auto:
                self._err("text_duplicate_field", "auto 键 %s 重复" % key)
            self._skip_inline()
            if self._peek() == ":":
                self.i += 1
                self._skip_inline()
                auto[key] = self._parse_value(False)
                self._end_statement()
                continue
            obj = {}
            while True:
                self._skip_inline()
                if self.i >= self.n or self.src[self.i] in "\n;}":
                    break
                k = self._read_ident()
                if k in obj:
                    self._err("text_duplicate_field", "auto.%s 参数 %s 重复" % (key, k))
                self._skip_inline()
                if self._peek() != "=":
                    self._err("text_syntax", "auto 条目应为 key=value 或 key: value")
                self.i += 1
                self._skip_inline()
                _val = self._parse_value(False)
                if k == "names" and key in ("select_card", "select_chain"):
                    # 2027-01-01 single-card sugar for auto names= too.
                    _val = _expand_card_array(_val)
                obj[k] = _val
            if not obj:
                self._err("text_syntax", "auto 条目 %s 缺少参数（或改用 %s: <JSON>）" % (key, key))
            auto[key] = obj
            self._end_statement()

    def _parse_steps(self, container, parent, start_index=0):
        steps = []
        while True:
            self._skip_separators()
            if self.i >= self.n:
                self._err("text_unbalanced", "步骤块缺少 }（%s）" % container)
            if self.src[self.i] == "}":
                return steps
            if self._terminated:
                self._err("text_syntax", "return unknown 之后不能再有可执行语句")
            idx = start_index + len(steps)
            path = "%s[%d]" % (container, idx)
            st = self._parse_stmt(path, parent)
            if st is None and self._terminated and self._return_container is None:
                # `return unknown` is not a step; remember which block scope
                # holds it (must end up inside an effect{}/cost{}).
                self._return_container = container
            if st is not None:
                steps.append(st)

    # ------------------------------------------------------------ actions
    def _apply_header_positional(self, step, op, val, path, start=None):
        if op in _HEADER_OPS or op == "chain":
            if isinstance(val, bool):
                self._err("text_bad_positional", "%s 的位置参数不能是布尔值" % op)
            if isinstance(val, str):
                key = "card"
            elif isinstance(val, int):
                key = "card_id"
            else:
                self._err("text_bad_positional", "%s 的位置参数应为卡名或整数卡号" % op)
        elif op in _ACTION_KINDS:
            if isinstance(val, str):
                key = "card"
            elif isinstance(val, int):
                key = "card_id"
            else:
                self._err("text_bad_positional", "opp 动作的位置参数应为卡名或整数卡号")
        else:
            self._err("text_bad_positional", "%s 不接受位置参数" % op)
        if key in step:
            self._err("text_duplicate_field", "步骤字段 %s 重复（位置参数与 key=value 冲突）" % key)
        step[key] = val

    def _parse_header_fields(self, step, op, path, stop_chars, stop_words=()):
        pos_used = False
        while True:
            self._skip_inline()
            if self.i >= self.n:
                break
            if self.src[self.i] in stop_chars:
                break
            if any(self._at_keyword(w) for w in stop_words):
                break
            if self._at_keyword("when") and not self._after_word_is_eq("when"):
                self._read_ident()
                self._skip_inline()
                if "when" in step:
                    self._err("text_duplicate_field", "字段 when 重复")
                step["when"] = self._parse_condition(stop_words=stop_words,
                                                     stop_chars=stop_chars)
                break
            save = self.i
            if _IDENT_RE.match(self.src, self.i):
                w = self._read_ident()
                _cap = self._capture
                self._capture = False
                self._skip_inline()
                self._capture = _cap
                if self._peek() == "=":
                    self.i += 1
                    self._skip_inline()
                    if w == "note":
                        self._err("text_removed_field", "note 字段已移除；请用 # 注释（或 # @note: ...）", save)
                    if w == "op" or w in step:
                        self._err("text_duplicate_field", "字段 %s 重复" % w, save)
                    _val = self._parse_value(False)
                    if w == "names":
                        # 2027-01-01 single-card sugar: names=卡名 / names=76072561
                        _val = _expand_card_array(_val)
                    step[w] = _val
                    continue
                self.i = save
            if pos_used:
                if self._peek() == "=":
                    self._err("text_bad_positional",
                              "%s 的位置参数里出现裸值 =：字符串/卡名含 = 等特殊字符请加双引号"
                              "（如 %s \"闪刀姬=零露\"），或改用整数 card_id（如 %s 76072561）"
                              % (op, op, op))
                self._err("text_bad_positional",
                          "一个步骤最多一个位置参数（若写的是 `activate 卡名 {`：动作块不能直接跟 `{`；"
                          "请换行写 `effect { ... }`，即 `activate 卡名` 换行 `effect { select_card [...] }`）")
            self._parse_selector_or_positional(step, op, path)
            pos_used = True

    def _after_word_is_eq(self, word):
        j = self.i + len(word)
        while j < self.n and self.src[j] in " \t":
            j += 1
        return j < self.n and self.src[j] == "="

    def _parse_selector_or_positional(self, step, op, path):
        self._skip_inline()
        start = self.i
        val = self._parse_value(False)
        self._apply_header_positional(step, op, val, path, start)

    def _consume_flat_places(self, path, follow, parent):
        """Flat same-level `place ...` statements after/between action blocks.

        They compile into follow at the written position; omitting place means
        the engine/mechanic default (first legal place).
        """
        while True:
            words = self._peek_words(1)
            if not words or words[0] != "place":
                return
            self._skip_separators()
            start = self.i
            w = self._read_ident()
            if w != "place":
                self.i = start
                return
            st = self._parse_plain_step("%s.follow[%d]" % (path, len(follow)),
                                        parent, start, "place")
            follow.append(st)

    def _parse_our_action(self, path, parent, start, op):
        self._add_node(path, parent, start)
        step = {"op": op}
        self._parse_header_fields(step, op, path, stop_chars="\n;")
        self._end_statement()
        follow = []
        self._consume_flat_places(path, follow, path)
        # cost block
        words = self._peek_words(2)
        if words and words[0] == "cost":
            self._consume_word("cost")
            self._skip_inline()
            if self._peek() != "{":
                self._err("text_syntax", "cost 之后必须跟 { ... } 块")
            self.i += 1
            self._pending_container = "%s.follow" % path
            self._push_res_scope("cost")
            try:
                cost = self._parse_steps("%s.follow" % path, path, len(follow))
            finally:
                self._pop_res_scope()
            self._expect_close_brace()
            follow.extend(cost)
            self._consume_flat_places(path, follow, path)
        chain_step = None
        words = self._peek_words(2)
        if words and words[0] == "chain":
            cpath = "%s.follow[%d]" % (path, len(follow))
            self._skip_separators()
            chain_step = self._parse_our_chain(cpath, path, self.i)
            follow.append(chain_step)
        elif words and words[0] == "opp" and len(words) > 1 and words[1] == "chain":
            cpath = "%s.follow[%d]" % (path, len(follow))
            self._skip_separators()
            chain_step = self._parse_opp_action(cpath, path, self.i)
            follow.append(chain_step)
        elif words and words[0] == "pass":
            self._consume_word("pass")
            ppath = "%s.follow[%d]" % (path, len(follow))
            self._add_node(ppath, path, self.i - 4)
            pass_step = {"op": "chain_pass"}
            self._register_step(ppath, pass_step)
            self._end_statement()
            self._finish_node(ppath)
            follow.append(pass_step)
        self._consume_flat_places(path, follow, path)
        effect_present = False
        effect_steps = []
        words = self._peek_words(1)
        if words and words[0] == "effect":
            self._consume_word("effect")
            self._skip_inline()
            if self._peek() != "{":
                self._err("text_syntax", "effect 之后必须跟 { ... } 块")
            self.i += 1
            base = len(follow)
            self._push_res_scope("effect")
            try:
                effect_steps = self._parse_steps("%s.follow" % path, path, base)
            finally:
                self._pop_res_scope()
            self._expect_close_brace()
            effect_present = bool(effect_steps)
            # effect with only comments/return is auto-only (no decision steps)
            follow.extend(effect_steps)
            self._consume_flat_places(path, follow, path)
        elif words and words[0] == "return":
            # direct action-level return unknown: position the error on the
            # return line (it is a scope violation unless inside effect{}/cost{})
            self._skip_separators()
            self._parse_return_stmt()
        if follow:
            step["follow"] = follow
        self._register_step(path, step)
        self._finish_node(path)
        return step

    # ------------------------------------------------------ phase anchors
    def _is_top_level(self, path, parent):
        return (parent == "steps" and isinstance(path, str)
                and re.match(r"^steps\[\d+\]$", path) is not None)

    def _brace_has_closer(self, open_pos):
        """True when the `{` at open_pos has a matching `}` before EOF.

        The chain-block diagnostic uses this: a balanced-brace chain with an
        unsupported statement (R4-1 `chain X { option 0 }`) gets the specific
        reason, while a genuinely unbalanced block still reports
        text_unbalanced.
        """
        src, n = self.src, self.n
        depth = 0
        i = open_pos
        while i < n:
            c = src[i]
            if c == '"':
                i += 1
                while i < n:
                    if src[i] == "\\":
                        i += 2
                        continue
                    if src[i] == '"':
                        break
                    i += 1
            elif c == "#":
                j = src.find("\n", i)
                if j < 0:
                    return False
                i = j
                continue
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    return True
            i += 1
        return False

    def _chain_tail_diagnostic(self, open_pos):
        """Precise error for unsupported trailing content inside a chain block.

        2027-01-01 (R4-1 layer 2): `chain X { option 0 }` (balanced braces) used
        to report `chain 块缺少 }`, sending the LLM to fix brackets instead of
        wrapping prompt steps in `effect { ... }`.  Balanced braces now get
        `chain_unsupported_stmt` naming the statement and the legal contents;
        a genuinely missing `}` still reports text_unbalanced.
        """
        while True:
            self._skip_separators()
            if self._peek() == "}":
                return
            if self.i >= self.n:
                self._err("text_unbalanced", "chain 块缺少 }（文件在块内结束）", self.i)
            pos = self.i
            w = self._peek_ident_at(pos)
            balanced = self._brace_has_closer(open_pos)
            if w == "return":
                # `return unknown` after effect/nested blocks is legal and ends
                # the flow; parse it here instead of misreporting a missing }.
                self._parse_return_stmt()
                self._skip_separators()
                if self._peek() == "}":
                    return
                self._err("text_syntax", "return unknown 之后不能再有可执行语句", self.i)
            if not balanced:
                self._err("text_unbalanced", "chain 块缺少 }（未找到与 chain 的 { 配对的 }）", pos)
            if w and w in _CHAIN_UNSUPPORTED_STEP_WORDS:
                self._err("chain_unsupported_stmt",
                          "chain 块内不支持 %r；合法内容：cost {} / effect {} / chain / opp chain / "
                          "pass / return unknown / 平级 place；提示步骤请写 effect { … }"
                          "（例：chain 卡名 { effect { option 0 } }）" % w, pos,
                          "chain 块不能直接写提示步骤；把 option/select_card/effect_yes/"
                          "position 等放进 effect { ... }（cost 放 cost { ... }）")
            if w and w in _CHAIN_OUT_OF_ORDER_WORDS:
                self._err("chain_stmt_out_of_order",
                          "chain 块内语句顺序不对：%r 应写在 effect 之前（顺序：cost → chain/opp chain/"
                          "pass → effect → return unknown；resume 在退出点）" % w, pos)
            if w:
                self._err("chain_unsupported_stmt",
                          "chain 块内不支持 %r；合法内容：cost {} / effect {} / chain / opp chain / "
                          "pass / return unknown / 平级 place；提示步骤请写 effect { … }"
                          "（例：chain 卡名 { effect { option 0 } }）" % w, pos)
            self._err("text_unbalanced", "chain 块缺少 }（遇到 %r）"
                      % self.src[pos:pos + 16], pos)

    def _parse_phase_pre_steps(self, path, start, what):
        """Parse the braced pre-transition chain block of phase/end (2027-01-01).

        Braces mean "what to chain BEFORE entering this phase", not "steps
        inside the phase".  Only chain / chain_pass / opp chain may appear
        directly; in-phase actions are siblings AFTER the phase declaration.
        """
        steps = self._parse_steps("%s.pre_steps" % path, path, 0)
        self._expect_close_brace()
        for idx, st in enumerate(steps):
            if self._is_phase_pre_stmt(st):
                continue
            spath = "%s.pre_steps[%d]" % (path, idx)
            line, col = self.line_map.get(spath, self._loc(start))
            code = FlowTextError(
                "phase_pre_stmt_invalid",
                "第 %d 行第 %d 列：%s 的花括号只能写转入前的连锁（chain 卡名 { effect {...} } / "
                "opp chain / chain_pass）；%r 是阶段内行动，请写在 %s 声明的下一行平级步骤里"
                % (line, col, what, st.get("op") if isinstance(st, dict) else "?",
                   what),
                line=line, column=col,
                snippet=self._snippet_at(line),
                reason=("phase/end 花括号=转入前 pre-chain；阶段内行动（activate/summon/"
                        "select_card/...）必须写为 phase 声明之后的平级步骤"),
                path=spath)
            raise code
        return steps

    @staticmethod
    def _is_phase_pre_stmt(step):
        if not isinstance(step, dict):
            return False
        op = step.get("op")
        if op in ("chain", "chain_pass"):
            return True
        if op == "scope":
            inner = step.get("steps")
            if (isinstance(inner, list) and inner and isinstance(inner[0], dict)
                    and inner[0].get("op") == "opponent"
                    and isinstance(inner[0].get("match"), dict)
                    and inner[0]["match"].get("kind") == "chain"):
                return True
        return False

    def _parse_phase(self, opp, path, parent, start):
        if opp:
            self._consume_word("opp")
            self._skip_inline()
            if not self._at_keyword("phase"):
                self._err("text_syntax", "opp 之后应为动作类型或 phase", start)
            self._consume_word("phase")
        # own `phase` was already consumed by _parse_stmt before dispatch; the
        # opp phase path rewinds to `opp` and consumes both words here.
        self._add_node(path, parent, start)
        self._skip_inline()
        name_pos = self.i
        m = _IDENT_RE.match(self.src, self.i)
        if not m:
            self._err("phase_name_invalid",
                      "phase 之后需要阶段名（%s；大小写不敏感）" % "/".join(_PHASE_NAMES), name_pos)
        raw = m.group(0)
        self.i = m.end()
        canon = raw[:1].upper() + raw[1:].lower()
        if canon not in _PHASE_NAMES:
            self._err("phase_name_invalid",
                      "phase 阶段名 %r 不合法；只能是 %s（与 obs.phase 引擎名对齐；大小写不敏感）"
                      % (raw, "/".join(_PHASE_NAMES)), name_pos)
        on_mismatch = "skip"
        if opp:
            while True:
                self._skip_inline()
                if not self._at_keyword("on_mismatch"):
                    break
                kw_pos = self.i
                self._read_ident()
                self._skip_inline()
                if self._peek() != "=":
                    self._err("text_syntax", "on_mismatch 请写成 on_mismatch=skip|interrupt", kw_pos)
                self.i += 1
                self._skip_inline()
                mode_pos = self.i
                mode = self._parse_value(False)
                if mode not in ("skip", "interrupt"):
                    self._err("text_bad_condition", "on_mismatch 只能是 skip 或 interrupt", mode_pos)
                on_mismatch = mode
        else:
            self._skip_inline()
            if self._at_keyword("on_mismatch"):
                self._err("text_syntax",
                          "on_mismatch 只用于 opp phase（对方时点未命中时 skip|interrupt）", self.i)
        # 2027-01-01 instant phase semantics: braces are OPTIONAL and mean the
        # pre-transition chain ("what to do before entering this phase").
        self._skip_inline()
        pre_steps = []
        if self._peek() == "{":
            self.i += 1
            pre_steps = self._parse_phase_pre_steps(
                path, start, ("opp phase " if opp else "phase ") + canon)
        step = {"op": "phase", "phase": canon}
        if pre_steps:
            step["pre_steps"] = pre_steps
        if opp:
            step["owner"] = "opponent"
            if on_mismatch != "skip":
                step["on_mismatch"] = on_mismatch
        self._register_step(path, step)
        self._finish_node(path)
        self._end_statement()
        return step

    def _parse_end(self, path, parent, start, word):
        """`end` = the turn really ends (to the opponent's turn).

        2027-01-01 (phase End / end split): entering End Phase is the separate
        instant declaration `phase End`; a bare `end` with no preceding
        `phase End` is sugar expanded to [phase End, end].  `end { ... }` is
        no longer accepted: pre-End chains belong to `phase End { ... }`.
        """
        self._skip_inline()
        if self._peek() == "{":
            self._err(
                "text_syntax",
                "end 不再接受花括号：进入结束阶段写 `phase End`（转入前连锁写 `phase End { chain ... }`），"
                "结束回合写 `end`；旧 `end { ... }` 迁移为 `phase End { ... }` + `end`",
                self.i,
                "phase End 是进入结束阶段；end 是回合真正结束")
        return self._parse_plain_step(path, parent, start, word)

    def _parse_our_chain(self, path, parent, start, op_already=False):
        if not op_already:
            self._consume_word("chain")
        else:
            # word was not consumed by caller in this branch
            self._skip_inline()
            if self._at_keyword("chain"):
                self.i += len("chain")
        self._add_node(path, parent, start)
        step = {"op": "chain"}
        self._parse_header_fields(step, "chain", path, stop_chars="\n;{}")
        self._skip_inline()
        if self._peek() != "{":
            # 2027-01-01 syntax simplification: `chain 卡名` without a block is
            # a declaration of activation only (no explicit settlement steps).
            self._register_step(path, step)
            self._finish_node(path)
            self._end_statement()
            return step
        open_pos = self.i
        self.i += 1
        follow = []
        resumed = [False]

        def _maybe_resume_tail():
            if resumed[0]:
                return True
            _save_r = self.i
            _w = self._peek_words(1)
            if _w and _w[0] == "resume":
                self._skip_inline()
                self.i = self.i
                _txt = self.src[self.i:self.i + 20]
                if _txt.startswith("resume"):
                    _j = self.i + len("resume")
                    while _j < self.n and self.src[_j] in " \t\r":
                        _j += 1
                    if _j < self.n and self.src[_j] == "{":
                        self._err("text_resume_dynamic_only", _RESUME_DYNAMIC_ONLY_MSG,
                                  self.i, _RESUME_DYNAMIC_ONLY_REASON)
                self.i = _save_r
            rs = self._peek_bare_resume()
            if rs is None:
                return False
            self._skip_inline()
            mpath = "%s.follow[%d]" % (path, len(follow))
            self._parse_bare_resume_marker(mpath, path, rs, None, follow,
                                           "%s.follow" % path)
            resumed[0] = True
            return True

        self._skip_separators()
        if not _maybe_resume_tail():
            self._consume_flat_places(path, follow, path)
            words = self._peek_words(2)
            if words and words[0] == "cost":
                self._consume_word("cost")
                self._skip_inline()
                if self._peek() != "{":
                    self._err("text_syntax", "cost 之后必须跟 { ... } 块")
                self.i += 1
                self._push_res_scope("cost")
                try:
                    cost = self._parse_steps("%s.follow" % path, path, len(follow))
                finally:
                    self._pop_res_scope()
                self._expect_close_brace()
                follow.extend(cost)
                self._consume_flat_places(path, follow, path)
            self._skip_separators()
            if not _maybe_resume_tail():
                words = self._peek_words(2)
                if words and words[0] == "chain":
                    cpath = "%s.follow[%d]" % (path, len(follow))
                    self._skip_separators()
                    c = self._parse_our_chain(cpath, path, self.i)
                    follow.append(c)
                elif words and words[0] == "opp" and len(words) > 1 and words[1] == "chain":
                    cpath = "%s.follow[%d]" % (path, len(follow))
                    self._skip_separators()
                    c = self._parse_opp_action(cpath, path, self.i)
                    follow.append(c)
                elif words and words[0] == "pass":
                    self._consume_word("pass")
                    ppath = "%s.follow[%d]" % (path, len(follow))
                    self._add_node(ppath, path, self.i - 4)
                    p = {"op": "chain_pass"}
                    self._register_step(ppath, p)
                    self._end_statement()
                    self._finish_node(ppath)
                    follow.append(p)
                self._consume_flat_places(path, follow, path)
                self._skip_separators()
                if not _maybe_resume_tail():
                    words = self._peek_words(1)
                    if words and words[0] == "effect":
                        self._consume_word("effect")
                        self._skip_inline()
                        if self._peek() != "{":
                            self._err("text_syntax", "effect 之后必须跟 { ... } 块")
                        self.i += 1
                        base = len(follow)
                        self._push_res_scope("effect")
                        try:
                            effect_steps = self._parse_steps("%s.follow" % path, path, base)
                        finally:
                            self._pop_res_scope()
                        self._expect_close_brace()
                        follow.extend(effect_steps)
                        self._consume_flat_places(path, follow, path)
                    elif words and words[0] == "return":
                        self._skip_separators()
                        self._parse_return_stmt()
                    self._skip_separators()
                    _maybe_resume_tail()
        self._skip_separators()
        if self._peek() != "}":
            self._chain_tail_diagnostic(open_pos)
        self.i += 1
        if follow:
            step["follow"] = follow
        self._register_step(path, step)
        self._finish_node(path)
        return step

    def _parse_opp_action(self, path, parent, start):
        self._consume_word("opp")
        self._add_node(path, parent, start)
        self._skip_inline()
        kind = self._read_ident()
        if kind not in _ACTION_KINDS:
            self._err("text_syntax", "opp 之后必须是动作类型（activate/chain/summon/...）")
        step = {"op": kind}
        self._parse_header_fields(step, kind, path, stop_chars="\n;{", stop_words=("on_mismatch",))
        on_mismatch = "skip"
        while True:
            self._skip_inline()
            if self._at_keyword("on_mismatch"):
                self._read_ident()
                self._skip_inline()
                if self._peek() != "=":
                    self._err("text_syntax", "on_mismatch 请写成 on_mismatch=skip|interrupt")
                self.i += 1
                self._skip_inline()
                mode = self._parse_value(False)
                if mode not in ("skip", "interrupt"):
                    self._err("text_bad_condition", "on_mismatch 只能是 skip 或 interrupt")
                on_mismatch = mode
                continue
            break
        _save_nb = self.i
        self._skip_separators()
        if self._peek() != "{":
            # 2027-01-01 syntax simplification: `opp chain 卡名` without a block
            # is an opponent-action expectation only (no assumed cost/effect and
            # no our executable response); `{` is optional for opp statements.
            _noblock = True
            self.i = _save_nb
        else:
            _noblock = False
        opp_open_pos = self.i
        if not _noblock:
            self.i += 1
        match = {"kind": kind}
        for k in ("card", "card_id", "name_contains", "text_contains"):
            if k in step:
                match[k] = step.pop(k)
        match_when = step.pop("when", None)
        if match_when is not None:
            match["when"] = match_when
        plan = {"kind": kind}
        if "card" in match:
            plan["card"] = match["card"]
        if "card_id" in match:
            plan["card_id"] = match["card_id"]
        if _noblock:
            scope = {"op": "scope", "steps": [{"op": "opponent", "match": match}]}
            plan["cost"] = []
            plan["effect"] = []
            scope["opponent_plan"] = plan
            if on_mismatch != "skip":
                scope["on_mismatch"] = on_mismatch
            self._register_step(path, scope)
            self._finish_node(path)
            self._end_statement()
            return scope
        # cost (opponent assumption)
        words = self._peek_words(2)
        plan_cost = []
        if words and words[0] == "cost":
            self._consume_word("cost")
            self._skip_inline()
            if self._peek() != "{":
                self._err("text_syntax", "cost 之后必须跟 { ... } 块")
            self.i += 1
            self._plan_depth += 1
            self._push_res_scope("cost")
            try:
                plan_cost = self._parse_steps("%s.opponent_plan.cost" % path, path, 0)
            finally:
                self._pop_res_scope()
                self._plan_depth -= 1
            self._expect_close_brace()
        # chain slot: our executable response or nested opponent action
        our_steps = []
        words = self._peek_words(2)
        if words and words[0] == "chain":
            cpath = "%s.steps[1]" % path
            self._skip_separators()
            c = self._parse_our_chain(cpath, path, self.i)
            our_steps.append(c)
        elif words and words[0] == "opp" and len(words) > 1 and words[1] == "chain":
            cpath = "%s.steps[1]" % path
            self._skip_separators()
            c = self._parse_opp_action(cpath, path, self.i)
            our_steps.append(c)
        # effect (opponent assumption)
        plan_effect = []
        words = self._peek_words(1)
        if words and words[0] == "effect":
            self._consume_word("effect")
            self._skip_inline()
            if self._peek() != "{":
                self._err("text_syntax", "effect 之后必须跟 { ... } 块")
            self.i += 1
            self._plan_depth += 1
            self._push_res_scope("effect")
            try:
                plan_effect = self._parse_steps("%s.opponent_plan.effect" % path, path, 0)
            finally:
                self._pop_res_scope()
                self._plan_depth -= 1
            self._expect_close_brace()
        self._skip_separators()
        if self._peek() != "}":
            self._opp_tail_diagnostic(opp_open_pos)
        self.i += 1
        plan["cost"] = plan_cost
        plan["effect"] = plan_effect
        scope = {"op": "scope", "steps": [{"op": "opponent", "match": match}] + our_steps}
        if on_mismatch != "skip":
            scope["on_mismatch"] = on_mismatch
        scope["opponent_plan"] = plan
        self._register_step(path, scope)
        self._finish_node(path)
        return scope

    def _opp_tail_diagnostic(self, open_pos):
        """Precise error for unsupported content inside an `opp <action>` block.

        Same R4-1 misdiagnosis class as the chain block: a balanced block with
        a prompt step gets the specific reason instead of "missing }".
        """
        while True:
            self._skip_separators()
            if self._peek() == "}":
                return
            if self.i >= self.n:
                self._err("text_unbalanced", "opp 块缺少 }（文件在块内结束）", self.i)
            pos = self.i
            w = self._peek_ident_at(pos)
            if w == "return":
                self._parse_return_stmt()
                self._skip_separators()
                if self._peek() == "}":
                    return
                self._err("text_syntax", "return unknown 之后不能再有可执行语句", self.i)
            if not self._brace_has_closer(open_pos):
                self._err("text_unbalanced", "opp 块缺少 }（未找到与 opp 块的 { 配对的 }）", pos)
            if w in ("cost", "effect", "chain", "opp"):
                self._err("opp_stmt_out_of_order",
                          "opp 块内语句顺序不对：%r 应写在 chain/effect 之前（顺序：cost → chain/opp chain → effect）"
                          % w, pos)
            self._err("opp_unsupported_stmt",
                      "opp 块内不支持 %r；合法内容：cost {} / chain 卡名 { effect { … } } / opp chain / "
                      "effect {}（我方应对写进 chain 的 effect；对手 cost/effect 是假设）" % (w or "?"), pos)

    def _parse_control_if(self, path, parent, start):
        self._add_node(path, parent, start)
        self._skip_inline()
        cond = self._parse_condition(stop_chars="{")
        self._skip_inline()
        if self._peek() != "{":
            self._err("text_syntax", "if 条件之后应为 { ... }")
        self.i += 1
        then_steps = self._parse_steps("%s.then" % path, path, 0)
        self._expect_close_brace()
        step = {"op": "if", "when": cond, "then": then_steps}
        words = self._peek_words(1)
        if words and words[0] == "else":
            self._consume_word("else")
            self._skip_inline()
            if self._peek() != "{":
                self._err("text_syntax", "else 之后应为 { ... }")
            self.i += 1
            else_steps = self._parse_steps("%s.else" % path, path, 0)
            self._expect_close_brace()
            step["else"] = else_steps
        self._register_step(path, step)
        self._finish_node(path)
        return step

    def _parse_control_while(self, path, parent, start):
        self._add_node(path, parent, start)
        self._skip_inline()
        cond = self._parse_condition(stop_words=("max_iters",), stop_chars="{")
        self._skip_inline()
        if not self._at_keyword("max_iters"):
            self._err("text_syntax", "while 需要 max_iters=N 安全帽")
        self._read_ident()
        self._skip_inline()
        if self._peek() != "=":
            self._err("text_syntax", "max_iters 请写成 max_iters=N")
        self.i += 1
        self._skip_inline()
        n = self._parse_value(False)
        if isinstance(n, bool) or not isinstance(n, int):
            self._err("text_bad_condition", "max_iters 必须是整数")
        self._skip_inline()
        if self._peek() != "{":
            self._err("text_syntax", "while 之后应为 { ... }")
        self.i += 1
        steps = self._parse_steps("%s.steps" % path, path, 0)
        self._expect_close_brace()
        step = {"op": "while", "when": cond, "max_iters": n, "steps": steps}
        self._register_step(path, step)
        self._finish_node(path)
        return step

    def _parse_control_branch(self, path, parent, start):
        self._add_node(path, parent, start)
        self._skip_inline()
        if self._peek() != "{":
            self._err("text_syntax", "branch 之后应为 { case ... / else ... }")
        self.i += 1
        cases = []
        default = None
        has_default = False
        while True:
            self._skip_separators()
            if self.i >= self.n:
                self._err("text_unbalanced", "branch 块缺少 }")
            if self._peek() == "}":
                self.i += 1
                break
            if self._terminated:
                self._err("text_syntax", "return unknown 之后不能再有可执行语句")
            w = self._peek_ident_at(self.i)
            if w == "case":
                self._read_ident()
                self._skip_inline()
                ci = len(cases)
                case = {}
                if self._peek() != "{":
                    case["when"] = self._parse_condition(stop_chars="{")
                    self._skip_inline()
                if self._peek() != "{":
                    self._err("text_syntax", "case 条件之后应为 { ... }")
                self.i += 1
                case["steps"] = self._parse_steps("%s.cases[%d].steps" % (path, ci), path, 0)
                self._expect_close_brace()
                cases.append(case)
            elif w == "else":
                if has_default:
                    self._err("text_duplicate_field", "branch 的 else 重复")
                self._read_ident()
                self._skip_inline()
                if self._peek() != "{":
                    self._err("text_syntax", "else 之后应为 { ... }")
                self.i += 1
                default = self._parse_steps("%s.default" % path, path, 0)
                self._expect_close_brace()
                has_default = True
            else:
                self._err("text_bad_block", "branch 块内只能写 case ... { ... } 或 else { ... }")
        step = {"op": "branch", "cases": cases}
        if has_default:
            step["default"] = default
        self._register_step(path, step)
        self._finish_node(path)
        return step

    def _parse_control_repeat(self, path, parent, start):
        self._add_node(path, parent, start)
        self._skip_inline()
        n = self._parse_value(False)
        if isinstance(n, bool) or not isinstance(n, int):
            self._err("text_bad_positional", "repeat 需要整数次数")
        self._skip_inline()
        if self._peek() != "{":
            self._err("text_syntax", "repeat 之后应为 { ... }")
        self.i += 1
        steps = self._parse_steps("%s.steps" % path, path, 0)
        self._expect_close_brace()
        step = {"op": "repeat", "times": n, "steps": steps}
        self._register_step(path, step)
        self._finish_node(path)
        return step

    def _parse_our_spsummon(self, path, parent, start):
        """`spsummon <card-ref> { body }` declaration macro (2027-01-01)."""
        self._add_node(path, parent, start)
        step = {"op": "spsummon"}
        pos_used = False
        while True:
            self._skip_inline()
            if self.i >= self.n or self.src[self.i] in "{\n;}":
                break
            save = self.i
            _m = re.match(r"[A-Za-z_][A-Za-z0-9_]*[ \t]*=", self.src[self.i:self.i + 64])
            if _m:
                w = self._read_ident()
                _cap = self._capture
                self._capture = False
                self._skip_inline()
                self._capture = _cap
                if self._peek() == "=":
                    self.i += 1
                    self._skip_inline()
                    if w == "place":
                        self._err("text_spsummon_place_param_removed",
                                  "spsummon 不接受 place=... 参数；落位写成块内普通 place 步骤："
                                  "spsummon <卡> { place 5 } 或 place zone=monster column=5", save,
                                  "spsummon 落位写在块内，不是头部参数")
                    if w in ("card", "card_id"):
                        if w in step:
                            self._err("text_duplicate_field", "字段 %s 重复" % w, save)
                        val = self._parse_value(False)
                        if w == "card_id":
                            if isinstance(val, bool) or not isinstance(val, int):
                                self._err("text_spsummon_card_invalid",
                                          "spsummon 的 card_id 必须是整数卡号", save)
                        elif not isinstance(val, str) or not val.strip():
                            self._err("text_spsummon_card_invalid",
                                      "spsummon 的 card 必须是完整卡名字符串（不是列表/通配）", save)
                        step[w] = val
                        continue
                    if w in ("names", "name_contains", "text_contains", "any", "when"):
                        self._err("text_spsummon_card_invalid",
                                  "spsummon 必须带具体卡 id/卡名（位置参数或 card=/card_id=），"
                                  "不接受 %s= 的通配/列表/条件写法；宏是“写声明时选择已蕴含”，"
                                  "不知道召谁/要按条件选卡请退回普通 select_card 写法" % w, save)
                    self._err("text_spsummon_bad_field",
                              "spsummon 只接受卡指称（位置参数或 card=/card_id=）；"
                              "不接受 %s= 参数（落位写块内 place 步骤）" % w, save)
                self.i = save
            if pos_used:
                self._err("text_spsummon_bad_field",
                          "spsummon 只接受一个卡指称（位置参数或 card=/card_id=）", save)
            # Positional card ref: quoted name / integer id / bare token.  A bare
            # card name may contain '=' (e.g. 闪刀姬=零露): read the raw token up
            # to whitespace / '{' instead of stopping at '='.
            _c = self._peek()
            if _c == "\"":
                val = self._parse_value(False)
                if isinstance(val, bool) or not isinstance(val, str) or not val.strip():
                    self._err("text_spsummon_card_invalid",
                              "spsummon 的卡名必须是非空字符串（不能是列表/通配）", save)
            else:
                _j = self.i
                while _j < self.n and self.src[_j] not in " \t\r\n{;":
                    _j += 1
                _raw = self.src[self.i:_j]
                self.i = _j
                if not _raw:
                    self._err("text_spsummon_card_invalid",
                              "spsummon 的卡指称不能为空", save)
                if _raw.startswith("["):
                    self._err("text_spsummon_card_invalid",
                              "spsummon 必须写单张具体卡（整数卡号/完整卡名），不能写列表/通配；"
                              "泛用选卡请退回普通 select_card 写法", save)
                if re.fullmatch(r"-?[0-9]+", _raw):
                    val = int(_raw)
                else:
                    val = _raw
            if isinstance(val, bool) or not isinstance(val, (str, int)):
                self._err("text_spsummon_card_invalid",
                          "spsummon 的卡指称必须是整数卡号或完整卡名（不能是列表/通配）；收到 %r" % (val,), save)
            if isinstance(val, str) and not val.strip():
                self._err("text_spsummon_card_invalid",
                          "spsummon 的卡名不能为空", save)
            step["card" if isinstance(val, str) else "card_id"] = val
            pos_used = True
        if "card" not in step and "card_id" not in step:
            self._err("text_spsummon_missing_card",
                      "spsummon 缺少卡指称：写 spsummon <整数卡号|完整卡名> { ... }"
                      "（或 card_id=<整数>/card=\"<卡名>\"）；不知道召谁时用普通 select_card 写法", start)
        self._skip_inline()
        if self._peek() != "{":
            self._err("text_spsummon_missing_body",
                      "spsummon 之后必须跟 { ... } 块；空块 {} = 不发动可选登场诱发"
                      "（要发动写 chain <被召唤卡> { effect { ... } }）", self.i)
        self.i += 1
        self._push_res_scope("macro_body")
        follow = []
        try:
            while True:
                self._skip_separators()
                if self.i >= self.n:
                    self._err("text_unbalanced", "spsummon 块缺少 }", self.i)
                if self.src[self.i] == "}":
                    break
                jpath = "%s.follow[%d]" % (path, len(follow))
                self._parse_macro_body_stmt(jpath, path, follow)
        finally:
            self._pop_res_scope()
        _place_nodes = []
        _has_pass = False
        _has_trig = False
        for _j, _s in enumerate(follow):
            if not isinstance(_s, dict):
                continue
            _op = _s.get("op")
            if _op == "place":
                _place_nodes.append(self.nodes.get("%s.follow[%d]" % (path, _j), {}).get("start"))
            elif _op == "chain_pass":
                _has_pass = True
            elif _op in ("chain", "effect_yes", "effect_no"):
                _has_trig = True
        if len(_place_nodes) > 1:
            self._err("text_spsummon_place_duplicate",
                      "spsummon 块内只能写一条 place 落位步骤（落位是声明，不是多次断言）",
                      _place_nodes[1], "spsummon 块内 place 落位重复")
        if _has_pass and _has_trig:
            self._err("text_spsummon_contradiction",
                      "pass 表示不发动全部可选登场诱发，不能与 chain/effect_yes/effect_no 同写；"
                      "要发动就别写 pass（显式 effect_no 也不能与 pass 同写）", start,
                      "spsummon 块内 pass 与发动声明矛盾")
        self.i += 1
        if follow:
            step["follow"] = follow
        self._register_step(path, step)
        self._finish_node(path)
        return step

    def _parse_macro_body_stmt(self, path, parent, follow):
        """One top-level statement of a spsummon body (place/pass/effect_*/chain)."""
        self._skip_inline()
        start = self.i
        word = self._read_ident()
        if word in ("place", "effect_yes", "effect_no", "pass", "chain_pass"):
            # _parse_plain_step expects the op word to be already consumed.
            st = self._parse_plain_step(path, parent, start, word)
            follow.append(st)
            return
        if word == "chain":
            self.i = start
            st = self._parse_our_chain(path, parent, start)
            follow.append(st)
            return
        self._err("text_spsummon_scope_denied",
                  "spsummon 块顶只允许 place / pass / effect_yes / effect_no / "
                  "chain <被召唤卡> { effect { ... } }；%r 应写在 chain 的 effect{} 内"
                  "（被召唤卡触发结算步骤），或写在外层 effect 的宏之外（特召源自己的步骤）" % word,
                  start, "spsummon 块内语句超出被召唤卡登场触发窗口")

    def _parse_return_stmt(self):
        if self._plan_depth > 0:
            self._err("text_syntax", "opp 的假设块（cost/effect）内不允许 return unknown")
        if self._res_stack and self._res_stack[-1] == "macro_body":
            self._err("text_spsummon_scope_denied",
                      "spsummon 块顶不能写 return unknown；未知截断只能写在 chain 的 effect{} 内"
                      "（作为该块最后一条语句）", self.i,
                      "return unknown 只能写在产生未知的 chain effect{} 内")
        if self._res_scope <= 0:
            self._return_scope_error(self.i)
        self._consume_word("return")
        self._skip_inline()
        if not self._at_keyword("unknown"):
            self._err("text_syntax", "return 只能写 return unknown")
        self._read_ident()
        self._terminated = True
        self._returns = True
        self._end_statement()

    # ------------------------------------------------------------ plain steps
    def _parse_plain_step(self, path, parent, start, word):
        self._add_node(path, parent, start)
        op = "chain_pass" if word in ("pass", "chain_pass") else word
        step = {"op": op}
        pos_used = False
        while True:
            self._skip_inline()
            if self.i >= self.n:
                break
            if self.src[self.i] in "\n;}":
                break
            if self._at_keyword("when") and not self._after_word_is_eq("when"):
                self._read_ident()
                self._skip_inline()
                if "when" in step:
                    self._err("text_duplicate_field", "字段 when 重复")
                step["when"] = self._parse_condition(stop_chars="\n;}")
                break
            save = self.i
            if _IDENT_RE.match(self.src, self.i):
                w = self._read_ident()
                _cap = self._capture
                self._capture = False
                self._skip_inline()
                self._capture = _cap
                if self._peek() == "=":
                    self.i += 1
                    self._skip_inline()
                    if w == "note":
                        self._err("text_removed_field", "note 字段已移除；请用 # 注释（或 # @note: ...）", save)
                    if w == "op" or w in step:
                        self._err("text_duplicate_field", "字段 %s 重复" % w, save)
                    _val = self._parse_value(False)
                    if w == "names":
                        # 2027-01-01 single-card sugar: names=卡名 / names=76072561
                        _val = _expand_card_array(_val)
                    step[w] = _val
                    continue
                self.i = save
            if pos_used:
                if self._peek() == "=":
                    self._err("text_bad_positional",
                              "%s 的位置参数里出现裸值 =：字符串/卡名含 = 等特殊字符请加双引号"
                              "（如 %s \"闪刀姬=零露\"），或改用整数 card_id（如 %s 76072561）"
                              % (op, op, op))
                if op == "select_card":
                    self._err("text_bad_positional",
                              "select_card 只有一个位置参数；多张卡或候选优先级必须写成列表："
                              "select_card [卡A, 卡B]（单卡才可省略列表："
                              "select_card 卡名 / select_card 76072561）")
                self._err("text_bad_positional",
                          "一个步骤最多一个位置参数（若写的是 `activate 卡名 {`：动作块不能直接跟 `{`；"
                          "请换行写 `effect { ... }`，即 `activate 卡名` 换行 `effect { select_card [...] }`）")
            val = self._parse_value(False)
            self._apply_plain_positional(step, op, val)
            pos_used = True
        self._end_statement()
        self._register_step(path, step)
        self._finish_node(path)
        return step

    def _apply_plain_positional(self, step, op, val):
        if op in _PLAIN_CARD_OPS or op in ("reposition", "activate", "summon", "spsummon",
                                           "set_monster", "set_spell", "chain", "announce"):
            if isinstance(val, bool):
                self._err("text_bad_positional", "%s 的位置参数不能是布尔值" % op)
            if isinstance(val, str):
                key = "card"
            elif isinstance(val, int):
                key = "card_id"
            else:
                self._err("text_bad_positional", "%s 的位置参数应为卡名或整数卡号" % op)
        elif op == "select_card":
            # 2027-01-01 single-card sugar: select_card 卡名 / select_card 76072561
            # is exactly select_card [卡名] / [76072561]; lists are unchanged
            # (bare words after the first positional still error).
            val = _expand_card_array(val)
            key = "names" if isinstance(val, list) else "__bad__"
        elif op == "option":
            key = "index" if isinstance(val, int) and not isinstance(val, bool) else "__bad__"
        elif op == "position":
            key = "position" if isinstance(val, str) else "__bad__"
        elif op == "place":
            key = "place" if isinstance(val, int) and not isinstance(val, bool) else "__bad__"
        else:
            self._err("text_bad_positional", "%s 不接受位置参数；请写成 key=value" % op)
            return
        if key == "__bad__":
            if op == "select_card":
                self._err("text_bad_positional",
                          "select_card 的位置参数应为卡名、整数卡号或卡名/卡号列表"
                          "（单卡可省列表：select_card 灰流丽 / select_card 76072561；"
                          "多卡或候选优先级必须写列表：select_card [卡A, 卡B]）；收到 %r"
                          % (val,))
            self._err("text_bad_positional", "%s 的位置参数类型不对：%r" % (op, val))
        if key in step:
            self._err("text_duplicate_field", "步骤字段 %s 重复" % key)
        step[key] = val

    def _parse_def(self):
        """2027-01-02 sub-flow RFC §1.1: `def <name> { <statements> }`.

        Top-level only; body is a single-phase fragment (phase/end forbidden,
        enforced via self._in_def in _parse_stmt).  Registers the def into
        doc["defs"]; the session registry is populated by the integrating host on
        successful compile (RFC §1.4).
        """
        start = self.i
        self._consume_word("def")
        self._skip_inline()
        name_start = self.i
        name = self._read_ident()
        if not flow_subflow.DEF_NAME_RE.match(name):
            self._err("def_name_invalid",
                      "def 名 %r 非法：须匹配 ^[A-Za-z_][A-Za-z0-9_]{0,63}$" % name,
                      name_start)
        self._skip_inline()
        if self._peek() != "{":
            self._err("text_syntax", "def %s 需要 { ... } 块（子 flow 体）" % name)
        if name in (self.doc.get("defs") or {}):
            self._err("def_duplicate", "def %s 在同一文件内重复定义" % name, name_start)
        brace = self.i
        self.i += 1
        node_path = "defs.%s" % name
        self._add_node(node_path, "", start)
        container = node_path + ".steps"
        self._add_node(container, node_path, brace)
        self._in_def += 1
        self._def_name = name
        try:
            steps = self._parse_steps(container, container, 0)
        finally:
            self._in_def -= 1
            self._def_name = None
        self._expect_close_brace()
        self._finish_node(container)
        self._finish_node(node_path)
        if not steps:
            self._err("def_empty", "def %s 体为空：子 flow 至少要有一条语句" % name, start)
        self.doc.setdefault("defs", {})[name] = {"steps": steps,
                                               "line": self._loc(start)[0]}
        self._end_statement()

    def _parse_call(self, path, parent, start):
        """2027-01-02 sub-flow RFC §1: `call local:<name>` / `call lib:<d>/<f>/<n>`."""
        self._add_node(path, parent, start)
        _ref, info = self._read_call_ref()
        step = {"op": "call", "ref": info["ref"]}
        self._end_statement()
        self._finish_node(path)
        self._register_step(path, step)
        return step

    def _read_call_ref(self, what="call"):
        """Read a call ref token (local:<name> / lib:<deck>/<flow_id>/<def_name>).

        Returns (ref, info); raises FlowTextError with 1-based line/column on
        an invalid ref (RFC 20270102 §1.3 / §2.2).  Shared by call / try / any.
        """
        self._skip_inline()
        ref_start = self.i
        j = self.i
        while j < self.n and self.src[j] not in " \t\r\n;{}#":
            j += 1
        ref = self.src[self.i:j]
        self.i = j
        info, code = flow_subflow.parse_ref(ref)
        if code is not None:
            if code == "lib_ref_missing_def":
                self._err(code,
                          "%s %r 缺 def 段：主 flow 不可被 call；整文件执行用 "
                          "library:<deck>/<id> 提交，call 必须指名 def"
                          "（lib:<deck>/<flow_id>/<def_name>）" % (what, ref), ref_start)
            self._err(code,
                      "%s 引用 %r 非法：应为 local:<name> 或 "
                      "lib:<deck>/<flow_id>/<def_name>" % (what, ref), ref_start)
        return ref, info

    def _control_scope_guard(self, word, start):
        """2027-01-02 control-flow RFC §2.2: try/any are PLAN-level control
        nodes; they never belong to a chain/effect/cost settlement scope."""
        if self._res_scope > 0:
            self._err("text_control_scope",
                      "%s 是计划层控制节点，不能写在 chain/effect/cost 结算作用域内；"
                      "结算提示步骤写在动作的 effect{}/cost{} 内，可选/备选行动写在 "
                      "主 flow/def 体/phase 平级/if/while/branch 里" % word,
                      start,
                      "try/any 不得出现在结算作用域（_res_scope>0）")

    def _parse_control_try(self, path, parent, start):
        """2027-01-02 control-flow RFC §2.2: `try call <ref>` / `try <ref>`
        (sugar) / `try { ... }` (inline block) / `try any { ... }` (optional
        priority choice).  Canonical: {"op":"try","body":{"op":"call",...}}
        or {"op":"try","steps":[...]}; try any = try wrapping a single any."""
        self._add_node(path, parent, start)
        self._control_scope_guard("try", start)
        self._skip_inline()
        w = self._peek_ident_at(self.i)
        if w == "call":
            self._read_ident()
            body_start = self.i
            _ref, info = self._read_call_ref("try call")
            self._add_node(path + ".body", path, body_start)
            body = {"op": "call", "ref": info["ref"]}
            self._register_step(path + ".body", body)
            self._finish_node(path + ".body")
            step = {"op": "try", "body": body}
            self._end_statement()
        elif w == "any":
            any_start = self.i
            self._read_ident()
            inner = self._parse_control_any("%s.steps[0]" % path, path, any_start)
            step = {"op": "try", "steps": [inner]}
        elif self._peek() == "{":
            brace = self.i
            self.i += 1
            container = "%s.steps" % path
            self._add_node(container, path, brace)
            steps = self._parse_steps(container, path, 0)
            self._expect_close_brace()
            self._finish_node(container)
            if not steps:
                self._err("text_syntax",
                          "try 块不能为空：至少写一条语句（或写 try call <ref>）", start)
            step = {"op": "try", "steps": steps}
        elif w in ("local", "lib") \
                and self.src[self.i + len(w):self.i + len(w) + 1] == ":":
            body_start = self.i
            _ref, info = self._read_call_ref("try")
            self._add_node(path + ".body", path, body_start)
            body = {"op": "call", "ref": info["ref"]}
            self._register_step(path + ".body", body)
            self._finish_node(path + ".body")
            step = {"op": "try", "body": body}
            self._end_statement()
        else:
            self._err("text_syntax",
                      "try 之后应为 call <ref> / <ref>（local:|lib: 糖）/ "
                      "any { ... } / { ... } 内联块", self.i)
        self._finish_node(path)
        self._register_step(path, step)
        return step

    def _parse_control_any(self, path, parent, start):
        """2027-01-02 control-flow RFC §2.2: `any { call ...; call ... }`.
        Branches are call statements (local/lib mixed), 1..8 of them; order =
        priority.  Canonical: {"op":"any","branches":[{"op":"call",...},...]}."""
        self._add_node(path, parent, start)
        self._control_scope_guard("any", start)
        self._skip_inline()
        if self._peek() != "{":
            self._err("text_syntax", "any 之后应为 { call ...; call ... } 块"
                      "（分支只能是 call 语句）", self.i)
        brace = self.i
        self.i += 1
        container = "%s.branches" % path
        self._add_node(container, path, brace)
        branches = []
        while True:
            self._skip_separators()
            if self.i >= self.n:
                self._err("text_unbalanced", "any 块缺少 }")
            if self.src[self.i] == "}":
                self.i += 1
                break
            if self._terminated:
                self._err("text_syntax", "return unknown 之后不能再有可执行语句")
            bpath = "%s[%d]" % (container, len(branches))
            bstart = self.i
            w = self._peek_ident_at(self.i)
            if w != "call":
                self._err("any_branch_invalid",
                          "any 块分支只能是 call 语句（call local:<name> / "
                          "call lib:<deck>/<flow_id>/<def_name>）；v1 不接受内联块分支，"
                          "实际是 %r" % (w or self.src[self.i:self.i + 12]), bstart)
            st = self._parse_stmt(bpath, path)
            branches.append(st)
            if len(branches) > 8:
                self._err("any_too_many_branches",
                          "any 分支数超过上限 8（与探测预算 ≤8 次 dryrun 一致）；"
                          "请合并或拆分备选", bstart)
        self._finish_node(container)
        if not branches:
            self._err("empty_any_block", "any 块为空：至少要有一个 call 分支", start)
        step = {"op": "any", "branches": branches}
        self._finish_node(path)
        self._register_step(path, step)
        return step

    def _parse_stmt(self, path, parent):
        self._skip_inline()
        start = self.i
        word = self._read_ident()
        if word == "def":
            self._err("def_not_top_level",
                      "def 只能写在文件顶层，不能嵌在 phase/chain/effect/控制块或另一个 def 内",
                      start)
        if word == "call":
            return self._parse_call(path, parent, start)
        if word == "try":
            return self._parse_control_try(path, parent, start)
        if word == "any":
            return self._parse_control_any(path, parent, start)
        if self._in_def and word in ("phase", "end"):
            self._err("def_phase_forbidden",
                      "子 flow（def %s）限定单一 phase 内：禁止 phase/end；"
                      "转阶段一定是主 flow 的能力" % (self._def_name or "?"), start)
        if self._in_def and word == "opp" \
                and (self._peek_words(1) or [""])[0] == "phase":
            self._err("def_phase_forbidden",
                      "子 flow（def %s）限定单一 phase 内：禁止 opp phase；"
                      "转阶段一定是主 flow 的能力" % (self._def_name or "?"), start)
        if word == ("spsummon" + "_effect"):
            # 2027-01-01 rename: the old macro name is rejected with a hint.
            self._err("text_legacy_op_name",
                      "spsummon" + "_effect 已改名为 spsummon：请写 spsummon <卡号|卡名> { ... }"
                      "（在 activate/chain 的 effect{} 内）；顶层召唤特召仍写 spsummon <卡>",
                      start, "spsummon" + "_effect 是旧名；effect{} 内请用 spsummon")
        if word == "spsummon" and self._plan_depth == 0 and self._res_stack \
                and self._res_stack[-1] == "effect":
            # 2027-01-01 declaration macro: only inside an action/chain effect{}
            # (control-flow blocks inside it are transparent; nested macros live
            # in the chain effect{}).  Outside effect{} a bare `spsummon` is the
            # primitive select_idle special summon.
            return self._parse_our_spsummon(path, parent, start)
        if word == "spsummon":
            # 2027-01-01 rename: the macro token is now the same `spsummon`
            # as the primitive.  In a non-effect context a `{` on the same
            # statement means macro syntax (e.g. inside cost{}/opp plan/phase
            # pre block) -> report the actionable scope error instead of a
            # generic primitive-block positional error.
            _nl = self.src.find("\n", self.i)
            if _nl < 0:
                _nl = self.n
            _sc = self.src.find(";", self.i, _nl)
            if _sc >= 0:
                _nl = _sc
            if "{" in self.src[self.i:_nl]:
                self._err("text_spsummon_scope_denied",
                          "spsummon 宏只能写在触发效果特殊召唤的 activate/chain 的 effect{} 内"
                          "（含其中 if/while/branch 子块，或 chain effect 内的嵌套）；"
                          "不能写在顶层/phase 直接层/cost{}/opp 假设块，也不能直接写在另一个 "
                          "spsummon 的块顶；不知道召谁时用普通 select_card 写法",
                          start, "spsummon 宏缺少外层 activate/chain effect{} 作用域")
        if word == "return":
            self.i = start
            self._parse_return_stmt()
            return None
        if word in _SETTLEMENT_PROMPT_OPS and self._res_scope <= 0:
            # 2027-01-01 scope syntax: a settlement prompt step must stay in
            # the action/chain resolution scope that triggered it.
            self._settlement_scope_error(word, start)
        if word == "opp":
            _w = self._peek_words(2)
            if _w and _w[0] == "phase":
                # 2027-01-01 `opp phase <name> { ... }`: phase anchor owned by
                # the opponent (matches the opponent entering that phase).
                # 2027-01-01 instant phase: declarations may appear inside control
                # flow (nested end sugar inserts phase End).
                self.i = start
                return self._parse_phase(True, path, parent, start)
            self.i = start
            return self._parse_opp_action(path, parent, start)
        if word == "phase":
            # 2027-01-01 instant phase: declarations may appear inside control
            # flow (nested end sugar inserts phase End).
            return self._parse_phase(False, path, parent, start)
        if word == "auto":
            # 2027-01-01 r12 sky-03: an `auto { ... }` block written after the
            # steps was parsed as a plain step and its `{...}` fell into the
            # embedded-JSON parser, misreporting text_bad_json_value at the
            # auto body.  `auto` is a leading mechanical declaration only.
            self._skip_inline()
            if self._peek() in ("{", ":"):
                self._err("text_auto_removed",
                          "auto 块已移除（2027-01-01）：机械默认由执行层无条件处理；"
                          "非机械决策请写显式步骤或 chain", start, "flow.auto 不再存在")
            self.i = start
        if word == "raw":
            self._add_node(path, parent, start)
            val = self._parse_value(False)
            self._end_statement()
            self._finish_node(path)
            if (isinstance(val, dict) and val.get("op") in _SETTLEMENT_PROMPT_OPS
                    and self._res_scope <= 0):
                self._settlement_scope_error(str(val.get("op")), start)
            self._register_step(path, val)
            return val
        if word in ("else", "case"):
            self._err("text_bad_block", "%r 只能出现在 if/branch 块内" % word, start)
        if word == "resume":
            # 2027-01-01 user ruling: hand-written resume is banned in flow
            # files (bare `resume` or legacy `resume { }`), both top-level and
            # inside action/phase/chain blocks.  Dynamic entry is the only
            # continuation channel.
            self._err("text_resume_dynamic_only", _RESUME_DYNAMIC_ONLY_MSG, start,
                      _RESUME_DYNAMIC_ONLY_REASON)
        if self._bare and word in _LEGACY_TOP_WORDS and word != "raw":
            self._skip_inline()
            if self._peek() in ":{" or word in ("when", "require"):
                self._err("text_legacy_directive_in_bare",
                          "3.0 裸正文不再写顶层声明 %r（schema/id/deck/description/when/require/"
                          "steps 包裹）；直接写执行语句；运行条件由经验脚本把关" % word,
                          start, "删掉声明/包裹层，只保留执行语句")
        if word == "repeat":
            self._err("text_removed_op", "repeat 已从书写层移除；请展开重复步骤或改用 while <条件> max_iters=N", start,
                      "repeat 不属于 3.0 文本；JSON 旧步骤可用 raw {...} 保留")
        if word == "end":
            # 2027-01-01: end / end { pre-chain } are statically known from the
            # following brace; both are the instant transition into End Phase.
            return self._parse_end(path, parent, start, word)
        if word in _HEADER_OPS:
            return self._parse_our_action(path, parent, start, word)
        if word == "chain":
            self.i = start
            return self._parse_our_chain(path, parent, start)
        if word == "if":
            return self._parse_control_if(path, parent, start)
        if word == "while":
            return self._parse_control_while(path, parent, start)
        if word == "branch":
            return self._parse_control_branch(path, parent, start)
        if word == "repeat":
            return self._parse_control_repeat(path, parent, start)
        return self._parse_plain_step(path, parent, start, word)

    # ------------------------------------------------------------ annotations
    def _ensure_auto_fallbacks(self):
        """Auto-only effect omission: give the static validator its declaration.

        Only when the flow has no auto/cover/fallback that would already pass
        static completeness; the real engine dryrun/runtime settlement check
        still applies (resolution_fallback is only a declaration).
        """
        doc = self.doc
        auto = doc.get("auto") if isinstance(doc.get("auto"), dict) else {}
        auto_cov = any(k in auto for k in _AUTO_PROMPTS)
        flow_fb = "resolution_fallback" in doc

        def _cover(x):
            return isinstance(x, dict) and x.get("op") in _COVER_OPS

        def walk(steps):
            if not isinstance(steps, list):
                return
            for i, step in enumerate(steps):
                if not isinstance(step, dict):
                    continue
                op = step.get("op")
                if op in _RESOLUTION_ACTIONS:
                    follow = step.get("follow") if isinstance(step.get("follow"), list) else []
                    cov = any(_cover(x) for x in follow) or any(_cover(x) for x in steps[i + 1:])
                    if not (cov or auto_cov or flow_fb or "resolution_fallback" in step):
                        step["resolution_fallback"] = "auto"
                for key in ("follow", "then", "else", "default"):
                    walk(step.get(key))
                if op == "branch" and isinstance(step.get("cases"), list):
                    for c in step["cases"]:
                        if isinstance(c, dict):
                            walk(c.get("steps"))
                if op == "scope":
                    walk(step.get("steps"))
                if op in ("while", "repeat"):
                    walk(step.get("steps"))
                if op == "phase":
                    # 2027-01-01 instant phase: the braced content is the
                    # pre-transition chain; siblings after the declaration are
                    # walked by the enclosing sequence.
                    walk(step.get("pre_steps"))

        walk(doc.get("steps"))

    def _node_depth(self, path):
        d = 0
        cur = self.nodes.get(path)
        while cur is not None and cur.get("parent") is not None:
            d += 1
            cur = self.nodes.get(cur.get("parent"))
        return d

    def _is_inline_comment(self, c):
        line_start = self.line_starts[c["line"] - 1]
        prefix = self.src[line_start:c["pos"]]
        return prefix.strip() != ""

    def _target_node_for_comment(self, c):
        pos = c["pos"]
        line = c["line"]
        inline = self._is_inline_comment(c)
        nodes = self.nodes
        if inline:
            cands = [n for p, n in nodes.items() if p and n["start"] < pos
                     and self._line_of(n["start"]) == line]
            if cands:
                best = max(cands, key=lambda n: (self._node_depth(n["path"]), n["start"]))
                return best["path"], "inline"
            cands = [n for p, n in nodes.items() if p and n["end"] <= pos
                     and self._line_of(n["end"]) == line]
            if cands:
                best = max(cands, key=lambda n: (self._node_depth(n["path"]), n["end"]))
                return best["path"], "inline"
        # own line: deepest node whose body contains the comment
        container = nodes[""]
        best_depth = -1
        for p, n in nodes.items():
            if not p:
                continue
            if n["start"] < pos < n["end"] and self._line_of(n["start"]) < line:
                d = self._node_depth(p)
                if d > best_depth:
                    container = n
                    best_depth = d
        if inline:
            # fallback if inline could not be attached by line: treat as own-line
            inline = False
        # next sibling among direct children
        sibs = sorted([nodes[x] for x in container["children"] if x in nodes],
                      key=lambda n: n["start"])
        nxt = [n for n in sibs if n["start"] > pos]
        if nxt:
            return nxt[0]["path"], "before"
        prv = [n for n in sibs if n["end"] < pos]
        if prv:
            return prv[-1]["path"], "after"
        # no sibling around: walk up
        cur = container
        while cur and cur.get("path"):
            parent = nodes.get(cur.get("parent"))
            if parent is None:
                break
            psibs = sorted([nodes[x] for x in parent["children"] if x in nodes],
                           key=lambda n: n["start"])
            pn = [n for n in psibs if n["start"] > pos]
            if pn:
                return pn[0]["path"], "before"
            # container last? -> attach after container if no later sibling
            cur = parent
        # no next: nearest preceding node with end < pos
        prevs = [n for p, n in nodes.items() if p and n["end"] < pos]
        if prevs:
            best = max(prevs, key=lambda n: (n["end"], self._node_depth(n["path"])))
            return best["path"], "after"
        return "", "after"

    def _resolve_annotations(self):
        anns = []
        ann_lines = []
        notes = []
        for c in self.comments:
            text = c["text"]
            target, pos_kind = self._target_node_for_comment(c)
            if text.startswith("@note:"):
                notes.append((target, text[len("@note:"):].strip()))
                continue
            anns.append({"target": target, "pos": pos_kind, "text": text})
            ann_lines.append((c["line"], c["col"]))
        # merge multiple inline annotations for the same target
        merged = []
        for a in anns:
            if a["pos"] == "inline":
                found = None
                for m in merged:
                    if m["target"] == a["target"] and m["pos"] == "inline":
                        found = m
                        break
                if found is not None:
                    found["text"] = (found["text"] + "  " + a["text"]).strip()
                    continue
            merged.append(dict(a))
        for target, note in notes:
            step = self.step_by_path.get(target)
            if step is not None:
                if "note" in step and isinstance(step.get("note"), str) and step.get("note"):
                    step["note"] = step["note"] + "\n" + note
                else:
                    step["note"] = note
            else:
                # @note on a non-step target: keep as plain annotation
                merged.append({"target": target, "pos": "after", "text": note})
        if merged:
            self.doc["annotations"] = merged
            self.annotation_lines = ann_lines

# ======================================================================
# Serializer (JSON -> ygo-flow-text/3.0 canonical form)
# ======================================================================

_NUM_KEY_TO_ENV = {}
for _var, _pair in _NUMERIC_ENV.items():
    if _pair[0]:
        _NUM_KEY_TO_ENV[_pair[0]] = (_var, ">=")
    if _pair[1]:
        _NUM_KEY_TO_ENV[_pair[1]] = (_var, "<=")


def _compact_json(v):
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"))


def _is_bare_safe(s):
    if not isinstance(s, str) or not s:
        return False
    if s in ("true", "false", "null"):
        return False
    if _NUM_RE.match(s):
        return False
    if s.startswith("->"):
        return False
    for ch in s:
        if ch.isspace() or ch in "#\"[]{}()=,;:":
            return False
    return True


def _fmt_string(s):
    if _is_bare_safe(s):
        return s
    return json.dumps(s, ensure_ascii=False)


def _fmt_value(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if v is None:
        return "null"
    if isinstance(v, (int, float)):
        try:
            return json.dumps(v, ensure_ascii=False, allow_nan=False)
        except Exception:
            return json.dumps(str(v), ensure_ascii=False)
    if isinstance(v, str):
        return _fmt_string(v)
    if isinstance(v, list):
        return "[" + ", ".join(_fmt_value(x) for x in v) + "]"
    if isinstance(v, dict):
        return _compact_json(v)
    return _compact_json(v)


def _cond_to_env(cond):
    if not isinstance(cond, dict):
        return None
    parts = []
    for k, v in cond.items():
        if k == "turn_player":
            if v not in ("you", "opponent"):
                return None
            parts.append("turn_player == %s" % v)
        elif k == "phase_in":
            if not isinstance(v, list) or any(not isinstance(x, str) for x in v):
                return None
            parts.append("phase in [%s]" % ", ".join(_fmt_string(x) for x in v))
        elif k in _BOOL_ENV:
            if not isinstance(v, bool):
                return None
            parts.append(k if v else "not %s" % k)
        elif k in _NUM_KEY_TO_ENV:
            var, op = _NUM_KEY_TO_ENV[k]
            if isinstance(v, bool) or not isinstance(v, int):
                return None
            parts.append("%s %s %d" % (var, op, v))
        elif k in _NAME_ENV:
            if not isinstance(v, list) or any(not isinstance(x, str) for x in v):
                return None
            parts.append("%s [%s]" % (k, ", ".join(_fmt_string(x) for x in v)))
        else:
            return None
    if not parts:
        return None
    return " and ".join(parts)


def _annotation_map(doc):
    out = {}
    ann = doc.get("annotations") if isinstance(doc, dict) else None
    if isinstance(ann, list):
        for a in ann:
            if not isinstance(a, dict) or not isinstance(a.get("target"), str):
                continue
            pos = a.get("pos") if a.get("pos") in ("before", "inline", "after") else "after"
            out.setdefault(a["target"], {"before": [], "inline": [], "after": []})[pos].append(
                str(a.get("text") or ""))
    return out


def _comment_line(text):
    return ("# " + text) if text else "#"


def _phase_header_text(step):
    """Header text of a phase anchor (own or opp)."""
    owner = (step.get("owner") if isinstance(step, dict) else None) or "you"
    name = str((step or {}).get("phase") or "")
    text = ("opp phase " if owner == "opponent" else "phase ") + name
    if owner == "opponent" and (step or {}).get("on_mismatch") == "interrupt":
        text += " on_mismatch=interrupt"
    return text


class _Serializer(object):
    def __init__(self, doc):
        self.doc = doc
        self.anns = _annotation_map(doc)
        # 2027-01-01 scope syntax: `return unknown` must be rendered inside the
        # effect/cost block that holds it (doc['returns'][0]['container']), not
        # appended at top level.  Legacy docs without a recorded container use
        # the last follow list (last action effect) as a legal fallback.
        self._container_len = {}
        self._last_follow = None
        # 2027-01-01 macro op rename: a `spsummon` inside an activate/chain
        # effect context is the effect-spsummon macro (serialized with its
        # macro body braces); a top-level spsummon is the primitive.
        self._macro_ids = self._collect_macro_ids(doc)
        self.return_container = None
        try:
            self._scan_containers(doc)
            returns = doc.get("returns") if isinstance(doc, dict) else None
            if (isinstance(returns, list) and len(returns) == 1
                    and isinstance(returns[0], dict)
                    and returns[0].get("reason") == "unknown"):
                rc = returns[0].get("container")
                if not (isinstance(rc, str) and rc):
                    rc = self._last_follow or "steps"
                self.return_container = rc
        except Exception:
            self.return_container = None

    def _collect_macro_ids(self, doc):
        ids = set()

        def walk(steps, action):
            if not isinstance(steps, list):
                return
            for st in steps:
                if not isinstance(st, dict):
                    continue
                if st.get("op") == "spsummon" and action is not None:
                    ids.add(id(st))
                nxt = st if st.get("op") in ("activate", "chain") else action
                for key in ("follow", "then", "else", "steps", "pre_steps", "default"):
                    if isinstance(st.get(key), list):
                        walk(st.get(key), nxt)
                for case in st.get("cases") or []:
                    if isinstance(case, dict):
                        walk(case.get("steps"), nxt)
                if st.get("op") == "scope" and isinstance(st.get("opponent_plan"), dict):
                    for key in ("cost", "effect"):
                        if isinstance(st["opponent_plan"].get(key), list):
                            walk(st["opponent_plan"][key], nxt)

        if isinstance(doc, dict):
            walk(doc.get("steps"), None)
        return ids

    def _scan_containers(self, doc):
        """Record list lengths of every emitted container + last follow list."""
        lengths = self._container_len

        def walk_list(steps, prefix):
            if not isinstance(steps, list):
                return
            lengths[prefix] = len(steps)
            for i, st in enumerate(steps):
                if not isinstance(st, dict):
                    continue
                p = "%s[%d]" % (prefix, i)
                if isinstance(st.get("follow"), list):
                    walk_list(st.get("follow"), p + ".follow")
                    self._last_follow = p + ".follow"
                op = st.get("op")
                if op == "if":
                    walk_list(st.get("then") or [], p + ".then")
                    walk_list(st.get("else") or [], p + ".else")
                elif op in ("while", "repeat"):
                    walk_list(st.get("steps") or [], p + ".steps")
                elif op == "branch":
                    for ci, case in enumerate(st.get("cases") or []):
                        if isinstance(case, dict):
                            walk_list(case.get("steps") or [],
                                      "%s.cases[%d].steps" % (p, ci))
                    walk_list(st.get("default") or [], p + ".default")
                elif op == "scope":
                    walk_list(st.get("steps") or [], p + ".steps")
                elif op == "phase":
                    walk_list(st.get("pre_steps") or [], p + ".pre_steps")
                if op == "scope" and isinstance(st.get("opponent_plan"), dict):
                    plan = st.get("opponent_plan") or {}
                    for key in ("cost", "effect"):
                        if isinstance(plan.get(key), list):
                            walk_list(plan.get(key),
                                      "%s.opponent_plan.%s" % (p, key))

        if isinstance(doc, dict):
            walk_list(doc.get("steps"), "steps")

    def comments(self, target, pos, indent):
        texts = self.anns.get(target, {}).get(pos, [])
        return [" " * indent + _comment_line(t) for t in texts]

    def inline_comments(self, target):
        texts = self.anns.get(target, {}).get("inline", [])
        if not texts:
            return ""
        return "  # " + "  ".join(texts)

    def note_suffix(self, step, inline_ann):
        note = step.get("note") if isinstance(step, dict) else None
        if not isinstance(note, str) or not note:
            return ""
        if inline_ann:
            return ""
        return "  # @note: " + note.replace("\n", " ")

    def _raw(self, step, path, indent):
        out = self.comments(path, "before", indent)
        out.append(" " * indent + "raw " + _compact_json(step) + self.inline_comments(path))
        out.extend(self.comments(path, "after", indent))
        return out

    def _card_positional(self, step, positional_keys):
        if "card" in step and isinstance(step["card"], str) and "card" in positional_keys:
            return "card", _fmt_value(step["card"])
        if ("card" not in step and "card_id" in step) and "card_id" in positional_keys:
            cid = step["card_id"]
            if isinstance(cid, int) and not isinstance(cid, bool):
                return "card_id", _fmt_value(cid)
        return None, None

    def _fields_text(self, step, op, positional_keys, exclude=()):
        if isinstance(step.get("note"), str) and "\n" in step.get("note"):
            return None
        if any(not isinstance(k, str) or not _IDENT_RE.fullmatch(k) for k in step.keys()):
            return None
        pos_key, pos_val = self._card_positional(step, positional_keys)
        parts = [op]
        if pos_val is not None:
            parts.append(pos_val)
        for k, v in step.items():
            if k in ("op", "follow", "note", "when"):
                continue
            if k in exclude:
                continue
            if k == pos_key:
                continue
            if k == "kind":
                continue
            if (k == "resolution_fallback" and v == "auto" and not step.get("follow")
                    and op in _RESOLUTION_ACTIONS):
                continue
            parts.append("%s=%s" % (k, _fmt_value(v)))
        if "when" in step:
            env = _cond_to_env(step.get("when"))
            if env is None:
                return None
            parts.append("when " + env)
        return " ".join(parts)

    def _emit(self, step, path, indent):
        if not isinstance(step, dict):
            return self._raw(step, path, indent)
        op = step.get("op")
        if op == "__resume__":
            out = self.comments(path, "before", indent)
            out.append(" " * indent + "resume" + self.inline_comments(path))
            out.extend(self.comments(path, "after", indent))
            return out
        try:
            if op == "spsummon" and id(step) in getattr(self, "_macro_ids", set()):
                out = self._macro_block(step, path, indent)
            elif op in _HEADER_OPS:
                out = self._action_group(step, path, indent)
            elif op == "chain":
                out = self._chain_block(step, path, indent)
            elif op == "phase":
                out = self._phase_block(step, path, indent)
            elif op == "scope" and isinstance(step.get("opponent_plan"), dict):
                out = self._opp_block(step, path, indent)
            elif op in ("if", "while", "branch", "repeat"):
                out = self._control(step, path, indent)
            elif op == "call":
                if any(k not in ("op", "ref", "note") for k in step):
                    out = None
                else:
                    inline_ann = bool(self.anns.get(path, {}).get("inline"))
                    out = self.comments(path, "before", indent)
                    out.append(" " * indent + "call " + str(step.get("ref"))
                               + self.inline_comments(path)
                               + self.note_suffix(step, inline_ann))
                    out.extend(self.comments(path, "after", indent))
            elif op == "try":
                out = self._try_block(step, path, indent)
            elif op == "any":
                out = self._any_block(step, path, indent)
            else:
                out = self._plain(step, path, indent)
        except Exception:
            out = None
        if out is None:
            return self._raw(step, path, indent)
        return out

    def _try_block(self, step, path, indent):
        """2027-01-02 control-flow RFC §2.2 serializer: try call <ref> /
        try { ... } / try any { ... }.  Expanded forms (try.steps holding
        inlined def steps) still serialize as an inline block; an any with
        inlined {"steps":...} branches falls back to raw JSON."""
        if any(k not in ("op", "body", "steps", "note") for k in step):
            return None
        inline_ann = bool(self.anns.get(path, {}).get("inline"))
        note_sfx = self.note_suffix(step, inline_ann)
        out = self.comments(path, "before", indent)
        body = step.get("body")
        steps = step.get("steps")
        if isinstance(body, dict) and body.get("op") == "call" and "steps" not in step:
            if any(k not in ("op", "ref") for k in body):
                return None
            out.append(" " * indent + "try call " + str(body.get("ref"))
                       + self.inline_comments(path) + note_sfx)
        elif (isinstance(steps, list) and len(steps) == 1
              and isinstance(steps[0], dict) and steps[0].get("op") == "any"
              and "body" not in step):
            inner = self._any_block(steps[0], "%s.steps[0]" % path, indent,
                                    head="try any",
                                    inline=self.inline_comments(path),
                                    note_sfx=note_sfx)
            if inner is None:
                return None
            out.extend(inner)
        elif isinstance(steps, list) and steps and "body" not in step:
            out.append(" " * indent + "try {" + self.inline_comments(path) + note_sfx)
            out.extend(self._emit_children(steps, "%s.steps" % path, 0, indent + 2))
            out.append(" " * indent + "}")
        else:
            return None
        out.extend(self.comments(path, "after", indent))
        return out

    def _any_block(self, step, path, indent, head="any", inline=None, note_sfx=None):
        if any(k not in ("op", "branches", "note") for k in step):
            return None
        branches = step.get("branches")
        if not isinstance(branches, list) or not branches or len(branches) > 8:
            return None
        if inline is None:
            inline = self.inline_comments(path)
        if note_sfx is None:
            inline_ann = bool(self.anns.get(path, {}).get("inline"))
            note_sfx = self.note_suffix(step, inline_ann)
        out = self.comments(path, "before", indent)
        out.append(" " * indent + head + " {" + inline + note_sfx)
        for bi, b in enumerate(branches):
            if not isinstance(b, dict) or b.get("op") != "call":
                return None
            if any(k not in ("op", "ref", "note") for k in b):
                return None
            bpath = "%s.branches[%d]" % (path, bi)
            out.extend(self.comments(bpath, "before", indent + 2))
            binline = bool(self.anns.get(bpath, {}).get("inline"))
            out.append(" " * (indent + 2) + "call " + str(b.get("ref"))
                       + self.inline_comments(bpath)
                       + self.note_suffix(b, binline))
            out.extend(self.comments(bpath, "after", indent + 2))
        out.append(" " * indent + "}")
        out.extend(self.comments(path, "after", indent))
        return out

    def _phase_block(self, step, path, indent):
        """Serialize an instant phase declaration (2027-01-01).

        `phase X` = switch to X (time point).  `phase X { ... }` = pre-transition
        chain BEFORE entering X.  In-phase actions are siblings after the
        declaration and are emitted by the normal sequence serializer.
        """
        if any(k not in ("op", "phase", "pre_steps", "owner", "on_mismatch", "note")
               for k in step):
            return None
        if step.get("phase") not in _PHASE_NAMES:
            return None
        owner = step.get("owner") or "you"
        if owner not in ("you", "opponent"):
            return None
        if owner == "opponent":
            if step.get("on_mismatch") not in (None, "skip", "interrupt"):
                return None
        elif step.get("on_mismatch") not in (None, "skip"):
            return None
        pre = step.get("pre_steps")
        if pre is not None and not isinstance(pre, list):
            return None
        inline_ann = bool(self.anns.get(path, {}).get("inline"))
        note_sfx = self.note_suffix(step, inline_ann)
        out = self.comments(path, "before", indent)
        if (note_sfx == "" and isinstance(step.get("note"), str) and step.get("note")
                and inline_ann):
            out.append(" " * indent + "# @note: " + step["note"])
        if pre:
            out.append(" " * indent + _phase_header_text(step) + " {"
                       + self.inline_comments(path) + note_sfx)
            out.extend(self._emit_children(pre, "%s.pre_steps" % path, 0, indent + 2))
            out.append(" " * indent + "}")
        else:
            out.append(" " * indent + _phase_header_text(step)
                       + self.inline_comments(path) + note_sfx)
        out.extend(self.comments(path, "after", indent))
        return out

    def _end_block(self, step, path, indent):
        """Serialize `end { ... }` (pre-transition chain before End Phase)."""
        if any(k not in ("op", "pre_steps", "note") for k in step):
            return None
        pre = step.get("pre_steps")
        if not isinstance(pre, list) or not pre:
            return None
        inline_ann = bool(self.anns.get(path, {}).get("inline"))
        note_sfx = self.note_suffix(step, inline_ann)
        out = self.comments(path, "before", indent)
        if (note_sfx == "" and isinstance(step.get("note"), str) and step.get("note")
                and inline_ann):
            out.append(" " * indent + "# @note: " + step["note"])
        out.append(" " * indent + "end {" + self.inline_comments(path) + note_sfx)
        out.extend(self._emit_children(pre, "%s.pre_steps" % path, 0, indent + 2))
        out.append(" " * indent + "}")
        out.extend(self.comments(path, "after", indent))
        return out

    def _macro_block(self, step, path, indent):
        """Serialize an effect-spsummon macro: `spsummon <card> { body }`.

        2027-01-01: the macro op is `spsummon` inside an activate/chain effect
        context (the same token is the primitive select_idle special summon at
        top level).  An empty body {} is kept: it means "do not activate the
        optional summon trigger" (comment it in the flow)."""
        if any(k not in ("op", "card", "card_id", "follow", "note") for k in step):
            return None
        _f = step.get("follow")
        if _f is not None and not isinstance(_f, list):
            return None
        text = self._fields_text(step, "spsummon", ("card", "card_id"))
        if text is None:
            return None
        inline_ann = bool(self.anns.get(path, {}).get("inline"))
        note_sfx = self.note_suffix(step, inline_ann)
        out = self.comments(path, "before", indent)
        if (note_sfx == "" and isinstance(step.get("note"), str) and step.get("note")
                and inline_ann):
            out.append(" " * indent + "# @note: " + step["note"])
        out.append(" " * indent + text + " {" + self.inline_comments(path) + note_sfx)
        out.extend(self._emit_children(_f or [], "%s.follow" % path, 0, indent + 2))
        out.append(" " * indent + "}")
        out.extend(self.comments(path, "after", indent))
        return out

    def _emit_children(self, children, container, start_index, indent):
        out = []
        if not isinstance(children, list):
            return out
        for j, ch in enumerate(children):
            out.extend(self._emit(ch, "%s[%d]" % (container, start_index + j), indent))
        # 2027-01-01 scope syntax: emit `return unknown` inside the container
        # that holds it (the slice that reaches the container's full length).
        if self.return_container == container:
            total = self._container_len.get(container)
            if total is not None and start_index + len(children) == total:
                out.append(" " * indent + "return unknown")
        return out

    def _emit_chain_or_opp(self, child, path, indent):
        if isinstance(child, dict) and child.get("op") == "chain":
            return self._chain_block(child, path, indent)
        if isinstance(child, dict) and child.get("op") == "scope" and isinstance(
                child.get("opponent_plan"), dict):
            return self._opp_block(child, path, indent)
        return None

    def _chain_slot_index(self, follow):
        for i, ch in enumerate(follow):
            if not isinstance(ch, dict):
                continue
            if ch.get("op") == "chain":
                return i
            if ch.get("op") == "scope" and isinstance(ch.get("opponent_plan"), dict):
                st = ch.get("steps")
                if (isinstance(st, list) and st and isinstance(st[0], dict)
                        and st[0].get("op") == "opponent"
                        and isinstance(st[0].get("match"), dict)
                        and st[0]["match"].get("kind") == "chain"):
                    return i
        return -1

    def _follow_parts(self, step):
        follow = step.get("follow")
        if follow is None:
            return [], None, []
        if not isinstance(follow, list):
            return None, None, None
        idx = self._chain_slot_index(follow)
        if idx >= 0:
            return follow[:idx], (idx, follow[idx]), follow[idx + 1:]
        return [], None, follow

    def _action_group(self, step, path, indent):
        op = step.get("op")
        if "follow" in step and step.get("follow") == []:
            return None
        cost, chain, effect = self._follow_parts(step)
        if cost is None:
            return None
        text = self._fields_text(step, op, ("card", "card_id"))
        if text is None:
            return None
        inline_ann = bool(self.anns.get(path, {}).get("inline"))
        note_sfx = self.note_suffix(step, inline_ann)
        out = self.comments(path, "before", indent)
        if (note_sfx == "" and isinstance(step.get("note"), str) and step.get("note")
                and inline_ann):
            out.append(" " * indent + "# @note: " + step["note"])
        out.append(" " * indent + text + self.inline_comments(path) + note_sfx)
        if cost:
            out.append(" " * indent + "cost {")
            out.extend(self._emit_children(cost, "%s.follow" % path, 0, indent + 2))
            out.append(" " * indent + "}")
        if chain is not None:
            idx, child = chain
            cpath = "%s.follow[%d]" % (path, idx)
            sub = self._emit_chain_or_opp(child, cpath, indent)
            if sub is None:
                return None
            out.extend(sub)
        if effect:
            out.append(" " * indent + "effect {")
            base = (chain[0] + 1) if chain is not None else 0
            out.extend(self._emit_children(effect, "%s.follow" % path, base, indent + 2))
            out.append(" " * indent + "}")
        out.extend(self.comments(path, "after", indent))
        return out

    def _chain_block(self, step, path, indent):
        _follow = step.get("follow")
        _follow_empty = (_follow is None) or (isinstance(_follow, list) and not _follow)
        if _follow_empty:
            # 2027-01-01 syntax simplification: no block = declaration of
            # activation only (no explicit settlement steps).
            text = self._fields_text(step, "chain", ("card", "card_id"))
            if text is None:
                return None
            inline_ann = bool(self.anns.get(path, {}).get("inline"))
            note_sfx = self.note_suffix(step, inline_ann)
            out = self.comments(path, "before", indent)
            if (note_sfx == "" and isinstance(step.get("note"), str) and step.get("note")
                    and inline_ann):
                out.append(" " * indent + "# @note: " + step["note"])
            out.append(" " * indent + text + self.inline_comments(path) + note_sfx)
            out.extend(self.comments(path, "after", indent))
            return out
        if (isinstance(_follow, list) and _follow and isinstance(_follow[0], dict)
                and _follow[0].get("op") == "__resume__"):
            text = self._fields_text(step, "chain", ("card", "card_id"))
            if text is None:
                return None
            inline_ann = bool(self.anns.get(path, {}).get("inline"))
            note_sfx = self.note_suffix(step, inline_ann)
            out = self.comments(path, "before", indent)
            if (note_sfx == "" and isinstance(step.get("note"), str) and step.get("note")
                    and inline_ann):
                out.append(" " * indent + "# @note: " + step["note"])
            out.append(" " * indent + text + " {" + self.inline_comments(path) + note_sfx)
            out.append(" " * (indent + 2) + "resume")
            out.extend(self._emit_children(_follow[1:], "%s.follow" % path, 1, indent + 2))
            out.append(" " * indent + "}")
            out.extend(self.comments(path, "after", indent))
            return out
        cost, chain, effect = self._follow_parts(step)
        if cost is None:
            return None
        text = self._fields_text(step, "chain", ("card", "card_id"))
        if text is None:
            return None
        inline_ann = bool(self.anns.get(path, {}).get("inline"))
        note_sfx = self.note_suffix(step, inline_ann)
        out = self.comments(path, "before", indent)
        if (note_sfx == "" and isinstance(step.get("note"), str) and step.get("note")
                and inline_ann):
            out.append(" " * indent + "# @note: " + step["note"])
        out.append(" " * indent + text + " {" + self.inline_comments(path) + note_sfx)
        if cost:
            out.append(" " * indent + "  cost {")
            out.extend(self._emit_children(cost, "%s.follow" % path, 0, indent + 4))
            out.append(" " * indent + "  }")
        if chain is not None:
            idx, child = chain
            cpath = "%s.follow[%d]" % (path, idx)
            sub = self._emit_chain_or_opp(child, cpath, indent + 2)
            if sub is None:
                return None
            out.extend(sub)
        if effect:
            out.append(" " * indent + "  effect {")
            base = (chain[0] + 1) if chain is not None else 0
            out.extend(self._emit_children(effect, "%s.follow" % path, base, indent + 4))
            out.append(" " * indent + "  }")
        out.append(" " * indent + "}")
        out.extend(self.comments(path, "after", indent))
        return out

    def _opp_block(self, step, path, indent):
        if step.get("when") is not None or step.get("note"):
            return None
        steps = step.get("steps")
        plan = step.get("opponent_plan")
        if not isinstance(steps, list) or not steps or not isinstance(plan, dict):
            return None
        opp = steps[0]
        if not isinstance(opp, dict) or opp.get("op") != "opponent":
            return None
        match = opp.get("match")
        if not isinstance(match, dict):
            return None
        if any(k not in ("kind", "card", "card_id", "name_contains", "text_contains", "when")
               for k in match.keys()):
            return None
        if any(k not in ("kind", "card", "card_id", "cost", "effect") for k in plan.keys()):
            return None
        kind = match.get("kind")
        if not isinstance(kind, str) or kind not in _ACTION_KINDS:
            return None
        if plan.get("kind") != kind:
            return None
        for k in ("card", "card_id"):
            if match.get(k) != plan.get(k):
                return None
        cost = plan.get("cost") if isinstance(plan.get("cost"), list) else []
        effect = plan.get("effect") if isinstance(plan.get("effect"), list) else []
        if "cost" in plan and not isinstance(plan.get("cost"), list):
            return None
        if "effect" in plan and not isinstance(plan.get("effect"), list):
            return None
        header_step = {}
        for k in ("card", "card_id", "name_contains", "text_contains"):
            if k in match:
                header_step[k] = match[k]
        if "when" in match:
            header_step["when"] = match["when"]
        text = self._fields_text(header_step, "opp " + kind, ("card", "card_id"))
        if text is None:
            return None
        if step.get("on_mismatch") == "interrupt":
            text += " on_mismatch=interrupt"
        elif step.get("on_mismatch") not in (None, "skip"):
            return None
        out = self.comments(path, "before", indent)
        out.append(" " * indent + text + " {" + self.inline_comments(path))
        if not cost and not steps[1:] and not effect:
            # no block content at all: declaration only, omit the empty braces
            out[-1] = " " * indent + text + self.inline_comments(path)
            out.extend(self.comments(path, "after", indent))
            return out
        if cost:
            out.append(" " * indent + "  cost {")
            out.extend(self._emit_children(cost, "%s.opponent_plan.cost" % path, 0, indent + 4))
            out.append(" " * indent + "  }")
        ours = steps[1:]
        if ours:
            if len(ours) != 1:
                return None
            child = ours[0]
            child_path = "%s.steps[1]" % path
            sub = self._emit_chain_or_opp(child, child_path, indent + 2)
            if sub is None:
                return None
            out.extend(sub)
        if effect:
            out.append(" " * indent + "  effect {")
            out.extend(self._emit_children(effect, "%s.opponent_plan.effect" % path, 0, indent + 4))
            out.append(" " * indent + "  }")
        out.append(" " * indent + "}")
        out.extend(self.comments(path, "after", indent))
        return out

    def _control(self, step, path, indent):
        op = step.get("op")
        out = self.comments(path, "before", indent)
        inline = self.inline_comments(path)
        if op == "if":
            if any(k not in ("op", "when", "then", "else") for k in step):
                return None
            if "then" not in step:
                return None
            env = _cond_to_env(step.get("when"))
            if env is None:
                return None
            out.append(" " * indent + "if " + env + " {" + inline)
            out.extend(self._emit_children(step.get("then"), "%s.then" % path, 0, indent + 2))
            if "else" in step:
                out.append(" " * indent + "} else {")
                out.extend(self._emit_children(step.get("else"), "%s.else" % path, 0, indent + 2))
            out.append(" " * indent + "}")
        elif op == "while":
            if any(k not in ("op", "when", "max_iters", "steps") for k in step):
                return None
            env = _cond_to_env(step.get("when"))
            if env is None:
                return None
            out.append(" " * indent + "while " + env + " max_iters=" +
                       _fmt_value(step.get("max_iters")) + " {" + inline)
            out.extend(self._emit_children(step.get("steps"), "%s.steps" % path, 0, indent + 2))
            out.append(" " * indent + "}")
        elif op == "branch":
            if any(k not in ("op", "cases", "default") for k in step):
                return None
            out.append(" " * indent + "branch {" + inline)
            cases = step.get("cases")
            if not isinstance(cases, list):
                return None
            for ci, case in enumerate(cases):
                if not isinstance(case, dict) or any(k not in ("when", "steps") for k in case):
                    return None
                head = " " * indent + "  case"
                if "when" in case:
                    env = _cond_to_env(case.get("when"))
                    if env is None:
                        return None
                    head += " " + env
                head += " {"
                out.append(head)
                out.extend(self._emit_children(case.get("steps"),
                                                "%s.cases[%d].steps" % (path, ci), 0, indent + 4))
                out.append(" " * indent + "  }")
            if "default" in step:
                out.append(" " * indent + "  else {")
                out.extend(self._emit_children(step.get("default"), "%s.default" % path, 0, indent + 4))
                out.append(" " * indent + "  }")
            out.append(" " * indent + "}")
        elif op == "repeat":
            # repeat is no longer part of the writing layer; JSON docs that
            # still contain it are rendered through the raw JSON escape.
            return None
            if any(k not in ("op", "times", "steps") for k in step):
                return None
            out.append(" " * indent + "repeat " + _fmt_value(step.get("times")) + " {" + inline)
            out.extend(self._emit_children(step.get("steps"), "%s.steps" % path, 0, indent + 2))
            out.append(" " * indent + "}")
        else:
            return None
        out.extend(self.comments(path, "after", indent))
        return out

    def _plain_text(self, step, path):
        op = step.get("op")
        if not isinstance(op, str) or "follow" in step:
            return None
        if any(not isinstance(k, str) or not _IDENT_RE.fullmatch(k) for k in step.keys()):
            return None
        if isinstance(step.get("note"), str) and "\n" in step.get("note"):
            return None
        op_name = "pass" if op == "chain_pass" else op
        pos_key = None
        pos_val = None
        if op in ("attack", "announce"):
            pos_key, pos_val = self._card_positional(step, ("card", "card_id"))
        elif op == "select_card" and isinstance(step.get("names"), list):
            pos_key, pos_val = "names", _fmt_value(step["names"])
        elif op == "option" and isinstance(step.get("index"), int) and not isinstance(step.get("index"), bool):
            pos_key, pos_val = "index", _fmt_value(step["index"])
        elif op == "position" and isinstance(step.get("position"), str):
            pos_key, pos_val = "position", _fmt_value(step["position"])
        elif op == "place" and isinstance(step.get("place"), int) and not isinstance(step.get("place"), bool):
            pos_key, pos_val = "place", _fmt_value(step["place"])
        parts = [op_name]
        if pos_val is not None:
            parts.append(pos_val)
        for k, v in step.items():
            if k in ("op", "when", "note"):
                continue
            if k == pos_key:
                continue
            parts.append("%s=%s" % (k, _fmt_value(v)))
        if "when" in step:
            env = _cond_to_env(step.get("when"))
            if env is None:
                return None
            parts.append("when " + env)
        return " ".join(parts)

    def _plain(self, step, path, indent):
        text = self._plain_text(step, path)
        if text is None:
            return None
        inline_ann = bool(self.anns.get(path, {}).get("inline"))
        note_sfx = self.note_suffix(step, inline_ann)
        out = self.comments(path, "before", indent)
        if (note_sfx == "" and isinstance(step.get("note"), str) and step.get("note")
                and inline_ann):
            out.append(" " * indent + "# @note: " + step["note"])
        out.append(" " * indent + text + self.inline_comments(path) + note_sfx)
        out.extend(self.comments(path, "after", indent))
        return out

    def _top_line(self, key, text):
        out = self.comments(key, "before", 0)
        out.append(text + self.inline_comments(key))
        out.extend(self.comments(key, "after", 0))
        return out

    def render(self):
        doc = self.doc
        lines = ["# " + LEGACY_TEXT_VERSION]
        lines.extend(_header_meta_lines(doc.get("meta")))
        order = ["schema", "id", "deck", "description", "when", "require", "auto",
                 "response", "phase_policy", "resolution_fallback", "steps"]
        keys = [k for k in order if k in doc] + [k for k in doc if k not in order]
        returns = doc.get("returns")
        ret_unknown = (isinstance(returns, list) and len(returns) == 1
                       and isinstance(returns[0], dict) and returns[0].get("reason") == "unknown")
        for k in keys:
            if k == "annotations":
                continue
            v = doc[k]
            if k == "returns":
                if ret_unknown:
                    continue
                if isinstance(k, str) and _IDENT_RE.fullmatch(k):
                    lines.extend(self._top_line(k, "%s: %s" % (k, _fmt_value(v))))
                continue
            if not isinstance(k, str) or not _IDENT_RE.fullmatch(k):
                lines.append("raw " + _compact_json({k: v}))
                continue
            if k in ("when", "require"):
                env = _cond_to_env(v)
                if env is not None:
                    lines.extend(self._top_line(k, "%s %s" % (k, env)))
                else:
                    lines.extend(self._top_line(k, "%s: %s" % (k, _fmt_value(v))))
            elif k == "auto":
                # 2027-01-01: flow.auto removed; never serialize it.
                continue
            elif k == "steps":
                if not isinstance(v, list):
                    lines.extend(self._top_line(k, "steps: " + _fmt_value(v)))
                    continue
                lines.extend(self.comments(k, "before", 0))
                lines.append("steps {" + self.inline_comments(k))
                if isinstance(doc.get("resume"), dict):
                    body = self._render_resume_body(2)
                    if body is not None:
                        lines.extend(body)
                else:
                    for i, st in enumerate(v):
                        lines.extend(self._emit(st, "steps[%d]" % i, 2))
                if ret_unknown:
                    lines.append("  return unknown")
                lines.append("}")
                lines.extend(self.comments(k, "after", 0))
            else:
                lines.extend(self._top_line(k, "%s: %s" % (k, _fmt_value(v))))
        return "\n".join(lines) + "\n"

    def _render_auto(self, key, v):
        if not isinstance(v, dict):
            return None
        if any(not isinstance(ak, str) or not _IDENT_RE.fullmatch(ak) for ak in v.keys()):
            return None
        inner = []
        for ak, av in v.items():
            if isinstance(av, dict) and av and all(
                    isinstance(x, str) and _IDENT_RE.fullmatch(x) for x in av.keys()):
                inner.append("  %s %s" % (ak, " ".join("%s=%s" % (x, _fmt_value(y))
                                                       for x, y in av.items())))
            elif isinstance(av, dict) and not av:
                inner.append("  %s: {}" % ak)
            else:
                inner.append("  %s: %s" % (ak, _fmt_value(av)))
        out = self.comments(key, "before", 0)
        out.append("auto {" + self.inline_comments(key))
        out.extend(inner)
        out.append("}")
        out.extend(self.comments(key, "after", 0))
        return out

    # ------------------------------------------------ resume-aware rendering
    def _render_flat_skeleton(self, skel, i, indent, L):
        """Context-only skeleton chain (flat resume mode; no continuation)."""
        out = []
        hdr = skel[i]
        op = hdr.get("op")
        if op == "phase":
            out.append(" " * indent + _phase_header_text(hdr) + " {")
            if i + 1 < L:
                sub = self._render_flat_skeleton(skel, i + 1, indent + 2, L)
                if sub is None:
                    return None
                out.extend(sub)
            out.append(" " * indent + "}")
            return out
        text = self._fields_text(hdr, op, ("card", "card_id"))
        if text is None:
            return None
        if op == "chain":
            out.append(" " * indent + text + " {")
            if i + 1 < L:
                sub = self._render_flat_skeleton(skel, i + 1, indent + 2, L)
                if sub is None:
                    return None
                out.extend(sub)
            out.append(" " * indent + "}")
            return out
        out.append(" " * indent + text)
        if i + 1 < L:
            nxt = skel[i + 1]
            if nxt.get("op") == "chain":
                sub = self._render_flat_skeleton(skel, i + 1, indent, L)
                if sub is None:
                    return None
                out.extend(sub)
            else:
                out.append(" " * indent + "effect {")
                sub = self._render_flat_skeleton(skel, i + 1, indent + 2, L)
                if sub is None:
                    return None
                out.extend(sub)
                out.append(" " * indent + "}")
        return out

    def _render_resume_body(self, indent):
        """Render the bare-resume nested-in-place form from doc['resume'].

        Continuation steps keep their flat doc.steps paths so annotations and
        comments resolve exactly as in the canonical JSON.
        """
        doc = self.doc
        meta = doc.get("resume") if isinstance(doc.get("resume"), dict) else None
        flat = doc.get("steps") if isinstance(doc.get("steps"), list) else []
        if not isinstance(meta, dict):
            return self._emit_children(flat, "steps", 0, indent)
        skel = meta.get("skeleton") if isinstance(meta.get("skeleton"), list) else []
        after = meta.get("after") if isinstance(meta.get("after"), list) else []
        mode = meta.get("mode") or ("nested" if skel else "flat")
        if mode == "flat" or not skel:
            out = []
            if skel and skel[-1].get("op") == "phase":
                # A flat resume after a completed phase block: an empty phase
                # block is illegal, so render the marker + continuation inside
                # the phase block.  The flattened executable sequence is the
                # same (phase remainder then top-level remainder).
                out.append(" " * indent + _phase_header_text(skel[-1]) + " {")
                out.append(" " * (indent + 2) + "resume")
                out.extend(self._emit_children(flat, "steps", 0, indent + 2))
                out.append(" " * indent + "}")
                return out
            if skel:
                sub = self._render_flat_skeleton(skel, 0, indent, len(skel))
                if sub is None:
                    return None
                out.extend(sub)
            out.append(" " * indent + "resume")
            out.extend(self._emit_children(flat, "steps", 0, indent))
            return out
        L = len(skel)
        # flat order: after[L], after[L-1], ..., after[1], after[0]
        starts = [0] * (L + 1)
        cur = 0
        for idx in range(L, 0, -1):
            starts[idx] = cur
            n = int(after[idx]) if idx < len(after) else 0
            cur += max(0, n)
        starts[0] = cur

        def _cnt(idx):
            try:
                return max(0, int(after[idx]))
            except Exception:
                return 0

        def _slice_lines(idx, indent2):
            st = starts[idx]
            cnt = _cnt(idx)
            if cnt <= 0:
                return []
            return self._emit_children(flat[st:st + cnt], "steps", st, indent2)

        def _level(i, indent2):
            hdr = skel[i]
            op = hdr.get("op")
            if op == "phase":
                # phase anchors can hold the resume marker (inside the block).
                out = [" " * indent2 + _phase_header_text(hdr) + " {"]
                if i == L - 1:
                    out.append(" " * (indent2 + 2) + "resume")
                    out.extend(_slice_lines(L, indent2 + 2))
                else:
                    sub = _level(i + 1, indent2 + 2)
                    if sub is None:
                        return None
                    out.extend(sub)
                    cnt = _cnt(i + 1)
                    if cnt > 0:
                        out.extend(_slice_lines(i + 1, indent2 + 2))
                out.append(" " * indent2 + "}")
                return out
            text = self._fields_text(hdr, op, ("card", "card_id"))
            if text is None:
                return None
            out = []
            if op == "chain":
                out.append(" " * indent2 + text + " {")
                if i == L - 1:
                    # 2027-01-01 scope syntax: a chain-level resume whose
                    # continuation answers settlement prompts must live inside
                    # the chain's effect{} block (prompt steps are not legal at
                    # the chain block's direct level).
                    out.append(" " * (indent2 + 2) + "effect {")
                    out.append(" " * (indent2 + 4) + "resume")
                    out.extend(_slice_lines(L, indent2 + 4))
                    out.append(" " * (indent2 + 2) + "}")
                else:
                    sub = _level(i + 1, indent2 + 2)
                    if sub is None:
                        return None
                    out.extend(sub)
                    cnt = _cnt(i + 1)
                    if cnt > 0:
                        out.append(" " * (indent2 + 2) + "effect {")
                        out.extend(_slice_lines(i + 1, indent2 + 4))
                        out.append(" " * (indent2 + 2) + "}")
                out.append(" " * indent2 + "}")
                return out
            # activate / summon / etc. header: follow children live at the same
            # indentation (chain block / effect block).
            out.append(" " * indent2 + text)
            if i == L - 1:
                out.append(" " * indent2 + "effect {")
                out.append(" " * (indent2 + 2) + "resume")
                out.extend(_slice_lines(L, indent2 + 2))
                out.append(" " * indent2 + "}")
                return out
            nxt = skel[i + 1]
            if nxt.get("op") == "chain":
                sub = _level(i + 1, indent2)
            else:
                out.append(" " * indent2 + "effect {")
                sub = _level(i + 1, indent2 + 2)
                if sub is not None:
                    out.extend(sub)
                out.append(" " * indent2 + "}")
                sub = None
            if sub is None and nxt.get("op") == "chain":
                return None
            if sub is not None:
                out.extend(sub)
            cnt = _cnt(i + 1)
            if cnt > 0:
                out.append(" " * indent2 + "effect {")
                out.extend(_slice_lines(i + 1, indent2 + 2))
                out.append(" " * indent2 + "}")
            return out

        body = _level(0, indent)
        if body is None:
            return None
        st0 = starts[0]
        cnt0 = _cnt(0)
        if cnt0 > 0:
            body.extend(self._emit_children(flat[st0:st0 + cnt0], "steps", st0, indent))
        return body

    def render_bare(self):
        """ygo-flow-text/3.0: bare executable body, no declaration shell."""
        doc = self.doc
        lines = ["# " + TEXT_VERSION]
        # 2027-01-01 T1: header document comments (doc.meta) render before auto
        # so flow_to_text parse round-trips meta with the same canonical doc.
        lines.extend(_header_meta_lines(doc.get("meta")))
        # 2027-01-01: flow.auto removed; nothing to render here.
        for key in ("response", "phase_policy"):
            val = doc.get(key)
            if isinstance(val, dict) and val:
                lines.append("%s: %s" % (key, _compact_json(val)))
        # 2027-01-02 sub-flow RFC §1.1: def blocks render before the main flow.
        defs = doc.get("defs")
        if isinstance(defs, dict) and defs:
            for name in sorted(defs.keys()):
                d = defs[name] if isinstance(defs[name], dict) else {}
                lines.append("def %s {" % name)
                lines.extend(self._emit_children(d.get("steps") or [],
                                                 "defs.%s.steps" % name, 0, 2))
                lines.append("}")
        body = self._render_resume_body(0)
        if body is None:
            raise FlowTextError("text_syntax", "flow 正文无法序列化为文本（含无法表示的步骤）", 1, 1, "",
                                "检查 unknown op / 非标准字段")
        lines.extend(body)
        # `return unknown` is emitted by _emit_children inside its effect block
        # (2027-01-01 scope syntax); nothing is appended at the top level.
        return "\n".join(lines) + "\n"


def _header_meta_lines(meta):
    """Serialize doc.meta \u2192 `# @key: value` header lines (T1)."""
    if not isinstance(meta, dict) or not meta:
        return []
    out = []
    # 2027-01-01 (ygo-injection-impl follow-up): only HEADER_META_KEYS have a
    # text header surface; JSON-only meta fields must not be emitted as @key
    # comments (the parser would reject them on round-trip).
    keys = [k for k in HEADER_META_KEYS if k in meta]
    for key in keys:
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            continue
        val = meta.get(key)
        if key == "cards":
            if isinstance(val, (list, tuple)):
                val = ", ".join(str(x) for x in val if x not in (None, ""))
            else:
                val = str(val if val is not None else "")
            if not val:
                val = "-"
        elif key == "when":
            if val in (None, "", {}):
                continue
            try:
                val = json.dumps(val, ensure_ascii=False, separators=(",", ":"))
            except Exception:
                val = str(val)
        else:
            val = str(val if val is not None else "").replace("\r", " ").replace("\n", " ")
        out.append("# @%s: %s" % (key, val))
    return out


def flow_to_text(doc):
    if not isinstance(doc, dict):
        raise FlowTextError("text_syntax", "flow_to_text 需要 JSON 对象", 1, 1, "",
                            "flow 文档顶层必须是对象")
    # 2027-01-01 phase End / end: a canonical bare `end` is sugar-expanded at
    # compile/parse time, so the rendered text always carries the explicit
    # `phase End` step.  Without this the first parse would add it and the
    # rendered text would no longer round-trip.
    doc = copy.deepcopy(doc)
    _expand_end_sugar_top(doc)
    ser = _Serializer(doc)
    return ser.render_bare()


def _expand_end_sugar_top(doc):
    steps = doc.get("steps") if isinstance(doc, dict) else None
    if not isinstance(steps, list):
        return
    ctx = None
    i = 0
    while i < len(steps):
        st = steps[i]
        if isinstance(st, dict):
            if st.get("op") == "phase" and (st.get("owner") or "you") == "you":
                ctx = st.get("phase")
            elif st.get("op") == "end" and ctx != "End":
                steps.insert(i, {"op": "phase", "phase": "End"})
                ctx = "End"
                i += 1
        i += 1


def text_version_of(text):
    """Version marker of a text flow source (3.0 bare body or legacy 2.0)."""
    if not isinstance(text, str):
        return TEXT_VERSION
    t = _strip_bom(text).lstrip(" \t\r\n")
    m = _VERSION_RE.match(t)
    if m:
        mode = _TEXT_VERSION_MODES.get(m.group(1))
        if mode == "legacy":
            return LEGACY_TEXT_VERSION
        if mode == "bare":
            return TEXT_VERSION
    try:
        p = _Parser(text)
        mode = p._check_version()
        bare = (mode == "bare") if mode else p._detect_bare_mode()
        return TEXT_VERSION if bare else LEGACY_TEXT_VERSION
    except Exception:
        return TEXT_VERSION


def parse_flow_text_with_map(text, flow_id=None, entry=None, card_db=None):
    if not isinstance(text, str):
        raise FlowTextError("text_empty", "文本 flow 必须是字符串", 1, 1, "", "类型错误")
    p = _Parser(text, flow_id=flow_id, entry=entry, card_db=card_db)
    doc = p.parse()
    return ParseResult(doc, p.line_map, p.annotation_lines, p.resume_skeleton,
                       getattr(p, "_resume_entry_meta", None))


def parse_flow_text(text, flow_id=None, entry=None, card_db=None):
    return parse_flow_text_with_map(text, flow_id=flow_id, entry=entry,
                                    card_db=card_db).doc


def text_index(text):
    try:
        if not is_text_dsl(text):
            return {}
        return parse_flow_text_with_map(text).line_map
    except Exception:
        return {}


def lookup_location(line_map, path):
    if not isinstance(line_map, dict) or not isinstance(path, str):
        return None
    p = path.strip()
    while p:
        loc = line_map.get(p)
        if isinstance(loc, (tuple, list)) and loc:
            return int(loc[0]), (int(loc[1]) if len(loc) > 1 else 1)
        if isinstance(loc, int):
            return loc, 1
        if p.endswith("]") and "[" in p:
            p = p[:p.rfind("[")]
        elif "." in p:
            p = p.rsplit(".", 1)[0]
        else:
            break
    return None


def attach_locations(errors, text, line_map):
    out = []
    for e in errors or []:
        if isinstance(e, dict):
            item = dict(e)
            if not item.get("line"):
                loc = lookup_location(line_map, item.get("path") or "")
                if loc:
                    item["line"] = loc[0]
                    item["column"] = loc[1]
                    item["snippet"] = _snippet(text, loc[0])
            out.append(item)
        else:
            out.append(e)
    return out
