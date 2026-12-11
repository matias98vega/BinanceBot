#!/usr/bin/env python3
"""Reconciliation of closed trades with exchange fills (audits F-33/F-34)."""

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault('BINANCE_API_KEY', 'test')
os.environ.setdefault('BINANCE_API_SECRET', 'test')

import capital_ledger
import fee_reconciliation as fr

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
OPEN = NOW - timedelta(hours=3)
CLOSE = NOW - timedelta(hours=1)


def _iso(dt):
    return dt.isoformat().replace('+00:00', 'Z')


def _ms(dt):
    return int(dt.timestamp() * 1000)


class _Client:
    def __init__(self, spot=None, futures=None, fail=False):
        self.spot, self.futures, self.fail = spot or [], futures or [], fail
        self.spot_calls = []

    def spot_ticker_prices(self):
        return [{'symbol': 'BNBUSDT', 'price': '600'}]

    def my_trades(self, params):
        if self.fail:
            raise TimeoutError()
        self.spot_calls.append(params)
        return [f for f in self.spot if params['startTime'] <= f['time'] <= params['endTime']]

    def futures_signed(self, method, path, params):
        assert method == 'GET' and path == '/fapi/v1/userTrades'
        return [f for f in self.futures if params['startTime'] <= f['time'] <= params['endTime']]


class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.tmp.name
        self.trades = os.path.join(d, 'trades.jsonl')
        self.ledger = os.path.join(d, 'capital_ledger.jsonl')
        self.status = os.path.join(d, 'fee_reconciliation.jsonl')

    def tearDown(self):
        self.tmp.cleanup()

    def _trade(self, trade_id, side, symbol, qty, opened, closed, estimate, partial=None):
        rows = [{'event_type': 'TRADE_OPEN', 'trade_id': trade_id, 'symbol': symbol, 'side': side,
                 'opened_at': _iso(opened), 'quantity': qty}]
        if partial:
            rows.append({'event_type': 'TRADE_CLOSE', 'trade_id': f'{trade_id}:partial', 'symbol': symbol,
                         'side': side, 'opened_at': _iso(opened), 'closed_at': _iso(partial[0])})
            capital_ledger.register_trade_close(f'{trade_id}:partial', partial[1], ledger_file=self.ledger)
        if closed:
            rows.append({'event_type': 'TRADE_CLOSE', 'trade_id': trade_id, 'symbol': symbol, 'side': side,
                         'opened_at': _iso(opened), 'closed_at': _iso(closed)})
            capital_ledger.register_trade_close(trade_id, estimate, ledger_file=self.ledger)
        with open(self.trades, 'a', encoding='utf-8') as f:
            for row in rows:
                f.write(json.dumps(row) + '\n')

    def _run(self, client, **kw):
        return fr.run(client, trades_file=self.trades, ledger_file=self.ledger,
                      status_file=self.status, now=NOW, **kw)

    def _ledger_refs(self):
        return {r.get('reference_id'): r for r in capital_ledger.read_history(self.ledger)}

    def _long_fills(self):
        t0 = OPEN - timedelta(seconds=5)
        return [
            # buy 1.0 SOL for 100, fee 0.001 SOL
            {'time': _ms(t0), 'isBuyer': True, 'qty': '1.0', 'quoteQty': '100', 'price': '100',
             'commission': '0.001', 'commissionAsset': 'SOL'},
            # sell 0.99 at 110, fee 0.10 USDT
            {'time': _ms(CLOSE - timedelta(seconds=30)), 'isBuyer': False, 'qty': '0.99', 'quoteQty': '108.9',
             'price': '110', 'commission': '0.1089', 'commissionAsset': 'USDT'},
        ]

    def test_long_books_exchange_minus_estimate_once(self):
        self._trade('long_SOL_1', 'LONG', 'SOLUSDT', 0.99, OPEN, CLOSE, 8.6)
        records = self._run(_Client(spot=self._long_fills()))
        self.assertEqual(1, len(records))
        rec = records[0]
        self.assertEqual('RECONCILED', rec['status'])
        self.assertAlmostEqual(108.9 - 100 - 0.1089, rec['exchange_pnl'])
        self.assertAlmostEqual(rec['exchange_pnl'] - 8.6, rec['delta'])
        self.assertAlmostEqual(0.009, rec['unsold_qty'])
        self.assertAlmostEqual(rec['delta'], self._ledger_refs()['fee-reconcile:long_SOL_1']['amount'])
        # Second run: nothing pending, nothing booked again.
        self.assertEqual([], self._run(_Client(spot=self._long_fills())))
        self.assertEqual(1, sum(1 for r in capital_ledger.read_history(self.ledger)
                                if r.get('reference_id') == 'fee-reconcile:long_SOL_1'))

    def test_long_window_is_split_in_24h_queries(self):
        opened = NOW - timedelta(days=2, hours=3)
        self._trade('long_SOL_1', 'LONG', 'SOLUSDT', 0.99, opened, CLOSE, 8.6)
        fills = self._long_fills()
        fills[0]['time'] = _ms(opened - timedelta(seconds=5))
        client = _Client(spot=fills)
        rec = self._run(client)[0]
        self.assertEqual('RECONCILED', rec['status'])
        for call in client.spot_calls:
            self.assertLessEqual(call['endTime'] - call['startTime'], 24 * 3600 * 1000)

    def test_short_uses_realized_pnl_and_bnb_commission(self):
        self._trade('short_X_1', 'SHORT', 'XUSDT', 2.0, OPEN, CLOSE, 0.9, partial=(CLOSE - timedelta(minutes=30), 0.5))
        fills = [
            {'time': _ms(OPEN - timedelta(seconds=3)), 'side': 'SELL', 'qty': '2', 'realizedPnl': '0',
             'commission': '0.01', 'commissionAsset': 'USDT'},
            {'time': _ms(CLOSE - timedelta(minutes=31)), 'side': 'BUY', 'qty': '1', 'realizedPnl': '0.6',
             'commission': '0.00001', 'commissionAsset': 'BNB'},
            {'time': _ms(CLOSE - timedelta(seconds=10)), 'side': 'BUY', 'qty': '1', 'realizedPnl': '1.0',
             'commission': '0.01', 'commissionAsset': 'USDT'},
        ]
        rec = self._run(_Client(futures=fills))[0]
        self.assertEqual('RECONCILED', rec['status'])
        self.assertAlmostEqual(1.4, rec['estimated_pnl'])
        self.assertAlmostEqual(1.6 - 0.02 - 0.006, rec['exchange_pnl'])

    def test_overlapping_trade_of_same_symbol_is_ambiguous(self):
        self._trade('long_SOL_1', 'LONG', 'SOLUSDT', 0.99, OPEN, CLOSE, 8.6)
        self._trade('long_SOL_2', 'LONG', 'SOLUSDT', 0.5, CLOSE + timedelta(seconds=20), None, None)
        rec = self._run(_Client(spot=self._long_fills()))[0]
        self.assertEqual('AMBIGUOUS', rec['status'])
        self.assertNotIn('fee-reconcile:long_SOL_1', self._ledger_refs())

    def test_orphan_trade_of_other_side_does_not_block(self):
        # prod 2026-12-11: old Spot LONG opens with no close record made every
        # later Futures SHORT of the symbol AMBIGUOUS.
        self._trade('long_X_0', 'LONG', 'XUSDT', 1.0, OPEN - timedelta(days=20), None, None)
        self._trade('short_X_1', 'SHORT', 'XUSDT', 2.0, OPEN, CLOSE, 1.5)
        fills = [
            {'time': _ms(OPEN), 'side': 'SELL', 'qty': '2', 'realizedPnl': '0', 'commission': '0.01', 'commissionAsset': 'USDT'},
            {'time': _ms(CLOSE), 'side': 'BUY', 'qty': '2', 'realizedPnl': '1.6', 'commission': '0.01', 'commissionAsset': 'USDT'},
        ]
        rec = self._run(_Client(futures=fills))[0]
        self.assertEqual('RECONCILED', rec['status'])

    def test_legacy_ambiguous_rows_are_retried_once_and_summary_uses_latest(self):
        self._trade('long_X_0', 'LONG', 'XUSDT', 1.0, OPEN - timedelta(days=20), None, None)
        self._trade('short_X_1', 'SHORT', 'XUSDT', 2.0, OPEN, CLOSE, 1.5)
        with open(self.status, 'w', encoding='utf-8') as f:
            f.write(json.dumps({'trade_id': 'short_X_1', 'status': 'AMBIGUOUS',
                                'reason': 'another trade of the symbol overlaps the window'}) + '\n')
        self.assertEqual(0, fr.summary(self.status)['reconciled'])
        fills = [
            {'time': _ms(OPEN), 'side': 'SELL', 'qty': '2', 'realizedPnl': '0', 'commission': '0.01', 'commissionAsset': 'USDT'},
            {'time': _ms(CLOSE), 'side': 'BUY', 'qty': '2', 'realizedPnl': '1.6', 'commission': '0.01', 'commissionAsset': 'USDT'},
        ]
        self.assertEqual('RECONCILED', self._run(_Client(futures=fills))[0]['status'])
        self.assertEqual([], self._run(_Client(futures=fills)))
        s = fr.summary(self.status)
        self.assertEqual((1, 0), (s['reconciled'], s['skipped']))
        self.assertEqual(1, sum(1 for k in self._ledger_refs() if k == 'fee-reconcile:short_X_1'))

    def test_old_same_side_orphan_does_not_block(self):
        self._trade('long_SOL_0', 'LONG', 'SOLUSDT', 1.0, OPEN - timedelta(days=60), None, None)
        self._trade('long_SOL_1', 'LONG', 'SOLUSDT', 0.99, OPEN, CLOSE, 8.6)
        self.assertEqual('RECONCILED', self._run(_Client(spot=self._long_fills()))[0]['status'])

    def test_new_ambiguous_rows_are_final(self):
        self._trade('long_SOL_1', 'LONG', 'SOLUSDT', 0.99, OPEN, CLOSE, 8.6)
        self._trade('long_SOL_2', 'LONG', 'SOLUSDT', 0.5, CLOSE + timedelta(seconds=20), None, None)
        self.assertEqual('AMBIGUOUS', self._run(_Client(spot=self._long_fills()))[0]['status'])
        self.assertEqual([], self._run(_Client(spot=self._long_fills())))

    def test_quantity_mismatch_books_nothing(self):
        self._trade('long_SOL_1', 'LONG', 'SOLUSDT', 3.0, OPEN, CLOSE, 8.6)
        rec = self._run(_Client(spot=self._long_fills()))[0]
        self.assertEqual('MISMATCH', rec['status'])
        self.assertNotIn('fee-reconcile:long_SOL_1', self._ledger_refs())

    def test_fetch_error_is_retried_later(self):
        self._trade('long_SOL_1', 'LONG', 'SOLUSDT', 0.99, OPEN, CLOSE, 8.6)
        self.assertEqual([], self._run(_Client(fail=True)))
        self.assertFalse(os.path.exists(self.status))
        self.assertEqual('RECONCILED', self._run(_Client(spot=self._long_fills()))[0]['status'])

    def test_recent_and_unbooked_closes_wait(self):
        self._trade('long_SOL_1', 'LONG', 'SOLUSDT', 0.99, OPEN, NOW - timedelta(minutes=2), 8.6)
        self.assertEqual([], self._run(_Client(spot=self._long_fills())))

    def test_max_per_run(self):
        for i in range(5):
            self._trade(f'short_S{i}_1', 'SHORT', f'S{i}USDT', 1.0, OPEN, CLOSE, 0.0)
        self.assertEqual(2, len(self._run(_Client(), max_trades=2)))

    def test_trades_before_historical_adjustment_are_covered(self):
        self._trade('long_SOL_1', 'LONG', 'SOLUSDT', 0.99, OPEN, CLOSE, 8.6)
        capital_ledger.record_movement(capital_ledger.TYPE_REALIZED_PNL, -19.6, source='operator',
                                       reference_id=fr.HISTORICAL_ADJUSTMENT_REFERENCE,
                                       timestamp=_iso(CLOSE + timedelta(minutes=5)), ledger_file=self.ledger)
        client = _Client(spot=self._long_fills())
        rec = self._run(client)[0]
        self.assertEqual(fr.STATUS_COVERED, rec['status'])
        self.assertEqual([], client.spot_calls)
        self.assertNotIn('fee-reconcile:long_SOL_1', self._ledger_refs())
        import record_historical_pnl_adjustment
        self.assertEqual(record_historical_pnl_adjustment.REFERENCE_ID, fr.HISTORICAL_ADJUSTMENT_REFERENCE)

    def test_client_error_is_final_not_retried(self):
        import io
        import urllib.error

        class _Bad(_Client):
            def my_trades(self, params):
                raise urllib.error.HTTPError('u', 400, 'bad symbol', {}, io.BytesIO(b''))
        self._trade('long_SOL_1', 'LONG', 'SOLUSDT', 0.99, OPEN, CLOSE, 8.6)
        rec = self._run(_Bad())[0]
        self.assertEqual('MISMATCH', rec['status'])
        self.assertEqual('http_400', rec['reason'])

    def test_long_window_is_not_fetched(self):
        self._trade('long_SOL_1', 'LONG', 'SOLUSDT', 0.99, NOW - timedelta(days=9), CLOSE, 8.6)
        client = _Client(spot=self._long_fills())
        rec = self._run(client)[0]
        self.assertEqual('window_too_long', rec['reason'])
        self.assertEqual([], client.spot_calls)

    def test_time_budget_stops_the_run(self):
        for i in range(3):
            self._trade(f'short_S{i}_1', 'SHORT', f'S{i}USDT', 1.0, OPEN, CLOSE, 0.0)
        ticks = iter([0.0, 0.0, 100.0, 100.0])
        records = self._run(_Client(), time_budget=20.0, clock=lambda: next(ticks))
        self.assertEqual(1, len(records))

    def test_summary(self):
        self._trade('long_SOL_1', 'LONG', 'SOLUSDT', 0.99, OPEN, CLOSE, 8.6)
        self._run(_Client(spot=self._long_fills()))
        s = fr.summary(self.status)
        self.assertEqual(1, s['reconciled'])
        self.assertAlmostEqual(8.6, s['estimated_pnl'])

    def test_test_process_never_writes_production_files(self):
        with patch.object(fr, 'pending') as pend:
            self.assertEqual([], fr.run(_Client()))
        pend.assert_not_called()


if __name__ == '__main__':
    unittest.main()
