# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
"""Pure unit tests for ygo_flow.flow (validator, interpreter, executor).

These tests use only the synthetic fixture database built by fixture_db.py.
They exercise the public surface of the package without a deck engine, an LLM
or a network connection.  Run from the repository root:

    python -m unittest discover -s tests -v
"""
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
from ygo_flow import flow as flow_engine


def idle_offers(include_summon=True):
    out = []
    if include_summon:
        out.append({"id": "summon:0", "kind": "summon",
                    "card": {"id": fx.SCOUT, "name": "Fixture Scout",
                             "types": ["monster", "effect"], "atk": 0},
                    "label": "Normal Summon Fixture Scout"})
    out.append({"id": "battle", "kind": "battle", "label": "Enter Battle Phase"})
    out.append({"id": "end", "kind": "end", "label": "End the turn"})
    return out


def battle_offers(attacks=1):
    out = [{"id": "attack:%d" % i, "kind": "attack",
            "card": {"id": fx.SCOUT, "name": "Fixture Scout", "atk": 1500},
            "label": "Attack Fixture Scout [atk 1500]"}
           for i in range(attacks)]
    out.append({"id": "end", "kind": "end", "label": "End the Battle Phase"})
    return out


class FlowTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dbpath = fx.build_cards_cdb(os.path.join(self.tmp.name, "fixture.cdb"))
        self.cdb = flow_engine.CardDB(self.dbpath)
        self.ids = set(fx.DECK_IDS)

    def flow_doc(self, steps=None, **extra):
        d = {"schema": "ygo-flow/1", "id": "test-flow", "deck": "FixtureDeck",
             "when": {"turn_player": "you", "phase_in": ["Main1"]},
             "steps": steps if steps is not None else [{"op": "summon", "card_id": fx.SCOUT}]}
        d.update(extra)
        return d


class FlowValidationTests(FlowTestBase):
    def test_valid_flow_passes(self):
        good = self.flow_doc(steps=[
            {"op": "summon", "card_id": fx.SCOUT},
            {"op": "spsummon", "card_id": fx.CHIMERA},
            {"op": "battle"},
            {"op": "repeat", "times": 2, "steps": [
                {"op": "attack", "card": "any", "optional": True}]},
            {"op": "activate", "card_id": fx.SCOUT, "optional": True}])
        flow_engine.validate_flow(good, deck="FixtureDeck", card_db=self.cdb,
                                  deck_ids=self.ids)

    def test_static_checks_reject_bad_cards(self):
        bad_unknown = self.flow_doc(steps=[{"op": "summon", "card_id": 999999}])
        with self.assertRaises(flow_engine.FlowError) as cm:
            flow_engine.validate_flow(bad_unknown, card_db=self.cdb, deck_ids=self.ids)
        self.assertIn("cards.cdb", str(cm.exception))

        bad_deck = self.flow_doc(steps=[{"op": "activate", "card_id": fx.SPELL}])
        with self.assertRaises(flow_engine.FlowError) as cm:
            flow_engine.validate_flow(bad_deck, card_db=self.cdb, deck_ids=self.ids)
        self.assertIn("not in the current deck", str(cm.exception))

        bad_monster = self.flow_doc(steps=[{"op": "set_monster", "card_id": fx.SPELL}])
        with self.assertRaises(flow_engine.FlowError):
            flow_engine.validate_flow(bad_monster, card_db=self.cdb, deck_ids=self.ids)

        not_normal = self.flow_doc(steps=[{"op": "summon", "card_id": fx.CHIMERA}])
        with self.assertRaises(flow_engine.FlowError) as cm:
            flow_engine.validate_flow(not_normal, card_db=self.cdb, deck_ids=self.ids)
        self.assertIn("normal summonable", str(cm.exception))

        mismatch = self.flow_doc(steps=[{"op": "summon", "card_id": fx.SCOUT,
                                       "card": "Fixture Chimera"}])
        with self.assertRaises(flow_engine.FlowError):
            flow_engine.validate_flow(mismatch, card_db=self.cdb, deck_ids=self.ids)

    def test_static_checks_reject_bad_shape(self):
        for bad in (
                self.flow_doc(steps=[{"op": "fly"}]),
                self.flow_doc(steps=[{"op": "while", "when": {"turn_player": "you"},
                                      "steps": [{"op": "battle"}]}]),
                self.flow_doc(steps=[{"op": "battle"}], when={"bogus": 1}),
                self.flow_doc(steps=[{"op": "summon", "card_id": fx.SCOUT,
                                      "bogus": True}]),
                self.flow_doc(steps=[{"op": "battle"}], auto={"select_option": {}})):
            with self.assertRaises(flow_engine.FlowError):
                flow_engine.validate_flow(bad, card_db=self.cdb, deck_ids=self.ids)

    def test_example_flows_validate_structurally(self):
        from ygo_flow import flow_compile, flow_text
        root = os.path.join(os.path.dirname(HERE), "examples", "flows")
        names = sorted(n for n in os.listdir(root) if n.endswith(".flow"))
        self.assertEqual(len(names), 6)
        self.assertIn("06-subflow-try.flow", names)
        for name in names:
            with open(os.path.join(root, name), "r", encoding="utf-8") as f:
                text = f.read()
            doc = flow_text.parse_flow_text(text)
            res = flow_compile.compile_flow_text(
                text, deck="ExampleDeck",
                opponent_response=name.startswith("03-"))
            self.assertTrue(res.get("ok"), (name, res.get("errors")))
            self.assertIsNotNone(flow_engine.peek(flow_engine.new_state(doc),
                                                  fx.make_obs()))


class FlowInterpreterTests(FlowTestBase):
    def test_if_while_repeat(self):
        d = self.flow_doc(steps=[
            {"op": "if", "when": {"you_lp_gte": 4000},
             "then": [{"op": "battle"}],
             "else": [{"op": "summon", "card_id": fx.SCOUT}]},
            {"op": "repeat", "times": 2,
             "steps": [{"op": "attack", "card": "any"}]},
            {"op": "while", "when": {"you_lp_gte": 5000}, "max_iters": 2,
             "steps": [{"op": "mp2"}]}])
        s = flow_engine.new_state(d)
        obs = fx.make_obs()
        self.assertEqual(flow_engine.peek(s, obs)["op"], "battle")
        flow_engine.advance(s)
        self.assertEqual(flow_engine.peek(s, obs)["op"], "attack")
        flow_engine.advance(s)
        self.assertEqual(flow_engine.peek(s, obs)["op"], "attack")
        flow_engine.advance(s)
        self.assertEqual(flow_engine.peek(s, obs)["op"], "mp2")
        flow_engine.advance(s)
        self.assertEqual(flow_engine.peek(s, obs)["op"], "mp2")
        flow_engine.advance(s)
        self.assertIsNone(flow_engine.peek(s, obs))
        low = copy.deepcopy(obs)
        low["you"]["lp"] = 3000
        self.assertEqual(flow_engine.peek(flow_engine.new_state(d), low)["op"], "summon")
        self.assertEqual(flow_engine.peek(flow_engine.new_state(d), obs)["op"], "battle")

    def test_optional_no_longer_skips_a_step_without_mapping(self):
        # 2026-12-31 hard rule: a flow is a committed plan; optional is kept
        # only for compatibility and never skips.  A step that cannot map
        # interrupts -> replan.
        d = self.flow_doc(steps=[
            {"op": "summon", "card_id": fx.COURIER, "optional": True},
            {"op": "battle"}])
        s = flow_engine.new_state(d)
        r = flow_engine.try_execute(s, "select_idle", {"can_battle_phase": True},
                                    idle_offers(include_summon=False), fx.make_obs())
        self.assertEqual(r["kind"], "interrupt")
        self.assertEqual(r["reason"], "step_no_legal_mapping")

    def test_missing_mandatory_mapping_interrupts(self):
        d = self.flow_doc(steps=[{"op": "summon", "card_id": fx.SCOUT}])
        s = flow_engine.new_state(d)
        r = flow_engine.try_execute(s, "select_idle", {"can_battle_phase": True},
                                    idle_offers(include_summon=False), fx.make_obs())
        self.assertEqual(r["kind"], "interrupt")
        self.assertEqual(r["reason"], "step_no_legal_mapping")

    def test_condition_on_hand_count_is_tri_state(self):
        d = self.flow_doc(steps=[
            {"op": "if", "when": {"you_hand_count_gte": 1},
             "then": [{"op": "battle"}],
             "else": [{"op": "end"}]}])
        self.assertEqual(flow_engine.peek(flow_engine.new_state(d),
                                          fx.make_obs())["op"], "battle")
        obs = fx.make_obs()
        del obs["you"]["hand"]
        # unknown -> check_when is False (safe side) and else is taken
        self.assertEqual(flow_engine.peek(flow_engine.new_state(d), obs)["op"], "end")


class FlowExecutionTests(FlowTestBase):
    def test_try_execute_maps_a_whole_segment(self):
        doc = self.flow_doc(steps=[
            {"op": "summon", "card_id": fx.SCOUT},
            {"op": "battle"},
            {"op": "repeat", "times": 2, "steps": [
                {"op": "attack", "card": "any", "optional": True}]},
            {"op": "end_battle"}])
        s = flow_engine.new_state(doc)
        obs = fx.make_obs()
        r = flow_engine.try_execute(s, "select_idle", {"can_battle_phase": True},
                                    idle_offers(), obs)
        self.assertEqual((r["kind"], r["choice"]), ("step", ["summon:0"]))
        r = flow_engine.try_execute(s, "select_idle", {"can_battle_phase": True},
                                    [o for o in idle_offers() if o["id"] != "summon:0"], obs)
        self.assertEqual((r["kind"], r["choice"]), ("step", ["battle"]))
        for _ in range(2):
            rb = flow_engine.try_execute(s, "select_battle", {}, battle_offers(), obs)
            self.assertEqual((rb["kind"], rb["choice"]), ("step", ["attack:0"]))
        rb = flow_engine.try_execute(s, "select_battle", {},
                                     [{"id": "end", "kind": "end", "label": "end"}], obs)
        self.assertEqual((rb["kind"], rb["choice"]), ("step", ["end"]))
        self.assertEqual(s["steps_executed"], 5)
        done = flow_engine.try_execute(s, "select_idle", {}, [{"id": "end", "kind": "end"}], obs)
        self.assertEqual(done["kind"], "done")

    def test_execute_step_answer_prompts(self):
        obs = fx.make_obs()
        self.assertEqual(
            flow_engine.execute_step({"op": "effect_no"}, "select_effect_yn", {},
                                     [{"id": "yes"}, {"id": "no"}], obs)["choice"], ["no"])
        self.assertEqual(
            flow_engine.execute_step({"op": "option", "index": 1}, "select_option", {},
                                     [{"id": "opt:0", "kind": "option"},
                                      {"id": "opt:1", "kind": "option"}], obs)["choice"], ["opt:1"])
        self.assertEqual(
            flow_engine.execute_step({"op": "position", "position": "face_up_defense"},
                                     "select_position", {},
                                     [{"id": "pos:2", "kind": "position",
                                       "label": "face_up_defense"}], obs)["choice"], ["pos:2"])

    def test_attack_prefers_highest_atk(self):
        offers = [{"id": "attack:0", "kind": "attack", "card": {"id": 1, "atk": 700}},
                  {"id": "attack:1", "kind": "attack", "card": {"id": 2, "atk": 1900}}]
        r = flow_engine.execute_step({"op": "attack", "card": "any"}, "select_battle", {},
                                     offers, fx.make_obs())
        self.assertEqual(r["choice"], ["attack:1"])


class FlowAutoTests(FlowTestBase):
    def test_auto_select_card_follows_names_priority(self):
        offers = [{"id": "c0", "kind": "card", "name": "Fixture Courier"},
                  {"id": "c1", "kind": "card", "name": "Fixture Scout"}]
        auto = {"select_card": {"count": "min", "names": ["Fixture Scout"]}}
        r = flow_engine.execute_auto(auto, "select_card", {"min": 1, "max": 1},
                                     offers, fx.make_obs())
        self.assertEqual(r["choice"], ["c1"])
        self.assertEqual(r["auto"], "select_card")

    def test_auto_option_and_effect_yes(self):
        auto = {"select_option": {"index": 0}, "select_effect_yn": {"yes": True}}
        r = flow_engine.execute_auto(auto, "select_option", {},
                                     [{"id": "opt:0", "kind": "option"},
                                      {"id": "opt:1", "kind": "option"}], fx.make_obs())
        self.assertEqual(r["choice"], ["opt:0"])
        r = flow_engine.execute_auto(auto, "select_effect_yn", {},
                                     [{"id": "yes"}, {"id": "no"}], fx.make_obs())
        self.assertEqual(r["choice"], ["yes"])
        self.assertIsNone(flow_engine.execute_auto({}, "select_option", {}, [], fx.make_obs()))


if __name__ == "__main__":
    unittest.main()
