# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
# -*- coding: utf-8 -*-
"""2027-01-02 control-flow try/any (RFC 20270102-flow-subflow-experience §2, phase 2).

Covers: text syntax / canonical / round-trip / scope + branch-limit errors;
expansion shapes (try body -> steps, any branches -> steps, nested calls);
validation / plan_shape / completeness / flow_check walks; probe orchestration
(short-circuit, full, budget, degradation, try any, skips, errors with lines).
Probe orchestration is exercised with a deterministic fake probe_fn (bring your
own engine via the probe_fn contract).
"""
import json
import os
import sys
import time
import unittest

AGENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(AGENT_DIR)
if AGENT_DIR not in sys.path:
    sys.path.insert(0, AGENT_DIR)

from ygo_flow import flow as flow_engine, flow_check, flow_compile, flow_control, flow_subflow, flow_text
import fixture_db as fx

HDR = "# ygo-flow-text/3.0\n"
GOOD = "900002"
BAD = "900003"

ANY_TEXT = (HDR + "def bad {\n  summon 900003\n}\ndef good {\n  summon 900002\n}\n"
            + "any {\n  call local:bad\n  call local:good\n}\n")
TRY_TEXT = (HDR + "def bad {\n  summon 900003\n}\n"
            + "try call local:bad\nsummon 900002\nend\n")


def _walk_all(steps):
    for s in steps or []:
        if not isinstance(s, dict):
            continue
        yield s
        for k in ("follow", "then", "else", "steps", "pre_steps", "default"):
            if isinstance(s.get(k), list):
                for x in _walk_all(s[k]):
                    yield x
        for c in s.get("cases") or []:
            if isinstance(c, dict):
                for x in _walk_all(c.get("steps")):
                    yield x
        for b in s.get("branches") or []:
            if isinstance(b, dict):
                for x in _walk_all(b.get("steps")):
                    yield x
        if isinstance(s.get("body"), dict):
            for x in _walk_all([s["body"]]):
                yield x


def _has_bad(steps):
    for s in _walk_all(steps):
        if s.get("card_id") == fx.CHIMERA:
            return True
    return False


class _FakeEngine(object):
    """Deterministic stand-in for core_dryrun.check_flow: a candidate doc is
    feasible iff it does not summon 900003 (flags flip to model drift)."""
    def __init__(self):
        self.bad_feasible = False
        self.good_feasible = True
        self.calls = []

    def check_flow(self, settings, se, flow, **kw):
        self.calls.append(flow)
        bad = _has_bad((flow or {}).get("steps"))
        ok = self.bad_feasible if bad else self.good_feasible
        errs = [] if ok else [{"code": "engine_illegal",
                               "message": "900003 当前场况不可召唤（fake 引擎）",
                               "path": "steps[0].op", "line": 3}]
        return {"attempted": True, "available": True, "ok": ok,
                "errors": errs, "warnings": [], "degraded": None,
                "result": {"ok": ok, "errors": errs,
                           "baseline": {"status": "flow_completed" if ok else "error",
                                        "steps": [], "errors": errs},
                           "resolution": None},
                "latency_ms": 1, "snapshot_ms": 1,
                "snapshot": {"snapshot_sha256": "sha-fake",
                             "source": "srvpro2_pending_snapshot"},
                "status": "flow_completed" if ok else "error",
                "default_chain": None}


# ---------------------------------------------------------------------------
# parser / canonical / round-trip
# ---------------------------------------------------------------------------
class ControlParserTests(unittest.TestCase):
    def _err(self, text, code):
        with self.assertRaises(flow_text.FlowTextError) as cm:
            flow_text.parse_flow_text(text)
        self.assertEqual(cm.exception.code, code, cm.exception.message)
        self.assertGreaterEqual(cm.exception.line, 1)
        self.assertTrue(cm.exception.snippet)
        return cm.exception

    def test_try_forms_canonical(self):
        d = flow_text.parse_flow_text(HDR + "try call local:a\n")
        self.assertEqual(d["steps"][0], {"op": "try", "body": {"op": "call", "ref": "local:a"}})
        d2 = flow_text.parse_flow_text(HDR + "try local:a\n")
        self.assertEqual(d2["steps"], d["steps"])  # sugar
        d3 = flow_text.parse_flow_text(HDR + "try lib:D/f/n\n")
        self.assertEqual(d3["steps"][0]["body"]["ref"], "lib:D/f/n")
        d4 = flow_text.parse_flow_text(HDR + "try {\n  chain_pass\n}\n")
        self.assertEqual(d4["steps"][0], {"op": "try", "steps": [{"op": "chain_pass"}]})
        d5 = flow_text.parse_flow_text(HDR + "any { call local:a; call lib:D/f/n }\n")
        self.assertEqual(d5["steps"][0], {"op": "any", "branches": [
            {"op": "call", "ref": "local:a"}, {"op": "call", "ref": "lib:D/f/n"}]})
        d6 = flow_text.parse_flow_text(HDR + "try any { call local:a; call local:b }\n")
        self.assertEqual(d6["steps"][0]["op"], "try")
        self.assertEqual(d6["steps"][0]["steps"][0]["op"], "any")

    def test_roundtrip(self):
        texts = [
            HDR + "try call local:a\n",
            HDR + "try {\n  chain_pass\n}\n",
            HDR + "any {\n  call local:a\n  call lib:D/f/n\n}\n",
            HDR + "try any { call local:a; call local:b }\n",
            HDR + "phase Main1\ntry call local:a\nany { call local:a; call local:b }\nend\n",
            HDR + "def d {\n  try call local:a\n  any { call local:b }\n}\ncall local:d\n",
            HDR + "if you_lp >= 1000 {\n  try call local:a\n}\n",
            HDR + "while you_lp >= 1000 max_iters=2 {\n  any { call local:a }\n}\n",
        ]
        for t in texts:
            doc = flow_text.parse_flow_text(t)
            out = flow_text.flow_to_text(doc)
            doc2 = flow_text.parse_flow_text(out)
            self.assertEqual(doc2.get("steps"), doc.get("steps"), t)
            self.assertEqual(doc2.get("defs"), doc.get("defs"), t)

    def test_scope_and_limit_errors(self):
        self._err(HDR + "any { }\n", "empty_any_block")
        self._err(HDR + "any {\n" + "\n".join("call local:a%d" % i for i in range(9)) + "\n}\n",
                  "any_too_many_branches")
        self._err(HDR + "any {\n  activate 900002\n}\n", "any_branch_invalid")
        self._err(HDR + "try { }\n", "text_syntax")
        self._err(HDR + "try bogus\n", "text_syntax")
        self._err(HDR + "try call lib:D/f\n", "lib_ref_missing_def")
        e = self._err(HDR + "activate 900002\neffect {\n  try call local:a\n}\n", "text_control_scope")
        self.assertEqual(e.line, 4)
        e = self._err(HDR + "chain 900002 {\n  effect {\n    any { call local:a }\n  }\n}\n",
                      "text_control_scope")
        self.assertEqual(e.line, 4)
        self._err(HDR + "phase Main1 {\n  try call local:a\n}\n", "phase_pre_stmt_invalid")
        e = self._err(HDR + "phase Main1\nany { }\n", "empty_any_block")
        self.assertEqual(e.line, 3)

    def test_line_map_paths(self):
        res = flow_text.parse_flow_text_with_map(HDR + "any {\n  call local:a\n  call local:b\n}\n")
        self.assertEqual(res.line_map["steps[0].branches[0]"][0], 3)
        self.assertEqual(res.line_map["steps[0].branches[1]"][0], 4)
        res = flow_text.parse_flow_text_with_map(HDR + "try call local:a\n")
        self.assertEqual(res.line_map["steps[0].body"][0], 2)


# ---------------------------------------------------------------------------
# expansion shapes
# ---------------------------------------------------------------------------
class ControlExpansionTests(unittest.TestCase):
    DEFS = {"a": {"steps": [{"op": "summon", "card_id": 1}], "line": 2},
            "b": {"steps": [{"op": "chain_pass"}], "line": 4}}

    def test_try_body_and_any_branch_shapes(self):
        doc = {"defs": self.DEFS,
               "steps": [{"op": "try", "body": {"op": "call", "ref": "local:a"}},
                         {"op": "any", "branches": [{"op": "call", "ref": "local:a"},
                                                     {"op": "call", "ref": "local:b"}]},
                         {"op": "call", "ref": "local:b"}]}
        lm = {"steps[0]": (6, 1), "steps[0].body": (6, 5), "steps[1]": (7, 1),
              "steps[1].branches[0]": (8, 3), "steps[1].branches[1]": (9, 3),
              "steps[2]": (10, 1), "defs.a.steps[0]": (2, 3), "defs.b.steps[0]": (4, 3)}
        r = flow_subflow.expand_calls(doc, line_map=lm)
        self.assertTrue(r["ok"], r["errors"])
        d = r["doc"]
        self.assertEqual(d["steps"][0], {"op": "try", "_ref": "local:a",
                                         "steps": [{"op": "summon", "card_id": 1}]})
        self.assertEqual(d["steps"][1]["branches"][0]["steps"], [{"op": "summon", "card_id": 1}])
        self.assertEqual(d["steps"][1]["branches"][0]["_ref"], "local:a")
        self.assertEqual(d["steps"][1]["branches"][1]["steps"], [{"op": "chain_pass"}])
        self.assertEqual(d["steps"][2], {"op": "chain_pass"})
        self.assertEqual(r["line_map"]["steps[0].steps[0]"], (2, 3))
        self.assertEqual(r["line_map"]["steps[1].branches[0].steps[0]"], (2, 3))
        self.assertEqual(r["line_map"]["steps[2]"], (4, 3))
        paths = [p["path"] for p in r["provenance"]]
        self.assertIn("steps[0].body", paths)
        self.assertIn("steps[1].branches[0]", paths)
        self.assertIn("steps[1].branches[1]", paths)
        # reference, not copy: source untouched
        self.assertEqual(doc["steps"][0]["body"]["op"], "call")

    def test_nested_and_try_any_and_inline(self):
        doc = {"defs": {"c": {"steps": [{"op": "call", "ref": "local:a"}]},
                        "a": {"steps": [{"op": "chain_pass"}]}},
               "steps": [{"op": "try", "body": {"op": "call", "ref": "local:c"}}]}
        r = flow_subflow.expand_calls(doc)
        self.assertTrue(r["ok"], r["errors"])
        self.assertEqual(r["doc"]["steps"][0]["steps"], [{"op": "chain_pass"}])
        self.assertEqual(len(r["provenance"]), 2)
        doc2 = {"defs": self.DEFS,
                "steps": [{"op": "try", "steps": [{"op": "any", "branches": [
                    {"op": "call", "ref": "local:a"}, {"op": "call", "ref": "local:b"}]}]}]}
        r2 = flow_subflow.expand_calls(doc2)
        self.assertTrue(r2["ok"], r2["errors"])
        inner = r2["doc"]["steps"][0]["steps"][0]
        self.assertEqual(inner["op"], "any")
        self.assertEqual(inner["branches"][0]["steps"], [{"op": "summon", "card_id": 1}])
        doc3 = {"defs": self.DEFS,
                "steps": [{"op": "try", "steps": [{"op": "call", "ref": "local:a"}, {"op": "end"}]}]}
        r3 = flow_subflow.expand_calls(doc3)
        self.assertEqual(r3["doc"]["steps"][0]["steps"], [{"op": "summon", "card_id": 1}, {"op": "end"}])

    def test_cycle_and_depth_inside_branches(self):
        doc = {"defs": {"x": {"steps": [{"op": "call", "ref": "local:x"}]}},
               "steps": [{"op": "any", "branches": [{"op": "call", "ref": "local:x"}]}]}
        r = flow_subflow.expand_calls(doc)
        self.assertFalse(r["ok"])
        self.assertEqual(r["errors"][0]["code"], "call_cycle_detected")


# ---------------------------------------------------------------------------
# validation / plan_shape / completeness / flow_check
# ---------------------------------------------------------------------------
class ControlValidationTests(unittest.TestCase):
    BASE = {"schema": "ygo-flow/1", "id": "t", "deck": "D"}

    def _verr(self, doc, code):
        with self.assertRaises(flow_engine.FlowError) as cm:
            flow_engine.validate_flow(doc)
        self.assertTrue(any(code in str(x) for x in cm.exception.errors),
                        (code, cm.exception.errors))

    def test_template_and_expanded_valid(self):
        d = dict(self.BASE, steps=[{"op": "try", "body": {"op": "call", "ref": "local:a"}},
                                   {"op": "any", "branches": [{"op": "call", "ref": "local:a"},
                                                               {"op": "call", "ref": "lib:D/f/b"}]},
                                   {"op": "end"}])
        flow_engine.validate_flow(d)
        d2 = dict(self.BASE, steps=[
            {"op": "try", "steps": [{"op": "summon", "card_id": 1,
                                     "follow": [{"op": "select_card", "names": ["x"]}]}]},
            {"op": "any", "branches": [
                {"steps": [{"op": "activate", "card_id": 2, "follow": [{"op": "option", "index": 0}]}]},
                {"steps": [{"op": "chain_pass"}]}]},
            {"op": "end"}])
        flow_engine.validate_flow(d2)
        shape = flow_engine.plan_shape(d2)
        self.assertTrue(shape["has_action"])
        self.assertFalse(shape["trivial"])

    def test_invalid_forms(self):
        self._verr(dict(self.BASE, steps=[{"op": "try", "body": {"op": "summon", "card_id": 1}}]),
                   "try body 必须是 call")
        self._verr(dict(self.BASE, steps=[{"op": "any", "branches": []}]), "empty_any_block")
        self._verr(dict(self.BASE, steps=[{"op": "any", "branches": [{"op": "call", "ref": "local:a"}] * 9}]),
                   "any_too_many_branches")
        self._verr(dict(self.BASE, steps=[{"op": "any", "branches": [{"op": "summon", "card_id": 1}]}]),
                   "any 分支必须是 call")
        self._verr(dict(self.BASE, steps=[{"op": "try", "body": {"op": "call", "ref": "bogus"}}]),
                   "call_ref_invalid")
        self._verr(dict(self.BASE, steps=[{"op": "activate", "card_id": 1,
                                           "follow": [{"op": "try", "body": {"op": "call", "ref": "local:a"}}]}]),
                   "text_control_scope")

    def test_json_scope_scan(self):
        doc = {"steps": [{"op": "activate", "card_id": 1,
                          "follow": [{"op": "any", "branches": [{"op": "call", "ref": "local:a"}]}]}]}
        viol = flow_text.walk_settlement_scope_violations(doc)
        self.assertTrue(any(v["code"] == "text_control_scope" for v in viol), viol)

    def test_flow_check_downgrades_branch_errors(self):
        d = dict(self.BASE, steps=[{"op": "any", "branches": [
            {"steps": [{"op": "summon", "card_id": 999999}]}]}])
        obs = fx.make_obs()
        res = flow_check.analyze_flow(d, obs)
        self.assertFalse(res.get("errors"), res.get("errors"))

    def test_derive_guard_and_paths(self):
        d = dict(self.BASE, steps=[{"op": "try", "body": {"op": "call", "ref": "local:a"}}])
        der = flow_engine.derive_entry_choice(d, "select_idle", {}, [], fx.make_obs())
        self.assertFalse(der["ok"])
        self.assertEqual(der["reason"], "control_node_unresolved")
        d2 = dict(self.BASE, steps=[{"op": "any", "branches": [
            {"steps": [{"op": "chain_pass"}]}]}])
        ann = flow_engine.annotate_step_paths(d2)
        self.assertEqual(ann["steps"][0]["branches"][0]["steps"][0]["_src_path"],
                         "steps[0].branches[0].steps[0]")
        self.assertEqual(flow_engine.step_path_of(d2, d2["steps"][0]["branches"][0]["steps"][0]),
                         "steps[0].branches[0].steps[0]")


# ---------------------------------------------------------------------------
# probe orchestration (fake probe_fn)
# ---------------------------------------------------------------------------
class ControlOrchestrationTests(unittest.TestCase):
    DEFS = {"a": {"steps": [{"op": "chain_pass"}]},
            "b": {"steps": [{"op": "summon", "card_id": 999}]},
            "c": {"steps": [{"op": "end"}]}}

    def _expanded(self, steps):
        doc = {"schema": "ygo-flow/1", "id": "t", "deck": "D",
               "defs": self.DEFS, "steps": steps}
        r = flow_subflow.expand_calls(doc)
        assert r["ok"], r["errors"]
        flow_control.assign_ctrl_ids(r["doc"])
        return r["doc"]

    def _probe(self, cand):
        bad = any(s.get("op") == "summon" and s.get("card_id") == 999
                  for s in cand["steps"])
        return {"ok": not bad,
                "errors": [] if not bad else [{"code": "engine_illegal", "message": "不可行", "line": 3}],
                "snapshot_sha256": "sha-X"}

    def test_short_circuit_and_full(self):
        doc = self._expanded([{"op": "any", "branches": [
            {"op": "call", "ref": "local:b"}, {"op": "call", "ref": "local:a"},
            {"op": "call", "ref": "local:c"}]}])
        calls = []
        r = flow_control.probe_doc(doc, lambda c: (calls.append(c), self._probe(c))[1],
                                   line_map={"steps[0]": (5, 1)})
        self.assertFalse(r["errors"])
        n = r["nodes"][0]
        self.assertEqual(n["selected"], 1)
        self.assertEqual(n["probes_used"], 2)
        self.assertTrue(n["branches"][2].get("skipped_short_circuit"))
        self.assertEqual(n["line"], 5)
        self.assertEqual(n["snapshot_sha256"], "sha-X")
        self.assertEqual(r["resolved_doc"]["steps"], [{"op": "chain_pass"}])
        self.assertEqual(r["selections"][0]["ctrl_id"], "c0")
        self.assertEqual(r["selections"][0]["ref"], "local:a")
        for c in calls:
            self.assertTrue(all(s.get("op") not in ("try", "any", "call") for s in c["steps"]))
        r2 = flow_control.probe_doc(doc, self._probe, full=True)
        self.assertEqual(r2["nodes"][0]["probes_used"], 3)
        self.assertEqual(r2["nodes"][0]["selected"], 1)

    def test_any_error_and_try_skip(self):
        doc = self._expanded([{"op": "any", "branches": [{"op": "call", "ref": "local:b"}]}])
        r = flow_control.probe_doc(doc, self._probe, line_map={"steps[0]": (7, 1)})
        self.assertEqual(r["errors"][0]["code"], "any_no_feasible_branch")
        self.assertEqual(r["errors"][0]["line"], 7)
        self.assertIn("第 7 行", r["errors"][0]["message"])
        self.assertEqual(r["resolved_doc"]["steps"], [])
        doc2 = self._expanded([{"op": "try", "body": {"op": "call", "ref": "local:b"}}, {"op": "end"}])
        r2 = flow_control.probe_doc(doc2, self._probe, line_map={"steps[0]": (2, 1)})
        self.assertFalse(r2["errors"])
        self.assertEqual(r2["skipped"][0]["reason"], "no_feasible_branch")
        self.assertEqual(r2["resolved_doc"]["steps"], [{"op": "end"}])
        self.assertTrue(r2["selections"][0]["skipped"])

    def test_try_any_composite(self):
        doc = self._expanded([{"op": "try", "steps": [{"op": "any", "branches": [
            {"op": "call", "ref": "local:b"}]}]}])
        r = flow_control.probe_doc(doc, self._probe)
        self.assertFalse(r["errors"])
        self.assertEqual(r["nodes"][0]["kind"], "try_any")
        self.assertTrue(r["skipped"])
        doc2 = self._expanded([{"op": "try", "steps": [{"op": "any", "branches": [
            {"op": "call", "ref": "local:b"}, {"op": "call", "ref": "local:a"}]}]}])
        r2 = flow_control.probe_doc(doc2, self._probe)
        self.assertEqual(r2["nodes"][0]["selected"], 1)
        self.assertEqual(r2["resolved_doc"]["steps"], [{"op": "chain_pass"}])

    def test_budget_exhaustion(self):
        doc = self._expanded([{"op": "any", "branches": [
            {"op": "call", "ref": "local:b"}, {"op": "call", "ref": "local:a"}]}])
        r = flow_control.probe_doc(doc, self._probe, max_probes=1)
        self.assertEqual(r["errors"][0]["code"], "any_probe_budget_exhausted")
        self.assertTrue(r["nodes"][0]["budget_exhausted"])
        self.assertTrue(r["nodes"][0]["branches"][1]["unprobed_budget"])
        doc2 = self._expanded([{"op": "try", "body": {"op": "call", "ref": "local:b"}}])
        r2 = flow_control.probe_doc(doc2, self._probe, max_probes=0)
        self.assertEqual(r2["skipped"][0]["reason"], "budget_exhausted")
        # wall-clock budget
        def slow(c):
            time.sleep(0.05)
            return self._probe(c)
        doc3 = self._expanded([{"op": "any", "branches": [
            {"op": "call", "ref": "local:b"}, {"op": "call", "ref": "local:b"},
            {"op": "call", "ref": "local:a"}]}])
        r3 = flow_control.probe_doc(doc3, slow, budget_ms=80)
        self.assertTrue(r3["nodes"][0]["budget_exhausted"])

    def test_nested_resolution_order(self):
        defs = {"outer": {"steps": [{"op": "any", "branches": [
                    {"op": "call", "ref": "local:a"}, {"op": "call", "ref": "local:c"}]}]},
                "a": {"steps": [{"op": "chain_pass"}]}, "c": {"steps": [{"op": "end"}]}}
        doc = {"defs": defs, "steps": [{"op": "call", "ref": "local:outer"}]}
        e = flow_subflow.expand_calls(doc)["doc"]
        flow_control.assign_ctrl_ids(e)
        r = flow_control.probe_doc(e, self._probe)
        self.assertEqual(len(r["nodes"]), 1)
        self.assertEqual(r["nodes"][0]["selected"], 0)
        self.assertEqual(r["resolved_doc"]["steps"], [{"op": "chain_pass"}])

    def test_degraded_stops_verified(self):
        doc = self._expanded([{"op": "any", "branches": [{"op": "call", "ref": "local:a"}]}])
        r = flow_control.probe_doc(doc, lambda c: {"ok": False, "errors": [], "degraded": "dryrun_URLError"})
        self.assertFalse(r["verified"])

    def test_fallback_and_selection_for(self):
        doc = self._expanded([{"op": "try", "steps": [{"op": "any", "branches": [
            {"op": "call", "ref": "local:b"}, {"op": "call", "ref": "local:a"}]}]}])
        node = doc["steps"][0]
        sel = flow_control.selection_for(node, [{"ctrl_id": "c0", "selected": 1}])
        steps, why = flow_control.fallback_steps(node, sel)
        self.assertEqual(steps, [{"op": "chain_pass"}])
        self.assertIsNone(why)
        steps, why = flow_control.fallback_steps(node, None)
        self.assertEqual(why, "no_engine_first_branch")
        self.assertEqual(steps, [{"op": "summon", "card_id": 999}])
        doc2 = self._expanded([{"op": "try", "body": {"op": "call", "ref": "local:b"}}])
        steps, why = flow_control.fallback_steps(doc2["steps"][0], {"ctrl_id": "c0", "skipped": True})
        self.assertIsNone(steps)
        self.assertEqual(why, "compile_skip")