# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
# -*- coding: utf-8 -*-
"""effect=N (card-text ordinal) with a synthetic contract and synthetic cards.

The contract directory is a temporary BYO directory built in the test (no real
card contract/Lua/cdb data is shipped).  Covers contract resolution, compile
errors with 1-based lines, text round-trip, runtime offer filtering and the
plan-driven select_effect_yn "no" rule.
"""
import copy
import json
import os
import shutil
import tempfile
import unittest

from ygo_flow import card_contracts, core_dryrun, flow as flow_engine, flow_compile, flow_effect, flow_text
import fixture_db as fx

HDR = ('# ygo-flow-text/3.0\n'
       '# @intent: effect ordinal tests\n'
       '# @cards: Fixture Courier, Fixture Chimera\n'
       '# @kind: line\n'
       '# @requires: Main\n')
CARD = fx.COURIER
OTHER = fx.CHIMERA
DESCS = [CARD * 16 + 1, CARD * 16 + 2, CARD * 16 + 3]


def _contract(numbers=None, conflicts=None, unmapped=None):
    return {
        'schema': 'ygo-card-contract/1',
        'card': {'id': CARD, 'name': 'Fixture Courier'},
        'effect_numbers': {
            'schema': 'ygo-card-effect-numbers/1',
            'numbers': numbers if numbers is not None else {
                '1': {'desc': DESCS[0], 'mode': 'ignition', 'lua_effect': 'e1'},
                '2': {'desc': DESCS[1], 'mode': 'trigger_optional', 'lua_effect': 'e2'},
                '3': {'desc': DESCS[2], 'mode': 'quick_optional', 'lua_effect': 'e3'},
            },
            'conflicts': conflicts or [],
            'unmapped': unmapped or [],
        },
    }


class SyntheticContractBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix='ygo-flow-contract-')
        os.makedirs(os.path.join(cls.tmp, 'contracts'))
        with open(os.path.join(cls.tmp, 'index.json'), 'w', encoding='utf-8') as fh:
            json.dump({'schema': 'ygo-card-contract-index/1', 'cards': [
                {'id': CARD, 'name': 'Fixture Courier', 'contract': 'contracts/%d.json' % CARD}]}, fh)
        with open(os.path.join(cls.tmp, 'contracts', '%d.json' % CARD), 'w', encoding='utf-8') as fh:
            json.dump(_contract(), fh)
        cls.old_dir = card_contracts.DATA_DIR
        card_contracts.set_data_dir(cls.tmp)
        cls.db_path = os.path.join(cls.tmp, 'cards.cdb')
        fx.build_cards_cdb(cls.db_path)
        cls.db = flow_engine.CardDB(cls.db_path)

    @classmethod
    def tearDownClass(cls):
        card_contracts.set_data_dir(cls.old_dir)
        shutil.rmtree(cls.tmp, ignore_errors=True)


class ContractEffectNumbersTests(SyntheticContractBase):
    def test_resolve_returns_desc_mode_trigger_and_all_descs(self):
        r2 = flow_effect.resolve(CARD, 2)
        self.assertTrue(r2.get('ok'))
        self.assertEqual(r2.get('desc'), DESCS[1])
        self.assertEqual(r2.get('mode'), 'trigger_optional')
        self.assertTrue(r2.get('trigger'))
        r3 = flow_effect.resolve(CARD, 3)
        self.assertEqual(r3.get('desc'), DESCS[2])
        self.assertFalse(r3.get('trigger'))
        self.assertEqual(r3.get('all_descs'), DESCS)
        self.assertEqual(r3.get('all_numbers'), [1, 2, 3])

    def test_rejects_invalid_and_missing_ordinals(self):
        self.assertEqual(flow_effect.resolve(CARD, 0).get('reason'), 'effect_selector_invalid')
        self.assertEqual(flow_effect.resolve(CARD, 9).get('reason'), 'effect_number_missing')
        self.assertEqual(flow_effect.resolve(999999, 1).get('reason'),
                         'effect_number_contract_missing')
        self.assertEqual(flow_effect.resolve('x', 1).get('reason'), 'effect_number_card_unknown')

    def test_old_contract_without_effect_numbers_is_stale(self):
        ccl = card_contracts
        with tempfile.TemporaryDirectory() as td:
            os.makedirs(os.path.join(td, 'contracts'))
            with open(os.path.join(td, 'contracts', '123.json'), 'w', encoding='utf-8') as fh:
                json.dump({'card': {'id': 123, 'name': 'old'}, 'timings': []}, fh)
            oc = ccl._contracts.copy()
            od = ccl.DATA_DIR
            try:
                ccl.DATA_DIR = td
                ccl._contracts.clear()
                self.assertEqual(flow_effect.resolve(123, 1).get('reason'),
                                 'effect_number_contract_stale')
            finally:
                ccl.DATA_DIR = od
                ccl._contracts.clear()
                ccl._contracts.update(oc)

    def test_loader_reports_conflicts_unmapped_and_stale(self):
        with tempfile.TemporaryDirectory() as td:
            os.makedirs(os.path.join(td, 'contracts'))
            with open(os.path.join(td, 'contracts', '%d.json' % OTHER), 'w', encoding='utf-8') as fh:
                json.dump({'effect_numbers': {
                    'numbers': {'1': {'desc': 7, 'mode': 'ignition'}},
                    'conflicts': [{'number': 2, 'effects': ['e1', 'e2']}],
                    'unmapped': [{'lua_effect': 'e9', 'reason': 'dynamic'}]}}, fh)
            od = card_contracts.DATA_DIR
            try:
                card_contracts.set_data_dir(td)
                en = card_contracts.effect_numbers(OTHER)
                self.assertTrue(en['ok'])
                self.assertEqual(en['conflicts'][0]['number'], 2)
                self.assertEqual(en['unmapped'][0]['reason'], 'dynamic')
                self.assertEqual(flow_effect.resolve(OTHER, 2).get('reason'),
                                 'effect_number_conflict')
                self.assertEqual(flow_effect.resolve(OTHER, 3).get('reason'),
                                 'effect_number_missing')
                self.assertEqual(card_contracts.effect_numbers(999999)['reason'],
                                 'contract_missing')
                with open(os.path.join(td, 'contracts', '555.json'), 'w', encoding='utf-8') as fh:
                    json.dump({'card': {'id': 555}}, fh)
                self.assertEqual(card_contracts.effect_numbers(555)['reason'], 'contract_stale')
            finally:
                card_contracts.set_data_dir(od)


class EffectNumberCompileTests(SyntheticContractBase):
    def _compile(self, body, deck_ids=None):
        return flow_compile.compile_flow_text(
            HDR + body, deck='FixtureDeck', card_db=self.db,
            deck_ids=deck_ids if deck_ids is not None else set(fx.DECK_IDS),
            allow_short=False)

    def test_effect_2_chain_compiles_and_keeps_selector(self):
        body = ('phase Main1\nattack %d prefer=max_atk\n' % CARD
                + 'chain %d effect=2 {\n  effect { select_card %d count=1 }\n}\n' % (CARD, OTHER))
        r = self._compile(body)
        self.assertTrue(r.get('ok'), r.get('errors'))
        # the canonical step keeps the card-text ordinal selector (effect=2)
        doc = flow_text.parse_flow_text(HDR + body, flow_id='probe', card_db=self.db)
        chains = [s for s in doc['steps'] if isinstance(s, dict) and s.get('op') == 'chain']
        self.assertTrue(any(c.get('effect') == 2 for c in chains))

    def test_selector_errors_carry_1_based_line_and_code(self):
        cases = [
            ('effect=0', 'effect_selector_invalid'),
            ('effect=2 index=0', 'effect_selector_conflict'),
            ('effect=2 desc_contains="desc=%d"' % DESCS[2], 'effect_selector_conflict'),
            ('effect=4', 'effect_number_missing'),
        ]
        for sel, code in cases:
            body = ('phase Main1\nattack %d prefer=max_atk\n' % CARD
                    + 'chain %d %s {\n  effect { select_card %d count=1 }\n}\n' % (CARD, sel, OTHER))
            r = self._compile(body)
            self.assertFalse(r.get('ok'), sel)
            errs = r.get('errors') or []
            self.assertIn(code, [e.get('code') for e in errs], (sel, errs))
            e = [x for x in errs if x.get('code') == code][0]
            self.assertEqual(e.get('line'), 8, (sel, e))
            self.assertIn('chain %d' % CARD, str(e.get('snippet') or ''))

    def test_card_required_and_missing_contract_errors(self):
        body = ('phase Main1\nattack %d prefer=max_atk\n' % CARD
                + 'chain effect=2 {\n  effect { select_card %d count=1 }\n}\n' % OTHER)
        r = self._compile(body)
        self.assertFalse(r.get('ok'))
        self.assertIn('effect_selector_card_required', [e.get('code') for e in r.get('errors') or []])
        body = ('phase Main1\nattack %d prefer=max_atk\n' % CARD
                + 'chain %d effect=1 {\n  effect { select_card %d count=1 }\n}\n' % (fx.SCOUT, OTHER))
        r = self._compile(body)
        self.assertFalse(r.get('ok'))
        self.assertIn('effect_number_contract_missing', [e.get('code') for e in r.get('errors') or []])
        e = [x for x in r.get('errors') or [] if x.get('code') == 'effect_number_contract_missing'][0]
        self.assertEqual(e.get('line'), 8)

    def test_text_roundtrip_preserves_effect_selector(self):
        body = ('phase Main1\nattack %d prefer=max_atk\n' % CARD
                + 'chain %d effect=2 {\n  effect { select_card %d count=1 }\n}\n' % (CARD, OTHER))
        doc = flow_text.parse_flow_text(HDR + body, flow_id='roundtrip', card_db=self.db)
        text2 = flow_text.flow_to_text(doc)
        self.assertIn('effect=2', text2)
        doc2 = flow_text.parse_flow_text(text2, flow_id='roundtrip', card_db=self.db)
        chain = [s for s in doc2['steps'] if isinstance(s, dict) and s.get('op') == 'chain'][0]
        self.assertEqual(chain.get('effect'), 2)


YN = [{'id': 'yes', 'kind': 'yes', 'label': 'yes'},
      {'id': 'no', 'kind': 'no', 'label': 'no'}]
OBS = {'turn': 1, 'phase': 'Main1', 'turn_player': 'you', 'chain': []}
ZCARD = {'id': CARD, 'name': 'Fixture Courier'}


def _offers():
    return [
        {'id': 'chain:0', 'kind': 'chain', 'card_id': CARD, 'card': ZCARD,
         'desc': DESCS[1], 'label': 'chain Fixture Courier desc=%d' % DESCS[1]},
        {'id': 'chain:1', 'kind': 'chain', 'card_id': CARD, 'card': ZCARD,
         'desc': DESCS[2], 'label': 'chain Fixture Courier desc=%d' % DESCS[2]},
        {'id': 'no', 'kind': 'no', 'label': 'pass'},
    ]


def _doc(steps):
    return {'schema': 'ygo-flow/1', 'id': 't', 'deck': 'FixtureDeck', 'steps': steps}


def _chain(effect, body=None):
    return {'op': 'chain', 'card_id': CARD, 'effect': effect,
            'follow': body or [{'op': 'select_card', 'card_id': OTHER}]}


class EffectNumberRuntimeTests(SyntheticContractBase):
    def test_effect_3_selects_e3_offer_by_desc_even_when_e2_offered_first(self):
        st = flow_engine.new_state(_doc([_chain(3)]))
        r = flow_engine.try_execute(st, 'select_chain', {'any_forced': False}, _offers(), OBS)
        self.assertEqual((r.get('kind'), r.get('choice')), ('step', ['chain:1']))
        st2 = flow_engine.new_state(_doc([_chain(2)]))
        r2 = flow_engine.try_execute(st2, 'select_chain', {'any_forced': False}, _offers(), OBS)
        self.assertEqual((r2.get('kind'), r2.get('choice')), ('step', ['chain:0']))

    def test_effect_3_declines_e2_yn_without_consuming_then_selects_e3(self):
        st = flow_engine.new_state(_doc([_chain(3)]))
        r = flow_engine.try_execute(st, 'select_effect_yn', {'card': ZCARD, 'desc': 221}, YN, OBS)
        self.assertEqual((r.get('kind'), r.get('auto'), r.get('choice')),
                         ('auto', 'plan_effect_no', ['no']))
        self.assertEqual(st.get('steps_executed'), 0)
        r2 = flow_engine.try_execute(st, 'select_chain', {'any_forced': False}, _offers(), OBS)
        self.assertEqual(r2.get('choice'), ['chain:1'])

    def test_yn_desc_matching_own_effect_yes_and_other_effect_no(self):
        st = flow_engine.new_state(_doc([_chain(3)]))
        own = flow_engine.try_execute(st, 'select_effect_yn',
                                      {'card': ZCARD, 'desc': DESCS[2]}, YN, OBS)
        self.assertEqual((own.get('kind'), own.get('choice')), ('step', ['yes']))
        st2 = flow_engine.new_state(_doc([_chain(3)]))
        other = flow_engine.try_execute(st2, 'select_effect_yn',
                                        {'card': ZCARD, 'desc': DESCS[1]}, YN, OBS)
        self.assertEqual((other.get('kind'), other.get('auto'), other.get('choice')),
                         ('auto', 'plan_effect_no', ['no']))
        self.assertEqual(st2.get('steps_executed'), 0)

    def test_unresolved_effect_selector_fails_closed(self):
        st = flow_engine.new_state(_doc([_chain(9)]))
        r = flow_engine.try_execute(st, 'select_chain', {'any_forced': False}, _offers(), OBS)
        self.assertEqual((r.get('kind'), r.get('reason')), ('interrupt', 'step_no_legal_mapping'))
        st2 = flow_engine.new_state(_doc([_chain(9)]))
        r2 = flow_engine.try_execute(st2, 'select_effect_yn', {'card': ZCARD, 'desc': 221}, YN, OBS)
        self.assertEqual((r2.get('auto'), r2.get('choice')), ('plan_effect_no', ['no']))

    def test_active_flow_action_without_chain_answers_optional_trigger_no(self):
        st = flow_engine.new_state(_doc([{'op': 'attack', 'card_id': CARD}, {'op': 'end'}]))
        r = flow_engine.try_execute(st, 'select_effect_yn',
                                    {'card': {'id': OTHER, 'name': 'Fixture Chimera'}, 'desc': 221}, YN, OBS)
        self.assertEqual((r.get('kind'), r.get('auto'), r.get('choice')),
                         ('auto', 'plan_effect_no', ['no']))
        self.assertEqual(r.get('source'), 'flow')
        self.assertEqual(st.get('steps_executed'), 0)

    def test_exhausted_flow_with_open_action_answers_trigger_no(self):
        st = flow_engine.new_state(_doc([{'op': 'attack', 'card_id': CARD}]))
        st['stack'] = []
        st['open_actions'] = [{'op': 'attack', 'card_id': CARD}]
        r = flow_engine.try_execute(st, 'select_effect_yn', {'card': ZCARD, 'desc': 221}, YN, OBS)
        self.assertEqual((r.get('kind'), r.get('auto'), r.get('choice')),
                         ('auto', 'plan_effect_no', ['no']))
        st2 = flow_engine.new_state(_doc([{'op': 'attack', 'card_id': CARD}]))
        st2['stack'] = []
        r2 = flow_engine.try_execute(st2, 'select_effect_yn', {'card': ZCARD, 'desc': 221}, YN, OBS)
        self.assertEqual(r2.get('kind'), 'done')

    def test_select_yesno_and_no_flow_mechanic_defaults_unchanged(self):
        st = flow_engine.new_state(_doc([{'op': 'attack', 'card_id': CARD}, {'op': 'end'}]))
        r = flow_engine.try_execute(st, 'select_yesno', {'desc': 1}, YN, OBS)
        self.assertEqual((r.get('kind'), r.get('auto'), r.get('choice')),
                         ('auto', 'mechanic_yes', ['yes']))
        m = flow_engine.mechanic_auto('select_effect_yn', {}, YN, OBS)
        self.assertEqual((m.get('choice'), m.get('auto')), (['yes'], 'mechanic_yes'))

    def test_unique_offer_yn_is_forced_unique_not_plan_declined(self):
        st = flow_engine.new_state(_doc([{'op': 'attack', 'card_id': CARD}, {'op': 'end'}]))
        r = flow_engine.try_execute(st, 'select_effect_yn', {'card': ZCARD, 'desc': 221},
                                    [{'id': 'yes', 'kind': 'yes', 'label': 'yes'}], OBS)
        self.assertEqual((r.get('kind'), r.get('choice')), ('auto', ['yes']))
        self.assertNotEqual(r.get('auto'), 'plan_effect_no')

    def test_plan_declines_helper_requires_both_offers(self):
        self.assertTrue(flow_engine.plan_declines_effect_yn(YN))
        self.assertFalse(flow_engine.plan_declines_effect_yn([{'id': 'yes'}]))
        self.assertFalse(flow_engine.plan_declines_effect_yn([]))

    def test_explicit_effect_yes_step_wins_over_plan_decline(self):
        st = flow_engine.new_state(_doc([{'op': 'effect_yes'}, {'op': 'end'}]))
        r = flow_engine.try_execute(st, 'select_effect_yn', {'card': ZCARD, 'desc': 221}, YN, OBS)
        self.assertEqual((r.get('kind'), r.get('choice')), ('step', ['yes']))
        self.assertEqual(st.get('steps_executed'), 1)

    def test_decorate_flow_adds_transport_fields_only_on_copy(self):
        flow = _doc([_chain(3)])
        cp = copy.deepcopy(flow)
        n = flow_effect.decorate_flow(cp)
        self.assertEqual(n, 1)
        step = cp['steps'][0]
        self.assertEqual(step.get('effect_desc'), DESCS[2])
        self.assertFalse(step.get('effect_trigger'))
        self.assertEqual(step.get('effect_descs'), DESCS)
        self.assertNotIn('effect_desc', flow['steps'][0])
        bad = _doc([{'op': 'chain', 'card_id': 999999, 'effect': 1}])
        flow_effect.decorate_flow(bad)
        self.assertEqual(bad['steps'][0].get('effect_unresolved'),
                         'effect_number_contract_missing')

    def test_card_id_for_name_uses_contract_index_exactly(self):
        self.assertEqual(flow_effect.card_id_for_name('Fixture Courier'), CARD)
        self.assertIsNone(flow_effect.card_id_for_name('Fixture'))
        self.assertIsNone(flow_effect.card_id_for_name(''))

    def test_ingress_import_without_data_dir_does_not_raise(self):
        self.assertTrue(callable(core_dryrun.dryrun_flow))


if __name__ == '__main__':
    unittest.main()