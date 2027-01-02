# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
"""Static semantic checks for ygo-flow/1 ("flow compiler", P5).

validate_flow() checks syntax/card identity/card type.  This module goes a
little further: starting from the *current observation* it symbolically follows
the declared structural actions and reports resource/phase errors that would
make a later step impossible (the classic "this step is legal now, but the
3rd step cannot work" case).

Design rules:
  * Conservative: only errors that follow from the declared operations under
    a simple structural model; anything depending on a draw, a search effect,
    an opponent response, or unmodelled card text is a warning, never an error.
  * Card effect text is NOT interpreted.  We only know cdb card type/level and
    the observation.  A step containing "activate" makes later resource
    arithmetic explicitly an assumption (warning effect_not_modeled).
  * No I/O, no engine calls: deterministic and cheap (safe to call while the
    controller lock is held).
"""
import copy

from . import flow as flow_engine
from . import policy as policy_engine

ISSUE_CODES = ...  # informational only

# Main Monster Zone sequences are 0..4 in WindBot's observation (EMZ 5..6);
# SpellTrap sequences are 0..4 (field spell is 5, pendulum 6..7).
MAIN_MONSTER_ZONES = 5
MAIN_SPELL_ZONES = 5


def _norm_phase(phase):
    p = str(phase or "").lower()
    if "battle" in p:
        return "battle"
    if "main2" in p:
        return "main2"
    if "main1" in p:
        return "main1"
    if p in ("end", "endphase"):
        return "end"
    return "other"


def _when_status(when, obs):
    """Tri-state condition evaluation: True / False / None (unknown)."""
    if not when:
        return True
    ctx = policy_engine._ctx("select_chain", {}, [], obs or {})
    unknown = False
    for k, spec in when.items():
        try:
            st = policy_engine._cond(k, spec, ctx)
        except Exception:
            return None
        if st is False:
            return False
        if st is not True:
            unknown = True
    return None if unknown else True


def _index_steps(steps, prefix, out):
    """Map every primitive JSON path to a 1-based pre-order ordinal."""
    if not isinstance(steps, list):
        return
    for i, step in enumerate(steps):
        if not isinstance(step, dict):
            continue
        path = "%s[%d]" % (prefix, i)
        op = step.get("op")
        if op == "if":
            _index_steps(step.get("then"), path + ".then", out)
            _index_steps(step.get("else"), path + ".else", out)
        elif op in ("while", "repeat"):
            _index_steps(step.get("steps"), path + ".steps", out)
        elif op == "branch":
            for ci, case in enumerate(step.get("cases") or []):
                if isinstance(case, dict):
                    _index_steps(case.get("steps"), path + ".cases[%d].steps" % ci, out)
            _index_steps(step.get("default"), path + ".default", out)
        elif op == "scope":
            _index_steps(step.get("steps"), path + ".steps", out)
        elif op == "phase":
            # 2027-01-01 instant phase: pre-transition chains only.
            _index_steps(step.get("pre_steps"), path + ".pre_steps", out)
        elif op == "end" and isinstance(step.get("pre_steps"), list):
            _index_steps(step.get("pre_steps"), path + ".pre_steps", out)
        elif op == "try":
            # 2027-01-02 control-flow RFC §2: index the inline/expanded steps.
            _index_steps(step.get("steps"), path + ".steps", out)
        elif op == "any":
            for bi, b in enumerate(step.get("branches") or []):
                if isinstance(b, dict) and isinstance(b.get("steps"), list):
                    _index_steps(b["steps"], "%s.branches[%d].steps" % (path, bi), out)
        elif op in flow_engine.PRIMITIVE_OPS:
            out[path] = len(out) + 1


class _Check(object):
    def __init__(self, doc, obs, card_db=None):
        self.doc = doc
        self.obs = obs or {}
        self.card_db = card_db
        self.errors = []
        self.warnings = []
        self.index = {}
        _index_steps(doc.get("steps"), "steps", self.index)
        self.seen_codes = set()
        self.effects_seen = False

    # ---- issue helpers --------------------------------------------------
    def _add(self, bucket, code, path, message, soft=False):
        if soft and bucket is self.errors:
            bucket = self.warnings
        step = self.index.get(path)
        key = (bucket is self.errors, code, path)
        if key in self.seen_codes:
            return
        self.seen_codes.add(key)
        bucket.append({"step": step, "path": path, "code": code,
                       "message": str(message)[:500]})

    def error(self, code, path, message, soft=False):
        self._add(self.errors, code, path, message, soft)

    def warn(self, code, path, message):
        self._add(self.warnings, code, path, message)

    def warn_once(self, code, message):
        if ("W", code) in self.seen_codes:
            return
        self.seen_codes.add(("W", code))
        self.warnings.append({"step": None, "path": None, "code": code,
                              "message": message})

    # ---- observation snapshot -------------------------------------------
    def _initial_state(self):
        you = self.obs.get("you") or {}
        monster = you.get("monster_zones") or []
        spell = you.get("spell_zones") or []

        def _main_count(cards, cap):
            n = 0
            for i, c in enumerate(cards):
                if not isinstance(c, dict):
                    continue
                seq = c.get("seq")
                if isinstance(seq, int) and not isinstance(seq, bool):
                    if seq < cap:
                        n += 1
                else:
                    n += 1  # no sequence information: be generous with count
            return n

        hand_ids = set()
        hand_names = set()
        for c in you.get("hand") or []:
            if not isinstance(c, dict):
                continue
            if c.get("id") is not None:
                hand_ids.add(c.get("id"))
            if isinstance(c.get("name"), str):
                hand_names.add(c.get("name"))
        return {
            "phase": _norm_phase(self.obs.get("phase")),
            "ended": False,
            "main_monsters": _main_count(monster, MAIN_MONSTER_ZONES),
            "main_spells": _main_count(spell, MAIN_SPELL_ZONES),
            "hand_ids": hand_ids,
            "hand_names": hand_names,
            "normal_summons": 0,
        }

    def _card_info(self, step):
        cid = step.get("card_id")
        name = step.get("card")
        info = None
        if self.card_db is not None:
            if isinstance(cid, int) and not isinstance(cid, bool):
                info = self.card_db.get(cid)
            elif isinstance(name, str) and name and name != "any":
                info = self.card_db.by_name(name)
        return info

    def _selector_present(self, step):
        cid = step.get("card_id")
        name = step.get("card")
        return isinstance(cid, int) or (isinstance(name, str) and name != "any")

    def _in_hand(self, step, st):
        cid = step.get("card_id")
        if isinstance(cid, int) and not isinstance(cid, bool):
            return cid in st["hand_ids"]
        name = step.get("card")
        if isinstance(name, str) and name != "any":
            return name in st["hand_names"]
        return True  # "any"/no selector: existence is checked against offers at runtime

    def _consume_hand(self, step, st):
        cid = step.get("card_id")
        if isinstance(cid, int) and not isinstance(cid, bool):
            st["hand_ids"].discard(cid)
            return
        name = step.get("card")
        if isinstance(name, str) and name != "any":
            st["hand_names"].discard(name)

    # ---- walk ------------------------------------------------------------
    def run(self):
        doc, obs = self.doc, self.obs
        if not isinstance(obs, dict) or not obs:
            self.warn_once("no_observation",
                           "当前没有 observation，编译器跳过资源推演")
            return self.result()
        phase = _norm_phase(obs.get("phase"))
        ours = obs.get("turn_player") == "you"
        dw = _when_status(doc.get("when"), obs) if doc.get("when") else True
        if doc.get("when") and dw is not True:
            self.warn_once("when_not_satisfied_now",
                           "flow.when 在写入时不完全成立；编译器只做保守检查")
        strict = ours and phase in ("main1", "main2", "battle") and dw is True
        if not strict:
            self.warn_once("outside_actionable_turn",
                           "当前不是你可行动的 Main1/Main2/战斗阶段（或 flow.when 未满足）："
                           "编译器只检查是否结束回合后还有步骤，跳过资源/阶段推演")
        else:
            rq = _when_status(doc.get("require"), obs) if doc.get("require") else True
            if rq is False:
                self.error("require_not_satisfied", "steps", 
                           "flow.require 在写入时不成立：下一步会立即 require_changed 中断")
            elif rq is None:
                self.warn_once("require_uncertain",
                               "flow.require 无法从当前 observation 判定")
        st = self._initial_state()
        self._walk(doc.get("steps"), "steps", st, strict, 0)
        if self.effects_seen:
            pass
        return self.result()

    def _walk(self, steps, prefix, st, strict, depth):
        if not isinstance(steps, list) or depth > 12:
            return
        after_phase_at = None
        for i, step in enumerate(steps):
            path = "%s[%d]" % (prefix, i)
            op = step.get("op") if isinstance(step, dict) else None
            if op == "if":
                ws = _when_status(step.get("when"), self.obs)
                if ws is True:
                    self._walk(step.get("then"), path + ".then", st, strict, depth + 1)
                elif ws is False:
                    self._walk(step.get("else"), path + ".else", st, strict, depth + 1)
                else:
                    self.warn("condition_depends_on_future", path,
                              "if 条件无法从当前 observation 判定；两个分支都只产生 warning")
                    branch = dict(st)
                    self._walk(step.get("then"), path + ".then", branch, strict, depth + 1)
                    branch2 = dict(st)
                    self._walk(step.get("else"), path + ".else", branch2, strict, depth + 1)
                continue
            if op == "repeat":
                times = step.get("times")
                try:
                    times = int(times)
                except (TypeError, ValueError):
                    times = 0
                for _ in range(max(0, min(times, 20))):
                    self._walk(step.get("steps"), path + ".steps", st, strict, depth + 1)
                continue
            if op == "while":
                try:
                    mx = int(step.get("max_iters") or 0)
                except (TypeError, ValueError):
                    mx = 0
                for _ in range(max(0, min(mx, 20))):
                    ws = _when_status(step.get("when"), self.obs)
                    if ws is False:
                        break
                    if ws is None:
                        self._warn_once_path("while_condition_uncertain", path,
                                             "while 条件无法判定；最多按 max_iters 推演")
                    self._walk(step.get("steps"), path + ".steps", st, strict, depth + 1)
                    if ws is None:
                        break
                continue
            if op == "branch":
                # 0.7.43: mirror flow.peek's first-matching-case semantics
                # (check_when: unknown -> False, same as if/when).
                chosen = None
                for ci, case in enumerate(step.get("cases") or []):
                    if not isinstance(case, dict):
                        continue
                    if _when_status(case.get("when"), self.obs) is True:
                        chosen = (case.get("steps"), path + ".cases[%d].steps" % ci)
                        break
                if chosen is None:
                    chosen = (step.get("default") or [], path + ".default")
                self._walk(chosen[0], chosen[1], st, strict, depth + 1)
                continue
            if op == "normalize":
                continue
            if op == "opponent":
                # Opponent action statements consume none of our resources and
                # are not executable at runtime (matched there).  Static checks
                # intentionally do not simulate opponent actions.
                continue
            if op == "announce":
                # dryrun-only declaration (runtime skips); no resource change.
                continue
            if op == "scope":
                # Our steps in a scope are conditional on the opponent matching.
                # Walk them in a copy for early feedback, but downgrade any hard
                # errors to warnings (the scope may be skipped at runtime).
                self.warn_once("opponent_scope_conditional",
                               "scope 块含对方作用域：其中我方步骤仅在对方动作匹配时执行；静态检查按条件分支保守处理")
                before = len(self.errors)
                branch = copy.deepcopy(st)
                self._walk(step.get("steps"), path + ".steps", branch, strict, depth + 1)
                new_errs = self.errors[before:]
                del self.errors[before:]
                for e in new_errs:
                    self.warnings.append({
                        "step": e.get("step"), "path": e.get("path"),
                        "code": e.get("code"),
                        "message": "[scope 内条件性步骤] " + str(e.get("message") or "")})
                continue
            if op == "phase":
                # 2027-01-01 instant phase: the braced pre_steps run BEFORE the
                # transition; the plain sibling steps after the declaration run
                # in the declared phase.  Both are conditional for the static
                # current-observation resource check -> hard errors downgraded.
                self.warn_once("phase_anchor_conditional",
                               "phase 是瞬时转阶段声明（不是安装条件）：转入前 pre_steps 与"
                               "声明后的平级步骤都在该阶段才执行；静态检查按条件分支保守处理")
                before = len(self.errors)
                branch = copy.deepcopy(st)
                self._walk(step.get("pre_steps"), path + ".pre_steps", branch, strict, depth + 1)
                new_errs = self.errors[before:]
                del self.errors[before:]
                for e in new_errs:
                    self.warnings.append({
                        "step": e.get("step"), "path": e.get("path"),
                        "code": e.get("code"),
                        "message": "[phase 转入前条件性步骤] " + str(e.get("message") or "")})
                if after_phase_at is None:
                    after_phase_at = len(self.errors)
                continue
            if op == "end" and isinstance(step.get("pre_steps"), list):
                # pre-transition chain before End Phase: conditional like phase.
                before = len(self.errors)
                branch = copy.deepcopy(st)
                self._walk(step.get("pre_steps"), path + ".pre_steps", branch, strict, depth + 1)
                new_errs = self.errors[before:]
                del self.errors[before:]
                for e in new_errs:
                    self.warnings.append({
                        "step": e.get("step"), "path": e.get("path"),
                        "code": e.get("code"),
                        "message": "[end 转入前条件性步骤] " + str(e.get("message") or "")})
                st["phase"] = "end"
                continue
            if op in ("try", "any"):
                # 2027-01-02 control-flow RFC §2: engine-probed optional /
                # exclusive branches.  Walk every candidate for early feedback
                # but downgrade hard errors to warnings: only the selected
                # branch executes and feasibility is the real-engine probe's
                # verdict (same conservative pattern as scope/phase).
                self.warn_once("control_flow_conditional",
                               "try/any 是引擎探针仲裁的可选/备选分支：静态检查按条件分支保守处理")
                before = len(self.errors)
                if op == "try":
                    self._walk(step.get("steps"), path + ".steps", dict(st), strict, depth + 1)
                else:
                    for bi, b in enumerate(step.get("branches") or []):
                        if isinstance(b, dict) and isinstance(b.get("steps"), list):
                            self._walk(b["steps"], "%s.branches[%d].steps" % (path, bi),
                                       dict(st), strict, depth + 1)
                new_errs = self.errors[before:]
                del self.errors[before:]
                for e in new_errs:
                    self.warnings.append({
                        "step": e.get("step"), "path": e.get("path"),
                        "code": e.get("code"),
                        "message": "[try/any 条件性分支] " + str(e.get("message") or "")})
                continue
            if op not in flow_engine.PRIMITIVE_OPS:
                continue
            self._primitive(step, path, st, strict)
        if after_phase_at is not None and len(self.errors) > after_phase_at:
            # Steps following a phase declaration run only once that phase is
            # reached -> downgrade their static errors to warnings.
            moved = self.errors[after_phase_at:]
            del self.errors[after_phase_at:]
            for e in moved:
                self.warnings.append({
                    "step": e.get("step"), "path": e.get("path"),
                    "code": e.get("code"),
                    "message": "[phase 后条件性步骤] " + str(e.get("message") or "")})

    def _warn_once_path(self, code, path, message):
        key = ("W", code, path)
        if key in self.seen_codes:
            return
        self.seen_codes.add(key)
        self.warnings.append({"step": self.index.get(path), "path": path,
                              "code": code, "message": message})

    def _primitive(self, step, path, st, strict):
        op = step.get("op")

        # A step-level condition that is false now: the runtime will interrupt
        # (no optional skipping since 2026-12-31).  Never an unconditional
        # "invalid" claim.
        sw = _when_status(step.get("when"), self.obs) if step.get("when") else True
        if sw is False:
            self.warn("step_when_false_now", path,
                      "step.when 当前不成立：运行时会 step_precondition_false 中断（不再 optional 跳过；可能依赖后续抽卡/效果，需重规划）")
            return
        if sw is None:
            self.warn("condition_depends_on_future", path,
                      "step.when 无法从当前 observation 判定；按条件成立继续推演")
            return

        if st["ended"]:
            self.error("flow_after_end", path,
                       "同一回合 end 之后不会再有你的 select_idle 决策，此步骤无法执行")
            return

        if op == "assert":
            # 2026-12-31: assert predicates are evaluated by the real-engine
            # dryrun (compile/dryrun with a snapshot) and at runtime; the static
            # layer cannot know post-effect state, so only warn when no engine
            # result is attached (the compile result carries simulation.level).
            self.warn_once("assert_engine_verified",
                           "flow 含 assert：静态层不判断断言真假（依赖步骤执行后的状态）；"
                           "有快照时 compile/dryrun 由真实引擎证伪，运行期由观测判定；"
                           "static 级别结果不代表断言已通过")
            return

        if op in ("summon", "set_monster", "spsummon"):
            info = self._card_info(step)
            raw_type = int((info or {}).get("type") or 0)
            extra = bool(raw_type & (flow_engine.T_FUSION | flow_engine.T_SYNCHRO
                                     | flow_engine.T_XYZ | flow_engine.T_LINK))
            lvl = (info or {}).get("level")
            if not isinstance(lvl, int):
                lvl = None

            if op == "summon" or op == "set_monster":
                need = 0
                if op == "summon" and lvl is not None:
                    if 5 <= lvl <= 6:
                        need = 1
                    elif lvl >= 7:
                        need = 2
                if need:
                    if st["main_monsters"] < need:
                        self.error("tribute_unpayable", path,
                                   "通常召唤这只 %d 星怪兽需要解放 %d 只自己怪兽，但按推演主怪兽区只有 %d 只"
                                   % (lvl, need, st["main_monsters"]))
                        return
                    st["main_monsters"] -= need
                elif st["main_monsters"] >= MAIN_MONSTER_ZONES:
                    self.error("monster_zone_full", path,
                               "主怪兽区已满 %d/%d：%s 没有空位" %
                               (st["main_monsters"], MAIN_MONSTER_ZONES, op))
                    return
                st["main_monsters"] += 1
                st["normal_summons"] += 1
                if st["normal_summons"] >= 2:
                    self.warn("normal_summon_right_uncertain", path,
                              "这是本 flow 中第 %d 次通常召唤/盖怪；只有追加通召效果才合法（编译器不模拟效果）"
                              % st["normal_summons"])
                present = self._in_hand(step, st) if self._selector_present(step) else True
                self._consume_hand(step, st)
                if not present:
                    self.warn("dependency_not_in_hand", path,
                              "这张卡不在当前手牌；能否取得它依赖抽卡/检索/效果（编译器不拒绝）")
            else:  # spsummon
                if extra:
                    pass  # EMZ / link arrow placement cannot be proven from obs
                elif st["main_monsters"] >= MAIN_MONSTER_ZONES:
                    self.error("monster_zone_full", path,
                               "主怪兽区已满 %d/%d：spsummon 没有空位" %
                               (st["main_monsters"], MAIN_MONSTER_ZONES))
                    return
                else:
                    st["main_monsters"] += 1
            return

        if op == "set_spell":
            if st["main_spells"] >= MAIN_SPELL_ZONES:
                self.error("spell_zone_full", path,
                           "魔法陷阱区已满 %d/%d：set_spell 没有空位" %
                           (st["main_spells"], MAIN_SPELL_ZONES))
                return
            st["main_spells"] += 1
            self._consume_hand(step, st)
            return

        if op in ("activate", "chain"):
            self.effects_seen = True
            self.warn_once("effect_not_modeled",
                           "[静态层] flow 含 activate/chain：本静态检查不运行 OCGCORE，按“效果不改变资源”的保守假设推演（不证明卡效/结算）；"
                           "真实卡牌效果与结算须由 flow_dryrun/compile 的真实引擎快照推演验证（simulation.level=core 才算卡效已结算）")
            return

        if op in ("reposition", "select_card", "effect_yes", "effect_no", "option",
                  "position", "place", "chain_pass"):
            return

        if op == "battle":
            if not strict:
                return
            if st["phase"] == "battle":
                self.error("phase_prompt_mismatch", path,
                           "已经在战斗阶段，不能再次 battle")
            elif st["phase"] == "main2":
                self.error("phase_prompt_mismatch", path,
                           "Main2 不能再进战斗阶段（battle 只回答 select_idle）")
            elif st["phase"] == "main1":
                st["phase"] = "battle"
            else:
                self.error("phase_prompt_mismatch", path,
                           "当前 phase=%s 没有可进战的 select_idle" % self.obs.get("phase"))
            return

        if op == "attack":
            if strict and st["phase"] != "battle":
                self.error("phase_prompt_mismatch", path,
                           "attack 只回答 select_battle；当前 phase=%s 需要先写 battle（或 end_battle/mp2 已离开战斗阶段）"
                           % self.obs.get("phase"))
            return

        if op == "mp2":
            if strict and st["phase"] != "battle":
                self.error("phase_prompt_mismatch", path,
                           "mp2 只回答 select_battle；当前不在战斗阶段")
            elif strict:
                st["phase"] = "main2"
            return

        if op == "end_battle":
            # WindBot select_battle kind "end" is ToEndPhase (NOT Main2):
            # it ends the turn; there will be no more select_idle for us.
            if strict and st["phase"] != "battle":
                self.error("phase_prompt_mismatch", path,
                           "end_battle 只回答 select_battle；当前不在战斗阶段")
            elif strict:
                st["phase"] = "end"
                st["ended"] = True
            return

        if op == "end":
            if strict and st["phase"] == "battle":
                self.error("phase_prompt_mismatch", path,
                           "战斗阶段没有 select_idle 的 end；要进 Main2 请先写 mp2，要直接结束回合则把 end_battle 当最后一步（ToEndPhase）")
                return
            if strict and st["phase"] not in ("main1", "main2"):
                self.error("phase_prompt_mismatch", path,
                           "当前 phase=%s 没有 select_idle 的 end" % self.obs.get("phase"))
                return
            st["ended"] = True
            st["phase"] = "end"
            return

    def result(self):
        return {"ok": not self.errors, "errors": list(self.errors),
                "warnings": list(self.warnings)}


_anchor_target_guard_issues = None


def _anchor_guard_issues(doc):
    """0.7.36 compile check: 抓锚 (98338152) activates need an opponent-monster guard."""
    issues = []
    def walk(steps, path):
        for i, st in enumerate(steps or []):
            if not isinstance(st, dict):
                continue
            if st.get('op') == 'activate' and st.get('card_id') == 98338152:
                w = st.get('when') or {}
                if not isinstance(w, dict) or not w.get('opponent_monster_count_gte'):
                    issues.append({'step': i, 'path': path, 'code': 'anchor_missing_opponent_guard',
                                   'message': '抓锚 step must require opponent_monster_count_gte>=1 (OCG 抓锚 can target any field monster)'})
            for k in ('then', 'else', 'steps'):
                if isinstance(st.get(k), list):
                    walk(st[k], '%s.%s' % (path, k))
            if st.get('op') == 'branch':
                for ci, case in enumerate(st.get('cases') or []):
                    if isinstance(case, dict) and isinstance(case.get('steps'), list):
                        walk(case['steps'], '%s.cases[%d].steps' % (path, ci))
                if isinstance(st.get('default'), list):
                    walk(st['default'], '%s.default' % path)
    walk(doc.get('steps'), 'steps')
    return issues


def analyze_flow(doc, obs, card_db=None, deck_ids=None):
    """Return {"ok": bool, "errors": [...], "warnings": [...]}.

    Callers must run flow.validate_flow() first (schema/card/type checks).
    This function never raises for malformed-but-dict flows: structural
    errors here are limited to what the simple simulator can prove.
    """
    try:
        res = _Check(doc, obs, card_db).run()
        extra = _anchor_guard_issues(doc)
        if extra:
            res.setdefault('errors', []).extend(extra)
            res['ok'] = False
        return res
    except Exception as exc:  # the compiler must never break a duel
        return {"ok": True, "errors": [],
                "warnings": [{"step": None, "path": None,
                              "code": "compiler_internal_error",
                              "message": "flow_check internal error: %s" % type(exc).__name__}]}


def format_issues(issues):
    """Human/LLM readable one-line-per-issue list (step + path + message)."""
    lines = []
    for it in issues or []:
        step = it.get("step")
        step_s = ("第 %s 步 " % step) if step else ""
        path = it.get("path")
        path_s = ("(%s) " % path) if path else ""
        lines.append("%s%s[%s]: %s" % (step_s, path_s, it.get("code"), it.get("message")))
    return "\n".join(lines)
