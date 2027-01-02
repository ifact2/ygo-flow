# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
"""ygo-flow/1: declarative multi-step flow DSL, static validator and executor.

A flow is plain JSON data (no arbitrary code).  Example:

    {"schema": "ygo-flow/1", "id": "artmage-mainline", "deck": "Artmage2026",
     "when": {"turn_player": "you", "phase_in": ["Main1"]},
     "auto": {"select_card": {"count": "min", "names": ["..."]},
              "select_option": {"index": 0}, "select_effect_yn": {"yes": true},
              "select_position": {"position": "face_up_attack"}},
     "steps": [{"op": "activate", "card_id": 74733322,
               "follow": [{"op": "select_card", "count": "min"}]}]}

The executor maps the *next* primitive step onto the legal offers of the
current WindBot decision.  A mandatory step with no legal mapping (or a
failing require/step condition, or a select_chain window the response policy
does not cover) interrupts the flow: the integrating host decides the next
step (optionally via an LLM authoring loop) and may supply a new "flow" document (validated here).
2026-12-31 hard rule: there is NO optional skipping.  A flow is a committed
plan; a primitive step whose prompt/offer/condition does not apply interrupts
the flow (runtime/dryrun reports the reason), it never silently skips ahead or
declares the rest of the plan completed.  Everything unknown falls back to the
the host's per-decision fallback path via interrupt -> replan.
"""
import copy
import json
import math
import re
import sqlite3

from . import policy as policy_engine
from . import flow_subflow
from . import flow_effect

SCHEMA = "ygo-flow/1"
FLOW_META_SCHEMA = "ygo-flow-meta/1"
FLOW_META_KINDS = ("card_template", "line", "response")
FLOW_META_KEYS = ("schema", "intent", "cards", "kind", "requires", "axis",
                  "when", "slots", "generated", "generated_at", "source")
MAX_STEPS = 120
MAX_DEPTH = 8
MAX_LOOP = 20

# --- cdb type bits (YGOSharp.OCGWrapper.Enums.CardType) ------------------
T_MONSTER = 0x1
T_SPELL = 0x2
T_TRAP = 0x4
T_FUSION = 0x40
T_RITUAL = 0x80
T_SYNCHRO = 0x2000
T_SP_SUMMON = 0x2000000
T_XYZ = 0x800000
T_LINK = 0x4000000
NOT_NORMAL_SUMMONABLE = (T_FUSION | T_RITUAL | T_SYNCHRO | T_SP_SUMMON | T_XYZ | T_LINK)

STATE_CONDITIONS = set([
    "turn_player", "phase_in", "you_field_empty", "opponent_field_empty",
    "you_main_monster_empty", "opponent_main_monster_empty",
    "opponent_wall_monster",
    "opponent_nonwall_monster",
    "chain_empty", "you_lp_gte", "you_lp_lte", "opponent_lp_gte", "opponent_lp_lte",
    "you_hand_count_gte", "you_hand_count_lte", "opponent_monster_count_gte",
    "opponent_monster_count_lte",
    # 0.7.3.5 flow-library precondition guards (same semantics as policy._cond)
    "you_gy_spell_count_gte", "you_gy_spell_count_lte",
    "you_gy_count_gte", "opponent_gy_count_gte", "turn_gte", "turn_lte",
    "you_deck_count_gte", "you_deck_count_lte",
    "you_gy_names_any", "you_gy_spell_names_any", "you_hand_names_any",
    "you_hand_names_all",
    "you_extra_names_any", "you_field_names_any", "opponent_field_names_any",
    "opponent_gy_names_any",
])

PRIMITIVE_OPS = set([
    "summon", "spsummon", "activate", "set_monster", "set_spell", "reposition",
    "battle", "attack", "mp2", "end_battle", "end",
    "select_card", "effect_yes", "effect_no", "option", "position",
    # 2026-12-31 explicit choices (user ruling): flow must be able to write
    # where a card is placed, which card to chain, and an explicit pass.
    "place", "chain", "chain_pass",
    # 2026-12-31: scope/opponent execution, dryrun declaration.
    "opponent", "announce",
    # 2026-12-31 assert: declared expectation verified by dryrun/runtime.
    "assert",
    # 2027-01-01 phase anchor: `phase <name> { ... }` / `opp phase <name> { ... }`.
    "phase",
])

# 2027-01-01 spsummon declaration macro: a COMPILE-TIME temporary node.
# It is expanded by flow_macro before validate/dryrun/install; the macro op must
# never reach the runtime / validator / library (fail-closed).
MACRO_OPS = frozenset()  # 2027-01-01: macro op renamed spsummon (collides with the primitive); flow_macro expands it by context before validate

# 2027-01-01 phase-anchor primitive.  Logical anchor names are the six phase
# groups; obs.phase (WindBot Duel.Phase.ToString() / fork phaseNameOf) uses
# the finer engine names, mapped here (Battle covers the whole battle phase).
PHASE_ANCHOR_NAMES = ("Draw", "Standby", "Main1", "Battle", "Main2", "End")
PHASE_OBS_NAMES = {
    "Draw": ("Draw",),
    "Standby": ("Standby",),
    "Main1": ("Main1",),
    "Battle": ("BattleStart", "BattleStep", "Damage", "DamageCal", "Battle",
               "DamageCalculation", "BattlePhase"),
    "Main2": ("Main2",),
    "End": ("End",),
}
# Which own prompt is the decision surface of a phase anchor ("当前 prompt 是
# 该阶段的决策面").  Battle also accepts select_chain so `phase Battle { chain
# ... }` can anchor at a battle-phase chain window.
PHASE_SURFACES = {
    "Draw": ("select_chain",),
    "Standby": ("select_chain",),
    "Main1": ("select_idle",),
    "Battle": ("select_battle", "select_chain"),
    "Main2": ("select_idle",),
    "End": ("select_chain",),
}
# 2027-01-01 instant phase semantics (user ruling): a phase step is a time
# point ("switch to X"), not a container.  pre_steps = the chain to activate
# BEFORE entering X (text: phase X { chain ... }); in-phase actions are plain
# siblings after the declaration.  The old steps field is rejected.
PHASE_ANCHOR_FIELDS = ("op", "phase", "pre_steps", "owner", "on_mismatch", "note")


def phase_anchor_of_obs(phase):
    """Logical phase-anchor name for an obs.phase value (None if unknown)."""
    p = str(phase or "")
    if not p:
        return None
    for name in PHASE_ANCHOR_NAMES:
        if p in PHASE_OBS_NAMES.get(name, ()):
            return name
    return None

# 2026-12-31 assert predicates (flow DSL design notes, section 9).
ASSERT_SIDES = ("you", "opponent")
ASSERT_ZONES = ("hand", "monster_zones", "spell_zones", "graveyard",
                "banished", "extra_deck", "field", "deck")
ASSERT_POSITIONS = ("face_up_attack", "face_up_defense",
                    "face_down_attack", "face_down_defense")
ASSERT_CMPS = ("eq", "ne", "lt", "lte", "gt", "gte")
ASSERT_BASE_STATS = (
    "you_lp", "opponent_lp",
    "you_hand_count", "opponent_hand_count",
    "you_monster_count", "opponent_monster_count",
    "you_spell_count", "opponent_spell_count",
    "you_field_count", "opponent_field_count",
    "you_graveyard_count", "opponent_graveyard_count",
    "you_banished_count", "opponent_banished_count",
    "you_deck_count", "opponent_deck_count",
)
ASSERT_STATS = ASSERT_BASE_STATS + tuple(s + "_delta" for s in ASSERT_BASE_STATS)
ASSERT_MAX_EXPECT = 20
ASSERT_MAX_DEPTH = 6
_SIDE_ZH = {"you": "我方", "opponent": "对方"}
_ZONE_ZH = {"hand": "手牌", "monster_zones": "怪兽区", "spell_zones": "魔陷区",
            "graveyard": "墓地", "banished": "除外区", "extra_deck": "额外卡组",
            "field": "场上", "deck": "卡组"}
_POS_ZH = {"face_up_attack": "表侧攻击表示", "face_up_defense": "表侧守备表示",
           "face_down_attack": "里侧攻击表示", "face_down_defense": "里侧守备表示"}
CONTROL_OPS = set(["if", "while", "repeat", "branch", "normalize", "scope"])

# The opponent action a `scope` block starts with (must be steps[0]).
OPPONENT_MATCH_KINDS = (
    "activate", "chain", "summon", "spsummon", "set_monster", "set_spell",
    "reposition", "battle", "attack", "end_turn", "any",
)
SCOPE_MISMATCH_MODES = ("skip", "interrupt")

# Which WindBot prompt each primitive op can answer.
OP_PROMPTS = {
    "summon": ("select_idle",), "spsummon": ("select_idle",),
    # 0.7.3.7: activate also answers select_chain (pre-written self-chain combos).
    "set_monster": ("select_idle",), "set_spell": ("select_idle",),
    "reposition": ("select_idle",), "battle": ("select_idle",),
    "end": ("select_idle", "select_battle"),
    "activate": ("select_idle", "select_battle", "select_chain"),
    "attack": ("select_battle",), "mp2": ("select_battle",),
    "end_battle": ("select_battle",),
    # 2027-01-01: the same select_card step answers the engine's toggle-loop
    # select_unselect_card prompt via a one-shot plan (try_execute).
    "select_card": ("select_card", "select_unselect_card"),
    "effect_yes": ("select_effect_yn", "select_yesno"),
    "effect_no": ("select_effect_yn", "select_yesno"), "option": ("select_option",),
    "position": ("select_position",),
    # 2026-12-31 explicit select_place / select_chain answers.  `place` can
    # name the zone/column/offer ordinal; `chain` names the card to chain and
    # `chain_pass` is the explicit "do not chain" (no).
    "place": ("select_place", "select_disfield"),
    "chain": ("select_chain",), "chain_pass": ("select_chain",),
    # dryrun answers announce_card; the live controller never receives this
    # prompt (WindBot's own AI handles the real declaration), so the runtime
    # skips `announce` steps.  `opponent` has no controller prompt at all.
    "announce": ("announce_card",), "opponent": (),
    # assert answers no prompt: it is a checkpoint evaluated at flow decision
    # points (see try_execute) and never consumes a WindBot offer.
    "assert": (),
    # phase is an execution anchor, not a prompt answer: peek() resolves it
    # and enters its steps; the anchor itself consumes no offer.
    "phase": (),
}
AUTO_PROMPTS = ("select_card", "select_option", "select_effect_yn", "select_yesno",
                "select_position", "select_chain")

# 2026-12-31 parameter-omission family (user ruling): when the engine offers
# exactly ONE legal answer for these prompts the answer is forced (a unique
# option, or a yes/no prompt without a 'no' offer).  The flow step may then be
# omitted entirely: the engine's settlement is automatic (auto/flow_auto).
FORCED_SINGLE_PROMPTS = ("select_option", "select_effect_yn", "select_yesno")

# 2027-01-02 user ruling (unique-select = assert): a select step written in a
# flow is an assertion that the engine's unique/forced selection happened.
# These ops may be advanced as "assert satisfied" when the selection was
# already answered by an automatic layer (practice forced offer / forced
# unique / mechanic default) or when the observation proves the selected card
# moved.  Multi-offer windows are NEVER skipped.
ASSERT_SELECT_OPS = frozenset(("select_card", "option", "effect_yes", "effect_no",
                               "position"))

# 2027-01-02 action settlement lifetime: every card/attack action step keeps
# its flow installed until a free prompt (select_idle/select_battle) proves the
# action settled.  `attack` (and the other action ops) have select_chain windows
# during their resolution; an unwritten chain in the action means those
# windows are mechanically passed, never sent to the LLM (the flow must not
# retire right after the action step's first prompt).  Phase transitions
# (battle/mp2/end_battle) and `end` keep their existing immediate-completion /
# turn-end declaration lifecycles (they have no resolution windows).
ACTION_SETTLEMENT_OPS = frozenset(("activate", "summon", "spsummon", "set_monster",
                                   "set_spell", "reposition", "attack"))


def auto_declared(auto, prompt):
    """True when the flow's `auto` block explicitly declares a handler for prompt.

    An explicit auto mapping is a written assertion: if it fails to map the
    current offers the decision is NOT silently replaced by the forced-single
    or mechanic fallback.
    """
    if not isinstance(auto, dict):
        return False
    if prompt == "select_card":
        return isinstance(auto.get("select_card"), dict)
    if prompt == "select_option":
        return isinstance(auto.get("select_option"), dict)
    if prompt in ("select_effect_yn", "select_yesno"):
        return (isinstance(auto.get("select_effect_yn"), dict)
                or isinstance(auto.get("select_yesno"), dict))
    if prompt == "select_position":
        return isinstance(auto.get("select_position"), dict)
    if prompt == "select_chain":
        return isinstance(auto.get("select_chain"), dict)
    return False


def forced_single_choice(prompt, offers):
    """The engine-unique answer for a forced single-offer prompt, or None.

    * select_option: exactly one legal option offer -> that offer id.
    * select_effect_yn / select_yesno: the offer list has exactly one choice
      (e.g. only 'yes', no 'no' offer) -> that choice.  When both yes/no exist
      this is a real decision and returns None.
    """
    if prompt not in FORCED_SINGLE_PROMPTS:
        return None
    opts = [o for o in (offers or [])
            if isinstance(o, dict) and o.get("id") is not None]
    if len(opts) != 1:
        return None
    o = opts[0]
    if prompt == "select_option":
        if str(o.get("kind") or "") != "option":
            return None
        return [str(o.get("id"))]
    # effect_yn / yesno: only a single yes/no offer is forced
    if str(o.get("id")) not in ("yes", "no"):
        return None
    return [str(o.get("id"))]


def select_window_forced_unique(prompt, params, offers):
    """True when the engine window itself offers exactly ONE legal answer.

    2027-01-02 unique-select=assert guard: only such a window may be treated as
    already satisfied by an automatic answer.  A multi-offer window is a real
    decision and a written step for it is NEVER skipped."""
    params = params if isinstance(params, dict) else {}
    offs = [o for o in (offers or [])
            if isinstance(o, dict) and o.get("id") is not None]
    if prompt == "select_card":
        cards = [o for o in offs if o.get("kind") == "card"]
        try:
            mn = int(params.get("min", 0) or 0)
            _mxr = params.get("max")
            mx = int(_mxr) if _mxr is not None else mn
        except Exception:
            return False
        return len(cards) == 1 and mn == 1 and mx == 1
    if prompt == "select_option":
        return len([o for o in offs if o.get("kind") == "option"]) == 1
    if prompt in ("select_effect_yn", "select_yesno"):
        return len(offs) == 1 and str(offs[0].get("id")) in ("yes", "no")
    if prompt == "select_position":
        return len([o for o in offs if o.get("kind") == "position"]) == 1
    return False


def select_assert_auto_evidence(step, auto_answers, obs=None):
    """Evidence (b): the step's prompt was already answered automatically.

    `auto_answers` is a newest-last list of non-LLM decision records
    {prompt, choice, offers, params, source} kept by the integrating host
    (`_note_success_locked`).  The record must be a forced/unique window,
    and executing the written step against THAT window must produce exactly
    the recorded choice.  Returns an evidence dict or None."""
    if not isinstance(step, dict) or step.get("op") not in ASSERT_SELECT_OPS:
        return None
    targets = OP_PROMPTS.get(step.get("op")) or ()
    recs = auto_answers if isinstance(auto_answers, (list, tuple)) else []
    for rec in reversed(list(recs)):
        if not isinstance(rec, dict):
            continue
        rp = str(rec.get("prompt") or "")
        if rp not in targets:
            continue
        src = str(rec.get("source") or "")
        if not src or src == "llm":
            continue
        roffers = rec.get("offers") if isinstance(rec.get("offers"), list) else []
        rparams = rec.get("params") if isinstance(rec.get("params"), dict) else {}
        if (src != "practice_forced_offer"
                and not select_window_forced_unique(rp, rparams, roffers)):
            continue
        try:
            rres = execute_step(step, rp, rparams, roffers, obs)
        except Exception:
            rres = None
        if not (isinstance(rres, dict) and rres.get("ok")):
            continue
        if ([str(x) for x in (rres.get("choice") or [])]
                != [str(x) for x in (rec.get("choice") or [])]):
            continue
        return {"evidence": "auto_answer", "prompt_answered": rp, "auto_source": src,
                "choice": list(rec.get("choice") or [])}
    return None


_OBS_CARD_ZONES = (("hand", 2), ("monster_zones", 4), ("spell_zones", 8),
                   ("graveyard", 16), ("banished", 32), ("extra_deck", 64))


def select_assert_obs_evidence(step, prompt, offers, obs=None, prev_obs=None):
    """Evidence (a): the engine settled a unique single-card selection without
    sending us the prompt; the observation proves the target already moved.

    Only select_card with one concrete target is verifiable from observation.
    When the CURRENT prompt is the same select family, the target must not be
    among the current offers (otherwise this is the step's own window and the
    failure is a real selector/count error -> interrupt, never skip).

    2027-01-02 tightening: the target must have MOVED since the previous
    observation (a newly observed zone).  A target that was already in hand in
    the previous observation is NOT proof of an auto-settled selection (it may
    simply be the pre-existing hand card an effect never selected) -> no skip."""
    if not isinstance(step, dict) or step.get("op") != "select_card":
        return None
    if not isinstance(obs, dict) or not isinstance(prev_obs, dict):
        return None
    # A real previous observation has the "you" side; an absent/placeholder
    # observation is no evidence at all (fail-safe: keep the interrupt).
    if not isinstance(prev_obs.get("you"), dict) or not prev_obs.get("you"):
        return None
    cnt = step.get("count", None)
    if cnt not in (None, "min", 1):
        return None
    targets = []
    for k in ("card", "card_id"):
        if k in step:
            targets.append({k: step[k]})
    nc = step.get("name_contains")
    if isinstance(nc, list):
        for x in nc:
            targets.append({"name_contains": [x]})
    names = step.get("names") if isinstance(step.get("names"), list) else []
    for nm in names:
        targets.append({"names": [nm]})
    if not targets:
        return None

    def _matches(c):
        for sel in targets:
            if "card_id" in sel and c.get("id") == sel["card_id"]:
                return True
            if "card" in sel and str(c.get("name") or "") == str(sel["card"]):
                return True
            if "name_contains" in sel and any(
                    str(x) in str(c.get("name") or "") for x in sel["name_contains"]):
                return True
            if "names" in sel:
                for e in sel["names"]:
                    if isinstance(e, int) and not isinstance(e, bool) and c.get("id") == e:
                        return True
                    if isinstance(e, str) and str(c.get("name") or "") == e:
                        return True
        return False

    if prompt in ("select_card", "select_unselect_card"):
        for o in offers or []:
            if not isinstance(o, dict):
                continue
            card = _offer_card(o)
            cid = card.get("id") if card.get("id") is not None else o.get("card_id")
            if any((("card_id" in sel and cid == sel["card_id"])
                    or ("card" in sel and str(card.get("name") or "") == str(sel["card"]))
                    or ("name_contains" in sel and any(str(x) in str(card.get("name") or "")
                                                       for x in sel["name_contains"]))
                    or ("names" in sel and any(
                        (isinstance(e, int) and not isinstance(e, bool) and cid == e)
                        or (isinstance(e, str) and str(card.get("name") or "") == e)
                        for e in sel["names"]))) for sel in targets):
                return None
    zmask = None
    if "zone" in step or "location" in step:
        zmask = card_zone_mask(step.get("zone") if "zone" in step else step.get("location"))
    you = obs.get("you") if isinstance(obs.get("you"), dict) else {}
    present = set()
    for zname, mask in _OBS_CARD_ZONES:
        for c in (you.get(zname) or []):
            if isinstance(c, dict) and _matches(c):
                present.add(mask)
    if not present:
        return None
    if zmask is not None and any(zmask & m for m in present):
        return None
    # newly observed zone since the previous observation: actual movement proof
    _you_prev = prev_obs.get("you") if isinstance(prev_obs.get("you"), dict) else {}
    before = set()
    for zname, mask in _OBS_CARD_ZONES:
        for c in (_you_prev.get(zname) or []):
            if isinstance(c, dict) and _matches(c):
                before.add(mask)
    moved = present - before
    if not moved:
        return None
    return {"evidence": "obs_result", "zones": sorted(present), "new_zones": sorted(moved)}


def _select_assert_satisfied(step, prompt, offers, obs, auto_answers, prev_obs=None):
    ev = select_assert_auto_evidence(step, auto_answers, obs)
    if ev is not None:
        return ev
    return select_assert_obs_evidence(step, prompt, offers, obs, prev_obs=prev_obs)

# 2026-12-31 minimal activation-resolution completeness.  These are the
# modeled WindBot prompts that can be emitted while an activated card/effect
# resolves (source: srvpro2 core-dryrun PROMPT_NAMES: select_card/select_chain/
# select_effect_yn/select_option/select_position/select_place/select_tribute/
# select_unselect_card/select_yesno/...).  select_card covers both
# select_card and select_unselect_card (the latter via a one-shot toggle plan);
# other prompts must be covered by a follow / auto map / explicit fallback.
RESOLUTION_COVER_OPS = frozenset(("select_card", "effect_yes", "effect_no",
                                  "option", "position", "place", "chain",
                                  "chain_pass", "activate", "announce"))
RESOLUTION_FALLBACK_MODES = frozenset(("auto", "steps", "replan"))
# 2026-12-31: summon-type actions have the same settlement requirement as an
# activate (trigger effects at the summon-success time point + opponent
# response chain + chain cleared).  One shared action -> resolution verdict.
ACTION_RESOLUTION_OPS = frozenset(("activate", "summon", "spsummon"))
# Committed game actions.  A flow with none of these only answers prompts and
# is rejected as a trivial single-step submission (single_step_flow).
COMMITTED_ACTION_OPS = frozenset(("activate", "summon", "spsummon", "set_monster",
                                  "set_spell", "reposition", "battle", "attack", "mp2",
                                  "end_battle", "end"))

# 0.7.13: pre-committed select_chain response plan (ygo-response-plan/1).
# A flow (or an LLM answer's top-level "response_policy") declares which
# optional chain windows deserve a response.  Anything not declared is
# auto-passed without an LLM call (unlisted_auto_pass) -> no per-window
# deliberation (round-07 9af3: 34 consecutive select_chain no's -> timeout).
RESPONSE_SCHEMA = "ygo-response-plan/1"
RESPONSE_MODES = ("auto_pass", "ask")
RESPONSE_ACTIONS = ("respond", "pass", "ask", "dodge", "block")
RESPONSE_TRIGGERS = (
    "any", "opponent_search", "opponent_special_summon", "opponent_monster_effect",
    "opponent_spell_trap_effect", "opponent_gy_effect", "opponent_effect_activate",
    "opponent_attack", "opponent_draw", "own_combo", "own_effect", "own_response",
    "on_targeted", "on_attack",
)
MAX_RESPONSE_WINDOWS = 40

LLM_FLOW_HINT = (
    "【flow 文件提交协议·3.0 文本】禁止在回答里内联 flow 文档：先用 flow_tool write 把 3.0 文本写入本局沙箱 "
    "data/flow_work/<sid>/<path>.flow；compile 通过后最终 JSON 附 \"flow_file\":\"<沙箱相对路径 .flow>\"（flow_path 别名；.json 文件仍可兼容输入）。"
    "【choice 可省·2027-01-01】flow-required 终稿的 choice 可省略：省略=自动从 flow 的可执行入口推导当前回答"
    "（普通 flow 取第一步；phase 锚定取锚内首步；动态 entry 取展平后缀的第一条可执行步骤；按当前 prompt/offers 映射，推导失败带行号报错）；"
    "写了=显式断言，必须与 flow 入口完全一致（不一致带行号报错）。非 flow 的应急单步仍必须写 choice。"
    "【书写层·3.0】文件直接写执行语句（activate/summon/set_monster/set_spell/reposition/select_card/effect_yes|no/option/position/place/chain/chain_pass/assert/announce/attack/battle/mp2/end_battle/end/if/while/branch/return unknown）。"
    "不要写 schema/id/deck/description/when/require，不要 steps { } 包裹，不要 repeat/note=。flow 文件是纯计划模板，不能写 resume（裸 resume 或 resume { } 都报 text_resume_dynamic_only；续写只在提交 JSON 用 resume:true+entry 动态指定起点）。"
    "解析后自动补 schema、id（.flow 文件名作 id 优先，否则内容哈希）、deck（编译/安装时取当前 deck）；没有 when/require=无条件。"
    "安装/运行条件由经验脚本（exp_script）把关，flow 只写执行计划；步骤 when / if / while / branch 是执行期分支，不是安装条件。"
    "【auto 已移除·2027-01-01】flow 文件不写 auto（写了报 text_auto_removed）；机械默认由执行层无条件处理：select_card count=min / select_option index=0 / select_position position=face_up_attack / select_place 首个合法落位 / select_yesno 默认 yes；select_effect_yn 只在没有活跃 flow 覆盖该窗口时机械默认 yes。"
    "【子 flow 与控制流·2027-01-02】def <name> { ... } 仅文件顶层（单一 phase 片段，禁 phase/end），编译成功即注册本局会话注册表；call local:<name> / call lib:<deck>/<flow_id>/<def_name> 引用执行（引用非复制、无参数；主 flow 不可被 call）。try call <ref>（可简写 try <ref>）=可选执行：真实引擎探针判不可行则跳过并记原因（带行号），不打断；any { call ...; call ... }=备选按书写顺序取第一个可行分支（1..8 个，local/lib 混用；全不可行才 interrupt→replan）；try any { ... }=可选优先级选择（有可行跑第一个，全不可行跳过）。try { ... } 可包内联块。try/any 是计划层控制节点，不能写在 chain/effect/cost 结算作用域内（text_control_scope）。compile/dryrun 有当前快照时按真实引擎探针选分支（结果 control_probe 字段）；运行期到达节点时对活快照重探，场况漂移可切换选择。小例：phase Main1 换行 try call local:optional_pop 换行 any { call lib:SkyStriker2026/x/negate_crossout; call local:negate_monster } 换行 end。"
    "【哲学】flow=意图声明；宿主可选的策略层（复盘时演进、一局内版本恒定）；引擎=事实层。"
    "【参数省略族·2026-12-31】省略=按引擎唯一合法值/经验默认/机械默认；写了=显式断言（写错带行号报错）："
    "① select_card 的 count：引擎固定数量（min=max=1，通常 1）时省略（默认 1）；多选（min<max）才写 count=min|max|N（count=min 语义保留，省略=min）；写了 N 但 N 不在引擎 [min,max] 内 → step_no_legal_mapping 带行号（不再悄悄 clamp）。"
    "② select_option/select_effect_yn/select_yesno 只有一个合法 offer（唯一 option，或只有 yes、无 no offer）→ 强制单 offer 自动结算（auto='forced_unique'），该提示本身不需要写步骤；多 offer 时 select_option 按机械默认 option 0；select_effect_yn 在活跃 flow 中由计划层主动答 no（未声明该效果），只有无 flow 覆盖的窗口才机械默认 yes。"
    "③ select_place / select_chain 窗口（己方回合以及有 active flow 的对方回合窗口）未写显式步骤时进入默认决策链：flow 显式步骤/response/phase_policy > 置信度最高且经当前剩余 flow 真实编译验证的经验脚本默认（source=exp_default，事件带 flow_default_source/script/confidence/verified_by）> 机械默认（首个合法 place / 非 forced pass 或首个 forced；source=flow_auto，flow_default_source=mechanic）。compile/dryrun 与运行期同一条链。"
    "④ 卡名（card/card_id/names）保留：它是意图与断言，不要省略；省略只针对引擎已确定的数量/唯一答案/位置/连锁。省略绝不绕过逐行动结算完整性（activate/summon/spsummon 仍需结算完成证据）。"
    "【唯一 select=assert·2027-01-02】select_card 单合法候选（min=max=1）、唯一 option、只有 yes 或只有 no 的 yn、唯一 position 可以省略步骤；写了就是断言（断言该唯一选择发生）：引擎自动结算不发提示、或提示被 forced/机械/练习层自动代答（没让 flow 消耗该步）都视为断言已满足（flow_assert outcome=pass kind=select_assert）并继续，不因 prompt_mismatch 中断；多 offer 的 select 窗口绝不跳过，写错照样带行号中断。"
    "【动作无 chain=机械 pass；未声明可选诱发=计划主动答 no·2027-01-02】activate/summon/spsummon/set_*/attack 等动作步没写 chain：该动作结算期间的 select_chain 窗口机械 pass（forced 时取首个 forced），不问 LLM。同一动作结算期引擎问 select_effect_yn（可选诱发）而 flow 没写该效果：活跃 flow 由计划层主动答 no（auto=plan_effect_no, source=flow），不是机械 yes，作者不用写 effect_no；写了 chain 但没选该效果同样答 no；无活跃 flow 覆盖的 yn 窗口才机械默认 yes。select_yesno 机械默认 yes 不变。"
    "【同卡多效果·effect=N·2027-01-02】同一张卡的多个效果按卡文序号①②③用 effect=N 选（作者主路径）：chain 卡名 effect=2 { effect { ... } } 发第②个效果——编译器按卡牌契约 effect_numbers 把序号映射到引擎 desc，自动适配 select_chain offer 与 select_effect_yn；契约缺失/序号冲突/不存在→带 1-based 行号编译错误，绝不猜 offer 顺序。desc_contains=\"desc=<数字>\" 或 index=N/offer=N 保留为专家层引擎选择器；option 只是 select_option 结算参数、不是效果选择器。中龙（91810826）：②=卡组特招 effect=2、③=战阶二速同调 effect=3；发②写 chain 91810826 effect=2 { effect { spsummon 23657016 { ... } } }；拒②只连锁③写 chain 91810826 effect=3 { effect { ... } }（引擎先问②的 yn 时计划主动答 no）；②后嵌套③写 chain 91810826 effect=2 { effect { chain 91810826 effect=3 { effect { ... } } ... } }。"
    "【效果特召宏·spsummon·2027-01-01】效果特殊召唤“我知道召哪张卡”且被召唤卡有登场诱发时，在触发它的 activate/chain 的 effect{} 内写 spsummon <card_id|完整卡名> { place … chain <同一张卡> { effect { …它自己的结算… } } }：目标选择被宏吸收、落位写块内普通 place 步骤（不写 place= 头部参数）；登场诱发的 DSL 语义是独立效果发动：chain <同一张卡> = 发动（隐含 yes），空块 {} / pass = 不发动（隐含 no）；不要写 effect_yes/effect_no，也不要写该卡的 select_effect_yn/select_yesno（`auto {}` 已移除）——编译器/执行层自动适配引擎 yn 窗口（空块=不发动，不会被机械默认 yes 激活；chain=发动，不会被机械默认 no 拦住）；特召源自己的选卡/送墓步骤留在宏外、块内只回答被召唤卡的窗口；嵌套宏只能写在 chain 的 effect 内。有当前快照的 compile/dryrun 会用真实引擎有界展开（≤8 次/4s，同一快照）；无快照仅静态预览不能提交/安装（spsummon_unverified）。旧平铺写法（特召源 effect 里平铺被召唤卡目标 select_card + effect_*/chain A，可被宏表达）会被硬拒 spsummon_legacy_flat_rejected，请按错误里的 suggestion 改写；同时触发其他卡/多目标/对手选择/泛用任意选卡不适用宏，仍写显式 select_card/place/effect_*/chain 通用写法。"
    "【行动块】header 后可跟同级 cost { } / chain 卡名 { ... } / effect { ... }（含决策步骤必须写；全自动可省略）；结算顺序=嵌套顺序（chain 内 effect 先结算，外层 effect 后）。"
    "chain 卡名 { ... } 是我方连锁（select_chain 的 chain offer）；opp chain 卡名 { ... } 是预期对手动作（编译 scope+opponent match；on_mismatch=skip|interrupt；对手 cost/effect 是假设，运行期不执行）。opp 只能加在动作头前。"
    "【阶段语义·2027-01-01】phase <name>（Draw/Standby/Main1/Battle/Main2/End，大小写不敏感，只能顶层语句序列）是瞬时转阶段声明/时间点，不是容器：转入后要做的事写成 phase 之后的平级步骤；phase X 无块=只声明转阶段、不做任何事。phase X { ... } 花括号=转入 X 之前的连锁（pre_steps；只能写 chain/chain_pass/opp chain，阶段内行动请写平级，否则报 phase_pre_stmt_invalid）。执行=等待引擎 obs.phase 确认：Draw/Standby/Main1 由引擎自动；Battle/Main2/End 在允许的 select_idle/select_battle 用 battle/mp2/end offer 转入。当前已在 X 直接确认不报错；目标阶段已过报 phase_already_passed，不能从此处转入报 phase_transition_unavailable。等待期间的中间 select_chain 由机械 pass 处理、flow 保持 active（不会因等待而中断）。"
    "phase 后的平级带卡 chain（chain 卡名 / chain 卡名 { effect {...} }）或动作 op（或 pre_steps 里的 chain）才算已承诺结构；没有 phase/end 锚的裸 chain 仍 single_step_flow 拒。链声明可省略花括号：chain 卡名（无块=只声明发动，不写显式结算步骤）、opp chain 卡名 同样可无块。行动停在结算提示仍按逐行动结算报 resolution_incomplete；return unknown 写在产生未知的 chain 的 effect{} 内最后一行。"
    "【对方回合响应 flow·2027-01-01】对方回合的实质决策（手坑/诱发/连锁响应）也必须用 flow 表达连锁栈："
    "写 chain 卡名 { effect { ... } }（要交的卡；可按连锁层写多个 chain 块），或 chain_pass（显式断言不连锁）。"
    "flow 写了的层依次执行，没写的后续连锁层自动机械 pass（不再额外询问）；flow 打完即止。只有 policy 明确 ask 的窗口才进 LLM；"
    "强制/唯一 offer 与只有 no 的窗口由确定性层直接回答。对方回合 authoring 是唯一允许顶层 chain 卡名 / chain_pass-only 短 flow 的场景"
    "（它们是显式的手坑/不连锁断言，不是纯提示回答）；己方回合的 single_step_flow 规则不变。"
    "opp phase Battle { ... }（可选参数 on_mismatch=skip|interrupt 直接写在 { 前，如 opp phase Battle on_mismatch=interrupt { ... }；不要写方括号）同样是瞬时转阶段声明：头确认=对方回合 obs.phase 命中 Battle（不再依赖 phase_enter 事件）；花括号=对手进入该阶段前我方的连锁（在之前阶段的 select_chain 窗口执行）；平级步骤=对手进入后我们的行动。示例：phase Draw 换行 chain 绚岚之见神 { effect { option 0 return unknown } }；phase 花括号内也不写 resume。"
    "【phase End / end·2027-01-01】phase End=进入结束阶段（瞬时）；end=回合真正结束（到对方回合），两者是独立步骤。只写 end（前面没有显式 phase End）=语法糖 [phase End, end]（编译器自动展开）。End 阶段行动写在 phase End 之后的平级步骤，最后写 end；只写 end 或不写 End 行动时，执行层对本回合 End 阶段己方 select_chain 机械 pass（end_declared_chain_pass，强制窗口取首个 forced）。end 不再接受花括号（旧 end { ... } 迁移为 phase End { ... } + end）；end 需要我方 End 阶段，否则报 end_not_in_end_phase。"
    "【chain 块合法内容】cost {} / effect {} / chain / opp chain / pass / 平级 place；chain 卡名 无块=只声明发动（可省略花括号）；return unknown 写在产生未知的 effect{} 最后一行（不能裸写在 chain 直接层/文件顶层/phase 直接层：text_scope_violation）。提示步骤（select_card/effect_yes/effect_no/option/position/place/announce 等）不能裸写在 chain 块内——必须包进 effect { ... }（cost 步骤写进 cost { ... }）；也不能写在顶层语句序列或 phase 块直接层，只能写在触发它的 action/chain 的 cost{}/effect{}（或这些块内的 if/while/branch）：文件头裸 select_card 会报 text_scope_violation（这是结算提示步骤，需要外层动作/结算作用域）。正例 chain 卡 { effect { option 0 } }；反例 chain 卡 { option 0 } 会报 chain_unsupported_stmt（chain 块内不支持 'option'…提示步骤请写 effect { … }），这时改语句位置而不是调括号；只有真的缺 } 才报 text_unbalanced；编译器不会自动补 }。"
    "【逐行动最小结算】每个 activate/summon/spsummon 必须各自推进到结算完成（回到 select_idle/select_battle/duel_end）：用 follow/后续步骤（或依赖执行层机械默认，`auto {}` 已移除）覆盖 select_card/option/effect_yes/no/position/place/chain 等结算提示；"
    "否则真实 dryrun 报 resolution_incomplete（带行号）。唯一合法提前结束是 return unknown（写在产生未知的行动 effect{}（或 cost{}）块内最后一条可执行语句；文件顶层/phase 直接层/chain 直接层写会报 text_scope_violation），且只有行动中已实际引入未知信息（抽卡身份/对方隐藏选择）才可截断；"
    "引入未知后运行期在下一结算提示给一次 flow_continue 续写机会。没有单独的 cut/exit op。"
    "【卡指称与消歧】优先级 card_id（密码）> card（精确卡名）> name_contains（子串列表）；card 不再做子串。"
    "可选 zone=/location=（互斥）：hand/deck/monster(4)/spell(8)/field(=场上 12)/grave(16)/banished(32)/extra(64)/field_zone(256)/pendulum(512)；注意 place zone=field 是场地魔法区 256。place 落位只用场上位置：place 序号、place（省略=机械默认）或 zone=monster column=5|6（EMZ 格）；zone=extra(64) 是额外卡组选卡区域（select_card zone=extra 用），不能用于落位。"
    "同名多张用 zone 限定或 index=N/offer=N（0 基：该步选择器+区域+文本过滤后的候选 offer 顺序；attack 先按 prefer 排序；select_card 用 index 时 count 必须为 1 或 min=1）。"
    "无限定且命中候选数超过要消耗的数量 → compile/dryrun 出 card_ref_ambiguous warning（带行号，不失败，提示加 zone/index）；运行期按 offer 顺序取第一个/前 n 个并发 flow_card_ref_ambiguous 事件。"
    "select_card [names] 是优先顺序+补足；names 元素可混写卡名字符串与整数 card_id（整数按 card_id 匹配，如 select_card [76072561] 或 [76072561, 闪刀姬=零露]）；`select_card names=` 同规则（`auto {}` 已移除）。单卡可省略列表：select_card 卡名 / select_card 76072561 等价于 [卡名]/[76072561]（多卡或优先级必须写列表；带 =/空格/括号/# 的卡名仍要双引号）。严格筛选写 card/card_id/name_contains 或 zone+index。"
    "【select_unselect_card·2027-01-01】Link 素材/SelectSubGroup 等 select_unselect_card prompt 由现有 select_card 步骤回答（不新增 op）：写 `select_card [卡名或id...] count=N zone=...`；引擎按目标卡自动逐个 toggle（u:/us:，已选多出的会取消）并在满足 min/max 后自动 finish，这个多步状态由 flow 运行时内部记账，不需要写多个步骤。候选不足/条件不满足（比如目标卡不在 offers、finishable=false 且无法满足 min）会 step_no_legal_mapping 中断→replan；不要伪造 finish。`count=0` 表示空选择（有 cancel offer 发 cancel，否则 finish）。该 prompt 属结算提示，select_card 步骤必须写在触发行动的 effect{}（cost 写 cost{}）或 follow/后续步骤里，不能文件头/顶层裸写。"
    "【续写·动态 entry（唯一渠道）】手写 resume 渠道已关闭：文本里的裸 resume 报 text_resume_dynamic_only，JSON 的 resume 元数据报 resume_dynamic_only（compile/install 都拒）。flow 文件=纯计划模板，不写 resume。续写：flow_file 指同一模板/库 ref，最终 JSON 顶层写 \"resume\":true,\"entry\":\"<定位器>\"（不复制、不改正文；模板必须不含 resume）。entry 选择器：<op> <卡名|id:<n>> [#N]（同名第 N 个）或 phase <名>；兜底 path:steps[i].follow[j] / n:<N>。"
    "entry 语义=在该步前虚拟插入 resume：entry 之前是已执行上下文（不执行、不重放），之后展平成扁平执行序列（当前块剩余→逐层出块后外层块后续→最外层新步骤）；首步必须回答当前 prompt/offers（choice 可省略由入口推导，写了必须一致）。"
    "结算中断续写（当前 prompt 是 select_card/effect_yes/option/position/place/select_unselect_card 等）时 entry 必须指向模板里能回答当前 prompt 的步骤（例如该动作 effect 内的 select_card 步）；entry 在 activate/chain/summon 的 effect/follow 内时只校验当前动作骨架：活动 flow open_actions、obs.chain、params.card、上一段回执必须能证明最内层动作仍在飞，否则 entry_skeleton_unverified/mismatch 带行号硬拒；顶层 entry（空骨架）直接通过。若当前 prompt 来自 flow 外的新动作（例如 gate-skip 后的普通单步发动），旧 flow 不应再消费它：按普通单步回答，或提交新 flow/动态 entry 指向新动作。"
    "写新计划时按完整动作写（activate 卡名 换行 effect { select_card [...] ... }）；文件头裸写 select_card/effect_yes/option/position 等结算步骤报 text_scope_violation，不要尝试用文件内 resume 保骨架。整个后缀由真实 dryrun 从当前快照校验（错位带源码行号）。"
    "【校验/工具】错误带 1-based line/column/snippet/reason/code/step/path，按行修改 → compile/dryrun → 再提交。无法紧凑表达或旧 JSON 步骤（如 repeat）用 raw {...} 逃生口。"
    "被中断/走完后继续用 flow_file 提交新计划（不要只给单步裸 choice；authoring 场景禁止裸 choice）。关键假设点写 assert id=... label=... expect=[...]（数值 {stat,cmp,value} / 卡区 {side,zone,card|card_id|name_contains,exists|count} / all/any/not）；真实 dryrun 失败 assert_failed 带行号，运行期失败/未知中断 replan。"
    "阶段规划必须产出完整 flow（不是只写 phase_policy/plan 文本）：包含要发动的卡/动作及之后所有必然后续 prompt 的步骤，每个 activate/summon/spsummon 推进到结算完成。"
    "【动态 resume·2027-01-01】库 flow 是纯计划模板（正文不写 resume；模板含 resume 元数据会被拒 resume_dynamic_only）。同一模板要在当前中断点之后继续：最终 JSON 顶层写 \"resume\":true,\"entry\":\"<定位器>\"（flow_file 仍指同一模板/库 ref；不复制不改正文）。entry 优先写动作头/步骤选择器：activate/chain/summon/select_card/phase + 卡名（或 phase 名），同名第几个写 #N；精确兜底 path:steps[i].follow[j]。entry 等价于在该步前插入裸 resume：之前是已执行上下文（不执行、不核对更早前缀），之后展平；首步必须回答当前 prompt/offers。若 entry 在 activate/chain/summon 的 effect/follow 内，只校验当前 chain/行动骨架：活动 flow 的 open_actions、obs.chain、当前 prompt 的 params.card、flow_resume_expect、本局执行回执必须能证明最内层动作仍在飞，否则 entry_skeleton_mismatch/entry_skeleton_unverified 硬拒；顶层 entry（空骨架）直接通过。resume:true 必须带 entry。完全匹配直接 library: ref 整份执行；缺卡/改步骤用 flow_tool write from_library 复制副本改 1-2 步；只换续写起点用动态 entry。先用 flow_tool compile/dryrun 传同样 resume/entry 预演（错误带 1-based 行号）。"
)


FLOW_TOOL_HINT = (
    "【flow 工作文件工具 flow_tool（flow-authoring 时可用；决策工具循环里是 flow_write/flow_read/flow_list/flow_compile/flow_dryrun/flow_delete/flow_install）】"
    "一次一个工具调用（把整个 JSON 作为回答）："
    '{"flow_tool":{"tool":"write","path":"draft.flow","mode":"replace","content":"<3.0 裸正文文本>"}} / '
    '（整文件覆盖用 replace；旧 append_steps+JSON steps 仅兼容） / '
    '{"flow_tool":"read","path":"draft.flow"} / {"flow_tool":"list"} / '
    '{"flow_tool":"delete","path":"old.flow"} / '
    '{"flow_tool":"compile","path":"draft.flow"} / {"flow_tool":"dryrun","path":"draft.flow"} → '
    '返回结构化 errors，带 1-based 行号 line、出错片段 snippet、原因 reason 以及 step/path → 按行改文件 → 再 compile → '
    '{"flow_tool":"install","path":"draft.flow"} 或最终答案附 "flow_file":"draft.flow"。'
    "文件存 data/flow_work/<sid>/ 持久复用（跨回合可见，复盘也能读到）；新草稿写 .flow（3.0 裸正文，自动识别文本）；.json 仍可作兼容输入。"
    "写前先 flow_tool list/read 查看本局已有草稿并复用/增量修改（同一文件可反复 compile）；被打回重试或 fallback 后重新进入 authoring 时，沙箱里的旧草稿仍在，不要无视已有文件从零重写。"
    "路径只允许沙箱内相对 .json/.md/.flow，禁止 ../、绝对路径与盘符。"
    "【子 flow/控制流·2027-01-02】def 顶层定义（编译成功注册本局）+ call local:<name> / call lib:<deck>/<flow_id>/<def_name> 引用；try call <ref> 可选（引擎判不可行跳过记原因）、any { call ...; call ... } 备选挑一（1..8，顺序=优先级，全不可行中断）、try any { ... } 组合、try { ... } 内联块；try/any 不进 chain/effect/cost 结算作用域。有快照的 compile/dryrun 用真实引擎探针选分支（control_probe/control_selections 字段，预算 ≤8 次/4s 每节点），错误带 1-based 行号。"
    "【省略与默认链】select_card 省略 count = 引擎固定数量（多选写 count=min|max|N；写了但超出 [min,max] 带行号失败）；单卡糖：select_card 卡名 / select_card 76072561 等价于 select_card [卡名]/[76072561]（单卡可省列表，多卡/优先级必须写 [..]；带 = 等特殊字符的卡名要加双引号）；唯一 option / 只有 yes 的 effect_yn|yesno 自动结算、无需步骤（`auto {}` 已移除，机械默认由执行层无条件处理）；未写 place/己方 chain 时：集成方可选提供的默认候选（经同一 dryrun 编译验证，source=exp_default）> 机械默认（source=flow_auto）；compile/dryrun 的 default_chain 字段列出每次接管的 script/confidence/verified_by/尝试次数。"
    "【效果特召宏·spsummon·2027-01-01】效果特殊召唤“我知道召哪张卡”且被召唤卡有登场诱发时，在触发它的 activate/chain 的 effect{} 内写 spsummon <card_id|完整卡名> { place … chain <同一张卡> { effect { …它自己的结算… } } }：目标选择被宏吸收、落位写块内普通 place 步骤（不写 place= 头部参数）；登场诱发的 DSL 语义是独立效果发动：chain <同一张卡> = 发动（隐含 yes），空块 {} / pass = 不发动（隐含 no）；不要写 effect_yes/effect_no，也不要写该卡的 select_effect_yn/select_yesno（`auto {}` 已移除）——编译器/执行层自动适配引擎 yn 窗口（空块=不发动，不会被机械默认 yes 激活；chain=发动，不会被机械默认 no 拦住）；特召源自己的选卡/送墓步骤留在宏外、块内只回答被召唤卡的窗口；嵌套宏只能写在 chain 的 effect 内。有当前快照的 compile/dryrun 会用真实引擎有界展开（≤8 次/4s，同一快照）；无快照仅静态预览不能提交/安装（spsummon_unverified）。旧平铺写法（特召源 effect 里平铺被召唤卡目标 select_card + effect_*/chain A，可被宏表达）会被硬拒 spsummon_legacy_flat_rejected，请按错误里的 suggestion 改写；同时触发其他卡/多目标/对手选择/泛用任意选卡不适用宏，仍写显式 select_card/place/effect_*/chain 通用写法。"
    "【卡牌契约·2027-01-01】写卡前/遇到连锁卡可用 flow_tool card_info 查契约：{\"flow_tool\":{\"tool\":\"card_info\",\"card\":\"卡名\"}}（也接受 id 密码）；返回 cost 是否选卡、effect 结算会问的 select_card/option/yes-no 顺序与候选范围、触发时点、校准状态；authoring 提示会附当前卡组核心卡紧凑摘要。"
    "【留存 flow 只读+无注入】{\"flow_tool\":{\"tool\":\"library_list\"}} / {\"flow_tool\":{\"tool\":\"library_read\",\"ref\":\"library:<deck>/<id>\"}} 可读宿主/内置资产与当前 flow 库；执行留存 flow 必须显式提交 flow_file=\"library:<deck>\" 或 \"library:<deck>/<id>\"。"
    "没有卡组默认 flow 的自动安装/注入：不写 chain/chain_pass 时己方 select_chain 窗口走机械默认（非 forced pass / 首个 forced），不会替你连锁；combo 要自己写 chain 并把连锁卡自己的结算选择写全（如交闪上连锁连刀：先写连刀自己送墓场上卡的 select_card，再用 spsummon <闪刀姬卡号> { place … chain <同一卡号> { effect { ... } } } 写效果特召与被召唤卡触发结算；不发动其可选登场诱发用空块）。"
    "【唯一 select=assert / 动作无 chain / 未声明 yn·2027-01-02】唯一/forced 窗口的 select 步骤可省；写了=断言，引擎自动结算或被 forced/机械/练习层代答都视为已满足并继续（多 offer 绝不跳过）。动作步没写 chain → 结算期 select_chain 机械 pass，不问 LLM；select_effect_yn 未声明的可选诱发由活跃 flow 主动答 no（auto=plan_effect_no；无 flow 覆盖时才机械默认 yes）；select_yesno 默认 yes 不变。同一张卡多个效果用 effect=N（卡文序号①②③，如 chain 91810826 effect=2）指定；desc_contains=\"desc=<数字>\" 或 index=N 降为专家层引擎选择器；option 不是效果选择器；特招宏吸收 yn（作者不写 effect_yes/no）。"
    "对方回合的 chain/chain_pass 必须写进 flow（对方回合窗口同样遵循 flow > policy/response/phase plan > 机械 pass/forced-first 的顺序；写了什么打什么，没写的层自动 pass）。"
    "【flow_tool·动态 entry】{\"flow_tool\":{\"tool\":\"compile\"|\"dryrun\"|\"install\",\"path\":\"xxx.flow\",\"resume\":true,\"entry\":\"activate 卡名#1\"}} 可预演同一模板的动态续写（模板文件本身不含 resume；手写 resume 文件会被拒 text_resume_dynamic_only）；结果带 resume_entry{entry_resolved,skeleton,skeleton_verified,evidence,suffix_verified}，错误带行号。write 仍用 from_library/library_ref 复制副本（库模板只读）；compile/dryrun 不写库；最终提交仍用 flow_file + resume/entry。"
    "【flow_tool·write 示例·from_library】{\"flow_tool\":{\"tool\":\"write\",\"path\":\"copy.flow\",\"from_library\":\"library:<deck>/<id>\"}}（不写 content：把库正文复制到沙箱，再只改缺失卡 1-2 步；别名 library_ref/copy/copy_from 同义；直接写 content 也可）。"
    "【书写 skill·ygo-flow-dsl】主册随 flow_authoring 自动注入；完整语法/动作连锁/控制流/resume+entry/资产复用/真实排错见分册，按需在最终 JSON 附 \"load_skill\":\"ygo-flow-dsl-syntax\"（或 -actions / -control / -resume / -assets / -troubleshooting；下一轮注入；本次仍须给合法 flow_file）。卡指称优先写 card_id（数字密码，从 observation 的 id / 卡牌契约 / card_info 取）；用卡名时特殊字符（=、空格、括号、#）必须加双引号；select_card 的 names= 也接受整数 card_id（整数按 card_id 匹配；`auto {}` 已移除）；当前 prompt 是 select_unselect_card 时仍写 select_card（一次性目标选择，运行时自动 toggle→finish）。"
)


class FlowError(Exception):
    def __init__(self, errors):
        if isinstance(errors, str):
            errors = [errors]
        self.errors = [str(e)[:300] for e in errors]
        Exception.__init__(self, "; ".join(self.errors[:8])[:800])


class CardDB:
    """Read-only view of WindBot cards.cdb (datas + texts), with a small cache."""

    def __init__(self, path):
        self.path = path
        self._cache = {}

    def _connect(self):
        uri = "file:" + str(self.path).replace("\\", "/") + "?mode=ro"
        return sqlite3.connect(uri, uri=True, timeout=5)

    def get(self, cid):
        try:
            cid = int(cid)
        except (TypeError, ValueError):
            return None
        if cid in self._cache:
            return self._cache[cid]
        info = None
        try:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT d.id, t.name, d.type, d.atk, d.def, d.level "
                    "FROM datas d LEFT JOIN texts t ON t.id = d.id WHERE d.id = ?",
                    (cid,)).fetchone()
            finally:
                conn.close()
            if row:
                info = {"id": int(row[0]), "name": row[1] or "", "type": int(row[2] or 0),
                        "atk": row[3], "def": row[4], "level": row[5]}
        except Exception:
            info = None
        self._cache[cid] = info
        return info

    def by_name(self, name):
        if not isinstance(name, str) or not name:
            return None
        try:
            conn = self._connect()
            try:
                row = conn.execute("SELECT id FROM texts WHERE name = ? LIMIT 1",
                                   (name,)).fetchone()
            finally:
                conn.close()
        except Exception:
            return None
        return self.get(row[0]) if row else None

    def by_name_all(self, name):
        """All cards whose exact name is *name* (ambiguity detection for meta)."""
        if not isinstance(name, str) or not name:
            return []
        try:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT id FROM texts WHERE name = ?",
                                    (name,)).fetchall()
            finally:
                conn.close()
        except Exception:
            return []
        out = []
        for row in rows or []:
            info = self.get(row[0])
            if info:
                out.append(info)
        return out


def type_tokens(raw_type):
    raw = int(raw_type or 0)
    out = []
    for bit, name in ((T_MONSTER, "monster"), (T_SPELL, "spell"), (T_TRAP, "trap"),
                      (T_FUSION, "fusion"), (T_RITUAL, "ritual"), (T_SYNCHRO, "synchro"),
                      (T_XYZ, "xyz"), (T_LINK, "link"), (T_SP_SUMMON, "spsummon_only")):
        if raw & bit:
            out.append(name)
    return out


# ----------------------------------------------------------------------
# Static validation (write-time)
# ----------------------------------------------------------------------
def _validate_when(when, where, errors):
    if when is None:
        return
    if not isinstance(when, dict):
        errors.append(where + " must be an object")
        return
    for k, v in when.items():
        if k not in STATE_CONDITIONS:
            errors.append(where + " has unsupported condition " + str(k))
            continue
        if k == "turn_player":
            if v not in ("you", "opponent"):
                errors.append(where + ".turn_player must be you/opponent")
        elif k in ("phase_in", "you_gy_names_any", "you_gy_spell_names_any",
                   "you_hand_names_any", "you_hand_names_all", "you_extra_names_any",
                   "you_field_names_any", "opponent_field_names_any",
                   "opponent_gy_names_any"):
            if not isinstance(v, list) or not v or not all(isinstance(x, str) for x in v):
                errors.append(where + "." + k + " must be a non-empty list of strings")
        elif k in ("you_field_empty", "opponent_field_empty", "chain_empty",
                   "you_main_monster_empty", "opponent_main_monster_empty",
                   "opponent_wall_monster", "opponent_nonwall_monster"):
            if not isinstance(v, bool):
                errors.append(where + "." + k + " must be a bool")
        else:
            if isinstance(v, bool) or not isinstance(v, int):
                errors.append(where + "." + k + " must be an int")


_CARD_FIELDS = ("card", "card_id", "name_contains", "text_contains")


# ----------------------------------------------------------------------
# 2027-01-01 injection framework T1: flow meta (document header comments)
# ----------------------------------------------------------------------
def flow_meta(doc):
    """Canonical meta object of a flow doc (None when untagged/legacy)."""
    if isinstance(doc, dict) and isinstance(doc.get("meta"), dict) and doc.get("meta"):
        return doc.get("meta")
    return None


def _card_db_lookup_name(card_db, name):
    hits = []
    try:
        if hasattr(card_db, "by_name_all"):
            hits = card_db.by_name_all(name) or []
        else:
            info = card_db.by_name(name)
            if info:
                hits = [info]
    except Exception:
        hits = []
    return hits


def normalize_flow_meta_cards(meta, card_db=None):
    """Resolve meta.cards names to card ids in place; return unresolved items.

    Canonical meta stores only int card ids.  Names without a card_db (work
    sandbox parse) stay strings and are resolved at validation time; compile
    calls this before hashing so the sha covers the canonical meta.
    """
    unresolved = []
    if not isinstance(meta, dict):
        return unresolved
    meta.setdefault("schema", FLOW_META_SCHEMA)
    cards = meta.get("cards")
    if not isinstance(cards, list):
        return unresolved
    out = []
    for i, c in enumerate(cards):
        if isinstance(c, bool):
            out.append(c)
            continue
        if isinstance(c, int):
            out.append(c)
            continue
        if isinstance(c, str):
            s = c.strip()
            if re.fullmatch(r"[0-9]+", s or ""):
                out.append(int(s))
                continue
            if card_db is not None:
                hits = _card_db_lookup_name(card_db, s)
                if len(hits) == 1 and hits[0].get("id") is not None:
                    out.append(int(hits[0].get("id")))
                    continue
                unresolved.append({"index": i, "name": s, "hits": len(hits)})
                out.append(c)
                continue
            out.append(s)
            continue
        unresolved.append({"index": i, "name": str(c), "hits": 0})
        out.append(c)
    meta["cards"] = out
    return unresolved


def validate_flow_meta(meta, card_db=None, strict=False, axes=None):
    """Validate optional flow meta (ygo-flow-meta/1); returns error strings.

    strict=True requires meta to be present (used by migration/check tooling);
    the duel-time/promotion path is soft (user ruling: untagged flows stay
    valid, header metadata is consumed when present).
    """
    errors = []
    if meta is None or meta == {}:
        if strict:
            errors.append("meta_required: flow 缺少头注释 meta（@intent/@cards/@kind/@requires）；"
                          "新资产建议写全，旧/untagged 资产仍可加载")
        return errors
    if not isinstance(meta, dict):
        return ["flow_meta_invalid: meta must be an object"]
    for k in meta:
        if not isinstance(k, str):
            errors.append("meta: non-string key %r" % (k,))
            continue
        if k in FLOW_META_KEYS or k.startswith("x_"):
            continue
        errors.append("meta.%s: unknown field (allowed: %s, x_*)" % (
            k, ", ".join(FLOW_META_KEYS)))
    sch = meta.get("schema")
    if sch is not None and sch != FLOW_META_SCHEMA:
        errors.append("meta.schema must be %r" % FLOW_META_SCHEMA)
    # a present meta must carry the core fields (softness only governs whether
    # meta may be absent at all)
    for k in ("intent", "kind", "requires"):
        if k not in meta or meta.get(k) in (None, ""):
            errors.append("meta.%s: required field is missing" % k)
    intent = meta.get("intent")
    if intent is not None:
        if not isinstance(intent, str):
            errors.append("meta.intent must be a string")
        elif not (1 <= len(intent) <= 400):
            errors.append("meta.intent must be 1..400 chars (got %d)" % len(intent))
    req = meta.get("requires")
    if req is not None:
        if not isinstance(req, str):
            errors.append("meta.requires must be a string")
        elif not (1 <= len(req) <= 600):
            errors.append("meta.requires must be 1..600 chars (got %d)" % len(req))
    kind = meta.get("kind")
    if kind is not None and kind not in FLOW_META_KINDS:
        errors.append("meta.kind invalid: %r (allowed: %s)" % (
            kind, " | ".join(FLOW_META_KINDS)))
    cards = meta.get("cards")
    if cards is None:
        cards = []
    if not isinstance(cards, list):
        errors.append("meta.cards must be a list of card ids")
        cards = []
    if len(cards) > 24:
        errors.append("meta.cards: at most 24 cards (got %d)" % len(cards))
    if not cards and kind in ("card_template", "response"):
        errors.append("meta.cards: required non-empty for kind=%s (at least one "
                      "associated card id)" % kind)
    if card_db is not None:
        unresolved = normalize_flow_meta_cards(meta, card_db)
        for u in unresolved:
            if u.get("hits", 0) > 1:
                errors.append("meta.cards[%s]: ambiguous card name %r" % (
                    u.get("index"), u.get("name")))
            else:
                errors.append("meta.cards[%s]: unknown card name %r (use a card id "
                              "or an exact cards.cdb name)" % (u.get("index"), u.get("name")))
        cards = meta.get("cards") if isinstance(meta.get("cards"), list) else cards
    for i, c in enumerate(cards):
        if isinstance(c, bool):
            errors.append("meta.cards[%d] must be a card id (int)" % i)
        elif isinstance(c, int):
            if card_db is not None:
                info = None
                try:
                    info = card_db.get(c)
                except Exception:
                    info = None
                if not info:
                    errors.append("meta.cards[%d]: card id %s not in cards.cdb" % (i, c))
        elif isinstance(c, str):
            # names are accepted only when unresolved (no card_db); with a db
            # they were normalized above and unknown ones already reported.
            if card_db is not None:
                errors.append("meta.cards[%d]: unresolved card name %r" % (i, c))
            elif not re.fullmatch(r"[0-9]+|[^\n]{1,80}", c):
                errors.append("meta.cards[%d]: invalid card reference %r" % (i, c))
        else:
            errors.append("meta.cards[%d] must be a card id (int) or name" % i)
    axis = meta.get("axis")
    if axis is not None:
        if not isinstance(axis, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,63}", axis):
            errors.append("meta.axis: invalid axis id %r" % (axis,))
        elif isinstance(axes, (list, tuple, set)) and axis not in axes:
            errors.append("meta.axis: %r is not a registered axis" % axis)
    if "when" in meta:
        w = meta.get("when")
        if not isinstance(w, dict):
            errors.append("meta.when must be an object")
        else:
            _validate_when(w, "meta.when", errors)
    slots = meta.get("slots")
    if slots is not None:
        if not isinstance(slots, list):
            errors.append("meta.slots must be a list")
        else:
            for i, sl in enumerate(slots):
                if not isinstance(sl, dict):
                    errors.append("meta.slots[%d] must be an object" % i)
                    continue
                for k in sl:
                    if k not in ("name", "kind", "description", "default", "cards",
                                 "required"):
                        errors.append("meta.slots[%d].%s: unknown slot field" % (i, k))
                if not isinstance(sl.get("name"), str) or not sl.get("name"):
                    errors.append("meta.slots[%d].name required" % i)
    return errors


def slot_placeholder_errors(doc):
    """Fail-closed on slot placeholders in the body (v1 has no slot binding)."""
    errors = []

    def walk(v, path):
        if isinstance(v, dict):
            for k, x in v.items():
                if k == "meta":
                    continue
                walk(x, path + "." + str(k) if path else str(k))
        elif isinstance(v, list):
            for i, x in enumerate(v):
                walk(x, "%s[%d]" % (path, i))
        elif isinstance(v, str):
            if "{{" in v or "}}" in v or "${" in v:
                errors.append(path + ": flow_meta_slots_unimplemented: 正文含槽位占位符 %r；"
                              "v1 不支持参数化槽位，请写明确卡名/卡号（槽位只写在 @requires 文本里）"
                              % v[:80])
    walk(doc.get("steps") if isinstance(doc, dict) else None, "steps")
    return errors

# 2026-12-31 card-reference disambiguation.  A card reference is resolved in
# this priority order: card_id (password) > card (exact name) > name_contains.
# A step may further narrow matching offers with zone/location (engine
# location) and finally pick a 0-based offer ordinal with index/offer.
CARD_REF_OPS = frozenset(("activate", "chain", "summon", "spsummon", "set_monster",
                          "set_spell", "reposition", "attack", "select_card"))
CARD_DISAMBIG_FIELDS = ("zone", "location", "index", "offer")
CARD_ZONE_ALIASES = {
    "deck": 1, "hand": 2,
    "monster": 4, "monster_zone": 4, "monster_zones": 4, "mzone": 4,
    "spell": 8, "spell_zone": 8, "spell_zones": 8, "szone": 8, "spell_trap": 8,
    "field": 12, "on_field": 12, "onfield": 12,
    "grave": 16, "graveyard": 16, "gy": 16,
    "banished": 32, "banish": 32, "removed": 32,
    "extra": 64, "extra_deck": 64, "extra_zone": 64,
    "field_zone": 256, "fzone": 256,
    "pendulum": 512, "pendulum_zone": 512, "pzone": 512,
}
CARD_ZONE_VALUES = frozenset((1, 2, 4, 8, 12, 16, 32, 64, 256, 512))


def card_zone_mask(value):
    """Map a card-zone selector to an engine location mask, or None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value in CARD_ZONE_VALUES else None
    if isinstance(value, str):
        k = value.strip().lower()
        if k in CARD_ZONE_ALIASES:
            return CARD_ZONE_ALIASES[k]
        if k.isdigit():
            n = int(k)
            return n if n in CARD_ZONE_VALUES else None
    return None


def _validate_card_disambig(step, op, w, errors):
    if op not in CARD_REF_OPS:
        return
    if "zone" in step and "location" in step:
        errors.append(w + ": zone and location are aliases; use only one")
    for key in ("zone", "location"):
        if key in step and card_zone_mask(step.get(key)) is None:
            errors.append(w + "." + key + " must be a card zone (hand/field/grave/deck/extra/"
                          "banished/monster/spell/field_zone/pendulum) or an engine location int")
    if "index" in step and "offer" in step:
        errors.append(w + ": index and offer are aliases; use only one")
    for key in ("index", "offer"):
        if key in step:
            v = step.get(key)
            if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                errors.append(w + "." + key + " must be a non-negative int (0-based offer ordinal)")
    if "name_contains" in step:
        nc = step.get("name_contains")
        if not isinstance(nc, list) or not nc or any(not isinstance(x, str) or not x for x in nc):
            errors.append(w + ".name_contains must be a non-empty list of non-empty strings")


def _step_offer_index(step):
    for key in ("index", "offer"):
        v = step.get(key) if isinstance(step, dict) else None
        if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
            return v
    return None


def _obs_offer_zones(o, obs):
    """Best-effort live zone resolution from the observation (offers built by
    ExternalPilot carry no location): match controller/id/seq against the
    visible side zones.  Returns a set of engine location masks."""
    if not isinstance(obs, dict):
        return set()
    card = o.get("card") if isinstance(o.get("card"), dict) else {}
    cid = card.get("id") if card.get("id") is not None else o.get("card_id")
    seq = card.get("seq")
    name = card.get("name")
    ctrl = card.get("controller")
    sides = [ctrl] if ctrl in ("you", "opponent") else ["you", "opponent"]
    out = set()
    for side in sides:
        d = obs.get(side)
        if not isinstance(d, dict):
            continue
        for key, mask in (("hand", 2), ("monster_zones", 4), ("spell_zones", 8),
                          ("graveyard", 16), ("banished", 32), ("extra_deck", 64)):
            arr = d.get(key)
            if not isinstance(arr, list):
                continue
            for c in arr:
                if not isinstance(c, dict):
                    continue
                ccid = c.get("id")
                if cid is not None and ccid is not None and ccid != cid:
                    continue
                if cid is None:
                    if not name or c.get("name") != name:
                        continue
                if seq is not None and c.get("seq") is not None and c.get("seq") != seq:
                    continue
                out.add(mask)
                break
    return out


def card_offer_zones(o, obs=None):
    """Engine locations of an offer's card (explicit location first, then obs)."""
    if not isinstance(o, dict):
        return set()
    card = o.get("card") if isinstance(o.get("card"), dict) else {}
    for holder in (o, card):
        loc = holder.get("location")
        if isinstance(loc, int) and not isinstance(loc, bool):
            return {loc}
    return _obs_offer_zones(o, obs)


def zone_filter_matches(o, step, obs=None):
    """True when the step's zone/location filter accepts this offer."""
    sel = step.get("zone") if isinstance(step, dict) else None
    if sel is None and isinstance(step, dict):
        sel = step.get("location")
    if sel is None:
        return True
    mask = card_zone_mask(sel)
    if mask is None:
        return False
    return any((z & mask) for z in card_offer_zones(o, obs))


def _has_card_selector(step):
    if not isinstance(step, dict):
        return False
    if step.get("card_id") is not None:
        return True
    if isinstance(step.get("card"), str) and step.get("card") not in ("", "any"):
        return True
    if isinstance(step.get("name_contains"), list) and step.get("name_contains"):
        return True
    if isinstance(step.get("names"), list) and step.get("names"):
        return True
    if step.get("text_contains") or step.get("desc_contains"):
        return True
    return False


def _ambiguity_warning(step, prompt, cands, want, obs=None, kind="card"):
    """Warning for a card step that matches more offers than it will consume."""
    if not isinstance(step, dict) or _step_offer_index(step) is not None:
        return None
    if not _has_card_selector(step):
        return None
    try:
        want = int(want)
    except Exception:
        want = 1
    if len(cands) <= max(1, want):
        return None
    shown = []
    for o in cands[:6]:
        nm = _offer_name(o) or "?"
        zs = sorted(card_offer_zones(o, obs))
        _dsc = o.get("desc")
        shown.append("%s(%s)" % (nm, o.get("id"))
                     + ("[%s]" % ",".join(str(z) for z in zs) if zs else "")
                     + (" desc=%s" % _dsc if _dsc is not None else ""))
    # 2027-01-02 chain-effect identity: the SAME card can offer several
    # activatable effects (different desc) in one select_chain window.  Say so
    # explicitly and teach the real selectors instead of only 'same name'.
    _by_card = {}
    for o in cands:
        _key = (str(_offer_card_id(o)), str(_offer_name(o)))
        _by_card.setdefault(_key, set()).add(str(o.get("desc")))
    _same_card_multi = any(len(v) > 1 for v in _by_card.values())
    if _same_card_multi and (prompt == "select_chain" or kind == "chain"):
        _msg = ("同一张卡有多个可发动效果（%d 个 offer，desc 不同）：%s；"
                "请用 chain 卡名 effect=N（N=卡文效果序号①②③，见卡契约/flow_tool card_info）"
                "指定要发动的效果；专家层可用 desc_contains=\"desc=<数字>\" 或 index=N/offer=N"
                "（0 基 offer 序号）；option 只用于 select_option 结算参数、不是效果选择器；"
                "select_effect_yn 由计划驱动（选了该效果=yes，未选=no）"
                % (len(cands), "、".join(shown)))
    else:
        _msg = ("卡指称命中 %d 个 offer（需要 %d 个）：%s；未写 zone/location 或 index/offer，"
                "按 offer 顺序取前 %d 个。同名多张请加 zone=hand/field/grave... "
                "或 index=N（0 基 offer 序号）消歧；同一张卡的多个可发动效果"
                "（select_chain）用 chain 卡名 effect=N（卡文序号①②③）或专家层"
                "desc_contains=\"desc=<数字>\"/index=N 指定"
                % (len(cands), want, "、".join(shown), want))
    _cands = []
    for o in cands[:8]:
        _c = {"id": str(o.get("id"))}
        if o.get("desc") is not None:
            _c["desc"] = o.get("desc")
        _cands.append(_c)
    return {"code": "card_ref_ambiguous", "kind": kind, "message": _msg,
            "prompt": prompt, "candidates": [str(o.get("id")) for o in cands[:8]],
            "candidates_detail": _cands}
OP_EXTRA_FIELDS = {
    "attack": ("prefer", "direct_only"),
    "activate": ("desc_contains",),
    "select_card": ("names", "count", "hint_name"),
    "option": ("index",),
    "position": ("position",),
    # 2026-12-31 explicit select_place choice.  place = 0-based place-offer
    # ordinal; zone/location + column/sequence + player filter the offer labels
    # (选择区域 玩家N 位置L 格S); places = multi-select list of such selectors.
    "place": ("place", "places", "zone", "location", "column", "sequence", "player"),
    # 2027-01-02: effect=N = 1-based card-text effect ordinal (①②③), resolved
    # through the card contract's effect_numbers -> engine desc.  Keep
    # desc_contains/index as expert engine-layer selectors.
    "chain": ("desc_contains", "effect"),
}


def obs_card_ids(obs):
    """我方当前观测里已知的卡号（手牌/场上/墓地/额外卡组）。

    静态校验的“卡属于当前可用池”不能只看 .ydk 卡组名册：场景固定起手
    （如练习局注入的天声的服从）、被效果加入手牌/放到场上的卡同样合法。
    真实 OCGCORE 快照推演仍是步骤合法性的最终权威。
    """
    ids = set()
    if not isinstance(obs, dict):
        return ids
    you = obs.get("you")
    if not isinstance(you, dict):
        return ids
    for key in ("hand", "monster_zones", "spell_zones", "graveyard",
                "extra_deck", "banished", "deck"):
        for card in (you.get(key) or []):
            if not isinstance(card, dict):
                continue
            cid = card.get("id")
            if isinstance(cid, int) and not isinstance(cid, bool):
                ids.add(cid)
    return ids


def _check_card_ref(step, where, ctx, errors):
    card_db = ctx.get("card_db")
    deck_ids = ctx.get("deck_ids")
    cid = step.get("card_id")
    name = step.get("card")
    info = None
    if cid is not None:
        if isinstance(cid, bool) or not isinstance(cid, int):
            errors.append(where + ".card_id must be an int")
            return None
        if card_db is not None:
            info = card_db.get(cid)
            if info is None:
                errors.append(where + ".card_id %s is not in cards.cdb" % cid)
        if deck_ids is not None and cid not in deck_ids:
            errors.append(where + ".card_id %s is not in the current deck" % cid)
        if isinstance(name, str) and name != "any" and info is not None and info.get("name") != name:
            errors.append(where + ".card says %r but card_id %s is %r" % (name, cid, info.get("name")))
    elif isinstance(name, str) and name != "any":
        if card_db is not None:
            info = card_db.by_name(name)
            if info is None:
                errors.append(where + ".card %r is not in cards.cdb" % name)
            elif deck_ids is not None and info.get("id") not in deck_ids:
                errors.append(where + ".card %r (id %s) is not in the current deck" % (name, info.get("id")))
    elif name is not None and not isinstance(name, str):
        errors.append(where + ".card must be a string or \"any\"")
    return info


def _check_step_types(op, info, where, errors):
    if info is None:
        return
    raw = int(info.get("type") or 0)
    t = type_tokens(raw)
    if op == "summon":
        if not (raw & T_MONSTER):
            errors.append(where + ": summon needs a monster, card is " + "/".join(t))
        elif raw & NOT_NORMAL_SUMMONABLE:
            errors.append(where + ": card is not normal summonable (" + "/".join(t) + "); use spsummon or the summoning effect")
    elif op in ("spsummon", "set_monster", "attack"):
        if not (raw & T_MONSTER):
            errors.append(where + ": " + op + " needs a monster, card is " + "/".join(t))
    elif op == "set_spell":
        if not (raw & (T_SPELL | T_TRAP)):
            errors.append(where + ": set_spell needs a spell/trap, card is " + "/".join(t))
    elif op in ("activate", "chain"):
        if not (raw & (T_MONSTER | T_SPELL | T_TRAP)):
            errors.append(where + ": " + op + " needs a card with an effect")


def _validate_assert_value(v, where, errors):
    if isinstance(v, bool):
        errors.append(where + " must be an int or a stat reference")
        return
    if isinstance(v, int):
        return
    if isinstance(v, dict):
        for k in v:
            if k not in ("stat", "at"):
                errors.append(where + ": field %r not allowed for a value ref" % (k,))
        if v.get("stat") not in ASSERT_BASE_STATS:
            errors.append(where + ".stat must be a base assert stat (no _delta)")
        if "at" in v and v.get("at") != "flow_start":
            errors.append(where + ".at must be 'flow_start' when present")
        return
    errors.append(where + ' must be an int or a {"stat":...,"at":"flow_start"} ref')


def _validate_assert_predicate(pred, where, ctx, errors, depth=0):
    if depth > ASSERT_MAX_DEPTH:
        errors.append(where + ": assertion nesting deeper than %d" % ASSERT_MAX_DEPTH)
        return
    if not isinstance(pred, dict):
        errors.append(where + " must be an object")
        return
    keys = set(k for k in pred if k != "note")
    groups = [k for k in ("all", "any", "not") if k in pred]
    if groups:
        if len(groups) != 1 or len(keys) != 1:
            errors.append(where + ": a group predicate needs exactly one of all/any/not (plus optional note)")
        for k in ("all", "any"):
            if k not in pred:
                continue
            if not isinstance(pred[k], list) or not pred[k]:
                errors.append(where + "." + k + " must be a non-empty list")
            else:
                for i, x in enumerate(pred[k]):
                    _validate_assert_predicate(x, "%s.%s[%d]" % (where, k, i), ctx, errors, depth + 1)
        if "not" in pred:
            _validate_assert_predicate(pred["not"], where + ".not", ctx, errors, depth + 1)
        return
    if "stat" in pred:
        for k in sorted(keys - set(("stat", "cmp", "value"))):
            errors.append(where + ": field %r not allowed for a numeric predicate" % (k,))
        if pred.get("stat") not in ASSERT_STATS:
            errors.append(where + ".stat is not a known assert stat")
        if pred.get("cmp") not in ASSERT_CMPS:
            errors.append(where + ".cmp must be one of " + "/".join(ASSERT_CMPS))
        if "value" not in pred:
            errors.append(where + ".value is required")
        else:
            _validate_assert_value(pred.get("value"), where + ".value", errors)
        return
    if "zone" in pred or "side" in pred:
        for k in sorted(keys - set(("side", "zone", "card", "card_id", "name_contains",
                                    "position", "exists", "count"))):
            errors.append(where + ": field %r not allowed for a card predicate" % (k,))
        if pred.get("side") not in ASSERT_SIDES:
            errors.append(where + ".side must be you/opponent")
        if pred.get("zone") not in ASSERT_ZONES:
            errors.append(where + ".zone must be one of " + "/".join(ASSERT_ZONES))
        sel = [k for k in ("card", "card_id", "name_contains") if k in pred]
        if len(sel) > 1:
            errors.append(where + ": card/card_id/name_contains are mutually exclusive")
        if "card" in pred:
            if pred.get("card") == "any" or not isinstance(pred.get("card"), str) or not pred.get("card"):
                errors.append(where + ".card must be a non-empty card name")
            else:
                _cctx = dict(ctx)
                _cctx["deck_ids"] = None
                _check_card_ref(pred, where, _cctx, errors)
        if "card_id" in pred:
            _cctx = dict(ctx)
            _cctx["deck_ids"] = None
            _check_card_ref(pred, where, _cctx, errors)
        if "name_contains" in pred:
            nc = pred.get("name_contains")
            if not isinstance(nc, list) or not nc or not all(isinstance(x, str) and x for x in nc):
                errors.append(where + ".name_contains must be a non-empty list of non-empty strings")
        if "position" in pred:
            if pred.get("position") not in ASSERT_POSITIONS:
                errors.append(where + ".position is not a known position")
            if pred.get("zone") not in ("monster_zones", "field"):
                errors.append(where + ".position is only allowed for monster_zones/field")
        if "exists" in pred and not isinstance(pred.get("exists"), bool):
            errors.append(where + ".exists must be a bool")
        if "count" in pred:
            if "exists" in pred:
                errors.append(where + ": exists and count are mutually exclusive")
            cnt = pred.get("count")
            if not isinstance(cnt, dict):
                errors.append(where + ".count must be an object {cmp,value}")
            else:
                for k in cnt:
                    if k not in ("cmp", "value"):
                        errors.append(where + ".count: field %r not allowed" % (k,))
                if cnt.get("cmp") not in ASSERT_CMPS:
                    errors.append(where + ".count.cmp must be one of " + "/".join(ASSERT_CMPS))
                v = cnt.get("value")
                if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                    errors.append(where + ".count.value must be a non-negative int")
        return
    errors.append(where + ": predicate must be numeric (stat), card (side+zone), or a group (all/any/not)")


def _validate_assert_step(step, where, ctx, errors):
    exp = step.get("expect")
    if not isinstance(exp, list) or not exp:
        errors.append(where + ".expect must be a non-empty list of predicates")
        return
    if len(exp) > ASSERT_MAX_EXPECT:
        errors.append(where + ".expect has more than %d items" % ASSERT_MAX_EXPECT)
    for i, pred in enumerate(exp):
        _validate_assert_predicate(pred, "%s.expect[%d]" % (where, i), ctx, errors)


# 2026-12-31 explicit select_place choice.  The real offers are built by the
# engine/fork as {id:"place:N", kind:"place", label:"选择区域 玩家P 位置L 格S"} with
# location 4=monster zone, 8=spell/trap zone (field/pendulum/extra zones use
# their own engine constants).  The DSL accepts those engine semantics plus the
# offer ordinal, so a flow authored before seeing the offers can still commit
# to e.g. "the spell/trap zone in column 2".
PLACE_ZONE_ALIASES = {
    "monster": 4, "monster_zone": 4, "mzone": 4,
    "spell": 8, "spell_zone": 8, "szone": 8, "spell_trap": 8,
    "field": 256, "field_zone": 256, "fzone": 256,
    "pendulum": 512, "pendulum_zone": 512, "pzone": 512,
    "extra": 64, "extra_monster_zone": 64, "extra_zone": 64,
}
PLACE_ZONE_VALUES = (4, 8, 64, 256, 512)
PLACE_SELECTOR_FIELDS = ("place", "zone", "location", "column", "sequence", "player")


def place_zone_int(value):
    """Map a zone selector (engine location int / alias string) to a location
    int, or None when invalid.  4=MZONE, 8=SZONE, 64=EXTRA, 256=FZONE, 512=PZONE."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value in PLACE_ZONE_VALUES else None
    if isinstance(value, str):
        k = value.strip().lower()
        if k in PLACE_ZONE_ALIASES:
            return PLACE_ZONE_ALIASES[k]
        if k.isdigit():
            n = int(k)
            return n if n in PLACE_ZONE_VALUES else None
    return None


def _validate_place_selector(sel, where, errors):
    if not isinstance(sel, dict):
        errors.append(where + " must be an object")
        return
    for k in sel:
        if k not in PLACE_SELECTOR_FIELDS:
            errors.append(where + ": field %r not allowed for place selector" % (k,))
    if "place" in sel:
        v = sel.get("place")
        if isinstance(v, bool) or not isinstance(v, int) or v < 0:
            errors.append(where + ".place must be a non-negative int (0-based ordinal of the place offer)")
    if "zone" in sel and "location" in sel:
        errors.append(where + ": zone and location are aliases; use only one (zone=spell,column=2)")
    for key in ("zone", "location"):
        if key in sel and place_zone_int(sel.get(key)) is None:
            errors.append(where + "." + key + " must be location 4=monster/8=spell/64=extra/256=field/512=pendulum "
                          "or one of monster/spell/extra/field/pendulum")
    if "column" in sel and "sequence" in sel:
        errors.append(where + ": column and sequence are aliases; use only one")
    for key in ("column", "sequence"):
        if key in sel:
            v = sel.get(key)
            if isinstance(v, bool) or not isinstance(v, int) or not (0 <= v <= 6):
                errors.append(where + "." + key + " must be an int 0..6 (zone column / sequence)")
    if "player" in sel:
        v = sel.get("player")
        if isinstance(v, bool) or v not in (0, 1):
            errors.append(where + ".player must be 0 or 1 (engine player number in the offer label)")


def _validate_place_step(step, w, errors):
    if "places" in step:
        if any(k in step for k in PLACE_SELECTOR_FIELDS):
            errors.append(w + ": places cannot be combined with place/zone/location/column/sequence/player")
        pls = step.get("places")
        if not isinstance(pls, list) or not pls:
            errors.append(w + ".places must be a non-empty list of place selectors")
        elif len(pls) > 10:
            errors.append(w + ".places has more than 10 selectors")
        else:
            for i, sel in enumerate(pls):
                _validate_place_selector(sel, "%s.places[%d]" % (w, i), errors)
    else:
        _validate_place_selector({k: step.get(k) for k in PLACE_SELECTOR_FIELDS if k in step},
                                 w, errors)


def is_phase_pre_stmt(step):
    """A pre-transition chain step: chain / chain_pass / opp chain."""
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


def _walk_phase_pre_steps(steps, where, ctx, errors, depth):
    if not isinstance(steps, list):
        errors.append(where + " must be a list")
        return
    for i, st in enumerate(steps):
        if not is_phase_pre_stmt(st):
            errors.append(
                "%s[%d]: phase_pre_stmt_invalid: phase/end 花括号(pre_steps)只能写转入前连锁 "
                "chain/chain_pass/opp chain；阶段内行动（activate/summon/select_card/...）"
                "写到 phase/end 声明之后的平级步骤" % (where, i))
    _walk_steps(steps, where, ctx, errors, depth)


def _walk_steps(steps, where, ctx, errors, depth, allow_opponent=False, in_effect=False):
    if depth > MAX_DEPTH:
        errors.append(where + ": nesting deeper than %d" % MAX_DEPTH)
        return
    if not isinstance(steps, list):
        errors.append(where + " must be a list")
        return
    for i, step in enumerate(steps):
        w = "%s[%d]" % (where, i)
        if not isinstance(step, dict):
            errors.append(w + " must be an object")
            continue
        op = step.get("op")
        if ctx.get("in_def") and op in ("phase", "end"):
            errors.append(w + ": def_phase_forbidden: 子 flow（def）限定单一 phase 内，"
                          "禁止 phase/end（转阶段是主 flow 的能力）")
            continue
        if op == ("spsummon" + "_effect"):
            errors.append(w + ": legacy_op_name: spsummon_effect 已改名为 spsummon"
                          "（2027-01-01）：effect{{}} 内的效果特召宏写 spsummon <卡号|卡名> {{ ... }}，"
                          "顶层 select_idle 特召也写 spsummon <卡>；旧名不再接受")
            continue
        # 2027-01-01 spsummon is both the effect{} macro and the top-level
        # select_idle primitive.  Canonical docs for execution must contain the
        # EXPANDED steps; an unexpanded spsummon inside an action's follow
        # (effect/cost block) is still a compile-time macro and is rejected.
        if op in MACRO_OPS or (op == "spsummon" and in_effect):
            errors.append(w + ": spsummon_unexpanded: 编译期宏 spsummon 未展开"
                          "（内部错误：validate/install/runtime 只接受展开后的普通步骤）；"
                          "请先用有当前快照的 compile/dryrun 让 flow_macro 展开，"
                          "或改用显式 select_card/place/effect_*/chain 写法")
            continue
        if op == "opponent":
            # 2026-12-31: the opponent's action must start a scope block.
            if not (allow_opponent and i == 0):
                errors.append(
                    w + ": opponent_not_at_scope_start: 对方执行语句必须位于 scope 块起始位置"
                    " (scope.steps[0])，不能出现在根/其它作用域或块中间")
            ctx["n"] = ctx.get("n", 0) + 1
            if ctx["n"] > MAX_STEPS:
                errors.append(w + ": more than %d steps" % MAX_STEPS)
            for k in step:
                if k not in ("op", "match", "note"):
                    errors.append(w + ": field %r not allowed for op opponent" % k)
            m = step.get("match")
            if not isinstance(m, dict):
                errors.append(w + ".match is required and must be an object")
            else:
                for k in m:
                    if k not in ("kind", "card", "card_id", "name_contains",
                                 "text_contains", "when", "note"):
                        errors.append(w + ".match has unknown field %r" % k)
                if m.get("kind") not in OPPONENT_MATCH_KINDS:
                    errors.append(w + ".match.kind must be one of " + "/".join(OPPONENT_MATCH_KINDS))
                _validate_when(m.get("when"), w + ".match.when", errors)
                if any(k in m for k in ("card", "card_id", "name_contains", "text_contains")):
                    _mctx = dict(ctx)
                    _mctx["deck_ids"] = None  # opponent cards are not from our deck
                    _check_card_ref(m, w + ".match", _mctx, errors)
            continue
        if op == "phase":
            # 2027-01-01 phase anchor.  Only a top-level sequence step; an
            # execution anchor (matched against obs.phase + the current prompt
            # surface), NOT an install condition (when stays step-level).
            for k in step:
                if k not in PHASE_ANCHOR_FIELDS:
                    errors.append(w + ": field %r not allowed for op phase" % k)
            _name = step.get("phase")
            if _name not in PHASE_ANCHOR_NAMES:
                errors.append(w + ".phase: phase_name_invalid: phase 必须是 "
                              + "/".join(PHASE_ANCHOR_NAMES))
            _owner = step.get("owner") or "you"
            if _owner not in ("you", "opponent"):
                errors.append(w + ".owner must be you/opponent")
            _mm = step.get("on_mismatch")
            if _mm is not None and _mm not in SCOPE_MISMATCH_MODES:
                errors.append(w + ".on_mismatch must be one of " + "/".join(SCOPE_MISMATCH_MODES))
            elif _mm not in (None, "skip") and _owner != "opponent":
                errors.append(w + ".on_mismatch is only allowed for opp phase")
            if "note" in step and not isinstance(step.get("note"), str):
                errors.append(w + ".note must be a string")
            # 2027-01-01 instant phase: a declaration is a time point; it may
            # appear inside control flow (end inside an if branch sugar-expands
            # to phase End + end), so no top-level-only restriction.
            if "steps" in step:
                errors.append(w + ".steps: phase_legacy_steps: 旧 phase 容器 steps 字段已移除"
                                  "（2027-01-01 瞬时语义）：phase 本身只是转入声明，"
                                  "阶段内行动写到与 phase 平级的后续步骤；花括号改名为 pre_steps"
                                  "（转入前连锁）。请手工迁移旧 canonical（旧 phase 块容器字段已移除）")
            ctx["n"] = ctx.get("n", 0) + 1
            if ctx["n"] > MAX_STEPS:
                errors.append(w + ": more than %d steps" % MAX_STEPS)
            _pre = step.get("pre_steps")
            if _pre is not None:
                if not isinstance(_pre, list) or not _pre:
                    errors.append(w + ".pre_steps must be a non-empty list of pre-transition chain steps")
                else:
                    _walk_phase_pre_steps(_pre, w + ".pre_steps", ctx, errors, depth + 1)
            continue
        if op == "scope":
            for k in step:
                if k not in ("op", "steps", "on_mismatch", "when", "note", "opponent_plan"):
                    errors.append(w + ": field %r not allowed for op scope" % k)
            _validate_when(step.get("when"), w + ".when", errors)
            if step.get("on_mismatch", "skip") not in SCOPE_MISMATCH_MODES:
                errors.append(w + ".on_mismatch must be one of " + "/".join(SCOPE_MISMATCH_MODES))
            if not isinstance(step.get("steps"), list) or not step.get("steps"):
                errors.append(w + ".steps must be a non-empty list")
            else:
                _walk_steps(step.get("steps"), w + ".steps", ctx, errors, depth + 1,
                            allow_opponent=True, in_effect=in_effect)
            continue
        if op in CONTROL_OPS:
            if op == "if":
                _validate_when(step.get("when"), w + ".when", errors)
                for key in ("then", "else"):
                    if key in step:
                        _walk_steps(step.get(key), w + "." + key, ctx, errors, depth + 1,
                                    in_effect=in_effect)
                if "then" not in step:
                    errors.append(w + ": if needs a then branch")
            elif op == "while":
                _validate_when(step.get("when"), w + ".when", errors)
                if not step.get("when"):
                    errors.append(w + ": while needs a when condition")
                if not isinstance(step.get("max_iters"), int) or isinstance(step.get("max_iters"), bool) \
                        or not (1 <= step.get("max_iters", 0) <= MAX_LOOP):
                    errors.append(w + ": while needs max_iters 1..%d" % MAX_LOOP)
                _walk_steps(step.get("steps"), w + ".steps", ctx, errors, depth + 1,
                            in_effect=in_effect)
            elif op == "repeat":
                if not isinstance(step.get("times"), int) or isinstance(step.get("times"), bool) \
                        or not (1 <= step.get("times", 0) <= MAX_LOOP):
                    errors.append(w + ": repeat needs times 1..%d" % MAX_LOOP)
                _walk_steps(step.get("steps"), w + ".steps", ctx, errors, depth + 1,
                            in_effect=in_effect)
            elif op == "branch":
                cases = step.get("cases")
                if not isinstance(cases, list) or not cases:
                    errors.append(w + ": branch needs a non-empty cases list")
                else:
                    for ci, case in enumerate(cases):
                        if not isinstance(case, dict):
                            errors.append(w + ".cases[%d] must be an object" % ci)
                            continue
                        if "when" in case:
                            _validate_when(case.get("when"), "%s.cases[%d].when" % (w, ci), errors)
                        if not isinstance(case.get("steps"), list) or not case.get("steps"):
                            errors.append(w + ".cases[%d].steps must be a non-empty list" % ci)
                        else:
                            _walk_steps(case.get("steps"), "%s.cases[%d].steps" % (w, ci),
                                        ctx, errors, depth + 1, in_effect=in_effect)
                if "default" in step:
                    if not isinstance(step.get("default"), list):
                        errors.append(w + ".default must be a list")
                    else:
                        _walk_steps(step.get("default"), w + ".default", ctx, errors,
                                    depth + 1, in_effect=in_effect)
            else:  # normalize = explicit join/归一化 marker (no-op at runtime)
                for k in step:
                    if k not in ("op", "note", "flow_id", "anchor"):
                        errors.append(w + ": field %r not allowed for op normalize" % k)
                for k in ("note", "flow_id", "anchor"):
                    if k in step and not isinstance(step.get(k), str):
                        errors.append(w + "." + k + " must be a string")
            continue
        if op == "call":
            # 2027-01-02 sub-flow RFC §1: reference node (expanded at compile).
            for k in step:
                if k not in ("op", "ref", "note", "when"):
                    errors.append(w + ": field %r not allowed for op call" % k)
            _info, _code = flow_subflow.parse_ref(step.get("ref"))
            if _code is not None:
                errors.append(w + ".ref: %s: call 引用非法（%r）；应为 local:<name> 或 "
                              "lib:<deck>/<flow_id>/<def_name>" % (_code, step.get("ref")))
            _validate_when(step.get("when"), w + ".when", errors)
            if "note" in step and not isinstance(step.get("note"), str):
                errors.append(w + ".note must be a string")
            ctx["n"] = ctx.get("n", 0) + 1
            if ctx["n"] > MAX_STEPS:
                errors.append(w + ": more than %d steps" % MAX_STEPS)
            continue
        if op in ("try", "any"):
            # 2027-01-02 control-flow RFC §2: plan-level control nodes.
            if in_effect:
                errors.append(w + ": text_control_scope: try/any 是计划层控制节点，"
                              "不能写在动作/连锁的结算作用域（effect/cost/follow）内；"
                              "可选/备选行动写在主 flow/def 体/phase 平级/if/while/branch 里")
                continue
            if op == "try":
                for k in step:
                    if k not in ("op", "body", "steps", "note") and not str(k).startswith("_"):
                        errors.append(w + ": field %r not allowed for op try" % k)
                _body = step.get("body")
                _tsteps = step.get("steps")
                if _body is not None and _tsteps is not None:
                    errors.append(w + ": try 不能同时有 body 与 steps")
                if isinstance(_body, dict):
                    if _body.get("op") != "call":
                        errors.append(w + ".body: try body 必须是 call 步骤（模板形态）")
                    else:
                        for k in _body:
                            if k not in ("op", "ref", "note", "when"):
                                errors.append(w + ".body: field %r not allowed for call" % k)
                        _info, _code = flow_subflow.parse_ref(_body.get("ref"))
                        if _code is not None:
                            errors.append(w + ".body.ref: %s: call 引用非法（%r）；应为 "
                                          "local:<name> 或 lib:<deck>/<flow_id>/<def_name>"
                                          % (_code, _body.get("ref")))
                elif isinstance(_tsteps, list):
                    if not _tsteps:
                        errors.append(w + ".steps: try 块不能为空")
                    else:
                        _walk_steps(_tsteps, w + ".steps", ctx, errors, depth + 1,
                                    in_effect=in_effect)
                else:
                    errors.append(w + ": try 需要 body call 或 steps 列表")
            else:
                for k in step:
                    if k not in ("op", "branches", "note") and not str(k).startswith("_"):
                        errors.append(w + ": field %r not allowed for op any" % k)
                _br = step.get("branches")
                if not isinstance(_br, list) or not _br:
                    errors.append(w + ": empty_any_block: any 至少要有一个 call 分支")
                elif len(_br) > 8:
                    errors.append(w + ": any_too_many_branches: any 分支数超过上限 8（与探测预算一致）")
                else:
                    for bi, b in enumerate(_br):
                        bw = "%s.branches[%d]" % (w, bi)
                        if not isinstance(b, dict):
                            errors.append(bw + " must be an object")
                            continue
                        if b.get("op") == "call":
                            for k in b:
                                if k not in ("op", "ref", "note", "when"):
                                    errors.append(bw + ": field %r not allowed for call" % k)
                            _info, _code = flow_subflow.parse_ref(b.get("ref"))
                            if _code is not None:
                                errors.append(bw + ".ref: %s: call 引用非法（%r）" % (_code, b.get("ref")))
                        elif isinstance(b.get("steps"), list):
                            for k in b:
                                if k not in ("steps", "note", "when") and not str(k).startswith("_"):
                                    errors.append(bw + ": field %r not allowed for expanded any branch" % k)
                            if not b["steps"]:
                                errors.append(bw + ".steps: any 分支展开后不能为空")
                            else:
                                _walk_steps(b["steps"], bw + ".steps", ctx, errors, depth + 1,
                                            in_effect=in_effect)
                        else:
                            errors.append(bw + ": any 分支必须是 call 语句（模板）或展开后的 steps 列表")
            if "note" in step and not isinstance(step.get("note"), str):
                errors.append(w + ".note must be a string")
            ctx["n"] = ctx.get("n", 0) + 1
            if ctx["n"] > MAX_STEPS:
                errors.append(w + ": more than %d steps" % MAX_STEPS)
            continue
        if op not in PRIMITIVE_OPS:
            errors.append(w + ": unknown op %r" % (op,))
            continue
        ctx["n"] = ctx.get("n", 0) + 1
        if ctx["n"] > MAX_STEPS:
            errors.append(w + ": more than %d steps" % MAX_STEPS)
        allowed = set(["op", "optional", "when", "note", "card", "card_id",
                       "name_contains", "text_contains"])
        allowed.update(OP_EXTRA_FIELDS.get(op, ()))
        if op in CARD_REF_OPS:
            allowed.update(CARD_DISAMBIG_FIELDS)
        allowed.add("follow")
        allowed.add("prompt_only")
        allowed.add("critical")
        if op == "assert":
            allowed.update(("id", "label", "expect"))
        if op in ("activate", "summon", "spsummon", "set_monster", "set_spell",
                  "reposition"):
            allowed.add("resolution_fallback")
        if op not in ("summon", "spsummon", "set_monster", "set_spell", "reposition",
                      "attack", "activate", "announce", "chain", "select_card"):
            allowed.discard("card")
            allowed.discard("card_id")
            allowed.discard("name_contains")
            allowed.discard("text_contains")
        if op == "select_card":
            allowed.discard("text_contains")
        for k in step:
            if k not in allowed:
                errors.append(w + ": field %r not allowed for op %s" % (k, op))
        if "optional" in step and not isinstance(step["optional"], bool):
            errors.append(w + ".optional must be a bool")
        if "critical" in step and not isinstance(step["critical"], bool):
            errors.append(w + ".critical must be a bool")
        if "resolution_fallback" in step:
            _rfb = step.get("resolution_fallback")
            if isinstance(_rfb, str):
                if _rfb not in RESOLUTION_FALLBACK_MODES:
                    errors.append(w + ".resolution_fallback must be one of " +
                                  "/".join(sorted(RESOLUTION_FALLBACK_MODES)))
            elif isinstance(_rfb, dict):
                if _rfb.get("mode") not in RESOLUTION_FALLBACK_MODES:
                    errors.append(w + ".resolution_fallback.mode must be one of " +
                                  "/".join(sorted(RESOLUTION_FALLBACK_MODES)))
            else:
                errors.append(w + ".resolution_fallback must be a mode string or object")
        _validate_when(step.get("when"), w + ".when", errors)
        _validate_card_disambig(step, op, w, errors)
        if op == "assert":
            if "id" in step and (not isinstance(step.get("id"), str) or not step.get("id")):
                errors.append(w + ".id must be a non-empty string")
            if "label" in step and (not isinstance(step.get("label"), str) or not step.get("label")):
                errors.append(w + ".label must be a non-empty string")
            _validate_assert_step(step, w, ctx, errors)
        if op == "announce":
            if not any(k in step for k in ("card", "card_id")):
                errors.append(w + ": announce needs card or card_id (the declared card name)")
        info = None
        if any(k in step for k in ("card", "card_id")):
            _rctx = ctx
            if op == "announce":
                # a declared card may be outside our deck (it is looked up in
                # the opponent's hidden deck); only require cards.cdb identity.
                _rctx = dict(ctx)
                _rctx["deck_ids"] = None
            info = _check_card_ref(step, w, _rctx, errors)
        elif op in ("attack", "activate"):
            pass  # no selector: "any" is allowed
        if op == "chain" and "effect" in step:
            # 2027-01-02 card-text effect ordinal: syntax + contract resolution.
            # The engine desc is resolved from the card contract's effect_numbers
            # (Lua SetDescription offset -> card-text ①②③).  Missing contract /
            # conflicting ordinal is a hard compile error with the step's line;
            # it NEVER falls back to the first chain offer.
            _eok = flow_effect.validate_chain_effect(step, w, errors)
            if _eok:
                _ecid = info.get("id") if isinstance(info, dict) else step.get("card_id")
                if isinstance(_ecid, int) and not isinstance(_ecid, bool):
                    _er = flow_effect.resolve(_ecid, step.get("effect"))
                else:
                    _er = flow_effect.resolve_step_effect(step)
                if not _er.get("ok"):
                    errors.append(w + ".effect: " + str(_er.get("reason") or "effect_unresolved")
                                  + ": " + str(_er.get("message") or ""))
        _check_step_types(op, info, w, errors)
        if op == "attack":
            if step.get("prefer") not in (None, "max_atk", "min_atk", "first"):
                errors.append(w + ".prefer must be max_atk/min_atk/first")
            if "direct_only" in step and not isinstance(step["direct_only"], bool):
                errors.append(w + ".direct_only must be bool")
        if op == "select_card":
            if "names" in step and any(k in step for k in ("card", "card_id", "name_contains")):
                errors.append(w + ": select_card cannot combine names with card/card_id/name_contains")
            if ("index" in step or "offer" in step) and step.get("count", "min") not in (1, "min"):
                errors.append(w + ": index/offer selects exactly one offer; count must be 1 or min")
            cnt = step.get("count", "min")
            if cnt not in ("min", "max") and (isinstance(cnt, bool) or not isinstance(cnt, int)):
                errors.append(w + ".count must be min, max or an int")
            if "names" in step and (not isinstance(step["names"], list)
                                    or not all(isinstance(x, str)
                                               or (isinstance(x, int) and not isinstance(x, bool))
                                               for x in step["names"])):
                errors.append(w + ".names must be a list of card names (strings) and/or card_id integers")
        if op == "option":
            if isinstance(step.get("index"), bool) or not isinstance(step.get("index"), int) \
                    or step.get("index", -1) < 0:
                errors.append(w + ".option needs a non-negative int index")
        if op == "position":
            if step.get("position") not in ("face_up_attack", "face_up_defense",
                                            "face_down_attack", "face_down_defense"):
                errors.append(w + ".position is not a known position")
        if op == "place":
            _validate_place_step(step, w, errors)
        if "prompt_only" in step:
            _pov = step.get("prompt_only")
            if not isinstance(_pov, list) or not _pov or not all(isinstance(x, str) for x in _pov):
                errors.append(w + ".prompt_only must be a non-empty list of prompt names")
        if "follow" in step:
            if not isinstance(step.get("follow"), list) or not step.get("follow"):
                errors.append(w + ".follow must be a non-empty list of steps")
            else:
                _walk_steps(step.get("follow"), w + ".follow", ctx, errors, depth + 1,
                            in_effect=True)


def _validate_auto(auto, errors):
    if auto is None:
        return
    if not isinstance(auto, dict):
        errors.append("auto must be an object")
        return
    for k in auto:
        if k not in AUTO_PROMPTS:
            errors.append("auto has unsupported prompt " + str(k))
    sc = auto.get("select_card")
    if sc is not None:
        if not isinstance(sc, dict):
            errors.append("auto.select_card must be an object")
        else:
            for x in sc:
                if x not in ("count", "names", "hint_name"):
                    errors.append("auto.select_card has unknown field " + str(x))
            cnt = sc.get("count", "min")
            if cnt not in ("min", "max") and (isinstance(cnt, bool) or not isinstance(cnt, int)):
                errors.append("auto.select_card.count must be min, max or int")
            if "names" in sc and (not isinstance(sc["names"], list)
                                  or not all(isinstance(x, str)
                                             or (isinstance(x, int) and not isinstance(x, bool))
                                             for x in sc["names"])):
                errors.append("auto.select_card.names must be a list of card names and/or card_id integers")
    sch = auto.get("select_chain")
    if sch is not None and isinstance(sch, dict) and "names" in sch:
        if not isinstance(sch["names"], list) or not all(
                isinstance(x, str) or (isinstance(x, int) and not isinstance(x, bool))
                for x in sch["names"]):
            errors.append("auto.select_chain.names must be a list of card names and/or card_id integers")
    opt = auto.get("select_option")
    if opt is not None and (not isinstance(opt, dict) or isinstance(opt.get("index"), bool)
                            or not isinstance(opt.get("index"), int)):
        errors.append("auto.select_option needs an int index")
    yn = auto.get("select_effect_yn")
    if yn is not None and (not isinstance(yn, dict) or not isinstance(yn.get("yes"), bool)):
        errors.append("auto.select_effect_yn needs {\"yes\": bool}")
    yn2 = auto.get("select_yesno")
    if yn2 is not None and (not isinstance(yn2, dict) or not isinstance(yn2.get("yes"), bool)):
        errors.append("auto.select_yesno needs {\"yes\": bool}")
    pos = auto.get("select_position")
    if pos is not None and (not isinstance(pos, dict)
                            or pos.get("position") not in ("face_up_attack", "face_up_defense",
                                                           "face_down_attack", "face_down_defense")):
        errors.append("auto.select_position.position is invalid")


# 0.7.44b: default own-chain handtrap guard list (used when a response plan has
# no explicit handtrap_names, e.g. after an LLM response_policy patch).
DEFAULT_HANDTRAP_NAMES = (
    "灰流丽", "增殖的G", "小丑与锁鸟", "幽鬼兔", "屋敷童", "欢聚友伴·茸茸长尾山雀",
)


def _response_window_cards(w):
    if not isinstance(w, dict):
        return []
    cards = w.get("cards")
    if cards is None and isinstance(w.get("card"), str):
        cards = [w.get("card")]
    if not isinstance(cards, list):
        return []
    return [str(c) for c in cards if isinstance(c, str) and c]


def normalize_response_plan(plan):
    """Tolerate LLM spelling/shape aliases before validation (0.7.48 m32).

    Observed: top-level 'handtraps' instead of 'handtrap_names'; 'windows'
    given as an object instead of a list.  Coerce both so the LLM's intent is
    not rejected on a spelling difference.  Unknown fields still error.
    """
    if not isinstance(plan, dict):
        return plan
    out = dict(plan)
    if "handtraps" in out and "handtrap_names" not in out:
        out["handtrap_names"] = out.pop("handtraps")
    if isinstance(out.get("windows"), dict):
        ws = []
        for k, v in (out.get("windows") or {}).items():
            if isinstance(v, dict):
                x = dict(v)
                x.setdefault("id", k)
                ws.append(x)
            elif isinstance(v, list):
                for it in v:
                    if isinstance(it, dict):
                        x = dict(it)
                        x.setdefault("id", k)
                        ws.append(x)
        out["windows"] = ws
    return out


def response_plan_errors(plan, where="response"):
    """Structured validation errors for a ygo-response-plan/1 document."""
    plan = normalize_response_plan(plan)
    errors = []
    if not isinstance(plan, dict):
        return [where + " must be an object"]
    for k in plan:
        if k not in ("schema", "mode", "windows", "note", "turn", "handtrap_names"):
            errors.append(where + " has unknown field " + str(k))
    _htn = plan.get("handtrap_names")
    if _htn is not None:
        if (not isinstance(_htn, list) or len(_htn) > 50
                or any((not isinstance(x, str)) or (not x) or len(x) > 80 for x in _htn)):
            errors.append(where + ".handtrap_names must be a list of <=50 non-empty strings (<=80 chars)")
    if plan.get("schema") not in (None, RESPONSE_SCHEMA):
        errors.append(where + ".schema must be " + repr(RESPONSE_SCHEMA))
    if plan.get("mode", "auto_pass") not in RESPONSE_MODES:
        errors.append(where + ".mode must be one of " + "/".join(RESPONSE_MODES))
    if "turn" in plan and (isinstance(plan.get("turn"), bool)
                            or not isinstance(plan.get("turn"), int)):
        errors.append(where + ".turn must be an int")
    if "note" in plan and (not isinstance(plan.get("note"), str)
                            or len(plan.get("note")) > 400):
        errors.append(where + ".note must be a string <= 400 chars")
    windows = plan.get("windows")
    if not isinstance(windows, list):
        errors.append(where + ".windows must be a list")
        return errors
    if len(windows) > MAX_RESPONSE_WINDOWS:
        errors.append(where + ": too many windows (max %d)" % MAX_RESPONSE_WINDOWS)
    seen = set()
    for i, w in enumerate(windows):
        ww = "%s.windows[%d]" % (where, i)
        if not isinstance(w, dict):
            errors.append(ww + " must be an object")
            continue
        for k in w:
            if k not in ("id", "action", "cards", "card", "trigger", "when", "note", "responds_to"):
                errors.append(ww + " has unknown field " + str(k))
        wid = w.get("id")
        if not isinstance(wid, str) or not re.match(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,39}$", wid or ""):
            errors.append(ww + ".id must match ^[A-Za-z0-9][A-Za-z0-9_.-]{0,39}$")
        elif wid in seen:
            errors.append(ww + ".id duplicate: " + wid)
        else:
            seen.add(wid)
        if w.get("action") not in RESPONSE_ACTIONS:
            errors.append(ww + ".action must be one of " + "/".join(RESPONSE_ACTIONS))
        cards = _response_window_cards(w)
        if not cards:
            errors.append(ww + " needs a non-empty cards list")
        elif any(len(c) > 80 for c in cards):
            errors.append(ww + ".cards entries must be <= 80 chars")
        if "trigger" in w and w.get("trigger") not in RESPONSE_TRIGGERS:
            errors.append(ww + ".trigger must be one of " + "/".join(RESPONSE_TRIGGERS))
        if "responds_to" in w:
            _rt = w.get("responds_to")
            if not isinstance(_rt, list) or not _rt or not all(isinstance(x, str) and x for x in _rt):
                errors.append(ww + ".responds_to must be a non-empty list of strings")
        if "when" in w:
            _validate_when(w.get("when"), ww + ".when", errors)
        if "note" in w and (not isinstance(w.get("note"), str)
                             or len(w.get("note")) > 300):
            errors.append(ww + ".note must be a string <= 300 chars")
    return errors


def validate_response_plan(plan, where="response"):
    errs = response_plan_errors(plan, where)
    if errs:
        raise FlowError(errs)
    return plan


def evaluate_response_plan(plan, prompt, params, offers, obs):
    """Evaluate a pre-committed response plan on a select_chain window.

    Returns {decision: respond|pass|ask, choice, rule_id, ...} or None
    (no matching window and mode != auto_pass -> caller asks the LLM).
    any_forced=true is never auto-passed.
    """
    if not isinstance(plan, dict) or prompt != "select_chain":
        return None
    params = params or {}
    if bool(params.get("any_forced")):
        return None
    offers = [o for o in (offers or []) if isinstance(o, dict)]
    ids = set(str(o.get("id")) for o in offers)
    chain_offers = [o for o in offers
                    if str(o.get("kind") or "") == "chain" and str(o.get("id")) != "no"]
    for w in plan.get("windows") or []:
        if not isinstance(w, dict):
            continue
        when = w.get("when") or {}
        if when and not check_when(when, obs or {}):
            continue
        _rt = w.get("responds_to")
        if _rt:
            _chain = [str(x) for x in ((obs or {}).get("chain") or [])]
            if not any(any(str(s) in c for s in _rt) for c in _chain):
                continue
        _trg = w.get("trigger")
        if _trg == "on_attack":
            if (obs or {}).get("turn_player") != "opponent" or "battle" not in str((obs or {}).get("phase") or "").lower():
                continue
        elif _trg == "on_targeted":
            if (obs or {}).get("turn_player") != "opponent" or not ((obs or {}).get("chain") or []):
                continue
        cards = _response_window_cards(w)
        if not cards:
            continue
        matched = []
        for o in chain_offers:
            nm = _offer_name(o)
            if nm and any(nm == c or c in nm for c in cards):
                matched.append(o)
        if not matched:
            continue
        action = w.get("action") or "respond"
        reason = str(w.get("note") or "")[:200]
        # 0.7.44 F5: never auto-respond with one of our HANDTRAPS to our own
        # chain link (round-31 c809 T1: own-combo window responded 幽鬼兔 to our
        # own 闪刀姬=零露 effect and destroyed our own card).  chain_owners is
        # aligned with obs.chain (new in 0.7.44 ExternalPilot); an old obs without
        # it keeps the previous behaviour.
        if action in ("respond", "dodge", "block") and matched:
            _owners = (obs or {}).get("chain_owners")
            # 0.7.44b/c: LLM-authored response_policy replaces the plan and does
            # not carry handtrap_names (round-32 2116 T10 still auto-responded
            # 屋敷童 to our own 双纽闪门 because the field was missing).  Never
            # let a rewritten plan shrink or drop the default guard list.
            _ht_plan = plan.get("handtrap_names")
            _ht = list(DEFAULT_HANDTRAP_NAMES)
            if isinstance(_ht_plan, list):
                _ht = list(dict.fromkeys([str(x) for x in _ht_plan] + _ht))
            if isinstance(_owners, list) and _owners and isinstance(_ht, list):
                _top = str(_owners[-1] or "")
                if _top == "you":
                    _ht_set = [str(h) for h in _ht if isinstance(h, str) and h]
                    _kept = []
                    for _o in matched:
                        _nm = _offer_name(_o)
                        if _nm and any(h == _nm or h in _nm for h in _ht_set):
                            continue
                        _kept.append(_o)
                    matched = _kept
                    if not matched:
                        continue
        if action == "pass":
            if "no" in ids:
                return {"decision": "pass", "choice": ["no"], "rule_id": w.get("id"),
                        "reason": reason, "trigger": w.get("trigger") or ""}
            continue
        if action == "ask":
            return {"decision": "ask", "rule_id": w.get("id"), "reason": reason,
                    "choice": None}
        return {"decision": "respond", "choice": [str(matched[0].get("id"))],
                "rule_id": w.get("id"), "card": _offer_name(matched[0]),
                "action": action,
                "reason": reason, "trigger": w.get("trigger") or ""}
    if str(plan.get("mode") or "auto_pass") == "auto_pass" and "no" in ids:
        return {"decision": "pass", "choice": ["no"], "rule_id": "unlisted_auto_pass",
                "reason": "offer not in response plan whitelist -> auto pass"}
    return None


def response_plan_lines(plan, source=None, prompt=None):
    """Compact prompt block describing the active response plan."""
    lines = []
    if not isinstance(plan, dict):
        return lines
    wins = plan.get("windows") or []
    lines.append("响应策略 response_policy source=%s mode=%s windows=%d" % (
        source or "?", plan.get("mode", "auto_pass"), len(wins)))
    for w in wins[:10]:
        if not isinstance(w, dict):
            continue
        cs = ",".join(_response_window_cards(w)[:4])
        lines.append("- %s [%s] cards=%s trigger=%s when=%s%s" % (
            w.get("id"), w.get("action"), cs, w.get("trigger") or "-",
            json.dumps(w.get("when") or {}, ensure_ascii=False, separators=(",", ":")),
            (" note=" + str(w.get("note"))[:70]) if w.get("note") else ""))
    lines.append("未列出的 select_chain offer 会按 mode=auto_pass 自动 no（不调 LLM）；要保留响应必须列出窗口，或写 action=ask（⚠ ask 每个匹配窗口都会调 LLM，几秒~几十秒；97d9529b 对方回合 27 次 圣冠 ask→450s 卡顿。优先 respond/pass，且用 when 把 respond 窗口尽量写窄。）")
    lines.append('若熟悉对手卡组：直接把「我的哪张卡响应对方哪张卡」写进窗口，加 "responds_to":["对方卡名"]（匹配 obs.chain 中出现的对方卡）→ auto respond 不思考。例: {"id":"ash-pot","action":"respond","cards":["灰流丽"],"responds_to":["强欲而贪欲之壶"],"when":{"turn_player":"opponent"}}。不熟才用 action=ask，并把它当窄决策。')
    lines.append('更新：在本回答 JSON 顶层附完整 "response_policy": {"schema":"ygo-response-plan/1",'
                 '"mode":"auto_pass","windows":[{"id":"ash-search","action":"respond","cards":["灰流丽"],'
                 '"trigger":"opponent_search","when":{"turn_player":"opponent"},"note":"..."}]}。'
                 'trigger 是时点类型声明（opponent_search/opponent_special_summon/opponent_monster_effect/'
                 '追加 trigger: on_targeted（对方以我方卡为对象的效果→action dodge 规避，如零衣① 解放自身特召额外闪刀Link）/ on_attack（对方攻击宣言→action block 挡刀；when 可写 you_hand_names_any/you_gy_names_any 条件）。dodge/block 与 respond 一样自动选 cards 命中 offer 不调 LLM。'

                 'opponent_spell_trap_effect/opponent_gy_effect/opponent_attack/opponent_draw/own_combo/any）；'
                 'action=respond 自动选该卡 / ask 交你判断 / pass 自动不连锁。')
    lines.append('response_policy 顶层只允许 schema/mode/windows/note/turn/handtrap_names（list[str]）；windows 必须是数组、每项 {id,action,cards,trigger,responds_to,when,note}。')
    lines.append("我方回合结束前（选择 end 的回答）与对方回合始终要输出更新后的 response_policy：预承诺下一回合的手坑/响应时点，不要逐窗再想。")
    if prompt == "select_chain":
        lines.append("本次 select_chain 是未命中自动窗口（或命中 ask 窗口）的单步判断；若该时点应长期保留，请顺手更新 response_policy。")
    return lines


def _resolution_fallback_declared(obj):
    if not isinstance(obj, dict):
        return False
    rf = obj.get("resolution_fallback")
    if isinstance(rf, str):
        return rf in RESOLUTION_FALLBACK_MODES
    if isinstance(rf, dict):
        return rf.get("mode") in RESOLUTION_FALLBACK_MODES
    return False


def validate_resolution_completeness(doc, errors):
    """Static minimal completeness for every committed action step.

    2026-12-31: an activation OR a summon-type action (summon / spsummon) must
    not end before its settlement (trigger effects + opponent response chain +
    chain cleared).  One shared action -> resolution rule: a flow passes when
    the action has a follow step / subsequent sibling step covering a modeled
    resolution prompt, OR flow.auto covers a resolution prompt, OR the action /
    flow declares an explicit resolution_fallback.  The static layer is only a
    conservative heuristic; with a real snapshot the OCGCORE dryrun verdict
    (pending + no unknown -> resolution_incomplete) is authoritative.
    """
    if not isinstance(doc, dict):
        return
    auto = doc.get("auto") if isinstance(doc.get("auto"), dict) else {}
    # 2027-01-01 flow.auto removed: the mechanical defaults are unconditional
    # (select_card count=min / option 0 / position face_up_attack / yn yes /
    # select_place first legal), so every resolution prompt always has a
    # deterministic fallback.  Static completeness therefore no longer demands
    # a written follow step; the real-engine dryrun remains the authority.
    auto_cov = True
    flow_fb = _resolution_fallback_declared(doc)

    def _cover(step):
        return (isinstance(step, dict) and step.get("op") in RESOLUTION_COVER_OPS)

    def walk(steps, where):
        if not isinstance(steps, list):
            return
        for i, step in enumerate(steps):
            if not isinstance(step, dict):
                continue
            w = "%s[%d]" % (where, i)
            op = step.get("op")
            if op in ACTION_RESOLUTION_OPS:
                follow = step.get("follow") if isinstance(step.get("follow"), list) else []
                cov = any(_cover(x) for x in follow)
                if not cov:
                    cov = any(_cover(x) for x in steps[i + 1:])
                if not (cov or auto_cov or flow_fb or _resolution_fallback_declared(step)):
                    card = step.get("card") or step.get("card_id") or "?"
                    verb = "发动" if op == "activate" else "召唤/特殊召唤"
                    errors.append(
                        w + ".op: %s %s 后缺少结算覆盖（需要 follow 或后续 select_option/select_card/"
                        "select_effect_yn/select_chain/select_position 步骤；也可写 flow.auto 覆盖，"
                        "或在本步/flow 顶层显式声明 resolution_fallback: auto|steps|replan）" % (verb, card))
            if isinstance(step.get("follow"), list):
                walk(step.get("follow"), w + ".follow")
            if op == "if":
                walk(step.get("then"), w + ".then")
                walk(step.get("else"), w + ".else")
            elif op == "scope":
                walk(step.get("steps"), w + ".steps")
            elif op == "phase":
                walk(step.get("pre_steps"), w + ".pre_steps")
            elif op in ("while", "repeat"):
                walk(step.get("steps"), w + ".steps")
            elif op == "branch":
                for ci, case in enumerate(step.get("cases") or []):
                    if isinstance(case, dict):
                        walk(case.get("steps"), "%s.cases[%d].steps" % (w, ci))
                walk(step.get("default"), w + ".default")
            elif op == "try":
                walk(step.get("steps"), w + ".steps")
            elif op == "any":
                for bi, b in enumerate(step.get("branches") or []):
                    if isinstance(b, dict) and isinstance(b.get("steps"), list):
                        walk(b["steps"], "%s.branches[%d].steps" % (w, bi))

    walk(doc.get("steps"), "steps")


def _chain_has_card(step):
    """True when a `chain` step names a card (card/card_id/name_contains/text_contains)."""
    if not isinstance(step, dict):
        return False
    for k in ("card", "card_id", "name_contains", "text_contains"):
        v = step.get(k)
        if k == "card":
            if isinstance(v, str) and v and v != "any":
                return True
            continue
        if v not in (None, "", []):
            return True
    return False


def plan_shape(doc, opponent_response=False):
    """Static shape of a flow: primitive steps + committed action ops.

    2026-12-31 single_step_flow rule.  A submitted flow must commit at least
    one game action; a flow that only answers prompts (select_card/effect_yes/
    option/position/announce/assert/opponent...) is a trivial "answer the
    current prompt" submission.  A single action step (e.g. one summon) is a
    real plan: it is still judged by the real-engine action->resolution check,
    so a summon whose trigger effects are left pending fails with
    resolution_incomplete instead of being accepted.

    2027-01-01 opponent-turn response exception: a flow authored as the
    answer to an opponent-turn chain window may commit a top-level
    `chain <card>` (the handtrap/quick effect it plays) or consist of
    `chain_pass` only (the explicit "I do not chain" assertion).  That
    exception is used ONLY when the caller passes opponent_response=True
    (flow_authoring_kind=opponent_response at the opponent's select_chain
    window); the default keeps every own-turn bare chain trivial.
    """
    prims = []
    phase_chains = []
    response_chains = []

    def walk(steps, where, in_phase=False):
        if not isinstance(steps, list):
            return
        # 2027-01-01 instant phase semantics: a phase/end declaration anchors
        # the PLAIN SIBLING steps that follow it (until the next declaration).
        # A card chain under that anchor (or in the pre-transition chain
        # pre_steps) is a committed structure.  A bare chain at the very start
        # of an own-turn flow (no anchor) stays trivial.
        anchored = bool(in_phase)
        for i, step in enumerate(steps):
            if not isinstance(step, dict):
                continue
            w = "%s[%d]" % (where, i)
            op = step.get("op")
            if op in PRIMITIVE_OPS:
                prims.append({"path": w, "op": op, "in_phase": bool(anchored)})
            # 2027-01-01: a card chain (not chain_pass / a bare chain) under a
            # phase/end declaration is a committed structure.  A top-level bare
            # chain with no preceding phase anchor stays trivial for own-turn
            # flows.  Opponent-response authoring (opponent_response=True) may
            # also commit a top-level chain: playing a handtrap IS the decision.
            if op == "chain" and _chain_has_card(step):
                if anchored:
                    phase_chains.append(w)
                elif opponent_response and not in_phase:
                    response_chains.append(w)
            if isinstance(step.get("follow"), list):
                walk(step.get("follow"), w + ".follow", anchored)
            if op == "if":
                walk(step.get("then"), w + ".then", anchored)
                walk(step.get("else"), w + ".else", anchored)
            elif op == "scope":
                walk(step.get("steps"), w + ".steps", anchored)
            elif op == "phase":
                # pre-transition chains are phase-anchored; siblings after the
                # declaration are anchored by the loop state below.
                walk(step.get("pre_steps"), w + ".pre_steps", True)
                anchored = True
            elif op == "end":
                # `end` = the turn really ends (to the opponent's turn); the
                # sugar-expanded phase End before it anchors the End-phase
                # steps that precede it.
                anchored = True
            elif op in ("while", "repeat"):
                walk(step.get("steps"), w + ".steps", anchored)
            elif op == "branch":
                for ci, case in enumerate(step.get("cases") or []):
                    if isinstance(case, dict):
                        walk(case.get("steps"), "%s.cases[%d].steps" % (w, ci), anchored)
                walk(step.get("default"), w + ".default", anchored)
            elif op == "try":
                # 2027-01-02 control-flow RFC §2.5: committed actions inside
                # try/any branches count toward plan_shape.
                walk(step.get("steps"), w + ".steps", anchored)
            elif op == "any":
                for bi, b in enumerate(step.get("branches") or []):
                    if isinstance(b, dict) and isinstance(b.get("steps"), list):
                        walk(b["steps"], "%s.branches[%d].steps" % (w, bi), anchored)

    walk(doc.get("steps"), "steps", False)
    has_action = any(p["op"] in COMMITTED_ACTION_OPS for p in prims)
    _ops = [p["op"] for p in prims]
    _chain_pass_only = bool(_ops) and all(o == "chain_pass" for o in _ops)
    _opp_commit = bool(opponent_response and (response_chains or _chain_pass_only))
    return {"n_primitives": len(prims), "has_action": has_action,
            "phase_anchored_chains": phase_chains,
            "response_chains": response_chains,
            "chain_pass_only": _chain_pass_only,
            "opponent_response_commit": _opp_commit,
            "trivial": not (has_action or phase_chains or _opp_commit),
            "first_path": prims[0]["path"] if prims else "steps",
            "first_op": prims[0]["op"] if prims else None,
            "primitives": prims}


def validate_plan_meaning(doc, errors, allow_short=False, allow_chain_only=False):
    """Reject trivial prompt-only flows (single_step_flow) with a located error.

    allow_short=True is passed only when the integrating host is authoring a
    continuation/replan at a resolution prompt (legal unknown cut / mid-action
    replan).  Even then the caller must prove with the real-engine dryrun that
    the flow advances the interrupted action to settlement; see
    flow_compile.enforce_short_plan_engine.

    allow_chain_only=True is passed only for opponent-turn response authoring
    (flow_authoring_kind=opponent_response at the opponent select_chain
    window): a top-level `chain <card>` commits the handtrap play, and a
    `chain_pass`-only flow is the explicit not-chaining assertion.  Both are
    real answers to THIS prompt, not prompt-answer steps masquerading as a
    plan; the flag never relaxes own-turn / phase-anchor shapes.
    """
    shape = plan_shape(doc, opponent_response=bool(allow_chain_only))
    if not shape["trivial"] or allow_short:
        return shape
    # 2027-01-02 sub-flow RFC §1.1: a def-only file is a legal library
    # def-container template, not a submitted main flow.  The plan-shape gate
    # applies to execution/submission (install refuses a def-only main flow);
    # template compile must stay green so defs can register and be called.
    if isinstance(doc.get("defs"), dict) and doc.get("defs") and not doc.get("steps"):
        return shape
    n = shape["n_primitives"]
    if n <= 1:
        why = "只有 %d 个原语步骤 (op=%s)" % (n, shape["first_op"])
    else:
        why = "%d 个原语步骤全是结算提示回答，没有任何已承诺动作 op" % n
    errors.append(
        shape["first_path"] + ".op: 单步/纯提示 flow 不合法 (single_step_flow)：" + why +
        "；提交的 flow 必须至少推进一个完整动作到结算完成（activate/summon/spsummon 等动作 op，"
        "配 follow/后续结算步骤）。只回答当前 prompt 的单步 flow 会被拒绝。"
        "phase/end 声明后的平级步骤（或转入前 pre_steps 花括号）里的 chain 卡名 { effect {...} } "
        "或动作 op 才算已承诺结构；没有 phase 锚的裸 chain 仍是 trivial。"
        "未知截断续写/中断后重规划在当前结算提示提交短 flow 的唯一合法路径：真实引擎 dryrun "
        "证明它把中断的动作推进到结算完成（回到 select_idle/select_battle/duel_end，或再次合法未知截断）。")
    return shape


def validate_flow(doc, deck=None, card_db=None, deck_ids=None, strict_completeness=False,
                  allow_short=False, allow_chain_only=False, require_meta=False):
    """Raise FlowError on any statically checkable problem."""
    errors = []
    if not isinstance(doc, dict):
        raise FlowError(["flow must be a JSON object"])
    if doc.get("schema") != SCHEMA:
        errors.append("schema must be %r" % SCHEMA)
    if doc.get("resume") is not None:
        # 2027-01-01 user ruling: hand-written resume is banned.  A flow file
        # is a pure plan template; continuation is submission-time dynamic
        # entry (resume:true + entry).  Reject canonical resume metadata at
        # validate/compile/install (also blocks old stored/JSON bypasses).
        errors.append(
            "resume_dynamic_only: flow 文件不能带 resume 元数据（手写 resume 渠道已关闭，"
            "会把续写中断点焊死在模板里、无法复用）；续写请在提交 JSON 用 resume:true + entry 动态指定起点，"
            "flow 文件保持纯计划")
    fid = doc.get("id")
    if not isinstance(fid, str) or not re.match(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,59}$", fid or ""):
        errors.append("id must match ^[A-Za-z0-9][A-Za-z0-9_.-]{0,59}$")
    if not isinstance(doc.get("deck"), str) or not doc.get("deck"):
        # 3.0 bare text has no declaration shell; the compile/install caller
        # supplies the session deck.  A JSON/legacy doc that declares a deck
        # still goes through the mismatch check below.
        if isinstance(deck, str) and deck:
            doc["deck"] = deck
        else:
            errors.append("deck must be a non-empty string")
    elif deck is not None and doc.get("deck") != deck:
        errors.append("deck mismatch: flow is for %r, session deck is %r" % (doc.get("deck"), deck))
    _validate_when(doc.get("when"), "when", errors)
    _validate_when(doc.get("require"), "require", errors)
    # 2027-01-01 injection framework T1: optional flow meta (header docstring).
    # Soft by default (untagged flows stay valid); strict=True/require_meta only
    # for migration/review tooling, per the user ruling (never hard-reject at
    # duel/promotion time just because a header was not written).
    try:
        _meta = doc.get("meta")
        if _meta is not None:
            if isinstance(_meta, dict):
                _meta.setdefault("schema", FLOW_META_SCHEMA)
            errors.extend(validate_flow_meta(_meta, card_db=card_db, strict=False))
        elif require_meta:
            errors.extend(validate_flow_meta(None, card_db=card_db, strict=True))
        errors.extend(slot_placeholder_errors(doc))
    except Exception as exc:
        errors.append("meta validation exception: " + type(exc).__name__)
    if doc.get("auto") not in (None, {}):
        errors.append("auto_removed: flow.auto 已移除（2027-01-01）：机械默认由执行层无条件处理"
                      "（select_card count=min / select_option index=0 / select_position "
                      "face_up_attack / select_place 首个合法落位 / select_yesno 默认 yes；select_effect_yn 仅无活跃 flow 覆盖时默认 yes，活跃 flow 未声明的可选诱发由计划主动答 no）；"
                      "非机械决策请写显式步骤或 chain")
    if doc.get("response") is not None:
        errors.extend(response_plan_errors(doc.get("response"), "response"))
    if doc.get("phase_policy") is not None:
        errors.extend(phase_plan_errors(doc.get("phase_policy"), "phase_policy"))
    if "resolution_fallback" in doc:
        _rfd = doc.get("resolution_fallback")
        if isinstance(_rfd, str):
            if _rfd not in RESOLUTION_FALLBACK_MODES:
                errors.append("resolution_fallback must be one of " +
                              "/".join(sorted(RESOLUTION_FALLBACK_MODES)))
        elif isinstance(_rfd, dict):
            if _rfd.get("mode") not in RESOLUTION_FALLBACK_MODES:
                errors.append("resolution_fallback.mode must be one of " +
                              "/".join(sorted(RESOLUTION_FALLBACK_MODES)))
        else:
            errors.append("resolution_fallback must be a mode string or object")
    ctx = {"card_db": card_db, "deck_ids": deck_ids, "n": 0}
    # 2027-01-02 sub-flow RFC §1: defs are top-level named single-phase
    # fragments; a def-only file is a legal library def-container asset
    # (submitting it as a main flow still hits the plan-shape gate).
    _defs = doc.get("defs")
    _has_defs = isinstance(_defs, dict) and bool(_defs)
    if "steps" not in doc and not _has_defs:
        errors.append("steps is required")
    else:
        _walk_steps(doc.get("steps") or [], "steps", ctx, errors, 0)
        if ctx.get("n", 0) == 0 and not _has_defs:
            errors.append("flow needs at least one primitive step")
    if _defs is not None:
        if not isinstance(_defs, dict):
            errors.append("defs must be an object mapping def name -> {steps:[...]}")
        else:
            for _dn, _dd in _defs.items():
                _dw = "defs.%s" % _dn
                if not isinstance(_dn, str) or not flow_subflow.DEF_NAME_RE.match(_dn):
                    errors.append(_dw + ": def_name_invalid: def 名须匹配 "
                                  "^[A-Za-z_][A-Za-z0-9_]{0,63}$")
                if (not isinstance(_dd, dict) or not isinstance(_dd.get("steps"), list)
                        or not _dd.get("steps")):
                    errors.append(_dw + ".steps: def_empty: def 体必须是非空步骤列表")
                    continue
                _dctx = dict(ctx)
                _dctx["in_def"] = True
                _dctx["n"] = 0
                _walk_steps(_dd["steps"], _dw + ".steps", _dctx, errors, 0)
    if errors:
        raise FlowError(errors)
    if strict_completeness:
        comp_errors = []
        validate_resolution_completeness(doc, comp_errors)
        validate_plan_meaning(doc, comp_errors, allow_short=allow_short,
                              allow_chain_only=allow_chain_only)
        if comp_errors:
            raise FlowError(comp_errors)
    return doc


# ----------------------------------------------------------------------
# Runtime: conditions, interpreter, executor
# ----------------------------------------------------------------------
def op_occurrences(doc, names):
    """Return the ops (in document order) from a flow document that are in names."""
    names = set(names or [])
    out = []
    def walk(steps):
        for st in steps or []:
            if not isinstance(st, dict):
                continue
            if st.get("op") in names:
                out.append(st.get("op"))
            for key in ("then", "else", "steps"):
                if isinstance(st.get(key), list):
                    walk(st.get(key))
    walk(doc.get("steps") if isinstance(doc, dict) else None)
    return out


def check_when(when, obs):
    if not when:
        return True
    ctx = policy_engine._ctx("select_chain", {}, [], obs or {})
    for k, spec in when.items():
        try:
            st = policy_engine._cond(k, spec, ctx)
        except Exception:
            st = None
        if st is not True:
            return False
    return True


def when_possible(when, obs):
    """True unless some `when` condition is definitely false (unknown counts as
    possible).  Used to decide whether a compile-time dryrun should run from the
    current snapshot: unknown info is optimistically assumed true by dryrun."""
    if not when:
        return True
    ctx = policy_engine._ctx("select_chain", {}, [], obs or {})
    for k, spec in when.items():
        try:
            st = policy_engine._cond(k, spec, ctx)
        except Exception:
            st = None
        if st is False:
            return False
    return True


def _assert_number(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        return v if math.isfinite(v) else None
    except Exception:
        return None


def _assert_side(obs, side):
    if not isinstance(obs, dict):
        return None
    d = obs.get(side)
    return d if isinstance(d, dict) else None


def assert_stat_value(obs, stat, baseline=None):
    """Value of a numeric assert stat from the observation (None = unknown).

    `*_delta` stats subtract the flow-start baseline (captured when the flow
    was installed / at the snapshot decision point in dryrun).
    """
    if not isinstance(stat, str) or stat not in ASSERT_STATS:
        return None
    delta = stat.endswith("_delta")
    base = stat[:-6] if delta else stat
    side_name, _, what = base.partition("_")
    side = _assert_side(obs, side_name)
    if side is None:
        return None
    cur = None
    if what == "lp":
        cur = _assert_number(side.get("lp"))
    elif what == "hand_count":
        cur = _assert_number(side.get("hand_count"))
        if cur is None and isinstance(side.get("hand"), list):
            cur = len(side.get("hand") or [])
    elif what == "monster_count":
        if isinstance(side.get("monster_zones"), list):
            cur = len(side.get("monster_zones"))
    elif what == "spell_count":
        if isinstance(side.get("spell_zones"), list):
            cur = len(side.get("spell_zones"))
    elif what == "field_count":
        mz = side.get("monster_zones")
        sz = side.get("spell_zones")
        if isinstance(mz, list) and isinstance(sz, list):
            cur = len(mz) + len(sz)
    elif what == "graveyard_count":
        if isinstance(side.get("graveyard"), list):
            cur = len(side.get("graveyard"))
    elif what == "banished_count":
        if isinstance(side.get("banished"), list):
            cur = len(side.get("banished"))
    elif what == "deck_count":
        cur = _assert_number(side.get("deck_count"))
        if cur is None and isinstance(side.get("deck"), list):
            cur = len(side.get("deck"))
    else:
        return None
    if not delta:
        return cur
    b = _assert_number(baseline.get(base)) if isinstance(baseline, dict) else None
    if cur is None or b is None:
        return None
    return cur - b


def capture_assert_baseline(obs):
    """Numeric state at flow start, used by *_delta and at:"flow_start"."""
    return dict((s, assert_stat_value(obs, s, None)) for s in ASSERT_BASE_STATS)


def _assert_cmp(cmp, a, b):
    if cmp == "eq":
        return a == b
    if cmp == "ne":
        return a != b
    if cmp == "lt":
        return a < b
    if cmp == "lte":
        return a <= b
    if cmp == "gt":
        return a > b
    if cmp == "gte":
        return a >= b
    return False


def _assert_range_cmp(cmp, lo, hi, b):
    at_lo = _assert_cmp(cmp, lo, b)
    at_hi = _assert_cmp(cmp, hi, b)
    if at_lo and at_hi:
        return "pass"
    if not at_lo and not at_hi:
        return "fail"
    return "unknown"


def _assert_card_identity_known(c):
    return (isinstance(c, dict) and c.get("known") is not False
            and isinstance(c.get("id"), int) and not isinstance(c.get("id"), bool)
            and c.get("id") > 0 and bool(c.get("name")))


def _assert_card_matches_selector(c, pred):
    has_id = pred.get("card_id") is not None
    has_card = isinstance(pred.get("card"), str) and pred.get("card") not in ("", "any")
    nc = pred.get("name_contains")
    has_contains = isinstance(nc, list) and len(nc) > 0
    if not has_id and not has_card and not has_contains:
        return True
    if not _assert_card_identity_known(c):
        return None
    name = str(c.get("name") or "")
    if has_id:
        return c.get("id") == pred.get("card_id")
    if has_card:
        want = str(pred.get("card"))
        if name == want:
            return True
        return want.lower() in name.lower()
    return any(isinstance(s, str) and s in name for s in nc)


def _assert_card_matches_position(c, pred):
    if not pred.get("position"):
        return True
    if not isinstance(c, dict) or not isinstance(c.get("position"), str) or not c.get("position"):
        return None
    return c.get("position") == pred.get("position")


def _assert_zone_cards(obs, side, zone):
    d = _assert_side(obs, side)
    if d is None:
        return None
    if zone == "field":
        mz = d.get("monster_zones")
        sz = d.get("spell_zones")
        if not isinstance(mz, list) or not isinstance(sz, list):
            return None
        return list(mz) + list(sz)
    arr = d.get(zone)
    return arr if isinstance(arr, list) else None


def _assert_selector_text(pred):
    if pred.get("card_id") is not None:
        return "卡号 %s" % pred.get("card_id")
    if isinstance(pred.get("card"), str) and pred.get("card") not in ("", "any"):
        return "卡名「%s」" % pred.get("card")
    nc = pred.get("name_contains")
    if isinstance(nc, list) and nc:
        return "卡名含「%s」" % "/".join(str(x) for x in nc)
    return "任意卡"


def _assert_eval_card(pred, obs, index):
    side = str(pred.get("side") or "")
    zone = str(pred.get("zone") or "")
    parts = [_SIDE_ZH.get(side, side), _ZONE_ZH.get(zone, zone)]
    if pred.get("position"):
        parts.append(_POS_ZH.get(pred.get("position"), str(pred.get("position"))))
    parts.append(_assert_selector_text(pred))
    if isinstance(pred.get("count"), dict):
        cnt = pred.get("count") or {}
        cmp = str(cnt.get("cmp") or "eq")
        want = cnt.get("value")
        expected = "数量 %s %s" % (cmp, want)
        tail = "数量"
    elif pred.get("exists") is False:
        cmp, want = "eq", 0
        expected = "不存在（数量 == 0）"
        tail = "不存在"
    else:
        cmp, want = "gte", 1
        expected = "存在（数量 >= 1）"
        tail = "存在"
    desc = " ".join(p for p in parts if p) + " " + tail
    cards = _assert_zone_cards(obs, side, zone)
    if cards is None:
        return {"index": index, "kind": "card", "description": desc,
                "outcome": "unknown", "expected": expected,
                "actual": "未知（观测缺少该区域）"}
    known = 0
    unknown = 0
    for c in cards:
        cc = c if isinstance(c, dict) else {}
        m1 = _assert_card_matches_selector(cc, pred)
        if m1 is False:
            continue
        m2 = _assert_card_matches_position(cc, pred)
        if m2 is False:
            continue
        if m1 is True and m2 is True:
            known += 1
        else:
            unknown += 1
    try:
        outcome = _assert_range_cmp(cmp, known, known + unknown, want)
    except Exception:
        outcome = "unknown"
    actual = ("%d..%d（含 %d 张未知卡）" % (known, known + unknown, unknown)
              if unknown > 0 else str(known))
    return {"index": index, "kind": "card", "description": desc,
            "outcome": outcome, "expected": expected, "actual": actual}


def _assert_eval_numeric(pred, obs, baseline, index):
    stat = str(pred.get("stat") or "")
    cmp = str(pred.get("cmp") or "")
    lhs = assert_stat_value(obs, stat, baseline)
    rhs = None
    v = pred.get("value")
    if isinstance(v, int) and not isinstance(v, bool):
        rhs = v
        rhs_text = str(v)
    elif isinstance(v, dict):
        vstat = str(v.get("stat") or "")
        at_start = str(v.get("at") or "") == "flow_start"
        if at_start:
            rhs = _assert_number(baseline.get(vstat)) if isinstance(baseline, dict) else None
        else:
            rhs = assert_stat_value(obs, vstat, baseline)
        rhs_text = vstat + ("@flow_start" if at_start else "") + ("=? " if rhs is None else "=%s" % rhs)
    else:
        rhs_text = "?"
    desc = "%s %s %s" % (stat, cmp, (str(v) if isinstance(v, int) and not isinstance(v, bool) else rhs_text))
    expected = "%s %s" % (cmp, rhs_text)
    if lhs is None or rhs is None:
        return {"index": index, "kind": "numeric", "description": desc,
                "outcome": "unknown", "expected": expected,
                "actual": ("未知（%s 不可得）" % stat) if lhs is None else str(lhs)}
    return {"index": index, "kind": "numeric", "description": desc,
            "outcome": "pass" if _assert_cmp(cmp, lhs, rhs) else "fail",
            "expected": expected, "actual": str(lhs)}


def _assert_combine(kind, outcomes):
    if kind == "all":
        if "fail" in outcomes:
            return "fail"
        if "unknown" in outcomes:
            return "unknown"
        return "pass"
    if "pass" in outcomes:
        return "pass"
    if "unknown" in outcomes:
        return "unknown"
    return "fail"


def _assert_eval_pred(pred, obs, baseline, index, leaves, depth=0):
    if not isinstance(pred, dict) or depth > ASSERT_MAX_DEPTH:
        leaves.append({"index": index, "kind": "numeric", "description": "(invalid predicate)",
                       "outcome": "fail", "expected": "合法的断言谓词", "actual": "invalid"})
        return "fail"
    if isinstance(pred.get("all"), list) or isinstance(pred.get("any"), list):
        kind = "all" if isinstance(pred.get("all"), list) else "any"
        arr = pred.get(kind) or []
        outs = [_assert_eval_pred(x, obs, baseline, "%s.%s[%d]" % (index, kind, i), leaves, depth + 1)
                for i, x in enumerate(arr)]
        return _assert_combine(kind, outs)
    if isinstance(pred.get("not"), dict):
        o = _assert_eval_pred(pred.get("not"), obs, baseline, index + ".not", leaves, depth + 1)
        return "fail" if o == "pass" else ("pass" if o == "fail" else "unknown")
    if isinstance(pred.get("stat"), str):
        check = _assert_eval_numeric(pred, obs, baseline, index)
    else:
        check = _assert_eval_card(pred, obs, index)
    leaves.append(check)
    return check.get("outcome")


def evaluate_assert(step, obs, baseline=None):
    """Three-valued evaluation of an assert step (pass / fail / unknown).

    unknown means the observation lacks the needed information; the caller
    decides (runtime = safe side fail, optimistic dryrun = assume true and
    record an optimistic premise).  Returns {status,label,checks,failed,unknown,
    message}; checks are leaf predicates with expected/actual strings.
    """
    label = (step.get("label") if isinstance(step.get("label"), str) and step.get("label")
             else (step.get("id") if isinstance(step.get("id"), str) and step.get("id") else "assert"))
    exp = step.get("expect") if isinstance(step.get("expect"), list) else []
    leaves = []
    outcomes = [_assert_eval_pred(p, obs, baseline, str(i), leaves) for i, p in enumerate(exp)]
    status = _assert_combine("all", outcomes) if exp else "unknown"
    failed = [c for c in leaves if c.get("outcome") == "fail"]
    unknown = [c for c in leaves if c.get("outcome") == "unknown"]

    def _line(c):
        return "%s（期望 %s，实际 %s）" % (c.get("description"), c.get("expected") or "?",
                                           c.get("actual") or "?")
    if not exp:
        message = "断言「%s」没有 expect 条件，无法验证" % label
    elif status == "pass":
        message = "断言通过：%s（共 %d 项检查）" % (label, len(leaves))
    elif status == "fail":
        show = "；".join(_line(c) for c in failed[:3])
        message = "断言失败：%s；%s%s" % (label, show, ("；另有 %d 项不成立" % (len(failed) - 3))
                                      if len(failed) > 3 else "")
    else:
        show = "；".join(_line(c) for c in (unknown or leaves)[:3])
        message = "断言无法验证：%s；%s；所需信息在观测中未知（安全侧按不成立处理）" % (label, show)
    return {"status": status, "label": label, "checks": leaves, "failed": failed,
            "unknown": unknown, "message": message}


def step_card_identity(step):
    """Card identity fields of a flow step, shared by open_actions / receipts /
    skeleton evidence.  Only fields actually present are returned."""
    if not isinstance(step, dict):
        return {}
    out = {}
    nm = step.get("card")
    if nm in (None, ""):
        nm = step.get("name")
    if nm not in (None, ""):
        out["card"] = copy.deepcopy(nm) if isinstance(nm, (list, dict)) else nm
    for k in ("card_id", "name_contains", "text_contains", "names"):
        v = step.get(k)
        if v in (None, "", []):
            continue
        out[k] = copy.deepcopy(v) if isinstance(v, (list, dict)) else v
    return out


def expand_end_sugar(doc):
    """2027-01-01 phase End / end split (user ruling).

    `phase End` = instant transition INTO End Phase.  `end` = the turn really
    ends (to the opponent's turn).  A bare `end` WITHOUT a preceding explicit
    `phase End` in the same top-level sequence is sugar for
    [phase End, end] and is expanded here (compiler expansion).  An explicit
    `phase End` followed by End-phase actions and then `end` stays as written.
    Idempotent; only top-level sequences can carry phase declarations.
    """
    if not isinstance(doc, dict):
        return doc
    steps = doc.get("steps")
    if not isinstance(steps, list):
        return doc
    _ctx = None
    i = 0
    while i < len(steps):
        st = steps[i]
        if isinstance(st, dict):
            if st.get("op") == "phase" and (st.get("owner") or "you") == "you":
                _ctx = st.get("phase")
            elif st.get("op") == "end":
                if _ctx != "End":
                    steps.insert(i, {"op": "phase", "phase": "End"})
                    _ctx = "End"
                    i += 1
        i += 1
    return doc


def new_state(doc, source="manual"):
    # 2027-01-01 phase End / end sugar: the runtime state always holds the
    # canonical [phase End, end] pair, so a bare `end` passed directly through
    # the set_flow API / internal install cannot bypass the End declaration.
    _steps = copy.deepcopy(doc.get("steps") or [])
    _tmp = {"steps": _steps}
    expand_end_sugar(_tmp)
    _steps = _tmp["steps"]
    return {"schema": SCHEMA, "flow_id": doc.get("id"), "deck": doc.get("deck"),
            "description": doc.get("description") or "",
            "when": copy.deepcopy(doc.get("when") or {}),
            "require": copy.deepcopy(doc.get("require") or {}),
            "response": copy.deepcopy(doc.get("response")),
            "phase_policy": copy.deepcopy(doc.get("phase_policy")),
            "stack": [{"k": "seq", "steps": _steps, "i": 0}],
            "source": source, "steps_executed": 0, "auto_executed": 0,
            "interrupts": 0, "replans": 0, "last_interrupt": None}


def remaining_doc(state):
    """Canonical doc for the steps still left in an installed flow (or None).

    2026-12-31 default decision chain: the runtime candidate trial runs the
    real-engine dryrun from the CURRENT snapshot, so it must only see what the
    flow would still execute.  seq/scope frames are rebuilt in execution order;
    an unresolved loop frame cannot be represented faithfully (its condition was
    evaluated against an earlier board) -> None, and the caller keeps the
    mechanical default.  Never mutates the live state.
    """
    if not isinstance(state, dict):
        return None
    stack = state.get("stack")
    if not isinstance(stack, list) or not stack:
        return None
    tail = []
    for f in reversed(stack):
        if not isinstance(f, dict):
            return None
        k = f.get("k")
        steps = f.get("steps") if isinstance(f.get("steps"), list) else []
        try:
            i = int(f.get("i") or 0)
        except Exception:
            i = 0
        # 2027-01-01 runtime-only keys (_src_path, _resolution_of_activation)
        # are controller bookkeeping; never send them to the dryrun sidecar.
        rem = (_strip_runtime_keys(copy.deepcopy(steps[i:]))
               if 0 <= i < len(steps) else [])
        if k == "loop":
            return None
        if k == "scope":
            if rem:
                tail = tail + [{"op": "scope", "steps": rem,
                                "on_mismatch": f.get("on_mismatch") or "skip"}]
        elif k == "phase":
            # 2027-01-01 instant phase: a frame still open has either remaining
            # pre-transition chain steps (pre=True) or is waiting for the
            # engine to reach the declared phase.  Rebuild the phase step so a
            # default-chain dryrun sees the same declaration + siblings.
            if f.get("confirmed"):
                pass
            else:
                _ps = {"op": "phase", "phase": f.get("phase")}
                if (f.get("owner") or "you") == "opponent":
                    _ps["owner"] = "opponent"
                if f.get("pre") and rem:
                    _ps["pre_steps"] = rem
                tail = [_ps] + tail
        elif k == "seq":
            tail = tail + rem
        else:
            return None
    doc = {"schema": SCHEMA, "id": state.get("flow_id") or "runtime-remaining",
           "deck": state.get("deck") or "", "steps": tail}
    if state.get("response") is not None:
        doc["response"] = copy.deepcopy(state.get("response"))
    if state.get("phase_policy") is not None:
        doc["phase_policy"] = copy.deepcopy(state.get("phase_policy"))
    if state.get("require"):
        doc["require"] = copy.deepcopy(state.get("require"))
    return doc


def _step_children(step, op):
    if op in ("while", "repeat"):
        return step.get("steps") or []
    if op == "if":
        return (step.get("then") or []) + (step.get("else") or [])
    return None


# ---------------------------------------------------------------------------
# 2026-12-31: opponent-execution scope (runtime matching)
# A `scope` block may start with an `opponent` statement.  The controller never
# executes the opponent's action: it observes the opponent's actual action and
# matches it here, then executes only our steps in the same scope.  Dry-run
# instead drives the opponent through the real engine and advances past the
# opponent step itself (see the ygo-flow-dryrun repository).
# ---------------------------------------------------------------------------
def _chain_card_fields(entry):
    """(card_id, name, text) from a chain entry (dict/string, live or dryrun)."""
    if isinstance(entry, dict):
        card = entry.get("card") if isinstance(entry.get("card"), dict) else {}
        cid = entry.get("card_id") or entry.get("id") or card.get("id") or entry.get("code")
        name = entry.get("name") or card.get("name") or entry.get("desc") or ""
        text = entry.get("text") or entry.get("desc") or ""
        try:
            cid = int(cid) if cid is not None else None
        except (TypeError, ValueError):
            cid = None
        if isinstance(name, str) and name.isdigit():
            # dryrun chain entries are {code, desc}; prefer a db name if possible
            name = ""
        return cid, str(name or ""), str(text or "")
    s = str(entry or "")
    return None, s, ""


def _zone_cards(side, key):
    if not isinstance(side, dict):
        return []
    cards = side.get(key)
    return [c for c in cards if isinstance(c, dict)] if isinstance(cards, list) else []


def _card_key(c):
    return (c.get("id"), c.get("name"), c.get("seq"))


def opponent_action_events(prev=None, obs=None, prompt=None, explicit=None):
    """Normalized opponent actions visible since the previous observation.

    Sources (best first): explicit controller events (explicit / obs["opponent_actions"]),
    chain links owned by the opponent, then a conservative observation diff
    (opponent monster/spell zone gains, our LP loss, turn handover).  Each event
    has a stable id so a flow scope consumes it once.  The matcher is
    deliberately permissive when card details are hidden; card selectors still
    require a known name/id.
    """
    obs = obs if isinstance(obs, dict) else {}
    out = []
    raw = explicit if explicit is not None else obs.get("opponent_actions")
    if isinstance(raw, list):
        for i, ev in enumerate(raw):
            if not isinstance(ev, dict):
                continue
            d = dict(ev)
            d.setdefault("kind", "any")
            d.setdefault("id", "explicit:%s:%s" % (i, d.get("kind")))
            out.append(d)
        return out
    # 1) chain links owned by the opponent (public information)
    chain = obs.get("chain") if isinstance(obs.get("chain"), list) else []
    owners = obs.get("chain_owners") if isinstance(obs.get("chain_owners"), list) else []
    for i, entry in enumerate(chain):
        owner = owners[i] if i < len(owners) else None
        if isinstance(owner, str) and owner.lower() not in ("opponent", "opp", "1"):
            continue
        if owner is None and len(owners) == len(chain) and len(owners):
            continue
        cid, name, text = _chain_card_fields(entry)
        out.append({"id": "chain:%d:%s:%s:%s" % (i, cid, name, text[:40]),
                    "kind": "activate", "source": "chain", "card_id": cid,
                    "name": name, "text": text, "chain_index": i})
    # 2) observation diff (only with a previous observation)
    if isinstance(prev, dict) and prev:
        for side_key, kind in (("monster_zones", "summon"), ("spell_zones", "spell_trap")):
            before = {_card_key(c): c for c in _zone_cards(prev.get("opponent"), side_key)}
            now = _zone_cards(obs.get("opponent"), side_key)
            new_cards = [c for c in now if _card_key(c) not in before]
            if new_cards:
                for j, c in enumerate(new_cards):
                    pos = str(c.get("position") or "")
                    k = kind
                    if kind == "spell_trap":
                        k = "set_spell" if "face_down" in pos else "activate"
                    out.append({"id": "diff:%s:%s:%s:%s:%d" % (
                                    obs.get("turn"), obs.get("phase"), kind,
                                    _card_key(c), j),
                                "kind": k, "source": "obs_diff", "card_id": c.get("id"),
                                "name": str(c.get("name") or ""), "text": ""})
            else:
                old_n = len(_zone_cards(prev.get("opponent"), side_key))
                if len(now) > old_n:
                    out.append({"id": "diff:%s:%s:%s:count" % (obs.get("turn"), obs.get("phase"), kind),
                                "kind": kind, "source": "obs_diff", "name": "", "text": ""})
        try:
            ylp0 = ((prev.get("you") or {}).get("lp"))
            ylp1 = ((obs.get("you") or {}).get("lp"))
            if isinstance(ylp0, (int, float)) and isinstance(ylp1, (int, float)) and ylp1 < ylp0:
                out.append({"id": "diff:%s:%s:attack:%s" % (obs.get("turn"), obs.get("phase"), ylp0 - ylp1),
                            "kind": "attack", "source": "obs_diff", "name": "", "text": ""})
        except Exception:
            pass
        tp0 = prev.get("turn_player")
        tp1 = obs.get("turn_player")
        try:
            t0, t1 = prev.get("turn"), obs.get("turn")
            if tp1 == "you" and (tp0 == "opponent" or (isinstance(t0, int) and isinstance(t1, int) and t1 > t0)):
                out.append({"id": "diff:%s:end_turn" % (t1,), "kind": "end_turn",
                            "source": "obs_diff", "name": "", "text": ""})
        except Exception:
            pass
        # 2027-01-01 phase-anchor primitive: the opponent entering a new phase
        # (e.g. their Main1 -> Battle) is an observable time point.  Emitted
        # once per phase change and consumed once by `opp phase <name>` via the
        # same _opp_seen mechanism as `opp chain` scopes.
        try:
            if tp1 == "opponent" and prev.get("phase") != obs.get("phase"):
                _anchor = phase_anchor_of_obs(obs.get("phase"))
                if _anchor:
                    out.append({"id": "diff:%s:%s:phase_enter:%s" % (
                                    obs.get("turn"), obs.get("phase"), _anchor),
                                "kind": "phase_enter", "phase": obs.get("phase"),
                                "anchor": _anchor, "turn_player": "opponent",
                                "source": "obs_diff", "name": "", "text": ""})
        except Exception:
            pass
    return out


def _opponent_event_kind_ok(want, ev_kind):
    ev_kind = str(ev_kind or "any")
    if want == "any":
        return True
    if want in ("activate", "chain"):
        return ev_kind in ("activate", "spell_trap")
    if want in ("summon", "spsummon", "set_monster"):
        return ev_kind in ("summon", "spsummon", "set_monster")
    if want in ("set_spell", "activate_spell"):
        return ev_kind in ("set_spell", "activate", "spell_trap")
    return want == ev_kind


def opponent_event_matches(match, ev, obs=None):
    if not isinstance(match, dict) or not isinstance(ev, dict):
        return False
    if not _opponent_event_kind_ok(str(match.get("kind") or "any"), ev.get("kind")):
        return False
    if str(match.get("kind") or "") == "phase_enter":
        _wp = match.get("phase")
        if _wp and phase_anchor_of_obs(ev.get("phase")) != _wp and ev.get("anchor") != _wp:
            return False
    name = str(ev.get("name") or (ev.get("card") or {}).get("name") or "")
    cid = ev.get("card_id") or ev.get("id") or ((ev.get("card") or {}).get("id"))
    text = str(ev.get("text") or ev.get("desc") or "")
    if match.get("card_id") is not None:
        try:
            if int(cid) != int(match.get("card_id")):
                return False
        except (TypeError, ValueError):
            return False
    if isinstance(match.get("card"), str) and match.get("card") != "any":
        want = match.get("card")
        if not name:
            return False
        if name != want and want.lower() not in name.lower():
            return False
    if isinstance(match.get("name_contains"), list):
        if not any(isinstance(s, str) and s in name for s in match.get("name_contains")):
            return False
    if match.get("text_contains"):
        if str(match.get("text_contains")) not in text:
            return False
    if match.get("when") and not check_when(match.get("when"), obs or {}):
        return False
    return True


def match_opponent_step(step, obs, opp_actions=None, state=None):
    """Return the matching observed opponent event for an `opponent` step."""
    if not isinstance(step, dict) or step.get("op") != "opponent":
        return None
    events = opponent_action_events(obs=obs, explicit=opp_actions)
    seen = set((state or {}).get("_opp_seen") or [])
    for ev in events:
        if not isinstance(ev, dict):
            continue
        if ev.get("id") and str(ev.get("id")) in seen:
            continue
        if opponent_event_matches(step.get("match") or {}, ev, obs):
            return ev
    return None


def _scope_on_mismatch(state):
    for f in reversed((state or {}).get("stack") or []):
        if f.get("k") == "scope":
            return f.get("on_mismatch") or "skip"
    return "skip"


def _skip_scope(state):
    st = (state or {}).get("stack") or []
    while st:
        f = st.pop()
        if f.get("k") == "scope":
            return True
    return False


def _mark_opp_seen(state, ev):
    seen = list((state or {}).get("_opp_seen") or [])
    eid = str((ev or {}).get("id") or "")
    if eid:
        seen.append(eid)
        state["_opp_seen"] = seen[-40:]


def current_phase_anchor(state):
    """Active phase-anchor context for the next step (2027-01-01 instant).

    * a phase frame while its pre-transition chain / transition is still in
      progress (top frame k == "phase");
    * the phase/end declaration of the enclosing top-level sequence
      (frame["phase_anchor"]) for the PLAIN SIBLING steps that follow it.
    """
    st = (state or {}).get("stack") or []
    if not st:
        return None
    top = st[-1]
    if top.get("k") == "phase":
        return top
    if top.get("k") == "seq" and isinstance(top.get("phase_anchor"), dict):
        return top.get("phase_anchor")
    return None


def phase_anchor_active_for(state, obs):
    """Top phase context when its owner/phase still matches this observation."""
    f = current_phase_anchor(state)
    if not f:
        return None
    obs = obs if isinstance(obs, dict) else {}
    owner = f.get("owner") or "you"
    want_tp = "opponent" if owner == "opponent" else "you"
    if str(obs.get("turn_player") or "") != want_tp:
        return None
    if phase_anchor_of_obs(obs.get("phase")) != f.get("phase"):
        return None
    return f


# Turn order of the six logical phases (instant phase declarations may only
# move forward; the engine drives the actual transition).
_PHASE_RANK = {"Draw": 0, "Standby": 1, "Main1": 2, "Battle": 3, "Main2": 4,
               "End": 5}
# Phase transition performed by a select_idle / select_battle offer.  Automatic
# transitions (Draw/Standby/Main1) are driven by the engine and only waited for.
_PHASE_TRANSITION_OP = {"Battle": "battle", "Main2": "mp2", "End": "end"}
_PHASE_TRANSITION_PROMPTS = {
    "Battle": ("select_idle",),
    "Main2": ("select_battle",),
    "End": ("select_idle", "select_battle"),
}


def phase_step_status(step, obs, prompt, opp_actions=None, state=None):
    """(status, detail, transition_op) of an instant phase declaration.

    status: confirm (we are in the declared phase) | transition (the current
    prompt carries the engine offer that switches to the phase) | wait (an
    intermediate prompt of the current phase; the flow stays installed and the
    normal layers answer it) | error (the phase is already passed / cannot be
    reached from here).  There is no prompt-surface requirement on confirm:
    `phase X` simply means "now in X".
    """
    name = step.get("phase")
    owner = step.get("owner") or "you"
    obs = obs if isinstance(obs, dict) else {}
    tp = str(obs.get("turn_player") or "")
    cur = phase_anchor_of_obs(obs.get("phase"))
    raw = obs.get("phase")
    if owner == "opponent":
        if tp != "opponent":
            return ("error", "phase_owner_mismatch: opp phase %s 需要对手回合"
                    "（当前 turn_player=%s, obs.phase=%s）" % (name, tp or "?", raw), None)
        if cur == name:
            return ("confirm", "opponent entered %s (obs.phase=%s, prompt=%s)"
                    % (name, raw, prompt), None)
        if cur is not None and _PHASE_RANK.get(cur, -1) > _PHASE_RANK.get(name, -1):
            return ("error", "phase_already_passed: 对手的 %s 已过（当前 %s）"
                    % (name, cur), None)
        return ("wait", "等待对手进入 %s（当前 obs.phase=%s, prompt=%s）"
                % (name, raw, prompt), None)
    if tp != "you":
        return ("error", "phase_not_own_turn: phase %s 只能在我方回合确认/转入"
                "（当前 turn_player=%s, obs.phase=%s）" % (name, tp or "?", raw), None)
    if cur == name:
        return ("confirm", "phase %s (obs.phase=%s, prompt=%s)"
                % (name, raw, prompt), None)
    if cur is None:
        return ("wait", "等待引擎确认阶段 %s（当前 obs.phase=%s 未知）" % (name, raw), None)
    if _PHASE_RANK.get(cur, -1) > _PHASE_RANK.get(name, -1):
        return ("error", "phase_already_passed: 目标阶段 %s 已过（当前 %s，prompt=%s）；"
                "阶段只能向前转" % (name, cur, prompt), None)
    if name in ("Draw", "Standby", "Main1"):
        # Engine-driven automatic transitions (turn start -> Draw -> Standby ->
        # Main1): wait until obs.phase reaches the declaration.
        return ("wait", "等待引擎转入 %s（当前 %s, prompt=%s）"
                % (name, cur, prompt), None)
    if name == "Main2" and cur != "Battle":
        return ("error", "phase_transition_unavailable: 不能从 %s 直接转入 Main2"
                "（先写 battle 打完整场战斗/用 end_battle 到 select_battle，"
                "再 phase Main2 选择 mp2 offer；或直接 end）" % cur, None)
    if name in ("Battle", "End") and cur in ("Draw", "Standby"):
        return ("wait", "等待引擎自动经过 Main1 后转入 %s（当前 %s, prompt=%s）"
                % (name, cur, prompt), None)
    _op = _PHASE_TRANSITION_OP.get(name)
    if prompt in (_PHASE_TRANSITION_PROMPTS.get(name) or ()):
        return ("transition", "phase %s 转入动作：%s offer（当前 %s, prompt=%s）"
                % (name, _op, cur, prompt), _op)
    return ("wait", "等待 %s 的转阶段 prompt（当前 %s, prompt=%s；本提示由现有层处理）"
            % (name, cur, prompt), _op)


def _note_phase_event(state, frame, obs, prompt, detail):
    try:
        state.setdefault("_phase_anchor_events", []).append({
            "phase": frame.get("phase"),
            "owner": frame.get("owner") or "you",
            "obs_phase": (obs or {}).get("phase"),
            "turn_player": (obs or {}).get("turn_player"),
            "prompt": prompt, "detail": detail or ""})
    except Exception:
        pass


def _phase_confirm_frame(state, st, f, obs, prompt, detail):
    """Pop a confirmed phase frame and anchor its following siblings."""
    st.pop()
    parent = st[-1] if st else None
    if isinstance(parent, dict) and parent.get("k") == "seq":
        parent["phase_anchor"] = {"phase": f.get("phase"),
                                  "owner": f.get("owner") or "you"}
    if (f.get("phase") == "End" and (f.get("owner") or "you") == "you"):
        # 2027-01-01: entering End Phase is the moment that declares "no
        # End-phase chain by default"; the integrating host marks end_declared_turn.
        try:
            state["_end_phase_entered"] = {"turn": (obs or {}).get("turn"),
                                           "at": prompt}
        except Exception:
            pass
    _note_phase_event(state, f, obs, prompt, detail)


def peek(state, obs, prompt=None, opp_actions=None):
    """Resolve control nodes and return the next primitive step (or None).

    2027-01-01 instant phase semantics: a phase step opens a phase frame.
    The frame first runs the pre-transition chain (pre_steps, text braces =
    "what to do BEFORE entering X"), then waits for the engine to be in the
    declared phase (obs.phase).  If the current prompt carries the engine
    transition offer (battle/mp2/end) the original phase step is returned with
    _phase_transition so try_execute can play that offer.  While the phase is
    not reached the step is returned with _phase_wait and the caller keeps the
    flow installed, letting the normal layers answer the intermediate prompt.
    On confirmation the frame pops and anchors its plain siblings.
    """
    st = state.get("stack") or []
    limit = 0
    while st and limit < 5000:
        limit += 1
        f = st[-1]
        if f.get("k") == "phase":
            if f.get("pre"):
                if f.get("i", 0) >= len(f.get("steps") or []):
                    f["pre"] = False
            if not f.get("pre"):
                if f.get("confirmed"):
                    _phase_confirm_frame(state, st, f, obs, prompt,
                                         f.get("detail") or "phase confirmed")
                    continue
                _pstep = f.get("step") if isinstance(f.get("step"), dict) else {}
                if f.get("transitioned"):
                    # Transition offer already played: wait for the engine to
                    # confirm the phase (obs.phase).  Do not play it again and do
                    # not run the following siblings early.
                    for _mk in ("_phase_wait", "_phase_transition", "_phase_error",
                                "_phase_reason", "_phase_detail"):
                        _pstep.pop(_mk, None)
                    _status2, _detail2, _trans2 = phase_step_status(
                        _pstep, obs, prompt, opp_actions, state)
                    if _status2 == "confirm":
                        f["detail"] = _detail2
                        _phase_confirm_frame(state, st, f, obs, prompt, _detail2)
                        continue
                    _pstep["_phase_wait"] = True
                    _pstep["_phase_detail"] = "等待引擎确认进入 %s（当前 obs.phase=%s, prompt=%s）" % (
                        f.get("phase"), (obs or {}).get("phase"), prompt)
                    return _pstep
                # Clear markers left by an earlier peek on the same step object.
                for _mk in ("_phase_wait", "_phase_transition", "_phase_error",
                            "_phase_reason", "_phase_detail"):
                    _pstep.pop(_mk, None)
                _status, _detail, _trans = phase_step_status(
                    _pstep, obs, prompt, opp_actions, state)
                f["detail"] = _detail
                if _status == "confirm":
                    _phase_confirm_frame(state, st, f, obs, prompt, _detail)
                    continue
                if _status == "transition":
                    _pstep["_phase_transition"] = _trans
                    _pstep["_phase_detail"] = _detail
                    return _pstep
                if _status == "wait":
                    _pstep["_phase_wait"] = True
                    _pstep["_phase_detail"] = _detail
                    return _pstep
                _pstep["_phase_error"] = _detail
                _pstep["_phase_reason"] = (str(_detail).split(":", 1)[0]
                                           if ":" in str(_detail)
                                           else "phase_transition_unavailable")
                return _pstep
        if f.get("k") == "loop":
            if f.get("i", 0) == 0 and not f.get("cond_checked"):
                if f.get("when") and not check_when(f.get("when"), obs):
                    st.pop()
                    continue
                f["cond_checked"] = True
            if f.get("i", 0) >= len(f.get("steps") or []):
                f["iter"] = f.get("iter", 0) + 1
                if f.get("iter", 0) >= int(f.get("max") or 1):
                    st.pop()
                    continue
                f["i"] = 0
                f["cond_checked"] = False
                continue
        elif f.get("i", 0) >= len(f.get("steps") or []):
            st.pop()
            continue
        step = f["steps"][f["i"]]
        op = step.get("op")
        if op == "phase":
            # 2027-01-01 instant phase: pre_steps may only run BEFORE the
            # transition.  If the engine is already in the declared phase (or
            # past it), the pre-transition window is gone -> located error
            # instead of silently running the chain inside the phase.
            _pre = step.get("pre_steps")
            if _pre:
                _nm = step.get("phase")
                _ow = step.get("owner") or "you"
                _cur = phase_anchor_of_obs((obs or {}).get("phase"))
                _tp = str((obs or {}).get("turn_player") or "")
                _missed = False
                if _ow == "opponent":
                    _missed = bool(_cur == _nm or (_cur and _PHASE_RANK.get(_cur, -1)
                                                   > _PHASE_RANK.get(_nm, -1)))
                else:
                    _missed = bool(_tp != "you" or (_cur and _PHASE_RANK.get(_cur, -1)
                                                    >= _PHASE_RANK.get(_nm, -1)))
                if _missed:
                    for _mk in ("_phase_wait", "_phase_transition", "_phase_error",
                                "_phase_reason", "_phase_detail"):
                        step.pop(_mk, None)
                    step["_phase_error"] = (
                        "phase_pre_window_missed: phase/end 花括号是转入%s之前的连锁，"
                        "当前 obs.phase=%s（逻辑 %s, turn_player=%s）已在目标阶段或其后/"
                        "不在对应回合，转入前窗口已过；阶段内行动请写到声明后的平级步骤"
                        % (_nm, (obs or {}).get("phase"), _cur, _tp or "?"))
                    step["_phase_reason"] = "phase_pre_window_missed"
                    return step
            # Enter an instant phase declaration: advance the enclosing
            # sequence and open a phase frame.  The frame runs the
            # pre-transition chain first, then confirms the phase.
            f["i"] += 1
            st.append({"k": "phase", "steps": step.get("pre_steps") or [], "i": 0,
                       "pre": bool(step.get("pre_steps")),
                       "phase": step.get("phase"),
                       "owner": step.get("owner") or "you",
                       "on_mismatch": step.get("on_mismatch") or "skip",
                       "step": step, "confirmed": False})
            continue
        if op == "end":
            # 2027-01-01 phase End / end split: `end` is the turn-really-ends
            # declaration.  It is a no-prompt step consumed by try_execute only
            # after the engine is in our End Phase (after phase End).
            _tp = str((obs or {}).get("turn_player") or "")
            _lc = phase_anchor_of_obs((obs or {}).get("phase"))
            for _mk in ("_end_error", "_end_reason"):
                step.pop(_mk, None)
            if _tp != "you" or _lc != "End":
                step["_end_error"] = (
                    "end_not_in_end_phase: end 是回合真正结束（到对方回合），只能在"
                    "我方 End 阶段声明后执行；当前 turn_player=%s obs.phase=%s prompt=%s。"
                    "进入 End 阶段写 phase End（大多数情况直接写裸 end，编译器会补 phase End）"
                    % (_tp or "?", (obs or {}).get("phase"), prompt))
                step["_end_reason"] = "end_not_in_end_phase"
            return step
        if op == "if":
            f["i"] += 1
            branch = step.get("then") if check_when(step.get("when"), obs) else step.get("else")
            if branch:
                st.append({"k": "seq", "steps": branch, "i": 0})
            continue
        if op == "while":
            f["i"] += 1
            st.append({"k": "loop", "steps": step.get("steps") or [], "i": 0,
                       "iter": 0, "max": int(step.get("max_iters") or 1),
                       "when": step.get("when") or {}, "cond_checked": False})
            continue
        if op == "repeat":
            f["i"] += 1
            st.append({"k": "loop", "steps": step.get("steps") or [], "i": 0,
                       "iter": 0, "max": int(step.get("times") or 1), "when": None,
                       "cond_checked": False})
            continue
        if op == "branch":
            f["i"] += 1
            chosen = None
            for case in step.get("cases") or []:
                if check_when(case.get("when"), obs):
                    chosen = case.get("steps") or []
                    break
            if chosen is None:
                chosen = step.get("default") or []
            if chosen:
                st.append({"k": "seq", "steps": chosen, "i": 0})
            continue
        if op == "scope":
            f["i"] += 1
            if step.get("when") and not check_when(step.get("when"), obs):
                continue
            st.append({"k": "scope", "steps": step.get("steps") or [], "i": 0,
                       "on_mismatch": step.get("on_mismatch") or "skip"})
            continue
        if op == "normalize":
            # 0.7.43: explicit join marker (归一化). No-op: execution falls through
            # to the next step of the enclosing sequence (the mainline).
            f["i"] += 1
            continue
        return step
    return None


def advance(state):
    st = state.get("stack") or []
    if st:
        st[-1]["i"] = st[-1].get("i", 0) + 1


def _offer_card(o):
    c = o.get("card")
    return c if isinstance(c, dict) else {}


def _offer_id(o):
    return str(o.get("id"))


def _offer_name(o):
    return policy_engine.offer_name(o)


def _offer_card_id(o):
    """Password of the card behind an offer (card.id first, then offer.card_id)."""
    card = _offer_card(o)
    cid = card.get("id") if card.get("id") is not None else o.get("card_id")
    if isinstance(cid, bool):
        return None
    try:
        return int(cid) if cid is not None else None
    except (TypeError, ValueError):
        return None


def _name_entry_matches_offer(nm, o):
    """`names` entry: string = exact card name, int = card_id (2027-01-01)."""
    if isinstance(nm, str):
        return _offer_name(o) == nm
    if isinstance(nm, int) and not isinstance(nm, bool):
        return _offer_card_id(o) == nm
    return False


def _card_selector_matches(o, step, obs=None):
    cid = step.get("card_id")
    card = _offer_card(o)
    if cid is not None:
        if not (card.get("id") == cid or o.get("card_id") == cid):
            return False
        return zone_filter_matches(o, step, obs)
    name = step.get("card")
    nm = _offer_name(o)
    if isinstance(name, str) and name != "any":
        # 3.0: `card` is an EXACT card name; use name_contains for substrings.
        return bool(nm == name and zone_filter_matches(o, step, obs))
    if step.get("name_contains"):
        return bool(any(s in nm for s in step["name_contains"])
                    and zone_filter_matches(o, step, obs))
    return zone_filter_matches(o, step, obs)


def _atk(o):
    c = _offer_card(o)
    try:
        if c.get("atk") is not None:
            return int(c.get("atk"))
    except (TypeError, ValueError):
        pass
    m = re.search(r"atk\s*(-?\d+)", str(o.get("label") or ""))
    return int(m.group(1)) if m else 0


def _offer_effect_desc(o):
    """Engine effect description of a chain offer (int), or None."""
    if not isinstance(o, dict):
        return None
    d = o.get("desc")
    if isinstance(d, bool):
        d = None
    if isinstance(d, int):
        return d
    if isinstance(d, str) and d.strip().lstrip("-").isdigit():
        return int(d.strip())
    m = re.search(r"\bdesc=(-?\d+)", str(o.get("label") or ""))
    return int(m.group(1)) if m else None


def _chain_effect_target(step, cands=None, obs=None):
    """Contract resolution of a chain step's effect=N: {ok, desc, trigger, ...}."""
    if not isinstance(step, dict) or step.get("effect") is None:
        return {"ok": False, "reason": "no_effect_selector"}
    cid = step.get("card_id")
    if not isinstance(cid, int) or isinstance(cid, bool):
        cid = None
    if cid is None:
        for o in (cands or []):
            cid = _offer_card_id(o)
            if cid is not None:
                break
    if cid is None:
        cid = flow_effect.card_id_for_name(step.get("card"))
    if cid is None:
        return {"ok": False, "reason": "effect_number_card_unknown",
                "message": "effect=N 无法确定卡号"}
    return flow_effect.resolve(cid, step.get("effect"))


def _chain_effect_yn_decision(step, prompt, params, offers, obs=None):
    """Plan-driven answer for a chain effect=N at an effect_yes/no window.

    Returns ("yes" | "no" | None, detail).  None = not this step's window.
    Rules (same in flow-engine.ts dryrun):
      * prompt desc == this effect's desc -> yes
      * prompt desc is another effect's desc of the same card -> no
      * generic/system prompt (e.g. 221): our effect is a trigger -> yes,
        otherwise the engine is asking a different (trigger) effect -> no
      * contract missing/unresolved -> fail closed: no (never guess yes)
    """
    if not isinstance(step, dict) or step.get("op") != "chain":
        return None, ""
    if step.get("effect") is None:
        return None, ""
    if prompt not in ("select_effect_yn", "select_yesno"):
        return None, ""
    pc = (params or {}).get("card")
    if not isinstance(pc, dict):
        return None, ""
    has_yes = any(isinstance(o, dict) and str(o.get("id")) == "yes" for o in (offers or []))
    has_no = any(isinstance(o, dict) and str(o.get("id")) == "no" for o in (offers or []))
    if not (has_yes or has_no):
        return None, ""
    try:
        if not _card_selector_matches({"kind": "chain", "card": pc}, step, obs):
            return None, ""
    except Exception:
        return None, ""
    cid = step.get("card_id")
    if not isinstance(cid, int) or isinstance(cid, bool):
        cid = None
    if cid is None:
        cid = _offer_card_id({"card": pc})
    if cid is None:
        cid = flow_effect.card_id_for_name(step.get("card"))
    if cid is None:
        return ("no" if has_no else None), "effect=%s 无法确定卡号，按计划拒绝" % step.get("effect")
    r = flow_effect.resolve(cid, step.get("effect"))
    if not r.get("ok"):
        return (("no" if has_no else None),
                "effect=%s 契约无法解析（%s），按计划拒绝该 yn 窗口"
                % (step.get("effect"), r.get("reason")))
    ed = int(r["desc"])
    pdesc = (params or {}).get("desc")
    if isinstance(pdesc, bool):
        pdesc = None
    try:
        pdesc = int(pdesc) if pdesc is not None else None
    except Exception:
        pdesc = None
    if pdesc is not None and pdesc == ed:
        return "yes", "yn desc=%d 就是计划选定的效果%d" % (ed, int(r.get("number") or 0))
    if pdesc is not None and pdesc != ed and pdesc in (r.get("all_descs") or []):
        # Explicitly another numbered effect of this card -> not selected.
        return ("no" if has_no else None), "yn desc=%d 是这张卡另一个效果的问句（计划选的是 desc=%d）" % (pdesc, ed)
    if r.get("trigger"):
        return ("yes" if has_yes else None), ("引擎系统问句 desc=%s 问的是诱发类效果；计划选定的效果%d"
                                             "就是诱发效果 -> yes" % (pdesc, int(r.get("number") or 0)))
    return (("no" if has_no else None),
            "引擎系统问句 desc=%s 问的是诱发类效果，而计划选定的效果%d是%s（非诱发）-> no"
            % (pdesc, int(r.get("number") or 0), r.get("mode") or "?"))


def _match_kind_offer_ex(step, prompt, offers, obs=None):
    """(matched offer, ambiguity warning or None)."""
    op = step.get("op")
    allowed = OP_PROMPTS.get(op) or ()
    if prompt not in allowed:
        return None, None
    kind = {"summon": "summon", "spsummon": "spsummon", "set_monster": "mset",
            "set_spell": "sset", "reposition": "repos", "battle": "battle",
            "end": "end", "activate": "activate", "chain": "chain", "attack": "attack",
            "mp2": "mp2", "end_battle": "end"}.get(op)
    # 0.7.3.7: select_chain offers use kind "chain" (chain:i) for an activate.
    if prompt == "select_chain" and op in ("activate", "chain"):
        kind = "chain"
    cands = [o for o in offers or [] if isinstance(o, dict) and o.get("kind") == kind]
    if op in ("summon", "spsummon", "set_monster", "set_spell", "reposition", "activate",
              "chain", "attack"):
        cands = [o for o in cands if _card_selector_matches(o, step, obs)]
    if op in ("activate", "chain"):
        needle = step.get("text_contains") or step.get("desc_contains")
        if needle:
            cands = [o for o in cands if needle in str(o.get("label") or "")
                     or needle in str(_offer_card(o).get("name") or "")]
    if op == "chain" and step.get("effect") is not None:
        # 2027-01-02: effect=N selects the card-text effect by its engine
        # description (contract effect_numbers).  Match the offer desc exactly;
        # an unresolvable ordinal matches nothing (fail closed, no index guess).
        _et = _chain_effect_target(step, cands, obs)
        if not _et.get("ok"):
            return None, None
        _ed = int(_et["desc"])
        cands = [o for o in cands if _offer_effect_desc(o) == _ed]
    if op == "attack":
        if step.get("direct_only"):
            cands = [o for o in cands if "可直接攻击" in str(o.get("label") or "")]
        pref = step.get("prefer") or "max_atk"
        if pref == "max_atk":
            cands.sort(key=_atk, reverse=True)
        elif pref == "min_atk":
            cands.sort(key=_atk)
    if not cands:
        return None, None
    idx = _step_offer_index(step)
    if idx is not None:
        if 0 <= idx < len(cands):
            return cands[idx], None
        return None, None
    warn = _ambiguity_warning(step, prompt, cands, 1, obs, kind="card")
    return cands[0], warn


def _match_kind_offer(step, prompt, offers, obs=None):
    return _match_kind_offer_ex(step, prompt, offers, obs)[0]




def _filter_disable_targets(cands, params, offers):
    """0.7.15: hint_name=Disable (黑寡妇抓锚 etc) must target an OPPONENT monster.

    Without this the auto names priority picked our own 零露/燎里/泽克.  If no
    opponent-controlled face-up monster is a legal candidate, return None so the
    step does not auto-target our own card (flow interrupt -> LLM replan).
    """
    if str((params or {}).get("hint_name") or "") != "Disable":
        return cands
    opp = [o for o in cands if isinstance(o, dict)
           and str((o.get("card") or {}).get("controller") or "") == "opponent"]
    return opp or None

def _execute_select_card(step, params, offers, obs=None):
    cands = [o for o in offers or [] if isinstance(o, dict) and o.get("kind") == "card"]
    if not cands:
        return None
    cands = _filter_disable_targets(cands, params, offers)
    if not cands:
        return None
    hint = step.get("hint_name")
    if hint and params.get("hint_name") != hint:
        return None
    if "zone" in step or "location" in step:
        cands = [o for o in cands if zone_filter_matches(o, step, obs)]
        if not cands:
            return None
    names = step.get("names") if isinstance(step.get("names"), list) else []
    single_sel = any(k in step for k in ("card", "card_id", "name_contains"))
    if single_sel:
        _sel = {k: step.get(k) for k in ("card", "card_id", "name_contains") if k in step}
        pool = [o for o in cands if _card_selector_matches(o, _sel, obs)]
        if not pool:
            return None
    else:
        pool = cands
    mn = int(params.get("min", 0) or 0)
    mx = int(params.get("max", mn) or 0)
    # 2026-12-31 parameter-omission family: count omitted = the engine-exact
    # count when the offer fixes it (min==max, normally 1); with a real
    # min<max choice it keeps the old mechanical `min`.  Writing count=N is an
    # explicit ASSERTION: N outside the engine's [min,max] fails the step
    # (step_no_legal_mapping with a 1-based line) instead of being clamped.
    cnt = step.get("count", None)
    if cnt is None:
        cnt = "min"
    if cnt == "min":
        n = mn
    elif cnt == "max":
        n = mx
    else:
        try:
            n = int(cnt)
        except (TypeError, ValueError):
            return None
        if n < mn or n > mx:
            return None
    n = max(mn, min(mx, n))
    idx = _step_offer_index(step)
    if idx is not None:
        if n != 1:
            return None
        if names:
            sel_pool = [o for o in cands
                        if any(_name_entry_matches_offer(nm, o) for nm in names)]
        else:
            sel_pool = list(pool)
        if 0 <= idx < len(sel_pool):
            return {"ok": True, "choice": [_offer_id(sel_pool[idx])],
                    "detail": "select_card index=%d" % idx}
        return None
    if n == 0:
        return {"ok": True, "choice": [], "detail": "select_card n=0"} if params.get("cancelable") else None
    if single_sel:
        chosen = pool[:n]
    else:
        chosen = []
        used = set()
        for nm in names:
            for o in pool:
                if o.get("id") in used:
                    continue
                if _name_entry_matches_offer(nm, o):
                    chosen.append(o)
                    used.add(o.get("id"))
                    break
        for o in pool:
            if o.get("id") not in used:
                chosen.append(o)
                used.add(o.get("id"))
        chosen = chosen[:n]
    if len(chosen) < n:
        return None
    res = {"ok": True, "choice": [_offer_id(o) for o in chosen],
           "detail": "select_card names=%s" % ",".join(str(x) for x in names[:4])}
    warn = None
    if names:
        sel = [o for o in pool
               if any(_name_entry_matches_offer(nm, o) for nm in names)]
        if len(sel) > n:
            warn = _ambiguity_warning(step, "select_card", sel, n, obs, kind="card")
    elif single_sel and len(pool) > n:
        warn = _ambiguity_warning(step, "select_card", pool, n, obs, kind="card")
    if warn:
        res["warnings"] = [warn]
    return res


_PLACE_LABEL_RE = re.compile(r"玩家\s*(\d+).*?位置\s*(\d+).*?格\s*(\d+)")


def place_offer_info(o):
    """Parse a real place offer label into engine place semantics."""
    m = _PLACE_LABEL_RE.search(str((o or {}).get("label") or ""))
    if not m:
        return {}
    return {"player": int(m.group(1)), "location": int(m.group(2)),
            "sequence": int(m.group(3))}


def _place_selector_matches(sel, info, ordinal):
    if not isinstance(sel, dict) or not isinstance(info, dict):
        return False
    if "place" in sel and sel.get("place") != ordinal:
        return False
    for key in ("zone", "location"):
        if key in sel:
            z = place_zone_int(sel.get(key))
            if z is None or info.get("location") != z:
                return False
    for key in ("column", "sequence"):
        if key in sel and info.get("sequence") != sel.get(key):
            return False
    if "player" in sel and info.get("player") != sel.get("player"):
        return False
    return True


def resolve_place_choice(step, params, offers):
    """Resolve an explicit `place` step to place-offer ids (or None).

    Semantics mirror the real select_place offers: id `place:N`, engine
    player/location/sequence in the label.  `place` picks a 0-based offer
    ordinal; zone/location + column/sequence + player filter by engine
    semantics; `places` lists one selector per selected place.  The number of
    choices is params.count (default 1), the same count the engine asks for.
    """
    if not isinstance(step, dict):
        return None
    places = [o for o in offers or []
              if isinstance(o, dict) and o.get("kind") == "place" and o.get("id")]
    if not places:
        return None
    try:
        count = max(1, int((params or {}).get("count") or 1))
    except Exception:
        count = 1
    sels = step.get("places")
    if isinstance(sels, list):
        if len(sels) != count:
            return None
        chosen = []
        used = set()
        for sel in sels:
            hit = None
            for i, o in enumerate(places):
                if i in used:
                    continue
                if _place_selector_matches(sel, place_offer_info(o), i):
                    hit = (i, o)
                    break
            if hit is None:
                return None
            used.add(hit[0])
            chosen.append(_offer_id(hit[1]))
        return chosen
    start = step.get("place") if "place" in step else None
    chosen = []
    for i, o in enumerate(places):
        if start is not None and i < start:
            continue
        if not _place_selector_matches(step, place_offer_info(o), i):
            continue
        chosen.append(_offer_id(o))
        if len(chosen) >= count:
            break
    if len(chosen) < count:
        return None
    return chosen


def _execute_place(step, params, offers):
    chosen = resolve_place_choice(step, params, offers)
    if not chosen:
        return None
    sel = {k: step.get(k) for k in PLACE_SELECTOR_FIELDS if k in step}
    if isinstance(step.get("places"), list):
        sel = {"places": step.get("places")}
    return {"ok": True, "choice": chosen,
            "detail": "place " + json.dumps(sel, ensure_ascii=False, separators=(",", ":"))[:120]}


def _unselect_toggle_offers(offers):
    """Card-toggle offers of select_unselect_card (u:N select, us:N unselect)."""
    out = []
    for o in offers or []:
        if not isinstance(o, dict) or not o.get("id"):
            continue
        kind = str(o.get("kind") or "")
        oid = str(o.get("id") or "")
        if kind in ("card", "unselect") or oid.startswith("u:") or oid.startswith("us:"):
            out.append(o)
    return out


def _unselect_is_selected(o):
    """True when a select_unselect_card offer is already in the selected list."""
    return (str(o.get("kind") or "") == "unselect"
            or str(o.get("id") or "").startswith("us:"))


def _unselect_identity(o):
    """Stable card identity across the toggle loop (offer ids are renumbered)."""
    card = _offer_card(o)
    cid = _offer_card_id(o)
    loc = card.get("location")
    if loc is None:
        loc = o.get("location")
    seq = card.get("seq")
    if seq is None:
        seq = o.get("seq")
    name = card.get("name") or o.get("name") or ""
    return "%s|%s|%s|%s|%s" % (
        "" if cid is None else cid, str(card.get("controller") or ""),
        "" if loc is None else loc, "" if seq is None else seq, str(name))


def _unselect_finish_cancel(offers):
    finish = None
    cancel = None
    for o in offers or []:
        if not isinstance(o, dict):
            continue
        oid = str(o.get("id") or "")
        kind = str(o.get("kind") or "")
        if finish is None and (oid == "finish" or kind == "finish"):
            finish = o
        if cancel is None and (oid == "cancel" or kind == "cancel"):
            cancel = o
    return finish, cancel


def _build_unselect_plan(step, params, offers, obs):
    """Plan the one-shot select_card answer for prompt select_unselect_card.

    The flow writes one select_card step (target cards + count).  The runtime
    turns it into the engine toggle loop: deselect current extras, select
    missing targets, then finish.  Returns (plan, error_detail).
    """
    params = params or {}
    try:
        mn = max(0, int(params.get("min", 0) or 0))
        mx = int(params.get("max", mn)) if params.get("max") is not None else mn
    except (TypeError, ValueError):
        return None, "select_unselect_card params min/max are not integers"
    if mx < mn:
        mx = mn
    cnt = step.get("count", "min")
    if cnt == "min":
        n = mn
    elif cnt == "max":
        n = mx
    else:
        if isinstance(cnt, bool):
            return None, ".count must be min, max or an int"
        try:
            n = int(cnt)
        except (TypeError, ValueError):
            return None, ".count must be min, max or an int"
        if n == 0 and mn > 0:
            # 2027-01-01: an explicit empty selection is the engine -1
            # (finish/cancel) answer on select_unselect_card; allowed when the
            # prompt offers cancel/finish (checked by _unselect_next_action).
            return {"empty": True, "targets": [], "auto_ok": False}, None
        if n < mn or n > mx:
            return None, "count=%s outside engine [min,max]=[%s,%s]" % (n, mn, mx)
    n = max(mn, min(mx, n))
    if n == 0:
        # Empty selection = finish/cancel (-1 response).  It never toggles.
        return {"empty": True, "targets": [], "auto_ok": False}, None
    toggles = _unselect_toggle_offers(offers)
    if not toggles:
        return None, "no selectable/unselectable card offers"
    if "zone" in step or "location" in step:
        toggles = [o for o in toggles if zone_filter_matches(o, step, obs)]
        if not toggles:
            return None, "no select_unselect_card card offers in the requested zone"
    names = step.get("names") if isinstance(step.get("names"), list) else []
    single_sel = any(k in step for k in ("card", "card_id", "name_contains"))
    if single_sel:
        _sel = {k: step.get(k) for k in ("card", "card_id", "name_contains") if k in step}
        pool = [o for o in toggles if _card_selector_matches(o, _sel, obs)]
    elif names:
        def _priority(o):
            for i, nm in enumerate(names):
                if _name_entry_matches_offer(nm, o):
                    return i
            return len(names)
        pool = [o for o in toggles if _priority(o) < len(names)]
        pool.sort(key=_priority)
    else:
        pool = list(toggles)
    if not pool:
        return None, "no offers match the step card selector"
    idx = _step_offer_index(step)
    if idx is not None:
        if n != 1:
            return None, "index/offer selects exactly one card; count must be 1"
        if idx >= len(pool):
            return None, "index=%s outside %d matching card offers" % (idx, len(pool))
        targets = [pool[idx]]
    else:
        if len(pool) < n:
            return None, "candidate shortage: need %d selected card(s), only %d match" % (n, len(pool))
        targets = pool[:n]
    return {"empty": False, "targets": [_unselect_identity(o) for o in targets],
            "auto_ok": False}, None


def _unselect_next_action(plan, prompt, offers):
    """Next one-shot action for an active plan (toggle / finish / cancel / fail)."""
    if prompt != "select_unselect_card":
        if plan.get("auto_ok"):
            return {"kind": "auto_done"}
        return {"kind": "fail", "detail":
                "select_unselect_card ended before all planned toggles were applied"}
    finish, cancel = _unselect_finish_cancel(offers)
    if plan.get("empty"):
        if cancel is not None:
            return {"kind": "cancel"}
        if finish is not None:
            return {"kind": "finish"}
        return {"kind": "fail", "detail": "empty selection needs a cancel/finish offer"}
    targets = list(plan.get("targets") or [])
    target_set = set(targets)
    toggles = _unselect_toggle_offers(offers)
    selected = [o for o in toggles if _unselect_is_selected(o)]
    selected_keys = set(_unselect_identity(o) for o in selected)
    extras = [o for o in selected if _unselect_identity(o) not in target_set]
    if extras:
        o = extras[0]
        new_selected = selected_keys - set([_unselect_identity(o)])
        return {"kind": "toggle", "offer": o, "auto_ok": new_selected == target_set}
    missing = [k for k in targets if k not in selected_keys]
    if missing:
        for k in missing:
            for o in toggles:
                if _unselect_is_selected(o):
                    continue
                if _unselect_identity(o) == k:
                    new_selected = selected_keys | set([k])
                    return {"kind": "toggle", "offer": o,
                            "auto_ok": new_selected == target_set}
        return {"kind": "fail", "detail":
                "planned target card is not in the current selectable offers: %s" % missing[0]}
    if finish is not None:
        return {"kind": "finish"}
    return {"kind": "fail", "detail":
            "selection already matches the plan but finishable=false (no finish offer)"}


def _consume_trailing_end(state, obs=None, prompt=None):
    """2007-01-01 phase End / end split: after the End transition offer was
    played, a following plain `end` sibling (no End-phase actions in between)
    is the same "end the turn now" declaration; consume it immediately so the
    flow completes and the End-phase chain windows are mechanically passed."""
    st = (state or {}).get("stack") or []
    for idx in range(len(st) - 1, -1, -1):
        f = st[idx]
        if not isinstance(f, dict) or f.get("k") != "seq":
            continue
        steps = f.get("steps") or []
        i = int(f.get("i") or 0)
        if i < len(steps) and isinstance(steps[i], dict) and steps[i].get("op") == "end":
            f["i"] = i + 1
            try:
                state["_end_declared"] = {"turn": (obs or {}).get("turn"), "at": "phase_end"}
                state["_end_declared_step"] = steps[i]
            except Exception:
                pass
            # 2027-01-01: the trailing end turns "phase End + end" into the
            # turn-end declaration.  The End phase frame was waiting for
            # obs.phase == End, but the engine may move straight to the
            # opponent's turn (no own End-phase prompt), which would leave the
            # frame stuck on phase_not_own_turn and block following siblings
            # (e.g. an opponent scope).  The End transition has been played and
            # there are no End-phase actions between it and end, so close the
            # frame now and anchor the following siblings.
            try:
                _top = st[-1] if st else None
                if (isinstance(_top, dict) and _top.get("k") == "phase"
                        and _top.get("phase") == "End"
                        and (_top.get("owner") or "you") == "you"):
                    st.pop()
                    _parent = st[-1] if st else None
                    if isinstance(_parent, dict) and _parent.get("k") == "seq":
                        _parent["phase_anchor"] = {"phase": "End", "owner": "you"}
                    state["_end_phase_entered"] = {"turn": (obs or {}).get("turn"), "at": "phase_end"}
            except Exception:
                pass
            return True
        return False
    return False


def _complete_flow_step(state, step, res, prompt, obs, direct_phase=False):
    """Shared success bookkeeping for try_execute (advance/follow/receipt)."""
    advance(state)
    # 2027-01-01 instant phase: completing the transition step (the phase step
    # itself, after it played battle/mp2/end) confirms the open phase frame; the
    # next peek pops it and anchors its plain siblings.
    try:
        _top = (state.get("stack") or [])[-1] if state.get("stack") else None
        if (isinstance(_top, dict) and _top.get("k") == "phase"
                and isinstance(step, dict) and step.get("op") == "phase"):
            # The transition action was submitted; the frame stays open until
            # the engine observation really shows the declared phase (there may
            # be chain windows of the previous phase before the change).
            _top["transitioned"] = True
    except Exception:
        pass
    if isinstance(step.get("follow"), list) and step.get("follow"):
        # 0.7.13 multi-prompt bundle: follow-up prompts are answered by follow.
        _follow = copy.deepcopy(step["follow"])
        for _fs in _follow:
            if isinstance(_fs, dict):
                _fs["_resolution_of_activation"] = True
        state.setdefault("stack", []).append({"k": "seq", "steps": _follow, "i": 0})
    state["steps_executed"] = int(state.get("steps_executed", 0)) + 1
    state["last_step_op"] = step.get("op")
    state["last_step_index"] = int(state.get("steps_executed") or 0)
    try:
        _rec = {"n": int(state.get("steps_executed") or 0), "op": step.get("op")}
        _rec.update(step_card_identity(step))
        _rec.update({
            "prompt": prompt,
            "choice": list(res.get("choice") or []),
            "turn": (obs or {}).get("turn") if isinstance(obs, dict) else None,
            "phase": (obs or {}).get("phase") if isinstance(obs, dict) else None})
        _ex = state.setdefault("executed", [])
        _ex.append(_rec)
        if len(_ex) > 96:
            del _ex[:-96]
    except Exception:
        pass
    _out = {"kind": "step", "step": step, "choice": res["choice"],
            "detail": res.get("detail") or ""}
    if direct_phase and step.get("op") == "chain":
        _out["phase_anchored"] = True
    if res.get("warnings"):
        _out["warnings"] = res["warnings"]
    return _out


def execute_step(step, prompt, params, offers, obs=None):
    op = step.get("op")
    params = params or {}
    offers = offers or []
    if op == "select_card":
        if prompt != "select_card":
            return {"ok": False}
        r = _execute_select_card(step, params, offers, obs)
        return r or {"ok": False}
    if op in ("effect_yes", "effect_no"):
        if prompt not in ("select_effect_yn", "select_yesno"):
            return {"ok": False}
        want = "yes" if op == "effect_yes" else "no"
        for o in offers:
            if o.get("id") == want:
                return {"ok": True, "choice": [want], "detail": op}
        return {"ok": False}
    if op == "option":
        if prompt != "select_option":
            return {"ok": False}
        opts = [o for o in offers if isinstance(o, dict) and o.get("kind") == "option"]
        idx = int(step.get("index", 0))
        if 0 <= idx < len(opts):
            return {"ok": True, "choice": [_offer_id(opts[idx])], "detail": "option %d" % idx}
        return {"ok": False}
    if op == "position":
        if prompt != "select_position":
            return {"ok": False}
        want = step.get("position")
        for o in offers:
            if o.get("kind") == "position" and want in str(o.get("label") or ""):
                return {"ok": True, "choice": [_offer_id(o)], "detail": want}
        return {"ok": False}
    if op == "place":
        if prompt not in ("select_place", "select_disfield"):
            return {"ok": False}
        return _execute_place(step, params, offers) or {"ok": False}
    if op == "chain_pass":
        if prompt != "select_chain":
            return {"ok": False}
        if bool((params or {}).get("any_forced")):
            return {"ok": False}
        if any(isinstance(o, dict) and str(o.get("id")) == "no" for o in offers or []):
            return {"ok": True, "choice": ["no"], "detail": "chain_pass"}
        return {"ok": False}
    if op == "chain" and prompt in ("select_effect_yn", "select_yesno"):
        # 2027-01-01 user ruling: the DSL writes `chain <card>` to declare
        # "activate this card's effect"; the engine may push the optional summon
        # trigger as a yes/no window (select_effect_yn with params.card) instead
        # of a select_chain offer.  Adapter: answer yes when the window names
        # the chain step's card and a yes offer exists.  A window for another
        # card (no identity match) is left to flow.auto / the normal path.
        _pc = (params or {}).get("card")
        if step.get("effect") is not None:
            # 2027-01-02: an explicit effect=N chain is plan-driven at yn windows
            # too.  Our effect -> yes (consumes the chain step); an unselected
            # effect of the same card (e.g. trigger e2 while the plan only wants
            # quick effect e3) -> no WITHOUT consuming the pending chain step
            # (try_execute turns effect_yn_no into auto=plan_effect_no).
            _yd, _ydet = _chain_effect_yn_decision(step, prompt, params, offers, obs)
            if _yd == "yes":
                return {"ok": True, "choice": ["yes"],
                        "detail": "chain effect=%s plan effect_yes (%s)" % (step.get("effect"), _ydet)}
            if _yd == "no":
                return {"ok": False, "effect_yn_no": True, "detail": _ydet}
        elif (isinstance(_pc, dict)
                and any(isinstance(o, dict) and str(o.get("id")) == "yes"
                        for o in (offers or []))):
            try:
                if _card_selector_matches({"kind": "chain", "card": _pc}, step, obs):
                    return {"ok": True, "choice": ["yes"],
                            "detail": "chain implies effect_yes (engine yn adapter)"}
            except Exception:
                pass
    o, _warn = _match_kind_offer_ex(step, prompt, offers, obs)
    if o is None:
        return {"ok": False}
    res = {"ok": True, "choice": [_offer_id(o)], "detail": str(o.get("label") or "")[:120]}
    if _warn:
        res["warnings"] = [_warn]
    return res


def _execute_auto_select_card(spec, params, offers):
    cands = [o for o in offers or [] if isinstance(o, dict) and o.get("kind") == "card"]
    if not cands:
        return None
    cands = _filter_disable_targets(cands, params, offers)
    if not cands:
        return None
    hint = spec.get("hint_name")
    if hint and params.get("hint_name") != hint:
        return None
    names = spec.get("names") or []
    chosen = []
    used = set()
    for nm in names:
        for o in cands:
            if o.get("id") in used:
                continue
            if _name_entry_matches_offer(nm, o):
                chosen.append(o)
                used.add(o.get("id"))
                break
    for o in cands:
        if o.get("id") not in used:
            chosen.append(o)
            used.add(o.get("id"))
    mn = int(params.get("min", 0) or 0)
    mx = int(params.get("max", mn) or 0)
    # auto.select_card follows the same omission/assertion rule as a step.
    cnt = spec.get("count", None)
    if cnt is None:
        cnt = "min"
    if cnt == "min":
        n = mn
    elif cnt == "max":
        n = mx
    else:
        try:
            n = int(cnt)
        except (TypeError, ValueError):
            return None
        if n < mn or n > mx:
            return None
    n = max(mn, min(mx, n))
    if n == 0:
        return {"ok": True, "choice": []} if params.get("cancelable") else None
    if len(chosen) < n:
        return None
    return {"ok": True, "choice": [_offer_id(o) for o in chosen[:n]],
            "detail": "auto select_card names=" + ",".join(str(x) for x in names[:3])}


def select_chain_auto_offer(auto, offers):
    """0.7.3.7: pre-written auto select_chain names (chain offers only)."""
    if not isinstance(auto, dict):
        return None
    spec = auto.get("select_chain")
    if not isinstance(spec, dict):
        return None
    names = spec.get("names") or []
    if not isinstance(names, list):
        return None
    for nm in names:
        for o in offers or []:
            if not isinstance(o, dict):
                continue
            if str(o.get("kind") or "") != "chain":
                continue
            if _name_entry_matches_offer(nm, o):
                return o
    return None


def mechanic_auto(prompt, params, offers, obs=None):
    """2027-01-01 flow.auto removed: unconditional mechanic defaults."""
    params = params or {}
    offers = offers or []
    if prompt == "select_card":
        r = _execute_auto_select_card({}, params, offers)
        if r:
            r["auto"] = "mechanic_select_card"
            return r
        return None
    if prompt == "select_option":
        opts = [o for o in offers if isinstance(o, dict) and o.get("kind") == "option"]
        if opts:
            return {"ok": True, "choice": [_offer_id(opts[0])],
                    "auto": "mechanic_select_option", "detail": "mechanic option 0"}
        return None
    if prompt == "select_position":
        for o in offers:
            if (isinstance(o, dict) and o.get("kind") == "position"
                    and "face_up_attack" in str(o.get("label") or "")):
                return {"ok": True, "choice": [_offer_id(o)],
                        "auto": "mechanic_select_position"}
        return None
    if prompt in ("select_effect_yn", "select_yesno"):
        if any(isinstance(o, dict) and o.get("id") == "yes" for o in offers):
            return {"ok": True, "choice": ["yes"], "auto": "mechanic_yes"}
        return None
    return None


def plan_declines_effect_yn(offers):
    """True when a select_effect_yn window is a real optional-trigger decision.

    Both yes and no offers must exist.  A unique-offer window is forced
    (forced_unique) and stays outside the plan-decline rule.  Per the 2027-01-02
    user ruling an ACTIVE flow answers an unwritten optional trigger window with
    an explicit plan-driven no (auto=plan_effect_no, source=flow), never via the
    global mechanical default yes.  With no active flow the mechanical yes stays.
    """
    ids = set()
    for o in (offers or []):
        if isinstance(o, dict) and o.get("id") is not None:
            ids.add(str(o.get("id")))
    return "yes" in ids and "no" in ids


def execute_auto(auto, prompt, params, offers, obs=None):
    auto = auto or {}
    params = params or {}
    offers = offers or []
    if prompt == "select_chain":
        o = select_chain_auto_offer(auto, offers)
        if o is not None:
            return {"ok": True, "choice": [_offer_id(o)], "auto": "select_chain"}
        return None
    if prompt == "select_card":
        spec = auto.get("select_card")
        if not isinstance(spec, dict):
            return None
        r = _execute_auto_select_card(spec, params, offers)
        if not r:
            return None
        r["auto"] = "select_card"
        return r
    if prompt == "select_option":
        spec = auto.get("select_option")
        if not isinstance(spec, dict):
            return None
        opts = [o for o in offers if isinstance(o, dict) and o.get("kind") == "option"]
        idx = int(spec.get("index", 0))
        if 0 <= idx < len(opts):
            return {"ok": True, "choice": [_offer_id(opts[idx])], "auto": "select_option"}
        return None
    if prompt in ("select_effect_yn", "select_yesno"):
        spec = auto.get("select_yesno") if prompt == "select_yesno" else None
        if not isinstance(spec, dict):
            spec = auto.get("select_effect_yn")
        if not isinstance(spec, dict):
            return None
        want = "yes" if spec.get("yes") else "no"
        if any(o.get("id") == want for o in offers):
            return {"ok": True, "choice": [want], "auto": prompt}
        return None
    if prompt == "select_position":
        spec = auto.get("select_position")
        if not isinstance(spec, dict):
            return None
        want = spec.get("position")
        for o in offers:
            if o.get("kind") == "position" and want in str(o.get("label") or ""):
                return {"ok": True, "choice": [_offer_id(o)], "auto": "select_position"}
        return None
    return None


def step_targets_prompt(step, prompt):
    return prompt in (OP_PROMPTS.get(step.get("op")) or ())


def select_chain_offer_for(step, offers, obs=None):
    """0.7.3.7: return the chain offer the flow's next step would answer, or None.

    Side-effect free: used by the integrating host to decide whether to give a
    select_chain window to the flow (pre-written self-chain combo) or fall back
    to the normal single-step LLM (F-01)."""
    if not isinstance(step, dict):
        return None
    if "select_chain" not in (OP_PROMPTS.get(step.get("op")) or ()):
        return None
    try:
        return _match_kind_offer(step, "select_chain", offers or [], obs)
    except Exception:
        return None


_BAILOUT_OPS = ("activate", "summon", "spsummon")


def _bailout_card_present(step, obs):
    """0.7.43: the step's card is visible in our hand/field (but no offer)."""
    cid = step.get("card_id")
    nm = step.get("card")
    you = (obs or {}).get("you") or {}
    for key in ("hand", "monster_zones", "spell_zones"):
        for c in (you.get(key) or []):
            if not isinstance(c, dict):
                continue
            if cid is not None and c.get("id") == cid:
                return True
            if isinstance(nm, str) and nm != "any" and c.get("name") == nm:
                return True
    return False


def _bailout_blocked(step, prompt, obs, auto=True):
    """0.7.43: step that SHOULD have mapped to this prompt but did not."""
    if step.get("critical"):
        return True
    if not auto:
        return False
    if step.get("op") not in _BAILOUT_OPS:
        return False
    if prompt not in (OP_PROMPTS.get(step.get("op")) or ()):
        return False
    return _bailout_card_present(step, obs)


def try_execute(state, prompt, params, offers, obs, bailout=False, bailout_auto=None,
                opp_actions=None, auto_answers=None, prev_obs=None):
    """Map the next step (or auto sub-decision) to the current legal offers.

    Returns {"kind": "done"} | {"kind": "step", choice, step, detail} |
            {"kind": "auto", choice, detail, auto} |
            {"kind": "interrupt", reason, step, detail}.
    Caller advances? No: step/auto already advanced the stack before return.
    """
    skipped = 0
    while skipped <= MAX_STEPS:
        step = peek(state, obs, prompt=prompt, opp_actions=opp_actions)
        if step is None:
            # 2027-01-02 user ruling (compiler answers optional triggers no):
            # the action is still in flight (open_actions) but the plan has no
            # remaining step; an optional select_effect_yn is NOT a reason to
            # interrupt or to fall back to mechanical yes -- the active flow
            # explicitly declines it (source=flow, auto=plan_effect_no).
            if (prompt == "select_effect_yn" and plan_declines_effect_yn(offers)
                    and isinstance(state.get("open_actions"), list)
                    and state.get("open_actions")):
                state["auto_executed"] = int(state.get("auto_executed", 0)) + 1
                return {"kind": "auto", "choice": ["no"], "auto": "plan_effect_no",
                        "source": "flow",
                        "detail": ("active flow action settlement with no remaining step: "
                                   "unwritten optional select_effect_yn answered no (plan-driven)")}
            return {"kind": "done"}
        if step.get("op") in ("try", "any"):
            # 2027-01-02 control-flow RFC §2.3: the integrating host resolves control
            # nodes against the live snapshot BEFORE try_execute.  Reaching
            # here means an unresolved control node (wiring error / derive on
            # an unresolved template): interrupt, never guess a branch.
            return {"kind": "interrupt", "reason": "control_node_unresolved",
                    "step": step,
                    "detail": "try/any 控制节点未解析：运行期/提交层应先按当前快照探针选中分支"}
        _direct_phase = bool(current_phase_anchor(state))
        if step.get("op") == "phase":
            # NOTE: a waiting phase (not reached yet) is NOT returned here: an
            # AUTO prompt (flow.auto / forced unique) still answers the current
            # prompt while the flow waits; only if the prompt cannot be answered
            # does the bottom of the loop surface kind=wait.
            if step.get("_phase_error"):
                return {"kind": "interrupt",
                        "reason": (step.get("_phase_reason")
                                   or "phase_transition_unavailable"),
                        "step": step, "detail": step.get("_phase_error")}
            _trans = step.get("_phase_transition")
            if _trans:
                # Instant phase declaration at the engine prompt that carries
                # the transition offer (battle / mp2 / end): play that offer.
                _tstep = dict(step)
                _tstep["op"] = _trans
                _tres = execute_step(_tstep, prompt, params, offers, obs)
                if _tres.get("ok"):
                    _tres = dict(_tres)
                    _tres["detail"] = ("phase %s transition (%s)" % (
                        step.get("phase"), _tres.get("detail") or _trans))
                    _out = _complete_flow_step(state, step, _tres, prompt, obs,
                                               _direct_phase)
                    if str(step.get("phase") or "") == "End":
                        _consume_trailing_end(state, obs, prompt)
                    return _out
                return {"kind": "interrupt", "reason": "phase_transition_unavailable",
                        "step": step,
                        "detail": ("phase %s 需要当前 prompt 的 %s offer，但当前 offers 没有匹配项"
                                   "（prompt=%s, op=%s）；转阶段只能从允许的决策面发起"
                                   % (step.get("phase"), _trans, prompt, _trans))}
        if step.get("op") == "end":
            if step.get("_end_error"):
                return {"kind": "interrupt",
                        "reason": step.get("_end_reason") or "end_not_in_end_phase",
                        "step": step, "detail": step.get("_end_error")}
            # `end` = the turn really ends: a no-prompt declaration consumed
            # once the engine is in our End Phase.  Remaining End-phase chain
            # windows are mechanically passed (end_declared).
            advance(state)
            try:
                state["_end_declared"] = {"turn": (obs or {}).get("turn"), "at": prompt}
            except Exception:
                pass
            skipped += 1
            continue
        if step.get("op") == "announce":
            # dryrun-only declaration modeling.  The live controller never gets
            # announce_card prompts (WindBot's own AI answers the real
            # declaration), so skip this step at runtime.
            advance(state)
            skipped += 1
            continue
        if step.get("op") == "opponent":
            _ev = match_opponent_step(step, obs, opp_actions=opp_actions, state=state)
            if _ev is not None:
                _mark_opp_seen(state, _ev)
                state["last_opponent_match"] = {
                    k: _ev.get(k) for k in ("id", "kind", "name", "card_id", "source")
                    if _ev.get(k) is not None}
                advance(state)
                skipped += 1
                continue
            _kind = (step.get("match") or {}).get("kind")
            if _scope_on_mismatch(state) == "interrupt":
                return {"kind": "interrupt", "reason": "opponent_scope_not_matched",
                        "step": step,
                        "detail": "opponent action did not match match.kind=%s" % _kind}
            if not _skip_scope(state):
                advance(state)
            skipped += 1
            continue
        if step.get("when") and not check_when(step.get("when"), obs):
            # 2026-12-31 hard rule: no optional skipping.  A committed plan
            # whose step condition is false interrupts (replan); it never
            # silently skips ahead.
            return {"kind": "interrupt", "reason": "step_precondition_false",
                    "step": step, "detail": "step when condition is false"}
        _po = step.get("prompt_only")
        if isinstance(_po, list) and _po and prompt not in _po:
            return {"kind": "interrupt", "reason": "prompt_only_mismatch",
                    "step": step, "detail": "step only allowed on %s, current prompt is %s" % (
                        ",".join(str(x) for x in _po), prompt)}
        if step.get("op") == "assert":
            # 2026-12-31 assert: a checkpoint, not a prompt answer.  Evaluated
            # only once the previous action's resolution prompts are drained
            # (an AUTO prompt is answered by flow.auto first); otherwise a
            # post-attack assert could fire before battle damage is applied.
            if prompt not in AUTO_PROMPTS:
                _base = state.get("assert_baseline")
                if not isinstance(_base, dict):
                    _base = capture_assert_baseline(obs)
                    state["assert_baseline"] = _base
                _ev = evaluate_assert(step, obs, _base)
                _out = ("pass" if _ev.get("status") == "pass"
                        else ("unknown" if _ev.get("status") == "unknown" else "fail"))
                state.setdefault("_assert_results", []).append({
                    "outcome": _out, "id": step.get("id"), "label": _ev.get("label"),
                    "message": _ev.get("message"), "checks": (_ev.get("checks") or [])[:12]})
                if _out == "pass":
                    advance(state)
                    skipped += 1
                    continue
                return {"kind": "interrupt", "reason": "assert_failed", "step": step,
                        "detail": _ev.get("message"), "assert": _ev}
            # AUTO prompt: fall through; the normal path below answers it with
            # flow.auto or reports prompt_mismatch when no auto mapping exists.
        # 2027-01-01 select_unselect_card: one select_card step answers the
        # engine toggle loop.  The plan state machine lives in the flow state;
        # the select_card step is consumed only when the target set is reached
        # and the engine accepted finish (or auto-proceeded after the last
        # toggle).
        _upan = state.get("unselect_plan")
        if _upan is not None or (prompt == "select_unselect_card"
                                 and step.get("op") == "select_card"):
            if _upan is None:
                _upan, _uerr = _build_unselect_plan(step, params, offers, obs)
                if _uerr or _upan is None:
                    return {"kind": "interrupt", "reason": "step_no_legal_mapping",
                            "step": step,
                            "detail": "select_unselect_card: " + str(_uerr or "no plan")}
                state["unselect_plan"] = _upan
            _uact = _unselect_next_action(_upan, prompt, offers)
            _ukind = _uact.get("kind")
            if _ukind == "auto_done":
                state.pop("unselect_plan", None)
                _complete_flow_step(state, step, {"choice": []}, prompt, obs,
                                     _direct_phase)
                continue
            if _ukind == "fail":
                state.pop("unselect_plan", None)
                return {"kind": "interrupt", "reason": "step_no_legal_mapping",
                        "step": step,
                        "detail": "select_unselect_card: " + str(_uact.get("detail") or "")}
            if _ukind in ("finish", "cancel"):
                state.pop("unselect_plan", None)
                _ures = {"choice": [_ukind],
                         "detail": "select_card on select_unselect_card: " + _ukind}
                return _complete_flow_step(state, step, _ures, prompt, obs,
                                           _direct_phase)
            _uo = _uact.get("offer") or {}
            state["unselect_plan"] = {"targets": list(_upan.get("targets") or []),
                                       "empty": bool(_upan.get("empty")),
                                       "auto_ok": bool(_uact.get("auto_ok"))}
            return {"kind": "step", "step": step, "choice": [_offer_id(_uo)],
                    "detail": "select_card on select_unselect_card: toggle %s"
                              % str(_uo.get("id"))}
        res = execute_step(step, prompt, params, offers, obs)
        if res.get("ok"):
            return _complete_flow_step(state, step, res, prompt, obs, _direct_phase)
        if res.get("effect_yn_no"):
            # 2027-01-02 plan-driven yn: the explicit chain effect=N target is
            # NOT the effect the engine is asking about (same card, another
            # effect).  Decline this window; the pending chain step stays for
            # its own select_chain window.  This is not a mechanic default and
            # never consumes the step.
            return {"kind": "auto", "choice": ["no"], "auto": "plan_effect_no",
                    "source": "flow",
                    "detail": res.get("detail") or "explicit chain effect plan declines this yn window"}
        # 2027-01-02 unique-select = assert (user ruling): a written select step
        # for a forced/unique window whose prompt was already answered by an
        # automatic layer (practice forced offer / forced unique / mechanic /
        # policy / exp default) -- or whose result the observation already
        # proves (engine auto-settled it without a prompt) -- is SATISFIED.
        # Advance and continue; never interrupt with prompt_mismatch.  Only
        # single/forced windows and select-family steps are eligible; a
        # multi-offer window or any other step keeps the no-skip rule.
        _sat = _select_assert_satisfied(step, prompt, offers, obs, auto_answers,
                                       prev_obs=prev_obs)
        if _sat is not None:
            _sat = dict(_sat)
            _sat.update({"outcome": "pass", "kind": "select_assert",
                         "id": step.get("id"),
                         "label": step.get("label") or ("select %s" % step.get("op")),
                         "message": ("唯一/强制选择已由自动层或引擎结算满足；"
                                     "按 assert 通过并继续 flow"),
                         "step_op": step.get("op"), "at_prompt": prompt})
            # 2027-01-02 spectator/UI additive: the satisfied checkpoint keeps
            # its source location and card identity so the event can show
            # 第N步 自动满足(assert) with the exact step (never a guess).
            if step.get("_src_path"):
                _sat["step_path"] = step.get("_src_path")
            _sat_names = []
            for _nk in ("names", "name_contains", "text_contains"):
                _nv = step.get(_nk)
                if isinstance(_nv, list):
                    for _nx in _nv:
                        if _nx not in (None, "") and _nx not in _sat_names:
                            _sat_names.append(_nx)
                elif _nv not in (None, ""):
                    if _nv not in _sat_names:
                        _sat_names.append(_nv)
            for _nk in ("card", "card_id", "name"):
                _nv = step.get(_nk)
                if _nv in (None, ""):
                    continue
                if isinstance(_nv, list):
                    for _nx in _nv:
                        if _nx not in (None, "") and _nx not in _sat_names:
                            _sat_names.append(_nx)
                elif _nv not in _sat_names:
                    _sat_names.append(_nv)
            if _sat_names:
                _sat["step_names"] = list(_sat_names)[:8]
            state.setdefault("_assert_results", []).append(_sat)
            advance(state)
            skipped += 1
            continue
        if bailout and _bailout_blocked(step, prompt, obs, auto=(True if bailout_auto is None else bool(bailout_auto))):
            # 0.7.43 flow bailout: the card is right there but no legal offer maps
            # (activation condition unmet, zone full, ...).  Do not silently skip
            # the rest of the plan; hand this decision point straight back to LLM.
            return {"kind": "interrupt", "reason": "flow_blocked_bailout",
                    "step": step,
                    "detail": "card in visible hand/field but no legal offer maps to the step -> bail out to LLM"}
        if step_targets_prompt(step, prompt):
            return {"kind": "interrupt", "reason": "step_no_legal_mapping",
                    "step": step, "detail": "no legal offer maps to this step"}
        if prompt == "select_effect_yn" and plan_declines_effect_yn(offers):
            # 2027-01-02 user ruling: an ACTIVE flow that did not write this
            # optional trigger (action step without chain, or an explicit chain
            # for another effect) answers the yn window with an explicit no.
            # This is plan-driven (source=flow, auto=plan_effect_no) and is
            # checked BEFORE the mechanical default yes; the global mechanic
            # default itself is unchanged for windows without an active flow.
            state["auto_executed"] = int(state.get("auto_executed", 0)) + 1
            return {"kind": "auto", "choice": ["no"], "auto": "plan_effect_no",
                    "source": "flow",
                    "detail": ("active flow did not declare this optional effect: "
                               "select_effect_yn answered no (plan-driven, not mechanic yes)")}
        if prompt in AUTO_PROMPTS:
            # 2027-01-01 flow.auto removed: unconditional mechanic defaults
            # (select_card count=min / option 0 / position face_up_attack /
            # select_place first legal / yn default yes) are handled here.
            ar = mechanic_auto(prompt, params, offers, obs)
            if ar and ar.get("ok"):
                state["auto_executed"] = int(state.get("auto_executed", 0)) + 1
                return {"kind": "auto", "choice": ar["choice"],
                        "detail": ar.get("detail") or "", "auto": ar.get("auto")}
        # 2026-12-31 forced single-offer auto (parameter-omission family): a
        # unique option / a yes-no prompt without a 'no' offer needs no written
        # step -- the engine's answer is forced.  An explicit flow.auto mapping
        # for this prompt stays an assertion (a failed auto is not replaced).
        if prompt in FORCED_SINGLE_PROMPTS:
            fc = forced_single_choice(prompt, offers)
            if fc:
                state["auto_executed"] = int(state.get("auto_executed", 0)) + 1
                return {"kind": "auto", "choice": fc,
                        "detail": "forced unique offer (no step needed)",
                        "auto": "forced_unique"}
        if step.get("op") == "phase":
            if step.get("_phase_wait"):
                # Instant phase declaration not reached yet: the flow stays
                # installed and the normal decision layers answer this prompt.
                return {"kind": "wait", "reason": "phase_not_reached",
                        "step": step, "detail": step.get("_phase_detail") or ""}
            return {"kind": "interrupt",
                    "reason": (step.get("_phase_reason")
                               or "phase_transition_unavailable"),
                    "step": step,
                    "detail": step.get("_phase_error") or "phase declaration status error"}
        # 2027-01-01 wording fix: list the canonical step op first and make
        # clear the parenthesised names are ENGINE PROMPTS the step answers
        # (select_card answers both select_card and select_unselect_card
        # prompts; select_unselect_card is not a writable op).
        _answers = OP_PROMPTS.get(step.get("op")) or ()
        _detail = (("next step is %s (answers %s prompts), current prompt is %s" % (
                    step.get("op"), "/".join(_answers), prompt))
            if _answers else
            ("next step is %s (answers no engine prompt), current prompt is %s" % (
                step.get("op"), prompt)))
        if prompt == "select_unselect_card":
            # 2027-01-01 r12 follow-up: the same actionable wording as the
            # dryrun sidecar.  select_unselect_card IS modeled (one select_card
            # step answers it); the real gap is the missing step in effect{}.
            _detail += ("；select_unselect_card 由现有 select_card 步骤合并回答：请把 "
                        "select_card [目标卡...] count=N 补到当前动作的 effect{} 内（不新增 op；"
                        "运行时自动逐个 toggle，满足 min/max 后 finish）")
        return {"kind": "interrupt", "reason": "prompt_mismatch",
                "step": step, "detail": _detail}
    return {"kind": "interrupt", "reason": "too_many_optional_skips",
            "step": peek(state, obs, prompt=prompt, opp_actions=opp_actions),
            "detail": "optional skip limit exceeded"}


def mechanic_choice(prompt, params, offers):
    """Deterministic choice for prompts the real engine asks but neither the
    flow DSL nor the controller deliberately decides (dryrun
    mechanic-defaults.ts).  Only select_place / select_disfield reach the
    controller with real offers; mirror the dryrun rule: take the first
    ``count`` legal place offers in offer order (WindBot-style default)."""
    if prompt not in ("select_place", "select_disfield"):
        return None
    try:
        count = max(1, int((params or {}).get("count") or 1))
    except Exception:
        count = 1
    ids = [str(o.get("id")) for o in (offers or [])
           if isinstance(o, dict) and o.get("kind") == "place" and o.get("id")]
    if len(ids) < count:
        return None
    return ids[:count]


def consume_leading_choice_duplicate(state, prompt, params, offers, obs, choice,
                                      opp_actions=None):
    """0.7.39: consume a flow's leading step when it merely repeats this choice.

    An LLM answer often carries both ``choice`` (the action it is taking now)
    and a freshly authored ``flow`` whose step 1 is the *same* action
    (round-26 ebaf T9 大黄蜂 activate; round-27 52c7 T6 mp2).  The choice is
    returned to WindBot after installation, so without this the next decision
    asks the flow for the same action again -> step_no_legal_mapping /
    prompt_mismatch -> replan / abandon.

    Returns ``(state, consumed)``.  ``state`` is a deep copy advanced past the
    duplicated leading step only when the flow maps that step to exactly the
    choice already being returned; otherwise the input state is returned
    unchanged (no mutation)."""
    try:
        s2 = copy.deepcopy(state)
        r = try_execute(s2, prompt, params, offers, obs, opp_actions=opp_actions)
        if r.get("kind") in ("step", "auto") and list(r.get("choice") or []) == list(choice or []):
            return s2, True
    except Exception:
        pass
    return state, False


def _strip_phase_runtime_markers(obj):
    """Remove peek()'s runtime-only phase markers from a doc tree (in place)."""
    _keys = ("_phase_wait", "_phase_transition", "_phase_error", "_phase_reason",
             "_phase_detail", "_end_error", "_end_reason")
    if isinstance(obj, dict):
        for k in _keys:
            obj.pop(k, None)
        for v in list(obj.values()):
            if isinstance(v, (dict, list)):
                _strip_phase_runtime_markers(v)
    elif isinstance(obj, list):
        for v in obj:
            if isinstance(v, (dict, list)):
                _strip_phase_runtime_markers(v)


def derive_entry_choice(doc, prompt, params, offers, obs, opp_actions=None):
    """2027-01-01 choice-optional contract: derive the answer to the CURRENT
    prompt from the flow's executable entry.

    The mapping is the SAME try_execute used for install-time leading-step
    dedup, so the derived answer is exactly what the first executable step
    would play:
      * plain flow: first executable step (leading control nodes resolved);
        an auto / forced-unique answer counts as the entry;
      * phase anchor: the first step inside the matched anchor (try_execute
        enters the block only when the anchor's phase/surface matches the
        current prompt; a non-matching anchor is a located error);
      * dynamic entry: the submission-time entry was flattened by the parser,
        so the entry is the first executable step of the suffix.

    Pure: runs on a fresh state, never mutates the document or a live flow.
    Returns {ok: True, choice, kind: step|auto, source, step, detail} or
    {ok: False, reason, step, detail}; the caller annotates the step to a
    1-based source line with flow_locate.annotate_errors.
    """
    try:
        # Fresh STATE but reference the caller's step objects: try_execute only
        # advances state frames / appends copies, so the doc is not mutated and
        # the returned step can be located by identity (step_path_of) for a
        # 1-based source line on derivation errors.
        _doc = doc if isinstance(doc, dict) else {}
        st = new_state(_doc, "derive_entry")
        st["stack"] = [{"k": "seq", "steps": _doc.get("steps") or [], "i": 0}]
        r = try_execute(st, prompt, params if isinstance(params, dict) else {},
                        list(offers or []), obs if isinstance(obs, dict) else {},
                        opp_actions=opp_actions)
        # 2027-01-01: peek() marks the phase step objects with runtime keys
        # (_phase_transition/_phase_wait/...).  The trial above references the
        # caller's step objects directly, so strip those markers before the caller
        # validates/installs the same document (otherwise validate_flow rejects
        # the extra fields: "field '_phase_transition' not allowed for op phase").
        _strip_phase_runtime_markers(_doc)
    except Exception as exc:
        return {"ok": False, "reason": "derive_error",
                "detail": (type(exc).__name__ + ": " + str(exc))[:240],
                "step": None}
    if isinstance(r, dict) and r.get("kind") in ("step", "auto"):
        return {"ok": True, "choice": list(r.get("choice") or []),
                "kind": r.get("kind"),
                "source": ("flow_entry" if r.get("kind") == "step"
                           else ("auto:" + str(r.get("auto") or "auto"))),
                "step": r.get("step") if isinstance(r.get("step"), dict) else None,
                "detail": str(r.get("detail") or "")[:200]}
    if isinstance(r, dict) and r.get("kind") == "done":
        return {"ok": False, "reason": "flow_entry_empty",
                "detail": "flow 的可执行入口为空：没有步骤能回答当前 prompt",
                "step": None}
    r = r if isinstance(r, dict) else {}
    return {"ok": False,
            "reason": str(r.get("reason") or "flow_entry_unmapped"),
            "detail": str(r.get("detail") or "")[:300],
            "step": r.get("step") if isinstance(r.get("step"), dict) else None}


def step_path_of(doc, target):
    """Locate a step dict by identity and return its JSON path (or None).

    Used to attach a 1-based source line to choice-derivation errors (the
    derived entry step lives in the same document object handed to compile).
    """
    if not isinstance(doc, dict) or not isinstance(target, dict):
        return None

    def walk(steps, where):
        if not isinstance(steps, list):
            return None
        for i, s in enumerate(steps):
            if not isinstance(s, dict):
                continue
            w = "%s[%d]" % (where, i)
            if s is target:
                return w
            for key in ("follow", "then", "else", "steps", "pre_steps"):
                r = walk(s.get(key), w + "." + key)
                if r:
                    return r
            for ci, case in enumerate(s.get("cases") or []):
                r = walk((case or {}).get("steps"), "%s.cases[%d].steps" % (w, ci))
                if r:
                    return r
            r = walk(s.get("default"), w + ".default")
            if r:
                return r
            body = s.get("body")
            if isinstance(body, dict) and body is target:
                return w + ".body"
            for bi, b in enumerate(s.get("branches") or []):
                if isinstance(b, dict):
                    if b is target:
                        return "%s.branches[%d]" % (w, bi)
                    r = walk(b.get("steps"), "%s.branches[%d].steps" % (w, bi))
                    if r:
                        return r
        return None

    return walk(doc.get("steps"), "steps")


def _strip_runtime_keys(obj):
    if isinstance(obj, dict):
        return dict((k, _strip_runtime_keys(v)) for k, v in obj.items()
                    if not str(k).startswith("_"))
    if isinstance(obj, list):
        return [_strip_runtime_keys(x) for x in obj]
    return obj


def step_path_by_value(doc, target):
    """Locate a step by STRUCTURAL equality (runtime stack steps are deep copies
    and cannot be matched by identity).  Runtime-internal _keys are ignored."""
    if not isinstance(doc, dict) or not isinstance(target, dict):
        return None
    want = _strip_runtime_keys(target)

    def walk(steps, where):
        if not isinstance(steps, list):
            return None
        for i, s in enumerate(steps):
            if not isinstance(s, dict):
                continue
            w = "%s[%d]" % (where, i)
            if _strip_runtime_keys(s) == want:
                return w
            for key in ("follow", "then", "else", "steps", "pre_steps"):
                r = walk(s.get(key), w + "." + key)
                if r:
                    return r
            for ci, case in enumerate(s.get("cases") or []):
                r = walk((case or {}).get("steps"), "%s.cases[%d].steps" % (w, ci))
                if r:
                    return r
            r = walk(s.get("default"), w + ".default")
            if r:
                return r
            body = s.get("body")
            if isinstance(body, dict) and _strip_runtime_keys(body) == want:
                return w + ".body"
            for bi, b in enumerate(s.get("branches") or []):
                if isinstance(b, dict):
                    if _strip_runtime_keys(b) == want:
                        return "%s.branches[%d]" % (w, bi)
                    r = walk(b.get("steps"), "%s.branches[%d].steps" % (w, bi))
                    if r:
                        return r
        return None

    return walk(doc.get("steps"), "steps")


def annotate_step_paths(doc):
    """Return a deep copy of *doc* with runtime-only ``_src_path`` on steps.

    The runtime stack works on deep copies of the steps, so matching an
    interrupted step back to its canonical path by equality (step_path_by_value)
    is ambiguous when identical steps appear twice, and needs the full original
    document (not persisted in state).  Storing the canonical path as a runtime
    key right on each step lets the controller map a runtime interrupt/dryrun
    step back to its text line (line_map) or JSON source position
    (flow_locate) without guessing by step ordinal.  Keys starting with '_' are
    ignored by validate_flow/step_path_by_value and are stripped from dryrun
    payloads by remaining_doc().
    """
    if not isinstance(doc, dict):
        return doc
    out = copy.deepcopy(doc)

    def _tag(steps, prefix):
        if not isinstance(steps, list):
            return
        for i, s in enumerate(steps):
            if not isinstance(s, dict):
                continue
            p = "%s[%d]" % (prefix, i)
            s["_src_path"] = p
            for key in ("follow", "then", "else", "steps", "pre_steps"):
                if isinstance(s.get(key), list):
                    _tag(s.get(key), p + "." + key)
            body = s.get("body")
            if isinstance(body, dict):
                body["_src_path"] = p + ".body"
            for bi, b in enumerate(s.get("branches") or []):
                if isinstance(b, dict):
                    bp = "%s.branches[%d]" % (p, bi)
                    b["_src_path"] = bp
                    if isinstance(b.get("steps"), list):
                        _tag(b["steps"], bp + ".steps")
            for ci, case in enumerate(s.get("cases") or []):
                if isinstance(case, dict):
                    _tag(case.get("steps"), "%s.cases[%d].steps" % (p, ci))
            if isinstance(s.get("default"), list):
                _tag(s.get("default"), p + ".default")
            plan = s.get("opponent_plan")
            if isinstance(plan, dict):
                for key in ("cost", "effect"):
                    if isinstance(plan.get(key), list):
                        _tag(plan.get(key), p + ".opponent_plan." + key)

    _tag(out.get("steps"), "steps")
    return out


def describe(state, obs, limit=5):
    """Compact description of a flow for prompts/logs (no secrets)."""
    lines = ["flow_id=%s source=%s 已执行=%s 自动子决策=%s 中断=%s 重规划=%s" % (
        state.get("flow_id"), state.get("source"), state.get("steps_executed", 0),
        state.get("auto_executed", 0), state.get("interrupts", 0), state.get("replans", 0))]
    # peek() mutates stack as it resolves control nodes; work on a copy.
    copied = copy.deepcopy(state)
    shown = 0
    while shown < limit:
        st = peek(copied, obs)
        if st is None:
            break
        lines.append("step: " + json.dumps(st, ensure_ascii=False)[:220])
        advance(copied)
        shown += 1
    return lines


# 0.7.15: pre-main phase policy (ygo-phase-policy/1) — declare which phases
# before Main1 deserve an action.  Everything else in Draw/Standby auto-passes
# (no deliberation); windows match phase + hand/state conditions + offer card.
PHASE_SCHEMA = "ygo-phase-policy/1"
PHASE_MODES = ("auto_pass", "ask")
PHASE_PHASES = ("Draw", "Standby")


def phase_plan_errors(plan, where="phase_policy"):
    errors = []
    if not isinstance(plan, dict):
        return [where + " must be an object"]
    for k in plan:
        if k not in ("schema", "mode", "windows", "note"):
            errors.append(where + " has unknown field " + str(k))
    if plan.get("schema") not in (None, PHASE_SCHEMA):
        errors.append(where + ".schema must be " + repr(PHASE_SCHEMA))
    if plan.get("mode", "auto_pass") not in PHASE_MODES:
        errors.append(where + ".mode must be one of " + "/".join(PHASE_MODES))
    wins = plan.get("windows")
    if not isinstance(wins, list):
        errors.append(where + ".windows must be a list")
        return errors
    if len(wins) > 30:
        errors.append(where + ": too many windows (max 30)")
    seen = set()
    for i, w in enumerate(wins):
        ww = "%s.windows[%d]" % (where, i)
        if not isinstance(w, dict):
            errors.append(ww + " must be an object")
            continue
        for k in w:
            if k not in ("id", "action", "cards", "card", "phase_in", "when", "note"):
                errors.append(ww + " has unknown field " + str(k))
        wid = w.get("id")
        if not isinstance(wid, str) or not re.match(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,39}$", wid or ""):
            errors.append(ww + ".id must match ^[A-Za-z0-9][A-Za-z0-9_.-]{0,39}$")
        elif wid in seen:
            errors.append(ww + ".id duplicate: " + wid)
        else:
            seen.add(wid)
        if w.get("action") not in RESPONSE_ACTIONS:
            errors.append(ww + ".action must be one of " + "/".join(RESPONSE_ACTIONS))
        pi = w.get("phase_in")
        if not isinstance(pi, list) or not pi or any(x not in PHASE_PHASES for x in pi):
            errors.append(ww + ".phase_in must be a non-empty list of " + "/".join(PHASE_PHASES))
        cards = _response_window_cards(w)
        if w.get("action") == "respond" and not cards:
            errors.append(ww + " respond needs cards")
        if "when" in w:
            _validate_when(w.get("when"), ww + ".when", errors)
        if "note" in w and (not isinstance(w.get("note"), str) or len(w.get("note")) > 300):
            errors.append(ww + ".note must be a string <= 300 chars")
    return errors


def validate_phase_plan(plan, where="phase_policy"):
    errs = phase_plan_errors(plan, where)
    if errs:
        raise FlowError(errs)
    return plan


def evaluate_phase_plan(plan, prompt, params, offers, obs):
    """Evaluate the pre-main phase policy on our own Draw/Standby select_chain."""
    if not isinstance(plan, dict) or prompt != "select_chain":
        return None
    obs = obs or {}
    if obs.get("turn_player") != "you":
        return None
    phase = obs.get("phase")
    if phase not in PHASE_PHASES:
        return None
    if bool((params or {}).get("any_forced")):
        return None
    offers = [o for o in (offers or []) if isinstance(o, dict)]
    ids = set(str(o.get("id")) for o in offers)
    chain_offers = [o for o in offers
                    if str(o.get("kind") or "") == "chain" and str(o.get("id")) != "no"]
    for w in plan.get("windows") or []:
        if not isinstance(w, dict):
            continue
        if phase not in (w.get("phase_in") or []):
            continue
        when = w.get("when") or {}
        if when and not check_when(when, obs):
            continue
        cards = _response_window_cards(w)
        matched = []
        for o in chain_offers:
            nm = _offer_name(o)
            if cards:
                if nm and any(nm == c or c in nm for c in cards):
                    matched.append(o)
            else:
                matched.append(o)
        if not matched:
            continue
        action = w.get("action") or "ask"
        reason = str(w.get("note") or "")[:200]
        if action == "pass":
            if "no" in ids:
                return {"decision": "pass", "choice": ["no"], "rule_id": w.get("id"),
                        "reason": reason}
            continue
        if action == "ask":
            return {"decision": "ask", "rule_id": w.get("id"), "reason": reason}
        return {"decision": "respond", "choice": [str(matched[0].get("id"))],
                "rule_id": w.get("id"), "card": _offer_name(matched[0]), "reason": reason}
    if str(plan.get("mode") or "auto_pass") == "auto_pass" and "no" in ids:
        return {"decision": "pass", "choice": ["no"], "rule_id": "phase_auto_pass",
                "reason": "own pre-main phase: no phase window matched -> auto pass"}
    return None


def phase_plan_lines(plan, prompt=None, obs=None):
    lines = []
    if not isinstance(plan, dict):
        return lines
    wins = plan.get("windows") or []
    lines.append("阶段策略 phase_policy mode=%s windows=%d（自己回合 Draw/Standby：未命中→auto pass 不调 LLM）" % (
        plan.get("mode", "auto_pass"), len(wins)))
    for w in wins[:10]:
        if not isinstance(w, dict):
            continue
        lines.append("- %s [%s] phases=%s cards=%s when=%s%s" % (
            w.get("id"), w.get("action"), ",".join(w.get("phase_in") or []),
            ",".join(_response_window_cards(w)[:4]) or "-",
            json.dumps(w.get("when") or {}, ensure_ascii=False, separators=(",", ":")),
            (" note=" + str(w.get("note"))[:60]) if w.get("note") else ""))
    lines.append('阶段规划必须产出完整 flow 文件（不是只写 phase_policy/plan 文本）：在当前回合用 flow_file 提交 ygo-flow/1，包含要发动的卡/动作及之后所有必然后续 prompt（select_option/select_card/select_chain/select_effect_yn/select_position 等）的结算步骤；可用 follow 或 flow.auto + resolution_fallback。先 flow_tool write→compile/dryrun，通过后提交。phase_policy 仅作 Draw/Standby select_chain 窗口自动响应的补充：{"schema":"ygo-phase-policy/1","mode":"auto_pass","windows":[...]}。')
    lines.append("阶段窗口按 phase + 手牌/场面条件（when 可用 you_hand_names_any 等）+ offer 卡名匹配；respond=自动发该卡，ask=交 LLM，pass=自动不连锁。自己回合 Draw/Standby 默认全部 pass。")
    return lines
