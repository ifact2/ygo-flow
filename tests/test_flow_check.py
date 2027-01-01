# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
"""Pure unit tests for ygo_flow.flow_check (the static "flow compiler").

These are the card-data-independent cases of the original YgoPlayer test
suite, ported to the synthetic fixture database in fixture_db.py.  Controller
integration tests (API / LLM retry loops) are intentionally not part of this
package.
"""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import fixture_db as fx
from ygo_flow import flow as flow_engine
from ygo_flow import flow_check


class FlowCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dbpath = fx.build_cards_cdb(os.path.join(self.tmp.name, "fixture.cdb"))
        self.cdb = flow_engine.CardDB(self.dbpath)

    def doc(self, steps, **extra):
        d = {"schema": "ygo-flow/1", "id": "check-flow", "deck": "FixtureDeck",
             "when": {"turn_player": "you", "phase_in": ["Main1"]}, "steps": steps}
        d.update(extra)
        return d

    def test_monster_zone_overflow_reports_step_number(self):
        obs = fx.make_obs()
        obs["you"]["monster_zones"] = [
            {"known": True, "id": fx.SCOUT, "name": "Fixture Scout", "types": ["monster"],
             "position": "face_up_attack", "seq": i, "atk": 0, "def": 0, "level": 1}
            for i in range(5)]
        doc = self.doc([
            {"op": "battle", "optional": True},
            {"op": "attack", "card": "any", "optional": True},
            {"op": "mp2", "optional": True},
            {"op": "summon", "card_id": fx.SCOUT, "optional": True}])
        flow_engine.validate_flow(doc, deck="FixtureDeck", card_db=self.cdb,
                                  deck_ids=set(fx.DECK_IDS))
        res = flow_check.analyze_flow(doc, obs, card_db=self.cdb)
        self.assertFalse(res["ok"])
        errs = [e for e in res["errors"] if e["code"] == "monster_zone_full"]
        self.assertTrue(errs)
        self.assertEqual(errs[0]["step"], 4)
        self.assertEqual(errs[0]["path"], "steps[3]")
        text = flow_check.format_issues(res["errors"])
        self.assertIn("第 4 步", text)
        self.assertIn("steps[3]", text)

    def test_phase_and_after_end_are_compile_errors(self):
        doc = self.doc([{"op": "summon", "card_id": fx.SCOUT},
                        {"op": "attack", "card": "any"}])
        res = flow_check.analyze_flow(doc, fx.make_obs(), card_db=self.cdb)
        self.assertFalse(res["ok"])
        e = [x for x in res["errors"] if x["code"] == "phase_prompt_mismatch"]
        self.assertTrue(e)
        self.assertEqual(e[0]["step"], 2)
        doc2 = self.doc([{"op": "end"}, {"op": "battle"}])
        res2 = flow_check.analyze_flow(doc2, fx.make_obs(), card_db=self.cdb)
        self.assertFalse(res2["ok"])
        self.assertEqual(res2["errors"][0]["code"], "flow_after_end")
        self.assertEqual(res2["errors"][0]["step"], 2)

    def test_draw_dependent_condition_passes_with_warnings(self):
        doc = self.doc([{"op": "if", "when": {"you_hand_count_gte": 2},
                          "then": [{"op": "summon", "card_id": fx.SCOUT}],
                          "else": [{"op": "end"}]}],
                        when={"you_hand_count_gte": 2})
        res = flow_check.analyze_flow(doc, fx.make_obs(), card_db=self.cdb)
        self.assertTrue(res["ok"])
        self.assertTrue(res["warnings"])
        self.assertTrue(any(w["code"] == "when_not_satisfied_now" for w in res["warnings"]))

    def test_creative_valid_flow_is_not_rejected(self):
        doc = self.doc([
            {"op": "if", "when": {"you_lp_gte": 4000},
             "then": [{"op": "battle", "optional": True}],
             "else": [{"op": "end"}]},
            {"op": "repeat", "times": 2, "steps": [
                {"op": "attack", "card": "any", "optional": True}]},
            {"op": "mp2", "optional": True},
            {"op": "activate", "card_id": fx.SCOUT, "optional": True},
            {"op": "end"}])
        flow_engine.validate_flow(doc, deck="FixtureDeck", card_db=self.cdb,
                                  deck_ids=set(fx.DECK_IDS))
        res = flow_check.analyze_flow(doc, fx.make_obs(), card_db=self.cdb)
        self.assertTrue(res["ok"], res["errors"])
        self.assertTrue(any(w["code"] == "effect_not_modeled" for w in res["warnings"]))

    def test_tribute_unpayable_with_small_stub_card_db(self):
        class StubDB:
            def get(self, cid):
                if cid == fx.COLOSSUS:
                    return {"id": fx.COLOSSUS, "name": "Fixture Colossus", "type": 1,
                            "atk": 2500, "def": 2000, "level": 7}
                return None

            def by_name(self, name):
                return self.get(fx.COLOSSUS) if name == "Fixture Colossus" else None

        obs = fx.make_obs()
        obs["you"]["monster_zones"] = []
        doc = self.doc([{"op": "summon", "card_id": fx.COLOSSUS}])
        db = StubDB()
        flow_engine.validate_flow(doc, deck="FixtureDeck", card_db=db,
                                  deck_ids={fx.COLOSSUS})
        res = flow_check.analyze_flow(doc, obs, card_db=db)
        self.assertFalse(res["ok"])
        self.assertEqual(res["errors"][0]["code"], "tribute_unpayable")
        self.assertEqual(res["errors"][0]["step"], 1)

    def test_end_battle_ends_the_turn_but_mp2_enters_main2(self):
        doc = self.doc([{"op": "battle"}, {"op": "end_battle"}, {"op": "end"}])
        res = flow_check.analyze_flow(doc, fx.make_obs(), card_db=self.cdb)
        self.assertFalse(res["ok"])
        self.assertEqual(res["errors"][0]["code"], "flow_after_end")
        self.assertEqual(res["errors"][0]["step"], 3)
        good = self.doc([{"op": "battle"}, {"op": "mp2"}, {"op": "end"}])
        res2 = flow_check.analyze_flow(good, fx.make_obs(), card_db=self.cdb)
        self.assertTrue(res2["ok"], res2["errors"])


if __name__ == "__main__":
    unittest.main()
