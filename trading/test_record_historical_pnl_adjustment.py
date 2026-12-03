#!/usr/bin/env python3
"""One-off historical PnL adjustment (audit F-33, approved by the operator 2026-12-03)."""

import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault('BINANCE_API_KEY', 'test')
os.environ.setdefault('BINANCE_API_SECRET', 'test')

import capital_ledger
import record_historical_pnl_adjustment as adj


def _observer(equity):
    def observe():
        return {'observed_equity': equity, 'baseline_unrealized_pnl': 0.0,
                'baseline_spot_unrealized_pnl': 0.0, 'baseline_futures_unrealized_pnl': 0.0,
                'errors': [], 'timestamp': '2026-12-03T23:00:00Z'}
    return observe


class HistoricalAdjustmentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ledger = os.path.join(self.tmp.name, 'capital_ledger.jsonl')
        capital_ledger.record_movement(
            capital_ledger.TYPE_INITIAL_CAPITAL, 51.30, source='bootstrap',
            reference_id='bootstrap', metadata={'baseline_unrealized_pnl': 0.0},
            timestamp='2026-07-20T21:47:14Z', ledger_file=self.ledger)

    def tearDown(self):
        self.tmp.cleanup()

    def _rows(self):
        with open(self.ledger, encoding='utf-8') as f:
            return [json.loads(line) for line in f]

    def test_plan_is_read_only(self):
        state = adj.plan(ledger_file=self.ledger, observer=_observer(31.70))
        self.assertEqual('UNEXPLAINED_DIFFERENCE', state['accounting_status'])
        self.assertAlmostEqual(-19.60, state['difference'])
        self.assertFalse(state['already_booked'])
        self.assertEqual(1, len(self._rows()))

    def test_apply_books_once_and_aligns(self):
        ok, _msg, after = adj.apply(-19.60, ledger_file=self.ledger, observer=_observer(31.70))
        self.assertTrue(ok)
        self.assertEqual('ALIGNED', after['accounting_status'])
        self.assertTrue(after['already_booked'])
        rows = self._rows()
        self.assertEqual(2, len(rows))
        self.assertEqual('realized_pnl', rows[1]['type'])
        self.assertAlmostEqual(-19.60, rows[1]['amount'])
        self.assertEqual(adj.REFERENCE_ID, rows[1]['reference_id'])
        self.assertTrue(rows[1]['metadata']['historical_backfill'])
        again, msg, _ = adj.apply(-19.60, ledger_file=self.ledger, observer=_observer(31.70))
        self.assertFalse(again)
        self.assertIn('ya registrado', msg)
        self.assertEqual(2, len(self._rows()))

    def test_amount_must_match_the_fresh_difference(self):
        ok, msg, _ = adj.apply(-5.0, ledger_file=self.ledger, observer=_observer(31.70))
        self.assertFalse(ok)
        self.assertIn('no coincide', msg)
        self.assertEqual(1, len(self._rows()))

    def test_incomplete_observation_writes_nothing(self):
        def broken():
            return {'errors': ['spot_price_missing']}
        ok, msg, _ = adj.apply(-19.60, ledger_file=self.ledger, observer=broken)
        self.assertFalse(ok)
        self.assertIn('incompleta', msg)
        self.assertEqual(1, len(self._rows()))

    def test_aligned_ledger_needs_no_adjustment(self):
        ok, msg, _ = adj.apply(0.0, ledger_file=self.ledger, observer=_observer(51.30))
        self.assertFalse(ok)
        self.assertIn('no hace falta', msg)

    def test_open_positions_block_the_apply(self):
        def with_position():
            obs = _observer(31.70)()
            obs['open_positions_at_bootstrap'] = [{'symbol': 'XUSDT', 'side': 'SHORT', 'unrealized_pnl': 0.0}]
            return obs
        ok, msg, _ = adj.apply(-19.60, ledger_file=self.ledger, observer=with_position)
        self.assertFalse(ok)
        self.assertIn('posiciones abiertas', msg)
        self.assertEqual(1, len(self._rows()))

    def test_test_process_never_writes_the_real_ledger(self):
        with patch.object(adj, 'plan', return_value={'open_positions': 0,
                'ledger_file': capital_ledger._PRODUCTION_LEDGER_FILE, 'already_booked': False,
                'observation_complete': True, 'accounting_status': 'UNEXPLAINED_DIFFERENCE',
                'difference': -1.0}), \
             patch.object(capital_ledger, 'record_movement') as write:
            ok, msg, _ = adj.apply(-1.0)
        self.assertFalse(ok)
        self.assertIn('proceso de test', msg)
        write.assert_not_called()


if __name__ == '__main__':
    unittest.main()
