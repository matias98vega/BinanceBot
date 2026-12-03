#!/usr/bin/env python3
"""Net trade PnL (audit F-34) and ledger booking of closes (audit F-33)."""

import json
import os
import sys
import tempfile
import unittest
import unittest.mock
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault('BINANCE_API_KEY', 'test')
os.environ.setdefault('BINANCE_API_SECRET', 'test')

import capital_ledger
import config
import trade_pnl


class NetPnlTests(unittest.TestCase):
    def test_long_closed_at_entry_loses_both_fees(self):
        pnl = trade_pnl.long_net_pnl({'entry_price': 100.0}, 100.0, 1.0)
        self.assertAlmostEqual(-(100.0 + 100.0) * config.SPOT_FEE_RATE, pnl)
        self.assertLess(pnl, 0)

    def test_long_with_entry_cost_charges_the_unsold_remainder(self):
        # Bought 1.0 for 100 USDT; fee and rounding leave 0.99 managed.
        pos = {'entry_price': 100.0, 'entry_cost_usdt': 100.0, 'entry_managed_qty': 0.99}
        basis, included = trade_pnl.long_cost_basis(pos)
        self.assertTrue(included)
        self.assertAlmostEqual(100.0 / 0.99, basis)
        pnl = trade_pnl.long_net_pnl(pos, 101.0, 0.99)
        # Proceeds minus the whole entry cost minus the exit fee only.
        self.assertAlmostEqual(101.0 * 0.99 - 100.0 - 101.0 * 0.99 * config.SPOT_FEE_RATE, pnl)

    def test_partial_uses_the_same_cost_per_unit(self):
        pos = {'entry_price': 100.0, 'entry_cost_usdt': 100.0, 'entry_managed_qty': 1.0, 'quantity': 0.5}
        half = trade_pnl.long_net_pnl(pos, 110.0, 0.5)
        self.assertAlmostEqual((110.0 - 100.0) * 0.5 - 110.0 * 0.5 * config.SPOT_FEE_RATE, half)

    def test_invalid_entry_cost_falls_back_to_entry_price(self):
        basis, included = trade_pnl.long_cost_basis({'entry_price': 50.0, 'entry_cost_usdt': 0, 'entry_managed_qty': 1})
        self.assertEqual((50.0, False), (basis, included))

    def test_short_pays_fees_on_both_notionals(self):
        pnl = trade_pnl.short_net_pnl(100.0, 90.0, 2.0)
        self.assertAlmostEqual(20.0 - (100.0 + 90.0) * 2.0 * config.FUTURES_FEE_RATE, pnl)
        self.assertLess(trade_pnl.short_net_pnl(100.0, 100.0, 1.0), 0)

    def test_old_multiplicative_formula_is_gone(self):
        root = os.path.dirname(__file__)
        for name in ('longs.py', 'shorts.py', 'sl_guardian.py', 'futures_close.py',
                     'preventive_spot_close.py', 'preventive_futures_close.py',
                     os.path.join('orchestration', 'position_lifecycle.py')):
            with open(os.path.join(root, name), encoding='utf-8') as f:
                self.assertNotIn('FEE_RATE * 2)', f.read(), name)


class LedgerTradeCloseTests(unittest.TestCase):
    def test_close_is_booked_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'capital_ledger.jsonl')
            first = capital_ledger.register_trade_close('long_X_1', -0.25, 'XUSDT', 'LONG',
                                                        '2026-12-04T00:00:00Z', ledger_file=path)
            again = capital_ledger.register_trade_close('long_X_1', -0.25, 'XUSDT', 'LONG',
                                                        '2026-12-04T00:05:00Z', ledger_file=path)
            with open(path, encoding='utf-8') as f:
                rows = [json.loads(line) for line in f]
        self.assertEqual(1, len(rows))
        self.assertEqual('realized_pnl', rows[0]['type'])
        self.assertEqual(-0.25, rows[0]['amount'])
        self.assertEqual('trade-close:long_X_1', rows[0]['reference_id'])
        self.assertEqual(first['event_id'], again['event_id'])

    def test_partial_and_final_close_are_separate_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'capital_ledger.jsonl')
            capital_ledger.register_trade_close('long_X_1:partial', 0.4, ledger_file=path)
            capital_ledger.register_trade_close('long_X_1', -0.1, ledger_file=path)
            totals = capital_ledger.get_totals_by_type(ledger_file=path)
        self.assertAlmostEqual(0.3, totals['realized_pnl'])

    def test_test_process_never_writes_the_real_ledger(self):
        with patch.object(capital_ledger, '_append') as append:
            result = capital_ledger.register_trade_close(
                'long_X_1', 1.0, ledger_file=capital_ledger._PRODUCTION_LEDGER_FILE)
        self.assertIsNone(result)
        append.assert_not_called()

    def test_missing_pnl_is_not_booked(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'capital_ledger.jsonl')
            self.assertIsNone(capital_ledger.register_trade_close('t', None, ledger_file=path))
            self.assertFalse(os.path.exists(path))

    def test_analytics_close_books_the_ledger(self):
        import analytics
        with tempfile.TemporaryDirectory() as tmp:
            logger = analytics.AnalyticsLogger(path=os.path.join(tmp, 'analytics.jsonl'))
            with patch.object(logger, '_record_history_close'), \
                 patch('decision_timeline.record_event'), \
                 patch.object(capital_ledger, 'register_trade_close') as book:
                logger.log_trade_close('short_Y_1', 9.0, 'TP', 1.5, entry_price=10.0,
                                       symbol='YUSDT', side='SHORT')
        book.assert_called_once()
        self.assertEqual(('short_Y_1', 1.5), book.call_args.args[:2])

    def _close(self, **kwargs):
        import analytics
        with tempfile.TemporaryDirectory() as tmp:
            logger = analytics.AnalyticsLogger(path=os.path.join(tmp, 'analytics.jsonl'))
            with patch.object(logger, '_record_history_close'), \
                 patch('decision_timeline.record_event'), \
                 patch.object(capital_ledger, 'register_trade_close') as book:
                logger.log_trade_close('short_Y_1', 9.0, 'TP', 1.5, entry_price=10.0,
                                       symbol='YUSDT', side='SHORT', **kwargs)
        return book

    def test_dry_run_close_is_not_booked(self):
        self._close(dry_run=True).assert_not_called()

    def test_global_dry_run_is_not_booked(self):
        with patch.object(config, 'DRY_RUN', True):
            self._close().assert_not_called()

    def test_safe_log_close_flags_dry_run_positions(self):
        from orchestration import persistence_pipeline
        analytics_mock = unittest.mock.Mock()
        persistence_pipeline.safe_log_close({'id': 's1', 'symbol': 'Y', 'direction': 'short', 'dry_run': True},
                                            9.0, 'TP', 1.0, analytics_mock)
        self.assertTrue(analytics_mock.log_trade_close.call_args.kwargs['dry_run'])


if __name__ == '__main__':
    unittest.main()
