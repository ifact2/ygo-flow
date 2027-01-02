# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
# -*- coding: utf-8 -*-
"""Import smoke: the public package needs no cards.cdb and no contract directory."""
import os
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class ImportSmokeTests(unittest.TestCase):
    def test_import_ygo_flow_from_an_empty_directory(self):
        with tempfile.TemporaryDirectory() as td:
            env = dict(os.environ)
            env['PYTHONPATH'] = REPO + os.pathsep + env.get('PYTHONPATH', '')
            env.pop('YGO_CARD_CONTRACTS_DIR', None)
            env.pop('YGO_KNOWLEDGE_DIR', None)
            env.pop('YGO_PLAYBOOK_FILE', None)
            env['PYTHONDONTWRITEBYTECODE'] = '1'
            code = ('import ygo_flow, ygo_flow.flow_effect, ygo_flow.flow_subflow, '
                    'ygo_flow.flow_control, ygo_flow.card_contracts; '
                    'assert not os.path.exists(os.path.join(os.getcwd(), "card_contracts"))' if False else
                    'print("ok")')
            code = 'import os, ygo_flow, ygo_flow.flow_effect, ygo_flow.flow_subflow, ygo_flow.flow_control, ygo_flow.card_contracts; print("ok", os.path.exists(os.path.join(os.getcwd(), "card_contracts")))'
            p = subprocess.run([sys.executable, '-X', 'utf8', '-c', code], cwd=td,
                               env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn('ok False', p.stdout)

    def test_effect_resolution_without_contracts_is_an_error_not_an_import_failure(self):
        from ygo_flow import card_contracts, flow_effect
        old = card_contracts.DATA_DIR
        try:
            card_contracts.set_data_dir(os.path.join(tempfile.gettempdir(), 'ygo-flow-no-such-dir'))
            r = flow_effect.resolve(900002, 1)
            self.assertFalse(r['ok'])
            self.assertEqual(r['reason'], 'effect_number_contract_missing')
        finally:
            card_contracts.set_data_dir(old)


if __name__ == '__main__':
    unittest.main()