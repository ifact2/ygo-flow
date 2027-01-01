# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
"""2027-01-01 syntax sync tests: settlement scope, single-card sugar,
`return unknown` placement/container, auto-block placement and the actionable
prompt_mismatch wording (synthetic card data only)."""
import json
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


class FlowTextSyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dbpath = fx.build_cards_cdb(os.path.join(self.tmp.name, "fixture.cdb"))
        self.cdb = flow_engine.CardDB(self.dbpath)
        self.ids = set(fx.DECK_IDS)

    def _err(self, text):
        with self.assertRaises(flow_text.FlowTextError) as cm:
            flow_text.parse_flow_text(text)
        return cm.exception

    def test_single_card_sugar_parses_to_lists_and_roundtrips(self):
        text = (
            'activate "Fixture Courier"\n'
            "effect {\n"
            "  select_card 900002\n"
            "  select_card names=900001\n"
            '  if you_hand_names_any "Fixture Scout" {\n'
            "    option 0\n"
            "  }\n"
            "}\n"
        )
        doc = flow_text.parse_flow_text(text)
        # 2027-01-01: auto {} removed (mechanical defaults are unconditional).
        self.assertNotIn("auto", doc)
        follow = doc["steps"][0]["follow"]
        self.assertEqual(follow[0]["names"], [fx.COURIER])
        self.assertEqual(follow[1]["names"], [fx.SCOUT])
        self.assertEqual(follow[2]["when"],
                         {"you_hand_names_any": ["Fixture Scout"]})
        out = flow_text.flow_to_text(doc)
        self.assertIn("select_card [900002]", out)
        self.assertIn("select_card [900001]", out)
        self.assertIn('you_hand_names_any ["Fixture Scout"]', out)
        self.assertEqual(flow_text.parse_flow_text(out), doc)
        self.assertEqual(flow_text.flow_to_text(flow_text.parse_flow_text(out)), out)

    def test_sugar_rejects_multi_card_bare_words_and_int_conditions(self):
        body = 'activate "Fixture Courier"\neffect {\n  %s\n}\n'
        for line in ("select_card 900001 900002",
                     "select_card [900001] 900002"):
            e = self._err(body % line)
            self.assertEqual(e.code, "text_bad_positional", line)
            self.assertEqual(e.line, 3, line)
            self.assertIn("列表", e.message, line)
        e2 = self._err("if you_hand_names_any 900002 {\n  end\n}\n")
        self.assertEqual(e2.code, "text_bad_condition")
        self.assertIn("卡名", e2.message)

    def test_settlement_scope_and_auto_position(self):
        e = self._err("select_card 900002\n")
        self.assertEqual(e.code, "text_scope_violation")
        self.assertEqual(e.line, 1)
        self.assertIn("effect", e.message)
        for text in ("return unknown\n",
                     "phase Main1 {\n  return unknown\n}\n",
                     'activate "Fixture Courier"\nchain "Fixture Chimera" {\n'
                     '  return unknown\n}\n'):
            ex = self._err(text)
            self.assertEqual(ex.code, "text_scope_violation", text)
        e_auto = self._err("end\nauto { select_card names=900002 }\n")
        # 2027-01-01: auto {} removed regardless of position.
        self.assertEqual(e_auto.code, "text_auto_removed")
        self.assertEqual(e_auto.line, 2)
        e_chain = self._err('activate "Fixture Courier"\n'
                            'chain "Fixture Chimera" {\n  option 0\n}\n')
        self.assertEqual(e_chain.code, "chain_unsupported_stmt")
        doc = flow_text.parse_flow_text(
            'activate "Fixture Courier"\neffect {\n  option 0\n}\n'
            'chain "Fixture Chimera" {\n  effect {\n    option 0\n  }\n}\n')
        self.assertEqual([s["op"] for s in doc["steps"]], ["activate", "chain"])

    def test_return_unknown_container_and_serialization(self):
        text = (
            'activate "Fixture Courier"\n'
            'chain "Fixture Chimera" {\n'
            "  effect {\n"
            "    option 0\n"
            "    return unknown\n"
            "  }\n"
            "}\n"
        )
        doc = flow_text.parse_flow_text(text)
        self.assertEqual(doc["returns"], [{"reason": "unknown",
                                           "container": "steps[0].follow[0].follow"}])
        out = flow_text.flow_to_text(doc)
        self.assertIn("return unknown", out)
        chain_at = out.index('chain "Fixture Chimera"')
        ret_at = out.index("return unknown")
        self.assertLess(chain_at, ret_at)
        self.assertLess(ret_at, out.rindex("}"))
        self.assertEqual(flow_text.parse_flow_text(out), doc)
        self.assertEqual(flow_text.flow_to_text(flow_text.parse_flow_text(out)), out)

    def test_json_allow_short_rejects_bare_top_level_prompt(self):
        doc = {"schema": "ygo-flow/1", "id": "t", "deck": "FixtureDeck",
               "steps": [{"op": "select_card", "names": [fx.SCOUT],
                          "count": 1}]}
        r = flow_compile.compile_flow_text(
            json.dumps(doc), deck="FixtureDeck", card_db=self.cdb,
            deck_ids=self.ids, allow_short=True)
        self.assertFalse(r.get("ok"))
        self.assertTrue(r.get("scope_violation"))
        codes = [e.get("code") for e in r.get("errors", [])]
        self.assertIn("text_scope_violation", codes)

    def test_prompt_mismatch_wording_and_unselect_hint(self):
        st = flow_engine.new_state({"schema": "ygo-flow/1", "id": "t",
                                    "deck": "FixtureDeck",
                                    "steps": [{"op": "select_card",
                                               "names": [fx.SCOUT], "count": 1}]})
        r = flow_engine.try_execute(st, "select_idle", {}, [], {})
        self.assertEqual(r["reason"], "prompt_mismatch")
        self.assertEqual(
            r["detail"],
            "next step is select_card (answers select_card/select_unselect_card"
            " prompts), current prompt is select_idle")
        # A step that is neither select_card nor an auto-mechanic prompt keeps
        # the prompt_mismatch path (bare end is now [phase End, end]).
        st2 = flow_engine.new_state({"schema": "ygo-flow/1", "id": "t2",
                                     "deck": "FixtureDeck",
                                     "steps": [{"op": "battle"}]})
        r2 = flow_engine.try_execute(st2, "select_unselect_card", {}, [], {})
        self.assertEqual(r2["reason"], "prompt_mismatch")
        self.assertIn("select_unselect_card 由现有 select_card 步骤合并回答",
                      r2["detail"])
        self.assertIn("effect{}", r2["detail"])

    def test_resume_is_dynamic_only_in_text(self):
        # 2027-01-01: hand-written resume is closed; continuation uses a
        # dynamic entry at submission time (resume:true + entry).
        text = ('activate "Fixture Courier"\neffect {\n  resume\n'
                '  select_card 900002\n}\n')
        with self.assertRaises(flow_text.FlowTextError) as cm:
            flow_text.parse_flow_text(text)
        self.assertEqual(cm.exception.code, "text_resume_dynamic_only")
        self.assertEqual(cm.exception.line, 3)
        self.assertIn("resume:true", cm.exception.message)
        self.assertIn("entry", cm.exception.message)
        comp = flow_compile.compile_flow_text(text, deck="FixtureDeck", allow_short=True)
        self.assertFalse(comp["ok"])
        self.assertEqual(comp["errors"][0]["code"], "text_resume_dynamic_only")


if __name__ == "__main__":
    unittest.main()
