#!/usr/bin/env python3
"""Offline regressions for the Guardian SHORT software stop-loss fallback.

Covers two defects that together disabled the fallback (see docs/AUDIT_FINDINGS.md,
F-01 and F-02):

* the alert message contained lone UTF-16 surrogates, so print() raised
  UnicodeEncodeError before any close was attempted;
* a failed close still removed the position, booked an estimated PnL and
  cancelled the exchange TP/SL orders.
"""

import ast
import contextlib
import io
import json
import os
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault('BINANCE_API_KEY', 'test')
os.environ.setdefault('BINANCE_API_SECRET', 'test')

import sl_guardian


TRADING_DIR = os.path.dirname(os.path.abspath(__file__))


class OfflineFuturesClient:
    """Minimal Futures client double; it never touches the network."""

    def __init__(self, price=110.0, position_amt='-1.0', close_error=None, fill_lookup_error=None,
                 order_status='FILLED', executed_qty='1.0'):
        self.price = price
        self.position_amt = position_amt
        self.close_error = close_error
        self.fill_lookup_error = fill_lookup_error
        self.order_status = order_status
        self.executed_qty = executed_qty
        self.calls = []

    def get_fut_price(self, symbol):
        return self.price

    def fut_signed(self, method, path, params=None):
        self.calls.append((method, path, dict(params or {})))
        if method == 'GET' and path == '/fapi/v2/positionRisk':
            return [{'symbol': params['symbol'], 'positionAmt': self.position_amt}]
        if method == 'POST' and path == '/fapi/v1/order':
            if self.close_error is not None:
                raise self.close_error
            return {'orderId': 9001}
        if method == 'GET' and path == '/fapi/v1/order':
            if self.fill_lookup_error is not None:
                raise self.fill_lookup_error
            return {'orderId': 9001, 'avgPrice': '110.0', 'status': self.order_status,
                    'executedQty': self.executed_qty}
        if method == 'DELETE':
            return {}
        raise AssertionError(f'unexpected call {method} {path}')

    def deletes(self):
        return [call for call in self.calls if call[0] == 'DELETE']


def _short_state():
    return {
        'positions': [{
            'id': 'short_ETHUSDT_1', 'symbol': 'ETHUSDT', 'direction': 'short',
            'entry_price': 100.0, 'quantity': 1.0, 'sl': 105.0, 'tp': 90.0,
            'sl_order_id': '111', 'tp_order_id': '222',
        }],
        'trade_count': 0, 'total_pnl_usdt': 0.0, 'daily_pnl_usdt': 0.0,
        'consec_sl': 0, 'cooldown_symbols': {},
    }


class GuardianShortCloseTests(unittest.TestCase):
    def _run_guardian(self, client, state):
        saved = []
        events = []
        # Production runs with PYTHONIOENCODING=utf-8: use a strict UTF-8 stdout.
        raw = io.BytesIO()
        stdout = io.TextIOWrapper(raw, encoding='utf-8', errors='strict')
        with patch.object(sl_guardian, 'BINANCE', client), \
             patch.object(sl_guardian, 'ANALYTICS', Mock()), \
             patch.object(sl_guardian.time, 'sleep'), \
             patch('utils.load_state', return_value=state), \
             patch('utils.save_state', side_effect=lambda s: saved.append(json.loads(json.dumps(s)))), \
             patch('utils.send_alert'), \
             patch('decision_timeline.record_guardian_event',
                   side_effect=lambda event, *a, **k: events.append(event)), \
             contextlib.redirect_stdout(stdout):
            sl_guardian._run()
            stdout.flush()
        output = raw.getvalue().decode('utf-8')
        return saved, events, output

    def test_short_sl_alert_message_is_valid_utf8_and_close_is_attempted(self):
        client = OfflineFuturesClient()
        saved, events, output = self._run_guardian(client, _short_state())

        self.assertIn('GUARDIAN SL SHORT ETHUSDT', output)
        self.assertNotIn('guardian_error', events)
        self.assertIn(('POST', '/fapi/v1/order', {
            'symbol': 'ETHUSDT', 'side': 'BUY', 'type': 'MARKET',
            'quantity': '1.0', 'reduceOnly': 'true',
        }), client.calls)

    def test_confirmed_close_removes_position_and_cancels_protections(self):
        client = OfflineFuturesClient()
        saved, events, _ = self._run_guardian(client, _short_state())

        self.assertTrue(saved)
        final = saved[-1]
        self.assertEqual(final['positions'], [])
        self.assertEqual(final['trade_count'], 1)
        self.assertLess(final['total_pnl_usdt'], 0)
        self.assertIn('guardian_close', events)
        self.assertEqual(
            sorted(call[2]['orderId'] for call in client.deletes()), [111, 222])

    def test_failed_close_keeps_position_and_protections(self):
        client = OfflineFuturesClient(close_error=TimeoutError('simulated close failure'))
        state = _short_state()
        saved, events, output = self._run_guardian(client, state)

        final = saved[-1] if saved else state
        self.assertEqual(len(final['positions']), 1)
        self.assertEqual(final['positions'][0]['id'], 'short_ETHUSDT_1')
        self.assertEqual(final['total_pnl_usdt'], 0.0)
        self.assertEqual(final['trade_count'], 0)
        self.assertEqual(client.deletes(), [])
        self.assertIn('guardian_close_failed', events)
        self.assertNotIn('guardian_close', events)
        self.assertIn('cierre no confirmado', output)

    def _assert_position_and_protections_kept(self, client, state, saved, events):
        final = saved[-1] if saved else state
        self.assertEqual([p['id'] for p in final['positions']], ['short_ETHUSDT_1'])
        self.assertEqual(final['total_pnl_usdt'], 0.0)
        self.assertEqual(final['trade_count'], 0)
        self.assertEqual(client.deletes(), [])
        self.assertIn('guardian_close_failed', events)
        self.assertNotIn('guardian_close', events)

    def test_confirmed_close_books_pnl_from_fill(self):
        client = OfflineFuturesClient()
        saved, _, _ = self._run_guardian(client, _short_state())

        expected = round((100.0 - 110.0) * 1.0 - (100.0 + 110.0) * 1.0 * sl_guardian.config.FUTURES_FEE_RATE, 4)
        self.assertEqual(saved[-1]['total_pnl_usdt'], expected)

    def test_unconfirmed_fill_lookup_keeps_position_and_protections(self):
        client = OfflineFuturesClient(fill_lookup_error=TimeoutError('simulated lookup failure'))
        state = _short_state()
        saved, events, _ = self._run_guardian(client, state)

        self._assert_position_and_protections_kept(client, state, saved, events)

    def test_accepted_but_expired_order_keeps_position_and_protections(self):
        client = OfflineFuturesClient(order_status='EXPIRED', executed_qty='0')
        state = _short_state()
        saved, events, _ = self._run_guardian(client, state)

        self._assert_position_and_protections_kept(client, state, saved, events)

    def test_partially_filled_close_keeps_position_and_protections(self):
        client = OfflineFuturesClient(order_status='PARTIALLY_FILLED', executed_qty='0.4')
        state = _short_state()
        saved, events, _ = self._run_guardian(client, state)

        self._assert_position_and_protections_kept(client, state, saved, events)

    def test_close_helper_statuses(self):
        cases = (
            (OfflineFuturesClient(), 'closed'),
            (OfflineFuturesClient(order_status='EXPIRED', executed_qty='0'), 'failed'),
            (OfflineFuturesClient(order_status='NEW', executed_qty='0'), 'unconfirmed'),
            (OfflineFuturesClient(fill_lookup_error=TimeoutError('lookup')), 'unconfirmed'),
        )
        for client, expected in cases:
            with patch.object(sl_guardian, 'BINANCE', client), \
                 patch.object(sl_guardian.time, 'sleep'), \
                 patch('utils.send_alert'), \
                 patch('decision_timeline.record_guardian_event'):
                status, pnl = sl_guardian._close_fut_market('ETHUSDT', 1.0, 100.0, 110.0)
            self.assertEqual(status, expected)
            self.assertEqual(pnl is None, expected != 'closed')

    def test_close_helper_reports_failure_without_pnl(self):
        client = OfflineFuturesClient(close_error=TimeoutError('simulated close failure'))
        with patch.object(sl_guardian, 'BINANCE', client), patch('utils.send_alert'):
            self.assertEqual(sl_guardian._close_fut_market('ETHUSDT', 1.0, 100.0, 110.0), ('failed', None))


class SourceStringLiteralTests(unittest.TestCase):
    def test_runtime_string_literals_have_no_lone_surrogates(self):
        offenders = []
        repo_root = os.path.dirname(TRADING_DIR)
        skip_dirs = {'.git', '.venv', 'venv', 'env', '__pycache__', 'node_modules'}
        paths = []
        for root, dirs, files in os.walk(repo_root):
            dirs[:] = [d for d in dirs if d not in skip_dirs]
            paths.extend(os.path.join(root, name) for name in files if name.endswith('.py'))
        for path in sorted(paths):
            with open(path, encoding='utf-8-sig') as handle:
                tree = ast.parse(handle.read(), filename=path)
            for node in ast.walk(tree):
                if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                        and any(0xD800 <= ord(ch) <= 0xDFFF for ch in node.value)):
                    offenders.append(f'{os.path.relpath(path, repo_root)}:{node.lineno}')
        self.assertEqual(offenders, [], 'lone surrogates cannot be encoded as UTF-8')


if __name__ == '__main__':
    unittest.main()
