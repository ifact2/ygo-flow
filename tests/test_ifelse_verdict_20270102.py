# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
# -*- coding: utf-8 -*-
"""2027-01-02 r19 sky-12 v2: if/else dryrun verdict.

The fork dryrun used to report the steps of an UNTAKEN if/else branch as
outcome=not_reached.  Python flow_success only accepts executed/skipped, so a
flow whose taken branch executed and which ended at the opponent decision
(status=opponent_decision, engine_ok=false, errors=[]) was judged ok=false with
an EMPTY errors list -- the model had nothing to act on and blindly rewrote the
flow.  These tests pin both sides of the contract:

* untaken branch steps are skipped -> the verdict judges only the taken path;
* a genuinely not-executed/failed step on the taken path -> ok=false AND an
  actionable error (code/step/path/line/snippet), never errors=[].
"""
import json
import os
import sys
import time
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ygo_flow import core_dryrun


# Canonical doc of the actual r19 sky-12 p1.flow v2 (flow_write event 2027-01-02
# 02:12:42; steps = chain 900001, activate 900002, if/else summon, end).
SKY12_V2_DOC = {
    "schema": "ygo-flow/1", "id": "p1", "deck": "FixtureDeck",
    "steps": [
        {"op": "chain", "card_id": 900001, "follow": [
            {"op": "option", "index": 0},
            {"op": "select_card", "names": ["Fixture Scout"]}]},
        {"op": "activate", "card_id": 900002, "follow": [
            {"op": "select_card", "names": ["Fixture Courier", "闪刀起动-连刀"]}]},
        {"op": "if", "when": {"you_hand_names_any": ["Fixture Courier"]},
         "then": [{"op": "summon", "card_id": 900001}],
         "else": [{"op": "summon", "card_id": 900002}]},
        {"op": "end"},
    ],
}


def sky12_v2_result(else_outcome="skipped"):
    """Raw dryrun result shaped like the r19 sky-12 v2 baseline."""
    return {
        "ok": False, "errors": [],
        "warnings": [
            {"code": "mechanic_auto_default", "prompt": "select_place",
             "message": "non-controller prompt select_place answered with a deterministic default"},
            {"code": "card_ref_ambiguous", "message": "卡指称命中 5 个 offer（需要 1 个）"},
            {"code": "optimistic_unknown_used", "message": "unknown information was assumed optimistically"},
        ],
        "optimistic_mode": True, "optimistic_unknown": True,
        "assumptions": [{"code": "optimistic_unknown", "type": "drawn_card_identity",
                          "card": "Fixture Courier", "kind": "optimistic"}],
        "baseline": {
            "status": "opponent_decision", "error_step": None, "error_code": None,
            "steps": [
                {"step": 1, "path": "steps[0]", "op": "chain", "outcome": "executed", "times": 1},
                {"step": 2, "path": "steps[1]", "op": "activate", "outcome": "executed", "times": 1},
                {"step": 3, "path": "steps[2].then[0]", "op": "summon", "outcome": "executed", "times": 1},
                {"step": 4, "path": "steps[2].else[0]", "op": "summon", "outcome": else_outcome},
                {"step": 5, "path": "steps[3]", "op": "end", "outcome": "executed", "times": 1},
            ],
            "resolution": {
                "pending": False, "continuation_required": False, "unknown_introduced": False,
                "actions": [
                    {"ordinal": 1, "action_op": "chain", "settled": True, "pending": False},
                    {"ordinal": 2, "action_op": "activate", "settled": True, "pending": False},
                    {"ordinal": 3, "action_op": "summon", "settled": True, "pending": False},
                ],
                "incomplete_actions": [], "unknown_actions": [], "final_status": "opponent_decision",
            },
            "trace": [{"event": "stop", "reason": "opponent_decision"}],
        },
    }


def wrapper(raw, errors=None):
    return {"attempted": True, "available": True, "ok": bool(raw.get("ok")),
            "errors": list(raw.get("errors") or []) if errors is None else list(errors),
            "warnings": list(raw.get("warnings") or []), "result": raw,
            "status": "opponent_decision", "latency_ms": 5}


def dry_settings():
    return SimpleNamespace(
        core_dryrun_enabled=True, core_dryrun_url="http://sidecar",
        core_snapshot_url="http://snapshot", core_dryrun_timeout_seconds=1.0,
        core_snapshot_timeout_seconds=1.0, core_dryrun_static_confidence=False,
        core_dryrun_record_room_fallback=False, core_dryrun_record_room_url="",
        core_dryrun_token="", core_dryrun_token_file="",
        core_dryrun_record_room_token="", core_dryrun_record_room_token_file="",
        core_dryrun_optimistic_unknown=True, windbot_db="",
        flow_exp_default_enabled=False, flow_exp_default_max_events=4,
        flow_exp_default_max_attempts=6, flow_exp_default_budget_seconds=8.0,
        flow_exp_default_max_candidates=3, flow_exp_default_min_confidence=0.6,
        flow_exp_default_track=False)


FAKE_SNAP = {"seat": 0, "phase": 1, "turn": 1, "turn_player": 0, "prompt": "select_chain",
             "snapshot_b64": "c25hcA==", "pending_message_b64": "cGVuZA==",
             "_source": "srvpro2_record_room_pending_snapshot", "_snapshot_ms": 3}


class Sky12V2VerdictTests(unittest.TestCase):
    def test_untaken_else_branch_skipped_is_flow_success(self):
        raw = sky12_v2_result("skipped")
        dr = wrapper(raw)
        # sidecar ok is False (status=opponent_decision), errors are empty
        self.assertFalse(dr["ok"])
        self.assertTrue(core_dryrun.flow_success(dr))
        sim = core_dryrun.simulation_meta(dr, "dryrun")
        self.assertTrue(sim["ok"])
        self.assertFalse(sim["engine_ok"])            # raw engine_ok stays truthful
        self.assertEqual(sim["status"], "opponent_decision")
        self.assertTrue(sim["all_steps_executed"])
        self.assertTrue(sim["card_effects_verified"])
        self.assertEqual(core_dryrun.verdict_errors(dr), [])
        # a skipped step is on the untaken path: never reported as an error
        self.assertEqual(sim["resolution"]["incomplete_actions"], [])

    def test_untaken_else_branch_counted_not_reached_fails_with_actionable_error(self):
        # BEFORE the fork fix the untaken else stayed outcome=not_reached:
        # flow_success was False while the engine reported zero errors.
        raw = sky12_v2_result("not_reached")
        dr = wrapper(raw)
        self.assertFalse(core_dryrun.flow_success(dr))
        sim = core_dryrun.simulation_meta(dr, "dryrun")
        self.assertFalse(sim["ok"])
        self.assertFalse(sim["all_steps_executed"])
        errs = core_dryrun.verdict_errors(dr)
        self.assertEqual(len(errs), 1)
        e = errs[0]
        self.assertEqual(e["code"], "step_not_executed")
        self.assertEqual((e["step"], e["path"], e["op"]), (4, "steps[2].else[0]", "summon"))
        self.assertIn("第 4 步", e["message"])
        self.assertIn("steps[2].else[0]", e["message"])
        self.assertIn("not_reached", e["message"])
        self.assertIn("skipped", e["message"])
        self.assertTrue(e["reason"])
        self.assertEqual(e["status"], "opponent_decision")

    def test_missing_steps_report_is_never_silent(self):
        raw = sky12_v2_result("skipped")
        del raw["baseline"]["steps"]
        dr = wrapper(raw)
        self.assertFalse(core_dryrun.flow_success(dr))
        errs = core_dryrun.verdict_errors(dr)
        self.assertEqual([e["code"] for e in errs], ["steps_report_missing"])
        self.assertTrue(errs[0]["message"])

    def test_check_flow_synthesizes_errors_when_engine_reports_none(self):
        raw = sky12_v2_result("not_reached")
        with mock.patch.object(core_dryrun, "fetch_snapshot", return_value=FAKE_SNAP), \
                mock.patch.object(core_dryrun, "dryrun_flow", return_value=raw):
            out = core_dryrun.check_flow(dry_settings(), {"room": "r", "name": "n"},
                                         SKY12_V2_DOC)
        self.assertTrue(out["available"])
        self.assertFalse(out["ok"])
        self.assertFalse(core_dryrun.flow_success(out))
        self.assertEqual(len(out["errors"]), 1)
        self.assertEqual(out["errors"][0]["code"], "step_not_executed")
        self.assertEqual(out["errors"][0]["step"], 4)
        self.assertEqual(out["verdict_errors"][0]["path"], "steps[2].else[0]")
        # the event brief (events.jsonl evidence) must not show ok=false errors=[]
        brief = core_dryrun.brief_for_event(out)
        self.assertFalse(brief["simulation"]["ok"])
        self.assertTrue(brief["errors"])
        self.assertEqual(brief["errors"][0]["code"], "step_not_executed")

    def test_check_flow_untaken_branch_skipped_passes_without_errors(self):
        raw = sky12_v2_result("skipped")
        with mock.patch.object(core_dryrun, "fetch_snapshot", return_value=FAKE_SNAP), \
                mock.patch.object(core_dryrun, "dryrun_flow", return_value=raw):
            out = core_dryrun.check_flow(dry_settings(), {"room": "r", "name": "n"},
                                         SKY12_V2_DOC)
        self.assertTrue(out["available"])
        self.assertEqual(out["errors"], [])
        self.assertTrue(core_dryrun.flow_success(out))
        sim = core_dryrun.simulation_meta(out, "compile")
        self.assertTrue(sim["ok"])
        self.assertTrue(sim["all_steps_executed"])
        self.assertFalse(sim["engine_ok"])
        self.assertEqual(core_dryrun.verdict_errors(out), [])
        brief = core_dryrun.brief_for_event(out)
        self.assertTrue(brief["simulation"]["ok"])
        self.assertEqual(brief["errors"], [])


if __name__ == "__main__":
    unittest.main()
