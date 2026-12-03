#!/usr/bin/env python3
"""Offline regressions for idempotent protective OCO creation (audit F-23).

A protective OCO whose response was lost may exist on the exchange. A blind
resend then fails because its coins are locked, and the entry flow fell into
emergency sells or recovery instead of using the OCO that protects the coins.
"""

import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault('BINANCE_API_KEY', 'test')
os.environ.setdefault('BINANCE_API_SECRET', 'test')

import order_idempotency
from testing.fake_binance_client import FakeBinanceClient, FakeBinanceError

SYMBOL = 'ETHUSDT'
PARAMS = {
    'symbol': SYMBOL, 'side': 'SELL', 'quantity': '1', 'price': '120',
    'stopPrice': '90', 'stopLimitPrice': '89.91', 'stopLimitTimeInForce': 'GTC',
}


def _client():
    client = FakeBinanceClient()
    client.state.set_balance('ETH', '1')
    client.state.set_price(SYMBOL, '100')
    return client


def _lists(client):
    return list(client.state.order_lists.values())


def _lose_response(client, error):
    """The exchange creates the OCO but the caller only sees ``error``."""
    real = client.spot_signed

    def signed(method, path, params=None):
        result = real(method, path, params)
        if (method, path) == ('POST', '/api/v3/order/oco'):
            raise error
        return result
    return patch.object(client, 'spot_signed', side_effect=signed)


class ProtectiveOcoTests(unittest.TestCase):
    def place(self, client, params=PARAMS):
        return order_idempotency.place_protective_oco(client, params, tag='l', sleep=lambda _s: None)

    def test_each_placement_carries_its_own_list_client_id(self):
        client = _client()
        result = self.place(client)
        sent = _lists(client)[0]['listClientOrderId']
        self.assertTrue(sent.startswith('pol_'))
        self.assertLessEqual(len(sent), 36)
        self.assertNotIn('listClientOrderId', PARAMS, 'caller params are not mutated')
        self.assertEqual(result['orderListId'], _lists(client)[0]['orderListId'])
        self.assertNotEqual(order_idempotency.protective_list_id('l', SYMBOL),
                            order_idempotency.protective_list_id('l', SYMBOL))

    def test_lost_response_returns_the_existing_list(self):
        client = _client()
        with _lose_response(client, FakeBinanceError('Service unavailable', code=-1001, status=503)):
            result = self.place(client)
        self.assertEqual(len(_lists(client)), 1, 'no second OCO')
        self.assertEqual(result['orderListId'], _lists(client)[0]['orderListId'])
        self.assertIn('recovered_after_error', result)

    def test_duplicate_rejection_after_http_retry_returns_the_list(self):
        # The HTTP layer resent a POST that had succeeded: Binance rejects the
        # reused listClientOrderId with a 4xx, but the list exists.
        client = _client()
        with _lose_response(client, FakeBinanceError('Order list client order ID already used.', code=-2010, status=400)):
            result = self.place(client)
        self.assertEqual(result['orderListId'], _lists(client)[0]['orderListId'])

    def test_definitive_rejection_without_list_is_raised(self):
        client = _client()
        client.state.set_balance('ETH', '0')
        with self.assertRaises(FakeBinanceError) as caught:
            self.place(client)
        self.assertEqual(caught.exception.code, -2010)
        lookups = [c for c in client.calls if c['operation'] == 'spot_signed:GET:/api/v3/orderList']
        self.assertEqual(len(lookups), 1, 'one lookup after a definitive rejection')

    def test_ambiguous_error_without_list_is_raised_after_polling(self):
        client = _client()
        client.state.queue_error('spot_signed:POST:/api/v3/order/oco',
                                 FakeBinanceError('Service unavailable', code=-1001, status=503))
        with self.assertRaises(FakeBinanceError):
            self.place(client)
        lookups = [c for c in client.calls if c['operation'] == 'spot_signed:GET:/api/v3/orderList']
        self.assertEqual(len(lookups), 3)
        self.assertEqual(_lists(client), [])

    def test_duplicate_id_rejection_keeps_polling(self):
        # An HTTP resend of a POST that succeeded is rejected as a duplicate:
        # the list exists even if not visible yet, so poll like a timeout.
        client = _client()
        client.state.queue_error('spot_signed:POST:/api/v3/order/oco',
                                 FakeBinanceError('Order list client order ID already used.', code=-2010, status=400))
        with self.assertRaises(FakeBinanceError) as caught:
            self.place(client)
        lookups = [c for c in client.calls if c['operation'] == 'spot_signed:GET:/api/v3/orderList']
        self.assertEqual(len(lookups), 3)
        self.assertTrue(caught.exception.protective_list_client_id.startswith('pol_'))

    def test_failed_lookup_falls_back_to_open_lists(self):
        # F-29: the direct lookup failed but the sent list is open: use it.
        client = _client()
        error = FakeBinanceError('Service unavailable', code=-1001, status=503)
        with _lose_response(client, error), \
             patch.object(order_idempotency, 'find_order_list', side_effect=RuntimeError('lookup down')):
            result = self.place(client)
        self.assertEqual(result['orderListId'], _lists(client)[0]['orderListId'])
        self.assertEqual(len(_lists(client)), 1)

    def test_every_lookup_failing_keeps_the_original_error_and_flags_it(self):
        client = _client()
        error = FakeBinanceError('Service unavailable', code=-1001, status=503)
        with _lose_response(client, error), \
             patch.object(order_idempotency, 'find_order_list', side_effect=RuntimeError('lookup down')), \
             patch.object(order_idempotency, '_find_open_list', return_value=(None, False)):
            with self.assertRaises(FakeBinanceError) as caught:
                self.place(client)
        self.assertIs(caught.exception, error)
        self.assertTrue(caught.exception.protective_outcome_unknown)

    def test_list_absent_from_readable_open_lists_is_not_unknown(self):
        # The open lists were read and the sent list is not live: not unknown.
        client = _client()
        error = FakeBinanceError('Service unavailable', code=-1001, status=503)
        with patch.object(client, 'spot_signed', wraps=client.spot_signed) as signed, \
             patch.object(order_idempotency, 'find_order_list', side_effect=RuntimeError('lookup down')):
            def _post_fails(method, path, params=None):
                if method == 'POST':
                    raise error
                if path == '/api/v3/openOrderList':
                    return []
                raise AssertionError(path)
            signed.side_effect = _post_fails
            with self.assertRaises(FakeBinanceError) as caught:
                self.place(client)
        self.assertFalse(caught.exception.protective_outcome_unknown)

    def test_explicit_rejection_is_not_unknown_even_if_lookups_fail(self):
        # A 4xx rejection did not create the list (audit F-30).
        client = _client()
        error = FakeBinanceError('Filter failure: PRICE_FILTER', code=-1013, status=400)
        with _lose_response(client, error), \
             patch.object(order_idempotency, 'find_order_list', side_effect=RuntimeError('lookup down')), \
             patch.object(order_idempotency, '_find_open_list', return_value=(None, False)):
            with self.assertRaises(FakeBinanceError) as caught:
                self.place(client)
        self.assertFalse(caught.exception.protective_outcome_unknown)

    def test_confirmed_absence_is_not_flagged_unknown(self):
        client = _client()
        client.state.set_balance('ETH', '0')
        with self.assertRaises(FakeBinanceError) as caught:
            self.place(client)
        self.assertFalse(caught.exception.protective_outcome_unknown)


class OpenLongProtectiveOcoTests(unittest.TestCase):
    """Entry flow end to end on the fake exchange (same harness as F-03)."""

    def run_long(self, client):
        from contextlib import ExitStack
        import longs
        import test_order_idempotency as harness
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(longs, 'BINANCE', client))
        stack.enter_context(patch.object(longs.config, 'DRY_RUN', False))
        stack.enter_context(patch.object(longs.utils, 'get_spot_risk_pct', return_value=.1))
        stack.enter_context(patch.object(longs.utils, 'get_spot_capital_per_position', return_value=10))
        stack.enter_context(patch.object(longs.utils, 'validate_position_capacity', return_value=(True, '', 0, 2)))
        stack.enter_context(patch.object(longs.capital_manager, 'validate_spot_order', return_value=(True, '', {})))
        stack.enter_context(patch.object(longs.decision_timeline, 'record_signal_evaluated'))
        stack.enter_context(patch.object(longs.decision_timeline, 'record_order_event'))
        stack.enter_context(patch.object(longs.decision_timeline, 'record_protection_event'))
        stack.enter_context(patch.object(longs.time, 'sleep'))
        stack.enter_context(patch.object(order_idempotency.time, 'sleep'))
        self.emergency = stack.enter_context(patch('entry_spot_recovery.submit_entry_emergency_sell'))
        return longs.open_long(harness.CANDIDATE, {'positions': []}, max_longs=2,
                               pre_entry_gate_result={'entry_allowed': True})

    def _client(self):
        import test_order_idempotency as harness
        return FakeBinanceClient(harness._state())

    def test_entry_with_lost_oco_response_keeps_the_oco_and_skips_emergency(self):
        client = self._client()
        with _lose_response(client, FakeBinanceError('Service unavailable', code=-1001, status=503)):
            position, message = self.run_long(client)
        self.assertIsNotNone(position, message)
        self.emergency.assert_not_called()
        self.assertEqual(len(_lists(client)), 1, 'exactly one OCO on the exchange')
        self.assertEqual(position['oco_order_list_id'], str(_lists(client)[0]['orderListId']))

    def test_entry_stores_full_cost_for_net_pnl(self):
        client = self._client()
        position, message = self.run_long(client)
        self.assertIsNotNone(position, message)
        buys = [o for o in client.state.orders.values()
                if o.get('side') == 'BUY' and o.get('type') == 'MARKET']
        self.assertEqual(1, len(buys))
        self.assertAlmostEqual(float(buys[0]['cummulativeQuoteQty']), position['entry_cost_usdt'])
        self.assertEqual(position['quantity'], position['entry_managed_qty'])

    def test_entry_adopts_its_own_oco_when_every_lookup_failed(self):
        client = self._client()
        with _lose_response(client, FakeBinanceError('Service unavailable', code=-1001, status=503)), \
             patch.object(order_idempotency, 'find_order_list', side_effect=RuntimeError('lookup down')):
            position, message = self.run_long(client)
        self.assertIsNotNone(position, message)
        self.emergency.assert_not_called()
        self.assertEqual(position['oco_order_list_id'], str(_lists(client)[0]['orderListId']))

    def test_entry_never_adopts_another_positions_oco(self):
        client = self._client()
        # Another position's live OCO on the same symbol (a bot-created pol_ list).
        client.state.set_balance(client_symbol().replace('USDT', ''), '1')
        foreign = dict(PARAMS, symbol=client_symbol(), quantity='1', price='12',
                       stopPrice='9', stopLimitPrice='8.99', listClientOrderId='pol_foreign_0')
        client.spot_signed('POST', '/api/v3/order/oco', foreign)
        before = len(_lists(client))
        with patch.object(order_idempotency, 'place_protective_oco',
                          side_effect=FakeBinanceError('rejected', code=-2010, status=400)):
            position, _ = self.run_long(client)
        self.assertNotEqual((position or {}).get('oco_order_list_id'),
                            str(_lists(client)[0]['orderListId']))
        self.assertEqual(len(_lists(client)), before)


def client_symbol():
    import test_order_idempotency as harness
    return harness.CANDIDATE['symbol']


if __name__ == '__main__':
    unittest.main()
