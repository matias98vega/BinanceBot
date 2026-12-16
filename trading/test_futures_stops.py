#!/usr/bin/env python3
"""Native SHORT stops through the Binance Algo Order API (audit F-38)."""

import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault('BINANCE_API_KEY', 'test')
os.environ.setdefault('BINANCE_API_SECRET', 'test')

import futures_close
import futures_stops
import shorts


class _Client:
    """Records signed calls; answers from a routing table."""

    def __init__(self, routes=None, fail=()):
        self.calls = []
        self.routes = routes or {}
        self.fail = set(fail)

    def fut_signed(self, method, path, params=None):
        self.calls.append((method, path, dict(params or {})))
        if (method, path) in self.fail:
            raise RuntimeError('boom')
        answer = self.routes.get((method, path))
        return answer(params) if callable(answer) else answer


class AlgoStopTests(unittest.TestCase):
    def test_place_sends_conditional_stop_and_returns_prefixed_id(self):
        client = _Client({('POST', '/fapi/v1/algoOrder'): {'algoId': 3358, 'algoStatus': 'NEW'}})
        stop_id = futures_stops.place(client, 'XUSDT', 'BUY', 10.5, 2)
        self.assertEqual('algo:3358', stop_id)
        method, path, params = client.calls[0]
        self.assertEqual(('POST', '/fapi/v1/algoOrder'), (method, path))
        self.assertEqual({'algoType': 'CONDITIONAL', 'symbol': 'XUSDT', 'side': 'BUY', 'type': 'STOP_MARKET',
                          'triggerPrice': '10.5', 'quantity': '2', 'reduceOnly': 'true',
                          'workingType': 'CONTRACT_PRICE'}, params)

    def test_place_without_algo_id_raises(self):
        with self.assertRaises(RuntimeError):
            futures_stops.place(_Client({('POST', '/fapi/v1/algoOrder'): {'code': -1}}), 'XUSDT', 'BUY', 1, 1)

    def test_cancel_dispatches_on_id(self):
        client = _Client()
        futures_stops.cancel(client, 'XUSDT', 'algo:7')
        futures_stops.cancel(client, 'XUSDT', '123')
        self.assertEqual(('DELETE', '/fapi/v1/algoOrder', {'symbol': 'XUSDT', 'algoId': 7}), client.calls[0])
        self.assertEqual(('DELETE', '/fapi/v1/order', {'symbol': 'XUSDT', 'orderId': 123}), client.calls[1])

    def test_status_mapping(self):
        for raw, expected in (('NEW', 'ACTIVE'), ('TRIGGERING', 'ACTIVE'), ('TRIGGERED', 'EXECUTED'),
                              ('FINISHED', 'EXECUTED'), ('CANCELED', 'GONE'), ('EXPIRED', 'GONE'),
                              ('REJECTED', 'GONE')):
            client = _Client({('GET', '/fapi/v1/algoOrder'): {'algoStatus': raw}})
            self.assertEqual(expected, futures_stops.status(client, 'XUSDT', 'algo:1'), raw)
        with self.assertRaises(ValueError):
            futures_stops.status(_Client({('GET', '/fapi/v1/algoOrder'): {}}), 'XUSDT', 'algo:1')
        legacy = _Client({('GET', '/fapi/v1/order'): {'status': 'FILLED'}})
        self.assertEqual('EXECUTED', futures_stops.status(legacy, 'XUSDT', '5'))

    def test_fill_reads_the_triggered_order(self):
        client = _Client({
            ('GET', '/fapi/v1/algoOrder'): {'algoStatus': 'FINISHED', 'actualOrderId': 99},
            ('GET', '/fapi/v1/order'): lambda p: {'status': 'FILLED', 'avgPrice': '10.6', 'executedQty': '2'}
            if p['orderId'] == 99 else {},
        })
        self.assertEqual((10.6, 2.0), futures_stops.fill(client, 'XUSDT', 'algo:1'))
        self.assertIsNone(futures_stops.fill(_Client({('GET', '/fapi/v1/algoOrder'): {'algoStatus': 'NEW'}}),
                                             'XUSDT', 'algo:1'))
        self.assertIsNone(futures_stops.fill(_Client({('GET', '/fapi/v1/algoOrder'): {'algoStatus': 'FINISHED'}}),
                                             'XUSDT', 'algo:1'))
        self.assertIsNone(futures_stops.fill(_Client(fail={('GET', '/fapi/v1/algoOrder')}), 'XUSDT', 'algo:1'))

    def test_sweep_cancels_only_reduce_only_stops_of_the_symbol(self):
        client = _Client({('GET', '/fapi/v1/openAlgoOrders'): [
            {'algoId': 1, 'symbol': 'XUSDT', 'reduceOnly': True},
            {'algoId': 2, 'symbol': 'XUSDT', 'reduceOnly': False},
            {'algoId': 3, 'symbol': 'XUSDT', 'closePosition': 'true'},
            {'algoId': 4, 'symbol': 'XUSDT', 'reduceOnly': 'true'},
            {'algoId': 5, 'symbol': 'YUSDT', 'reduceOnly': True},
        ]})
        self.assertEqual([], futures_stops.sweep(client, 'XUSDT', keep='algo:4'))
        cancelled = [c[2]['algoId'] for c in client.calls if c[0] == 'DELETE']
        self.assertEqual([1, 3], cancelled)

    def test_sweep_never_raises(self):
        self.assertEqual(['list:RuntimeError'],
                         futures_stops.sweep(_Client(fail={('GET', '/fapi/v1/openAlgoOrders')}), 'XUSDT'))
        client = _Client({('GET', '/fapi/v1/openAlgoOrders'): [{'algoId': 1, 'reduceOnly': True}]},
                         fail={('DELETE', '/fapi/v1/algoOrder')})
        self.assertEqual(['1:RuntimeError'], futures_stops.sweep(client, 'XUSDT'))


class CallSiteTests(unittest.TestCase):
    def test_place_stop_market_sweeps_then_uses_algo_api(self):
        client = _Client({('GET', '/fapi/v1/openAlgoOrders'): [{'algoId': 8, 'symbol': 'XUSDT', 'reduceOnly': True}],
                          ('POST', '/fapi/v1/algoOrder'): {'algoId': 9}})
        with patch.object(shorts, 'BINANCE', client):
            order = shorts._place_stop_market('XUSDT', 'BUY', 10.5, 2)
        self.assertEqual('algo:9', order['orderId'])
        self.assertEqual([('GET', '/fapi/v1/openAlgoOrders'), ('DELETE', '/fapi/v1/algoOrder'),
                          ('POST', '/fapi/v1/algoOrder')], [c[:2] for c in client.calls])
        self.assertNotIn(('POST', '/fapi/v1/order'), [c[:2] for c in client.calls])

    def test_cancel_short_protections_cancels_algo_stop_and_sweeps(self):
        client = _Client({('GET', '/fapi/v1/openAlgoOrders'): []})
        failed = futures_close.cancel_short_protections(
            client, {'symbol': 'XUSDT', 'tp_order_id': '11', 'sl_order_id': 'algo:12'})
        self.assertEqual([], failed)
        self.assertEqual([('DELETE', '/fapi/v1/order', {'symbol': 'XUSDT', 'orderId': 11}),
                          ('DELETE', '/fapi/v1/algoOrder', {'symbol': 'XUSDT', 'algoId': 12}),
                          ('GET', '/fapi/v1/openAlgoOrders', {'symbol': 'XUSDT'})], client.calls)

    def test_stop_order_fill_supports_algo_ids(self):
        client = _Client({('GET', '/fapi/v1/algoOrder'): {'algoStatus': 'TRIGGERED', 'actualOrderId': 5},
                          ('GET', '/fapi/v1/order'): {'status': 'FILLED', 'avgPrice': '2', 'executedQty': '1'}})
        self.assertEqual((2.0, 1.0), futures_close.stop_order_fill(client, 'XUSDT', 'algo:3'))

    def test_manage_short_drops_executed_algo_stop_and_keeps_unknown(self):
        pos = {'symbol': 'XUSDT', 'entry_price': 10.0, 'quantity': 1.0, 'sl': 11.0, 'tp': 9.0,
               'sl_order_id': 'algo:3', 'entry_time': 10 ** 12, 'trail_trough': 10.0}
        for answer, expected in (({'algoStatus': 'FINISHED'}, ''), ({'algoStatus': 'NEW'}, 'algo:3')):
            p = dict(pos)
            client = _Client({('GET', '/fapi/v1/algoOrder'): answer})
            with patch.object(shorts, 'BINANCE', client), \
                 patch.object(client, 'get_fut_price', create=True, return_value=10.0), \
                 patch.object(shorts, '_short_position_confirmed_flat', return_value=False):
                action, _, _ = shorts.manage_short(p, {})
            self.assertEqual('hold', action)
            self.assertEqual(expected, p['sl_order_id'])
        p = dict(pos)
        client = _Client(fail={('GET', '/fapi/v1/algoOrder')})
        with patch.object(shorts, 'BINANCE', client), \
             patch.object(client, 'get_fut_price', create=True, return_value=10.0), \
             patch.object(shorts, '_short_position_confirmed_flat', return_value=False):
            shorts.manage_short(p, {})
        self.assertEqual('algo:3', p['sl_order_id'])  # unreadable: keep (audit F-20)


class ReviewFollowUpTests(unittest.TestCase):
    def test_flat_short_books_executed_native_stop_at_its_fill(self):
        pos = {'symbol': 'XUSDT', 'entry_price': 10.0, 'quantity': 1.0, 'sl': 11.0, 'tp': 9.0,
               'sl_order_id': 'algo:3', 'entry_time': 10 ** 12, 'trail_trough': 10.0}
        client = _Client({('GET', '/fapi/v1/algoOrder'): {'algoStatus': 'FINISHED', 'actualOrderId': 5},
                          ('GET', '/fapi/v1/order'): {'status': 'FILLED', 'avgPrice': '11.2', 'executedQty': '1'},
                          ('GET', '/fapi/v1/openAlgoOrders'): []})
        # Price already fell back under entry: the price rule alone would say TP.
        with patch.object(shorts, 'BINANCE', client), \
             patch.object(client, 'get_fut_price', create=True, return_value=9.5), \
             patch.object(shorts, '_short_position_confirmed_flat', return_value=True), \
             patch.object(shorts, '_settle_earlier_closes_on_flat', return_value=(0.0, 0.0)):
            action, price, pnl = shorts.manage_short(pos, {})
        self.assertEqual('closed_sl', action)
        self.assertEqual(11.2, price)
        self.assertLess(pnl, 0)

    def test_recreate_protection_keeps_live_algo_stop(self):
        import futures_residuals
        client = _Client({('GET', '/fapi/v1/algoOrder'): {'algoStatus': 'NEW'}})
        client.create_futures_order = lambda payload: {'orderId': 1}
        client.futures_open_orders = lambda params=None: []
        pos = {'symbol': 'XUSDT', 'tp': 9.0, 'sl': 11.0, 'sl_order_id': 'algo:3'}
        with patch.object(futures_residuals, '_record'):
            result = futures_residuals.recreate_short_protection(client, pos, {'position_amt': -1})
        self.assertEqual('algo:3', pos['sl_order_id'])
        self.assertTrue(result['ok'])
        paths = [c[:2] for c in client.calls]
        self.assertNotIn(('DELETE', '/fapi/v1/algoOrder'), paths)
        self.assertNotIn(('POST', '/fapi/v1/algoOrder'), paths)

    def test_small_residual_close_cancels_algo_stop(self):
        import futures_residuals
        client = _Client({('GET', '/fapi/v1/openAlgoOrders'): []})
        pos = {'symbol': 'XUSDT', 'sl_order_id': 'algo:3'}
        closed = {'ok': True, 'status': 'closed'}
        with patch.object(futures_residuals, 'refresh_position', return_value={'position_amt': -0.1, 'notional': -1.0}), \
             patch.object(futures_residuals, 'refresh_open_orders', return_value=[]), \
             patch.object(futures_residuals, 'close_residual_reduce_only', return_value=dict(closed)):
            result = futures_residuals.handle_after_partial_short(pos, {'positions': []}, client, max_notional=3.0)
        self.assertEqual('closed', result['status'])
        self.assertIn(('DELETE', '/fapi/v1/algoOrder', {'symbol': 'XUSDT', 'algoId': 3}), client.calls)
        self.assertIn(('GET', '/fapi/v1/openAlgoOrders', {'symbol': 'XUSDT'}), client.calls)

    def test_reconciliation_counts_algo_stop_as_protection(self):
        import futures_reconciliation
        client = _Client({('GET', '/fapi/v1/openAlgoOrders'): [{'algoId': 4, 'symbol': 'XUSDT', 'reduceOnly': True}]})
        client.futures_open_orders = lambda params=None: []
        orders = futures_reconciliation.collect_open_orders(client, [{'symbol': 'XUSDT'}])
        self.assertEqual(1, len(orders['XUSDT']))
        unread = _Client(fail={('GET', '/fapi/v1/openAlgoOrders')})
        unread.futures_open_orders = lambda params=None: []
        self.assertEqual([], futures_reconciliation.collect_open_orders(unread, [{'symbol': 'XUSDT'}])['XUSDT'])


if __name__ == '__main__':
    unittest.main()
