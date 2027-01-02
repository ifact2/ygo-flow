# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
# -*- coding: utf-8 -*-
"""2027-01-02 sub-flow def/call (RFC 20270102-flow-subflow-experience §1, phase 1).

Covers: def/call text syntax + constraints + serializer round-trip; call
expansion (reference not copy) with nesting/cycle/depth/size limits and
provenance; compile wiring with line-numbered errors; session-level local
def registry lifecycle; lib ref resolution against the active library;
library def-container assets.  Offline, no LLM / no real engine.
"""
import json
import os
import sys
import tempfile
import shutil
import unittest

AGENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if AGENT_DIR not in sys.path:
    sys.path.insert(0, AGENT_DIR)

from ygo_flow import flow as flow_engine, flow_compile, flow_library, flow_subflow, flow_text
import fixture_db as fx

HDR = "# ygo-flow-text/3.0\n"


class DefCallParserTests(unittest.TestCase):
    def test_def_and_call_parse(self):
        text = HDR + "def negate {\n  chain 900002 { effect { select_card [900002] } }\n}\nphase Main1\ncall local:negate\nend\n"
        res = flow_text.parse_flow_text_with_map(text)
        doc = res.doc
        self.assertIn("negate", doc.get("defs") or {})
        self.assertEqual(doc["defs"]["negate"]["steps"][0]["op"], "chain")
        self.assertEqual(doc["defs"]["negate"]["line"], 2)
        self.assertEqual(doc["steps"][1], {"op": "call", "ref": "local:negate"})
        self.assertEqual(res.line_map["steps[1]"], (6, 1))
        self.assertEqual(res.line_map["defs.negate.steps[0]"][0], 3)

    def test_def_only_file_is_legal_template(self):
        doc = flow_text.parse_flow_text(HDR + "def a {\n  chain_pass\n}\n")
        self.assertIn("a", doc["defs"])
        self.assertEqual(doc.get("steps"), [])

    def test_serializer_roundtrip_with_defs(self):
        text = HDR + "def negate {\n  chain 900002 { effect { select_card [900002] } }\n}\nphase Main1\ncall local:negate\ncall lib:FixtureDeck/engage-search/negate_by_crossout\nend\n"
        doc = flow_text.parse_flow_text(text)
        out = flow_text.flow_to_text(doc)
        self.assertIn("def negate {", out)
        self.assertIn("call local:negate", out)
        self.assertIn("call lib:FixtureDeck/engage-search/negate_by_crossout", out)
        doc2 = flow_text.parse_flow_text(out)
        self.assertEqual(doc2.get("defs"), doc.get("defs"))
        self.assertEqual(doc2.get("steps"), doc.get("steps"))

    def _err(self, text, code):
        with self.assertRaises(flow_text.FlowTextError) as cm:
            flow_text.parse_flow_text(text)
        self.assertEqual(cm.exception.code, code, cm.exception.message)
        self.assertGreaterEqual(cm.exception.line, 1)
        return cm.exception

    def test_def_constraints(self):
        self._err(HDR + "def a {\n  phase Main1\n}\n", "def_phase_forbidden")
        self._err(HDR + "def a {\n  end\n}\n", "def_phase_forbidden")
        self._err(HDR + "def a {\n  opp phase Battle { chain_pass }\n}\n", "def_phase_forbidden")
        self._err(HDR + "def a {\n}\n", "def_empty")
        self._err(HDR + "def 9bad {\n  chain_pass\n}\n", "text_syntax")
        self._err(HDR + "def a {\n  chain_pass\n}\ndef a {\n  chain_pass\n}\n", "def_duplicate")
        self._err(HDR + "phase Main1 {\n  def a {\n    chain_pass\n  }\n}\n", "def_not_top_level")
        self._err(HDR + "if turn_player == you {\n  def a {\n    chain_pass\n  }\n}\n", "def_not_top_level")

    def test_call_ref_syntax_errors(self):
        self._err(HDR + "call bogus\n", "call_ref_invalid")
        self._err(HDR + "call lib:D/f\n", "lib_ref_missing_def")
        self._err(HDR + "call local:9x\n", "call_ref_invalid")
        self._err(HDR + "call lib:D/f/../x\n", "call_ref_invalid")


class _FakeResolver(object):
    def __init__(self, local=None, lib=None):
        self._local = local or {}
        self._lib = lib or {}
    def local(self, name):
        return self._local.get(name)
    def names(self):
        return list(self._local.keys())
    def lib(self, deck, fid, dname):
        return self._lib.get((deck, fid, dname), {"error": "lib_flow_not_found"})


class ExpansionTests(unittest.TestCase):
    def test_same_file_inline_and_provenance(self):
        doc = {"schema": "ygo-flow/1", "id": "t", "deck": "D",
               "defs": {"a": {"steps": [{"op": "summon", "card_id": 1}], "line": 2}},
               "steps": [{"op": "call", "ref": "local:a"}, {"op": "end"}]}
        lm = {"steps[0]": (5, 1), "steps[1]": (6, 1), "defs.a.steps[0]": (2, 3)}
        r = flow_subflow.expand_calls(doc, line_map=lm)
        self.assertTrue(r["ok"], r["errors"])
        self.assertTrue(r["expanded"])
        self.assertEqual(r["doc"]["steps"][0]["op"], "summon")
        self.assertEqual(r["doc"]["steps"][1]["op"], "end")
        self.assertEqual(r["line_map"]["steps[0]"], (2, 3))
        self.assertEqual(r["line_map"]["steps[1]"], (6, 1))
        prov = r["provenance"][0]
        self.assertEqual(prov["ref"], "local:a")
        self.assertEqual(prov["path"], "steps[0]")
        self.assertEqual(prov["line"], 5)
        self.assertEqual(prov["expanded_steps"], 1)
        # source doc untouched (reference, not copy)
        self.assertEqual(doc["steps"][0]["op"], "call")

    def test_nested_calls_and_cycle_and_depth(self):
        doc = {"defs": {"a": {"steps": [{"op": "call", "ref": "local:b"}]},
                        "b": {"steps": [{"op": "chain_pass"}]}},
               "steps": [{"op": "call", "ref": "local:a"}]}
        r = flow_subflow.expand_calls(doc)
        self.assertTrue(r["ok"], r["errors"])
        self.assertEqual(r["doc"]["steps"][0]["op"], "chain_pass")
        self.assertEqual(len(r["provenance"]), 2)
        cyc = {"defs": {"x": {"steps": [{"op": "call", "ref": "local:x"}]}},
               "steps": [{"op": "call", "ref": "local:x"}]}
        rc = flow_subflow.expand_calls(cyc)
        self.assertFalse(rc["ok"])
        self.assertEqual(rc["errors"][0]["code"], "call_cycle_detected")
        deep = {"defs": {}, "steps": [{"op": "call", "ref": "local:d0"}]}
        for i in range(10):
            deep["defs"]["d%d" % i] = {"steps": [{"op": "call", "ref": "local:d%d" % (i + 1)}]}
        deep["defs"]["d10"] = {"steps": [{"op": "chain_pass"}]}
        rd = flow_subflow.expand_calls(deep, max_depth=8)
        self.assertFalse(rd["ok"])
        self.assertEqual(rd["errors"][0]["code"], "call_depth_exceeded")

    def test_lib_resolution_and_errors(self):
        lib = {("D", "f", "n"): {"steps": [{"op": "chain_pass"}], "line": 3}}
        doc = {"steps": [{"op": "call", "ref": "lib:D/f/n"}]}
        r = flow_subflow.expand_calls(doc, resolver=_FakeResolver(lib=lib),
                                      line_map={"steps[0]": (7, 1)})
        self.assertTrue(r["ok"], r["errors"])
        self.assertEqual(r["provenance"][0]["kind"], "lib")
        self.assertEqual(r["provenance"][0]["deck"], "D")
        # cross-file inlined steps locate at the call site line
        self.assertEqual(r["line_map"]["steps[0]"], (7, 1))
        for ref, code in (("lib:D/missing/n", "lib_flow_not_found"),
                          ("lib:D/f/missing", "lib_flow_not_found")):
            rr = flow_subflow.expand_calls({"steps": [{"op": "call", "ref": ref}]},
                                           resolver=_FakeResolver(lib=lib))
            self.assertFalse(rr["ok"])
            self.assertEqual(rr["errors"][0]["code"], code)
        unavail = {("D", "f", "n"): {"error": "lib_def_unavailable"}}
        ru = flow_subflow.expand_calls(doc, resolver=_FakeResolver(lib=unavail))
        self.assertEqual(ru["errors"][0]["code"], "lib_def_unavailable")
        # no resolver: lib needs one; local missing lists available names
        rn = flow_subflow.expand_calls(doc)
        self.assertEqual(rn["errors"][0]["code"], "call_resolver_required")
        rm = flow_subflow.expand_calls({"steps": [{"op": "call", "ref": "local:zz"}]},
                                       resolver=_FakeResolver(local={"aa": {"steps": []}}))
        self.assertEqual(rm["errors"][0]["code"], "local_def_not_found")
        self.assertIn("aa", rm["errors"][0]["message"])

    def test_size_cap(self):
        doc = {"defs": {"big": {"steps": [{"op": "chain_pass"}] * 10}},
               "steps": [{"op": "call", "ref": "local:big"}]}
        r = flow_subflow.expand_calls(doc, max_steps=5)
        self.assertFalse(r["ok"])
        self.assertEqual(r["errors"][0]["code"], "call_expansion_too_large")


class CompileSubflowTests(unittest.TestCase):
    IDS = sorted(fx.DECK_IDS)

    def test_compile_expands_same_file_def(self):
        text = HDR + "def negate {\n  chain 900002 { effect { select_card [900002] } }\n}\nphase Main1\ncall local:negate\nend\n"
        r = flow_compile.compile_flow_text(text, deck="FixtureDeck", deck_ids=self.IDS)
        self.assertTrue(r["ok"], r["errors"])
        self.assertIn("negate", r.get("defs") or {})
        exp = r.get("subflow_expansion") or {}
        self.assertEqual(exp["calls"][0]["ref"], "local:negate")

    def test_compile_cross_file_local_needs_resolver(self):
        text = HDR + "phase Main1\ncall local:elsewhere\nend\n"
        r = flow_compile.compile_flow_text(text, deck="FixtureDeck", deck_ids=self.IDS)
        self.assertFalse(r["ok"])
        self.assertEqual(r["errors"][0]["code"], "local_def_not_found")
        self.assertEqual(r["errors"][0]["line"], 3)
        reg = _FakeResolver(local={"elsewhere": {"steps": [
            {"op": "chain", "card_id": fx.COURIER, "follow": [{"op": "select_card", "names": ["Fixture Courier"]}]}],
            "source_path": "other.flow", "line": 2}})
        r2 = flow_compile.compile_flow_text(text, deck="FixtureDeck", deck_ids=self.IDS,
                                            subflow_resolver=reg)
        self.assertTrue(r2["ok"], r2["errors"])
        self.assertEqual(r2["subflow_expansion"]["calls"][0]["source_path"], "other.flow")

    def test_compile_lib_ref_without_resolver(self):
        text = HDR + "phase Main1\ncall lib:D/f/n\nend\n"
        r = flow_compile.compile_flow_text(text, deck="FixtureDeck", deck_ids=self.IDS)
        self.assertFalse(r["ok"])
        self.assertEqual(r["errors"][0]["code"], "call_resolver_required")


class ValidateDefsTests(unittest.TestCase):
    def _doc(self, defs, steps=None):
        return {"schema": "ygo-flow/1", "id": "t", "deck": "D",
                "defs": defs, "steps": steps if steps is not None else [{"op": "end"}]}

    def test_template_with_call_and_defs_valid(self):
        doc = self._doc({"a": {"steps": [{"op": "chain_pass"}]}},
                        [{"op": "call", "ref": "local:a"}])
        flow_engine.validate_flow(doc)

    def test_def_only_container_valid(self):
        doc = self._doc({"a": {"steps": [{"op": "chain_pass"}]}}, [])
        flow_engine.validate_flow(doc)

    def test_def_body_phase_rejected(self):
        doc = self._doc({"a": {"steps": [{"op": "phase", "phase": "Main1"}]}})
        with self.assertRaises(flow_engine.FlowError) as cm:
            flow_engine.validate_flow(doc)
        self.assertTrue(any("def_phase_forbidden" in e for e in cm.exception.errors))

    def test_bad_def_name_and_empty_rejected(self):
        doc = self._doc({"9bad": {"steps": [{"op": "chain_pass"}]}})
        with self.assertRaises(flow_engine.FlowError) as cm:
            flow_engine.validate_flow(doc)
        self.assertTrue(any("def_name_invalid" in e for e in cm.exception.errors))
        doc2 = self._doc({"a": {"steps": []}})
        with self.assertRaises(flow_engine.FlowError) as cm2:
            flow_engine.validate_flow(doc2)
        self.assertTrue(any("def_empty" in e for e in cm2.exception.errors))

    def test_bad_call_ref_rejected(self):
        doc = self._doc({}, [{"op": "call", "ref": "bogus"}])
        with self.assertRaises(flow_engine.FlowError) as cm:
            flow_engine.validate_flow(doc)
        self.assertTrue(any("call_ref_invalid" in e for e in cm.exception.errors))


class LibraryDefsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ygo-subflow-lib-")
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))

    def test_save_flow_with_defs_and_def_names(self):
        doc = {"schema": "ygo-flow/1", "id": "engage-search", "deck": "FixtureDeck",
               "defs": {"negate_by_crossout": {"steps": [{"op": "chain_pass"}]}},
               "steps": [{"op": "end"}]}
        ent = flow_library.save_flow(self.tmp, "FixtureDeck", doc, source="builtin")
        self.assertEqual(ent.get("def_names"), ["negate_by_crossout"])
        got, ent2 = flow_library.read_flow(self.tmp, "FixtureDeck", "engage-search")
        self.assertIn("negate_by_crossout", got["defs"])

    def test_save_flow_rejects_invalid_def(self):
        doc = {"schema": "ygo-flow/1", "id": "bad-defs", "deck": "FixtureDeck",
               "defs": {"a": {"steps": [{"op": "phase", "phase": "Main1"}]}},
               "steps": [{"op": "end"}]}
        with self.assertRaises(flow_library.FlowLibraryError):
            flow_library.save_flow(self.tmp, "FixtureDeck", doc, source="builtin")


class _FakeKR(object):
    loaded = True
    def __init__(self, index, docs):
        self._index = index
        self._docs = docs
    def flow_index(self, deck):
        return self._index.get(deck) or {}
    def flow_candidates(self, deck):
        return self._docs.get(deck) or []


if __name__ == "__main__":
    unittest.main()
