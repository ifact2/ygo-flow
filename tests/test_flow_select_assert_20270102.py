# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
# -*- coding: utf-8 -*-
"""2027-01-02 A1/A2: unique-select = assert and action-settlement mechanical pass.

Pure flow-engine behaviour with synthetic fixture cards; the practice worker and
controller wiring are host-side optional integrations."""
import json
import os
import sys
import threading
import unittest

from ygo_flow import flow as flow_engine
import fixture_db as fx



def _card_offer(oid, cid, name, kind="card"):
    return {"id": oid, "kind": kind, "card_id": cid,
            "card": {"id": cid, "name": name}, "label": name}


def _obs_with_hand(cid, name):
    o = fx.make_obs(hand_names=())
    o["you"]["hand"] = [{"known": True, "seq": 0, "id": cid, "name": name,
                         "controller": "you"}]
    return o


class SelectAssertFlowTests(unittest.TestCase):
    def _state(self, step):
        return flow_engine.new_state({"id": "t", "steps": [step]})

    def test_auto_answered_unique_select_card_is_satisfied(self):
        # shape (b): engine sent select_card (single offer) but the practice
        # forced-offer layer answered it before the flow could consume the step.
        st = self._state({"op": "select_card", "names": [fx.COURIER]})
        auto = [{"prompt": "select_card", "choice": ["c0"],
                 "offers": [_card_offer("c0", fx.COURIER, "Fixture Courier")],
                 "params": {"min": 1, "max": 1},
                 "source": "practice_forced_offer"}]
        res = flow_engine.try_execute(st, "select_idle", {}, [{"id": "end", "kind": "end"}],
                                      _obs_with_hand(fx.COURIER, "Fixture Courier"),
                                      auto_answers=auto)
        self.assertEqual(res.get("kind"), "done", res)
        rows = st.get("_assert_results") or []
        self.assertEqual(rows[-1].get("kind"), "select_assert")
        self.assertEqual(rows[-1].get("outcome"), "pass")
        self.assertEqual(rows[-1].get("evidence"), "auto_answer")
        self.assertEqual(rows[-1].get("prompt_answered"), "select_card")
        self.assertEqual(st.get("last_step_op"), None)
        self.assertIsNone(flow_engine.remaining_doc(st))

    def test_auto_answered_unique_option_and_effect_yes(self):
        st = self._state({"op": "option", "index": 0})
        auto = [{"prompt": "select_option", "choice": ["328142098"],
                 "offers": [{"id": "328142098", "kind": "option"}],
                 "params": {}, "source": "flow_auto"}]
        res = flow_engine.try_execute(st, "select_idle", {}, [{"id": "end", "kind": "end"}],
                                      fx.make_obs(), auto_answers=auto)
        self.assertEqual(res.get("kind"), "done", res)
        st2 = self._state({"op": "effect_yes"})
        auto2 = [{"prompt": "select_effect_yn", "choice": ["yes"],
                  "offers": [{"id": "yes", "kind": "yes"}],
                  "params": {}, "source": "flow_auto"}]
        res2 = flow_engine.try_execute(st2, "select_idle", {}, [{"id": "end", "kind": "end"}],
                                       fx.make_obs(), auto_answers=auto2)
        self.assertEqual(res2.get("kind"), "done", res2)

    def test_multi_offer_window_is_never_skipped(self):
        # A two-candidate select_card auto-answer is a real decision: the
        # written step must NOT be treated as a satisfied assert.
        st = self._state({"op": "select_card", "names": [fx.COURIER]})
        auto = [{"prompt": "select_card", "choice": ["c0"],
                 "offers": [_card_offer("c0", fx.COURIER, "Fixture Courier"),
                             _card_offer("c1", fx.SCOUT, "闪刀起动-连刀")],
                 "params": {"min": 1, "max": 2},
                 "source": "flow_auto"}]
        res = flow_engine.try_execute(st, "select_idle", {}, [{"id": "end", "kind": "end"}],
                                      fx.make_obs(), auto_answers=auto)
        self.assertEqual(res.get("reason"), "prompt_mismatch", res)
        self.assertEqual(int(st.get("steps_executed") or 0), 0)

    def test_obs_proves_engine_auto_settled_unique_select_card(self):
        # shape (a): no prompt was sent; the target card already moved to hand.
        st = self._state({"op": "select_card", "names": [fx.COURIER]})
        prev = fx.make_obs(hand_names=())
        res = flow_engine.try_execute(st, "select_idle", {}, [{"id": "end", "kind": "end"}],
                                      _obs_with_hand(fx.COURIER, "Fixture Courier"), prev_obs=prev)
        self.assertEqual(res.get("kind"), "done", res)
        rows = st.get("_assert_results") or []
        self.assertEqual(rows[-1].get("evidence"), "obs_result")

    def test_preexisting_hand_card_is_not_selection_evidence(self):
        # 2027-01-02 tightening: a card that was already in hand in the previous
        # observation does NOT prove an auto-settled selection -> no skip.
        st = self._state({"op": "select_card", "names": [fx.COURIER]})
        obs = _obs_with_hand(fx.COURIER, "Fixture Courier")
        res = flow_engine.try_execute(st, "select_idle", {}, [{"id": "end", "kind": "end"}],
                                      obs, prev_obs=obs)
        self.assertEqual(res.get("reason"), "prompt_mismatch", res)
        self.assertEqual(int(st.get("steps_executed") or 0), 0)

    def test_same_prompt_window_failure_is_not_hidden_by_obs(self):
        # The current prompt IS select_card and the target is still offered:
        # this is the step's own window, so a selector failure must interrupt.
        st = self._state({"op": "select_card", "names": [fx.COURIER], "count": 2})
        offers = [_card_offer("c0", fx.COURIER, "Fixture Courier"),
                  _card_offer("c1", fx.SCOUT, "闪刀起动-连刀")]
        res = flow_engine.try_execute(st, "select_card", {"min": 1, "max": 1}, offers,
                                      _obs_with_hand(fx.COURIER, "Fixture Courier"))
        self.assertEqual(res.get("reason"), "step_no_legal_mapping", res)
        self.assertEqual(int(st.get("steps_executed") or 0), 0)

    def test_chain_card_ref_ambiguous_teaches_multi_effect_selectors(self):
        step = {"op": "chain", "card_id": fx.COURIER}
        cands = [{"id": "chain:0", "kind": "chain", "card_id": fx.COURIER,
                  "card": {"id": fx.COURIER, "name": "Fixture Courier"}, "desc": 1111,
                  "label": "chain 1: Fixture Courier desc=1111 effect text ~xxx"},
                 {"id": "chain:1", "kind": "chain", "card_id": fx.COURIER,
                  "card": {"id": fx.COURIER, "name": "Fixture Courier"}, "desc": 2222,
                  "label": "chain 2: Fixture Courier desc=2222 effect text ~yyy"}]
        w = flow_engine._ambiguity_warning(step, "select_chain", cands, 1, fx.make_obs(), kind="card")
        self.assertEqual(w.get("code"), "card_ref_ambiguous")
        self.assertIn("同一张卡有多个可发动效果", w.get("message") or "")
        self.assertIn("desc_contains", w.get("message") or "")
        self.assertIn("select_option", w.get("message") or "")
        self.assertTrue(any(c.get("desc") == 2222
                            for c in (w.get("candidates_detail") or [])))


if __name__ == "__main__":
    unittest.main()
