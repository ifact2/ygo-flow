# SPDX-License-Identifier: MIT
"""Synthetic golden-runner tests plus clean-room, spec and non-wiring checks."""
import ast
import copy
import unittest
from pathlib import Path

from ygo_flow import hal

REPO_ROOT = Path(__file__).resolve().parents[1]
SUITE_PATH = REPO_ROOT / "tests" / "hal_fixtures" / "synthetic_golden.json"
SPEC_PATH = REPO_ROOT / "docs" / "contract" / "ygo-hal-1.md"
HAL_DIR = REPO_ROOT / "ygo_flow" / "hal"


def chain_raw_offer(offer_id="chain:0"):
    return {
        "id": offer_id, "kind": "chain",
        "label": "chain 1: Example Card A [atk 2500, def 2000, seq 0] desc=160000002 [forced] effect text approx: synthetic",
        "card": {"known": True, "id": 10000001, "name": "Example Card A", "seq": 0,
                 "controller": "you", "position": "", "location": 4,
                 "types": ["monster"], "atk": 2500, "def": 2000, "level": 8},
        "card_id": 10000001, "desc": 160000002,
        "facts": {"forced": True, "position": "face_up_attack", "ordinal": 2},
    }


def card_raw_offer(offer_id, card_id, name, seq, location):
    return {
        "id": offer_id, "kind": "card",
        "label": "candidate " + offer_id + " = " + name,
        "card": {"known": True, "id": card_id, "name": name, "seq": seq,
                 "controller": "you", "position": "", "location": location},
        "card_id": card_id,
    }


FLUORO_PROMPTS = {
    "syn-b-001": [
        {"message": "YGOProMsgSelectChain", "params": {"any_forced": True},
         "offers": [chain_raw_offer()]},
        {"message": "YGOProMsgSelectCard", "params": {"min": 1, "max": 1},
         "offers": [card_raw_offer("c0", 10000002, "Example Card B", 1, 2)]},
    ],
    "syn-b-002": [
        {"message": "YGOProMsgSelectSum", "params": {"sum_required": True},
         "offers": [card_raw_offer("c0", 10000003, "Example Card C", 0, 64),
                     card_raw_offer("c1", 10000004, "Example Card D", 1, 64)]},
    ],
}

ALT_PROMPTS = {
    "syn-b-001": [
        {"message": "AltMsgPickChain", "params": {"any_forced": True},
         "offers": [chain_raw_offer()]},
        {"message": "AltMsgPickCard", "params": {"min": 1, "max": 1},
         "offers": [card_raw_offer("c0", 10000002, "Example Card B", 1, 2)]},
    ],
    "syn-b-002": [
        {"message": "AltUnselectPick", "params": {},
         "offers": [card_raw_offer("c0", 10000003, "Example Card C", 0, 64)]},
        {"message": "AltUnselectSum", "params": {"sum_required": True},
         "offers": [card_raw_offer("c1", 10000004, "Example Card D", 1, 64)]},
    ],
}

CHOICES = {
    "syn-b-001": [["chain:0"], ["c0"]],
    "syn-b-002": [["c0", "c1"]],
}

TIER_A_RESULTS = {
    "syn-a-001": {"verdict": "ok", "raw_messages_hex": ["0102ff", "0a0b0c", "c0ffee"],
                  "queries_hex": ["deadbeef", "00000001"]},
    "syn-a-002": {"verdict": "ok", "raw_messages_hex": ["01"], "queries_hex": []},
}


def alt_table():
    def combine(parts):
        offers = []
        for part in parts:
            offers.extend(part.get("offers") or [])
        return {"params": {"sum_required": True}, "offers": offers}
    rule = hal.SequenceRule(
        "unselect_pick_then_sum", ("AltUnselectPick", "AltUnselectSum"), "select_sum",
        when=lambda parts: bool(parts[-1]["params"].get("sum_required")),
        combine=combine,
    )
    return hal.PromptDialectTable(
        family="synthetic-alt", version="1",
        mapping={"AltMsgPickChain": "select_chain", "AltMsgPickCard": "select_card"},
        sequences=(rule,),
        location_zones={2: "hand", 4: "monster", 64: "extra"},
    )


def normalize_result(table, raw_prompts, choices, verdict="ok", errors=None,
                     resolution=None):
    normalizer = hal.PromptNormalizer(table)
    decisions = []
    for raw in raw_prompts:
        views = normalizer.feed(raw)
        for view in views:
            if not view.get("ok"):
                raise AssertionError("normalization failed: %r" % (view,))
            index = len(decisions)
            choice = choices[index] if index < len(choices) else []
            decisions.append({"prompt": view.get("prompt"),
                              "params": view.get("params"),
                              "offers": view.get("offers"),
                              "choice": list(choice)})
    leftover = normalizer.flush()
    if leftover:
        raise AssertionError("unfinished sequence: %r" % (leftover,))
    if len(decisions) != len(choices):
        raise AssertionError("expected %d canonical decisions, normalized %d"
                             % (len(choices), len(decisions)))
    result = {"verdict": verdict, "errors": list(errors or []), "decisions": decisions}
    if resolution is not None:
        result["resolution"] = resolution
    return result


def tier_b_backend(table, prompts, choices):
    def run_case(case):
        resolution = {"status": "completed", "actions": 1} if case["id"] == "syn-b-001" else None
        return normalize_result(table, copy.deepcopy(prompts[case["id"]]),
                                choices[case["id"]], resolution=resolution)
    return run_case


def tier_a_backend(case):
    return copy.deepcopy(TIER_A_RESULTS[case["id"]])



class HalGoldenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.suite = hal.load_suite(SUITE_PATH)
        cls.reference_table = hal.reference_ocgcore_fluoro_table()
        cls.alt_table = alt_table()

    def test_fixture_is_synthetic_and_valid(self):
        verdict = hal.validate_suite(self.suite)
        self.assertTrue(verdict["ok"], verdict)
        self.assertEqual(self.suite["suite_id"], "ygo-hal-synthetic-reference")
        ids = [c["id"] for c in self.suite["cases"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(all(c.get("provenance", "synthetic") == "synthetic"
                            for c in self.suite["cases"]))
        self.assertEqual({c["tier"] for c in self.suite["cases"]}, {"A", "B"})
        self.assertEqual(len(self.suite["cases"]), 4)

    def test_tier_b_reference_backend_passes(self):
        runner = tier_b_backend(self.reference_table, FLUORO_PROMPTS, CHOICES)
        summary = hal.run_golden_suite(self.suite, runner, tier="B")
        self.assertTrue(summary["ok"], summary)
        self.assertEqual(summary["passed"], 2)
        self.assertEqual(summary["failed"], 0)
        self.assertEqual([r["status"] for r in summary["results"]], ["passed", "passed"])

    def test_tier_b_two_dialects_normalize_identically(self):
        reference = tier_b_backend(self.reference_table, FLUORO_PROMPTS, CHOICES)
        alternate = tier_b_backend(self.alt_table, ALT_PROMPTS, CHOICES)
        for case in self.suite["cases"]:
            if case["tier"] != "B":
                continue
            self.assertEqual(reference(case)["decisions"], alternate(case)["decisions"], case["id"])
        summary = hal.run_golden_suite(self.suite, alternate, tier="B")
        self.assertTrue(summary["ok"], summary)
        self.assertEqual(summary["passed"], 2)

    def test_tier_a_passes_and_known_failure_is_explicit(self):
        summary = hal.run_golden_suite(self.suite, tier_a_backend, tier="A")
        self.assertTrue(summary["ok"], summary)
        self.assertEqual(summary["passed"], 1)
        self.assertEqual(summary["failed"], 0)
        self.assertEqual(summary["known_failure"], 1)
        self.assertEqual(summary["unexpected_pass"], 0)
        status = {r["id"]: r["status"] for r in summary["results"]}
        self.assertEqual(status, {"syn-a-001": "passed", "syn-a-002": "known_failure"})
        known = [r for r in summary["results"] if r["id"] == "syn-a-002"][0]
        self.assertIn("reason", known["known_failure"])
        self.assertTrue(known["diffs"])

    def test_tier_a_detects_single_byte_difference(self):
        bad = copy.deepcopy(self.suite)
        for case in bad["cases"]:
            if case["id"] == "syn-a-001":
                case["expect"]["raw_messages_hex"][1] = "0a0b0d"
        summary = hal.run_golden_suite(bad, tier_a_backend, tier="A")
        self.assertFalse(summary["ok"])
        self.assertEqual(summary["failed"], 1)
        failed = [r for r in summary["results"] if r["status"] == "failed"][0]
        self.assertEqual(failed["id"], "syn-a-001")
        self.assertTrue(any("raw_messages_hex" in d for d in failed["diffs"]), failed["diffs"])

    def test_unexpected_pass_of_known_failure_is_flagged(self):
        suite = copy.deepcopy(self.suite)
        for case in suite["cases"]:
            if case["id"] == "syn-a-002":
                case["expect"]["raw_messages_hex"] = ["01"]
        summary = hal.run_golden_suite(suite, tier_a_backend, tier="A")
        self.assertTrue(summary["ok"])
        self.assertEqual(summary["unexpected_pass"], 1)
        status = {r["id"]: r["status"] for r in summary["results"]}
        self.assertEqual(status["syn-a-002"], "unexpected_pass")

    def test_golden_report_feeds_conformance_c0(self):
        reference = tier_b_backend(self.reference_table, FLUORO_PROMPTS, CHOICES)

        def runner(case):
            if case["tier"] == "A":
                return tier_a_backend(case)
            return reference(case)

        summary = hal.run_golden_suite(self.suite, runner)
        self.assertTrue(summary["ok"], summary)
        report = hal.golden_report(self.suite, summary)
        self.assertEqual(report["tier_b_synthetic"], {"passed": 2, "total": 2})
        self.assertEqual(report["tier_a_lineage"], {"passed": 1, "total": 1})
        self.assertFalse(report["byo_real_card_golden"])
        self.assertEqual(report["known_failures"], ["syn-a-002"])
        caps = hal.make_capabilities(
            backend_id="synthetic-backend", backend_version="0.1.0",
            message_set={"family": "ocgcore-fluoro", "version": "reference"},
            prompts=list(hal.CANONICAL_PROMPTS), ops=list(hal.CANONICAL_OPS),
            snapshot_modes=["live_heap"], effect_dialects=["ocgcore-fluoro"],
            features={"expanded_prompts": True}, limits={"max_decisions": 200},
        )
        self.assertTrue(hal.validate_capabilities(caps)["ok"])
        conf = hal.assess_conformance(caps, report)
        self.assertEqual(conf["level"], "C0")
        self.assertIn("c1_requires_interactive_profile", conf["reasons"])
        self.assertIn("c2_requires_byo_real_card_golden", conf["reasons"])

    def test_runner_exception_is_case_failure(self):
        def boom(case):
            raise RuntimeError("synthetic backend crash")
        summary = hal.run_golden_suite(self.suite, boom, tier="B")
        self.assertFalse(summary["ok"])
        self.assertEqual(summary["failed"], 2)
        self.assertTrue(any(d.startswith("runner_error")
                            for r in summary["results"] for d in r["diffs"]))

    def test_invalid_suite_is_rejected(self):
        bad = copy.deepcopy(self.suite)
        bad["cases"][0]["tier"] = "C"
        bad["cases"][1]["expect"].pop("decisions")
        verdict = hal.validate_suite(bad)
        self.assertFalse(verdict["ok"])
        codes = {e["code"] for e in verdict["errors"]}
        self.assertIn("golden_tier_invalid", codes)
        self.assertIn("golden_tier_b_expect_invalid", codes)
        with self.assertRaises(hal.GoldenError):
            hal.load_suite(bad)



class HalCleanRoomTests(unittest.TestCase):
    def test_public_spec_lists_the_frozen_contract(self):
        self.assertTrue(SPEC_PATH.is_file(), str(SPEC_PATH))
        text = SPEC_PATH.read_text(encoding="utf-8")
        for name in hal.CANONICAL_PROMPTS:
            self.assertIn("`" + name + "`", text, name)
        for schema in ("ygo-hal/1", "ygo-hal-offer/1", "ygo-hal-prompt/1",
                       "ygo-hal-capabilities/1", "ygo-hal-state/1",
                       "ygo-hal-golden/1", "ygo-card-effect-numbers/2"):
            self.assertIn(schema, text, schema)
        for token in ("live_heap", "clone", "replay_seed", "none",
                      "C0", "C1", "C2", "batch-dryrun", "interactive"):
            self.assertIn(token, text, token)

    def test_public_artifacts_have_no_private_or_upstream_leaks(self):
        texts = [SPEC_PATH.read_text(encoding="utf-8")]
        for path in sorted(HAL_DIR.glob("*.py")):
            texts.append(path.read_text(encoding="utf-8"))
        texts.append(SUITE_PATH.read_text(encoding="utf-8"))
        joined = "\n".join(texts)
        forbidden = (
            "Ygo" + "Player",
            "AG" + "PL",
            "agent/" + "app/",
            "agent/" + "tests/",
            "evidence" + "/",
            "cost_" + "cn" + "y",
            "led" + "ger",
            "192." + "168.",
            "/home/" + "ifact",
            "9181" + "0826",
        )
        for index, needle in enumerate(forbidden):
            self.assertNotIn(needle, joined, "forbidden token #%d" % index)
        self.assertIn("Example Card A", joined)

    def test_skeleton_is_not_wired_into_runtime(self):
        package_files = sorted((REPO_ROOT / "ygo_flow").glob("*.py"))
        for path in package_files:
            for line in path.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if stripped.startswith("import ") or stripped.startswith("from "):
                    self.assertNotIn("hal", stripped.split("#")[0],
                                     "%s imports the hal skeleton" % path.name)
        allowed_top = {"ast", "base64", "binascii", "copy", "dataclasses", "datetime",
                       "hashlib", "json", "typing"}
        allowed_siblings = {"capabilities", "dialects", "golden", "offers", "prompts",
                            "state", "vocabulary"}
        for path in sorted(HAL_DIR.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertIn(alias.name.split(".")[0], allowed_top,
                                      "%s imports %s" % (path.name, alias.name))
                elif isinstance(node, ast.ImportFrom):
                    if node.level == 0:
                        self.assertIn((node.module or "").split(".")[0], allowed_top,
                                      "%s imports %s" % (path.name, node.module))
                    else:
                        self.assertEqual(node.level, 1, path.name)
                        if node.module:
                            self.assertIn(node.module, allowed_siblings, path.name)


if __name__ == "__main__":
    unittest.main()
