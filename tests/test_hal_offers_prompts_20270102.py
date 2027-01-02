# SPDX-License-Identifier: MIT
"""Synthetic tests for the ygo-hal/1 skeleton: vocabulary, offers, prompts."""
import copy
import unittest

from ygo_flow import hal


def chain_offer(**overrides):
    offer = {
        "id": "chain:0",
        "kind": "chain",
        "label": "chain 1: Example Card A [atk 2500, def 2000, seq 0] desc=160000002 [forced] effect text approx: synthetic",
        "card": {"known": True, "id": 10000001, "name": "Example Card A", "seq": 0,
                 "controller": "you", "position": "", "location": 4,
                 "types": ["monster"], "atk": 2500, "def": 2000, "level": 8},
        "card_id": 10000001,
        "desc": 160000002,
        "facts": {"forced": True, "position": "face_up_attack", "ordinal": 2},
    }
    offer.update(overrides)
    return offer


def card_offer(offer_id, card_id, name, seq, location, **extra):
    offer = {
        "id": offer_id,
        "kind": "card",
        "label": "candidate " + offer_id + " = " + name,
        "card": {"known": True, "id": card_id, "name": name, "seq": seq,
                 "controller": "you", "position": "", "location": location},
        "card_id": card_id,
    }
    offer.update(extra)
    return offer


class HalVocabularyTests(unittest.TestCase):
    def test_prompt_vocabulary_frozen_21(self):
        self.assertEqual(len(hal.CANONICAL_PROMPTS), 21)
        self.assertEqual(len(set(hal.CANONICAL_PROMPTS)), 21)
        self.assertIn("select_sum", hal.CANONICAL_PROMPTS)
        self.assertIn("select_disfield", hal.CANONICAL_PROMPTS)
        self.assertEqual(hal.PROMPT_ALIASES, {"select_disfield": "select_place"})
        self.assertEqual(hal.canonical_prompt("select_disfield"), "select_place")
        self.assertEqual(hal.canonical_prompt("select_sum"), "select_sum")
        self.assertIsNone(hal.canonical_prompt("not_a_prompt"))

    def test_kinds_zones_positions_ops(self):
        self.assertEqual(len(hal.CANONICAL_KINDS), 23)
        self.assertEqual(len(hal.CANONICAL_ZONES), 10)
        self.assertEqual(hal.CANONICAL_POSITIONS, ("face_up_attack", "face_down_attack", "face_up_defense", "face_down_defense"))
        self.assertEqual(len(hal.CANONICAL_OPS), 24)

    def test_snapshot_modes_profiles_v1(self):
        self.assertEqual(hal.SNAPSHOT_MODES, ("live_heap", "clone", "replay_seed", "none"))
        self.assertEqual(hal.vocabulary.PROFILES, ("batch-dryrun", "interactive"))
        self.assertEqual(hal.vocabulary.UNSUPPORTED_PROMPT_POLICY, "interrupt")
        self.assertEqual(hal.HAL_VERSION, "ygo-hal/1")


class HalOfferTests(unittest.TestCase):
    def setUp(self):
        self.table = hal.reference_ocgcore_fluoro_table()
        self.zone_of = self.table.location_zones.get

    def test_normalize_chain_offer_is_flat_additive(self):
        raw = chain_offer()
        before = copy.deepcopy(raw)
        neg = hal.normalize_offer(raw, facts=raw["facts"], zone_of=self.zone_of)
        self.assertEqual(raw, before)
        self.assertEqual(neg["schema"], "ygo-hal-offer/1")
        self.assertEqual(neg["id"], "chain:0")
        self.assertEqual(neg["kind"], "chain")
        self.assertEqual(neg["card_id"], 10000001)
        self.assertEqual(neg["name"], "Example Card A")
        self.assertEqual(neg["effect"], {"engine_id": 160000002, "dialect": "ocgcore-fluoro", "ordinal": 2, "forced": True})
        self.assertEqual(neg["zone"], "monster")
        self.assertEqual(neg["sequence"], 0)
        self.assertEqual(neg["controller"], "you")
        self.assertEqual(neg["position"], "face_up_attack")
        self.assertEqual(neg["desc"], 160000002)
        self.assertEqual(neg["label"], raw["label"])
        self.assertEqual(neg["card"], raw["card"])
        self.assertEqual(hal.validate_offer(neg), [])
        self.assertEqual(hal.offer_name(neg), "Example Card A")
        self.assertEqual(hal.offer_card_id(neg), 10000001)
        self.assertEqual(hal.offer_atk(neg), 2500)
        self.assertEqual(hal.effect_forced(neg), True)
        self.assertEqual(hal.effect_ordinal(neg), 2)

    def test_label_is_never_parsed(self):
        raw = {
            "id": "chain:0", "kind": "chain",
            "label": "chain 1: Fake Name [atk 9999, def 0, seq 3] desc=160000002 [forced] effect text: direct attack possible",
            "desc": 160000002, "facts": {"forced": True},
        }
        neg = hal.normalize_offer(raw)
        self.assertEqual(neg["name"], "unknown")
        self.assertIsNone(neg["card_id"])
        self.assertEqual(hal.offer_name(neg), "unknown")
        self.assertEqual(hal.offer_atk(neg), 0)
        self.assertFalse(hal.direct_only_matches(neg))
        self.assertFalse(hal.desc_contains_matches(neg, "atk 9999"))
        self.assertFalse(hal.desc_contains_matches(neg, "Fake Name"))
        self.assertFalse(hal.desc_contains_matches(neg, "direct attack possible"))
        self.assertTrue(hal.desc_contains_matches(neg, "160000002"))
        self.assertEqual(neg["effect"]["engine_id"], 160000002)
        self.assertEqual(neg["label"], raw["label"])

    def test_attack_direct_attack_is_structured(self):
        card = {"known": True, "id": 10000005, "name": "Example Attacker", "seq": 0,
                "controller": "you", "position": "face_up_attack", "location": 4,
                "types": ["monster"], "atk": 1800, "def": 1200}
        label_only = {
            "id": "attack:0", "kind": "attack",
            "label": "attack Example Attacker [atk 1800, def 1200, seq 0] (direct attack possible)",
            "card": card, "card_id": 10000005, "facts": {"direct_attack": False},
        }
        neg = hal.normalize_offer(label_only)
        self.assertIs(neg["direct_attack"], False)
        self.assertFalse(hal.direct_only_matches(neg))
        self.assertEqual(hal.offer_atk(neg), 1800)
        direct = hal.normalize_offer({
            "id": "attack:1", "kind": "attack", "label": "attack Example Attacker",
            "card": card, "card_id": 10000005, "facts": {"direct_attack": True},
        })
        self.assertTrue(hal.direct_only_matches(direct))
        self.assertIs(direct["direct_attack"], True)
        self.assertEqual(hal.validate_offer(direct), [])

    def test_chain_offer_requires_structured_forced(self):
        raw = chain_offer(facts={"ordinal": 2})
        with self.assertRaises(hal.OfferValidationError) as ctx:
            hal.normalize_offer(raw)
        self.assertEqual(ctx.exception.code, "chain_offer_forced_missing")

    def test_effect_offer_requires_engine_id(self):
        raw = chain_offer(desc=None, facts={"forced": True})
        with self.assertRaises(hal.OfferValidationError) as ctx:
            hal.normalize_offer(raw)
        self.assertEqual(ctx.exception.code, "offer_effect_engine_id_missing")

    def test_unknown_kind_and_missing_id_rejected(self):
        with self.assertRaises(hal.OfferValidationError) as ctx:
            hal.normalize_offer({"id": "x", "kind": "mystery"})
        self.assertEqual(ctx.exception.code, "offer_kind_invalid")
        with self.assertRaises(hal.OfferValidationError) as ctx:
            hal.normalize_offer({"kind": "card"})
        self.assertEqual(ctx.exception.code, "offer_id_missing")

    def test_normalize_copies_card_and_does_not_alias(self):
        raw = chain_offer()
        neg = hal.normalize_offer(raw, facts=raw["facts"], zone_of=self.zone_of)
        neg["card"]["atk"] = 1
        self.assertEqual(raw["card"]["atk"], 2500)

    def test_validate_offer_reports_inconsistencies(self):
        raw = chain_offer()
        neg = hal.normalize_offer(raw, facts=raw["facts"], zone_of=self.zone_of)
        other = copy.deepcopy(neg)
        other["name"] = "Renamed Card"
        other["card"]["name"] = "Renamed Card"
        self.assertEqual(hal.validate_offer(other), [])
        bad_card = copy.deepcopy(neg)
        bad_card["card"]["name"] = "Different Card"
        codes = [e["code"] for e in hal.validate_offer(bad_card)]
        self.assertIn("offer_card_name_mismatch", codes)
        bad_zone = copy.deepcopy(neg)
        bad_zone["zone"] = "moon"
        codes = [e["code"] for e in hal.validate_offer(bad_zone)]
        self.assertIn("offer_zone_invalid", codes)
        bad_forced = copy.deepcopy(neg)
        bad_forced["effect"]["forced"] = "yes"
        codes = [e["code"] for e in hal.validate_offer(bad_forced)]
        self.assertIn("offer_effect_forced_invalid", codes)
        self.assertIn("chain_offer_forced_missing", codes)



class HalPromptTests(unittest.TestCase):
    def setUp(self):
        self.table = hal.reference_ocgcore_fluoro_table()
        self.normalizer = hal.PromptNormalizer(self.table)

    def test_reference_table_shape(self):
        self.assertEqual(self.table.family, "ocgcore-fluoro")
        self.assertEqual(len(self.table.mapping), 21)
        targets = {hal.canonical_prompt(v) for v in self.table.mapping.values()}
        self.assertTrue(all(t is not None for t in targets))
        self.assertEqual(len(targets), 20)
        self.assertIn("select_place", targets)
        self.assertEqual(self.table.location_zones[4], "monster")
        self.assertEqual(self.table.location_zones[12], "field")
        self.assertEqual(self.table.location_zones[512], "pendulum")

    def test_feed_select_chain_normalizes_offers(self):
        raw = {
            "message": "YGOProMsgSelectChain",
            "params": {"any_forced": True, "count": 1},
            "offers": [chain_offer()],
        }
        before = copy.deepcopy(raw)
        views = self.normalizer.feed(raw)
        self.assertEqual(len(views), 1)
        view = views[0]
        self.assertTrue(view["ok"])
        self.assertEqual(view["schema"], "ygo-hal-prompt/1")
        self.assertEqual(view["prompt"], "select_chain")
        self.assertEqual(view["params"], {"any_forced": True, "count": 1})
        self.assertEqual(view["source_messages"], ["YGOProMsgSelectChain"])
        self.assertEqual(view["message_set"], {"family": "ocgcore-fluoro", "version": "reference"})
        offer = view["offers"][0]
        self.assertEqual(offer["schema"], "ygo-hal-offer/1")
        self.assertEqual(offer["effect"]["engine_id"], 160000002)
        self.assertEqual(offer["zone"], "monster")
        self.assertEqual(offer["position"], "face_up_attack")
        self.assertEqual(offer["sequence"], 0)
        self.assertEqual(raw, before)
        self.assertEqual(self.normalizer.flush(), [])

    def test_feed_select_card_uses_zone_map_and_card_facts(self):
        raw = {
            "message": "YGOProMsgSelectCard",
            "params": {"min": 1, "max": 1, "cancelable": False},
            "offers": [card_offer("c0", 10000002, "Example Card B", 1, 2)],
        }
        views = self.normalizer.feed(raw)
        self.assertEqual(len(views), 1)
        self.assertEqual(views[0]["prompt"], "select_card")
        offer = views[0]["offers"][0]
        self.assertEqual(offer["zone"], "hand")
        self.assertEqual(offer["sequence"], 1)
        self.assertEqual(offer["controller"], "you")
        self.assertNotIn("position", offer)
        self.assertNotIn("effect", offer)
        self.assertEqual(hal.validate_offer(offer), [])

    def test_alias_surface_maps_to_select_place(self):
        table = hal.PromptDialectTable(
            family="synthetic-alias", version="1",
            mapping={"TestPlaceMsg": "select_disfield"},
            location_zones={4: "monster"},
        )
        views = hal.PromptNormalizer(table).feed(
            {"message": "TestPlaceMsg", "params": {"count": 1}, "offers": []})
        self.assertEqual(len(views), 1)
        self.assertEqual(views[0]["prompt"], "select_place")

    def test_unknown_message_fails_closed(self):
        views = self.normalizer.feed({"message": "UnknownMessage"})
        self.assertEqual(len(views), 1)
        self.assertFalse(views[0]["ok"])
        self.assertEqual(views[0]["code"], "unsupported_prompt")
        self.assertEqual(views[0]["prompt"], "unknown:UnknownMessage")
        self.assertEqual(views[0]["source_messages"], ["UnknownMessage"])
        self.assertEqual(self.normalizer.flush(), [])

    def test_mask_params_get_structured_lists(self):
        attrib = self.normalizer.feed(
            {"message": "YGOProMsgAnnounceAttrib", "params": {"available": 5}, "offers": []})[0]
        self.assertEqual(attrib["prompt"], "announce_attrib")
        self.assertEqual(attrib["params"]["available"], 5)
        self.assertEqual(attrib["params"]["attributes"], ["earth", "fire"])
        race = self.normalizer.feed(
            {"message": "YGOProMsgAnnounceRace", "params": {"available": 5}, "offers": []})[0]
        self.assertEqual(race["prompt"], "announce_race")
        self.assertEqual(race["params"]["races"], [0, 2])

    @staticmethod
    def _alt_table(when_ok=True):
        def combine(parts):
            offers = []
            for part in parts:
                offers.extend(part.get("offers") or [])
            return {"params": {"sum_required": True}, "offers": offers}
        rule = hal.SequenceRule(
            "pick_then_sum", ("AltPick", "AltSum"), "select_sum",
            when=lambda parts: bool(parts[-1]["params"].get("sum_required")),
            combine=combine,
        )
        return hal.PromptDialectTable(
            family="synthetic-alt", version="1",
            mapping={"AltCard": "select_card"},
            sequences=(rule,),
            location_zones={64: "extra"},
        )

    @staticmethod
    def _alt_prompts(sum_required=True):
        pick = {
            "message": "AltPick",
            "offers": [card_offer("c0", 10000003, "Example Card C", 0, 64)],
        }
        summary = {
            "message": "AltSum",
            "params": {"sum_required": sum_required},
            "offers": [card_offer("c1", 10000004, "Example Card D", 1, 64)],
        }
        return pick, summary

    def test_one_to_many_sequence_emits_one_canonical_view(self):
        normalizer = hal.PromptNormalizer(self._alt_table())
        pick, summary = self._alt_prompts(True)
        self.assertEqual(normalizer.feed(pick), [])
        views = normalizer.feed(summary)
        self.assertEqual(len(views), 1)
        view = views[0]
        self.assertTrue(view["ok"])
        self.assertEqual(view["prompt"], "select_sum")
        self.assertEqual(view["source_messages"], ["AltPick", "AltSum"])
        self.assertEqual([o["id"] for o in view["offers"]], ["c0", "c1"])
        self.assertEqual({o["zone"] for o in view["offers"]}, {"extra"})
        self.assertEqual([o["name"] for o in view["offers"]], ["Example Card C", "Example Card D"])
        self.assertEqual(normalizer.flush(), [])

    def test_sequence_requires_semantic_equivalence(self):
        normalizer = hal.PromptNormalizer(self._alt_table())
        pick, summary = self._alt_prompts(False)
        self.assertEqual(normalizer.feed(pick), [])
        views = normalizer.feed(summary)
        self.assertEqual(len(views), 1)
        self.assertFalse(views[0]["ok"])
        self.assertEqual(views[0]["code"], "unsupported_prompt")
        self.assertEqual(views[0]["prompt"], "unknown:AltSum")
        self.assertEqual(views[0]["source_messages"], ["AltPick", "AltSum"])
        self.assertEqual(normalizer.flush(), [])

    def test_incomplete_sequence_fails_closed_on_flush(self):
        normalizer = hal.PromptNormalizer(self._alt_table())
        pick, _ = self._alt_prompts(True)
        self.assertEqual(normalizer.feed(pick), [])
        flushed = normalizer.flush()
        self.assertEqual(len(flushed), 1)
        self.assertFalse(flushed[0]["ok"])
        self.assertEqual(flushed[0]["code"], "prompt_sequence_incomplete")
        self.assertEqual(flushed[0]["prompt"], "unknown:AltPick")
        self.assertEqual(flushed[0]["source_messages"], ["AltPick"])
        self.assertEqual(normalizer.flush(), [])

    def test_stalled_sequence_falls_back_to_standalone_mapping(self):
        table = hal.PromptDialectTable(
            family="synthetic-alt", version="1",
            mapping={"AltPick": "select_card"},
            sequences=(hal.SequenceRule("pick_then_sum", ("AltPick", "AltSum"), "select_sum"),),
        )
        normalizer = hal.PromptNormalizer(table)
        self.assertEqual(normalizer.feed({"message": "AltPick", "offers": []}), [])
        views = normalizer.feed({"message": "AltPick", "offers": []})
        self.assertEqual(len(views), 2)
        self.assertEqual([v["prompt"] for v in views], ["select_card", "select_card"])
        self.assertEqual(normalizer.flush(), [])

    def test_normalizer_does_not_mutate_raw_prompt(self):
        raw = {
            "message": "YGOProMsgSelectChain",
            "params": {"any_forced": True},
            "offers": [chain_offer()],
        }
        before = copy.deepcopy(raw)
        self.normalizer.feed(raw)
        self.assertEqual(raw, before)


if __name__ == "__main__":
    unittest.main()
