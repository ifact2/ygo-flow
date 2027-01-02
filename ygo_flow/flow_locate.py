# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
"""1-based JSON source localization for ygo-flow compiler/validator errors.

flow.validate_flow() / flow_check.analyze_flow() work on parsed dicts and only
know JSON paths (steps[3].then[0]).  Agents editing a flow *file* need line
numbers and the offending source snippet so they can fix the exact line.  This
module is pure stdlib and never raises for malformed input.

Adapted from an internal reviewed helper and
extended: anchored path extraction, root/field line fallback, step ordinals.
"""
import json
import re


class LocateError(ValueError):
    pass


def _snippet(text, line, limit=180):
    try:
        lines = str(text or "").splitlines()
        if 1 <= int(line) <= len(lines):
            s = lines[int(line) - 1].strip()
            return s[:limit] + ("\u2026" if len(s) > limit else "")
    except Exception:
        pass
    return ""


class _Scanner(object):
    """Minimal JSON parser that records the 1-based start line of every node."""

    def __init__(self, text):
        self.t = text if isinstance(text, str) else str(text or "")
        self.n = len(self.t)
        self.i = 0
        self.line = 1
        self.col = 1

    def _advance(self, k=1):
        for _ in range(k):
            if self.i >= self.n:
                return
            if self.t[self.i] == "\n":
                self.line += 1
                self.col = 1
            else:
                self.col += 1
            self.i += 1

    def _ws(self):
        while self.i < self.n and self.t[self.i] in " \t\r\n":
            self._advance()

    def _fail(self, msg):
        raise LocateError("%s at line %d col %d" % (msg, self.line, self.col))

    def _string(self):
        if self.i >= self.n or self.t[self.i] != '"':
            self._fail("expected string")
        self._advance()
        out = []
        while self.i < self.n:
            c = self.t[self.i]
            if c == "\\":
                self._advance()
                if self.i >= self.n:
                    self._fail("unterminated escape")
                out.append(self.t[self.i])
                self._advance()
                continue
            if c == '"':
                self._advance()
                return "".join(out)
            out.append(c)
            self._advance()
        self._fail("unterminated string")

    def _value(self, path, out):
        self._ws()
        if self.i >= self.n:
            self._fail("unexpected end")
        c = self.t[self.i]
        if c == "{":
            out.setdefault(path, (self.line, self.col))
            self._advance()
            self._ws()
            if self.i < self.n and self.t[self.i] == "}":
                self._advance()
                return
            while True:
                self._ws()
                if self.i >= self.n or self.t[self.i] != '"':
                    self._fail("expected object key")
                key = self._string()
                self._ws()
                if self.i >= self.n or self.t[self.i] != ":":
                    self._fail("expected colon")
                self._advance()
                child = key if not path else path + "." + key
                self._value(child, out)
                self._ws()
                if self.i < self.n and self.t[self.i] == ",":
                    self._advance()
                    continue
                if self.i < self.n and self.t[self.i] == "}":
                    self._advance()
                    return
                self._fail("expected , or }")
        elif c == "[":
            out.setdefault(path, (self.line, self.col))
            self._advance()
            self._ws()
            if self.i < self.n and self.t[self.i] == "]":
                self._advance()
                return
            idx = 0
            while True:
                child = "%s[%d]" % (path, idx) if path else "[%d]" % idx
                self._value(child, out)
                idx += 1
                self._ws()
                if self.i < self.n and self.t[self.i] == ",":
                    self._advance()
                    continue
                if self.i < self.n and self.t[self.i] == "]":
                    self._advance()
                    return
                self._fail("expected , or ]")
        elif c == '"':
            out.setdefault(path, (self.line, self.col))
            self._string()
        elif c in "-0123456789":
            out.setdefault(path, (self.line, self.col))
            while self.i < self.n and self.t[self.i] in "-+0123456789.eE":
                self._advance()
        elif (self.t.startswith("true", self.i) or self.t.startswith("false", self.i)
              or self.t.startswith("null", self.i)):
            out.setdefault(path, (self.line, self.col))
            for lit in ("true", "false", "null"):
                if self.t.startswith(lit, self.i):
                    self._advance(len(lit))
                    break
        else:
            self._fail("unexpected character %r" % c)


def index_paths(text):
    """Return {json_path: (line, column)} for every node in a JSON text.

    Raises LocateError for syntactically invalid JSON.  Callers that only need
    best-effort mapping (e.g. after a syntax error) should catch it.
    """
    out = {}
    sc = _Scanner(text)
    sc._value("", out)
    return out


def path_line(path, index):
    """Exact path first, then progressively shorter prefixes (field errors)."""
    if not isinstance(index, dict):
        return None
    p = str(path or "")
    if p in index:
        return index.get(p)
    while p:
        cut = p.rfind(".")
        if cut <= 0:
            break
        p = p[:cut]
        if p in index:
            return index.get(p)
    return index.get("")


_PATH_RE = re.compile(r"^((?:steps|auto|when|require|response|phase_policy|follow|pre_steps)"
                      r"(?:\[[^\]]+\]|\.[A-Za-z_][A-Za-z0-9_]*)*)")

_FIELD_PREFIXES = ("schema", "id", "deck", "description", "when", "require",
                   "auto", "steps", "response", "phase_policy")

_REASON_MAP = (
    ("effect_selector_invalid", "effect_selector_invalid",
     "effect=N 必须是正整数（1-based 卡文效果序号 ①②③）"),
    ("effect_selector_conflict", "effect_selector_conflict",
     "effect=N 不能与 index/offer/desc_contains 混用：按卡文序号与按引擎 offer 顺序/desc 是两组选择器"),
    ("effect_selector_card_required", "effect_selector_card_required",
     "effect=N 必须写在写明卡名或卡号的 chain 上"),
    ("effect_number_contract_missing", "effect_number_contract_missing",
     "卡牌契约缺失：无法把卡文效果序号映射到引擎 desc；先重建该卡契约，或改用 desc_contains/index 专家选择器"),
    ("effect_number_contract_stale", "effect_number_contract_stale",
     "卡牌契约是旧版（缺少 effect_numbers）：先重建该卡契约"),
    ("effect_number_conflict", "effect_number_conflict",
     "卡牌脚本中多个效果共用同一卡文序号/描述序号，映射不唯一"),
    ("effect_number_missing", "effect_number_missing",
     "该卡契约没有这个卡文效果序号的可映射描述"),
    ("effect_desc_unresolved", "effect_desc_unresolved",
     "该效果契约的 desc 未解析"),
    ("\u65ad\u8a00\u5931\u8d25", "assert_failed",
     "\u65ad\u8a00\u4e0e\u771f\u5b9e\u63a8\u6f14/\u8fd0\u884c\u671f\u72b6\u6001\u4e0d\u7b26\uff08assert_failed\uff09\uff1a\u671f\u671b\u4e0e\u5b9e\u9645\u89c1\u6d88\u606f\u4e0e checks"),
    ("\u65ad\u8a00\u65e0\u6cd5\u9a8c\u8bc1", "assert_failed",
     "\u65ad\u8a00\u6240\u9700\u4fe1\u606f\u672a\u77e5\uff0c\u5b89\u5168\u4fa7\u6309\u4e0d\u6210\u7acb\u5904\u7406\uff08assert_failed\uff09"),
    ("opponent_not_at_scope_start", "opponent_not_at_scope_start",
     "\u5bf9\u65b9\u6267\u884c\u8bed\u53e5\u5fc5\u987b\u4f4d\u4e8e scope \u5757\u7684\u8d77\u59cb\u4f4d\u7f6e"),
    ("尚未结算完成", "resolution_incomplete", "效果尚未结算完成（真实引擎停在结算提示；需继续覆盖结算或仅可在引入未知后合法截断）"),
    ("single_step_flow", "single_step_flow",
     "单步/纯提示 flow 不合法：必须提交至少推进一个完整动作到结算完成的多步计划（结算提示上的未知截断/中断续写例外，须真实引擎证明结算完成）"),
    ("\u7f3a\u5c11\u7ed3\u7b97\u8986\u76d6", "resolution_incomplete",
     "\u53d1\u52a8\u540e\u7ed3\u7b97\u672a\u88ab flow \u5b8c\u6574\u8986\u76d6\uff08\u9700 follow/\u540e\u7eed prompt \u6b65\u9aa4\u6216\u660e\u786e fallback\uff09"),
    ("unknown op", "unknown_op", "\u672a\u77e5\u7684 op\uff1b\u53ea\u80fd\u7528 skill \u539f\u8bed\u8868\u4e2d\u7684 op"),
    ("needs a then branch", "if_needs_then", "if \u7f3a\u5c11 then \u5206\u652f"),
    ("while needs a when", "while_needs_when", "while \u7f3a\u5c11 when \u6761\u4ef6"),
    ("needs max_iters", "while_max_iters", "while.max_iters \u5fc5\u987b\u5728 1..20"),
    ("needs times", "repeat_times", "repeat.times \u5fc5\u987b\u5728 1..20"),
    ("not in cards.cdb", "card_not_in_cdb", "\u5361\u53f7/\u5361\u540d\u4e0d\u5728 cards.cdb"),
    ("not in the current deck", "card_not_in_deck", "\u8fd9\u5f20\u5361\u4e0d\u5c5e\u4e8e\u5f53\u524d\u5361\u7ec4"),
    ("not normal summonable", "not_normal_summonable", "\u8fd9\u5f20\u5361\u4e0d\u80fd\u901a\u5e38\u53ec\u5524\uff08\u6539\u7528 spsummon \u6216\u53d1\u52a8\u6548\u679c\uff09"),
    ("needs a monster", "type_error", "\u8fd9\u4e2a op \u9700\u8981\u602a\u517d\u5361"),
    ("needs a spell/trap", "type_error", "set_spell \u9700\u8981\u9b54\u9677\u5361"),
    ("needs a card with an effect", "type_error", "activate \u9700\u8981\u6709\u6548\u679c\u7684\u5361"),
    ("has unknown field", "field_not_allowed", "\u8be5\u5bf9\u8c61/op \u4e0d\u5141\u8bb8\u8fd9\u4e2a\u5b57\u6bb5\uff08\u4e25\u683c\u767d\u540d\u5355\uff09"),
    ("field ", "field_not_allowed", "\u8be5\u5bf9\u8c61/op \u4e0d\u5141\u8bb8\u8fd9\u4e2a\u5b57\u6bb5\uff08\u4e25\u683c\u767d\u540d\u5355\uff09"),
    ("deck mismatch", "deck_mismatch", "flow.deck \u5fc5\u987b\u7b49\u4e8e\u5f53\u524d deck"),
    ("must be an int", "type_error", "\u7c7b\u578b\u9519\u8bef\uff1a\u9700\u8981\u6574\u6570"),
    ("must be a bool", "type_error", "\u7c7b\u578b\u9519\u8bef\uff1a\u9700\u8981 bool"),
    ("must be a list", "type_error", "\u7c7b\u578b\u9519\u8bef\uff1a\u9700\u8981\u6570\u7ec4"),
    ("must be an object", "type_error", "\u7c7b\u578b\u9519\u8bef\uff1a\u9700\u8981\u5bf9\u8c61"),
    ("must be a string", "type_error", "\u7c7b\u578b\u9519\u8bef\uff1a\u9700\u8981\u5b57\u7b26\u4e32"),
    ("must be a non-empty list", "type_error", "\u9700\u8981\u975e\u7a7a\u6570\u7ec4"),
    ("must not be empty", "empty_value", "\u4e0d\u80fd\u4e3a\u7a7a"),
    ("more than", "too_many", "\u8d85\u8fc7\u6570\u91cf\u4e0a\u9650"),
    ("duplicate", "duplicate", "\u91cd\u590d\u7684 id"),
    ("is required", "required", "\u7f3a\u5c11\u5fc5\u586b\u5b57\u6bb5"),
    ("must match", "invalid_value", "\u5b57\u6bb5\u683c\u5f0f\u4e0d\u7b26\u5408\u8981\u6c42"),
    ("must be one of", "invalid_value", "\u5b57\u6bb5\u503c\u4e0d\u5408\u6cd5"),
    ("is not a known", "invalid_value", "\u5b57\u6bb5\u503c\u4e0d\u5408\u6cd5"),
    ("invalid", "invalid_value", "\u5b57\u6bb5\u503c\u4e0d\u5408\u6cd5"),
)


def _reason_for(msg, code=None):
    s = str(msg or "")
    for needle, c, reason in _REASON_MAP:
        if needle in s:
            return code or c, reason
    return code or "invalid_flow", s or "flow \u6821\u9a8c\u5931\u8d25"


def _path_from_message(msg):
    m = _PATH_RE.search(str(msg or ""))
    if m:
        return m.group(1)
    s = str(msg or "")
    for f in _FIELD_PREFIXES:
        if s.startswith(f + " ") or s.startswith(f + ".") or s.startswith(f + ":") or s == f:
            return f
    return ""


def _refine_path(path, msg):
    """Prefer the offending field's line (op/card_id/field values) when known."""
    if not path:
        return path
    if path.endswith(".op"):
        # already the primitive's op field; never append a second field
        return path
    m = str(msg or "")
    if ("unknown op" in m or "\u53ea\u56de\u7b54" in m or "needs a monster" in m
            or "needs a spell/trap" in m or "needs a card with an effect" in m
            or "not normal summonable" in m):
        return path + ".op"
    # Real-engine dryrun errors (core_dryrun): point at the primitive's op line.
    if ("no legal offer maps to this step" in m or "next step is for" in m
            or "precondition" in m or "unsupported_prompt" in m
            or "no legal mapping" in m):
        return path + ".op"
    if "opponent_not_at_scope_start" in m:
        return path + ".op"
    # 2026-12-31 assert_failed: point at the assert step's op line (like engine
    # step errors above) so the LLM edits the right JSON line.
    if "\u65ad\u8a00\u5931\u8d25" in m or "\u65ad\u8a00\u65e0\u6cd5\u9a8c\u8bc1" in m:
        return path + ".op"
    if ("card_id" in m or "card says" in m
            or "card %r" in m and "not in cards.cdb" in m):
        # 2026-12-31: message "steps[0].card_id ..." already ends at the field;
        # do not append card_id twice (steps[0].card_id.card_id).
        if path.endswith(".card_id"):
            return path
        return path + ".card_id"
    mm = re.search(r"field ['\"]([^'\"]+)['\"] not allowed", m)
    if mm:
        return path + "." + mm.group(1)
    for needle, field in (("needs a then branch", "then"),
                          ("needs max_iters", "max_iters"),
                          ("needs times", "times"),
                          ("while needs a when", "when"),
                          ("option needs", "index"),
                          ("position is not a known", "position"),
                          ("prefer must", "prefer"),
                          ("direct_only must", "direct_only"),
                          ("count must", "count"),
                          ("names must", "names"),
                          ("hint_name", "hint_name"),
                          ("optional must", "optional")):
        if needle in m:
            return path + "." + field
    return path


def _primitive_paths(steps, prefix, out):
    """Pre-order primitive paths (same numbering as flow_check._index_steps)."""
    if not isinstance(steps, list):
        return
    for i, step in enumerate(steps):
        if not isinstance(step, dict):
            continue
        path = "%s[%d]" % (prefix, i)
        op = step.get("op")
        if op == "if":
            _primitive_paths(step.get("then"), path + ".then", out)
            _primitive_paths(step.get("else"), path + ".else", out)
        elif op in ("while", "repeat"):
            _primitive_paths(step.get("steps"), path + ".steps", out)
        elif op == "branch":
            for ci, case in enumerate(step.get("cases") or []):
                if isinstance(case, dict):
                    _primitive_paths(case.get("steps"), path + ".cases[%d].steps" % ci, out)
            _primitive_paths(step.get("default"), path + ".default", out)
        elif op == "scope":
            _primitive_paths(step.get("steps"), path + ".steps", out)
        elif op == "phase":
            # 2027-01-01 instant phase: pre-transition chains keep line mapping.
            _primitive_paths(step.get("pre_steps"), path + ".pre_steps", out)
        elif op == "end" and isinstance(step.get("pre_steps"), list):
            _primitive_paths(step.get("pre_steps"), path + ".pre_steps", out)
        elif op in ("summon", "spsummon", "activate", "set_monster", "set_spell",
                    "reposition", "battle", "attack", "mp2", "end_battle", "end",
                    "select_card", "effect_yes", "effect_no", "option", "position",
                    "place", "chain", "chain_pass", "opponent", "announce"):
            out[path] = len(out) + 1


def step_index(doc):
    """Return {json_path: 1-based primitive ordinal} for a flow document."""
    out = {}
    if isinstance(doc, dict):
        _primitive_paths(doc.get("steps"), "steps", out)
    return out


def annotate_errors(errors, text, doc=None, default_path=None):
    """Attach 1-based line/column/snippet/reason to validate_flow/flow_check errors.

    errors: list of str (validate_flow) or dict {code, step, path, message}.
    text: the raw JSON source the doc came from (may be None -> no line info).
    doc: parsed document (used to derive the 1-based primitive step ordinal).
    """
    if not errors:
        return []
    idx = {}
    src = text if isinstance(text, str) else None
    if src:
        try:
            # 2027-01-01 spsummon: a macro source's expanded doc has
            # different paths than the authoring text; the expansion registers
            # its remapped line_map keyed by (text sha, expanded doc sha).
            _cached = None
            try:
                from . import flow_macro
                _cached = flow_macro.cached_line_map(src, doc) if isinstance(doc, dict) else None
            except Exception:
                _cached = None
            if isinstance(_cached, dict) and _cached:
                idx = _cached
            # 2026-12-31 text DSL (ygo-flow-text/1): line_map from the parser;
            # JSON sources keep the existing brace/quote scanner.
            elif src.lstrip("\ufeff \t\r\n")[:1] not in ("{", "["):
                from . import flow_text
                idx = flow_text.text_index(src)
            else:
                idx = index_paths(src)
        except Exception:
            idx = {}
    sidx = step_index(doc) if isinstance(doc, dict) else {}
    out = []
    for e in errors:
        if isinstance(e, dict):
            code = str(e.get("code") or "invalid_flow")
            path = e.get("path")
            step = e.get("step")
            msg = str(e.get("message") or "")
        else:
            msg = str(e)
            path = None
            step = None
            code = None
        if not path:
            path = _path_from_message(msg)
        if step is None and path:
            step = sidx.get(path)
        if not path and default_path:
            path = default_path
        if path:
            path = _refine_path(path, msg)
        line = None
        col = None
        if idx:
            loc = path_line(path, idx)
            if isinstance(loc, tuple):
                line, col = loc[0], loc[1]
            elif isinstance(loc, int):
                line = loc
        code2, reason = _reason_for(msg, code)
        item = {"code": code2, "message": msg[:500], "reason": reason}
        if step is not None:
            item["step"] = step
        if path:
            item["path"] = path
        elif isinstance(e, dict) and "path" in e:
            item["path"] = e.get("path")
        if line:
            item["line"] = int(line)
            if col:
                item["column"] = int(col)
            item["snippet"] = _snippet(src, line)
        # 2026-12-31 assert: keep the structured expected/actual/checks so the
        # LLM and the spectator can show WHY the checkpoint failed.
        if isinstance(e, dict):
            for _k in ("label", "expected", "actual", "check_index", "description", "checks",
                       "prompt", "action_op", "op", "type", "key", "condition",
                       "action_index", "action_ordinal"):
                if e.get(_k) is not None:
                    item[_k] = e.get(_k)
            if isinstance(e.get("assert"), dict):
                _a = e.get("assert") or {}
                item["assert"] = {
                    "label": _a.get("label"), "status": _a.get("status"),
                    "checks": (_a.get("checks") or [])[:8],
                    "failed": (_a.get("failed") or [])[:8],
                    "unknown": (_a.get("unknown") or [])[:8],
                }
        out.append(item)
    return out


def syntax_error(text, exc):
    """Structured error for json.JSONDecodeError (1-based line + column)."""
    line = int(getattr(exc, "lineno", 1) or 1)
    col = int(getattr(exc, "colno", 1) or 1)
    msg = str(getattr(exc, "msg", None) or exc)
    return {"code": "json_syntax", "line": line, "column": col,
            "snippet": _snippet(text, line),
            "message": "\u7b2c %d \u884c\u7b2c %d \u5217 JSON \u8bed\u6cd5\u9519\u8bef\uff1a%s" % (line, col, msg),
            "reason": "JSON \u8bed\u6cd5\u9519\u8bef\uff08\u68c0\u67e5\u8be5\u884c\u7684\u9017\u53f7/\u5f15\u53f7/\u62ec\u53f7\uff09"}


def format_error(e):
    if not isinstance(e, dict):
        return str(e)
    parts = []
    if e.get("line"):
        parts.append("\u7b2c %s \u884c" % e.get("line"))
        if e.get("column"):
            parts[-1] += "\u7b2c %s \u5217" % e.get("column")
    if e.get("step"):
        parts.append("\u7b2c %s \u6b65" % e.get("step"))
    if e.get("path"):
        parts.append("(%s)" % e.get("path"))
    head = " ".join(parts)
    msg = str(e.get("message") or e.get("code") or "")
    sn = str(e.get("snippet") or "")
    line = ((head + " ") if head else "") + "[" + str(e.get("code") or "invalid_flow") + "]: " + msg
    if e.get("reason") and e.get("reason") != msg:
        line += " \uff5c \u539f\u56e0: " + str(e.get("reason"))
    if sn:
        line += " \uff5c \u7247\u6bb5: " + sn
    return line


def format_errors(errors):
    return "\n".join(format_error(e) for e in (errors or []))
