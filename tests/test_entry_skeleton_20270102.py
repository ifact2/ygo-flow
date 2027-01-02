# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
# -*- coding: utf-8 -*-
"""Dynamic-entry skeleton: action-only stacks, phase anchor display, pre-step context.

Pure helper tests (no host controller / sidecar); synthetic cards only.
"""
import os
import unittest

from ygo_flow import flow_compile, flow_text

PHASE_TEMPLATE = """# ygo-flow-text/3.0
phase Draw
chain 900001 {
  effect {
    option 0
    return unknown
  }
}
"""

PHASE_SUFFIX_TEMPLATE = """# ygo-flow-text/3.0
phase Draw
chain 900001 {
  effect {
    option 0
    select_card card_id=900002 count=1
  }
}
"""

NO_PHASE_SUFFIX_TEMPLATE = """# ygo-flow-text/3.0
chain 900001 {
  effect {
    option 0
    select_card card_id=900002 count=1
  }
}
"""

PHASE_SK = [{"op": "phase", "phase": "Draw"}, {"op": "chain", "card_id": 900001}]
ACTION_SK = [{"op": "chain", "card_id": 900001}]
OBS_DRAW = {"phase": "Draw", "turn_player": "you", "chain": []}
RUNS = [{"executed": [{"op": "chain", "card_id": 900001}]}]

class EntrySkeletonActionOnlyTests(unittest.TestCase):
    def _ctx(self, **kw):
        ctx = {"obs": dict(OBS_DRAW), "prompt": "select_card", "runs": RUNS,
               "flow_resume_expect": {"skeleton": [dict(x) for x in PHASE_SK],
                                       "resolution_cut": True}}
        ctx.update(kw)
        return ctx

    def test_phase_template_with_phase_expectation_is_verified(self):
        res = flow_compile.entry_skeleton_check([dict(x) for x in PHASE_SK], self._ctx())
        self.assertTrue(res["verified"], res)
        self.assertEqual(res["errors"], [])
        self.assertIn("phase_surface", res["evidence"])
        self.assertIn("receipts", res["evidence"])
        self.assertIn("flow_resume_expect", res["evidence"])

    def test_action_only_template_with_phase_expectation_is_verified(self):
        res = flow_compile.entry_skeleton_check([dict(x) for x in ACTION_SK], self._ctx())
        self.assertTrue(res["verified"], res)
        self.assertEqual(res["errors"], [])
        self.assertNotIn("phase_surface", res["evidence"])
        self.assertIn("receipts", res["evidence"])
        self.assertIn("flow_resume_expect", res["evidence"])

    def test_negative_cases_keep_contradiction_and_top_level_passthrough(self):
        bad = flow_compile.entry_skeleton_check(
            [{"op": "chain", "card_id": 99999999}], self._ctx())
        self.assertFalse(bad["verified"])
        self.assertEqual(bad["errors"][0]["code"], "entry_skeleton_mismatch")
        phase_bad = flow_compile.entry_skeleton_check(
            [dict(x) for x in PHASE_SK],
            self._ctx(obs={"phase": "Main1", "turn_player": "you", "chain": []}))
        self.assertFalse(phase_bad["verified"])
        self.assertEqual(phase_bad["errors"][0]["code"], "entry_skeleton_mismatch")
        self.assertEqual(phase_bad["errors"][0]["reason"], "phase surface mismatch")
        # phase-only skeleton with no obs.phase keeps the old unverified behaviour
        unknown = flow_compile.entry_skeleton_check(
            [{"op": "phase", "phase": "Draw"}],
            self._ctx(obs={"chain": []}, runs=[]))
        self.assertFalse(unknown["verified"])
        self.assertEqual(unknown["errors"][0]["code"], "entry_skeleton_unverified")
        top = flow_compile.entry_skeleton_check([], self._ctx())
        self.assertIsNone(top["verified"])
        self.assertEqual(top["errors"], [])

    def test_pre_steps_entry_allows_previous_phase_context(self):
        # 2027-01-01 instant phase: an entry inside `phase Main1 { chain ... }`
        # runs at the pre-transition chain window; obs is the previous phase
        # (Draw/Standby).  The phase header stays in the skeleton and the
        # previous-phase context is allowed while an action follows it.
        src = ("phase Main1 {\n  chain 900001 {\n    effect {\n"
               "      select_card [900002]\n    }\n  }\n}\n")
        doc = flow_text.parse_flow_text(src)
        _inst, meta = flow_text.flatten_entry_doc(doc, "select_card 900002")
        self.assertEqual([h.get("op") for h in meta["skeleton"]],
                         ["phase", "chain"])
        ctx = {"obs": {"phase": "Draw", "turn_player": "you", "chain": []},
               "prompt": "select_card",
               "runs": [{"executed": [{"op": "chain", "card_id": 900001}]}],
               "flow_resume_expect": {"skeleton": meta["skeleton"],
                                      "resolution_cut": True}}
        res = flow_compile.entry_skeleton_check(meta["skeleton"], ctx)
        self.assertTrue(res["verified"], res)
        self.assertIn("phase_pre_context", res["evidence"])
        # once the engine is past the target phase the context is invalid
        late = flow_compile.entry_skeleton_check(
            meta["skeleton"],
            dict(ctx, obs={"phase": "Main2", "turn_player": "you", "chain": []}))
        self.assertFalse(late["verified"])
        self.assertEqual(late["errors"][0]["reason"], "phase surface mismatch")

    def test_action_only_helper_filters_phase_in_every_stack(self):
        self.assertEqual(flow_compile._skeleton_action_headers(PHASE_SK), ACTION_SK)
        self.assertEqual(flow_compile._skeleton_action_headers(["x", None] + PHASE_SK),
                         ACTION_SK)
        cmp = flow_compile._compare_header_stack(ACTION_SK, PHASE_SK)
        self.assertTrue(cmp["ok"], cmp)
        # a tail_chain carrying a phase anchor must not shift the outer comparison
        res = flow_compile.entry_skeleton_check(
            [{"op": "phase", "phase": "Draw"}, {"op": "chain", "card_id": 900001}]
            , self._ctx(active_flow={"resolution_cut": True, "tail_chain": [dict(x) for x in PHASE_SK]}))
        self.assertTrue(res["verified"], res)
        self.assertIn("active_flow_resolution_cut", res["evidence"])


class DynamicEntryIdLocatorTests(unittest.TestCase):
    def test_bare_integer_names_step_matches_id_locator(self):
        step = {"op": "select_card", "names": [900002]}
        self.assertTrue(flow_text.locator_matches_step(step, "select_card", "id:900002"))
        self.assertFalse(flow_text.locator_matches_step(step, "select_card", "id:900003"))
        self.assertIn("900002", flow_text.step_card_labels(step))
        by_id = {"op": "select_card", "card_id": 900002}
        self.assertIn("id:900002", flow_text.step_card_labels(by_id))

    def test_resolve_entry_with_id_locator_and_occurrence(self):
        head = ("# ygo-flow-text/3.0\n"
                "phase Main1\n"
                "activate \"Fixture Courier\"\n"
                "effect {\n")
        doc = flow_text.parse_flow_text(head + "  select_card 900002\n}\n")
        r1 = flow_text.resolve_entry(doc, "select_card id:900002")
        self.assertEqual(r1["step"].get("op"), "select_card")
        doc2 = flow_text.parse_flow_text(
            head + "  select_card 900002\n  select_card 900002\n}\n")
        r2 = flow_text.resolve_entry(doc2, "select_card 900002#2")
        self.assertEqual(r2["step"].get("op"), "select_card")
        self.assertEqual(r2.get("occurrence"), 2)
        self.assertEqual(r2.get("path"), "steps[1].follow[1]")
        self.assertEqual(r2.get("locator"), "select_card 900002#2")


if __name__ == "__main__":
    unittest.main()