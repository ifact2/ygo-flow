# SPDX-License-Identifier: MIT
# Copyright (c) 2027 YgoPlayer contributors
"""Tests for the card contract extractor (synthetic Lua + cards.cdb only).

Nothing here is real Yu-Gi-Oh! data.  Every card id, name, text and Lua
script below is invented for these tests and written to a temporary
directory; the extractor is exercised through its CLI entry point just as a
user would run it against their own YGOPro data directory.
"""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
TOOL = os.path.join(REPO, "tools", "card_contract_extractor", "build_card_contracts.py")


def load_extractor():
    spec = importlib.util.spec_from_file_location("build_card_contracts_under_test", TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# Synthetic cards: (id, name, desc, type bits, atk, def, level, race, attribute, setcode)
ARCHIVE = 990101       # quick-play spell with a release-style cost + two prompts
SENTINEL = 990102      # effect monster: ignition + trigger + cloned trigger
DUMMY = 990103         # normal monster without a Lua script
SUBSELECT = 990104     # spell using SelectSameCount / SelectSubGroup
EXTRA = 990105         # extra-deck filler used by deck selection tests
EFFECTS = 990106       # SetDescription ordinals: unique, conflict and unmapped

CARDS = [
    (ARCHIVE, "Fixture Archive", "Synthetic text: send one set card from the hand to the graveyard; add one set card from the deck, then optionally draw.", 0x10002, 0, 0, 0, 0, 0, 0xA1),
    (SENTINEL, "Fixture Sentinel", "Synthetic text: ignition effect that draws; trigger effect that targets and asks a yes/no question.", 0x21, 1800, 1200, 4, 1, 1, 0xA2),
    (DUMMY, "Fixture Dummy", "Synthetic text: a normal monster used to test the missing-script path.", 0x11, 1000, 1000, 3, 1, 1, 0),
    (SUBSELECT, "Fixture Subselect", "Synthetic text: same-count and subgroup selection helpers.", 0x10002, 0, 0, 0, 0, 0, 0xA3),
    (EXTRA, "Fixture Extra", "Synthetic text: extra deck filler.", 0x400040, 2500, 2000, 8, 1, 1, 0),
    (EFFECTS, "Fixture Effects", "Synthetic text: numbered effects with one conflict and one unmapped.", 0x21, 1500, 1000, 4, 1, 1, 0xA4),
]

ARCHIVE_LUA = """-- Synthetic fixture for extractor tests. Not a real card.
local s,id=GetID()
function s.initial_effect(c)
\tlocal e1=Effect.CreateEffect(c)
\te1:SetCategory(CATEGORY_TOHAND)
\te1:SetType(EFFECT_TYPE_ACTIVATE)
\te1:SetCode(EVENT_FREE_CHAIN)
\te1:SetCost(s.cost)
\te1:SetTarget(s.target)
\te1:SetOperation(s.operation)
\tc:RegisterEffect(e1)
end
function s.cfilter(c)
\treturn c:IsSetCard(0xA1) and c:IsAbleToGraveAsCost()
end
function s.cost(e,tp,eg,ep,ev,re,r,rp)
\tlocal g=Duel.SelectMatchingCard(tp,s.cfilter,tp,LOCATION_HAND,0,1,1,nil)
\tDuel.SendtoGrave(g,REASON_COST)
end
function s.filter(c)
\treturn c:IsSetCard(0xA1) and c:IsAbleToHand()
end
function s.target(e,tp,eg,ep,ev,re,r,rp,chk)
\tif chk==0 then return Duel.IsExistingMatchingCard(s.filter,tp,LOCATION_DECK,0,1,nil) end
\tDuel.SetOperationInfo(0,CATEGORY_TOHAND,nil,1,tp,LOCATION_DECK)
end
function s.operation(e,tp,eg,ep,ev,re,r,rp)
\tlocal g=Duel.SelectMatchingCard(tp,s.filter,tp,LOCATION_DECK,0,1,1,nil)
\tif #g>0 then
\t\tDuel.SendtoHand(g,nil,REASON_EFFECT)
\t\tif Duel.SelectYesNo(tp,aux.Stringid(id,0)) then
\t\t\tDuel.Draw(tp,1,REASON_EFFECT)
\t\tend
\tend
end
"""

SENTINEL_LUA = """-- Synthetic fixture for extractor tests. Not a real card.
local s,id=GetID()
function s.initial_effect(c)
\tlocal e1=Effect.CreateEffect(c)
\te1:SetDescription(aux.Stringid(id,0))
\te1:SetCategory(CATEGORY_DRAW)
\te1:SetType(EFFECT_TYPE_IGNITION)
\te1:SetRange(LOCATION_MZONE)
\te1:SetCountLimit(1,id)
\te1:SetCost(s.cost)
\te1:SetOperation(s.op1)
\tc:RegisterEffect(e1)
\tlocal e2=Effect.CreateEffect(c)
\te2:SetType(EFFECT_TYPE_TRIGGER_O+EFFECT_TYPE_SINGLE)
\te2:SetCode(EVENT_SPSUMMON_SUCCESS)
\te2:SetRange(LOCATION_MZONE)
\te2:SetTarget(s.tg2)
\te2:SetOperation(s.op2)
\tc:RegisterEffect(e2)
\tlocal e3=e2:Clone()
\te3:SetCode(EVENT_DESTROYED)
\te3:SetOperation(s.op3)
\tc:RegisterEffect(e3)
end
function s.cost(e,tp,eg,ep,ev,re,r,rp)
\tlocal g=Duel.GetMatchingGroup(Card.IsFaceup,tp,LOCATION_MZONE,0,nil)
\tif g:FilterCount(Card.IsReleasable,nil)>0 then
\t\tDuel.Release(g,REASON_COST)
\tend
end
function s.tgfilter(c)
\treturn c:IsSetCard(0xA2) and c:IsFaceup()
end
function s.tg2(e,tp,eg,ep,ev,re,r,rp,chk)
\tif chk==0 then return Duel.IsExistingTarget(s.tgfilter,tp,LOCATION_MZONE,0,1,nil) end
\tDuel.SetTargetCard(Duel.GetFieldGroup(tp,LOCATION_MZONE,0))
end
function s.op1(e,tp,eg,ep,ev,re,r,rp)
\tif Duel.SelectOption(tp,aux.Stringid(id,1),aux.Stringid(id,2))==0 then
\t\tDuel.Draw(tp,1,REASON_EFFECT)
\tend
end
function s.op2(e,tp,eg,ep,ev,re,r,rp)
\tlocal tc=Duel.SelectTarget(tp,s.tgfilter,tp,LOCATION_MZONE,0,1,1,nil)
\tif #tc>0 and Duel.SelectEffectYesNo(tp,e:GetHandler()) then
\t\tDuel.Draw(tp,1,REASON_EFFECT)
\tend
end
function s.op3(e,tp,eg,ep,ev,re,r,rp)
\tDuel.Draw(tp,1,REASON_EFFECT)
end
"""

SUBSELECT_LUA = """-- Synthetic fixture for extractor tests. Not a real card.
local s,id=GetID()
function s.initial_effect(c)
\tlocal e1=Effect.CreateEffect(c)
\te1:SetType(EFFECT_TYPE_ACTIVATE)
\te1:SetCode(EVENT_FREE_CHAIN)
\te1:SetOperation(s.operation)
\tc:RegisterEffect(e1)
end
function s.filter(c)
\treturn c:IsSetCard(0xA3) and c:IsAbleToHand()
end
function s.sgfilter(c)
\treturn c:IsFaceup()
end
function s.operation(e,tp,eg,ep,ev,re,r,rp)
\tlocal g=Duel.GetMatchingGroup(s.filter,tp,LOCATION_DECK,0,nil)
\tlocal sg=aux.SelectSameCount(tp,s.filter,1,1,g)
\tlocal sg2=g:SelectSubGroup(tp,s.sgfilter,false,1,1,nil)
\tDuel.SendtoHand(sg,nil,REASON_EFFECT)
\tDuel.SendtoHand(sg2,nil,REASON_EFFECT)
end
"""

EFFECTS_LUA = """-- Synthetic fixture for extractor tests. Not a real card.
local s,id=GetID()
function s.initial_effect(c)
	local e1=Effect.CreateEffect(c)
	e1:SetDescription(aux.Stringid(id,0))
	e1:SetType(EFFECT_TYPE_IGNITION)
	e1:SetRange(LOCATION_MZONE)
	e1:SetOperation(s.op)
	c:RegisterEffect(e1)
	local e2=Effect.CreateEffect(c)
	e2:SetDescription(aux.Stringid(id,1))
	e2:SetType(EFFECT_TYPE_TRIGGER_O+EFFECT_TYPE_SINGLE)
	e2:SetCode(EVENT_SPSUMMON_SUCCESS)
	e2:SetRange(LOCATION_MZONE)
	e2:SetOperation(s.op)
	c:RegisterEffect(e2)
	local e3=Effect.CreateEffect(c)
	e3:SetDescription(aux.Stringid(id,1))
	e3:SetType(EFFECT_TYPE_QUICK_O)
	e3:SetCode(EVENT_FREE_CHAIN)
	e3:SetRange(LOCATION_MZONE)
	e3:SetOperation(s.op)
	c:RegisterEffect(e3)
	local e4=Effect.CreateEffect(c)
	e4:SetDescription(aux.Stringid(id,2))
	e4:SetType(EFFECT_TYPE_IGNITION)
	e4:SetRange(LOCATION_MZONE)
	e4:SetOperation(s.op)
	c:RegisterEffect(e4)
	local e5=Effect.CreateEffect(c)
	e5:SetDescription(aux.Stringid(id,K))
	e5:SetType(EFFECT_TYPE_IGNITION)
	e5:SetRange(LOCATION_MZONE)
	e5:SetOperation(s.op)
	c:RegisterEffect(e5)
end
function s.op(e,tp,eg,ep,ev,re,r,rp)
end
"""

SCRIPTS = {ARCHIVE: ARCHIVE_LUA, SENTINEL: SENTINEL_LUA, SUBSELECT: SUBSELECT_LUA, EFFECTS: EFFECTS_LUA}


def build_cdb(path, cards=None):
    conn = sqlite3.connect(path)
    try:
        conn.execute("CREATE TABLE texts (id INTEGER PRIMARY KEY, name TEXT, desc TEXT)")
        conn.execute("CREATE TABLE datas (id INTEGER PRIMARY KEY, type INTEGER, atk INTEGER, "
                     "def INTEGER, level INTEGER, race INTEGER, attribute INTEGER, setcode INTEGER)")
        for cid, name, desc, typ, atk, defense, level, race, attr, setcode in (cards or CARDS):
            conn.execute("INSERT INTO texts VALUES (?, ?, ?)", (cid, name, desc))
            conn.execute("INSERT INTO datas VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                         (cid, typ, atk, defense, level, race, attr, setcode))
        conn.commit()
    finally:
        conn.close()
    return path


def build_ygopro_dir(root):
    os.makedirs(os.path.join(root, "script"), exist_ok=True)
    build_cdb(os.path.join(root, "cards.cdb"))
    for cid, text in SCRIPTS.items():
        with io.open(os.path.join(root, "script", "c%d.lua" % cid), "w", encoding="utf-8") as fh:
            fh.write(text)
    return root


class ExtractorTestBase(unittest.TestCase):
    def setUp(self):
        self.mod = load_extractor()
        self.tmp = tempfile.mkdtemp(prefix="ygo_extractor_test_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.ygo = build_ygopro_dir(os.path.join(self.tmp, "ygopro"))
        self.out = os.path.join(self.tmp, "out")

    def run_main(self, *args, **kw):
        out_dir = kw.pop("out", self.out)
        ygo = kw.pop("ygo", self.ygo)
        argv = list(args) + ["--ygopro-dir", ygo, "--out", out_dir]
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            rc = self.mod.main(argv)
        self.assertEqual(rc, 0, stderr.getvalue())
        return stdout.getvalue(), stderr.getvalue()

    def contract(self, cid, out=None):
        out = out or self.out
        with io.open(os.path.join(out, "contracts", "%d.json" % cid), encoding="utf-8") as fh:
            return json.load(fh)

    def index(self, out=None):
        out = out or self.out
        with io.open(os.path.join(out, "index.json"), encoding="utf-8") as fh:
            return json.load(fh)


class ExtractCardTests(ExtractorTestBase):
    def test_spell_timings_cost_and_prompts(self):
        self.run_main("--card", str(ARCHIVE))
        doc = self.contract(ARCHIVE)
        self.assertEqual(doc["schema"], "ygo-card-contract/1")
        self.assertEqual(doc["schema_version"], 1)
        self.assertEqual(doc["extractor"]["name"], "ygo-card-contract-extractor")
        self.assertEqual(doc["card"]["id"], ARCHIVE)
        self.assertEqual(doc["card"]["name"], "Fixture Archive")
        self.assertEqual(doc["card"]["type_names"], ["spell", "quickplay"])
        self.assertIn("Synthetic text", doc["card"]["desc"])
        self.assertEqual(doc["extraction"]["status"], "complete")
        timings = doc["timings"]
        self.assertEqual(len(timings), 1)
        self.assertEqual(timings[0]["mode"], "activation")
        self.assertEqual(timings[0]["events"], ["EVENT_FREE_CHAIN"])
        self.assertIs(timings[0]["forced"], False)
        self.assertEqual(doc["chain"]["speed"], 2)
        self.assertTrue(doc["chain"]["can_chain"])
        # cost: REASON_COST action + the cost-phase selection prompt
        cost = doc["cost"]["e1"]
        self.assertTrue(cost["has_cost"])
        self.assertIn("送去墓地", cost["actions"])
        self.assertEqual(cost["raw"], "s.cost")
        self.assertEqual(len(cost["prompts"]), 1)
        cprompt = cost["prompts"][0]
        self.assertEqual(cprompt["prompt"], "select_card")
        self.assertEqual(cprompt["phase"], "cost")
        self.assertEqual(cprompt["min"], 1)
        self.assertEqual(cprompt["max"], 1)
        self.assertEqual(cprompt["players"], ["自己"])
        self.assertEqual(cprompt["zones"], ["手牌"])
        self.assertEqual(cprompt["filter"]["quality"], "static")
        self.assertIn("系列0xA1", cprompt["filter"]["text"])
        self.assertIn("可送去墓地", cprompt["filter"]["text"])
        # target phase has no direct prompt; operation has select_card + select_yesno
        prompts = [(p["prompt"], p["phase"]) for p in doc["prompts"]]
        self.assertIn(("select_card", "operation"), prompts)
        self.assertIn(("select_yesno", "operation"), prompts)
        op_card = [p for p in doc["prompts"] if p["prompt"] == "select_card" and p["phase"] == "operation"][0]
        self.assertEqual(op_card["players"], ["自己"])
        self.assertEqual(op_card["zones"], ["卡组"])
        self.assertEqual(op_card["filter"]["quality"], "static")
        self.assertIn("系列0xA1", op_card["filter"]["text"])
        self.assertIn("可加入手牌", op_card["filter"]["text"])
        yesno = [p for p in doc["prompts"] if p["prompt"] == "select_yesno"][0]
        self.assertIn("aux.Stringid", yesno["ask"])
        # prompts are reported in source-line order and carry 1-based lines
        lines = [p["line"] for p in doc["prompts"]]
        self.assertEqual(lines, sorted(lines))
        self.assertTrue(all(isinstance(n, int) and n >= 1 for n in lines))
        self.assertTrue(doc["summary"])

    def test_monster_ignition_trigger_clone_and_prompts(self):
        self.run_main("--card", str(SENTINEL))
        doc = self.contract(SENTINEL)
        self.assertEqual(doc["extraction"]["status"], "complete")
        self.assertEqual([t["effect"] for t in doc["timings"]], ["e1", "e2", "e3"])
        e1, e2, e3 = doc["timings"]
        self.assertEqual(e1["mode"], "ignition")
        self.assertEqual(e1["range"], ["LOCATION_MZONE"])
        self.assertEqual(e1["mode"], "ignition")
        self.assertIs(e1["forced"], False)
        self.assertIn("次数限制", e1["text"])
        self.assertEqual(e2["mode"], "trigger_optional")
        self.assertEqual(e2["events"], ["EVENT_SPSUMMON_SUCCESS"])
        self.assertIsNone(e2["cloned_from"])
        self.assertEqual(e3["mode"], "trigger_optional")
        self.assertEqual(e3["events"], ["EVENT_DESTROYED"])
        self.assertEqual(e3["cloned_from"], "e2")
        self.assertEqual(e3["range"], ["LOCATION_MZONE"])
        self.assertIn("解放", doc["cost"]["e1"]["actions"])
        opts = [p for p in doc["prompts"] if p["prompt"] == "select_option"]
        self.assertEqual(len(opts), 1)
        self.assertEqual(opts[0]["phase"], "operation")
        self.assertEqual(opts[0]["effect"], "e1")
        self.assertEqual(opts[0]["option_count"], 2)
        self.assertEqual(len(opts[0]["options"]), 2)
        targets = [p for p in doc["prompts"] if p["kind"] == "select_target"]
        self.assertEqual(len(targets), 1)
        self.assertEqual(targets[0]["prompt"], "select_card")
        self.assertEqual(targets[0]["effect"], "e2")
        self.assertEqual(targets[0]["players"], ["自己"])
        self.assertEqual(targets[0]["zones"], ["怪兽区"])
        self.assertIn("系列0xA2", targets[0]["filter"]["text"])
        self.assertIn("取对象", targets[0]["note"])
        yn = [p for p in doc["prompts"] if p["prompt"] == "select_effect_yn"]
        self.assertEqual(len(yn), 1)
        self.assertEqual(yn[0]["effect"], "e2")
        self.assertEqual(doc["chain"]["speed"], None)
        self.assertIsNone(doc["chain"]["can_chain"])

    def test_missing_script_is_unknown_not_invented(self):
        self.run_main("--card", str(DUMMY))
        doc = self.contract(DUMMY)
        self.assertEqual(doc["extraction"]["status"], "unknown")
        self.assertIsNone(doc["source"]["script_file"])
        self.assertIsNone(doc["source"]["script_sha256"])
        self.assertEqual(doc["prompts"], [])
        self.assertEqual(doc["timings"], [])
        self.assertEqual(doc["card"]["type_names"], ["monster", "normal"])
        self.assertIn("no script", " ".join(doc["extraction"]["notes"]))

    def test_select_unselect_prompts_follow_current_flow_dsl(self):
        self.run_main("--card", str(SUBSELECT))
        doc = self.contract(SUBSELECT)
        unsel = [p for p in doc["prompts"] if p["prompt"] == "select_unselect_card"]
        self.assertGreaterEqual(len(unsel), 1)
        kinds = {p.get("kind") for p in unsel}
        self.assertIn("same_count", kinds)
        self.assertIn("select_sub_group", kinds)
        for p in unsel:
            self.assertIs(p["flow_supported"], True)
            self.assertIn("select_card", p["note"])
            self.assertNotIn("unsupported_prompt", p["note"])
        sub = [p for p in unsel if p["kind"] == "select_sub_group"][0]
        self.assertIsInstance(sub["filter"]["raw"], str)
        self.assertIn("sgfilter", sub["filter"]["raw"])
        self.assertEqual(sub["filter"]["quality"], "dynamic")

    def test_source_hashes_refer_to_user_data(self):
        self.run_main("--card", str(ARCHIVE))
        doc = self.contract(ARCHIVE)
        src = doc["source"]
        self.assertEqual(src["script_file"], "script/c%d.lua" % ARCHIVE)
        with io.open(os.path.join(self.ygo, "script", "c%d.lua" % ARCHIVE), "rb") as fh:
            want = hashlib.sha256(fh.read()).hexdigest()
        self.assertEqual(src["script_sha256"], want)
        with io.open(os.path.join(self.ygo, "cards.cdb"), "rb") as fh:
            cdb_want = hashlib.sha256(fh.read()).hexdigest()
        self.assertEqual(src["cdb_sha256"], cdb_want)


class EffectOrdinalAndBranchHelperTests(ExtractorTestBase):
    def test_resolve_set_description_only_reads_stringid_or_literal(self):
        r = self.mod.resolve_set_description("aux.Stringid(990106,1)", 990106)
        self.assertEqual(r, (990106 * 16 + 1, 1, "resolved", "stringid"))
        r = self.mod.resolve_set_description("aux.Stringid(id, 2)", 990106, {"id": 990106})
        self.assertEqual(r, (990106 * 16 + 2, 2, "resolved", "stringid"))
        self.assertEqual(self.mod.resolve_set_description("aux.Stringid(990106, K)", 990106)[2],
                         "unresolved")
        self.assertEqual(self.mod.resolve_set_description("", 990106), (None, None, "missing", None))
        self.assertEqual(self.mod.resolve_set_description("990106*16+3", 990106),
                         (990106 * 16 + 3, None, "resolved", "literal"))

    def test_effect_numbers_ordinal_conflict_and_unmapped(self):
        self.run_main("--card", str(EFFECTS))
        doc = self.contract(EFFECTS)
        en = doc["effect_numbers"]
        self.assertEqual(en["schema"], "ygo-card-effect-numbers/1")
        self.assertEqual(sorted(en["numbers"]), ["1", "3"])
        self.assertEqual(en["numbers"]["1"]["desc"], EFFECTS * 16)
        self.assertEqual(en["numbers"]["1"]["mode"], "ignition")
        self.assertEqual(en["numbers"]["1"]["desc_offset"], 0)
        self.assertEqual(en["numbers"]["3"]["desc"], EFFECTS * 16 + 2)
        self.assertEqual(en["numbers"]["3"]["mode"], "ignition")
        self.assertEqual(len(en["conflicts"]), 1)
        c = en["conflicts"][0]
        self.assertEqual(c["number"], 2)
        self.assertEqual(c["effects"], ["e2", "e3"])
        self.assertEqual(c["reason"], "multiple_effects_share_description_offset")
        self.assertTrue(any(u.get("lua_effect") == "e5" for u in en["unmapped"]))
        # the per-timing description block records the same raw expression
        e1 = [t for t in doc["timings"] if t["effect"] == "e1"][0]
        self.assertEqual(e1["description"]["offset"], 0)
        self.assertEqual(e1["description"]["kind"], "stringid")

    def test_condition_summary_and_branch_paths(self):
        c = self.mod._condition_summary("#tg2>0")
        self.assertEqual(c["quality"], "static")
        self.assertIn("非空", c["text"])
        c2 = self.mod._condition_summary("tg3 and #tg3>0")
        self.assertIn("存在且非空", c2["text"])
        self.assertEqual(self.mod._condition_summary("sc")["quality"], "dynamic")
        body = ("function x.activate(e,tp,eg,ep,ev,re,r,rp)\n"
                "  local a=1\n"
                "  if a>0 then\n"
                "    for i=1,3 do\n"
                "      if i==2 then\n"
                "        foo()\n"
                "      elseif i==3 then\n"
                "        bar()\n"
                "      end\n"
                "    end\n"
                "  elseif a==0 then\n"
                "    baz()\n"
                "  else\n"
                "    qux()\n"
                "  end\n"
                "end\n")
        segs = self.mod.if_branch_segments(body)
        labels = {s["label"] for s in segs}
        self.assertTrue({"if#1", "elseif#2", "else#3"} <= labels)
        p1 = self.mod.branch_path_at(segs, body.index("foo()"))
        self.assertEqual([x["label"] for x in p1], ["if#1", "if#1"])
        p2 = self.mod.branch_path_at(segs, body.index("baz()"))
        self.assertEqual([x["label"] for x in p2], ["elseif#2"])
        p3 = self.mod.branch_path_at(segs, body.index("qux()"))
        self.assertEqual([x["label"] for x in p3], ["else#3"])

    def test_zone_may_need_place(self):
        self.assertTrue(self.mod._zone_may_need_place("")[0])
        may, kind = self.mod._zone_may_need_place("0x60")
        self.assertTrue(may)
        self.assertEqual(kind, "emz")
        self.assertTrue(self.mod._zone_may_need_place("LOCATION_MZONE")[0])
        self.assertFalse(self.mod._zone_may_need_place("LOCATION_SZONE")[0])
        self.assertFalse(self.mod._zone_may_need_place("0x8")[0])
        self.assertTrue(self.mod._zone_may_need_place("zone2")[0])

    def test_spsummon_metadata_annotation_is_additive(self):
        timings = [{"effect": "e1"}, {"effect": "e2"}]
        prompts = [
            {"prompt": "select_card", "effect": "e1", "hint": "HINTMSG_SPSUMMON"},
            {"prompt": "select_place", "effect": "e1", "implicit": True},
            {"prompt": "select_card", "effect": "e2", "hint": "HINTMSG_TOGRAVE"},
        ]
        meta = self.mod.annotate_spsummon_metadata(timings, prompts)
        self.assertEqual(meta, {"target_prompts": 1, "place_prompts": 1, "effects": 1})
        self.assertTrue(prompts[0].get("special_summon_target"))
        self.assertTrue(prompts[1].get("special_summon_place"))
        self.assertNotIn("special_summon_target", prompts[2])
        self.assertEqual(timings[0]["spsummon"],
                         {"target_prompts": 1, "place_prompts": 1,
                          "target_prompt_names": ["select_card"],
                          "place_prompt_names": ["select_place"]})
        self.assertNotIn("spsummon", timings[1])


class SelectionOutputTests(ExtractorTestBase):
    def test_index_merges_cards_and_is_deterministic(self):
        stdout, _ = self.run_main("--card", str(ARCHIVE), "--card", str(SUBSELECT), "--card", str(DUMMY))
        self.assertIn("built 3 contracts", stdout)
        idx = self.index()
        self.assertEqual(idx["schema"], "ygo-card-contract-index/1")
        self.assertEqual(idx["count"], 3)
        self.assertEqual([c["id"] for c in idx["cards"]], sorted([ARCHIVE, SUBSELECT, DUMMY]))
        by_id = {c["id"]: c for c in idx["cards"]}
        self.assertEqual(by_id[ARCHIVE]["extraction"], "complete")
        self.assertEqual(by_id[DUMMY]["extraction"], "unknown")
        self.assertEqual(by_id[ARCHIVE]["ref"], "contracts/%d.json" % ARCHIVE)
        self.assertEqual(by_id[ARCHIVE]["calibration"], "static_only")
        # building the same inputs again produces byte-identical files
        out2 = os.path.join(self.tmp, "out2")
        self.run_main("--card", str(ARCHIVE), "--card", str(SUBSELECT), "--card", str(DUMMY), out=out2)
        for name in ("index.json", "contracts/%d.json" % ARCHIVE, "contracts/%d.json" % SUBSELECT):
            with io.open(os.path.join(self.out, name), "rb") as a, io.open(os.path.join(out2, name), "rb") as b:
                self.assertEqual(a.read(), b.read(), name)

    def test_index_merges_with_existing_file(self):
        self.run_main("--card", str(ARCHIVE))
        self.run_main("--card", str(DUMMY))
        idx = self.index()
        self.assertEqual(idx["count"], 2)
        self.assertEqual([c["id"] for c in idx["cards"]], [ARCHIVE, DUMMY])

    def test_no_index_flag(self):
        self.run_main("--card", str(ARCHIVE), "--no-index")
        self.assertFalse(os.path.exists(os.path.join(self.out, "index.json")))
        self.assertTrue(os.path.isfile(os.path.join(self.out, "contracts", "%d.json" % ARCHIVE)))

    def test_all_builds_every_scripted_card(self):
        stdout, _ = self.run_main("--all", out=os.path.join(self.tmp, "out_all"))
        self.assertIn("built 4 contracts", stdout)
        out = os.path.join(self.tmp, "out_all")
        with io.open(os.path.join(out, "index.json"), encoding="utf-8") as fh:
            ids = [c["id"] for c in json.load(fh)["cards"]]
        self.assertEqual(ids, sorted([ARCHIVE, SENTINEL, SUBSELECT, EFFECTS]))

    def test_deck_selection_reads_main_and_extra_only(self):
        decks = os.path.join(self.tmp, "decks")
        os.makedirs(decks)
        with io.open(os.path.join(decks, "FixtureDeck.ydk"), "w", encoding="utf-8") as fh:
            fh.write("#created by test\n#main\n%d\n%d\n#extra\n%d\n!side\n%d\n" % (
                ARCHIVE, SENTINEL, EXTRA, SUBSELECT))
        stdout, _ = self.run_main("--deck", "FixtureDeck", "--decks-dir", decks)
        self.assertIn("built 3 contracts", stdout)
        self.assertEqual([c["id"] for c in self.index()["cards"]], [ARCHIVE, SENTINEL, EXTRA])

    def test_calibration_is_opt_in(self):
        self.run_main("--card", str(ARCHIVE))
        self.assertEqual(self.contract(ARCHIVE)["calibration"]["status"], "static_only")
        cal = os.path.join(self.tmp, "cal.json")
        with io.open(cal, "w", encoding="utf-8") as fh:
            json.dump({"schema": "ygo-card-contract-calibration/1",
                       "cards": {str(ARCHIVE): {"status": "verified", "notes": ["synthetic"]}}}, fh)
        out2 = os.path.join(self.tmp, "out_cal")
        self.run_main("--card", str(ARCHIVE), "--calibration", cal, out=out2)
        doc = self.contract(ARCHIVE, out2)
        self.assertEqual(doc["calibration"]["status"], "verified")
        self.assertEqual(doc["calibration"]["notes"], ["synthetic"])
        self.assertEqual(self.index(out2)["cards"][0]["calibration"], "verified")

    def test_missing_calibration_file_is_an_error(self):
        with self.assertRaises(SystemExit):
            self.run_main("--card", str(ARCHIVE), "--calibration", os.path.join(self.tmp, "nope.json"))


class CliErrorTests(ExtractorTestBase):
    def run_expect_error(self, argv, needle):
        stderr = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as ctx:
                self.mod.main(argv)
        self.assertNotEqual(ctx.exception.code, 0)
        self.assertIn(needle, stderr.getvalue())

    def test_requires_ygopro_dir(self):
        with mock.patch.dict(os.environ, {"YGOPRO_DIR": ""}):
            self.run_expect_error(["--card", str(ARCHIVE)], "--ygopro-dir is required")

    def test_requires_a_selection(self):
        self.run_expect_error(["--ygopro-dir", self.ygo], "nothing selected")

    def test_missing_cdb_is_an_error(self):
        empty = os.path.join(self.tmp, "empty_ygo")
        os.makedirs(os.path.join(empty, "script"))
        stderr = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit):
                self.mod.main(["--card", str(ARCHIVE), "--ygopro-dir", empty, "--out", self.out])
        self.assertIn("cards.cdb not found", stderr.getvalue())

    def test_missing_script_dir_is_an_error(self):
        no_script = os.path.join(self.tmp, "no_script_ygo")
        os.makedirs(no_script)
        build_cdb(os.path.join(no_script, "cards.cdb"))
        stderr = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit):
                self.mod.main(["--card", str(ARCHIVE), "--ygopro-dir", no_script, "--out", self.out])
        self.assertIn("script/ directory not found", stderr.getvalue())

    def test_unknown_deck_is_an_error(self):
        decks = os.path.join(self.tmp, "decks")
        os.makedirs(decks)
        self.run_expect_error(["--deck", "NoSuchDeck", "--decks-dir", decks, "--ygopro-dir", self.ygo],
                              "no .ydk deck matching")

    def test_card_missing_from_cdb_is_an_error(self):
        self.run_expect_error(["--card", "424242", "--ygopro-dir", self.ygo],
                              "none of the selected cards were found in cards.cdb")

    def test_env_ygopro_dir_is_used_when_flag_is_absent(self):
        with mock.patch.dict(os.environ, {"YGOPRO_DIR": self.ygo}):
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                rc = self.mod.main(["--card", str(ARCHIVE), "--out", self.out])
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.isfile(os.path.join(self.out, "contracts", "%d.json" % ARCHIVE)))


if __name__ == "__main__":
    unittest.main()
