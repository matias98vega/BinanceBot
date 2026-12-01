#!/usr/bin/env python3
"""Offline regressions for the cycle's own SHORT exits (audit F-19, F-20).

manage_short must report a SHORT as closed only after its reduceOnly MARKET
close is confirmed FILLED, must cancel both TP and native SL once a position is
gone, and must not forget a native SL id because of a transient lookup error.
"""

import os
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault('BINANCE_API_KEY', 'test')
os.environ.setdefault('BINANCE_API_SECRET', 'test')

import futures_close
import shorts


class OfflineShortClient:
    """Futures client double for manage_short; never touches the network."""

    def __init__(self, price=100.0, position_amt='-1.0', close_error=None, order_status='FILLED',
                 executed_qty='1.0', sl_lookup_error=None, sl_status='NEW'):
        self.price = price
        self.position_amt = position_amt
        self.close_error = close_error
        self.order_status = order_status
        self.executed_qty = executed_qty
        self.sl_lookup_error = sl_lookup_error
        self.sl_status = sl_status
        self.calls = []

    def get_fut_price(self, symbol):
        return self.price

    def fut_signed(self, method, path, params=None):
        params = dict(params or {})
        self.calls.append((method, path, params))
        if method == 'GET' and path == '/fapi/v2/positionRisk':
            amount = self.position_amt.pop(0) if isinstance(self.position_amt, list) else self.position_amt
            if amount is None:
                return []
            return [{'symbol': params['symbol'], 'positionAmt': amount}]
        if method == 'GET' and path == '/fapi/v1/order' and params.get('orderId') == 111:
            if self.sl_lookup_error is not None:
                raise self.sl_lookup_error
            return {'orderId': 111, 'status': self.sl_status}
        if method == 'POST' and path == '/fapi/v1/order':
            if self.close_error is not None:
                raise self.close_error
            return {'orderId': 9001}
        if method == 'GET' and path == '/fapi/v1/order':
            return {'orderId': 9001, 'status': self.order_status,
                    'executedQty': self.executed_qty, 'avgPrice': str(self.price)}
        if method == 'DELETE':
            return {}
        raise AssertionError(f'unexpected call {method} {path} {params}')

    def posts(self):
        return [c for c in self.calls if c[0] == 'POST']

    def deleted_ids(self):
        return sorted(c[2]['orderId'] for c in self.calls if c[0] == 'DELETE')


def _short(**overrides):
    pos = {
        'id': 'short_ETHUSDT_1', 'symbol': 'ETHUSDT', 'direction': 'short',
        'entry_price': 100.0, 'quantity': 1.0, 'sl': 105.0, 'tp': 90.0,
        'sl_order_id': '111', 'tp_order_id': '222', 'entry_time': time.time(),
        'trail_trough': 100.0, 'atr': 2.0,
    }
    pos.update(overrides)
    return pos


class ShortCycleCloseTests(unittest.TestCase):
    def _manage(self, client, pos):
        with patch.object(shorts, 'BINANCE', client), \
             patch.object(shorts.time, 'sleep'), \
             patch('utils.send_alert'), \
             patch('decision_timeline.record_guardian_event'), \
             patch('decision_timeline.record_order_event'):
            return shorts.manage_short(pos, {'positions': [pos]})

    def test_stale_exit_confirmed_close_cancels_tp_and_native_sl(self):
        client = OfflineShortClient()
        pos = _short(entry_time=time.time() - 13 * 3600)
        action, price, pnl = self._manage(client, pos)

        self.assertEqual(action, 'closed_manual')
        self.assertIsNotNone(pnl)
        self.assertEqual(client.deleted_ids(), [111, 222])

    def test_stale_exit_failed_close_keeps_position_and_protections(self):
        client = OfflineShortClient(close_error=TimeoutError('simulated close failure'))
        pos = _short(entry_time=time.time() - 13 * 3600)
        action, price, pnl = self._manage(client, pos)

        self.assertEqual(action, 'close_failed')
        self.assertIsNone(pnl)
        self.assertEqual(client.deleted_ids(), [])
        self.assertEqual((pos['sl_order_id'], pos['tp_order_id']), ('111', '222'))

    def test_stale_exit_expired_or_partial_close_is_not_closed(self):
        for status, executed in (('EXPIRED', '0'), ('PARTIALLY_FILLED', '0.4'), ('NEW', '0')):
            client = OfflineShortClient(order_status=status, executed_qty=executed)
            pos = _short(entry_time=time.time() - 13 * 3600)
            action, _, pnl = self._manage(client, pos)
            self.assertEqual(action, 'close_failed', status)
            self.assertIsNone(pnl, status)
            self.assertEqual(client.deleted_ids(), [], status)

    def test_software_sl_failed_close_keeps_position(self):
        client = OfflineShortClient(price=106.0, close_error=TimeoutError('simulated'))
        pos = _short(sl_order_id='')
        action, _, pnl = self._manage(client, pos)

        self.assertEqual(action, 'close_failed')
        self.assertIsNone(pnl)
        self.assertEqual(client.deleted_ids(), [])

    def test_software_sl_confirmed_close(self):
        client = OfflineShortClient(price=106.0)
        pos = _short(sl_order_id='')
        action, _, pnl = self._manage(client, pos)

        self.assertEqual(action, 'closed_sl')
        self.assertLess(pnl, 0)
        self.assertEqual(client.deleted_ids(), [222])

    def test_position_gone_on_exchange_cancels_both_protections(self):
        client = OfflineShortClient(price=89.0, position_amt='0')
        action, _, _ = self._manage(client, _short())

        self.assertEqual(action, 'closed_tp')
        self.assertEqual(client.deleted_ids(), [111, 222])

    def test_empty_position_response_is_not_treated_as_closed(self):
        client = OfflineShortClient(price=89.0, position_amt=None)
        pos = _short()
        action, _, _ = self._manage(client, pos)

        self.assertNotIn(action, ('closed_tp', 'closed_sl', 'closed_manual'))
        self.assertEqual(client.deleted_ids(), [])

    def test_single_zero_read_is_not_enough(self):
        client = OfflineShortClient(price=89.0, position_amt=['0', '-1.0'])
        pos = _short()
        action, _, _ = self._manage(client, pos)

        self.assertNotIn(action, ('closed_tp', 'closed_sl', 'closed_manual'))
        self.assertEqual(client.deleted_ids(), [])

    def test_transient_sl_lookup_error_keeps_native_sl_id(self):
        client = OfflineShortClient(price=106.0, sl_lookup_error=TimeoutError('blip'))
        pos = _short()
        action, _, _ = self._manage(client, pos)

        self.assertEqual(pos['sl_order_id'], '111')
        self.assertEqual(client.posts(), [], 'no software close while the native SL may be live')
        self.assertNotIn(action, ('closed_sl', 'closed_manual', 'closed_tp'))

    def test_terminal_sl_status_clears_id_and_enables_software_sl(self):
        client = OfflineShortClient(price=106.0, sl_status='CANCELED')
        pos = _short()
        action, _, _ = self._manage(client, pos)

        self.assertEqual(pos['sl_order_id'], '')
        self.assertEqual(action, 'closed_sl')
        self.assertEqual(len(client.posts()), 1)


class SharedCloseContractTests(unittest.TestCase):
    def test_statuses(self):
        cases = (
            (OfflineShortClient(), futures_close.CLOSED),
            (OfflineShortClient(close_error=TimeoutError('x')), futures_close.FAILED),
            (OfflineShortClient(order_status='EXPIRED', executed_qty='0'), futures_close.FAILED),
            (OfflineShortClient(order_status='NEW', executed_qty='0'), futures_close.UNCONFIRMED),
            (OfflineShortClient(order_status='PARTIALLY_FILLED', executed_qty='0.5'), futures_close.UNCONFIRMED),
        )
        for client, expected in cases:
            status, pnl = futures_close.close_short_market(
                client, 'ETHUSDT', 1.0, 100.0, 100.0, sleep=lambda _s: None)
            self.assertEqual(status, expected)
            self.assertEqual(pnl is None, expected != futures_close.CLOSED)


if __name__ == '__main__':
    unittest.main()
