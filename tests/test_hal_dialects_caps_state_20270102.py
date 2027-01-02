# SPDX-License-Identifier: MIT
"""Synthetic tests: effect dialects, capabilities/conformance, state handles."""
import base64
import copy
import hashlib
import unittest

from ygo_flow import hal


def v1_contract():
    return {"effect_numbers": {
        "schema": "ygo-card-effect-numbers/1",
        "numbers": {"2": {"desc": 160000002, "mode": "trigger_forced", "forced": True, "lua_effect": "e2"}},
        "conflicts": [], "unmapped": [],
    }}


def v2_contract():
    return {"effect_numbers": {
        "schema": "ygo-card-effect-numbers/2",
        "default_dialect": "ocgcore-fluoro",
        "dialects": {
            "ocgcore-fluoro": {"source": "set_description_offset", "numbers": {
                "2": {"engine_id": 160000002, "mode": "trigger_optional", "forced": False, "lua_effect": "e2"}}},
            "ocgcore-ignis": {"source": "ignis_effect_table", "numbers": {
                "2": {"engine_id": "ignis-evt-42", "mode": "trigger_optional"}}},
            "rust-port": {"source": "compiled_fn", "numbers": {
                "2": {"engine_id": "fn_effect_2", "mode": "activation"}}},
        },
        "numbers": {"2": {"desc": 160000002, "mode": "trigger_optional"}},
        "conflicts": [{"number": 3, "effects": ["e3a", "e3b"], "descs": [160000003, 160000004],
                       "reason": "multiple_effects_share_description_offset"}],
        "unmapped": [{"lua_effect": "e9", "desc_expr": "aux.Stringid(cid, 99)", "reason": "desc_unresolved"}],
    }}


class HalDialectTests(unittest.TestCase):
    def test_registry_is_maintainer_allocated(self):
        self.assertEqual(hal.registered_dialects(), ("ocgcore-fluoro", "ocgcore-ignis", "rust-port"))
        self.assertTrue(hal.dialects.is_registered("ocgcore-fluoro"))
        self.assertFalse(hal.dialects.is_registered("my-self-declared-dialect"))
        self.assertEqual(hal.dialects.dialect_info("rust-port")["family"], "rust")
        res = hal.resolve_effect(v2_contract(), 2, "my-self-declared-dialect")
        self.assertFalse(res["ok"])
        self.assertEqual(res["reason"], "effect_dialect_unknown")

    def test_resolve_v1_uses_default_dialect_only(self):
        res = hal.resolve_effect(v1_contract(), 2)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["engine_id"], 160000002)
        self.assertEqual(res["mode"], "trigger_forced")
        self.assertEqual(res["trigger"], True)
        self.assertEqual(res["forced"], True)
        self.assertEqual(res["lua_effect"], "e2")
        self.assertEqual(res["number"], 2)
        self.assertEqual(res["all_numbers"], [2])
        self.assertEqual(res["all_engine_ids"], [160000002])
        other = hal.resolve_effect(v1_contract(), 2, "ocgcore-ignis")
        self.assertFalse(other["ok"])
        self.assertEqual(other["reason"], "effect_dialect_missing")

    def test_resolve_v2_per_dialect(self):
        fluoro = hal.resolve_effect(v2_contract(), 2, "ocgcore-fluoro")
        self.assertTrue(fluoro["ok"])
        self.assertEqual(fluoro["engine_id"], 160000002)
        self.assertEqual(fluoro["trigger"], True)
        self.assertEqual(fluoro["all_engine_ids"], [160000002])
        ignis = hal.resolve_effect(v2_contract(), 2, "ocgcore-ignis")
        self.assertTrue(ignis["ok"])
        self.assertEqual(ignis["engine_id"], "ignis-evt-42")
        self.assertEqual(ignis["dialect"], "ocgcore-ignis")
        self.assertIsNone(ignis["forced"])
        rust = hal.resolve_effect(v2_contract(), 2, "rust-port")
        self.assertTrue(rust["ok"])
        self.assertEqual(rust["engine_id"], "fn_effect_2")
        self.assertEqual(rust["trigger"], False)
        self.assertEqual(rust["mode"], "activation")

    def test_resolve_v2_fail_closed(self):
        conflict = hal.resolve_effect(v2_contract(), 3, "ocgcore-fluoro")
        self.assertFalse(conflict["ok"])
        self.assertEqual(conflict["reason"], "effect_number_conflict")
        missing = hal.resolve_effect(v2_contract(), 9, "ocgcore-fluoro")
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["reason"], "effect_number_missing")
        invalid = hal.resolve_effect(v2_contract(), 0, "ocgcore-fluoro")
        self.assertFalse(invalid["ok"])
        self.assertEqual(invalid["reason"], "effect_selector_invalid")
        invalid = hal.resolve_effect(v2_contract(), True, "ocgcore-fluoro")
        self.assertEqual(invalid["reason"], "effect_selector_invalid")
        no_block = {"effect_numbers": {"schema": "ygo-card-effect-numbers/2",
                     "default_dialect": "ocgcore-fluoro",
                     "dialects": {"ocgcore-fluoro": {"numbers": {"2": {"engine_id": 1}}}},
                     "numbers": {"2": {"desc": 1}}}}
        missing_dialect = hal.resolve_effect(no_block, 2, "ocgcore-ignis")
        self.assertFalse(missing_dialect["ok"])
        self.assertEqual(missing_dialect["reason"], "effect_dialect_missing")
        self.assertTrue(hal.resolve_effect(no_block, 2, "ocgcore-fluoro")["ok"])
        no_contract = hal.resolve_effect(None, 2)
        self.assertEqual(no_contract["reason"], "effect_number_contract_missing")
        stale = hal.resolve_effect({"effect_numbers": {"schema": "some-future-schema"}}, 2)
        self.assertEqual(stale["reason"], "effect_number_contract_stale")
        unresolved = {"effect_numbers": {"schema": "ygo-card-effect-numbers/2",
                      "default_dialect": "ocgcore-fluoro",
                      "dialects": {"ocgcore-fluoro": {"numbers": {"2": {"mode": "ignition"}}}},
                      "numbers": {}}}
        res = hal.resolve_effect(unresolved, 2, "ocgcore-fluoro")
        self.assertFalse(res["ok"])
        self.assertEqual(res["reason"], "effect_desc_unresolved")

    def test_resolve_accepts_block_or_contract_doc(self):
        by_doc = hal.resolve_effect(v2_contract(), 2, "ocgcore-fluoro")
        by_block = hal.resolve_effect(v2_contract()["effect_numbers"], 2, "ocgcore-fluoro")
        self.assertEqual(by_doc, by_block)
        legacy = hal.resolve_effect(v1_contract()["effect_numbers"], 2)
        self.assertTrue(legacy["ok"])

    def test_v2_legacy_numbers_alias_for_default_dialect(self):
        en = {"schema": "ygo-card-effect-numbers/2", "default_dialect": "ocgcore-fluoro",
              "dialects": {}, "numbers": {"2": {"desc": 160000002, "mode": "trigger_forced"}}}
        res = hal.resolve_effect(en, 2, "ocgcore-fluoro")
        self.assertTrue(res["ok"])
        self.assertEqual(res["engine_id"], 160000002)
        other = hal.resolve_effect(en, 2, "rust-port")
        self.assertFalse(other["ok"])
        self.assertEqual(other["reason"], "effect_dialect_missing")

    def _flow(self):
        return {"schema": "ygo-flow/1", "id": "f", "deck": "SyntheticDeck", "steps": [
            {"op": "chain", "card": "Example Card A", "card_id": 10000001, "effect": 2,
             "follow": [{"op": "select_card", "card": "Example Card B"}]}]}

    def test_decorate_flow_only_changes_transport_copy(self):
        flow = self._flow()
        before = copy.deepcopy(flow)
        sha_before = hal.canonical_sha256(flow)
        decorated, report = hal.decorate_flow(flow, {10000001: v2_contract()}, dialect="ocgcore-fluoro")
        self.assertEqual(flow, before)
        self.assertEqual(hal.canonical_sha256(flow), sha_before)
        self.assertEqual(report["decorated"], 1)
        self.assertEqual(report["unresolved"], [])
        step = decorated["steps"][0]
        self.assertEqual(step["effect_engine_id"], 160000002)
        self.assertEqual(step["effect_dialect"], "ocgcore-fluoro")
        self.assertEqual(step["effect_trigger"], True)
        self.assertEqual(step["effect_engine_ids"], [160000002])
        self.assertEqual(step["effect_desc"], 160000002)
        self.assertEqual(step["effect_descs"], [160000002])
        self.assertNotEqual(hal.canonical_sha256(decorated), sha_before)
        self.assertNotIn("effect_engine_id", flow["steps"][0])
        self.assertNotIn("effect_engine_id", decorated["steps"][0]["follow"][0])
        ignis, report2 = hal.decorate_flow(flow, {10000001: v2_contract()}, dialect="ocgcore-ignis")
        step2 = ignis["steps"][0]
        self.assertEqual(step2["effect_engine_id"], "ignis-evt-42")
        self.assertEqual(step2["effect_dialect"], "ocgcore-ignis")
        self.assertNotIn("effect_desc", step2)
        self.assertNotIn("effect_descs", step2)
        self.assertEqual(report2["decorated"], 1)

    def test_decorate_flow_fails_closed(self):
        flow = self._flow()
        flow2 = copy.deepcopy(flow)
        flow2["steps"][0]["effect"] = 9
        bad, report2 = hal.decorate_flow(flow2, {10000001: v2_contract()}, dialect="ocgcore-fluoro")
        self.assertEqual(bad["steps"][0]["effect_unresolved"], "effect_number_missing")
        self.assertNotIn("effect_desc", bad["steps"][0])
        self.assertEqual(report2["unresolved"][0]["reason"], "effect_number_missing")
        self.assertEqual(report2["decorated"], 0)
        no_card = copy.deepcopy(flow)
        no_card["steps"][0].pop("card_id")
        bad2, report3 = hal.decorate_flow(no_card, {10000001: v2_contract()})
        self.assertEqual(bad2["steps"][0]["effect_unresolved"], "effect_number_card_unknown")
        old_only, report4 = hal.decorate_flow(flow, {10000001: v1_contract()}, dialect="ocgcore-ignis")
        self.assertEqual(old_only["steps"][0]["effect_unresolved"], "effect_dialect_missing")
        self.assertEqual(report4["decorated"], 0)
        self.assertNotIn("effect_engine_id", flow["steps"][0])



def base_caps(**overrides):
    kwargs = dict(
        backend_id="synthetic-backend", backend_version="0.1.0",
        message_set={"family": "ocgcore-fluoro", "version": "reference"},
        prompts=list(hal.CANONICAL_PROMPTS), ops=list(hal.CANONICAL_OPS),
        snapshot_modes=["live_heap"], effect_dialects=["ocgcore-fluoro"],
        features={"expanded_prompts": True, "assert": True},
        limits={"max_decisions": 200, "max_processes": 200, "request_timeout_s": 5},
    )
    kwargs.update(overrides)
    return hal.make_capabilities(**kwargs)


class HalCapabilitiesTests(unittest.TestCase):
    def test_valid_descriptor(self):
        caps = base_caps()
        verdict = hal.validate_capabilities(caps)
        self.assertTrue(verdict["ok"], verdict)
        self.assertEqual(caps["schema"], "ygo-hal-capabilities/1")
        self.assertEqual(caps["unsupported_prompt_policy"], "interrupt")

    def test_invalid_descriptor_reports_stable_codes(self):
        bad = base_caps(prompts=["select_magic"], snapshot_modes=["heap"],
                        effect_dialects=["my-dialect"], profiles=["streaming"],
                        hal_versions=["ygo-hal/0"], features={"x": "yes"},
                        limits={"max": -1}, unsupported_prompt_policy="skip")
        verdict = hal.validate_capabilities(bad)
        self.assertFalse(verdict["ok"])
        codes = {e["code"] for e in verdict["errors"]}
        expected = {
            "capabilities_prompt_unknown", "capabilities_snapshot_mode_unknown",
            "capabilities_effect_dialect_unregistered", "capabilities_profile_unknown",
            "capabilities_hal_version_unsupported", "capabilities_features_invalid",
            "capabilities_limits_invalid", "capabilities_unsupported_policy_invalid",
        }
        self.assertTrue(expected.issubset(codes), codes)

    def test_negotiate_core(self):
        request = {
            "hal_versions": ["ygo-hal/1"], "profile": "batch-dryrun",
            "snapshot_modes": ["live_heap"], "effect_dialect": "ocgcore-fluoro",
            "required_features": ["expanded_prompts"],
        }
        out = hal.negotiate(request, base_caps())
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["hal_version"], "ygo-hal/1")
        self.assertEqual(out["profile"], "batch-dryrun")
        self.assertEqual(out["snapshot_mode"], "live_heap")
        self.assertEqual(out["simulation_level"], "core")
        self.assertFalse(out["degraded"])
        self.assertEqual(out["errors"], [])
        self.assertEqual(out["warnings"], [])

    def test_negotiate_degrades_when_snapshot_mode_lacks_intersection(self):
        caps = base_caps(snapshot_modes=["clone"])
        out = hal.negotiate({"snapshot_modes": ["live_heap"]}, caps)
        self.assertTrue(out["ok"])
        self.assertTrue(out["degraded"])
        self.assertEqual(out["simulation_level"], "degraded")
        self.assertIsNone(out["snapshot_mode"])
        self.assertEqual(out["warnings"][0]["code"], "snapshot_mode_unavailable")

    def test_negotiate_static_when_none_usable(self):
        out = hal.negotiate({"snapshot_modes": ["live_heap"]}, base_caps(snapshot_modes=["none"]))
        self.assertTrue(out["ok"])
        self.assertTrue(out["degraded"])
        self.assertEqual(out["simulation_level"], "static")
        self.assertEqual(out["warnings"][0]["code"], "snapshot_mode_unavailable")
        out2 = hal.negotiate({"snapshot_modes": ["none"]}, base_caps(snapshot_modes=["live_heap", "none"]))
        self.assertTrue(out2["ok"])
        self.assertEqual(out2["snapshot_mode"], "none")
        self.assertEqual(out2["simulation_level"], "static")
        self.assertTrue(out2["degraded"])
        self.assertEqual(out2["warnings"][0]["code"], "snapshot_mode_none")

    def test_negotiate_fails_closed_on_hard_incompatibility(self):
        cases = [({"profile": "interactive"}, "profile_unsupported"),
                 ({"effect_dialect": "ocgcore-ignis"}, "effect_dialect_unsupported"),
                 ({"hal_versions": ["ygo-hal/2"]}, "hal_version_unsupported"),
                 ({"required_features": ["missing_feature"]}, "feature_unsupported")]
        for request, code in cases:
            out = hal.negotiate(request, base_caps())
            self.assertFalse(out["ok"], request)
            self.assertIn(code, [e["code"] for e in out["errors"]], request)
            self.assertIsNone(out["simulation_level"])

    def test_conformance_c0_from_tier_b_only(self):
        report = {"tier_b_synthetic": {"passed": 2, "total": 2}}
        out = hal.assess_conformance(base_caps(), report)
        self.assertEqual(out["level"], "C0")
        self.assertTrue(out["requirements"]["c0"])
        self.assertFalse(out["requirements"]["c1"])
        self.assertFalse(out["requirements"]["c2"])
        self.assertIn("c1_requires_interactive_profile", out["reasons"])
        self.assertIn("c1_requires_multiple_snapshot_modes", out["reasons"])
        self.assertIn("c2_requires_byo_real_card_golden", out["reasons"])

    def test_conformance_c1_and_c2(self):
        caps = base_caps(profiles=["batch-dryrun", "interactive"], snapshot_modes=["live_heap", "clone"])
        report = {"tier_b_synthetic": {"passed": 2, "total": 2}}
        self.assertEqual(hal.assess_conformance(caps, report)["level"], "C1")
        full = dict(report, tier_a_lineage={"passed": 3, "total": 3},
                    byo_real_card_golden=True, known_failures=[])
        self.assertEqual(hal.assess_conformance(caps, full)["level"], "C2")
        no_tier_a = dict(full, tier_a_lineage={"passed": 2, "total": 3})
        out = hal.assess_conformance(caps, no_tier_a)
        self.assertEqual(out["level"], "C1")
        self.assertIn("c2_requires_passing_tier_a_golden_for_lineage_backend", out["reasons"])
        no_byo = dict(full, byo_real_card_golden=False)
        out = hal.assess_conformance(caps, no_byo)
        self.assertEqual(out["level"], "C1")
        self.assertIn("c2_requires_byo_real_card_golden", out["reasons"])
        no_known = {k: v for k, v in full.items() if k != "known_failures"}
        out = hal.assess_conformance(caps, no_known)
        self.assertEqual(out["level"], "C1")
        self.assertIn("c2_requires_explicit_known_failures_list", out["reasons"])

    def test_conformance_non_lineage_backend_skips_tier_a(self):
        caps = base_caps(profiles=["batch-dryrun", "interactive"],
                         snapshot_modes=["live_heap", "clone"],
                         effect_dialects=["rust-port"],
                         message_set={"family": "rust-native", "version": "1"})
        report = {"tier_b_synthetic": {"passed": 2, "total": 2},
                  "byo_real_card_golden": True, "known_failures": []}
        out = hal.assess_conformance(caps, report)
        self.assertEqual(out["level"], "C2")
        self.assertFalse(out["requirements"]["tier_a_required_for_lineage_backend"])

    def test_conformance_rejects_missing_evidence(self):
        out = hal.assess_conformance(base_caps(), {"tier_b_synthetic": {"passed": 1, "total": 2}})
        self.assertIsNone(out["level"])
        self.assertIn("c0_requires_passing_tier_b_synthetic_golden", out["reasons"])
        out = hal.assess_conformance(base_caps(), {})
        self.assertIsNone(out["level"])
        out = hal.assess_conformance({"schema": "nope"}, {})
        self.assertIsNone(out["level"])
        self.assertIn("capabilities_invalid", out["reasons"])


def live_pins(**overrides):
    pins = {
        "engine_build": "wasm-build-synthetic-1", "snapshot_format": 1,
        "message_set": "ocgcore-fluoro@reference",
        "scripts": "synthetic-scripts-sha", "cdb": "synthetic-cdb-sha",
    }
    pins.update(overrides)
    return pins


def state_context():
    return {"view_player": 0, "phase": "Main1", "turn_player": 0, "turn": 3}


class HalStateTests(unittest.TestCase):
    def _live_handle(self, **overrides):
        kwargs = dict(
            backend_id="ocgcore-l2", snapshot_mode="live_heap",
            payload=b"\x01\x02\x03", pending=b"\x04\x05",
            context=state_context(), pins=live_pins(),
            taken_at="2027-01-02T00:00:00Z",
        )
        kwargs.update(overrides)
        return hal.make_state_handle(**kwargs)

    def test_live_heap_handle_roundtrip(self):
        handle = self._live_handle()
        self.assertEqual(handle["schema"], "ygo-hal-state/1")
        self.assertEqual(base64.b64decode(handle["payload_b64"]), b"\x01\x02\x03")
        self.assertEqual(base64.b64decode(handle["pending_b64"]), b"\x04\x05")
        self.assertEqual(handle["sha256"], hashlib.sha256(b"\x01\x02\x03").hexdigest())
        self.assertEqual(handle["bytes"], 3)
        self.assertEqual(handle["taken_at"], "2027-01-02T00:00:00Z")
        out = hal.verify_state_handle(handle, expected_pins=live_pins(), backend_id="ocgcore-l2")
        self.assertTrue(out["ok"], out)
        self.assertTrue(out["verified"])
        self.assertEqual(out["errors"], [])
        self.assertEqual(out["warnings"], [])

    def test_pin_mismatch_rejects_restore(self):
        handle = self._live_handle()
        out = hal.verify_state_handle(handle, expected_pins=live_pins(engine_build="other-build"))
        self.assertFalse(out["ok"])
        self.assertFalse(out["verified"])
        self.assertIn("state_pin_mismatch", [e["code"] for e in out["errors"]])
        out = hal.verify_state_handle(handle, expected_pins=live_pins(snapshot_format=2))
        self.assertIn("state_pin_mismatch", [e["code"] for e in out["errors"]])
        self.assertIn("pins.snapshot_format", [e["field"] for e in out["errors"]])
        out = hal.verify_state_handle(handle, backend_id="other-backend")
        self.assertFalse(out["ok"])
        self.assertIn("state_backend_mismatch", [e["code"] for e in out["errors"]])

    def test_tampered_payload_rejected(self):
        handle = self._live_handle()
        tampered = copy.deepcopy(handle)
        tampered["payload_b64"] = base64.b64encode(b"\x09\x09\x09").decode("ascii")
        out = hal.verify_state_handle(tampered)
        self.assertFalse(out["ok"])
        self.assertIn("state_sha_mismatch", [e["code"] for e in out["errors"]])
        missing = copy.deepcopy(handle)
        missing.pop("payload_b64")
        out = hal.verify_state_handle(missing)
        self.assertIn("state_payload_missing", [e["code"] for e in out["errors"]])

    def test_live_heap_pending_is_required(self):
        with self.assertRaises(hal.StateError) as ctx:
            self._live_handle(pending=None)
        self.assertEqual(ctx.exception.code, "state_pending_missing")
        handle = self._live_handle()
        handle.pop("pending_b64")
        out = hal.verify_state_handle(handle)
        self.assertFalse(out["ok"])
        self.assertIn("state_pending_missing", [e["code"] for e in out["errors"]])

    def test_make_requires_pins_context_and_snapshot_format(self):
        for key in ("engine_build", "snapshot_format", "message_set"):
            pins = live_pins()
            pins.pop(key)
            with self.assertRaises(hal.StateError) as ctx:
                self._live_handle(pins=pins)
            self.assertEqual(ctx.exception.code, "state_pin_missing")
        with self.assertRaises(hal.StateError) as ctx:
            self._live_handle(pins=live_pins(snapshot_format=2))
        self.assertEqual(ctx.exception.code, "state_pin_mismatch")
        with self.assertRaises(hal.StateError) as ctx:
            self._live_handle(context={})
        self.assertEqual(ctx.exception.code, "state_context_missing")

    def test_verify_requires_context_keys(self):
        handle = self._live_handle()
        handle["context"] = {"view_player": 0}
        out = hal.verify_state_handle(handle)
        self.assertFalse(out["ok"])
        self.assertIn("state_context_missing", [e["code"] for e in out["errors"]])

    def test_clone_mode_requires_engine_build_and_warns_on_recommended(self):
        pins = {"engine_build": "wasm-build-synthetic-1", "message_set": "ocgcore-fluoro@reference",
                "scripts": "s", "cdb": "c"}
        handle = hal.make_state_handle(backend_id="b", snapshot_mode="clone", payload=b"xyz",
                                       context=state_context(), pins=pins)
        self.assertNotIn("pending_b64", handle)
        out = hal.verify_state_handle(handle)
        self.assertTrue(out["ok"], out)
        self.assertTrue(out["verified"])
        self.assertEqual(out["warnings"], [])
        sparse = {"engine_build": "wasm-build-synthetic-1", "message_set": "ocgcore-fluoro@reference"}
        handle2 = hal.make_state_handle(backend_id="b", snapshot_mode="clone", payload=b"xyz",
                                        context=state_context(), pins=sparse)
        out = hal.verify_state_handle(handle2)
        self.assertTrue(out["ok"])
        self.assertTrue(out["verified"])
        self.assertEqual([w["code"] for w in out["warnings"]], ["state_pin_recommended_missing"] * 2)

    def test_replay_seed_pins_and_unverified_restore(self):
        pins = {"message_set": "ocgcore-fluoro@reference", "scripts": "s", "cdb": "c", "seed": "seed-42"}
        handle = hal.make_state_handle(backend_id="b", snapshot_mode="replay_seed", payload=b"log",
                                       context=state_context(), pins=pins)
        out = hal.verify_state_handle(handle, expected_pins=pins)
        self.assertTrue(out["ok"])
        self.assertTrue(out["verified"])
        incomplete = copy.deepcopy(handle)
        incomplete["pins"].pop("scripts")
        strict = hal.verify_state_handle(incomplete)
        self.assertFalse(strict["ok"])
        self.assertIn("state_pin_missing", [e["code"] for e in strict["errors"]])
        lenient = hal.verify_state_handle(incomplete, allow_unverified=True)
        self.assertTrue(lenient["ok"])
        self.assertFalse(lenient["verified"])
        self.assertIn("state_pin_unverified", [w["code"] for w in lenient["warnings"]])
        seed_mismatch = hal.verify_state_handle(handle, expected_pins=dict(pins, seed="seed-43"))
        self.assertFalse(seed_mismatch["ok"])
        self.assertIn("state_pin_mismatch", [e["code"] for e in seed_mismatch["errors"]])

    def test_none_mode_has_no_restorable_handle(self):
        with self.assertRaises(hal.StateError) as ctx:
            hal.make_state_handle(backend_id="b", snapshot_mode="none", payload=b"x",
                                  context=state_context(), pins={"message_set": "m"})
        self.assertEqual(ctx.exception.code, "state_mode_none_unsupported")
        out = hal.verify_state_handle({"schema": "ygo-hal-state/1", "snapshot_mode": "none"})
        self.assertFalse(out["ok"])
        self.assertEqual(out["errors"][0]["code"], "state_mode_none_unsupported")

    def test_schema_and_snapshot_format_validation(self):
        out = hal.verify_state_handle({"schema": "ygo-hal-state/9"})
        self.assertFalse(out["ok"])
        self.assertEqual(out["errors"][0]["code"], "state_schema_unsupported")
        handle = self._live_handle()
        handle["pins"]["snapshot_format"] = 2
        out = hal.verify_state_handle(handle)
        self.assertIn("state_pin_mismatch", [e["code"] for e in out["errors"]])
        out = hal.verify_state_handle("not-a-handle")
        self.assertFalse(out["ok"])
        self.assertEqual(out["errors"][0]["code"], "state_schema_unsupported")

    def test_legacy_snapshot_fields_roundtrip(self):
        payload = b"\xaa\xbb"
        pending = b"\xcc"
        handle = hal.state_from_snapshot_fields(
            snapshot_b64=base64.b64encode(payload).decode("ascii"),
            pending_b64=base64.b64encode(pending).decode("ascii"),
            duel_context=state_context(), pins=live_pins(),
            backend_id="ocgcore-l2", taken_at="t",
        )
        out = hal.verify_state_handle(handle, expected_pins=live_pins(), backend_id="ocgcore-l2")
        self.assertTrue(out["ok"], out)
        self.assertTrue(out["verified"])
        legacy = hal.legacy_fields_from_state(handle)
        self.assertEqual(base64.b64decode(legacy["snapshot_b64"]), payload)
        self.assertEqual(base64.b64decode(legacy["pending_message_b64"]), pending)
        self.assertEqual(legacy["duel_context"], state_context())
        clone = hal.make_state_handle(backend_id="b", snapshot_mode="clone", payload=b"x",
                                      context=state_context(),
                                      pins={"engine_build": "e", "message_set": "m"})
        with self.assertRaises(hal.StateError) as ctx:
            hal.legacy_fields_from_state(clone)
        self.assertEqual(ctx.exception.code, "state_mode_not_legacy")


if __name__ == "__main__":
    unittest.main()
