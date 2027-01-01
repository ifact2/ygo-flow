# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
"""Unit tests for the tri-state condition helper (ygo_flow.conditions)."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import fixture_db as fx
from ygo_flow import conditions


def chain_offers(*names, no=True):
    out = [{"id": "chain:%d" % i, "kind": "chain", "name": n,
            "label": "Chain %d: %s" % (i + 1, n)} for i, n in enumerate(names)]
    if no:
        out.append({"id": "no", "kind": "no", "label": "Do not chain"})
    return out


class ConditionTests(unittest.TestCase):
    def ctx(self, prompt="select_chain", params=None, offers=None, obs=None):
        return conditions._ctx(prompt, params or {}, offers or [],
                               fx.make_obs() if obs is None else obs)

    def test_prompt_and_forced_flag(self):
        ctx = self.ctx(params={"any_forced": True})
        self.assertTrue(conditions._cond("prompt", "select_chain", ctx))
        self.assertFalse(conditions._cond("prompt", "select_idle", ctx))
        self.assertTrue(conditions._cond("any_forced", True, ctx))
        self.assertFalse(conditions._cond("any_forced", False, ctx))

    def test_turn_phase_and_lp(self):
        ctx = self.ctx(obs=fx.make_obs())
        self.assertTrue(conditions._cond("turn_player", "you", ctx))
        self.assertFalse(conditions._cond("turn_player", "opponent", ctx))
        self.assertTrue(conditions._cond("phase_in", ["Main1"], ctx))
        self.assertFalse(conditions._cond("phase_in", ["Battle"], ctx))
        self.assertTrue(conditions._cond("you_lp_gte", 8000, ctx))
        self.assertFalse(conditions._cond("you_lp_gte", 8001, ctx))
        self.assertTrue(conditions._cond("opponent_lp_lte", 8000, ctx))

    def test_hand_field_and_chain_counts(self):
        ctx = self.ctx(obs=fx.make_obs())
        self.assertTrue(conditions._cond("you_hand_count_gte", 1, ctx))
        self.assertFalse(conditions._cond("you_hand_count_gte", 2, ctx))
        self.assertTrue(conditions._cond("you_field_empty", True, ctx))
        self.assertTrue(conditions._cond("opponent_field_empty", True, ctx))
        self.assertTrue(conditions._cond("chain_empty", True, ctx))
        self.assertTrue(conditions._cond("opponent_monster_count_lte", 0, ctx))
        self.assertFalse(conditions._cond("opponent_monster_count_gte", 1, ctx))

    def test_offer_name_kind_and_type_conditions(self):
        offers = chain_offers("Fixture Scout", "Fixture Courier")
        offers[0]["card"] = {"types": ["monster", "effect"]}
        ctx = self.ctx(offers=offers)
        self.assertTrue(conditions._cond("offer_names_any", ["Fixture Scout"], ctx))
        self.assertFalse(conditions._cond("offer_names_any", ["Nothing"], ctx))
        self.assertTrue(conditions._cond("offer_name_contains_any", ["Courier"], ctx))
        self.assertTrue(conditions._cond("offer_kinds_all", ["chain"], ctx))
        self.assertTrue(conditions._cond("offer_types_any", ["effect"], ctx))
        self.assertEqual(conditions._cond("offer_count_gte", 2, ctx), True)
        self.assertTrue(conditions.offer_name(offers[0]) == "Fixture Scout")

    def test_timing_and_chain_has_any(self):
        obs = fx.make_obs()
        obs["chain"] = ["Fixture Scout"]
        ctx = self.ctx(params={"timing": 7}, offers=chain_offers("Fixture Scout"), obs=obs)
        self.assertTrue(conditions._cond("timing_in", [7, 8], ctx))
        self.assertFalse(conditions._cond("timing_in", [3], ctx))
        self.assertTrue(conditions._cond("chain_has_any", ["Fixture Scout"], ctx))
        self.assertFalse(conditions._cond("chain_empty", True, ctx))

    def test_missing_observation_fields_are_unknown(self):
        ctx = self.ctx(obs={})
        self.assertIsNone(conditions._cond("turn_player", "you", ctx))
        self.assertIsNone(conditions._cond("phase_in", ["Main1"], ctx))
        self.assertIsNone(conditions._cond("you_field_empty", True, ctx))
        self.assertIsNone(conditions._cond("you_lp_gte", 4000, ctx))
        self.assertIsNone(conditions._cond("you_hand_count_gte", 1, ctx))
        self.assertIsNone(conditions._cond("chain_empty", True, ctx))
        self.assertIsNone(conditions._cond("not_a_condition", 1, ctx))
        # timing_in is unknown until the caller supplies params.timing
        self.assertIsNone(conditions._cond("timing_in", [0], ctx))

    def test_offer_name_reads_live_offer_shapes(self):
        self.assertEqual(conditions.offer_name({"name": "Fixture Scout"}), "Fixture Scout")
        self.assertEqual(conditions.offer_name({"card": {"name": "Fixture Courier"}}),
                         "Fixture Courier")
        self.assertEqual(conditions.offer_name({"label": "\u8fde\u9501 1: Fixture Scout [desc=x]"}),
                         "Fixture Scout")
        self.assertEqual(conditions.offer_name({"label": "no label"}), "")


if __name__ == "__main__":
    unittest.main()
