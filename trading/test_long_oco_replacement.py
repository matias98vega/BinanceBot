#!/usr/bin/env python3
"""Offline regressions for LONG OCO replacement (audit F-26).

The trailing stop cancels the OCO and places a new one. When the new OCO
failed, the error was swallowed and the cancelled id stayed in state: the
Guardian skips LONGs with an OCO id and manage_long never re-placed it, so
the position had no exchange SL and no software SL.
"""

import os
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault('BINANCE_API_KEY', 'test')
os.environ.setdefault('BINANCE_API_SECRET', 'test')

import longs
from testing.fake_binance_client import FakeBinanceClient, FakeBinanceError

SYMBOL = 'ETHUSDT'
OCO_CREATE = 'spot_signed:POST:/api/v3/order/oco'
OCO_CANCEL = 'spot_signed:DELETE:/api/v3/orderList'


def _setup(price='100'):
    client = FakeBinanceClient()
    client.state.set_balance('ETH', '1')
    client.state.set_price(SYMBOL, price)
    oco = client.spot_signed('POST', '/api/v3/order/oco', {
        'symbol': SYMBOL, 'side': 'SELL', 'quantity': '1', 'price': '120',
        'stopPrice': '90', 'stopLimitPrice': '89.91', 'stopLimitTimeInForce': 'GTC',
    })
    pos = {
        'id': 'long_ETHUSDT_1', 'symbol': SYMBOL, 'direction': 'long', 'entry_price': 100.0,
        'quantity': 1.0, 'sl': 90.0, 'tp': 120.0, 'atr': 5.0, 'trail_peak': 100.0,
        'entry_time': time.time(), 'oco_order_list_id': str(oco['orderListId']),
        'oco_order_ids': [str(o['orderId']) for o in oco['orders']],
    }
    return client, pos, str(oco['orderListId'])


def _live_lists(client):
    return [lid for lid, group in client.state.order_lists.items() if group['listOrderStatus'] == 'EXECUTING']


class LongOcoReplacementTests(unittest.TestCase):
    def setUp(self):
        # Protective OCO lookups poll with real waits (F-13): mock only those.
        _p = patch('order_idempotency._sleep')
        _p.start()
        self.addCleanup(_p.stop)

    def _manage(self, client, pos):
        with patch.object(longs, 'BINANCE', client), \
             patch('utils.send_alert') as alert, \
             patch('decision_timeline.record_protection_event') as event:
            result = longs.manage_long(pos, {'positions': [pos]})
        return result[0], alert, event

    def test_failed_trailing_replace_clears_the_dead_oco_id(self):
        client, pos, old_id = _setup(price='110')
        client.state.queue_error(OCO_CREATE, FakeBinanceError('Service unavailable', code=-1001, status=503))
        _, alert, event = self._manage(client, pos)
        self.assertEqual(client.state.order_lists[int(old_id)]['listOrderStatus'], 'ALL_DONE')
        self.assertEqual(pos['oco_order_list_id'], '', 'Guardian must see the LONG as unprotected')
        self.assertEqual(pos['sl'], 90.0)
        self.assertTrue(any('fallo la nueva OCO' in str(c.args[0]) for c in alert.call_args_list))
        self.assertIn('trailing_oco_replace_failed', [c.args[0] for c in event.call_args_list])

    def test_next_cycle_replaces_protection(self):
        client, pos, _ = _setup(price='110')
        client.state.queue_error(OCO_CREATE, FakeBinanceError('Service unavailable', code=-1001, status=503))
        self._manage(client, pos)
        client.state.set_price(SYMBOL, '100.5')  # pulled back: trailing no longer retries
        action, _, _ = self._manage(client, pos)
        self.assertEqual(action, 'updated')
        self.assertTrue(pos['oco_order_list_id'])
        self.assertEqual(_live_lists(client), [int(pos['oco_order_list_id'])])

    def test_failed_cancel_keeps_the_live_oco(self):
        client, pos, old_id = _setup(price='110')
        client.state.queue_error(OCO_CANCEL, FakeBinanceError('timeout', code=-1007, status=503))
        self._manage(client, pos)  # new OCO fails: balance still locked
        self.assertEqual(pos['oco_order_list_id'], old_id)
        self.assertEqual(_live_lists(client), [int(old_id)])

    def test_cancelled_oco_without_fill_is_replaced(self):
        # Pre-fix state: the id points to a list that is ALL_DONE with no fill.
        client, pos, old_id = _setup(price='100.5')
        client.spot_signed('DELETE', '/api/v3/orderList', {'symbol': SYMBOL, 'orderListId': int(old_id)})
        action, _, event = self._manage(client, pos)
        self.assertEqual(action, 'updated')
        self.assertNotEqual(pos['oco_order_list_id'], old_id)
        self.assertEqual(_live_lists(client), [int(pos['oco_order_list_id'])])
        self.assertIn('oco_missing', [c.args[0] for c in event.call_args_list])

    def test_live_oco_is_left_alone(self):
        client, pos, old_id = _setup(price='100.5')
        action, _, _ = self._manage(client, pos)
        self.assertEqual(action, 'hold')
        self.assertEqual(pos['oco_order_list_id'], old_id)

    def test_filled_oco_still_reports_the_close(self):
        client, pos, old_id = _setup(price='121')
        client.trigger_oco(old_id, 'tp')
        action, _, _ = self._manage(client, pos)
        self.assertEqual(action, 'closed_tp')


    def test_lost_response_oco_is_adopted_not_dropped(self):
        # Review: the POST fails ambiguously but the new OCO exists on the exchange.
        client, pos, old_id = _setup(price='110')
        real = client.spot_signed

        def lossy(method, path, params=None):
            if (method, path) == ('POST', '/api/v3/order/oco'):
                real(method, path, params)
                raise FakeBinanceError('timeout', code=-1007, status=503)
            return real(method, path, params)

        with patch.object(client, 'spot_signed', side_effect=lossy):
            action, alert, event = self._manage(client, pos)
        live = _live_lists(client)
        self.assertEqual(len(live), 1)
        self.assertEqual(pos['oco_order_list_id'], str(live[0]))
        # F-23: found by its listClientOrderId, so the trailing update succeeds.
        self.assertEqual(action, 'updated')
        self.assertGreater(pos['sl'], 90.0, 'trailing SL was raised')
        self.assertFalse(any('fallo la nueva OCO' in str(c.args[0]) for c in alert.call_args_list))
        client.state.set_price(SYMBOL, '100.5')
        action, _, _ = self._manage(client, pos)
        self.assertEqual(action, 'hold', 'adopted OCO keeps the position open')

    def test_tracked_orphan_adopts_its_live_oco(self):
        # F-30: the orphan audit tracked the coins without an OCO id because
        # the OCO outcome was unknown; the next cycle adopts the live list.
        client, pos, old_id = _setup(price='100.5')
        pos['oco_order_list_id'] = ''
        pos['oco_order_ids'] = []
        pos['protection_warning'] = 'oco_outcome_unknown'
        action, _, event = self._manage(client, pos)
        self.assertEqual(action, 'updated')
        self.assertEqual(pos['oco_order_list_id'], old_id)
        self.assertEqual(_live_lists(client), [int(old_id)])
        self.assertNotIn('protection_warning', pos)
        self.assertIn('oco_adopted', [c.args[0] for c in event.call_args_list])

    def test_missing_list_is_forgotten_and_replaced(self):
        client, pos, old_id = _setup(price='100.5')
        client.spot_signed('DELETE', '/api/v3/orderList', {'symbol': SYMBOL, 'orderListId': int(old_id)})
        del client.state.order_lists[int(old_id)]
        action, _, _ = self._manage(client, pos)
        self.assertEqual(action, 'updated')
        self.assertEqual(_live_lists(client), [int(pos['oco_order_list_id'])])

    def test_partial_fill_before_cancel_is_reported(self):
        client, pos, old_id = _setup(price='100.5')
        client.trigger_oco(old_id, 'tp', fill_ratio='0.4')
        client.spot_signed('DELETE', '/api/v3/orderList', {'symbol': SYMBOL, 'orderListId': int(old_id)})
        action, alert, event = self._manage(client, pos)
        self.assertEqual(action, 'updated')
        self.assertTrue(pos['oco_partial_fills'])
        self.assertIn('oco_partial_fill_unbooked', [c.args[0] for c in event.call_args_list])
        self.assertTrue(any('URGENTE' in str(c.args[0]) for c in alert.call_args_list))

    def test_unfilled_market_sell_under_sl_is_not_booked(self):
        client, pos, old_id = _setup(price='100')
        client.spot_signed('DELETE', '/api/v3/orderList', {'symbol': SYMBOL, 'orderListId': int(old_id)})
        client.state.set_price(SYMBOL, '85')
        client.state.queue_error('spot_signed:POST:/api/v3/order', FakeBinanceError('Service unavailable', code=-1001, status=503))
        action, alert, _ = self._manage(client, pos)
        self.assertEqual(action, 'hold')
        self.assertTrue(any('URGENTE' in str(c.args[0]) for c in alert.call_args_list))

    def test_locked_balance_is_never_booked_as_manual_close(self):
        client, pos, old_id = _setup(price='100.5')
        pos['oco_order_list_id'] = ''  # id lost, but the OCO still holds the coins
        pos['oco_order_ids'] = []
        with patch.object(longs, '_find_live_oco', side_effect=RuntimeError('read failed')), \
             patch.object(longs, 'residuals'):
            action, _, _ = self._manage(client, pos)
        self.assertEqual(action, 'hold')
        self.assertFalse(pos.get('already_closed'))

if __name__ == '__main__':
    unittest.main()
