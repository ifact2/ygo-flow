# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
"""2027-01-01 DSL sync tests: text 3.0, integer card ids, select_unselect_card
mapping, parser diagnostics (synthetic card data only)."""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import fixture_db as fx
from ygo_flow import flow as flow_engine
from ygo_flow import flow_compile, flow_text


def _offer(oid, cid, name, kind="card", location=4, seq=0):
    return {"id": oid, "kind": kind, "label": name,
            "card": {"known": True, "id": cid, "name": name,
                     "controller": "you", "location": location, "seq": seq},
            "card_id": cid}


class Dsl20270101Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dbpath = fx.build_cards_cdb(os.path.join(self.tmp.name, "fixture.cdb"))
        self.cdb = flow_engine.CardDB(self.dbpath)
        self.ids = set(fx.DECK_IDS)

    def test_text_3_0_compiles_and_integer_names_are_supported(self):
        text = ("summon %d\n"
                "effect {\n"
                "  select_card [%d] count=1\n"
                "}\n"
                "end\n" % (fx.SCOUT, fx.COURIER))
        r = flow_compile.compile_flow_text(text, deck="FixtureDeck",
                                           card_db=self.cdb, deck_ids=self.ids)
        self.assertTrue(r.get("ok"), r.get("errors"))
        doc = flow_text.parse_flow_text(text)
        self.assertEqual(doc["steps"][0]["follow"][0]["names"], [fx.COURIER])
        # mixed int + string names, and execution matching by card_id
        step = {"op": "select_card", "names": [fx.COURIER, fx.SCOUT], "count": 1}
        offers = [_offer("c0", fx.SCOUT, "Fixture Scout"),
                  _offer("c1", fx.COURIER, "Fixture Courier")]
        res = flow_engine.execute_step(step, "select_card", {"min": 1, "max": 1},
                                       offers, fx.make_obs())
        self.assertTrue(res["ok"])
        self.assertEqual(res["choice"], ["c1"])
        auto = flow_engine.execute_auto({"select_card": {"names": [fx.SCOUT],
                                         "count": 1}}, "select_card",
                                        {"min": 1, "max": 1}, offers, fx.make_obs())
        self.assertEqual(auto["choice"], ["c0"])

    def test_parser_diagnostics_for_equals_and_action_block(self):
        # 2027-01-01 scope syntax: settlement prompt steps only live inside
        # the triggering action's effect{}/cost{} block.
        with self.assertRaises(flow_text.FlowTextError) as cm:
            flow_text.parse_flow_text(
                'activate "Fixture Courier"\neffect {\n  select_card [A=B]\n}')
        e = cm.exception
        self.assertEqual(e.code, "text_missing_value")
        self.assertIn("card_id", e.message)
        self.assertIn("双引号", e.message)
        with self.assertRaises(flow_text.FlowTextError) as cm2:
            flow_text.parse_flow_text("activate A B {")
        self.assertIn("effect {", cm2.exception.message)

    def test_select_card_answers_select_unselect_card_one_shot(self):
        obs = fx.make_obs()
        params = {"min": 1, "max": 1, "finishable": False,
                  "cancelable": True, "selected": 0}
        offers = [_offer("u:0", fx.COURIER, "Fixture Courier"),
                  {"id": "cancel", "kind": "cancel", "label": "cancel"}]
        st = flow_engine.new_state({
            "schema": "ygo-flow/1", "id": "t", "deck": "FixtureDeck",
            "steps": [{"op": "select_card", "names": [fx.COURIER], "count": 1}]})
        r = flow_engine.try_execute(st, "select_unselect_card", params, offers, obs)
        self.assertEqual(r["kind"], "step")
        self.assertEqual(r["choice"], ["u:0"])
        self.assertIn("unselect_plan", st)
        # engine auto-proceeds to select_idle: the step is consumed
        r2 = flow_engine.try_execute(st, "select_idle", {}, [], obs)
        self.assertEqual(r2["kind"], "done")
        # missing target interrupts instead of faking finish
        st2 = flow_engine.new_state({
            "schema": "ygo-flow/1", "id": "t", "deck": "FixtureDeck",
            "steps": [{"op": "select_card", "names": [fx.SCOUT], "count": 1}]})
        r3 = flow_engine.try_execute(st2, "select_unselect_card", params, offers, obs)
        self.assertEqual(r3["kind"], "interrupt")
        self.assertEqual(r3["reason"], "step_no_legal_mapping")
        # empty selection: cancel when offered
        st3 = flow_engine.new_state({
            "schema": "ygo-flow/1", "id": "t", "deck": "FixtureDeck",
            "steps": [{"op": "select_card", "count": 0}]})
        r4 = flow_engine.try_execute(st3, "select_unselect_card", params, offers, obs)
        self.assertEqual(r4["choice"], ["cancel"])


if __name__ == "__main__":
    unittest.main()
