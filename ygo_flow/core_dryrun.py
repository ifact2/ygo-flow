# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
"""Core dry-run integration (static+engine validation, snapshot snapshots, rounds).

The sidecar contract is docs/20261227-core-dryrun-contract.md.  This module is
stdlib-only (urllib) because the agent image has no requests package.  It never
raises for infrastructure failures: callers get a small dict with "degraded"
and fall back to the P5 hand-written flow_check compiler.
"""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import base64
import hashlib
import copy

from . import flow_locate

PHASE_NAMES = {
    0x01: "Draw", 0x02: "Standby", 0x04: "Main1", 0x08: "BattleStart",
    0x10: "BattleStep", 0x20: "Damage", 0x40: "DamageCal", 0x80: "Battle",
    0x100: "Main2", 0x200: "End",
}


class DryrunUnavailable(Exception):
    """Snapshot or sidecar could not be reached; caller must degrade to L1."""


def phase_name(value):
    """Convert the numeric ocgcore phase bit from the snapshot API to the
    WindBot phase string used by ygo-flow/1 conditions."""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return value if isinstance(value, str) else None
    if n in PHASE_NAMES:
        return PHASE_NAMES[n]
    for bit, name in PHASE_NAMES.items():
        if n & bit:
            return name
    return "Phase%d" % n


def _token(settings):
    p = getattr(settings, "core_dryrun_token_file", "") or ""
    if p:
        try:
            with open(p, "r", encoding="utf-8") as f:
                t = f.read().strip()
            if t:
                return t
        except OSError:
            pass
    return getattr(settings, "core_dryrun_token", "") or ""


def configured(settings):
    try:
        return bool(getattr(settings, "core_dryrun_enabled", True)
                    and getattr(settings, "core_dryrun_url", "")
                    and getattr(settings, "core_snapshot_url", ""))
    except Exception:
        return False


def _http_error_code(exc):
    try:
        raw = exc.read(4096)
        obj = json.loads(raw.decode("utf-8", "replace"))
        e = obj.get("error") if isinstance(obj, dict) else None
        if isinstance(e, dict) and e.get("code"):
            return str(e.get("code"))[:60]
    except Exception:
        pass
    return None


def _request(req, timeout):
    with urllib.request.urlopen(req, timeout=max(0.2, float(timeout))) as resp:
        raw = resp.read()
    return json.loads(raw.decode("utf-8"))


def _b64_info(s):
    """(decoded_bytes, sha256) for a base64 snapshot/pending payload; never logs it."""
    if not isinstance(s, str) or not s:
        return None, None
    try:
        clean = s.strip().replace("-", "+").replace("_", "/")
        clean += "=" * ((4 - len(clean) % 4) % 4)
        raw = base64.b64decode(clean, validate=False)
        return len(raw), hashlib.sha256(raw).hexdigest()
    except Exception:
        return None, None


def snapshot_meta(snap):
    """Small, log-safe description of the duel state a dryrun started from.

    The real snapshot itself is a ~16.7MB WASM image and is never logged; this
    records its provenance (srvpro2 pending response vs record-room pending),
    size/hash, and the turn/phase/seat context supplied with it.
    """
    if not isinstance(snap, dict):
        return None
    out = {
        "source": snap.get("_source") or "srvpro2_pending_snapshot",
        "seat": snap.get("seat"),
        "prompt": snap.get("prompt"),
        "phase": phase_name(snap.get("phase")),
        "turn": snap.get("turn"),
        "turn_player": snap.get("turn_player"),
    }
    sb = snap.get("snapshot_b64")
    pb = snap.get("pending_message_b64")
    if isinstance(sb, str) and sb:
        nbytes, sha = _b64_info(sb)
        if snap.get("snapshot_bytes") is not None:
            nbytes = snap.get("snapshot_bytes")
        if snap.get("snapshot_sha256"):
            sha = snap.get("snapshot_sha256")
        out["snapshot_bytes"] = nbytes
        out["snapshot_sha256"] = sha
    if isinstance(pb, str) and pb:
        _, psha = _b64_info(pb)
        out["pending_sha256"] = psha
    return {k: v for k, v in out.items() if v is not None}


def flow_success(dr):
    """Did the flow's own steps all execute without engine errors?

    The sidecar's ok is status-flow_completed/duel_end only.  A flow that ends
    with `end` legitimately reaches the opponent's next decision after all its
    steps executed (status=opponent_decision) -- that is a successful flow, not
    an error.  If steps are left unreached or errors exist, it is not.

    2027-01-02: the fork dryrun marks steps of an untaken if/else/branch/loop/
    scope path outcome=skipped.  Only the actually executed (taken) path is
    judged: executed|skipped pass, while a not_reached/failed step means the
    flow stopped before completing a step that was on the executed path.
    """
    if not isinstance(dr, dict):
        return False
    if dr.get("ok"):
        return True
    if not dr.get("available"):
        return False
    res = dr.get("result") if isinstance(dr.get("result"), dict) else {}
    baseline = res.get("baseline") if isinstance(res.get("baseline"), dict) else {}
    status = baseline.get("status") or dr.get("status")
    if status != "opponent_decision":
        return False
    if dr.get("errors") or baseline.get("errors"):
        return False
    steps = baseline.get("steps") or []
    if not steps:
        return False
    return all(isinstance(s, dict) and s.get("outcome") in ("executed", "skipped")
               for s in steps)


def verdict_errors(dr):
    """Actionable errors for a failed whole-flow verdict that reported none.

    2027-01-02 r19 sky-12 v2: an if/else flow whose taken branch executed and
    whose untaken else branch was counted as 'not_reached' returned ok=false
    with errors=[] -- the model had nothing to act on and rewrote the flow
    blindly.  A failed verdict must always carry a reason.  When the engine
    reported no error, explain which steps of the executed path were not
    executed/failed (1-based step ordinal + path so callers can attach the
    source line), or that the flow never reached a successful status.  Untaken
    conditional-branch steps are outcome=skipped in the fork dryrun and are
    never reported here.
    """
    if not isinstance(dr, dict) or not dr.get("available"):
        return []
    try:
        if flow_success(dr):
            return []
    except Exception:
        return []
    if dr.get("errors"):
        return []
    res = dr.get("result") if isinstance(dr.get("result"), dict) else {}
    if res.get("errors"):
        return []
    try:
        if resolution_errors(dr):
            return []
    except Exception:
        pass
    base = res.get("baseline") if isinstance(res.get("baseline"), dict) else {}
    status = str(base.get("status") or dr.get("status") or "?")
    steps = base.get("steps") if isinstance(base.get("steps"), list) else []
    out = []
    if not steps:
        out.append({
            "code": "steps_report_missing",
            "message": ("flow 未通过真实引擎裁决（status=%s），且引擎未返回 baseline.steps，"
                        "无法证明 flow 的每个步骤都已执行/跳过。请重跑 dryrun（使用同源重建的 "
                        "fork 推演引擎）；若仍失败，按 errors/simulation 修正 flow。" % status),
            "reason": "引擎未报告步骤执行状态，无法证明 flow 完成",
            "status": status})
        return out
    for s in steps:
        if not isinstance(s, dict):
            continue
        oc = s.get("outcome")
        if oc in ("executed", "skipped"):
            continue
        _step = s.get("step")
        _op = s.get("op") or "?"
        _path = s.get("path") or ""
        _what = "失败" if oc == "failed" else "未执行"
        out.append({
            "code": "step_failed" if oc == "failed" else "step_not_executed",
            "message": ("flow 未通过真实引擎裁决（status=%s）：第 %s 步（op=%s，path=%s）%s"
                        "（outcome=%s）。该步位于实际执行路径上；若它位于未走到的 "
                        "if/branch/while/scope 分支内，应使用同源重建的 fork 推演引擎把未走分支"
                        "记为 skipped；否则补齐该步的 follow/提示步骤，或用 if/branch 的 when "
                        "表达条件分支（未写不等于跳过，optional 已不再跳过步骤）。"
                        % (status, _step if _step is not None else "?", _op,
                           _path or "?", _what, oc)),
            "reason": "flow 步骤未执行/失败（%s）" % oc,
            "step": _step, "path": _path, "op": _op, "outcome": oc, "status": status})
        if len(out) >= 4:
            break
    if not out:
        out.append({
            "code": "flow_not_completed",
            "message": ("flow 未通过真实引擎裁决（status=%s，engine_ok=false）但引擎未给出错误；"
                        "合法成功仅当 status=flow_completed/duel_end，或 status=opponent_decision "
                        "且实际执行路径上的步骤全部 executed/skipped。请检查 flow 末尾是否缺 "
                        "end/阶段步骤，或补全被中断动作的结算 follow。" % status),
            "reason": "flow 未完成且引擎无错误详情",
            "status": status})
    return out


def resolution_of(obj):
    """Engine activation-resolution verdict (2026-12-31, pending_resolution).

    Accepts a check_flow wrapper ({result: ...}) or a raw dryrun result.
    Returns the sidecar's {pending, continuation_required, unknown_introduced,
    unknown_types, activate_step, activate_path, prompt, final_status} or None.
    """
    if not isinstance(obj, dict):
        return None
    res = obj.get("result") if isinstance(obj.get("result"), dict) else obj
    if not isinstance(res, dict):
        return None
    r = res.get("resolution")
    if not isinstance(r, dict):
        base = res.get("baseline")
        r = base.get("resolution") if isinstance(base, dict) else None
    return r if isinstance(r, dict) else None


def resolution_error(dr):
    """Return the first line-annotatable error for an unfinished action
    resolution without unknown information (kept for existing callers).

    Per-action errors are returned by resolution_errors(); this wrapper returns
    the first of them.  Summon-type actions (summon / spsummon) are judged
    exactly like an activate; a pending action that introduced unknown info
    (drawn card identity / opponent hidden choice) is a legal cut, not an error.
    """
    errs = resolution_errors(dr)
    return errs[0] if errs else None


def _resolution_action_what(op):
    if op == "activate":
        return "发动的效果尚未结算完成"
    if op in ("summon", "spsummon"):
        return "召唤成功时点的全部触发/响应效果尚未结算完成（召唤动作未结算完成）"
    if op == "in_progress":
        return "续写 flow 所接续的动作尚未结算完成"
    return "动作尚未结算完成"


def _resolution_action_error(r, ordinal, op, path, step, prompt):
    what = _resolution_action_what(op)
    index = ("第 %s 个行动" % ordinal) if ordinal else "flow 行动"
    return {
        "code": "resolution_incomplete",
        "message": ("%s未结算完成（op=%s）：%s；真实引擎停在结算提示 %s，且没有引入未知信息；"
                    "必须继续覆盖这个行动的结算（follow / select_card / select_option / select_effect_yn / "
                    "select_yesno / select_position / effect_yes / effect_no 等步骤，或 flow.auto）直到回到 "
                    "select_idle/select_battle/结算完成；多行动 flow 的每个行动都要独立结算完成，"
                    "resolution_fallback 声明不能代替实际推进"
                    % (index, op, what, prompt)),
        "reason": ("%s未结算完成" % index),
        "path": (path + ".op") if path else None,
        "step": step,
        "prompt": prompt,
        "action_op": op,
        "action_index": ordinal,
        "action_ordinal": ordinal,
    }


def resolution_errors(dr):
    """All per-action resolution_incomplete errors for an engine dryrun result.

    The sidecar reports every high-level action the flow touched.  Each action
    that is still unsettled when the flow ends (and introduced no unknown
    information) produces one error, located at that action's own step/path and
    carrying the 1-based action ordinal (`第 N 个行动未结算完成`).  Legacy
    single-action payloads (no incomplete_actions list) still produce the same
    old error shape.
    """
    r = resolution_of(dr)
    if not isinstance(r, dict):
        return []
    out = []
    incomplete = r.get("incomplete_actions")
    if isinstance(incomplete, list) and incomplete:
        for i, a in enumerate(incomplete[:8]):
            if not isinstance(a, dict):
                continue
            ordinal = a.get("ordinal") or a.get("action_index") or (i + 1)
            op = str(a.get("action_op") or a.get("op") or r.get("action_op") or "activate")
            path = str(a.get("path") or "")
            step = a.get("step") if a.get("step") is not None else r.get("action_step")
            prompt = str(a.get("prompt") or r.get("prompt") or "?")
            out.append(_resolution_action_error(r, ordinal, op, path, step, prompt))
        return out
    if not r.get("pending") or r.get("unknown_introduced"):
        return []
    path = str(r.get("action_path") or r.get("activate_path") or "")
    step = r.get("action_step") if r.get("action_step") is not None else r.get("activate_step")
    op = str(r.get("action_op") or "activate")
    prompt = str(r.get("prompt") or "?")
    ordinal = r.get("action_ordinal") or r.get("action_index") or 1
    return [_resolution_action_error(r, ordinal, op, path, step, prompt)]


def attach_resolution(comp, dr, text=None, doc=None):
    """Attach the resolution verdict + completeness error to a compile/dryrun result.

    * pending + no unknown  -> error resolution_incomplete (makes comp ok=False)
    * pending + unknown     -> legal cut, comp.continuation_required=True + warning
    Mutates and returns comp.  Never raises.
    """
    if not isinstance(comp, dict):
        return comp
    try:
        r = resolution_of(dr)
        if not isinstance(r, dict):
            return comp
        comp["resolution"] = r
        comp["pending_resolution"] = bool(r.get("pending"))
        errs = resolution_errors(dr)
        if errs:
            if text and doc is not None:
                errs = flow_locate.annotate_errors(errs, text, doc=doc)
            # merge_engine_result may already have merged dr["errors"] (check_flow
            # reports the same per-action errors there); do not duplicate them.
            _have = {
                (str(x.get("code")), str(x.get("path")), str(x.get("action_index")),
                 str(x.get("message")))
                for x in (comp.get("errors") or []) if isinstance(x, dict)}
            errs = [x for x in errs if isinstance(x, dict) and
                    (str(x.get("code")), str(x.get("path")), str(x.get("action_index")),
                     str(x.get("message"))) not in _have]
            if not errs:
                return comp
            comp["engine_errors"] = (list(comp.get("engine_errors") or []) + errs)[:20]
            comp["errors"] = (list(comp.get("errors") or []) + errs)[:40]
            comp["ok"] = False
        elif r.get("pending") and r.get("unknown_introduced"):
            types = ",".join(str(x) for x in (r.get("unknown_types") or [])) or "unknown"
            unknown_actions = [a for a in (r.get("unknown_actions") or []) if isinstance(a, dict)]
            act_txt = "、".join(
                ("第 %s 个行动(%s)" % (a.get("ordinal"), a.get("action_op") or "?"))
                for a in unknown_actions[:4])
            first = unknown_actions[0] if unknown_actions else {}
            warn = {
                "code": "pending_resolution",
                "message": ("动作结算中已引入未知信息（%s）；flow 可在该实际操作完成后合法截断，"
                            "运行期未知变已知后继续结算/续写（continuation_required）；引入未知的行动：%s"
                            % (types, act_txt or "（见 resolution.unknown_actions）")),
                "path": ((str(first.get("path") or r.get("action_path") or r.get("activate_path") or "") + ".op")
                         if (first.get("path") or r.get("action_path") or r.get("activate_path")) else None),
                "step": (first.get("step") if first.get("step") is not None else (
                    r.get("action_step") if r.get("action_step") is not None else r.get("activate_step"))),
                "action_index": first.get("ordinal"),
                "action_op": first.get("action_op"),
            }
            if text and doc is not None:
                warn = flow_locate.annotate_errors([warn], text, doc=doc)[0]
            comp["engine_warnings"] = (list(comp.get("engine_warnings") or []) + [warn])[:20]
            comp["warnings"] = (list(comp.get("warnings") or []) + [warn])[:20]
            comp["continuation_required"] = True
    except Exception:
        pass
    return comp


_CARD_DB_CACHE = {}


def _card_name_lookup(settings):
    """Best-effort card_id -> Chinese name resolver (settings.windbot_db) for
    enriching optimistic assumptions.  Returns None when unavailable."""
    path = str(getattr(settings, "windbot_db", "") or "")
    if not path:
        return None
    db = _CARD_DB_CACHE.get(path)
    if db is None:
        try:
            from . import flow as _flow_engine
            db = _flow_engine.CardDB(path)
        except Exception:
            db = False
        _CARD_DB_CACHE[path] = db
    if not db:
        return None

    def _lookup(cid):
        try:
            info = db.get(cid)
        except Exception:
            info = None
        return (info or {}).get("name") if isinstance(info, dict) else None

    return _lookup


def _walk_flow_steps(flow):
    """Map sidecar step paths / 1-based primitive ordinals to flow step dicts.

    Mirrors flow_locate.step_index/flow_engine.indexFlowSteps: only primitive
    ops are numbered; if/while/repeat/branch/scope are containers.
    """
    by_path = {}
    by_step = {}

    def walk(steps, prefix, numbered=True):
        if not isinstance(steps, list):
            return
        for i, step in enumerate(steps):
            if not isinstance(step, dict):
                continue
            path = "%s[%d]" % (prefix, i)
            op = step.get("op")
            if op == "if":
                walk(step.get("then"), path + ".then")
                walk(step.get("else"), path + ".else")
            elif op in ("while", "repeat"):
                walk(step.get("steps"), path + ".steps")
            elif op == "branch":
                for ci, case in enumerate(step.get("cases") or []):
                    if isinstance(case, dict):
                        walk(case.get("steps"), path + ".cases[%d].steps" % ci)
                walk(step.get("default"), path + ".default")
            elif op == "scope":
                walk(step.get("steps"), path + ".steps")
            elif op:
                if numbered:
                    n = len(by_step) + 1
                    by_step[n] = (path, step)
                    by_path[path] = (n, step)
                else:
                    # follow steps are not part of the sidecar's ordinal
                    # numbering; keep their path -> step for line lookup only.
                    by_path[path] = (None, step)
                # `follow` steps execute after their host step; they are not
                # indexed by the sidecar, but their JSON path has a line.
                if isinstance(step.get("follow"), list):
                    walk(step.get("follow"), path + ".follow", numbered=False)

    if isinstance(flow, dict):
        walk(flow.get("steps"), "steps")
    return by_path, by_step


def _find_announce_step(flow, card_id=None, card_name=None):
    """Locate the announce step matching a declared card (old sidecar fallback)."""
    by_path, _by_step = _walk_flow_steps(flow)
    for path, (n, step) in by_path.items():
        if step.get("op") != "announce":
            continue
        if card_id is not None and step.get("card_id") is not None:
            try:
                if int(step.get("card_id")) == int(card_id):
                    return path, n, step
            except (TypeError, ValueError):
                pass
        if card_name and isinstance(step.get("card"), str) and step.get("card") == card_name:
            return path, n, step
    return None


def _assumption_related_names(a, step, flow, key):
    """Card names referenced by a condition spec (only *_names_* keys)."""
    out = []
    if not key or not isinstance(key, str) or "names" not in key:
        return out
    conds = []
    if isinstance(step, dict) and isinstance(step.get("when"), dict):
        conds.append(step.get("when"))
    if isinstance(flow, dict):
        for field in ("when", "require"):
            if isinstance(flow.get(field), dict):
                conds.append(flow.get(field))
    for cond in conds:
        if key not in cond:
            continue
        spec = cond.get(key)
        if isinstance(spec, list):
            for x in spec:
                if isinstance(x, str) and x and x not in out:
                    out.append(x)
        elif isinstance(spec, str) and spec and spec not in out:
            out.append(spec)
    return out


def assumption_description(a, card_name=None, step=None):
    """Human-readable Chinese description of an assumption / dryrun note.

    2026-12-31: every entry carries kind=optimistic|deterministic|informational.
    Only kind=optimistic is a real assumption about the flow conclusion;
    deterministic entries are engine facts and informational entries are
    unknown values no later flow op/condition depends on."""
    if not isinstance(a, dict):
        return str(a)
    class_kind = str(a.get("kind") or "optimistic")
    kind = str(a.get("type") or a.get("code") or "assumption")
    name = card_name or a.get("card_name") or a.get("card") or ""
    who = "对方" if a.get("player") == "opponent" else "我方"
    if class_kind == "deterministic":
        if kind == "draw_resolved":
            return ("%s抽卡：由真实引擎按卡组数量/牌序直接结算，共 %s 张"
                    "（确定性结果，非假设）" % (who, a.get("count") if a.get("count") is not None else "?"))
        if kind == "opponent_unknown_choice":
            return ("确定性结果：对方 %s 只有唯一合法选择（%s），由引擎确定，非假设"
                    % (a.get("prompt") or "?", a.get("choice") or "(无)"))
        return str(a.get("message") or "确定性结果（非假设）")
    if class_kind == "informational":
        if kind == "opponent_unknown_choice":
            return ("信息性说明：对方 %s 的选择（%s）未被后续 flow 步骤/条件引用，"
                    "不构成乐观假设" % (a.get("prompt") or "?", a.get("choice") or "(无)"))
        if kind == "drawn_card_identity":
            return ("信息性说明：本次%s抽到的卡身份未被后续 flow 步骤/条件引用，"
                    "不构成乐观假设" % who)
        return str(a.get("message") or "未被后续 flow 依赖的未知信息（非假设）")
    if kind == "hidden_card_assumed":
        return ("宣言「%s」→ 视为对方卡组有该卡并成功加入手牌"
                "（仅本次推演；实际对局以真实结算为准）" % (name or "?"))
    if kind == "unknown_condition":
        key = a.get("key") or a.get("condition") or "?"
        who = ("「%s」的" % name) if name else ""
        return "%s未知条件「%s」→ 乐观视为成立（非确定；实际对局未知按不成立）" % (who, key)
    if kind == "opponent_unknown_choice":
        prompt = a.get("prompt") or "?"
        choice = a.get("choice") or "(无)"
        who = ("「%s」结算中：" % name) if name else ""
        return ("%s对方 %s 的未知选择 → 乐观取有利默认（%s，非确定）；"
                "后续 flow 步骤/条件引用了该选择" % (who, prompt, choice))
    if kind == "drawn_card_identity":
        return ("抽卡依赖假设：后续 flow 步骤/条件引用了本次%s抽到的卡「%s」；"
                "推演按快照真实牌序使用了该卡（对玩家未知，属非确定前提，仅本次推演）"
                % (who, name or "?"))
    return str(a.get("message") or kind)


def _enrich_issue_list(assumptions, flow=None, text=None, card_lookup=None,
                       default_kind="optimistic", desc_field="assumption"):
    """Shared enrichment for assumptions[] (optimistic only) and notes[].

    Attaches card identity, a readable Chinese description, the source flow
    line/op, kind and dependency provenance.  Old payloads without kind default
    to optimistic for assumptions[] (the historical semantics) and informational
    for notes[]; no existing field is dropped (additive)."""
    if not isinstance(assumptions, list):
        return []
    by_path, by_step = _walk_flow_steps(flow)
    line_index = {}
    if isinstance(text, str) and text.strip():
        try:
            line_index = flow_locate.index_paths(text)
        except Exception:
            line_index = {}

    def _line_for(path):
        if not path or not line_index:
            return None
        hit = flow_locate.path_line(path, line_index)
        try:
            return int(hit[0]) if isinstance(hit, (tuple, list)) and hit else None
        except (TypeError, ValueError):
            return None

    def _dependency_for_display(item):
        dep = item.get("dependency")
        if not isinstance(dep, dict):
            return None
        out = {"depended": bool(dep.get("depended")), "forced": bool(dep.get("forced")),
               "reason": str(dep.get("reason") or "")[:300], "via": []}
        for v in (dep.get("via") or [])[:6]:
            if not isinstance(v, dict):
                continue
            row = {k: v.get(k) for k in ("path", "op", "field", "key", "names",
                                         "ids", "contains") if v.get(k) is not None}
            if row.get("path"):
                line = _line_for(row.get("path"))
                if line is not None:
                    row["flow_line"] = line
            out["via"].append(row)
        return out

    out = []
    for a in assumptions[:40]:
        if not isinstance(a, dict):
            out.append(a)
            continue
        item = dict(a)
        class_kind = str(item.get("kind") or default_kind)
        item["kind"] = class_kind
        kind = str(item.get("type") or item.get("code") or "assumption")
        key = str(item.get("key") or "")
        cid = item.get("card_id")
        try:
            cid = int(cid) if cid is not None else None
        except (TypeError, ValueError):
            cid = None
        if cid is None and key.startswith("opponent_deck:"):
            try:
                cid = int(key.split(":", 1)[1])
            except (TypeError, ValueError):
                cid = None
        name = item.get("card_name") or item.get("card")
        if not name and cid is not None and card_lookup is not None:
            try:
                name = card_lookup(cid) or name
            except Exception:
                pass
        path = item.get("path") or None
        step_no = item.get("step") if isinstance(item.get("step"), int) else None
        step = None
        if path and path in by_path:
            step_no, step = by_path[path]
        elif step_no is not None and step_no in by_step:
            path, step = by_step[step_no]
        if step is None and kind == "hidden_card_assumed":
            found = _find_announce_step(flow, cid, name)
            if found:
                path, step_no, step = found
        if step is not None:
            if kind == "unknown_condition":
                related = _assumption_related_names(item, step, flow, key)
                if related:
                    name = related[0]
                    if len(related) > 1:
                        item["related_cards"] = related
            if not name and not (class_kind != "optimistic" and kind == "drawn_card_identity"):
                if isinstance(step.get("card"), str) and step.get("card"):
                    name = step.get("card")
                elif step.get("card_id") is not None:
                    try:
                        step_cid = int(step.get("card_id"))
                    except (TypeError, ValueError):
                        step_cid = None
                    if step_cid is not None:
                        cid = cid if cid is not None else step_cid
                        if card_lookup is not None:
                            try:
                                name = card_lookup(step_cid) or name
                            except Exception:
                                pass
        if name:
            item["card_name"] = str(name)
        if cid is not None:
            item["card_id"] = cid
        if step is not None:
            item["flow_op"] = step.get("op")
            item["flow_path"] = path
            if step_no is not None:
                item["step"] = step_no
            if path:
                item["path"] = path
            line = _line_for(path)
            if line is not None:
                item["flow_line"] = line
        dep = _dependency_for_display(item)
        if dep is not None:
            item["dependency"] = dep
        item[desc_field] = assumption_description(item, name, step)
        out.append(item)
    return out


def enrich_assumptions(assumptions, flow=None, text=None, card_lookup=None):
    """Enrich assumptions[] (optimistic only; legacy entries default optimistic)."""
    return _enrich_issue_list(assumptions, flow, text, card_lookup,
                              default_kind="optimistic", desc_field="assumption")


def enrich_notes(notes, flow=None, text=None, card_lookup=None):
    """Enrich dryrun notes[] (deterministic engine facts / informational unknowns)."""
    return _enrich_issue_list(notes, flow, text, card_lookup,
                              default_kind="informational", desc_field="note")


def enrich_dryrun_assumptions(result, flow=None, text=None, card_lookup=None):
    """Enrich assumptions[] and notes[] (top level and baseline) in place."""
    if not isinstance(result, dict):
        return result
    try:
        base = result.get("baseline") if isinstance(result.get("baseline"), dict) else None
        for holder in (result, base):
            if not isinstance(holder, dict):
                continue
            raw = holder.get("assumptions")
            if isinstance(raw, list) and raw:
                holder["assumptions"] = enrich_assumptions(raw, flow, text, card_lookup)
            rawn = holder.get("notes")
            if isinstance(rawn, list) and rawn:
                holder["notes"] = enrich_notes(rawn, flow, text, card_lookup)
    except Exception:
        pass
    return result


def _assert_public(a):
    """Compact assert checkpoint for events/LLM/simulation metadata."""
    if not isinstance(a, dict):
        return {"outcome": "fail", "message": str(a)[:300]}
    out = {k: a.get(k) for k in ("step", "path", "op", "id", "label", "outcome", "message")
           if a.get(k) is not None}
    if isinstance(out.get("message"), str):
        out["message"] = out["message"][:400]
    checks = []
    for c in (a.get("checks") or [])[:8]:
        if isinstance(c, dict):
            checks.append({k: c.get(k) for k in ("index", "kind", "description", "outcome",
                                                "expected", "actual") if c.get(k) is not None})
    if checks:
        out["checks"] = checks
        failed = [c for c in checks if c.get("outcome") == "fail"]
        unknown = [c for c in checks if c.get("outcome") == "unknown"]
        if failed:
            out["failed"] = failed[:4]
        if unknown:
            out["unknown"] = unknown[:4]
    return out


def simulation_meta(dr, stage="dryrun"):
    """Truthful simulation level attached to compile/validate/dryrun results.

    level=core      real OCGCORE ran on the current duel snapshot (card effects
                    are simulated; card_effects_verified is true only when the
                    whole flow completed).
    level=degraded  the engine was configured but unavailable/failed; only the
                    static layer ran and card effects were NOT verified.
    level=static    no engine run was attempted (or core dryrun disabled).
    """
    out = {"stage": stage, "level": "static", "card_effects": False,
           "card_effects_verified": False, "engine": None,
           "snapshot": None, "degraded": None, "ok": None, "status": None,
           "engine_ok": None, "all_steps_executed": None,
           "optimistic_unknown": False, "optimistic_mode": False,
           "assumptions": [], "notes": [],
           "asserts": [], "assert_failed": False,
           "resolution": None, "pending_resolution": False,
           "continuation_required": False,
           "note": ("static_only：仅静态结构校验，未运行 OCGCORE；"
                    "卡牌效果与结算未验证（需 flow_dryrun/真实引擎快照推演）。")}
    if not isinstance(dr, dict):
        return out
    deg = dr.get("degraded")
    if dr.get("available"):
        success = flow_success(dr)
        res = dr.get("result") if isinstance(dr.get("result"), dict) else {}
        baseline = res.get("baseline") if isinstance(res.get("baseline"), dict) else {}
        steps = baseline.get("steps") or []
        all_done = bool(steps) and all(
            isinstance(s, dict) and s.get("outcome") in ("executed", "skipped")
            for s in steps)
        out.update({
            "level": "core", "card_effects": True,
            "card_effects_verified": bool(success),
            "engine": "ocgcore", "snapshot": dr.get("snapshot"),
            "degraded": None, "ok": bool(success),
            "engine_ok": bool(dr.get("ok")),
            "all_steps_executed": bool(all_done) if steps else None,
            "status": baseline.get("status") or dr.get("status"),
            "note": ("core_engine：从当前对局快照恢复真实 OCGCORE，按 flow 逐步执行，"
                     "卡牌效果与结算由引擎真实计算；对手响应/位置等假设见 warnings。"),
        })
        _res_r = resolution_of(res) or resolution_of(dr)
        _pending = bool(_res_r and _res_r.get("pending"))
        _legal_cut = bool(_res_r and _res_r.get("continuation_required"))
        out["resolution"] = _res_r
        out["pending_resolution"] = _pending
        out["continuation_required"] = _legal_cut
        if _pending:
            # The flow may be a legal unknown cut, but the card's resolution is
            # not fully settled yet: never claim card effects were fully verified.
            out["card_effects_verified"] = False
            out["ok"] = bool(success) and _legal_cut
        res = dr.get("result") if isinstance(dr.get("result"), dict) else {}
        base = res.get("baseline") if isinstance(res.get("baseline"), dict) else {}
        assumptions = list(res.get("assumptions") or base.get("assumptions") or [])[:20]
        notes = list(res.get("notes") or base.get("notes") or [])[:20]
        # 2026-12-31: optimistic_unknown=true now means "this result really
        # assumed something".  optimistic_mode only echoes that the dryrun mode
        # was enabled (a deterministic draw-only run has mode=true, no assumptions).
        mode = bool(res.get("optimistic_mode") or base.get("optimistic_mode")
                    or res.get("optimistic_unknown") or base.get("optimistic_unknown"))
        opt = bool(assumptions)
        out["optimistic_unknown"] = opt
        out["optimistic_mode"] = mode
        out["assumptions"] = assumptions
        out["notes"] = notes
        # 2026-12-31 assert: evaluated checkpoints (pass / fail / optimistic).
        _asserts = list(base.get("asserts") or res.get("asserts") or [])[:20]
        out["asserts"] = [_assert_public(a) for a in _asserts]
        out["assert_failed"] = any(isinstance(a, dict) and a.get("outcome") == "fail"
                                   for a in _asserts)
        if opt:
            out["note"] += (" 本次含 %d 条乐观假设（非确定），assumptions 列出所假设内容；"
                            "不是确定性结论；确定性事实/未被依赖的未知信息另见 notes。" % len(assumptions))
        elif mode:
            out["note"] += (" 乐观未知信息模式已开启；本次未记录乐观假设"
                            "（确定性结果与未被后续 flow 依赖的未知信息另见 notes，"
                            "不计入 assumptions）。")
        if _pending:
            if _legal_cut:
                _ua = [a for a in (_res_r.get("unknown_actions") or []) if isinstance(a, dict)]
                _atx = "、".join(("第 %s 个行动(%s)" % (a.get("ordinal"), a.get("action_op") or "?"))
                                for a in _ua[:4])
                out["note"] += (" 行动结算中已引入未知信息（%s），flow 在该实际操作完成后"
                                "合法截断（引入未知的行动：%s）；运行期未知变已知后必须继续结算/续写 flow"
                                "（continuation_required）。"
                                % (",".join(str(x) for x in (_res_r.get("unknown_types") or []))
                                   or "unknown", _atx or "见 resolution.unknown_actions"))
            else:
                _inc = [a for a in (_res_r.get("incomplete_actions") or []) if isinstance(a, dict)]
                _first = _inc[0] if _inc else {}
                _idx = _first.get("ordinal") or _res_r.get("action_index")
                _op = _first.get("action_op") or _res_r.get("action_op") or "?"
                _pr = _first.get("prompt") or _res_r.get("prompt") or "?"
                if _idx:
                    out["note"] += (" 第 %s 个行动(%s)未结算完成：真实引擎停在 %s 结算提示且没有引入未知信息，"
                                    "compile 判为 resolution_incomplete（错误）；共 %d 个行动未结算完成。"
                                    % (_idx, _op, _pr, max(1, len(_inc))))
                else:
                    out["note"] += (" 效果尚未结算完成：真实引擎停在 %s 结算提示且没有引入未知信息，"
                                    "compile 判为 resolution_incomplete（错误）。"
                                    % (_pr))
    elif deg and deg != "disabled":
        out.update({"level": "degraded", "degraded": str(deg)[:140],
                    "note": ("engine_unavailable：真实引擎推演不可用，本结果未验证卡牌效果"
                             "（仅有静态检查）。")})
    elif deg == "disabled":
        out["note"] = "static_only：core dryrun 未配置，未运行 OCGCORE；卡牌效果未验证。"
    return out


def fetch_snapshot(settings, room, name, timeout=None):
    """GET the pending-decision snapshot from srvpro2.  Raises DryrunUnavailable."""
    base = str(getattr(settings, "core_snapshot_url", "") or "").rstrip("/")
    if not base:
        raise DryrunUnavailable("snapshot_url_unset")
    qs = urllib.parse.urlencode({"room": str(room), "name": str(name)})
    req = urllib.request.Request(base + "/core-dryrun/snapshot?" + qs, method="GET")
    tok = _token(settings)
    if tok:
        req.add_header("X-Core-Dryrun-Token", tok)
    to = getattr(settings, "core_snapshot_timeout_seconds", 3.0) if timeout is None else timeout
    t0 = time.time()
    try:
        obj = _request(req, to)
    except urllib.error.HTTPError as exc:
        code = _http_error_code(exc)
        # Record-room solitaire/staging sessions live outside RoomManager, so
        # /snapshot answers room_not_found (its prod token may also be rejected
        # by the staging server as 401/403).  When the opt-in record-room
        # fallback is configured, use the record-room pending snapshot instead.
        if bool(getattr(settings, "core_dryrun_record_room_fallback", False)) and (
                code == "room_not_found" or exc.code in (401, 403)):
            return _fetch_snapshot_record_room(settings, room, timeout=to)
        raise DryrunUnavailable("snapshot_http_%s%s" % (exc.code, (":" + code) if code else ""))
    except Exception as exc:
        raise DryrunUnavailable("snapshot_%s" % type(exc).__name__)
    if not isinstance(obj, dict) or not obj.get("snapshot_b64") or not obj.get("pending_message_b64"):
        raise DryrunUnavailable("snapshot_bad_payload")
    if obj.get("seat") not in (0, 1):
        raise DryrunUnavailable("snapshot_bad_seat")
    obj["_snapshot_ms"] = int((time.time() - t0) * 1000)
    obj["_source"] = "srvpro2_pending_snapshot"
    return obj


def _record_room_token(settings):
    """Staging record-room token (falls back to the normal core-dryrun token)."""
    p = getattr(settings, "core_dryrun_record_room_token_file", "") or ""
    if p:
        try:
            with open(p, "r", encoding="utf-8") as f:
                t = f.read().strip()
            if t:
                return t
        except OSError:
            pass
    return (getattr(settings, "core_dryrun_record_room_token", "") or _token(settings))


def _fetch_snapshot_record_room(settings, room, timeout=None):
    """Practice-only fallback snapshot for record-rooms (solitaire/bench rooms).

    The normal /core-dryrun/snapshot only knows RoomManager rooms (=/=> 404
    room_not_found on bench record-rooms).  GET /core-dryrun/record-room?
    room=..&pending=1 exposes the same snapshot_b64 + pending_message_b64 for
    the agent seat.  Gated by YGO_CORE_DRYRUN_RECORD_ROOM_FALLBACK (default OFF),
    so production behaviour is unchanged.
    """
    base = (str(getattr(settings, "core_dryrun_record_room_url", "") or "").rstrip("/")
            or str(getattr(settings, "core_snapshot_url", "") or "").rstrip("/"))
    qs = urllib.parse.urlencode({"room": str(room), "pending": "1"})
    req = urllib.request.Request(base + "/core-dryrun/record-room?" + qs, method="GET")
    tok = _record_room_token(settings)
    if tok:
        req.add_header("X-Core-Dryrun-Token", tok)
    to = getattr(settings, "core_snapshot_timeout_seconds", 3.0) if timeout is None else timeout
    t0 = time.time()
    try:
        obj = _request(req, to)
    except urllib.error.HTTPError as exc:
        code = _http_error_code(exc)
        raise DryrunUnavailable("record_room_http_%s%s" % (exc.code, (":" + code) if code else ""))
    except Exception as exc:
        raise DryrunUnavailable("record_room_%s" % type(exc).__name__)
    pend = obj.get("pending") if isinstance(obj, dict) else None
    pend = pend if isinstance(pend, dict) else {}
    if not pend.get("snapshot_b64") or not pend.get("pending_message_b64"):
        raise DryrunUnavailable("record_room_no_pending_snapshot")
    try:
        seat = int(obj.get("agent_seat") if obj.get("agent_seat") is not None
                   else pend.get("actor_seat"))
    except Exception:
        seat = pend.get("actor_seat")
    if seat not in (0, 1):
        raise DryrunUnavailable("record_room_bad_seat")
    return {"seat": seat, "phase": obj.get("phase"), "turn_player": obj.get("turn_player"),
            "turn": obj.get("turn"), "snapshot_b64": pend.get("snapshot_b64"),
            "pending_message_b64": pend.get("pending_message_b64"),
            "prompt": pend.get("prompt"),
            "_snapshot_ms": int((time.time() - t0) * 1000),
            "_source": "srvpro2_record_room_pending_snapshot"}


def build_context(snap, disruptions=None):
    ctx = {
        "view_player": snap.get("seat"),
        "phase": phase_name(snap.get("phase")),
        "turn_player": snap.get("turn_player"),
        "turn": snap.get("turn"),
    }
    if isinstance(disruptions, dict) and disruptions:
        ctx["disruptions"] = disruptions
    return ctx


def dryrun_flow(settings, snap, flow, hypotheses=None, disruptions=None, timeout=None,
                flow_text=None, default_overrides=None, track_defaults=False,
                recent_decisions=None, runtime_options=None, optimistic_unknown=None):
    """POST /dryrun.  Raises DryrunUnavailable on transport/timeout.

    flow_text is the raw JSON source the flow was parsed from (when known); it
    lets optimistic assumptions carry their 1-based source line alongside the
    sidecar's step/path, and is only used locally for that enrichment.

    2026-12-31 default decision chain: default_overrides is an ordered list of
    {occurrence, prompt, source, choice, script, confidence} entries applied to
    the flow-internal defaults the sidecar would otherwise answer mechanically
    (select_place / own select_chain windows).  track_defaults makes the
    sidecar report every such default point (default_events) so compile can
    resolve it with the same experience chain as runtime.  recent_decisions
    seeds the script context with the live session's recent decisions so the
    compile-time candidate evaluation sees the same state as runtime.
    """
    base = str(getattr(settings, "core_dryrun_url", "") or "").rstrip("/")
    if not base:
        raise DryrunUnavailable("dryrun_url_unset")
    # 2027-01-02 effect=N (card-text effect ordinal): the sidecar has no card
    # contracts.  Decorate a transport COPY with the resolved contract desc /
    # trigger flag / all effect descs so TS dryrun filters select_chain offers
    # and answers yn windows exactly like the Python runtime.  The canonical
    # flow document (and sha256) is never modified.
    try:
        from . import flow_effect
        _decorated = copy.deepcopy(flow)
        flow_effect.decorate_flow(_decorated)
        flow = _decorated
    except Exception:
        pass
    body = {
        "schema": "ygo-dryrun-request/1",
        "snapshot_b64": snap.get("snapshot_b64"),
        "pending_message_b64": snap.get("pending_message_b64"),
        "flow": flow,
        "duel_context": build_context(snap, disruptions),
    }
    if hypotheses:
        body["hypotheses"] = hypotheses
    _opts = {}
    if bool(getattr(settings, "core_dryrun_static_confidence", False)):
        _opts["static_confidence"] = True
    # 2026-12-31: unknown-information optimism is the agent dryrun default.
    # It is labelled in the result (optimistic_unknown/assumptions), never
    # presented as a deterministic proof.
    # 2027-01-01 spsummon macro: engine-guided expansion runs each
    # candidate in CONSERVATIVE mode (optimistic_unknown=False) so a macro can
    # never be accepted on an optimistic assumption.  None keeps the setting.
    _opt_mode = (bool(getattr(settings, "core_dryrun_optimistic_unknown", True))
                 if optimistic_unknown is None else bool(optimistic_unknown))
    if _opt_mode:
        _opts["optimistic_unknown"] = True
    if default_overrides is not None:
        _opts["default_overrides"] = [dict(x) for x in default_overrides
                                      if isinstance(x, dict)]
    if track_defaults:
        _opts["track_defaults"] = True
    if recent_decisions:
        _opts["recent_decisions"] = [dict(x) for x in recent_decisions
                                     if isinstance(x, dict)][-8:]
    # 2027-01-01 compile/runtime parity (R4-2): runtime-effective phase/
    # response plans and the live observation's chain_owners capability.  The
    # sidecar applies them at own select_chain windows after the flow's own
    # plans and before the experience/mechanical defaults, exactly like the
    # live integrating host.
    if isinstance(runtime_options, dict):
        for _k, _v in runtime_options.items():
            if _v is not None:
                _opts[str(_k)] = _v
    if _opts:
        body["options"] = _opts
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(base + "/dryrun", data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    tok = _token(settings)
    if tok:
        req.add_header("X-Core-Dryrun-Token", tok)
    to = getattr(settings, "core_dryrun_timeout_seconds", 5.0) if timeout is None else timeout
    try:
        obj = _request(req, to)
    except urllib.error.HTTPError as exc:
        code = _http_error_code(exc)
        raise DryrunUnavailable("dryrun_http_%s%s" % (exc.code, (":" + code) if code else ""))
    except Exception as exc:
        # 0.7.48 m32: transient transport errors (observed dryrun_URLError) get ONE retry.
        if type(exc).__name__ == "URLError":
            time.sleep(0.15)
            try:
                obj = _request(req, to)
            except Exception as exc2:
                raise DryrunUnavailable("dryrun_%s" % type(exc2).__name__)
        else:
            raise DryrunUnavailable("dryrun_%s" % type(exc).__name__)
    if not isinstance(obj, dict) or "ok" not in obj:
        raise DryrunUnavailable("dryrun_bad_payload")
    return enrich_dryrun_assumptions(obj, flow=flow, text=flow_text,
                                     card_lookup=_card_name_lookup(settings))


def _dryrun_result_ok(result):
    """Whole-flow compile verdict for a raw dryrun result (default trials).

    A trial override passes only when the sidecar reports the flow completed
    (or ended the duel / handed over to the opponent after all steps), the top
    level has no errors, and no action is left unresolved without unknown info.
    """
    if not isinstance(result, dict):
        return False
    if not (result.get("ok") or flow_success({"available": True, "result": result,
                                               "ok": bool(result.get("ok"))})):
        return False
    if result.get("errors"):
        return False
    try:
        if resolution_errors(result):
            return False
    except Exception:
        pass
    return True


def check_flow(settings, se, flow, hypotheses=None, disruptions=None, flow_text=None,
               default_candidates=None, recent_decisions=None,
               max_default_events=None, max_default_attempts=None,
               default_budget_seconds=None, runtime_options=None, snap=None,
               optimistic_unknown=None):
    """One L2 dry-run attempt for a candidate flow.

    Returns a dict and never raises:
      attempted, available, ok, errors, warnings, degraded, result,
      latency_ms, snapshot_ms, default_chain

    2026-12-31 default decision chain: when default_candidates(event) is
    supplied (and flow_exp_default_enabled), every flow-internal mechanical
    default in the run is resolved with the SAME chain as runtime.  Candidates
    are tried in descending confidence order by substituting the choice into
    the real dryrun at that default occurrence, with all earlier resolved
    defaults as the prefix; the first candidate whose whole flow compiles
    takes over, otherwise the mechanical default is frozen for that occurrence.
    One snapshot is fetched for the whole loop; the loop is bounded by
    max_default_events / max_default_attempts / default_budget_seconds.
    """
    out = {"attempted": False, "available": False, "ok": False,
           "errors": [], "warnings": [], "degraded": None,
           "result": None, "latency_ms": None, "snapshot_ms": None,
           "snapshot": None, "status": None, "default_chain": None}
    # 2027-01-01: expose the runtime plan context the dryrun was compiled
    # against (observability/evidence: which response/phase plan answered
    # own select_chain windows, whether deck auto.select_chain was injected).
    try:
        _ro = runtime_options if isinstance(runtime_options, dict) else {}
        _rp = _ro.get("session_response_plan") if isinstance(_ro.get("session_response_plan"), dict) else None
        _pp = _ro.get("session_phase_plan") if isinstance(_ro.get("session_phase_plan"), dict) else None
        out["runtime_context"] = {
            "response_plan_source": _ro.get("session_response_source"),
            "response_plan_mode": (_rp or {}).get("mode"),
            "response_plan_windows": [str(w.get("id")) for w in ((_rp or {}).get("windows") or [])[:16]
                                      if isinstance(w, dict)],
            "phase_plan_source": _ro.get("session_phase_source"),
            "phase_plan_mode": (_pp or {}).get("mode"),
            "obs_chain_owners": bool(_ro.get("obs_chain_owners")),
            "flow_auto_select_chain_injected": [str(x) for x in
                (_ro.get("flow_auto_select_chain_injected") or [])],
        }
    except Exception:
        out["runtime_context"] = {}
    if not configured(settings):
        out["degraded"] = "disabled"
        return out
    room = str(se.get("room") or "")
    name = str(se.get("name") or "").strip()
    if not room or not name:
        out["degraded"] = "no_room_or_name"
        return out
    out["attempted"] = True
    if isinstance(snap, dict) and snap.get("snapshot_b64"):
        # 2027-01-01 spsummon macro: reuse ONE caller-supplied snapshot
        # for every candidate attempt (no refetch, no state drift).
        out["snapshot_reused"] = True
    else:
        try:
            snap = fetch_snapshot(settings, room, name)
        except DryrunUnavailable as exc:
            out["degraded"] = str(exc)[:140]
            return out
    out["snapshot_ms"] = snap.get("_snapshot_ms")
    out["snapshot"] = snapshot_meta(snap)
    if disruptions is None:
        disruptions = se.get("disruptions")
    _dis = disruptions if isinstance(disruptions, dict) else None
    chain_on = bool(default_candidates is not None
                    and bool(getattr(settings, "flow_exp_default_enabled", True)))
    if recent_decisions is None:
        recent_decisions = (se.get("recent_decisions") if isinstance(se, dict) else None)
    _recent = [dict(x) for x in (recent_decisions or []) if isinstance(x, dict)][-8:]
    _t0 = time.perf_counter()
    try:
        _max_events = int(max_default_events if max_default_events is not None
                          else getattr(settings, "flow_exp_default_max_events", 4))
        _max_attempts = int(max_default_attempts if max_default_attempts is not None
                            else getattr(settings, "flow_exp_default_max_attempts", 6))
        _budget = float(default_budget_seconds if default_budget_seconds is not None
                        else getattr(settings, "flow_exp_default_budget_seconds", 8.0))
        _cap = max(1, min(8, int(getattr(settings, "flow_exp_default_max_candidates", 3) or 3)))
    except Exception:
        _max_events, _max_attempts, _budget, _cap = 4, 6, 8.0, 3

    def _run(overrides, track):
        return dryrun_flow(settings, snap, flow, hypotheses=hypotheses,
                           disruptions=_dis, flow_text=flow_text,
                           default_overrides=(overrides if chain_on else None),
                           track_defaults=track, recent_decisions=_recent,
                           runtime_options=runtime_options,
                           optimistic_unknown=optimistic_unknown)

    try:
        result = _run([], chain_on)
    except DryrunUnavailable as exc:
        out["degraded"] = str(exc)[:140]
        return out
    overrides = []
    resolved = []
    attempts = 0
    events_seen = 0
    exhausted = False
    degraded = None
    last_run_ov = 0
    if chain_on:
        while True:
            events = (result.get("baseline") or {}).get("default_events") or []
            if not isinstance(events, list):
                events = []
            events_seen = max(events_seen, len(events))
            idx = len(overrides)
            if idx >= len(events):
                break
            if (len(resolved) >= _max_events or attempts >= _max_attempts
                    or (time.perf_counter() - _t0) >= _budget):
                exhausted = True
                break
            ev = events[idx] if isinstance(events[idx], dict) else {}
            prompt = str(ev.get("prompt") or "")
            mech = [str(x) for x in (ev.get("mechanical_choice") or [])]
            base_ok = _dryrun_result_ok(result)
            cands = []
            try:
                cands = [c for c in (default_candidates(ev) or []) if isinstance(c, dict)]
            except Exception:
                cands = []
            chosen = None
            trial = None
            r2 = None
            tried_here = 0
            for c in cands[:_cap]:
                choice = [str(x) for x in (c.get("choice") or []) if x is not None]
                if not choice:
                    continue
                if base_ok and choice == mech:
                    chosen = {"source": "exp_default", "choice": choice,
                              "script": c.get("script"), "confidence": c.get("confidence"),
                              "matched_pattern": c.get("matched_pattern"),
                              "verified_by": "mechanical_equivalence"}
                    break
                if attempts >= _max_attempts or (time.perf_counter() - _t0) >= _budget:
                    exhausted = True
                    break
                attempts += 1
                tried_here += 1
                trial = list(overrides) + [{"occurrence": idx, "prompt": prompt,
                                            "source": "exp_default", "choice": choice,
                                            "script": c.get("script"),
                                            "confidence": c.get("confidence")}]
                try:
                    r2 = _run(trial, True)
                except DryrunUnavailable as exc:
                    degraded = str(exc)[:120]
                    r2 = None
                if r2 is not None and _dryrun_result_ok(r2):
                    chosen = {"source": "exp_default", "choice": choice,
                              "script": c.get("script"), "confidence": c.get("confidence"),
                              "matched_pattern": c.get("matched_pattern"),
                              "verified_by": "engine_dryrun"}
                    result = r2
                    overrides = trial
                    last_run_ov = len(overrides)
                    break
                if degraded:
                    break
            if chosen is None:
                entry = {"occurrence": idx, "prompt": prompt, "source": "mechanic",
                         "choice": mech}
                overrides = list(overrides) + [entry]
                resolved.append({"occurrence": idx, "prompt": prompt,
                                 "source": "mechanic", "choice": mech,
                                 "tried": tried_here})
                if degraded:
                    break
                continue
            if chosen.get("verified_by") == "engine_dryrun":
                pass  # overrides/result already updated by the winning trial
            else:
                overrides = list(overrides) + [{"occurrence": idx, "prompt": prompt,
                                               "source": "exp_default",
                                               "choice": chosen.get("choice"),
                                               "script": chosen.get("script"),
                                               "confidence": chosen.get("confidence")}]
            resolved.append({"occurrence": idx, "prompt": prompt,
                             "source": "exp_default",
                             "choice": chosen.get("choice"),
                             "script": chosen.get("script"),
                             "confidence": chosen.get("confidence"),
                             "matched_pattern": chosen.get("matched_pattern"),
                             "verified_by": chosen.get("verified_by"),
                             "tried": tried_here})
            if degraded:
                break
        # final run so the returned result/trace reflects every resolved
        # override (equivalence/mechanic entries never change behaviour).
        if (not degraded) and len(overrides) != last_run_ov \
                and any(isinstance(o, dict) and o.get("source") == "exp_default"
                        for o in overrides) \
                and (time.perf_counter() - _t0) < _budget:
            attempts += 1
            try:
                r3 = _run(overrides, True)
                if _dryrun_result_ok(r3) or _dryrun_result_ok(result):
                    result = r3
                    last_run_ov = len(overrides)
            except DryrunUnavailable as exc:
                degraded = str(exc)[:120]
        out["default_chain"] = {
            "enabled": True, "attempts": attempts, "overrides": resolved,
            "events_seen": events_seen, "budget_exhausted": bool(exhausted),
            "cap_reached": bool(exhausted),
            "elapsed_ms": int((time.perf_counter() - _t0) * 1000),
            "max_candidates": _cap, "max_events": _max_events,
            "max_attempts": _max_attempts, "degraded": degraded,
            "snapshot_reused": True}
    else:
        out["default_chain"] = {"enabled": False, "attempts": 0, "overrides": [],
                                "events_seen": 0, "budget_exhausted": False,
                                "elapsed_ms": int((time.perf_counter() - _t0) * 1000),
                                "max_candidates": _cap, "max_events": _max_events,
                                "max_attempts": _max_attempts, "degraded": None}
    out["available"] = True
    out["result"] = result
    out["ok"] = bool(result.get("ok"))
    out["errors"] = result.get("errors") or []
    out["warnings"] = result.get("warnings") or []
    out["latency_ms"] = result.get("latency_ms")
    try:
        out["status"] = ((result.get("baseline") or {}).get("status"))
    except Exception:
        out["status"] = None
    # 2026-12-31 minimal-flow rule: an activate must reach resolution
    # completion, or legally stop after unknown info (drawn identity / opponent
    # hidden choice) was actually introduced.  A pending resolution with no
    # unknown is a definite error, not a successful flow.
    try:
        _res = resolution_of(result)
        out["resolution"] = _res
        _perrs = resolution_errors(result)
        if _perrs:
            if flow_text:
                _perrs = flow_locate.annotate_errors(_perrs, flow_text, doc=flow)
            out["errors"] = list(out.get("errors") or []) + _perrs
            out["ok"] = False
    except Exception:
        pass
    # 2027-01-01: additive card-contract attribution for prompt_mismatch-class
    # errors (which card's unresolved settlement is asking the current prompt).
    # Advisory text only: never changes ok/errors codes/accept-reject logic.
    # Attribution is an optional host-side extension: the public contract loader
    # has no renderer/attribution helpers, so a host that supplies them gets
    # the additive text and everyone else simply omits it.
    try:
        from . import card_contracts as _card_contracts
    except ImportError:
        _card_contracts = None
    _attr_fn = getattr(_card_contracts, "attribution_for_errors", None)
    if callable(_attr_fn):
        try:
            _attr = _attr_fn(
                out.get("errors") or [],
                trace=((result.get("baseline") or {}).get("trace") if isinstance(result, dict) else None),
                flow=flow)
            if _attr:
                out["card_attribution"] = _attr
        except Exception:
            pass
    # 2027-01-02 r19 sky-12 v2: a failed whole-flow verdict must never be
    # returned as ok=false with errors=[].  When the engine itself reported no
    # error, synthesize an actionable diagnostic naming the unexecuted/failed
    # steps of the executed path (1-based step/path, later line-annotated).
    # Untaken if/else branch steps are outcome=skipped in the fork dryrun.
    try:
        if not flow_success(out) and not out.get("errors"):
            _ve = verdict_errors(out)
            if _ve:
                out["verdict_errors"] = _ve
                out["errors"] = list(_ve)
    except Exception:
        pass
    return out


class DefaultTrial:
    """One-snapshot compile trial for the runtime default decision chain.

    2026-12-31: the runtime default resolver substitutes an experience
    candidate choice at the CURRENT prompt (the first flow-internal default
    occurrence of the remaining flow) and asks the same OCGCORE dryrun that
    compile/dryrun uses whether the remaining flow still compiles.  The
    snapshot is fetched at most once; every candidate reuses it.  When the
    engine/snapshot is unavailable every trial reports available=False, so the
    caller keeps the mechanical default (no unverified takeover).
    """

    def __init__(self, settings, se, flow, prompt, recent_decisions=None, timeout=None,
                 runtime_options=None):
        self.s = settings
        self.se = se if isinstance(se, dict) else {}
        self.flow = flow
        self.prompt = str(prompt or "")
        self.recent = [dict(x) for x in (recent_decisions or []) if isinstance(x, dict)][-8:]
        self.runtime_options = runtime_options if isinstance(runtime_options, dict) else None
        self.timeout = timeout
        self._snap = None
        self._degraded = None
        self._prepared = False
        self._t0 = time.perf_counter()
        try:
            self._budget = float(getattr(settings, "flow_exp_default_budget_seconds", 8.0) or 8.0)
        except Exception:
            self._budget = 8.0

    def prepare(self):
        if self._prepared:
            return bool(self._snap)
        self._prepared = True
        if not isinstance(self.flow, dict) or not self.flow.get("steps"):
            self._degraded = "no_remaining_flow"
            return False
        if not configured(self.s):
            self._degraded = "disabled"
            return False
        room = str(self.se.get("room") or "")
        name = str(self.se.get("name") or "").strip()
        if not room or not name:
            self._degraded = "no_room_or_name"
            return False
        try:
            self._snap = fetch_snapshot(self.s, room, name)
            return True
        except DryrunUnavailable as exc:
            self._degraded = str(exc)[:120]
            self._snap = None
            return False
        except Exception as exc:
            self._degraded = type(exc).__name__
            self._snap = None
            return False

    def available(self):
        return self.prepare()

    def try_choice(self, choice):
        """Return {ok, available, engine_ok, status, latency_ms, degraded}."""
        if not self.prepare():
            return {"ok": False, "available": False, "degraded": self._degraded}
        remaining = self._budget - (time.perf_counter() - self._t0)
        if remaining <= 0.05:
            return {"ok": False, "available": True, "degraded": "budget_exhausted"}
        try:
            base_to = float(getattr(self.s, "core_dryrun_timeout_seconds", 5.0) or 5.0)
            to = max(0.5, min(base_to if self.timeout is None else float(self.timeout), remaining))
        except Exception:
            to = 5.0
        overrides = [{"occurrence": 0, "prompt": self.prompt, "source": "exp_default",
                      "choice": [str(x) for x in (choice or [])]}]
        dis = self.se.get("disruptions")
        try:
            res = dryrun_flow(self.s, self._snap, self.flow, default_overrides=overrides,
                              track_defaults=True, recent_decisions=self.recent,
                              disruptions=(dis if isinstance(dis, dict) else None),
                              timeout=to, runtime_options=self.runtime_options)
        except DryrunUnavailable as exc:
            self._degraded = str(exc)[:120]
            return {"ok": False, "available": False, "degraded": self._degraded}
        except Exception as exc:
            self._degraded = type(exc).__name__
            return {"ok": False, "available": False, "degraded": self._degraded}
        ok = _dryrun_result_ok(res)
        try:
            status = ((res.get("baseline") or {}).get("status"))
        except Exception:
            status = None
        return {"ok": bool(ok), "available": True, "engine_ok": bool(res.get("ok")),
                "status": status, "latency_ms": res.get("latency_ms")}


def public_issue(it, limit=300):
    if not isinstance(it, dict):
        return {"code": "issue", "message": str(it)[:limit]}
    out = {"code": str(it.get("code") or it.get("reason") or "issue")[:80],
           "message": str(it.get("message") or "")[:limit]}
    # 2027-01-01 runtime/推演 error line precision: keep the source location
    # (line/column/snippet/reason) when an issue was already annotated by
    # flow_compile/flow_locate, so compact()/dryrun summaries do not silently
    # drop the line back to just step/path.
    if it.get("line") is not None:
        out["line"] = it.get("line")
    if it.get("column") is not None:
        out["column"] = it.get("column")
    if it.get("snippet"):
        out["snippet"] = str(it.get("snippet"))[:limit]
    if it.get("reason"):
        out["reason"] = str(it.get("reason"))[:limit]
    if it.get("step") is not None:
        out["step"] = it.get("step")
    if it.get("path"):
        out["path"] = it.get("path")
    if it.get("prompt"):
        out["prompt"] = it.get("prompt")
    if it.get("op"):
        out["op"] = it.get("op")
    for k in ("type", "card", "card_id", "card_name", "key", "choice", "condition",
              "assumption", "note", "flow_line", "flow_op", "flow_path", "related_cards",
              "kind", "player", "count", "label", "expected", "actual",
              "check_index", "description"):
        if it.get(k) is not None:
            out[k] = it.get(k)
    if isinstance(it.get("assert"), dict):
        out["assert"] = _assert_public(it.get("assert"))
    dep = it.get("dependency")
    if isinstance(dep, dict):
        out["dependency"] = {
            "depended": bool(dep.get("depended")), "forced": bool(dep.get("forced")),
            "reason": str(dep.get("reason") or "")[:200],
            "via": [{k: v.get(k) for k in ("path", "op", "field", "key", "names",
                                           "ids", "contains", "flow_line") if v.get(k) is not None}
                    for v in (dep.get("via") or [])[:4] if isinstance(v, dict)],
        }
    return out


def format_issue(it):
    if not isinstance(it, dict):
        return str(it)[:300]
    step = it.get("step")
    path = it.get("path")
    head = ("第 %s 步" % step) if step else "全局"
    p = (" (%s)" % path) if path else ""
    code = it.get("code") or it.get("reason") or "error"
    msg = str(it.get("message") or "")[:300]
    tail = ""
    if it.get("prompt") or it.get("op"):
        tail = " [prompt=%s op=%s]" % (it.get("prompt") or "?", it.get("op") or "?")
    return "%s%s [%s]: %s%s" % (head, p, code, msg, tail)


def format_issues(issues, limit=8):
    return [format_issue(it) for it in (issues or [])[:limit]]


def _trim_static_evidence(ev, max_windows=12):
    """m33: compact static window evidence for the LLM-facing result."""
    ev = ev if isinstance(ev, dict) else {}
    wins = []
    for w in (ev.get("windows") or [])[:max_windows]:
        if not isinstance(w, dict):
            continue
        wins.append({"window": w.get("window"), "side": w.get("side"),
                     "prompt": w.get("prompt"), "legal": w.get("legal"),
                     "forced": w.get("forced"), "reason": w.get("reason"),
                     "cards": [str(c)[:80] for c in (w.get("cards") or [])[:8]]})
    return {"windows": wins, "unknown_hand": ev.get("unknown_hand"),
            "static_reason": ev.get("static_reason"),
            "windows_total": len(ev.get("windows") or [])}


def _cards_brief(cards, limit=8):
    out = []
    for c in (cards or [])[:limit]:
        if isinstance(c, dict):
            out.append({k: c.get(k) for k in ("name", "id", "position") if c.get(k) is not None})
    return out


def _player_state_brief(p):
    if not isinstance(p, dict):
        return None
    out = {"lp": p.get("lp"), "deck_count": p.get("deck_count"),
           "hand_count": p.get("hand_count"),
           "hand": _cards_brief(p.get("hand")),
           "monster_zones": _cards_brief(p.get("monster_zones")),
           "spell_zones": _cards_brief(p.get("spell_zones")),
           "graveyard": _cards_brief(p.get("graveyard")),
           "extra_deck_count": len(p.get("extra_deck") or [])}
    for key in ("banished", "banish"):
        if p.get(key) is not None:
            out["banished"] = _cards_brief(p.get(key)) if isinstance(p.get(key), list) else p.get(key)
    return {k: v for k, v in out.items() if v is not None}


def compact(result):
    """Small, LLM-facing dry-run summary (no snapshot bytes / no full trace)."""
    if not isinstance(result, dict):
        return {"ok": False, "errors": [], "warnings": [], "degraded": "bad_result"}
    out = {"ok": bool(result.get("ok")),
           "errors": [public_issue(x) for x in (result.get("errors") or [])[:8]],
           "warnings": [public_issue(x) for x in (result.get("warnings") or [])[:8]]}
    _base0 = result.get("baseline") if isinstance(result.get("baseline"), dict) else {}
    _assum = result.get("assumptions") or _base0.get("assumptions") or []
    _notes = result.get("notes") or _base0.get("notes") or []
    _mode = bool(result.get("optimistic_mode") or _base0.get("optimistic_mode")
                  or result.get("optimistic_unknown") or _base0.get("optimistic_unknown"))
    if _mode:
        out["optimistic_mode"] = True
    if _assum:
        out["optimistic_unknown"] = True
        out["assumptions"] = [public_issue(x) for x in _assum[:20]]
    elif _mode:
        # mode enabled but nothing was actually assumed (e.g. deterministic draw)
        out["optimistic_unknown"] = False
        out["assumptions"] = []
    if _notes:
        out["notes"] = [public_issue(x) for x in _notes[:20]]
    _asserts = result.get("asserts") or _base0.get("asserts") or []
    if _asserts:
        out["asserts"] = [_assert_public(a) for a in _asserts[:20]]
        out["assert_failed"] = any(isinstance(a, dict) and a.get("outcome") == "fail"
                                   for a in _asserts)
    _res = resolution_of(result)
    if _res:
        out["resolution"] = _res
        if _res.get("pending"):
            out["pending_resolution"] = True
        if _res.get("continuation_required"):
            out["continuation_required"] = True
    if result.get("latency_ms") is not None:
        out["latency_ms"] = result.get("latency_ms")
    b = result.get("baseline") or {}
    out["baseline"] = {"status": b.get("status"),
                       "steps_executed": b.get("steps_executed"),
                       "auto_executed": b.get("auto_executed"),
                       "error_step": b.get("error_step"),
                       "error_code": b.get("error_code")}
    # m33: pass the engine's static-confidence fact through (only present when the
    # sidecar ran with options.static_confidence; absent otherwise).
    if "static_run" in b:
        out["baseline"]["static_run"] = b.get("static_run")
        out["static_run"] = b.get("static_run")
    if isinstance(b.get("static_evidence"), dict):
        out["baseline"]["static_evidence"] = _trim_static_evidence(b.get("static_evidence"))
        out["static_evidence"] = out["baseline"]["static_evidence"]
    # 0.7.48 M3: expose the post-line LP from the baseline summary (comparison[0])
    # so experience scripts can verify a lethal line with the real engine.
    try:
        _cmp = result.get("comparison") or []
        if _cmp and isinstance(_cmp[0], dict):
            out["baseline"]["you_lp"] = _cmp[0].get("you_lp")
            out["baseline"]["opponent_lp"] = _cmp[0].get("opponent_lp")
    except Exception:
        pass
    # v2: the post-simulation board (LP / deck / hand / field / GY) so the
    # spectator and the LLM can see what the real engine settlement produced.
    try:
        fo = b.get("final_obs")
        if isinstance(fo, dict):
            out["final_state"] = {
                "turn": fo.get("turn"), "phase": fo.get("phase"),
                "turn_player": fo.get("turn_player"),
                "you": _player_state_brief(fo.get("you")),
                "opponent": _player_state_brief(fo.get("opponent")),
                "chain_count": len(fo.get("chain") or []),
            }
            try:
                out["baseline"]["you_lp"] = (fo.get("you") or {}).get("lp")
                out["baseline"]["opponent_lp"] = (fo.get("opponent") or {}).get("lp")
            except Exception:
                pass
    except Exception:
        pass
    tr = []
    _noise = 0
    for e in (b.get("trace") or []):
        ev = e.get("event")
        # Keep every flow/engine-relevant event; cap only the repetitive chain
        # pass / mechanic-default noise so later steps still appear in the
        # compact trace seen by the LLM and the spectator.
        if ev in ("chain", "mechanic_auto"):
            if _noise >= 12:
                continue
            _noise += 1
        if ev == "step":
            tr.append({"event": "step", "step": e.get("step"), "op": e.get("op"),
                       "prompt": e.get("prompt"), "choice": e.get("choice"),
                       "detail": str(e.get("detail") or "")[:160]})
        elif ev == "auto":
            tr.append({"event": "auto", "auto": e.get("auto"), "prompt": e.get("prompt"),
                       "choice": e.get("choice"),
                       "detail": str(e.get("detail") or "")[:160]})
        elif ev == "skip":
            tr.append({"event": "skip", "step": e.get("step"), "op": e.get("op"),
                       "reason": e.get("reason")})
        elif ev == "interrupt":
            tr.append({"event": "interrupt", "step": e.get("step"), "code": e.get("code")})
        elif ev == "opponent":
            tr.append({"event": "opponent", "step": e.get("step"),
                       "prompt": e.get("prompt"), "choice": e.get("choice"),
                       "detail": str(e.get("detail") or "")[:160]})
        elif ev == "assert":
            tr.append({"event": "assert", "step": e.get("step"), "path": e.get("path"),
                       "op": "assert", "outcome": e.get("outcome"),
                       "label": e.get("label"),
                       "message": str(e.get("message") or "")[:240]})
        elif ev == "scope_skipped":
            tr.append({"event": "scope_skipped", "step": e.get("step"),
                       "prompt": e.get("prompt"), "reason": e.get("reason")})
        elif ev == "opponent_auto":
            tr.append({"event": "opponent_auto", "prompt": e.get("prompt"),
                       "choice": e.get("choice")})
        elif ev == "hypothesis_trigger":
            tr.append({"event": "hypothesis_trigger", "window": e.get("window"),
                       "chain_index": e.get("chain_index"), "code": e.get("code")})
        elif ev == "stop":
            tr.append({"event": ev, "reason": e.get("reason") or e.get("decision"),
                       "prompt": e.get("prompt")})
        elif ev in ("chain", "mechanic_auto"):
            _ci = {"event": ev, "reason": e.get("reason") or e.get("decision"),
                   "prompt": e.get("prompt")}
            # 2027-01-01: keep the dryrun chain choice/rule visible to the
            # authoring LLM and event evidence (previously stripped, so a
            # compile proof could not show which response_policy response it
            # assumed -- the R4-2 divergence).
            if ev == "chain":
                _ch = e.get("choice")
                if isinstance(_ch, list) and _ch:
                    _ci["choice"] = [str(x) for x in _ch[:4]]
                if e.get("rule_id"):
                    _ci["rule"] = str(e.get("rule_id"))[:60]
                if e.get("side"):
                    _ci["side"] = str(e.get("side"))[:8]
            tr.append(_ci)
        if len(tr) >= 80:
            break
    out["trace"] = tr
    branches = result.get("branches") or []
    out["branches"] = []
    for br in branches[:6]:
        out["branches"].append({
            "branch": br.get("branch"), "status": br.get("status"),
            "steps_executed": br.get("steps_executed"),
            "error_step": br.get("error_step"), "error_code": br.get("error_code"),
            "trigger": br.get("trigger")})
    comp = []
    for c in (result.get("comparison") or [])[1:8]:
        comp.append({k: c.get(k) for k in ("branch", "ok", "status", "steps_executed",
                                            "error_step", "error_code", "verdict",
                                            "triggered", "first_divergence_seq",
                                            "you_lp", "opponent_lp")})
    out["comparison"] = comp
    return out


def brief_for_event(dr):
    """Compact piece attached to events.jsonl (never includes token / snapshot)."""
    if not dr:
        return None
    sim = simulation_meta(dr, "event")
    out = {"attempted": bool(dr.get("attempted")),
           "available": bool(dr.get("available")),
           "ok": bool(sim.get("ok")) if dr.get("available") else bool(dr.get("ok")),
           "engine_ok": bool(dr.get("ok")),
           "degraded": dr.get("degraded"),
           "latency_ms": dr.get("latency_ms"),
           "snapshot_ms": dr.get("snapshot_ms"),
           "snapshot": dr.get("snapshot"),
           "status": dr.get("status"),
           "simulation": sim}
    if isinstance(dr.get("default_chain"), dict):
        out["default_chain"] = dr.get("default_chain")
    if isinstance(dr.get("runtime_context"), dict) and dr.get("runtime_context"):
        out["runtime_context"] = dr.get("runtime_context")
    if dr.get("available"):
        c = compact(dr.get("result") or {})
        _berr = c.get("errors")[:5]
        if not _berr and dr.get("errors"):
            # verdict/engine errors carried only on the wrapper (e.g. the
            # synthesized step_not_executed for a failed-to-success verdict)
            # must be visible in event evidence: never ok=false errors=[].
            _berr = [public_issue(x) for x in (dr.get("errors") or [])
                     if isinstance(x, dict)][:5]
        out["errors"] = _berr
        out["warnings"] = c.get("warnings")[:5]
        out["comparison"] = c.get("comparison")
        out["baseline"] = c.get("baseline")
        out["final_state"] = c.get("final_state")
        out["trace"] = c.get("trace")
        out["asserts"] = c.get("asserts")
    return out


def list_duel_records(settings, room, timeout=None):
    """GET /core-dryrun/duel-records?room=... from srvpro2 (L4 capture, read-only)."""
    base = str(getattr(settings, "core_snapshot_url", "") or "").rstrip("/")
    if not base:
        raise DryrunUnavailable("snapshot_url_unset")
    qs = urllib.parse.urlencode({"room": str(room)})
    req = urllib.request.Request(base + "/core-dryrun/duel-records?" + qs, method="GET")
    tok = _token(settings)
    if tok:
        req.add_header("X-Core-Dryrun-Token", tok)
    to = getattr(settings, "core_snapshot_timeout_seconds", 3.0) if timeout is None else timeout
    try:
        obj = _request(req, to)
    except urllib.error.HTTPError as exc:
        code = _http_error_code(exc)
        raise DryrunUnavailable("duel_records_http_%s%s" % (exc.code, (":" + code) if code else ""))
    except Exception as exc:
        raise DryrunUnavailable("duel_records_%s" % type(exc).__name__)
    if not isinstance(obj, dict):
        raise DryrunUnavailable("duel_records_bad_payload")
    return obj


def fetch_duel_record(settings, room, which="last", timeout=None):
    """GET /core-dryrun/duel-record?room=...&id=<id>|duel=last -> ygo-duel-record/1.

    `which` is an archive id, a duel index, or 'last'.  The response carries
    yrp_b64 (full YRP bytes); the caller must never log or prompt-inject it.
    """
    base = str(getattr(settings, "core_snapshot_url", "") or "").rstrip("/")
    if not base:
        raise DryrunUnavailable("snapshot_url_unset")
    key = "duel" if str(which) == "last" else "id"
    qs = urllib.parse.urlencode({"room": str(room), key: str(which)})
    req = urllib.request.Request(base + "/core-dryrun/duel-record?" + qs, method="GET")
    tok = _token(settings)
    if tok:
        req.add_header("X-Core-Dryrun-Token", tok)
    to = getattr(settings, "core_snapshot_timeout_seconds", 3.0) if timeout is None else timeout
    try:
        obj = _request(req, to)
    except urllib.error.HTTPError as exc:
        code = _http_error_code(exc)
        raise DryrunUnavailable("duel_record_http_%s%s" % (exc.code, (":" + code) if code else ""))
    except Exception as exc:
        raise DryrunUnavailable("duel_record_%s" % type(exc).__name__)
    if not isinstance(obj, dict) or not obj.get("yrp_b64"):
        raise DryrunUnavailable("duel_record_bad_payload")
    return obj


def post_counterfactual(settings, body, timeout=None):
    """POST /counterfactual to the ygo-core-dryrun sidecar; returns the result dict."""
    base = str(getattr(settings, "core_dryrun_url", "") or "").rstrip("/")
    if not base:
        raise DryrunUnavailable("dryrun_url_unset")
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(base + "/counterfactual", data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    tok = _token(settings)
    if tok:
        req.add_header("X-Core-Dryrun-Token", tok)
    if timeout is None:
        timeout = float(getattr(settings, "counterfactual_timeout_seconds", 30.0) or 30.0)
    try:
        obj = _request(req, timeout)
    except urllib.error.HTTPError as exc:
        code = _http_error_code(exc)
        raise DryrunUnavailable("counterfactual_http_%s%s" % (exc.code, (":" + code) if code else ""))
    except Exception as exc:
        raise DryrunUnavailable("counterfactual_%s" % type(exc).__name__)
    if not isinstance(obj, dict) or "schema" not in obj:
        raise DryrunUnavailable("counterfactual_bad_payload")
    return obj
