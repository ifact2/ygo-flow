#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
# Copyright (c) 2027 YgoPlayer contributors
"""Build ygo-card-contract/1 card contracts from OCGCore Lua scripts.

Static, stdlib-only extraction of the behaviour contract of a card:
  * timings: RegisterEffect SetType / SetCode / SetRange / SetHintTiming /
    SetProperty / SetCountLimit (trigger event, phases, speed/type, forced)
  * cost: SetCost function body -> REASON_COST actions + cost selections
  * prompts: every Duel.SelectMatchingCard / SelectTarget / SelectYesNo /
    SelectOption / aux.SelectFromOptions / group:Select ... in cost/target/
    operation code, with player/zones/count/filter/hint.

The contract is advisory.  The real OCGCORE (compile/dryrun) is the
authority; calibration is merged from a separate JSON file.

Bring your own card data: point --ygopro-dir at a local YGOPro data directory
(or set YGOPRO_DIR) that contains cards.cdb and script/c<id>.lua.  This
repository ships no card scripts, card database, card text or generated
contracts.  Keep generated output local: it contains card data derived from
the upstream database and scripts.

Usage:
  python tools/card_contract_extractor/build_card_contracts.py --all
  python tools/card_contract_extractor/build_card_contracts.py --card 12345678
  python tools/card_contract_extractor/build_card_contracts.py --deck <name> --decks-dir <dir>
  ... [--ygopro-dir DIR] [--out DIR] [--calibration FILE]
"""
import argparse
import ast
import glob
import hashlib
import io
import json
import os
import re
import sqlite3
import sys

SCHEMA = "ygo-card-contract/1"
SCHEMA_VERSION = 1
EXTRACTOR = "ygo-card-contract-extractor"
EXTRACTOR_VERSION = "2027-01-01.3"

DEFAULT_OUT_NAME = "card_contracts"
DEFAULT_DECKS_DIR_NAME = "decks"

# --- OCGCore card type bits -------------------------------------------------
T_MONSTER, T_SPELL, T_TRAP = 0x1, 0x2, 0x4
T_NORMAL, T_EFFECT, T_FUSION, T_RITUAL = 0x10, 0x20, 0x40, 0x80
T_TUNER, T_SYNCHRO, T_TOKEN = 0x1000, 0x2000, 0x4000
T_QUICKPLAY, T_CONTINUOUS, T_EQUIP, T_FIELD = 0x10000, 0x20000, 0x40000, 0x80000
T_COUNTER, T_FLIP, T_XYZ = 0x100000, 0x200000, 0x800000
T_PENDULUM, T_LINK = 0x1000000, 0x4000000

LOCATION_TEXT = {
    "LOCATION_DECK": "卡组", "LOCATION_HAND": "手牌",
    "LOCATION_MZONE": "怪兽区", "LOCATION_SZONE": "魔法陷阱区",
    "LOCATION_GRAVE": "墓地", "LOCATION_REMOVED": "除外",
    "LOCATION_BANISHED": "除外", "LOCATION_EXTRA": "额外卡组",
    "LOCATION_ONFIELD": "场上", "LOCATION_FZONE": "场地区",
    "LOCATION_PZONE": "灵摆区", "LOCATION_OVERLAY": "超量素材",
    "LOCATION_EMZONE": "额外怪兽区",
}
PHASE_TEXT = {
    "PHASE_DRAW": "抽牌阶段", "PHASE_STANDBY": "准备阶段",
    "PHASE_MAIN1": "主要阶段1", "PHASE_BATTLE_START": "战斗阶段开始",
    "PHASE_BATTLE_STEP": "战斗步骤", "PHASE_DAMAGE": "伤害步骤",
    "PHASE_DAMAGE_CAL": "伤害计算", "PHASE_BATTLE": "战斗阶段",
    "PHASE_MAIN2": "主要阶段2", "PHASE_END": "结束阶段",
}
EVENT_TEXT = {
    "EVENT_FREE_CHAIN": "自由时点（可在主要阶段/连锁窗口发动）",
    "EVENT_STARTUP": "决斗开始时", "EVENT_PHASE": "阶段开始时",
    "EVENT_CHAINING": "连锁发动时", "EVENT_CHAIN_SOLVING": "连锁处理时",
    "EVENT_CHAIN_SOLVED": "连锁处理后", "EVENT_CHAIN_END": "连锁结束时",
    "EVENT_CHAIN_NEGATED": "连锁被无效时", "EVENT_CHAIN_DISABLED": "连锁被无效时",
    "EVENT_SUMMON_SUCCESS": "召唤成功时", "EVENT_SPSUMMON_SUCCESS": "特殊召唤成功时",
    "EVENT_FLIP_SUMMON_SUCCESS": "反转召唤成功时", "EVENT_SUMMON": "召唤之际",
    "EVENT_FLIP": "反转时", "EVENT_DESTROYED": "被破坏时", "EVENT_DESTROY": "破坏时",
    "EVENT_LEAVE_FIELD": "离场时", "EVENT_LEAVE_FIELD_P": "自身离场时",
    "EVENT_REMOVE": "被除外时", "EVENT_TO_GRAVE": "被送去墓地时",
    "EVENT_REMOVE_SUCCESS": "除外成功时",
    "EVENT_ATTACK_DECLARED": "攻击宣言时", "EVENT_BATTLE_DESTROYED": "被战斗破坏时",
    "EVENT_BATTLE_DESTROYING": "战斗破坏时", "EVENT_BATTLED": "那次战斗结束后",
    "EVENT_DAMAGE_CALCULATING": "伤害计算时", "EVENT_DAMAGE_CALCULATE": "伤害计算时",
    "EVENT_CHANGE_POS": "表示形式变更时", "EVENT_TARGETED": "成为效果对象时",
    "EVENT_DRAW": "抽卡时", "EVENT_DISCARD": "被丢弃时",
    "EVENT_BATTLE_START": "战斗阶段开始时", "EVENT_BATTLE_STEP_START": "战斗步骤开始时",
    "EVENT_MAIN_PHASE": "主要阶段开始时", "EVENT_SPELL_ACTIVATING": "魔法发动时",
    "EVENT_SPSUMMON": "特殊召唤之际", "EVENT_BE_BATTLE_TARGET": "成为攻击对象时",
}
TIMING_TEXT = {
    "TIMING_DRAW_PHASE": "抽牌阶段", "TIMING_STANDBY_PHASE": "准备阶段",
    "TIMING_MAIN_END": "主要阶段结束", "TIMING_BATTLE_START": "战斗阶段开始",
    "TIMING_BATTLE_STEP": "战斗步骤", "TIMING_DAMAGE_STEP": "伤害步骤",
    "TIMING_DAMAGE_CAL": "伤害计算", "TIMING_BATTLE_END": "战斗阶段结束",
    "TIMING_END_PHASE": "结束阶段", "TIMING_EQUIP": "装备相关时机",
    "TIMING_SPSUMMON": "特殊召唤时", "TIMING_DESTROY": "破坏时",
    "TIMING_REMOVE": "除外时", "TIMING_TOHAND": "加入手牌时",
    "TIMING_FLIPSUMMON": "反转召唤时", "TIMING_BATTLE_PHASE": "战斗阶段",
}
HINT_TEXT = {
    "HINTMSG_ATOHAND": "加入手牌", "HINTMSG_TOGRAVE": "送去墓地",
    "HINTMSG_REMOVE": "除外", "HINTMSG_SPSUMMON": "特殊召唤",
    "HINTMSG_DESTROY": "破坏", "HINTMSG_TODECK": "返回卡组",
    "HINTMSG_DISCARD": "丢弃", "HINTMSG_DISABLE": "无效",
    "HINTMSG_FACEUP": "表侧卡", "HINTMSG_RTOHAND": "返回手牌",
    "HINTMSG_RELEASE": "解放", "HINTMSG_SELECT": "选择",
    "HINTMSG_CONTROL": "转移控制权", "HINTMSG_SSET": "盖放",
    "HINTMSG_POSCHANGE": "改变表示形式", "HINTMSG_ATTACKTARGET": "攻击对象",
}
RACE_TEXT = {
    "RACE_WARRIOR": "战士", "RACE_SPELLCASTER": "魔法师", "RACE_FAIRY": "天使",
    "RACE_FIEND": "恶魔", "RACE_DEMON": "恶魔", "RACE_ZOMBIE": "不死",
    "RACE_MACHINE": "机械", "RACE_AQUA": "水", "RACE_PYRO": "炎", "RACE_ROCK": "岩石",
    "RACE_WINGEDBEAST": "鸟兽", "RACE_WINGED_BEAST": "鸟兽", "RACE_BEAST": "兽",
    "RACE_BEASTWARRIOR": "兽战士", "RACE_BEAST_WARRIOR": "兽战士",
    "RACE_PLANT": "植物", "RACE_INSECT": "昆虫", "RACE_THUNDER": "雷",
    "RACE_DRAGON": "龙", "RACE_DINOSAUR": "恐龙", "RACE_FISH": "鱼",
    "RACE_SEASERPENT": "海龙", "RACE_SEA_SERPENT": "海龙", "RACE_REPTILE": "爬虫",
    "RACE_PSYCHIC": "念动力", "RACE_DIVINEBEAST": "幻神兽", "RACE_DIVINE_BEAST": "幻神兽",
    "RACE_CREATORGOD": "创造神", "RACE_CREATOR_GOD": "创造神",
    "RACE_WYRM": "幻龙", "RACE_CYBERSE": "电子界", "RACE_ILLUSION": "幻想魔",
}
ATTR_TEXT = {
    "ATTRIBUTE_EARTH": "地", "ATTRIBUTE_WATER": "水", "ATTRIBUTE_FIRE": "炎",
    "ATTRIBUTE_WIND": "风", "ATTRIBUTE_LIGHT": "光", "ATTRIBUTE_DARK": "暗",
    "ATTRIBUTE_DIVINE": "神", "ATTRIBUTE_ALL": "全部属性", "ATTRIBUTE_ILLUSION": "幻",
}

# --- small helpers ---------------------------------------------------------

def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def strip_comments(text):
    text = re.sub(r"--\[(=*)\[.*?\]\1\]", lambda m: "\n" * m.group(0).count("\n"), text, flags=re.S)
    text = re.sub(r"--[^\n]*", "", text)
    return text


def read_paren(text, open_pos):
    """Return (inner, end_pos_exclusive) for the parenthesis at open_pos."""
    depth = 0
    i = open_pos
    n = len(text)
    quote = None
    while i < n:
        ch = text[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in ("\"", "'"):
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return text[open_pos + 1:i], i + 1
        i += 1
    return text[open_pos + 1:], n


def split_args(s):
    """Split top-level comma arguments (balanced parentheses/braces/brackets)."""
    out = []
    depth = 0
    cur = []
    i = 0
    quote = None
    while i < len(s):
        ch = s[i]
        if quote:
            cur.append(ch)
            if ch == "\\":
                if i + 1 < len(s):
                    cur.append(s[i + 1])
                    i += 2
                    continue
            elif ch == quote:
                quote = None
        elif ch in ("\"", "'"):
            quote = ch
            cur.append(ch)
        elif ch in "({[":
            depth += 1
            cur.append(ch)
        elif ch in ")}]":
            depth = max(0, depth - 1)
            cur.append(ch)
        elif ch == "," and depth == 0:
            out.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
        i += 1
    tail = "".join(cur).strip()
    if tail:
        out.append(tail)
    return out


def tokens(s, prefix=None):
    toks = re.findall(r"[A-Za-z_][A-Za-z0-9_]*", str(s or ""))
    if prefix:
        return [t for t in toks if t.startswith(prefix)]
    return toks


def find_calls(text, name):
    """Yield (offset, arg_list) for every call to name("""
    out = []
    for m in re.finditer(re.escape(name) + r"\s*\(", text):
        inner, end = read_paren(text, m.end() - 1)
        out.append((m.start(), split_args(inner), end))
    return out


FUNC_RE = re.compile(r"^(?:local\s+)?function\s+([A-Za-z0-9_.:]+)\s*\(([^)]*)\)\s*$")


def parse_functions(text):
    funcs = {}
    lines = text.split("\n")
    cur = None
    start = 0
    buf = []
    for i, line in enumerate(lines):
        if cur is None:
            m = FUNC_RE.match(line)
            if m:
                cur, start, buf = m.group(1), i + 1, [line]
            continue
        buf.append(line)
        if line.rstrip() == "end" and not line.startswith((" ", "\t")):
            funcs[cur] = {"name": cur, "start": start, "body": "\n".join(buf)}
            cur = None
    return funcs


def line_of(fn, offset):
    return int(fn.get("start") or 1) + fn.get("body", "")[:max(0, offset)].count("\n")


# --- Lua if/elseif/else branch tracking ------------------------------------

def _collapse_ws(s):
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _condition_summary(raw):
    """Best-effort human-readable summary of a Lua branch condition.

    Never guesses: anything that still contains engine calls / unknown
    expressions is marked quality=dynamic and keeps the raw expression."""
    s = _collapse_ws(raw)
    if not s:
        return {"text": "条件（脚本未给出表达式）", "quality": "unknown", "raw": ""}
    t = s
    repl = [
        (r"Duel\.GetLocationCountFromEx\s*\([^()]*\)\s*>\s*0", "额外卡组有可用特召区域"),
        (r"Duel\.GetLocationCountFromEx\s*\([^()]*\)\s*==\s*0", "额外卡组没有可用特召区域"),
        (r"Duel\.GetLocationCount\s*\([^()]*\)\s*>\s*0", "有可用特召区域"),
        (r"Duel\.GetLocationCount\s*\([^()]*\)\s*==\s*0", "无可用特召区域"),
        (r"Duel\.IsExistingMatchingCard\s*\([^()]*\)", "存在符合条件的卡"),
        (r"Duel\.IsExistingTarget\s*\([^()]*\)", "存在符合条件的对象"),
        (r"Duel\.CheckReleaseGroup\s*\([^()]*\)", "有可解放的怪兽"),
        (r"Duel\.IsPlayerCanSpecialSummonMonster\s*\([^()]*\)", "可以特殊召唤怪兽"),
    ]
    for pat, txt in repl:
        t = re.sub(pat, txt, t)
    t = re.sub(r"not\s+存在符合条件的卡", "不存在符合条件的卡", t)
    t = re.sub(r"not\s+存在符合条件的对象", "不存在符合条件的对象", t)
    t = re.sub(r"not\s+有可解放的怪兽", "没有可解放的怪兽", t)
    # x and #x>0 / x and y and #y>0 must be handled before the generic #x rule
    t = re.sub(r"(\w+)\s+and\s+#\1\s*>\s*0", lambda m: "%s 存在且非空" % m.group(1), t)
    t = re.sub(r"(\w+)\s+and\s+(\w+)\s+and\s+#\2\s*>\s*0", lambda m: "%s 且 %s 存在且非空" % (m.group(1), m.group(2)), t)
    t = re.sub(r"#(\w+)\s*>\s*0", lambda m: "%s 非空" % m.group(1), t)
    t = re.sub(r"#(\w+)\s*==\s*0", lambda m: "%s 为空" % m.group(1), t)
    if re.search(r"Duel\.|:\s*Is|GetLocationCount|#\w|[()]|\b(?:and|or|not)\b", t) or re.fullmatch(r"!?\s*[A-Za-z_]\w*", t):
        return {"text": "动态条件：" + s[:110], "quality": "dynamic", "raw": s[:240]}
    return {"text": t[:110], "quality": "static", "raw": s[:240]}


def _lua_word_tokens(body):
    """Identifier/keyword tokens with offsets; skips Lua strings."""
    out = []
    i = 0
    n = len(body)
    while i < n:
        ch = body[i]
        if ch in ("\"", "'"):
            q = ch
            i += 1
            while i < n:
                if body[i] == "\\":
                    i += 2
                    continue
                if body[i] == q:
                    i += 1
                    break
                i += 1
            continue
        if ch == "[" and i + 1 < n and body[i + 1] == "[":
            j = body.find("]]", i + 2)
            i = n if j < 0 else j + 2
            continue
        if ch.isalpha() or ch == "_":
            j = i
            while j < n and (body[j].isalnum() or body[j] == "_"):
                j += 1
            out.append((body[i:j], i))
            i = j
            continue
        i += 1
    return out


def if_branch_segments(body):
    """Return branch segments for every if/elseif/else in a Lua body.

    Each segment: {block,index,label,condition,raw,start,end,line}.  Conditions
    are best-effort summaries (quality dynamic when untranslatable).  Only if
    blocks create branch segments; for/while/function/do/repeat blocks are
    tracked so their `end` tokens do not close an if block by mistake."""
    toks = _lua_word_tokens(body)
    stack = []
    segments = []
    block_seq = 0

    def close_if(offset):
        if stack and stack[-1].get("kind") == "if":
            ent = stack[-1]
            br = ent["branches"][ent["cur"]]
            if br.get("end") is None:
                br["end"] = offset
                segments.append(br)

    i = 0
    while i < len(toks):
        w, pos = toks[i]
        if w == "if":
            j = i + 1
            while j < len(toks) and toks[j][0] != "then":
                j += 1
            cond = body[pos + 2:toks[j][1]] if j < len(toks) else ""
            block_seq += 1
            ent = {"kind": "if", "block": block_seq, "cur": 0, "branches": []}
            ent["branches"].append({"block": block_seq, "index": 1, "label": "if#1",
                                    "condition": _condition_summary(cond), "raw": _collapse_ws(cond),
                                    "start": pos, "end": None,
                                    "line": body.count("\n", 0, pos) + 1})
            stack.append(ent)
            i = j + 1
            continue
        if w == "elseif":
            j = i + 1
            while j < len(toks) and toks[j][0] != "then":
                j += 1
            cond = body[pos + 6:toks[j][1]] if j < len(toks) else ""
            if stack and stack[-1].get("kind") == "if":
                ent = stack[-1]
                close_if(pos)
                idx = len(ent["branches"]) + 1
                ent["branches"].append({"block": ent["block"], "index": idx,
                                        "label": "elseif#%d" % idx,
                                        "condition": _condition_summary(cond), "raw": _collapse_ws(cond),
                                        "start": pos, "end": None,
                                        "line": body.count("\n", 0, pos) + 1})
                ent["cur"] = idx - 1
            i = j + 1
            continue
        if w == "else":
            if stack and stack[-1].get("kind") == "if":
                ent = stack[-1]
                close_if(pos)
                idx = len(ent["branches"]) + 1
                ent["branches"].append({"block": ent["block"], "index": idx,
                                        "label": "else#%d" % idx,
                                        "condition": {"text": "其余情况", "quality": "static", "raw": ""},
                                        "raw": "", "start": pos, "end": None,
                                        "line": body.count("\n", 0, pos) + 1})
                ent["cur"] = idx - 1
            i += 1
            continue
        if w in ("for", "while"):
            stack.append({"kind": "loop", "do_seen": False})
            i += 1
            continue
        if w == "do":
            if stack and stack[-1].get("kind") == "loop" and not stack[-1].get("do_seen"):
                stack[-1]["do_seen"] = True
            else:
                stack.append({"kind": "do"})
            i += 1
            continue
        if w == "function":
            stack.append({"kind": "func"})
            i += 1
            continue
        if w == "repeat":
            stack.append({"kind": "repeat"})
            i += 1
            continue
        if w == "until":
            if stack and stack[-1].get("kind") == "repeat":
                stack.pop()
            i += 1
            continue
        if w == "end":
            if stack:
                ent = stack.pop()
                if ent.get("kind") == "if":
                    br = ent["branches"][ent["cur"]]
                    if br.get("end") is None:
                        br["end"] = pos
                        segments.append(br)
            i += 1
            continue
        i += 1
    for ent in stack:
        if ent.get("kind") == "if":
            for br in ent["branches"]:
                if br.get("end") is None:
                    br["end"] = len(body)
                    segments.append(br)
    return segments


def branch_path_at(segments, offset):
    inside = [s for s in segments if s["start"] <= offset < (s.get("end") if s.get("end") is not None else 1 << 30)]
    inside.sort(key=lambda s: s["start"])
    seen = set()
    out = []
    for s in inside:
        key = (s.get("owner"), s.get("block"))
        if key in seen:
            continue
        seen.add(key)
        out.append(s)
    return out


def _branch_fields(path):
    if not path:
        return {}
    return {"branch": path[-1]["label"],
            "branch_path": " > ".join(s["label"] for s in path),
            "branch_path_id": ">".join("%s@%s:%s" % (s.get("owner") or "fn", s["block"], s["label"]) for s in path),
            "branch_condition": path[-1]["condition"]["text"],
            "branch_condition_raw": path[-1]["condition"].get("raw") or path[-1].get("raw") or "",
            "branch_condition_quality": path[-1]["condition"]["quality"],
            "branch_detail": [{"function": s.get("owner"), "block": s["block"], "label": s["label"],
                                "premise": s["condition"]["text"],
                                "premise_quality": s["condition"]["quality"],
                                "line": s["line"]} for s in path]}


def _is_normal_prompt(p):
    """True when every enclosing branch is the first branch (if#1)."""
    for seg in (p.get("branch_detail") or []):
        if seg.get("label") != "if#1":
            return False
    return True


def prompt_paths(prompts):
    """Additive normal-path vs branch-variant view of a prompt sequence."""
    normal = []
    variants = {}
    order = []
    for p in prompts or []:
        brief = {"prompt": p.get("prompt"), "phase": p.get("phase")}
        if p.get("implicit"):
            brief["implicit"] = True
        if p.get("branch_path_id"):
            brief["branch"] = p.get("branch_path")
        if _is_normal_prompt(p):
            normal.append(brief)
        else:
            key = p.get("branch_path_id") or "variant"
            if key not in variants:
                variants[key] = {"branch": p.get("branch_path"),
                                 "condition": p.get("branch_condition"),
                                 "condition_quality": p.get("branch_condition_quality"),
                                 "prompts": []}
                order.append(key)
            variants[key]["prompts"].append(brief)
    return {"normal": normal, "variants": [variants[k] for k in order]}


def branch_index(prompts):
    """Branch groups (normal and variants) with their prompts and conditions."""
    groups = {}
    order = []
    for p in prompts or []:
        if not p.get("branch_path_id"):
            continue
        key = p.get("branch_path_id")
        if key not in groups:
            groups[key] = {"branch": p.get("branch_path"),
                           "condition": p.get("branch_condition"),
                           "condition_quality": p.get("branch_condition_quality"),
                           "normal": _is_normal_prompt(p), "prompts": []}
            order.append(key)
        item = {"prompt": p.get("prompt"), "phase": p.get("phase")}
        if p.get("implicit"):
            item["implicit"] = True
        groups[key]["prompts"].append(item)
    return [groups[k] for k in order]


def _zone_may_need_place(zone_expr):
    """Can a SpecialSummon with this zone argument ask select_place?

    Engine rule: the player selects the zone only when more than one legal
    place exists (EMZ has two columns; main monster zones up to five).
    zone omitted/0 = any monster zone -> may ask.  A mask without
    MZONE(0x4)/EMZONE(0x60) cannot ask.  Unknown expressions are treated as
    "may ask" (advisory hint; dynamic)."""
    z = str(zone_expr or "").strip()
    if not z or z in ("0", "nil", "false"):
        return True, "any"
    low = z.lower()
    if "LOCATION_EMZONE" in z or "LOCATION_EMZ" in z or "0x60" in low:
        return True, "emz"
    if "LOCATION_MZONE" in z:
        return True, "monster"
    if "LOCATION_ONFIELD" in z:
        return True, "monster"
    if "LOCATION_" in z:
        return False, "other"
    m = re.fullmatch(r"0x[0-9a-fA-F]+|\d+", z)
    if m:
        try:
            v = int(z, 0)
        except ValueError:
            return True, "dynamic"
        if v == 0:
            return True, "any"
        if v & 0x60:
            return True, "emz"
        if v & 0x4:
            return True, "monster"
        return False, "other"
    return True, "dynamic"


# --- effect blocks ---------------------------------------------------------

def parse_setters(block):
    out = {}
    for m in re.finditer(r"\b\w+\s*:\s*(Set[A-Za-z]+)\s*\(", block):
        inner, _ = read_paren(block, m.end() - 1)
        out.setdefault(m.group(1), []).append(inner.strip())
    return out


def _set(setters, name):
    vals = setters.get(name) or []
    return vals[-1] if vals else ""


# --- 2027-01-02 card-text effect ordinal -> engine description mapping -------
# A card's Lua script usually sets one effect text per numbered effect with
# `aux.Stringid(<this card id>, K)`: K=0 is card text ①, K=1 is ②, ...
# (`aux.Stringid(code, id) = code*16+id`).  `effect=N` in the flow DSL means
# the N-th numbered effect (1-based) and the compiler turns it into the engine
# description.  This static mapping is authored from the script's own
# SetDescription offsets; anything that does not map unambiguously is recorded
# as a conflict / unmapped entry and NEVER guessed.
EFFECT_NUMBERS_SCHEMA = "ygo-card-effect-numbers/1"


def _script_int_locals(text):
    """Numeric `local NAME = <int>` constants (for aux.Stringid(id, K))."""
    out = {}
    for m in re.finditer(r"(?:^|[;\s])local\s+([A-Za-z_]\w*)\s*=\s*(\d+)\s*(?:[;\n]|$)", text or ""):
        out[m.group(1)] = int(m.group(2))
    return out


def _safe_int_expr(expr, env):
    """Evaluate a tiny integer expression (numbers, +-*, parentheses, names)."""
    s = str(expr or "").strip()
    if not s:
        return None
    try:
        node = ast.parse(s, mode="eval").body
    except Exception:
        return None

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, int) and not isinstance(n.value, bool):
            return int(n.value)
        if isinstance(n, ast.Name):
            v = env.get(n.id)
            return int(v) if isinstance(v, int) and not isinstance(v, bool) else None
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
            v = ev(n.operand)
            if v is None:
                return None
            return -v if isinstance(n.op, ast.USub) else v
        if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Sub, ast.Mult)):
            a, b = ev(n.left), ev(n.right)
            if a is None or b is None:
                return None
            if isinstance(n.op, ast.Add):
                return a + b
            if isinstance(n.op, ast.Sub):
                return a - b
            return a * b
        return None

    try:
        return ev(node)
    except Exception:
        return None


def _split_call_args(inner):
    parts, depth, cur = [], 0, []
    for ch in str(inner or ""):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(cur).strip())
            cur = []
            continue
        cur.append(ch)
    if cur:
        parts.append("".join(cur).strip())
    return parts


def resolve_set_description(expr, cid, local_nums=None):
    """(desc, offset, quality, kind) for a SetDescription(expr) text.

    Only `aux.Stringid(base, offset)` and plain integer expressions are
    resolved.  The offset is the card-text ordinal - 1; `desc = base*16+offset`.
    """
    raw = str(expr or "").strip()
    if not raw:
        return None, None, "missing", None
    env = dict(local_nums or {})
    env.setdefault("id", int(cid))
    env.setdefault("cid", int(cid))
    m = re.search(r"(?:aux\s*\.\s*)?Stringid\s*\(([^()]*)\)", raw)
    if m:
        parts = _split_call_args(m.group(1))
        if len(parts) == 2:
            base = _safe_int_expr(parts[0], env)
            off = _safe_int_expr(parts[1], env)
            if base is not None and off is not None and off >= 0:
                return base * 16 + off, off, "resolved", "stringid"
        return None, None, "unresolved", "stringid"
    val = _safe_int_expr(raw, env)
    if val is not None:
        return val, None, "resolved", "literal"
    return None, None, "unresolved", None


def empty_effect_numbers(note=None):
    out = {"schema": EFFECT_NUMBERS_SCHEMA, "source": "set_description_offset",
           "numbers": {}, "conflicts": [], "unmapped": []}
    if note:
        out["note"] = note
    return out


def extract_effects(funcs, initial):
    body = initial["body"]
    effects = []
    parsed = {}
    # base local eN=Effect.CreateEffect(c) blocks
    for m in re.finditer(r"local\s+(\w+)\s*=\s*Effect\.CreateEffect\s*\(", body):
        var = m.group(1)
        inner, after = read_paren(body, m.end() - 1)
        reg = re.search(r"(?:\w+\s*:\s*)?RegisterEffect\s*\(\s*" + re.escape(var) + r"\s*[,)]", body[after:])
        if not reg:
            continue
        end = after + reg.end()
        block = body[m.start():end]
        setters = parse_setters(block)
        parsed[var] = {
            "name": var, "setters": setters, "offset": m.start(),
            "line": line_of(initial, m.start()), "created_with": inner.strip(),
        }
    # clones e2=e1:Clone() (+ overrides) registered as e2
    for m in re.finditer(r"local\s+(\w+)\s*=\s*(\w+)\s*:\s*Clone\s*\(", body):
        var, src = m.group(1), m.group(2)
        if var in parsed or src not in parsed:
            continue
        reg = re.search(r"(?:\w+\s*:\s*)?RegisterEffect\s*\(\s*" + re.escape(var) + r"\s*[,)]", body[m.end():])
        if not reg:
            continue
        end = m.end() + reg.start()
        block = body[m.start():end]
        setters = {k: list(v) for k, v in parsed[src]["setters"].items()}
        for k, v in parse_setters(block).items():
            setters[k] = v
        parsed[var] = {
            "name": var, "setters": setters, "offset": m.start(),
            "line": line_of(initial, m.start()), "created_with": parsed[src].get("created_with"),
            "cloned_from": src,
        }
    for var, info in sorted(parsed.items(), key=lambda kv: kv[1]["offset"]):
        effects.append(info)
    return effects, len(re.findall(r"RegisterEffect\s*\(", body))


# --- filter humanisation ---------------------------------------------------

def _tokens_type_text(arg):
    toks = re.findall(r"[A-Za-z_][A-Za-z0-9_]*", arg or "")
    names = [t for t in toks if t.startswith("TYPE_")]
    return "·".join(names) or (arg or "").strip()


class FilterDescriber(object):
    def __init__(self, funcs, card_names=None, depth=0):
        self.funcs = funcs
        self.card_names = card_names or {}
        self.depth = depth
        self.unknown = []

    def name_of(self, expr):
        m = re.search(r"(?:IsCode|GetCode)\s*\(\s*(\d+)\s*\)", expr or "")
        if m:
            nm = self.card_names.get(int(m.group(1)))
            return "「%s」" % nm if nm else "密码" + m.group(1)
        return ""

    def describe_types(self, arg):
        toks = set(t for t in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", arg or "") if t.startswith("TYPE_"))
        labels = []
        if "TYPE_MONSTER" in toks:
            if "TYPE_FUSION" in toks:
                labels.append("融合怪兽")
            if "TYPE_SYNCHRO" in toks:
                labels.append("同调怪兽")
            if "TYPE_XYZ" in toks:
                labels.append("超量怪兽")
            if "TYPE_LINK" in toks:
                labels.append("连接怪兽")
            if "TYPE_RITUAL" in toks:
                labels.append("仪式怪兽")
            if "TYPE_PENDULUM" in toks:
                labels.append("灵摆怪兽")
            if "TYPE_NORMAL" in toks:
                labels.append("通常怪兽")
            elif "TYPE_EFFECT" in toks:
                labels.append("效果怪兽")
            if not labels:
                labels.append("怪兽")
            if "TYPE_TUNER" in toks:
                labels.append("调整")
            if "TYPE_FLIP" in toks:
                labels.append("反转")
            if "TYPE_TOKEN" in toks:
                labels.append("衍生物")
        if "TYPE_SPELL" in toks:
            if "TYPE_QUICKPLAY" in toks:
                labels.append("速攻魔法")
            elif "TYPE_CONTINUOUS" in toks:
                labels.append("永续魔法")
            elif "TYPE_EQUIP" in toks:
                labels.append("装备魔法")
            elif "TYPE_FIELD" in toks:
                labels.append("场地魔法")
            elif "TYPE_RITUAL" in toks:
                labels.append("仪式魔法")
            else:
                labels.append("魔法")
        if "TYPE_TRAP" in toks:
            if "TYPE_COUNTER" in toks:
                labels.append("反击陷阱")
            elif "TYPE_CONTINUOUS" in toks:
                labels.append("永续陷阱")
            else:
                labels.append("陷阱")
        return "·".join(labels) or _tokens_type_text(arg)

    def describe(self, expr, depth=0):
        expr = (expr or "").strip()
        if depth > 4:
            self.unknown.append(expr[:80])
            return "动态（递归过深：" + expr[:60] + "）"
        # unwrap aux.NecroValleyFilter(...) / aux.TargetFilter(...) wrappers
        m = re.match(r"^aux\.[A-Za-z0-9_]+Filter\s*\((.*)\)$", expr)
        if m:
            return self.describe(m.group(1), depth + 1)
        m = re.match(r"^aux\.FilterBoolFunction\(\s*([A-Za-z0-9_.:]+)\s*,(.*)\)$", expr)
        if m:
            base = self._builtin_or_func(m.group(1), m.group(2), depth)
            return base
        m = re.match(r"^aux\.TRUE$", expr)
        if m:
            return "任意卡"
        if expr in ("nil", ""):
            return "任意卡"
        # built-in Card.IsX used directly as filter
        if "." in expr and "(" not in expr:
            return self._func_desc(expr, depth)
        return self._builtin_or_func(expr, "", depth)

    def _builtin_or_func(self, name, extra, depth):
        name = (name or "").strip()
        if name.startswith("Card."):
            return self._builtin_card(name[5:], extra)
        if name in self.funcs:
            return self._func_desc(name, depth)
        self.unknown.append(name[:80])
        return "动态（未解析谓词 " + name[:60] + "）"

    def _builtin_card(self, fn, extra):
        args = split_args(extra) if extra else []
        arg = args[0] if args else ""
        if fn == "IsType":
            return self.describe_types(arg)
        if fn == "IsSetCard":
            return "系列" + arg.strip()
        if fn == "IsCode":
            return "卡名" + self.name_of("IsCode(" + arg + ")")
        if fn == "IsRace":
            return RACE_TEXT.get(arg.strip(), "种族" + arg.strip()) + "族"
        if fn == "IsAttribute":
            return ATTR_TEXT.get(arg.strip(), "属性" + arg.strip()) + "属性"
        if fn == "IsLevelBelow":
            return "等级≤" + arg.strip()
        if fn == "IsLevelAbove":
            return "等级≥" + arg.strip()
        if fn == "IsLevel":
            return "等级=" + arg.strip()
        if fn == "IsRank":
            return "阶级=" + arg.strip()
        if fn == "IsAbleToHand":
            return "可加入手牌"
        if fn in ("IsAbleToGrave", "IsAbleToGraveAsCost"):
            return "可送去墓地"
        if fn in ("IsAbleToRemove", "IsAbleToRemoveAsCost"):
            return "可除外"
        if fn == "IsAbleToDeck":
            return "可返回卡组"
        if fn == "IsAbleToExtra":
            return "可返回额外卡组"
        if fn in ("IsCanBeSpecialSummoned", "IsSpecialSummonable"):
            return "可特殊召唤"
        if fn == "IsFaceup":
            return "表侧"
        if fn == "IsFacedown":
            return "里侧"
        if fn in ("IsFaceupEx", "IsFaceupEx?"):
            return "表侧（或墓地表侧）"
        if fn == "IsAbleToDeckOrExtraAsCost":
            return "可返回卡组/额外卡组（作为cost）"
        if fn == "IsAbleToHandAsCost":
            return "可加入手牌（作为cost）"
        if fn == "IsCanBeFusionMaterial":
            return "可作为融合素材"
        if fn == "IsSummonable":
            return "可召唤"
        if fn == "IsLocation":
            return "位于" + self.location(arg)
        if fn == "IsControler":
            return "由" + ("对方" if arg.strip() == "1-tp" else ("自己" if arg.strip() == "tp" else arg.strip())) + "控制"
        self.unknown.append("Card." + fn)
        return "动态（Card." + fn + "(" + extra[:40] + ")）"

    def location(self, arg):
        parts = [p.strip() for p in str(arg or "").split("+")]
        out = []
        for p in parts:
            if not p or p == "0":
                continue
            t = LOCATION_TEXT.get(p)
            if t:
                out.append(t)
            else:
                self.unknown.append(p)
                out.append("动态位置" + p)
        return "·".join(out) or "任意区域"

    def _func_desc(self, name, depth):
        if name.startswith("Card."):
            return self._builtin_card(name[5:], "")
        fn = self.funcs.get(name)
        if not fn:
            self.unknown.append(name)
            return "动态（未找到函数 " + name[:60] + "）"
        body = fn.get("body", "")
        if re.search(r"\b(for|while|repeat)\b", body):
            self.unknown.append(name + " (loop)")
            return "动态（含循环：" + name + "）"
        # keep only the return expression (first return)
        m = re.search(r"\breturn\s+(.+?)(?:\n\s*end\b|$)", body, flags=re.S)
        if not m:
            self.unknown.append(name + " (no return)")
            return "动态（无 return：" + name + "）"
        expr = m.group(1).strip()
        # strip line comments/newlines
        expr = " ".join(x.strip() for x in expr.split("\n"))
        desc = self._describe_expr(expr, depth + 1)
        if self.unknown:
            return desc + "（动态过滤：" + name.split(".")[-1] + "）"
        return desc

    def _describe_expr(self, expr, depth):
        # nested Duel.IsExistingMatchingCard / IsExistingTarget -> existence clause
        if "Duel.IsExisting" in expr:
            parts = []
            for m in re.finditer(r"(Duel\.IsExisting(?:MatchingCard|Target))\s*\(", expr):
                inner, _ = read_paren(expr, m.end() - 1)
                a = split_args(inner)
                if len(a) >= 5:
                    fdesc = self.describe(a[0], depth + 1)
                    pl = self.player(a[1])
                    zones = self.zones(a[2], a[3])
                    parts.append("存在≥%s 张 %s%s 的 %s" % (a[4].strip(), pl, zones, fdesc))
            if parts:
                extra = self._describe_expr(re.sub(r"Duel\.IsExisting(?:MatchingCard|Target)\s*\([^)]*\)", "", expr), depth + 1)
                self.unknown.append("nested-existence")
                return "；".join(parts) + ("；" + extra if extra else "")
        # split across top-level and/or (simple heuristic)
        if " or " in expr:
            self.unknown.append("or")
            return "或（" + expr[:80] + "）"
        parts = []
        for piece in re.split(r"\s+and\s+", expr):
            piece = piece.strip()
            if not piece or piece in ("true", "1"):
                continue
            if piece.startswith("(") and piece.endswith(")"):
                piece = piece[1:-1].strip()
            neg = False
            if piece.startswith("not "):
                neg, piece = True, piece[4:].strip()
            d = None
            m = re.match(r"^(?:c|tg|sg|g|tc|sc|card):([A-Za-z0-9_]+)\s*\((.*)\)$", piece, flags=re.S)
            if m:
                d = self._predicate(m.group(1), m.group(2), depth)
            else:
                m2 = re.match(r"^([A-Za-z0-9_.:]+)\s*\((.*)\)$", piece, flags=re.S)
                if m2:
                    nm, inner = m2.group(1), m2.group(2)
                    if nm in self.funcs:
                        d = self._func_desc(nm, depth + 1)
                    elif nm.startswith("Duel."):
                        d = "动态（" + piece[:60] + "）"
                        self.unknown.append(nm)
                    elif nm.startswith("Card."):
                        d = self._builtin_card(nm[5:], inner)
                    elif nm.startswith("aux."):
                        d = "辅助判断（" + nm + "）"
                        self.unknown.append(nm)
                    else:
                        d = "动态（" + piece[:60] + "）"
                        self.unknown.append(nm)
                else:
                    d = "动态（" + piece[:60] + "）"
                    self.unknown.append(piece[:40])
            parts.append(("非" if neg else "") + d)
        return "·".join(p for p in parts if p) or "任意卡"

    def player(self, arg):
        a = str(arg or "").strip()
        if a in ("tp", "0"):
            return "自己"
        if a in ("1-tp", "1"):
            return "对方"
        return "动态玩家(" + a + ")"

    def zones(self, s_arg, o_arg):
        s = self.location(s_arg)
        o = self.location(o_arg)
        if o in ("", "任意区域") or not str(o_arg or "").strip() or str(o_arg).strip() == "0":
            return s
        if s == o:
            return "双方" + s
        return s + "/" + o

    def _predicate(self, fn, inner, depth):
        args = split_args(inner)
        a0 = args[0].strip() if args else ""
        if fn == "IsSetCard":
            return "系列" + a0
        if fn in ("IsCode", "GetCode"):
            return "卡名" + self.name_of("IsCode(" + a0 + ")")
        if fn == "IsType":
            return self.describe_types(a0)
        if fn == "IsRace":
            return RACE_TEXT.get(a0, "种族" + a0) + "族"
        if fn == "IsAttribute":
            return ATTR_TEXT.get(a0, "属性" + a0) + "属性"
        if fn == "IsLevelBelow":
            return "等级≤" + a0
        if fn == "IsLevelAbove":
            return "等级≥" + a0
        if fn == "IsLevel":
            return "等级=" + a0
        if fn == "IsRank":
            return "阶级=" + a0
        if fn == "IsRankBelow":
            return "阶级≤" + a0
        if fn == "IsRankAbove":
            return "阶级≥" + a0
        if fn == "IsLinkBelow":
            return "连接值≤" + a0
        if fn == "IsLinkAbove":
            return "连接值≥" + a0
        simple = {
            "IsAbleToHand": "可加入手牌", "IsAbleToGrave": "可送去墓地",
            "IsAbleToGraveAsCost": "可送去墓地", "IsAbleToRemove": "可除外",
            "IsAbleToRemoveAsCost": "可除外", "IsAbleToDeck": "可返回卡组",
            "IsAbleToExtra": "可返回额外卡组", "IsCanBeSpecialSummoned": "可特殊召唤",
            "IsSpecialSummonable": "可特殊召唤", "IsFaceup": "表侧", "IsFacedown": "里侧",
            "IsLinkSummonable": "可连接召唤", "IsXyzSummonable": "可超量召唤",
            "IsSynchroSummonable": "可同调召唤", "IsFusionSummonable": "可融合召唤",
            "IsRitualSummonable": "可仪式召唤", "IsNormalSummonable": "可通常召唤",
            "IsSSetable": "可盖放", "IsReleasable": "可解放", "IsReleasableByEffect": "可解放",
            "IsDiscardable": "可丢弃", "IsCanBeEffectTarget": "可成为效果对象",
            "IsCanBeBattleTarget": "可成为攻击对象", "IsCanBeDisabledByEffect": "可被无效",
            "IsControlerCanBeChanged": "可转移控制权", "IsAbleToChangeControler": "可转移控制权",
            "IsDisabled": "效果无效", "IsImmuneToEffect": "不受效果影响", "IsTuner": "调整怪",
            "IsNotTuner": "非调整怪", "IsLink": "连接怪兽", "IsXyz": "超量怪兽",
            "IsSynchro": "同调怪兽", "IsFusion": "融合怪兽", "IsRitual": "仪式怪兽",
            "IsPendulum": "灵摆怪兽", "IsFlip": "反转怪兽", "IsSpirit": "灵魂怪兽",
            "IsUnion": "同盟怪兽", "IsGemini": "二重怪兽", "IsSpecialSummoned": "特殊召唤的",
            "IsSummoned": "召唤的", "IsLocation": None, "IsControler": None,
            "GetSequence": None, "IsPreviousPosition": None, "IsPreviousLocation": None,
            "IsPreviousControler": None, "IsPreviousSetCard": None, "IsReason": None,
            "GetPreviousSequence": None, "GetPreviousTypeOnField": None,
            "IsCanBeRitualMaterial": "可作为仪式素材", "IsCanBeFusionMaterial": "可作为融合素材",
            "IsCanBeSynchroMaterial": "可作为同调素材", "IsCanBeXyzMaterial": "可作为超量素材",
            "IsCanBeLinkMaterial": "可作为连接素材", "IsLinkSetCard": "连接素材系列",
            "IsLinkAttribute": "连接素材属性", "IsLinkRace": "连接素材种族",
        }
        if fn in simple and simple[fn]:
            return simple[fn]
        if fn == "IsLocation":
            return "位于" + self.location(a0)
        if fn == "IsControler":
            return "由" + self.player(a0) + "控制"
        if fn == "IsPreviousPosition":
            return "之前是" + a0
        if fn == "IsPreviousLocation":
            return "之前在" + self.location(a0)
        if fn == "IsPreviousControler":
            return "之前由" + self.player(a0) + "控制"
        if fn == "IsPreviousSetCard":
            return "之前系列" + a0
        if fn == "IsReason":
            return "因" + a0
        if fn == "IsLinkSetCard":
            return "连接素材系列" + a0
        if fn == "IsLinkAttribute":
            return "连接素材属性" + a0
        if fn == "GetSequence":
            return "序号" + ("<5（主怪兽区）" if inner.strip() == "" and False else "")
        self.unknown.append(fn)
        return "动态（" + fn + "(" + inner[:40] + ")）"


# --- effect analysis --------------------------------------------------------

PROMPT_PATTERNS = [
    ("select_card", "matching", r"Duel\.SelectMatchingCard"),
    ("select_card", "target", r"Duel\.SelectTarget"),
    ("select_yesno", "yesno", r"Duel\.SelectYesNo"),
    ("select_effect_yn", "effect_yesno", r"Duel\.SelectEffectYesNo"),
    ("select_option", "option", r"Duel\.SelectOption"),
    ("select_option", "options_table", r"aux\.SelectFromOptions"),
    ("select_position", "position", r"Duel\.SelectPosition"),
    ("select_release", "release", r"Duel\.SelectReleaseGroup(?:Ex)?"),
    ("select_tribute", "tribute", r"Duel\.SelectTribute"),
    ("select_disable_field", "disable_field", r"Duel\.SelectDisableField"),
    ("select_card", "same_count", r"aux\.SelectSameCount"),
    ("select_card", "target_from_field_first", r"aux\.SelectTargetFromFieldFirst"),
    ("select_card", "card_from_field_first", r"aux\.SelectCardFromFieldFirst"),
]

COST_ACTION_PATTERNS = [
    (r"Duel\.Release\s*\(", "解放"),
    (r"Duel\.DiscardHand\s*\(", "丢弃手牌"),
    (r"Duel\.SendtoGrave\s*\(", "送去墓地"),
    (r"Duel\.PayLPCost\s*\(", "支付LP"),
    (r"Duel\.RemoveOverlayCard\s*\(", "取除超量素材"),
    (r"Duel\.CheckRemoveOverlayCard\s*\(", "取除超量素材"),
    (r"Duel\.ChangeToDefense\s*\(", "改为守备表示"),
    (r"Duel\.RemoveOverlay\s*\(", "取除超量素材"),
]

BUILTIN_COST = {
    "aux.bfgcost": "把这张卡从墓地除外（cost）",
    "aux.bfg_cost": "把这张卡从墓地除外（cost）",
    "aux.thcost": "把这张卡从手牌丢弃（cost）",
    "aux.selfdestroy": "破坏这张卡（cost）",
}


class EffectAnalyzer(object):
    def __init__(self, funcs, card_names=None):
        self.funcs = funcs
        self.card_names = card_names or {}
        self.notes = []

    def _hint_before(self, parent_body, absolute_offset, prefix_line_fn=None):
        # hint closest before the prompt call in the same function body
        best = None
        for m in re.finditer(r"Duel\.Hint\s*\(", parent_body):
            if m.start() >= absolute_offset:
                break
            inner, _ = read_paren(parent_body, m.end() - 1)
            toks = re.findall(r"HINTMSG_[A-Z0-9_]+", inner)
            if toks:
                for t in toks:
                    if t.startswith("HINTMSG_"):
                        best = t
        return best

    def analyze_fn(self, fn_name, phase, effect_name, depth=0, parent_hint=None, inherited_branch=None):
        """Return (prompts, unresolved) for a function and its callees in call order.

        Prompts get additive branch fields (branch/branch_path/condition) when
        they sit inside a Lua if/elseif/else block.  Duel.SpecialSummon calls
        that may make the engine ask select_place get a synthetic implicit
        place prompt at the summon site."""
        fn = self.funcs.get(fn_name)
        if not fn:
            return [], [{"function": fn_name, "phase": phase, "reason": "function_not_in_script"}]
        events = []
        unresolved = []
        inherited = list(inherited_branch or [])
        body = fn["body"]
        hdr_end = body.find("\n") + 1 if "\n" in body else len(body)
        segments = if_branch_segments(body)
        for seg in segments:
            seg["owner"] = fn_name
        # collect prompt calls and script-function calls with offsets
        cands = []
        for prompt, kind, pat in PROMPT_PATTERNS:
            for m in re.finditer(pat + r"\s*\(", body):
                inner, end = read_paren(body, m.end() - 1)
                cands.append((m.start(), "prompt", prompt, kind, m.group(0).rstrip("(").strip(), inner, m.end(), end))
        for m in re.finditer(r"(?<![\w.])([A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*)\s*\(", body):
            nm = m.group(1)
            if nm.startswith(("Duel.", "aux.", "Card.", "Effect.", "c:", "e:", "tp:", "g:", "sg:", "tg:")):
                continue
            if nm in self.funcs and nm not in ("s.initial_effect",):
                cands.append((m.start(), "call", nm, None, None, None, None, None))
        for m in re.finditer(r"(?<![\w.])([A-Za-z_][A-Za-z0-9_]*)\s*:\s*Select\s*\(", body):
            inner, end = read_paren(body, m.end() - 1)
            cands.append((m.start(), "group_select", m.group(1), "group", m.group(0), inner, m.end(), end))
        for m in re.finditer(r"(?<![\w.])([A-Za-z_][A-Za-z0-9_]*)\s*:\s*SelectSubGroup\s*\(", body):
            inner, end = read_paren(body, m.end() - 1)
            cands.append((m.start(), "group_select_sub", m.group(1), "group", m.group(0), inner, m.end(), end))
        # drop matches from the function header itself (self-recursion duplicates)
        cands = [c for c in cands if c[0] >= hdr_end]
        # remove nested prompt calls that are inside arguments of another prompt? rare; keep order
        cands.sort(key=lambda x: x[0])
        # merge prompt/callee items with SpecialSummon sites by source offset
        items = [(c[0], 1, "cand", c) for c in cands]
        for site in self._summon_sites(fn, body):
            items.append((site["offset"], 0, "summon_site", site))
        items.sort(key=lambda x: (x[0], x[1]))
        for off, _rank, item_kind, payload in items:
            path = inherited + branch_path_at(segments, off)
            bfields = _branch_fields(path)
            if item_kind == "summon_site":
                ev = self._place_prompt(fn_name, payload, phase, effect_name, bfields)
                if ev:
                    events.append(ev)
                continue
            c = payload
            kind = c[1]
            if kind == "call":
                if depth >= 4:
                    unresolved.append({"function": c[2], "phase": phase, "reason": "depth"})
                    continue
                sub_p, sub_u = self.analyze_fn(c[2], phase, effect_name, depth + 1, parent_hint,
                                               inherited_branch=path)
                events.extend(sub_p)
                unresolved.extend(sub_u)
                continue
            if kind == "group_select":
                var = c[2]
                args = split_args(c[5])
                if len(args) < 3:
                    continue
                ev = self._group_prompt(fn, var, args, body, c[0], phase, effect_name, "group_select")
                if ev:
                    ev.update(bfields)
                    events.append(ev)
                continue
            if kind == "group_select_sub":
                ev = {"prompt": "select_unselect_card", "phase": phase, "effect": effect_name,
                      "kind": "select_sub_group", "function": fn_name, "flow_supported": True,
                      "line": line_of(fn, c[0]), "min": None, "max": None,
                      "players": [], "zones": [],
                      "filter": {"text": "从组合中选出满足条件的子集合（SelectSubGroup；候选/数量动态）",
                                  "quality": "dynamic", "raw": c[5]},
                      "hint": self._hint_before(body, c[0]),
                      "note": "SelectSubGroup → 引擎 prompt select_unselect_card；ygo-flow 3.0 用 select_card 步骤回答"
                              "（运行时按目标卡逐张 toggle），按真实 offers/dryrun 为准" }
                events.append(ev)
                continue
            # direct prompt
            prompt, pkind, raw_name, inner, start, end = c[2], c[3], c[4], c[5], c[0], c[7]
            ev = self._direct_prompt(fn, fn_name, body, prompt, pkind, raw_name, inner, start, phase, effect_name)
            if ev:
                ev["hint"] = self._hint_before(body, start)
                ev.update(bfields)
                events.append(ev)
        return events, unresolved

    SUMMON_CALLS = (
        ("Duel.SpecialSummon", 7),
        ("Duel.SpecialSummonStep", 7),
        ("Duel.SpecialSummonGroup", 6),
        ("Duel.SpecialSummonRule", None),
    )

    def _summon_sites(self, fn, body):
        out = []
        for api, zone_idx in self.SUMMON_CALLS:
            for m in re.finditer(re.escape(api) + r"\s*\(", body):
                inner, end = read_paren(body, m.end() - 1)
                args = split_args(inner)
                if zone_idx is None:
                    zone = args[-1] if len(args) >= 4 else ""
                else:
                    zone = args[zone_idx] if len(args) > zone_idx else ""
                may, zkind = _zone_may_need_place(zone)
                if not may:
                    continue
                out.append({"offset": m.start(), "api": api, "zone": zone, "zone_kind": zkind,
                            "raw": body[m.start():end].strip(), "line": line_of(fn, m.start())})
        out.sort(key=lambda x: x["offset"])
        return out

    def _place_prompt(self, fn_name, site, phase, effect_name, bfields):
        zk = site.get("zone_kind")
        if zk == "emz":
            ftext = ("特召到额外怪兽区域（zone=0x60/EMZONE）：额外怪兽区有2格；存在多个合法落位时"
                     "引擎会问放置位置（select_place）")
        elif zk == "dynamic":
            ftext = ("特召落位参数 %s 为动态：存在多个合法落位时引擎可能问放置位置（select_place）"
                     % (site.get("zone") or "?"))
        else:
            ftext = ("怪兽区特召落位（zone=%s）：主怪兽区/额外怪兽区存在多个合法位置时"
                     "引擎会问放置位置（select_place）") % (site.get("zone") or "0")
        return {"prompt": "select_place", "phase": phase, "effect": effect_name,
                "kind": "implicit_place", "function": fn_name, "line": site.get("line"),
                "implicit": True, "dynamic": zk != "static", "flow_supported": True,
                "api": site.get("api"), "zone_arg": site.get("zone") or "0",
                "raw_call": (site.get("raw") or "")[:200],
                "filter": {"text": ftext, "quality": "dynamic", "raw": (site.get("raw") or "")[:240]},
                "note": ("引擎在特召后询问放置位置（可能）：仅当存在多个合法落位时询问；flow 写 "
                         "place zone=... column=... 或 place 序号；不写则由默认决策链"
                         "（经验默认 > mechanic 首个合法位）覆盖，不会改变卡效"),
                **bfields}

    def _group_prompt(self, fn, var, args, body, offset, phase, effect_name, kind):
        # args[0] is usually tp/1-tp; find the group assignment for var
        group_expr = self._resolve_group(body, var)
        # locate local assignment text for the variable
        minmax = (args[1].strip() if len(args) > 1 else "", args[2].strip() if len(args) > 2 else "")
        if group_expr and group_expr.strip().startswith("Duel.GetFieldGroup"):
            m = re.match(r"Duel\.GetFieldGroup\s*\(", group_expr.strip())
            inner, _ = read_paren(group_expr.strip(), m.end() - 1)
            a = split_args(inner)
            return {"prompt": "select_card", "phase": phase, "effect": effect_name,
                    "kind": kind, "function": fn["name"], "line": line_of(fn, offset),
                    "min": self._to_int(minmax[0]), "max": self._to_int(minmax[1]),
                    "players": [self._player(a[0]) if a else "动态"],
                    "zones": [self._zone(a[1] if len(a) > 1 else "", a[2] if len(a) > 2 else "")],
                    "filter": {"text": "任意卡", "quality": "dynamic", "raw": group_expr},
                    "group_expr": group_expr}
        if group_expr:
            m = re.match(r"Duel\.GetMatchingGroup\s*\(", group_expr.strip())
            if m:
                inner, _ = read_paren(group_expr.strip(), m.end() - 1)
                a = split_args(inner)
                fd = FilterDescriber(self.funcs, self.card_names, 0)
                ftext = fd.describe(a[0], 0) if a else "任意卡"
                quality = "dynamic" if fd.unknown or ("动态" in ftext) else "static"
                return {"prompt": "select_card", "phase": phase, "effect": effect_name,
                        "kind": kind, "function": fn["name"], "line": line_of(fn, offset),
                        "min": self._to_int(minmax[0]), "max": self._to_int(minmax[1]),
                        "players": [self._player(a[1]) if len(a) > 1 else "动态"],
                        "zones": [self._zone(a[2] if len(a) > 2 else "", a[3] if len(a) > 3 else "")],
                        "filter": {"text": ftext, "quality": quality, "raw": group_expr},
                        "group_expr": group_expr}
        # unresolved group var -> still a real prompt, candidates dynamic
        return {"prompt": "select_card", "phase": phase, "effect": effect_name,
                "kind": kind, "function": fn["name"], "line": line_of(fn, offset),
                "min": self._to_int(minmax[0]), "max": self._to_int(minmax[1]),
                "players": [], "zones": [],
                "filter": {"text": "动态（分组变量 %s 由复杂逻辑构造）" % var,
                           "quality": "unknown", "raw": var},
                "group_expr": None}

    def _resolve_group(self, body, var):
        # local var = expr | var = expr (never ==); prefer a real group construction
        vals = []
        for m in re.finditer(r"(?:local\s+)?" + re.escape(var) + r"\s*=(?!=)\s*([^\n]+)", body):
            vals.append(m.group(1).strip())
        for v in vals:
            for start in ("Duel.GetMatchingGroup(", "Duel.GetFieldGroup("):
                i = v.find(start)
                if i >= 0:
                    _inner, end = read_paren(v, i + len(start) - 1)
                    return v[i:end]
        return vals[0] if vals else None

    def _to_int(self, s):
        s = str(s or "").strip()
        return int(s) if s.isdigit() else None

    def _player(self, a):
        a = str(a or "").strip()
        if a in ("tp", "0"):
            return "自己"
        if a in ("1-tp", "1"):
            return "对方"
        return "动态"

    def _zone(self, s_arg, o_arg):
        fd = FilterDescriber(self.funcs, self.card_names, 0)
        s = fd.location(s_arg)
        o = fd.location(o_arg)
        if o in ("", "任意区域") or str(o_arg or "").strip() in ("", "0"):
            return s
        return ("双方" + s) if s == o else (s + "/" + o)

    def _direct_prompt(self, fn, fn_name, body, prompt, pkind, raw_name, inner, start, phase, effect_name):
        args = split_args(inner)
        base = {"prompt": prompt, "phase": phase, "effect": effect_name,
                "kind": pkind, "function": fn_name, "line": line_of(fn, start)}
        if prompt == "select_card" and pkind in ("matching", "target"):
            if len(args) < 7:
                base["filter"] = {"text": "动态（参数不足）", "quality": "unknown", "raw": inner[:160]}
                return base
            fd = FilterDescriber(self.funcs, self.card_names, 0)
            ftext = fd.describe(args[1], 0)
            quality = "dynamic" if fd.unknown or ("动态" in ftext) else "static"
            base.update({"min": self._to_int(args[5]), "max": self._to_int(args[6]),
                         "players": [self._player(args[2])],
                         "zones": [self._zone(args[3], args[4])],
                         "filter": {"text": ftext, "quality": quality, "raw": args[1]}})
            if pkind == "target":
                base["kind"] = "select_target"
                base["note"] = "取对象选择（flow 用 select_card 回答）"
            return base
        if prompt == "select_card" and pkind == "same_count":
            base["prompt"] = "select_unselect_card"
            base["flow_supported"] = True
            base["note"] = ("引擎对 aux.SelectSameCount 发 select_unselect_card（不是 select_card）；"
                            "ygo-flow 3.0 用 select_card 步骤回答该 prompt"
                            "（运行时按目标卡逐张 toggle），flow_supported 只是本提取器的静态提示")
            base["filter"] = {"text": "动态（等量选择：%s）" % inner[:120],
                              "quality": "dynamic", "raw": inner}
            return base
        if prompt == "select_card":
            base["note"] = "取对象/选卡（%s）" % pkind
            base["filter"] = {"text": "动态（%s）" % inner[:120], "quality": "unknown", "raw": inner}
            return base
        if prompt == "select_yesno":
            base["ask"] = args[1] if len(args) > 1 else ""
            base["filter"] = {"text": "是/否（若只有一个合法选项会强制自动结算）",
                              "quality": "static", "raw": inner[:160]}
            return base
        if prompt == "select_effect_yn":
            base["ask"] = args[2] if len(args) > 2 else (args[1] if len(args) > 1 else "")
            base["filter"] = {"text": "是否发动/是否适用（effect_yn）",
                              "quality": "static", "raw": inner[:160]}
            return base
        if prompt == "select_option":
            if pkind == "options_table":
                opts = max(0, len(args) - 1)
            else:
                opts = max(0, len(args) - 1)
            base["option_count"] = opts
            base["options"] = args[1:9]
            base["filter"] = {"text": "%d 个选项（按出现顺序 0 基编号；选项文本见卡文/desc 表达式）" % opts,
                              "quality": "static", "raw": inner[:240]}
            return base
        if prompt == "select_position":
            base["filter"] = {"text": "表示形式选择", "quality": "static", "raw": inner[:160]}
            base["options"] = args[1:6]
            return base
        if prompt in ("select_release", "select_tribute"):
            if len(args) >= 7:
                fd = FilterDescriber(self.funcs, self.card_names, 0)
                ftext = fd.describe(args[1], 0)
                quality = "dynamic" if fd.unknown or ("动态" in ftext) else "static"
                base.update({"min": self._to_int(args[5]), "max": self._to_int(args[6]),
                             "players": [self._player(args[2])],
                             "zones": [self._zone(args[3], args[4])],
                             "filter": {"text": ftext, "quality": quality, "raw": args[1]}})
            else:
                base["filter"] = {"text": "动态（%s）" % inner[:120], "quality": "unknown", "raw": inner}
            return base
        base["filter"] = {"text": "动态（%s）" % inner[:120], "quality": "unknown", "raw": inner}
        return base


# --- cost analysis ---------------------------------------------------------

def analyze_cost(analyzer, ref, effect_name):
    """Return cost dict {has_cost, actions, prompts, raw, note}."""
    ref = (ref or "").strip()
    if not ref:
        return {"has_cost": False, "actions": [], "prompts": [], "raw": ""}
    if ref in BUILTIN_COST:
        return {"has_cost": True, "actions": [BUILTIN_COST[ref]], "prompts": [], "raw": ref}
    fn = analyzer.funcs.get(ref)
    if not fn:
        return {"has_cost": True, "actions": [], "prompts": [], "raw": ref,
                "note": "cost 函数 %s 未在脚本内找到（可能是 aux 内置）；按卡文核实" % ref}
    body = fn["body"]
    actions = []
    for pat, label in COST_ACTION_PATTERNS:
        for m in re.finditer(pat, body):
            inner, _ = read_paren(body, m.end() - 1)
            has_reason = "REASON_COST" in inner
            if label == "支付LP" or has_reason or label in ("取除超量素材",):
                if label not in actions:
                    actions.append(label)
    if "Duel.DiscardHand" in body and "REASON_COST" in body and "丢弃手牌" not in actions:
        actions.append("丢弃手牌")
    prompts, unresolved = analyzer.analyze_fn(ref, "cost", effect_name)
    return {"has_cost": bool(actions or prompts or ref), "actions": actions,
            "prompts": prompts, "raw": ref,
            "selection": bool(prompts),
            **({"note": "cost 内有未能解析的调用：" + str(unresolved)[:200]} if unresolved else {})}


# --- card-level analysis ---------------------------------------------------

def source_hash(path):
    try:
        with io.open(path, "rb") as fh:
            return sha256_bytes(fh.read())
    except Exception:
        return None


def load_cdb(cdb_path):
    info = {}
    names = {}
    try:
        conn = sqlite3.connect("file:" + str(cdb_path).replace("\\", "/") + "?mode=ro", uri=True)
        for row in conn.execute("SELECT d.id, t.name, t.desc, d.type, d.atk, d.def, d.level, d.race, d.attribute, d.setcode FROM datas d LEFT JOIN texts t ON t.id=d.id"):
            cid = int(row[0])
            info[cid] = {"name": row[1] or "", "desc": row[2] or "", "type": int(row[3] or 0),
                         "atk": row[4], "def": row[5], "level": row[6],
                         "race": row[7], "attribute": row[8], "setcode": row[9]}
            if row[1]:
                names.setdefault(row[1], cid)
        conn.close()
    except Exception as exc:
        sys.stderr.write("cdb read failed: %s\n" % exc)
    return info, names


def type_names(t):
    t = int(t or 0)
    out = []
    if t & T_MONSTER:
        out.append("monster")
    if t & T_SPELL:
        out.append("spell")
    if t & T_TRAP:
        out.append("trap")
    for bit, name in ((T_FUSION, "fusion"), (T_RITUAL, "ritual"), (T_SYNCHRO, "synchro"),
                      (T_XYZ, "xyz"), (T_LINK, "link"), (T_QUICKPLAY, "quickplay"),
                      (T_CONTINUOUS, "continuous"), (T_EQUIP, "equip"), (T_FIELD, "field"),
                      (T_COUNTER, "counter"), (T_NORMAL, "normal"), (T_EFFECT, "effect"),
                      (T_TUNER, "tuner"), (T_PENDULUM, "pendulum")):
        if t & bit:
            out.append(name)
    return out


def chain_profile(card_type, effect_modes):
    t = int(card_type or 0)
    speed = None
    note = ""
    if t & T_SPELL:
        if t & T_QUICKPLAY:
            speed, note = 2, "速攻魔法：可在自己/对方回合的适当时点或连锁窗口中发动（盖放的速攻魔法当回合一般不能发动，除非卡文允许）"
        elif t & T_FIELD:
            speed, note = 1, "场地魔法：自己主要阶段发动（1速）"
        elif t & T_EQUIP:
            speed, note = 1, "装备魔法：自己主要阶段发动（1速）"
        elif t & T_RITUAL:
            speed, note = 1, "仪式魔法：自己主要阶段发动（1速）"
        elif t & T_CONTINUOUS:
            speed, note = 1, "永续魔法：发动的卡本身是1速；其效果是否进入连锁看具体效果类型"
        else:
            speed, note = 1, "通常魔法：自己主要阶段发动（1速）"
    elif t & T_TRAP:
        if t & T_COUNTER:
            speed, note = 3, "反击陷阱：3速，可连锁2速以下的效果（通常需盖放1回合，卡文另有规定除外）"
        elif t & T_CONTINUOUS:
            speed, note = 2, "永续陷阱：2速（通常需盖放1回合）"
        else:
            speed, note = 2, "陷阱卡：2速（通常需盖放1回合）"
    elif t & T_MONSTER:
        has_quick = any(m.startswith("quick") for m in effect_modes)
        if has_quick:
            speed, note = 2, "持有诱发即时效果（2速）：可在适当时点/连锁窗口发动"
        else:
            speed, note = None, "怪兽效果：起动/诱发/永续效果；是否能在连锁窗口中发动取决于具体效果类型"
    return {"speed": speed, "can_chain": (speed >= 2) if isinstance(speed, int) else None,
            "note": note}


def annotate_spsummon_metadata(timings, prompts):
    """2027-01-01 additive SpecialSummon metadata for the spsummon macro.

    Marks the effect SpecialSummon target prompt (select_card with
    HINTMSG_SPSUMMON) and implicit SpecialSummon placement prompt, and attaches
    per-effect `spsummon` metadata.  Purely additive; existing fields unchanged.
    """
    n_t = n_p = 0
    for p in prompts or []:
        if not isinstance(p, dict):
            continue
        if p.get("prompt") == "select_card" and p.get("hint") == "HINTMSG_SPSUMMON":
            p["special_summon_target"] = True
            n_t += 1
        if (p.get("prompt") == "select_place"
                and (str(p.get("api") or "").startswith("Duel.SpecialSummon")
                     or p.get("implicit"))):
            p["special_summon_place"] = True
            n_p += 1
    n_fx = 0
    for t in timings or []:
        if not isinstance(t, dict):
            continue
        ev = t.get("effect")
        tp = [p for p in prompts or []
              if isinstance(p, dict) and p.get("effect") == ev and p.get("special_summon_target")]
        pp = [p for p in prompts or []
              if isinstance(p, dict) and p.get("effect") == ev and p.get("special_summon_place")]
        if tp or pp:
            t["spsummon"] = {"target_prompts": len(tp), "place_prompts": len(pp),
                            "target_prompt_names": [p.get("prompt") for p in tp[:4]],
                            "place_prompt_names": [p.get("prompt") for p in pp[:4]]}
            n_fx += 1
    return {"target_prompts": n_t, "place_prompts": n_p, "effects": n_fx}

def effect_summary(trigger, cost, prompts):
    parts = [trigger.get("text") or ""]
    if cost.get("has_cost"):
        ca = "、".join(cost.get("actions") or []) or "有 cost（见 raw）"
        parts.append("cost: " + ca + ("（含选卡）" if cost.get("selection") else ""))
    else:
        parts.append("cost: 无（脚本未声明 SetCost/REASON_COST）")
    if prompts:
        def _brief(p):
            name = p.get("prompt") or "?"
            if p.get("implicit"):
                name += "(隐式，可能)"
            return "%s[%s]" % (name, p.get("phase"))

        normal = [p for p in prompts if _is_normal_prompt(p)]
        variants = []
        seen = {}
        for p in prompts:
            if _is_normal_prompt(p):
                continue
            key = p.get("branch_path_id") or "variant"
            if key not in seen:
                seen[key] = {"branch": p.get("branch_path") or "分支",
                             "condition": p.get("branch_condition") or "dynamic",
                             "items": []}
                variants.append(key)
            seen[key]["items"].append(_brief(p))
        if normal:
            parts.append("正常路径会问: " + "、".join(_brief(p) for p in normal))
        else:
            parts.append("正常路径会问: 无（全部提示在分支内）")
        if variants:
            vs = []
            for k in variants[:4]:
                v = seen[k]
                vs.append("%s（%s）→ %s" % (v["branch"], str(v["condition"])[:44], "、".join(v["items"])))
            if len(variants) > 4:
                vs.append("另有 %d 个分支变体" % (len(variants) - 4))
            parts.append("分支变体: " + "；".join(vs))
    else:
        parts.append("会问: 无 prompt（自动结算）")
    return "；".join(x for x in parts if x)


def build_contract(cid, cdb_info, cdb_names, script_dir, cdb_path, calibration=None):
    info = cdb_info.get(cid) or {"name": "", "desc": "", "type": 0}
    script_path = os.path.join(script_dir, "c%d.lua" % cid)
    has_script = os.path.isfile(script_path)
    cal = dict((calibration or {}).get(str(cid)) or (calibration or {}).get(cid) or {})
    card = {"id": cid, "name": info.get("name") or "", "type": int(info.get("type") or 0),
            "type_names": type_names(info.get("type")),
            "race": info.get("race"), "attribute": info.get("attribute"),
            "setcode": info.get("setcode"), "level": info.get("level"),
            "atk": info.get("atk"), "def": info.get("def"),
            "desc": (info.get("desc") or "")[:2000]}
    base = {"schema": SCHEMA, "schema_version": SCHEMA_VERSION, "card": card,
            "source": {"script_file": "script/c%d.lua" % cid if has_script else None,
                       "script_sha256": source_hash(script_path) if has_script else None,
                       "cdb_sha256": source_hash(cdb_path)},
            "extractor": {"name": EXTRACTOR, "version": EXTRACTOR_VERSION}}
    if not has_script:
        base.update({"extraction": {"status": "unknown", "notes": ["no script c%d.lua" % cid],
                                    "effects_found": 0},
                     "chain": chain_profile(card["type"], []), "timings": [], "cost": {},
                     "effect_numbers": empty_effect_numbers("no_script"),
                     "prompts": [], "summary": ["【%s】%s 无 Lua 脚本：仅 cdb 卡文可用，契约未知。" % (card["name"], cid)],
                     "calibration": cal or {"status": "unknown"}})
        return base
    try:
        with io.open(script_path, "r", encoding="utf-8", errors="replace") as fh:
            raw = fh.read()
    except Exception as exc:
        base.update({"extraction": {"status": "unknown", "notes": ["script read failed: " + str(exc)][:2],
                                    "effects_found": 0},
                     "chain": chain_profile(card["type"], []), "timings": [], "cost": {},
                     "effect_numbers": empty_effect_numbers("script_read_failed"),
                     "prompts": [], "summary": ["【%s】脚本读取失败；契约未知。" % card["name"]],
                     "calibration": cal or {"status": "unknown"}})
        return base
    text = strip_comments(raw)
    funcs = parse_functions(text)
    initial = None
    for nm, fn in funcs.items():
        if nm == "initial_effect" or nm.endswith(".initial_effect"):
            initial = fn
            break
    notes = []
    if initial is None:
        notes.append("initial_effect 未找到")
        base.update({"extraction": {"status": "unknown", "notes": notes, "effects_found": 0},
                     "chain": chain_profile(card["type"], []), "timings": [], "cost": {},
                     "effect_numbers": empty_effect_numbers("initial_effect_missing"),
                     "prompts": [], "summary": ["【%s】脚本未找到 initial_effect：契约未知。" % card["name"]],
                     "calibration": cal or {"status": "unknown"}})
        return base
    effects, register_count = extract_effects(funcs, initial)
    analyzer = EffectAnalyzer(funcs, {k: v.get("name") for k, v in (cdb_info or {}).items()})
    timings = []
    cost_by_effect = {}
    prompts_all = []
    unresolved_all = []
    branches_all = []
    effect_modes = []
    numeric_locals = _script_int_locals(raw)
    numeric_locals.update(_script_int_locals(initial.get("body") or ""))
    effect_number_groups = {}
    effect_number_unmapped = []
    for idx, eff in enumerate(effects):
        s = eff["setters"]
        etype = _set(s, "SetType")
        ecode = _set(s, "SetCode")
        eprop = _set(s, "SetProperty")
        erange = _set(s, "SetRange")
        ehint = _set(s, "SetHintTiming")
        ecl = _set(s, "SetCountLimit")
        edesc = _set(s, "SetDescription")
        _desc, _off, _dq, _dk = resolve_set_description(edesc, cid, numeric_locals)
        types = tokens(etype)
        events = tokens(ecode, "EVENT_")
        phases = tokens(ecode, "PHASE_")
        hints = tokens(ehint, "TIMING_")
        props = tokens(eprop, "EFFECT_FLAG_")
        ranges = tokens(erange, "LOCATION_")
        # mode classification
        if "EFFECT_TYPE_ACTIVATE" in types:
            mode = "activation"
        elif "EFFECT_TYPE_IGNITION" in types:
            mode = "ignition"
        elif "EFFECT_TYPE_QUICK_F" in types:
            mode = "quick_forced"
        elif "EFFECT_TYPE_QUICK_O" in types:
            mode = "quick_optional"
        elif "EFFECT_TYPE_TRIGGER_F" in types:
            mode = "trigger_forced"
        elif "EFFECT_TYPE_TRIGGER_O" in types:
            mode = "trigger_optional"
        elif "EFFECT_TYPE_ACTIONS" in types:
            mode = "actions"
        elif "EFFECT_TYPE_CONTINUOUS" in types:
            mode = "continuous"
        else:
            mode = "static"
        effect_modes.append(mode)
        forced = True if mode in ("quick_forced", "trigger_forced") else (
            False if mode in ("quick_optional", "trigger_optional", "activation", "ignition") else None)
        mode_text = {
            "activation": ("卡发动（ACTIVATE；1速，手牌/盖放后按卡种时机发动）" if not (card["type"] & (T_QUICKPLAY | T_TRAP)) else "卡发动（ACTIVATE）"),
            "ignition": "起动效果（自己主要阶段，1速）",
            "quick_optional": "诱发即时效果（QUICK_O，2速，可选）",
            "quick_forced": "诱发即时效果（QUICK_F，2速，强制）",
            "trigger_optional": "诱发效果（TRIGGER_O，可选）",
            "trigger_forced": "诱发效果（TRIGGER_F，强制）",
            "continuous": "永续效果/持续适用（是否入连锁看事件）",
            "static": "永续/规则效果（Static/Continuous，不进入连锁）",
            "actions": "Actions 效果",
        }.get(mode, mode)
        ev_text = []
        for ev in events:
            ev_text.append(EVENT_TEXT.get(ev, ev))
        if phases:
            ev_text.append("阶段=" + "/".join(PHASE_TEXT.get(p, p) for p in phases))
        if not ev_text:
            if "EFFECT_FREE_CHAIN" in ecode:
                ev_text.append("自由时点")
            elif ecode:
                ev_text.append(ecode.strip())
        hint_text = [TIMING_TEXT.get(h, h) for h in hints] if hints else []
        _lbl = "效果代码/事件" if mode in ("static", "continuous") else "触发"
        timing_text = mode_text + ("；" + _lbl + ": " + "，".join(ev_text) if ev_text else "")
        if hint_text:
            timing_text += "；可发动时机（hint）: " + "、".join(hint_text)
        if ranges:
            timing_text += "；适用区域: " + "、".join(LOCATION_TEXT.get(r, r) for r in ranges)
        if ecl:
            timing_text += "；次数限制: " + ecl.strip()[:40]
        trig = {"effect": eff["name"], "mode": mode, "types": types, "events": events,
                "phases": phases, "hint_timings": hints, "property_flags": props,
                "range": ranges, "forced": forced, "text": timing_text,
                "set_code_raw": ecode.strip(), "line": eff.get("line"),
                "cloned_from": eff.get("cloned_from"),
                "register_order": idx + 1,
                "description": {"expr": edesc, "desc": _desc, "offset": _off,
                                "kind": _dk, "quality": _dq}}
        # 2027-01-02: card-text ordinal mapping.  Only aux.Stringid offsets map
        # to a numbered effect; a duplicate ordinal is a conflict (never guess).
        if _dk == "stringid" and _off is not None and _dq == "resolved":
            _num = int(_off) + 1
            effect_number_groups.setdefault(_num, []).append({
                "number": _num, "desc": _desc, "desc_offset": int(_off),
                "desc_expr": edesc, "mode": mode, "forced": forced,
                "lua_effect": eff["name"], "register_order": idx + 1,
                "timing_index": idx, "line": eff.get("line"),
                "cloned_from": eff.get("cloned_from")})
        else:
            effect_number_unmapped.append({
                "lua_effect": eff["name"], "register_order": idx + 1,
                "desc_expr": edesc, "desc": _desc, "offset": _off,
                "reason": ("desc_missing" if _dq == "missing"
                           else "desc_not_stringid" if _dq == "resolved"
                           else "desc_unresolved")})
        timings.append(trig)
        # cost
        cost_ref = _set(s, "SetCost")
        cost = analyze_cost(analyzer, cost_ref, eff["name"])
        if cost.get("has_cost"):
            cost_by_effect[eff["name"]] = cost
        # target/operation
        eprompts = []
        for phase, setter, label in (("target", "SetTarget", "target"), ("operation", "SetOperation", "operation")):
            ref = _set(s, setter)
            if not ref:
                continue
            if ref.startswith(("aux.", "Duel.", "Card.")):
                notes.append("%s 的 %s 使用内置 helper %s（不产生 flow prompt）" % (eff["name"], label, ref))
                continue
            evs, unr = analyzer.analyze_fn(ref, phase, eff["name"])
            if cost and phase == "operation":
                pass
            for p in evs:
                p.setdefault("effect", eff["name"])
                p.setdefault("phase", phase)
            eprompts.extend(evs)
            for u in unr:
                u["effect"] = eff["name"]
                unresolved_all.append(u)
        # keep extraction order (execution order); sorting by absolute Lua line
        # would scramble prompts produced by helper functions defined elsewhere
        cost_prompts = list((cost or {}).get("prompts") or [])
        allp = cost_prompts + eprompts
        if allp:
            prompts_all.extend(allp)
        for b in branch_index(allp):
            b = dict(b)
            b["effect"] = eff["name"]
            branches_all.append(b)
        summary = effect_summary(trig, cost or {}, allp)
        trig["cost"] = cost if cost.get("has_cost") else None
        trig["prompts"] = len(allp)
        trig["prompt_paths"] = prompt_paths(allp)
        trig["summary"] = summary
    # dedupe unresolved duplicates
    seen_u = set()
    unresolved = []
    for u in unresolved_all:
        k = (u.get("function"), u.get("phase"), u.get("reason"))
        if k in seen_u:
            continue
        seen_u.add(k)
        unresolved.append(u)
    if register_count > len(effects):
        notes.append("RegisterEffect 次数(%d) > 解析到的基础/克隆 effect 数(%d)：可能有在 helper 内注册/动态克隆的效果未覆盖" % (register_count, len(effects)))
    if unresolved:
        notes.append("未解析的 target/operation/cost 函数: " + ", ".join(sorted({str(u.get("function")) for u in unresolved}))[:300])
    # chain / summary
    chain = chain_profile(card["type"], effect_modes)
    summary_lines = ["【%s】%s %s" % (card["name"], cid, "·".join(card["type_names"]))]
    if timings:
        for t in timings:
            summary_lines.append("- " + t["summary"])
    else:
        summary_lines.append("- 未解析到 effect 时点（可能为无效果/未支持脚本）")
    if cost_by_effect:
        for en, cst in cost_by_effect.items():
            sel = [p.get("prompt") for p in (cst.get("prompts") or [])]
            summary_lines.append("  cost(%s): %s%s" % (en, "、".join(cst.get("actions") or []) or "见 raw",
                                                       ("；需选择: " + "、".join(sel)) if sel else ""))
    # prompts summary lines (aggregated, in order)
    for p in prompts_all:
        ftxt = (p.get("filter") or {}).get("text") or ""
        btag = ""
        if p.get("branch_path"):
            btag = "[分支 %s: %s] " % (p.get("branch_path"), str(p.get("branch_condition") or "dynamic")[:40])
        if p.get("implicit"):
            btag = "[隐式落位，可能] " + btag
        if p["prompt"] == "select_card":
            zone = "".join(p.get("zones") or []) or ""
            pl = "".join(p.get("players") or []) or ""
            if zone.startswith("双方"):
                pl = ""
            cnt = ""
            if p.get("min") is not None or p.get("max") is not None:
                cnt = " %s-%s 张" % (p.get("min"), p.get("max"))
            summary_lines.append("  · [%s] %sselect_card: %s%s%s%s（%s）" % (
                p.get("phase"), btag, pl, zone, cnt, ftxt, (p.get("note") or "").strip() or p.get("kind") or ""))
        elif p["prompt"] in ("select_yesno", "select_effect_yn"):
            summary_lines.append("  · [%s] %s%s: %s" % (p.get("phase"), btag, p["prompt"], ftxt))
        elif p["prompt"] == "select_option":
            summary_lines.append("  · [%s] %sselect_option: %d 个选项（0基序号）" % (
                p.get("phase"), btag, int(p.get("option_count") or 0)))
        else:
            summary_lines.append("  · [%s] %s%s: %s" % (p.get("phase"), btag, p["prompt"], ftxt))
    if chain.get("note"):
        summary_lines.append("  · 连锁: " + chain["note"])
    unknown_prompts = [p for p in prompts_all if ((p.get("filter") or {}).get("quality") == "unknown")]
    dynamic_prompts = [p for p in prompts_all if ((p.get("filter") or {}).get("quality") == "dynamic")]
    quality = "complete"
    if unresolved or register_count > len(effects) or not effects or unknown_prompts:
        quality = "partial"
    if unknown_prompts:
        notes.append("存在 %d 个候选范围未能静态解析的 prompt（quality=unknown）；请按卡文/dryrun 核实" % len(unknown_prompts))
    if dynamic_prompts:
        notes.append("存在 %d 个动态候选 prompt（quality=dynamic，按场况/条件决定，真实 dryrun 为准）" % len(dynamic_prompts))
    implicit_places = [p for p in prompts_all if p.get("implicit") and p.get("prompt") == "select_place"]
    if implicit_places:
        notes.append("存在 %d 个隐式落位提示（select_place，implicit=true）：特召存在多个合法落位时引擎才询问；"
                     "flow 可显式写 place 或由默认决策链/真实 dryrun 判定" % len(implicit_places))
    _sp_meta = annotate_spsummon_metadata(timings, prompts_all)
    effect_numbers = empty_effect_numbers()
    for _num, _items in sorted(effect_number_groups.items()):
        if len(_items) == 1:
            effect_numbers["numbers"][str(_num)] = _items[0]
        else:
            effect_numbers["conflicts"].append({
                "number": _num,
                "effects": [str(x.get("lua_effect")) for x in _items],
                "descs": [x.get("desc") for x in _items],
                "reason": "multiple_effects_share_description_offset"})
    effect_numbers["unmapped"] = effect_number_unmapped
    if _sp_meta.get("target_prompts") or _sp_meta.get("place_prompts"):
        notes.append("存在效果特殊召唤 prompt（目标=%d，落位=%d）：被效果特召的卡有登场诱发时，"
                     "flow 用 spsummon <被召唤卡> { place … chain <卡> { effect { … } } }（空块=不发动可选登场诱发）；"
                     "真实 dryrun 为准" % (_sp_meta.get("target_prompts"), _sp_meta.get("place_prompts")))
    base.update({"extraction": {"status": quality, "notes": notes,
                                "effects_found": len(effects),
                                "register_calls": register_count,
                                "unresolved": unresolved[:12]},
                 "chain": chain, "timings": timings, "cost": cost_by_effect,
                 "spsummon": _sp_meta,
                 "effect_numbers": effect_numbers,
                 "prompts": prompts_all, "branches": branches_all, "summary": summary_lines})
    base["calibration"] = cal or {"status": "static_only"}
    return base


# --- main ------------------------------------------------------------------

def _ydk_ids(path):
    ids = set()
    with io.open(path, "r", encoding="utf-8") as fh:
        sec = ""
        for raw in fh:
            s = raw.strip()
            if s.startswith("#main"):
                sec = "main"
            elif s.startswith("#extra"):
                sec = "extra"
            elif s.startswith("!side"):
                sec = "side"
            elif s.isdigit() and sec in ("main", "extra"):
                ids.add(int(s))
    return ids


def deck_card_ids_for(deck, decks_dir):
    ids = set()
    for cand in glob.glob(os.path.join(decks_dir, "*%s*.ydk" % deck)):
        try:
            ids.update(_ydk_ids(cand))
        except Exception:
            continue
    return sorted(ids)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ygopro-dir", default=os.environ.get("YGOPRO_DIR") or "",
                    help="YGOPro data directory containing cards.cdb and script/ "
                         "(default: $YGOPRO_DIR)")
    ap.add_argument("--out", default=None,
                    help="output directory (default: ./%s)" % DEFAULT_OUT_NAME)
    ap.add_argument("--decks-dir", default=None,
                    help="directory containing *.ydk deck lists (default: ./%s)"
                         % DEFAULT_DECKS_DIR_NAME)
    ap.add_argument("--card", action="append", default=[], help="card id (repeatable)")
    ap.add_argument("--deck", action="append", default=[],
                    help="deck name; selects *.ydk files containing it under --decks-dir "
                         "(repeatable)")
    ap.add_argument("--all", action="store_true", help="every card with a Lua script")
    ap.add_argument("--calibration", default=None,
                    help="optional calibration JSON file to merge into the contracts")
    ap.add_argument("--no-index", action="store_true")
    args = ap.parse_args(argv)
    if not args.ygopro_dir:
        ap.error("--ygopro-dir is required (or set YGOPRO_DIR)")
    args.out = args.out or os.path.join(os.getcwd(), DEFAULT_OUT_NAME)
    decks_dir = args.decks_dir or os.path.join(os.getcwd(), DEFAULT_DECKS_DIR_NAME)
    ygo = args.ygopro_dir
    script_dir = os.path.join(ygo, "script")
    cdb_path = os.path.join(ygo, "cards.cdb")
    if not os.path.isfile(cdb_path):
        ap.error("cards.cdb not found under --ygopro-dir: %s" % cdb_path)
    if not os.path.isdir(script_dir):
        ap.error("script/ directory not found under --ygopro-dir: %s" % script_dir)
    cdb_info, cdb_names = load_cdb(cdb_path)
    ids = set()
    for c in args.card:
        ids.add(int(c))
    for d in args.deck:
        if not glob.glob(os.path.join(decks_dir, "*%s*.ydk" % d)):
            ap.error("no .ydk deck matching %r under --decks-dir: %s" % (d, decks_dir))
        ids.update(deck_card_ids_for(d, decks_dir))
    if args.all:
        for fn in os.listdir(script_dir):
            m = re.match(r"c(\d+)\.lua$", fn)
            if m:
                ids.add(int(m.group(1)))
    if not ids:
        ap.error("nothing selected: pass --card, --deck, or --all")
    ids = sorted(i for i in ids if i in cdb_info)
    if not ids:
        ap.error("none of the selected cards were found in cards.cdb: %s" % cdb_path)
    calibration = {}
    cal_path = args.calibration
    if cal_path:
        if not os.path.isfile(cal_path):
            ap.error("calibration file not found: %s" % cal_path)
        try:
            with io.open(cal_path, "r", encoding="utf-8") as fh:
                doc = json.load(fh)
            calibration = doc.get("cards") if isinstance(doc, dict) else {}
            calibration = {str(k): v for k, v in (calibration or {}).items()}
        except Exception as exc:
            ap.error("calibration read failed: %s" % exc)
    out_dir = os.path.join(args.out, "contracts")
    os.makedirs(out_dir, exist_ok=True)
    index = []
    n_complete = n_partial = n_unknown = 0
    for cid in ids:
        doc = build_contract(cid, cdb_info, cdb_names, script_dir, cdb_path, calibration)
        with io.open(os.path.join(out_dir, "%d.json" % cid), "w", encoding="utf-8") as fh:
            json.dump(doc, fh, ensure_ascii=False, indent=1)
            fh.write("\n")
        st = (doc.get("extraction") or {}).get("status")
        n_complete += st == "complete"
        n_partial += st == "partial"
        n_unknown += st == "unknown"
        index.append({"id": cid, "name": (doc.get("card") or {}).get("name"),
                      "types": (doc.get("card") or {}).get("type_names"),
                      "extraction": st, "calibration": (doc.get("calibration") or {}).get("status"),
                      "summary": doc.get("summary"),
                      "ref": "contracts/%d.json" % cid})
    if not args.no_index:
        for fn in ("index.json",):
            p = os.path.join(args.out, fn)
            old = {}
            if os.path.isfile(p):
                try:
                    with io.open(p, "r", encoding="utf-8") as fh:
                        old = json.load(fh)
                except Exception:
                    old = {}
            old_cards = {str(x.get("id")): x for x in (old.get("cards") or []) if isinstance(x, dict)}
            for item in index:
                old_cards[str(item["id"])] = item
            merged = sorted(old_cards.values(), key=lambda x: int(x.get("id") or 0))
            doc = {"schema": "ygo-card-contract-index/1", "schema_version": SCHEMA_VERSION,
                   "extractor": {"name": EXTRACTOR, "version": EXTRACTOR_VERSION},
                   "count": len(merged), "cards": merged}
            with io.open(p, "w", encoding="utf-8") as fh:
                json.dump(doc, fh, ensure_ascii=False, indent=1)
                fh.write("\n")
    print("built %d contracts (complete=%d partial=%d unknown=%d) -> %s" % (
        len(ids), n_complete, n_partial, n_unknown, out_dir))
    return 0


if __name__ == "__main__":
    sys.exit(main())
