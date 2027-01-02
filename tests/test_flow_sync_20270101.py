# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
"""2027-01-01 sync tests: header meta, the spsummon compile-time macro,
dynamic-entry-only continuation (hand-written resume is closed), chain -> yn
adaptation and line-aware compact issues (synthetic card data only)."""
import copy
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import fixture_db as fx
from ygo_flow import (core_dryrun, flow as flow_engine, flow_compile, flow_library,
                     flow_locate, flow_macro, flow_text, flow_work)


HEADER = [
    "# ygo-flow-text/3.0",
    "# @intent: test intent",
    "# @cards: Fixture Scout, 900002",
    "# @kind: card_template",
    "# @requires: main phase; target can be exchanged",
    "# @axis: test-axis",
    '# @when: {"phase_in": ["Main1"]}',
    'activate "Fixture Scout"',
    "end",
]
MACRO_BASIC = (
    'activate "Fixture Scout"\n'
    "effect {\n"
    '  spsummon "Fixture Chimera" {\n'
    "    place zone=monster column=1\n"
    '    chain "Fixture Chimera" { effect { } }\n'
    "  }\n"
    "}\n"
)


class FlowSyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        dbpath = fx.build_cards_cdb(os.path.join(self.tmp.name, "fixture.cdb"))
        self.cdb = flow_engine.CardDB(dbpath)
        self.ids = set(fx.DECK_IDS)

    def _parse(self, text, **kw):
        return flow_text.parse_flow_text(text, card_db=self.cdb, **kw)

    def _err(self, text):
        with self.assertRaises(flow_text.FlowTextError) as cm:
            flow_text.parse_flow_text(text, card_db=self.cdb)
        return cm.exception

    def test_header_meta_parse_roundtrip_and_validation(self):
        text = "\n".join(HEADER) + "\n"
        doc = self._parse(text, flow_id="hdr")
        meta = doc["meta"]
        self.assertEqual(meta["intent"], "test intent")
        self.assertEqual(meta["cards"], [fx.SCOUT, fx.COURIER])
        self.assertEqual(meta["kind"], "card_template")
        self.assertEqual(meta["axis"], "test-axis")
        self.assertEqual(meta["when"], {"phase_in": ["Main1"]})
        out = flow_text.flow_to_text(doc)
        self.assertIn("# @intent: test intent", out)
        self.assertIn("# @cards: 900001, 900002", out)
        doc2 = self._parse(out, flow_id="hdr")
        self.assertEqual(doc2["meta"], doc["meta"])
        self.assertNotIn("annotations", doc)
        with_map = flow_text.parse_flow_text_with_map(text, card_db=self.cdb)
        self.assertIn("meta.cards", with_map.line_map)
        plain = self._parse("# hello\nend\n")
        self.assertNotIn("meta", plain)
        self.assertEqual(plain["annotations"][0]["text"], "hello")

    def test_header_meta_errors_carry_line_numbers(self):
        cases = [
            (["# @bogus: x", "end"], "text_meta_unknown_key", 1),
            (["# @intent: a", "# @intent: b", "end"], "text_meta_duplicate_key", 2),
            (["# @intent: a", "# @kind: nope", "# @requires: r", "end"],
             "text_meta_kind_invalid", 2),
            (["# @intent: a", "# @kind: line", "# @requires: r",
              "# @when: notjson", "end"], "text_meta_when_invalid", 4),
            (["# @intent:", "# @kind: line", "# @requires: r", "end"],
             "text_meta_empty_value", 1),
            (["# @intent: a", "# @kind: card_template", "# @requires: r", "end"],
             "text_meta_required", 1),
            (["# @intent: a", "# @kind: line", "# @requires: r", "# @cards: Nope",
              "end"], "text_meta_card_unknown", 4),
        ]
        for lines, code, line in cases:
            with self.assertRaises(flow_text.FlowTextError) as ctx:
                flow_text.parse_flow_text("\n".join(lines) + "\n", card_db=self.cdb)
            self.assertEqual(ctx.exception.code, code, lines)
            self.assertEqual(ctx.exception.line, line, lines)
            self.assertTrue(ctx.exception.snippet, lines)

    def test_meta_validation_is_soft_on_absence_and_covers_sha(self):
        meta = {"intent": "x", "kind": "card_template", "requires": "r",
                "cards": ["Fixture Scout", "900002"]}
        self.assertEqual(flow_engine.validate_flow_meta(meta, card_db=self.cdb, strict=True), [])
        self.assertEqual(meta["cards"], [fx.SCOUT, fx.COURIER])
        self.assertEqual(meta["schema"], flow_engine.FLOW_META_SCHEMA)
        bad = copy.deepcopy(meta)
        bad["cards"] = ["Nope"]
        self.assertTrue(any("unknown card" in e for e in
                            flow_engine.validate_flow_meta(bad, card_db=self.cdb)))
        legacy = {"schema": "ygo-flow/1", "id": "legacy", "deck": "FixtureDeck",
                  "steps": [{"op": "end"}]}
        flow_engine.validate_flow(legacy, deck="FixtureDeck")
        self.assertTrue(flow_engine.validate_flow_meta(None, strict=True)[0]
                        .startswith("meta_required"))
        text = "\n".join(HEADER) + "\n"
        comp = flow_compile.compile_flow_text(text, deck="FixtureDeck", card_db=self.cdb,
                                              deck_ids=self.ids)
        self.assertEqual(comp.get("meta", {}).get("cards"), [fx.SCOUT, fx.COURIER])
        doc = self._parse(text, flow_id="hdr")
        sha1 = flow_compile.flow_doc_sha256(doc)
        doc["meta"]["intent"] = "changed"
        self.assertNotEqual(sha1, flow_compile.flow_doc_sha256(doc))

    def test_spsummon_parses_as_a_macro_and_expands_statically(self):
        doc = self._parse(MACRO_BASIC)
        macro = doc["steps"][0]["follow"][0]
        self.assertEqual(macro["op"], "spsummon")
        self.assertEqual(macro["card"], "Fixture Chimera")
        self.assertEqual(macro["follow"][0]["op"], "place")
        self.assertEqual((macro["follow"][0]["zone"], macro["follow"][0]["column"]),
                         ("monster", 1))
        self.assertEqual((macro["follow"][1]["op"], macro["follow"][1]["card"]),
                         ("chain", "Fixture Chimera"))
        # 2027-01-01: spsummon is both the effect{} macro and the top-level
        # select_idle primitive.
        self.assertIn("spsummon", flow_engine.PRIMITIVE_OPS)
        res = flow_macro.expand_static(doc, card_db=self.cdb, text=MACRO_BASIC)
        self.assertTrue(res["ok"])
        self.assertFalse(res["verified"])
        exp = res["macro_expansion"]
        self.assertEqual(exp["strategy"], "static_preview")
        self.assertTrue(exp["needs_engine"])
        self.assertIn("spsummon_static_preview", exp["warnings"])
        self.assertTrue(exp["chosen"])
        ops = [s["op"] for s in res["doc"]["steps"][0]["follow"]]
        self.assertEqual(ops, ["select_card", "place", "effect_yes"])
        for ref, key, val in (("900003", "card_id", 900003),
                              ("card_id=900003", "card_id", 900003),
                              ('"Fixture Chimera"', "card", "Fixture Chimera"),
                              ('card="Fixture Chimera"', "card", "Fixture Chimera")):
            src = 'activate "Fixture Scout"\neffect { spsummon %s { } }\n' % ref
            got = self._parse(src)["steps"][0]["follow"][0]
            self.assertEqual(got[key], val, ref)
        empty = self._parse('activate "Fixture Scout"\neffect { spsummon 900003 { } }\n')
        self.assertNotIn("follow", empty["steps"][0]["follow"][0])
        res_empty = flow_macro.expand_static(empty, card_db=self.cdb)
        self.assertTrue(res_empty["ok"])
        self.assertFalse(res_empty["verified"])
        self.assertIn("effect_no", [s["op"] for s in res_empty["doc"]["steps"][0]["follow"]])

    def test_spsummon_scope_and_shape_errors(self):
        def code(src):
            return self._err(src).code
        self.assertEqual(code("spsummon 900003 { }\n"),
                         "text_spsummon_scope_denied")
        self.assertEqual(code("phase Main1 { spsummon 900003 { } }\n"),
                         "text_spsummon_scope_denied")
        self.assertEqual(code('activate "Fixture Scout"\ncost { spsummon 900003 { } }\n'),
                         "text_spsummon_scope_denied")
        self.assertEqual(code('activate "Fixture Scout"\neffect { spsummon 900003 { spsummon 900002 { } } }\n'),
                         "text_spsummon_scope_denied")
        self.assertEqual(code('opp activate "Fixture Scout" { effect { spsummon 900003 { } } }\n'),
                         "text_spsummon_scope_denied")
        self.assertEqual(code('activate "Fixture Scout"\neffect { spsummon { } }\n'),
                         "text_spsummon_missing_card")
        self.assertEqual(code('activate "Fixture Scout"\neffect { spsummon 900003 }\n'),
                         "text_spsummon_missing_body")
        self.assertEqual(code('activate "Fixture Scout"\neffect { spsummon 900003 place=5 { } }\n'),
                         "text_spsummon_place_param_removed")
        self.assertEqual(code('activate "Fixture Scout"\neffect { spsummon 900003 { place 1\n place 2 } }\n'),
                         "text_spsummon_place_duplicate")
        self.assertEqual(code('activate "Fixture Scout"\neffect { spsummon 900003 { pass\n chain 900003 { effect { } } } }\n'),
                         "text_spsummon_contradiction")
        for ref in ("name_contains=Chimera", "names=[900003]", "[900003]", "[]"):
            self.assertEqual(code('activate "Fixture Scout"\neffect { spsummon %s { } }\n' % ref),
                             "text_spsummon_card_invalid", ref)
        src = 'activate "Fixture Scout"\neffect {\n  spsummon 900003 place=5 { }\n}\n'
        exc = self._err(src)
        self.assertEqual(exc.code, "text_spsummon_place_param_removed")
        self.assertEqual(exc.line, 3)
        self.assertIn("spsummon", exc.snippet)
        with_map = flow_text.parse_flow_text_with_map(MACRO_BASIC)
        lm = with_map.line_map
        self.assertEqual(lm["steps[0].follow[0]"][0], 3)
        self.assertEqual(lm["steps[0].follow[0].follow[1]"][0], 5)

    def test_hand_written_resume_is_rejected_and_dynamic_entry_remains(self):
        cases = [
            ("resume\nend\n", 1),
            ("phase Draw {\n  resume\n  end\n}\n", 2),
            ('activate "Fixture Scout"\neffect {\n  resume\n  select_card [Fixture Courier] count=1\n}\n', 3),
            ("resume {\n  end\n}\n", 1),
        ]
        for text, line in cases:
            e = self._err(text)
            self.assertEqual(e.code, "text_resume_dynamic_only", text)
            self.assertEqual(e.line, line, text)
            self.assertIn("resume:true", e.message)
            self.assertIn("entry", e.message)
        comp = flow_compile.compile_flow_text(
            'activate "Fixture Scout"\neffect {\n  resume\n  select_card [Fixture Courier] count=1\n}\n',
            deck="FixtureDeck", allow_short=True)
        self.assertFalse(comp["ok"])
        self.assertEqual(comp["errors"][0]["code"], "text_resume_dynamic_only")
        tpl = {"schema": "ygo-flow/1", "id": "t", "deck": "FixtureDeck",
               "resume": {"mode": "nested", "skeleton": [], "after": [0]},
               "steps": [{"op": "end"}]}
        txt = json.dumps(tpl)
        out = flow_compile.compile_flow_text(txt, deck="FixtureDeck", validate=False)
        self.assertFalse(out["ok"])
        self.assertEqual(out["errors"][0]["code"], "resume_dynamic_only")
        with self.assertRaises(flow_engine.FlowError) as cm:
            flow_engine.validate_flow(dict(tpl))
        self.assertIn("resume_dynamic_only", str(cm.exception))
        with self.assertRaises(flow_text.FlowTextError) as cm2:
            flow_text.prepare_doc_from_source(txt)
        self.assertEqual(cm2.exception.code, "resume_dynamic_only")
        pure = ('activate "Fixture Scout"\neffect {\n  select_card [Fixture Courier] count=1\n}\nend\n')
        prepared = flow_text.prepare_doc_from_source(
            pure, resume=True, entry="select_card Courier", flow_id="tpl")
        inst = prepared["doc"]
        self.assertNotIn("resume", inst)
        # 2027-01-01 end sugar in the flattened suffix.
        self.assertEqual([s["op"] for s in inst["steps"]], ["select_card", "phase", "end"])
        self.assertEqual((prepared["resume_entry"] or {}).get("mode"), "dynamic")
        legacy = {"schema": "ygo-flow/1", "id": "legacy", "deck": "FixtureDeck",
                  "text_form": "bare", "steps": [{"op": "end"}],
                  "resume": {"mode": "nested",
                             "skeleton": [{"op": "activate", "card": "Fixture Scout"}],
                             "after": [1, 0]}}
        rendered = flow_text.flow_to_text(legacy)
        self.assertIn("resume", rendered)
        with self.assertRaises(flow_text.FlowTextError) as cm3:
            flow_text.parse_flow_text(rendered)
        self.assertEqual(cm3.exception.code, "text_resume_dynamic_only")

    def test_chain_step_answers_effect_yn_for_its_own_card(self):
        offers = [{"id": "yes", "kind": "yes", "label": "yes"},
                  {"id": "no", "kind": "no", "label": "no"}]
        obs = {"turn": 1, "phase": "Main1", "turn_player": "you", "chain": []}

        def state(auto=None):
            return flow_engine.new_state({
                "schema": "ygo-flow/1", "id": "t", "deck": "FixtureDeck",
                "auto": auto or {},
                "steps": [{"op": "chain", "card_id": fx.CHIMERA,
                           "follow": [{"op": "select_card", "card_id": fx.SCOUT}]}]})

        st = state()
        r = flow_engine.try_execute(st, "select_effect_yn",
                                    {"card": {"id": fx.CHIMERA, "name": "Fixture Chimera"}},
                                    offers, obs)
        self.assertEqual((r.get("kind"), r.get("choice")), ("step", ["yes"]))
        self.assertEqual(st["steps_executed"], 1)
        st_auto = state({"select_effect_yn": {"yes": False}})
        r_auto = flow_engine.try_execute(st_auto, "select_effect_yn",
                                         {"card": {"id": fx.CHIMERA, "name": "Fixture Chimera"}},
                                         offers, obs)
        self.assertEqual((r_auto.get("kind"), r_auto.get("choice")), ("step", ["yes"]))
        st_other = state()
        r_other = flow_engine.try_execute(st_other, "select_effect_yn",
                                          {"card": {"id": 99999999, "name": "other"}},
                                          offers, obs)
        # 2027-01-02 plan-driven yn: an active flow that does not declare this
        # optional trigger answers "no" (plan_effect_no), not the mechanic yes
        # of a free decision window.
        self.assertEqual(r_other.get("kind"), "auto")
        self.assertEqual(r_other.get("auto"), "plan_effect_no")
        self.assertEqual(st_other["steps_executed"], 0)
        st_yesno = state()
        r_yesno = flow_engine.try_execute(st_yesno, "select_yesno", {"desc": 1}, offers, obs)
        self.assertEqual(r_yesno.get("kind"), "auto")
        self.assertEqual(r_yesno.get("auto"), "mechanic_yes")

    def test_line_precision_survives_macro_expansion_and_compact_issue(self):
        doc = self._parse(MACRO_BASIC)
        res = flow_macro.expand_static(doc, card_db=self.cdb, text=MACRO_BASIC)
        err = {"path": "steps[0].follow[0]", "code": "step_no_legal_mapping",
               "message": "x"}
        ann = flow_locate.annotate_errors([err], MACRO_BASIC, doc=res["doc"])
        self.assertEqual(ann[0]["line"], 3)
        self.assertEqual(ann[0]["column"], 3)
        self.assertIn("spsummon", ann[0]["snippet"])
        issue = core_dryrun.public_issue({"code": "x", "message": "m", "line": 7,
                                          "column": 3, "snippet": "bad line",
                                          "reason": "why", "step": 2,
                                          "path": "steps[2]"})
        self.assertEqual((issue["line"], issue["column"], issue["snippet"],
                          issue["reason"], issue["step"], issue["path"]),
                         (7, 3, "bad line", "why", 2, "steps[2]"))

    def test_macro_cache_roundtrip_and_library_meta_cache(self):
        doc = flow_text.parse_flow_text(MACRO_BASIC, card_db=self.cdb)
        res = flow_macro.expand_static(doc, card_db=self.cdb, text=MACRO_BASIC)
        root = os.path.join(self.tmp.name, "work")
        os.makedirs(root)
        with open(os.path.join(root, "draft.flow"), "w", encoding="utf-8") as fh:
            fh.write(MACRO_BASIC)
        flow_work.write_macro_cache(root, "draft.flow", MACRO_BASIC, res["doc"],
                                    res["macro_expansion"], line_map=res["line_map"])
        loaded = flow_work.load_doc(root, "draft.flow")[0]
        self.assertEqual([s["op"] for s in loaded["steps"][0]["follow"]],
                         ["select_card", "place", "effect_yes"])
        self.assertTrue(flow_work.work_file_has_macros(root, "draft.flow")[0])
        self.assertIsNone(flow_work.macro_evidence(root, "draft.flow", MACRO_BASIC))
        rev_root = os.path.join(self.tmp.name, "rev")
        bad = {"schema": "ygo-flow/1", "id": "m1", "deck": "FixtureDeck",
               "steps": [{"op": "end"}],
               "meta": {"intent": "x", "kind": "bogus", "requires": "r"}}
        with self.assertRaises(flow_library.FlowLibraryError) as cm:
            flow_library.save_flow(rev_root, "FixtureDeck", bad, validate=False, card_db=self.cdb)
        self.assertIn("flow_invalid_meta", str(cm.exception))
        good = {"schema": "ygo-flow/1", "id": "m2", "deck": "FixtureDeck",
                "steps": [{"op": "end"}],
                "meta": {"intent": "x", "kind": "line", "requires": "r",
                         "cards": [fx.SCOUT, fx.COURIER]}}
        flow_library.save_flow(rev_root, "FixtureDeck", good, validate=False, card_db=self.cdb)
        with open(os.path.join(rev_root, "decks", "FixtureDeck", "flows", "index.json"),
                  encoding="utf-8") as fh:
            index = json.load(fh)
        entry = index["flows"][0]
        self.assertEqual(entry["meta_kind"], "line")
        self.assertEqual(entry["meta_cards"], [fx.SCOUT, fx.COURIER])
        self.assertEqual(entry["meta_schema"], "ygo-flow-meta/1")


if __name__ == "__main__":
    unittest.main()
