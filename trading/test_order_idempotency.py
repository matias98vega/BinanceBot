#!/usr/bin/env python3
"""Offline regressions for idempotent entry orders (audit F-03).

A MARKET entry whose POST times out (or gets a 5xx) may already be executed.
The bot must look the order up by its client id before resending, so a lost
response never opens a second position.
"""

import http.client
import io
import json
import os
import socket
import sys
import unittest
import urllib.error
import urllib.request
from contextlib import ExitStack
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault('BINANCE_API_KEY', 'test')
os.environ.setdefault('BINANCE_API_SECRET', 'test')

import longs
import order_idempotency
import shorts
import utils
from testing.fake_binance_client import FakeBinanceClient, FakeBinanceError
from testing.fake_exchange_state import FakeExchangeState

SYMBOL = 'XMRUSDT'
CANDIDATE = {'symbol': SYMBOL, 'sl': 90, 'tp': 110, 'atr': 2, 'score': 8, 'reasons': [],
             'price': 10, 'rsi': 60}


class ExecuteThenFail(FakeBinanceClient):
    """Executes the POST on the fake exchange, then loses the response."""

    def __init__(self, state, fail_path, error, lookup_error=None):
        super().__init__(state)
        self.fail_path = fail_path
        self.error = error
        self.lookup_error = lookup_error
        self.failed = False

    def _maybe_fail(self, method, path, params, call):
        if method == 'GET' and self.lookup_error is not None and 'origClientOrderId' in (params or {}):
            raise self.lookup_error
        result = call()
        if method == 'POST' and path == self.fail_path and not self.failed:
            self.failed = True
            raise self.error
        return result

    def spot_signed(self, method, path, params=None):
        return self._maybe_fail(method.upper(), path, params,
                                lambda: FakeBinanceClient.spot_signed(self, method, path, params))

    def futures_signed(self, method, path, params=None):
        return self._maybe_fail(method.upper(), path, params,
                                lambda: FakeBinanceClient.futures_signed(self, method, path, params))
    fut_signed = futures_signed


class DelayedVisibility(ExecuteThenFail):
    """Executes the first POST, loses its response and hides it for N lookups."""

    def __init__(self, state, fail_path, hidden_lookups):
        super().__init__(state, fail_path, socket.timeout('timed out'))
        self.hidden_lookups = hidden_lookups

    def _maybe_fail(self, method, path, params, call):
        if method == 'GET' and 'origClientOrderId' in (params or {}) and self.hidden_lookups > 0:
            self.hidden_lookups -= 1
            raise FakeBinanceError('Order does not exist.', -2013)
        return super()._maybe_fail(method, path, params, call)


def _state():
    state = FakeExchangeState()
    state.set_balance('USDT', 100)
    state.set_price(SYMBOL, 10)
    state.set_filters(SYMBOL, tick_size='.01', step_size='.001', min_qty='.001', min_notional='5')
    state.set_filters(SYMBOL, futures=True, tick_size='.01', step_size='.001', min_qty='.001', min_notional='5')
    state.set_spot_status(SYMBOL, 'TRADING')
    return state


def _posts(client, prefix):
    return [c for c in client.calls if c['operation'] == prefix]


class LongEntryIdempotencyTests(unittest.TestCase):
    def run_long(self, client):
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
        return longs.open_long(CANDIDATE, {'positions': []}, max_longs=2,
                               pre_entry_gate_result={'entry_allowed': True})

    def test_executed_buy_with_lost_response_is_not_resent(self):
        client = ExecuteThenFail(_state(), '/api/v3/order', socket.timeout('timed out'))
        position, message = self.run_long(client)

        buys = [c for c in _posts(client, 'spot_signed:POST:/api/v3/order')
                if c['payload']['params'].get('side') == 'BUY']
        self.assertEqual(1, len(buys), 'a second BUY would duplicate the position')
        self.assertIsNotNone(position, message)
        self.assertTrue(buys[0]['payload']['params']['newClientOrderId'].startswith('bel_'))

    def test_unknown_outcome_stops_without_resending(self):
        client = ExecuteThenFail(_state(), '/api/v3/order', socket.timeout('timed out'),
                                 lookup_error=socket.timeout('lookup timed out'))
        position, message = self.run_long(client)

        buys = [c for c in _posts(client, 'spot_signed:POST:/api/v3/order')
                if c['payload']['params'].get('side') == 'BUY']
        self.assertEqual(1, len(buys))
        self.assertIsNone(position)
        self.assertIn('URGENTE', message)

    def test_late_visible_buy_is_found_before_resend(self):
        # The first two lookups say "does not exist"; the re-check right before
        # the resend finds the executed order, so no second BUY is sent.
        client = DelayedVisibility(_state(), '/api/v3/order', hidden_lookups=2)
        position, message = self.run_long(client)

        buys = [c for c in _posts(client, 'spot_signed:POST:/api/v3/order')
                if c['payload']['params'].get('side') == 'BUY']
        self.assertEqual(1, len(buys))
        self.assertIsNotNone(position, message)

    def test_truncated_response_after_fill_is_resolved_not_reported_as_failure(self):
        client = ExecuteThenFail(_state(), '/api/v3/order', http.client.IncompleteRead(b'{"orde'))
        position, message = self.run_long(client)

        buys = [c for c in _posts(client, 'spot_signed:POST:/api/v3/order')
                if c['payload']['params'].get('side') == 'BUY']
        self.assertEqual(1, len(buys))
        self.assertIsNotNone(position, message)

    def test_buy_never_placed_is_retried_once_with_new_client_id(self):
        client = FakeBinanceClient(_state())
        client.state.queue_error('spot_signed:POST:/api/v3/order', socket.timeout('timed out'))
        position, message = self.run_long(client)

        buys = [c['payload']['params'] for c in _posts(client, 'spot_signed:POST:/api/v3/order')
                if c['payload']['params'].get('side') == 'BUY']
        self.assertEqual(2, len(buys))
        self.assertNotEqual(buys[0]['newClientOrderId'], buys[1]['newClientOrderId'])
        self.assertIsNotNone(position, message)


class ShortEntryIdempotencyTests(unittest.TestCase):
    def run_short(self, client):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(shorts, 'BINANCE', client))
        stack.enter_context(patch.object(shorts.config, 'DRY_RUN', False))
        stack.enter_context(patch.object(shorts.utils, 'validate_position_capacity', return_value=(True, '', 0, 2)))
        stack.enter_context(patch.object(shorts.utils, 'get_futures_notional_per_position', return_value=10))
        stack.enter_context(patch.object(shorts.capital_manager, 'validate_futures_order', return_value=(True, '', {})))
        stack.enter_context(patch.object(shorts.decision_timeline, 'record_order_event'))
        stack.enter_context(patch.object(shorts.decision_timeline, 'record_protection_event'))
        stack.enter_context(patch.object(shorts.decision_timeline, 'record_signal_evaluated'))
        stack.enter_context(patch.object(shorts.utils, 'send_alert'))
        stack.enter_context(patch.object(shorts.time, 'sleep'))
        stack.enter_context(patch.object(order_idempotency.time, 'sleep'))
        return shorts.open_short(CANDIDATE, {'positions': []}, max_shorts=2,
                                 pre_entry_gate_result={'entry_allowed': True})

    @staticmethod
    def _sells(client):
        return [c['payload']['params'] for c in _posts(client, 'futures_signed:POST:/fapi/v1/order')
                if c['payload']['params'].get('side') == 'SELL' and c['payload']['params'].get('type') == 'MARKET']

    def test_executed_sell_with_lost_response_is_not_resent(self):
        client = ExecuteThenFail(_state(), '/fapi/v1/order', socket.timeout('timed out'))
        position, message = self.run_short(client)

        self.assertEqual(1, len(self._sells(client)), 'a second SELL would double the short')
        self.assertIsNotNone(position, message)
        self.assertEqual(client.state.futures_positions[SYMBOL]['positionAmt'] * -1, position['quantity'])

    def test_unknown_outcome_stops_without_resending(self):
        client = ExecuteThenFail(_state(), '/fapi/v1/order', socket.timeout('timed out'),
                                 lookup_error=socket.timeout('lookup timed out'))
        position, message = self.run_short(client)

        self.assertEqual(1, len(self._sells(client)))
        self.assertIsNone(position)
        self.assertIn('URGENTE', message)

    def test_late_visible_sell_is_found_before_resend(self):
        client = DelayedVisibility(_state(), '/fapi/v1/order', hidden_lookups=2)
        position, message = self.run_short(client)

        self.assertEqual(1, len(self._sells(client)))
        self.assertIsNotNone(position, message)

    def test_leverage_failure_blocks_the_entry(self):
        client = FakeBinanceClient(_state())
        client.state.queue_error('futures_signed:POST:/fapi/v1/leverage', FakeBinanceError('leverage rejected', -4028))
        position, message = self.run_short(client)

        self.assertIsNone(position)
        self.assertIn('leverage', message)
        self.assertEqual([], self._sells(client))

    def test_sell_never_placed_is_retried_with_new_client_id(self):
        client = FakeBinanceClient(_state())
        client.state.queue_error('futures_signed:POST:/fapi/v1/order', socket.timeout('timed out'))
        position, message = self.run_short(client)

        sells = self._sells(client)
        self.assertEqual(2, len(sells))
        self.assertNotEqual(sells[0]['newClientOrderId'], sells[1]['newClientOrderId'])
        self.assertIsNotNone(position, message)


class ResolveAmbiguousTests(unittest.TestCase):
    def test_absent_requires_two_consecutive_reads(self):
        answers = [FakeBinanceError('Order does not exist.', -2013), {'status': 'FILLED', 'executedQty': '1'}]

        def lookup(_params):
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        status, order = order_idempotency.resolve_ambiguous(lookup, 'id', sleep=lambda _s: None)
        self.assertEqual(order_idempotency.EXECUTED, status)

    def test_absent_twice_is_absent(self):
        def lookup(_params):
            raise FakeBinanceError('Order does not exist.', -2013)

        status, _ = order_idempotency.resolve_ambiguous(lookup, 'id', sleep=lambda _s: None)
        self.assertEqual(order_idempotency.ABSENT, status)

    def test_real_http_error_body_code_is_parsed(self):
        body = b'{"code":-2013,"msg":"Order does not exist."}'
        error = urllib.error.HTTPError('https://x/api/v3/order', 400, 'Bad Request', {}, io.BytesIO(body))
        error.binance_body = body.decode()

        def lookup(_params):
            raise error

        status, _ = order_idempotency.resolve_ambiguous(lookup, 'id', sleep=lambda _s: None)
        self.assertEqual(order_idempotency.ABSENT, status)

    def test_partial_fill_keeps_polling_until_terminal(self):
        answers = [{'status': 'PARTIALLY_FILLED', 'executedQty': '0.4'},
                   {'status': 'FILLED', 'executedQty': '1'}]
        status, order = order_idempotency.resolve_ambiguous(lambda _p: answers.pop(0), 'id', sleep=lambda _s: None)
        self.assertEqual(order_idempotency.EXECUTED, status)
        self.assertEqual('1', order['executedQty'])

    def test_partial_fill_that_never_settles_is_unknown(self):
        status, _ = order_idempotency.resolve_ambiguous(
            lambda _p: {'status': 'PARTIALLY_FILLED', 'executedQty': '0.4'}, 'id', sleep=lambda _s: None)
        self.assertEqual(order_idempotency.UNKNOWN, status)

    def test_errors_without_evidence_are_unknown(self):
        def lookup(_params):
            raise socket.timeout('x')

        status, _ = order_idempotency.resolve_ambiguous(lookup, 'id', sleep=lambda _s: None)
        self.assertEqual(order_idempotency.UNKNOWN, status)

    def test_client_order_id_is_binance_safe_and_unique(self):
        a = order_idempotency.client_order_id('bel', 'BTCUSDT', '1700000000000', 1)
        b = order_idempotency.client_order_id('bel', 'BTCUSDT', '1700000000000', 2)
        self.assertNotEqual(a, b)
        self.assertLessEqual(len(a), 36)
        self.assertRegex(a, r'^[A-Za-z0-9_]+$')

    def test_ambiguity_classification(self):
        def http_error(status):
            return urllib.error.HTTPError('https://x', status, 'x', {}, io.BytesIO(b''))

        self.assertTrue(order_idempotency.is_ambiguous_post_error(socket.timeout('x')))
        self.assertTrue(order_idempotency.is_ambiguous_post_error(urllib.error.URLError('reset')))
        self.assertTrue(order_idempotency.is_ambiguous_post_error(http_error(503)))
        self.assertFalse(order_idempotency.is_ambiguous_post_error(http_error(400)))
        self.assertFalse(order_idempotency.is_ambiguous_post_error(http_error(429)))
        self.assertFalse(order_idempotency.is_ambiguous_post_error(FakeBinanceError('insufficient', -2010)))
        self.assertTrue(order_idempotency.is_ambiguous_post_error(http.client.IncompleteRead(b'x')))
        self.assertTrue(order_idempotency.is_ambiguous_post_error(json.JSONDecodeError('x', 'doc', 0)))


class HttpLayerResendTests(unittest.TestCase):
    def _count_attempts(self, request, error):
        calls = []

        def fake_urlopen(req, timeout=10):
            calls.append(req)
            raise error

        with patch.object(urllib.request, 'urlopen', side_effect=fake_urlopen), \
             patch.object(utils.time, 'sleep'):
            with self.assertRaises(Exception):
                utils._urlopen(request)
        return len(calls)

    def _post(self, url, body):
        return urllib.request.Request(url, data=body.encode(), method='POST')

    def test_order_and_transfer_posts_are_never_resent(self):
        for url, body in (
            ('https://api.binance.com/api/v3/order', 'symbol=BTCUSDT&side=BUY&type=MARKET'),
            ('https://api.binance.com/api/v3/order', 'type=MARKET&side=buy&symbol=BTCUSDT'),
            ('https://fapi.binance.com/fapi/v1/order', 'symbol=BTCUSDT&side=SELL&type=MARKET'),
            ('https://api.binance.com/sapi/v1/asset/transfer', 'type=MAIN_UMFUTURE&amount=10'),
        ):
            with self.subTest(url=url):
                self.assertEqual(1, self._count_attempts(self._post(url, body), socket.timeout('x')))

    def test_protective_exit_and_get_requests_keep_retrying(self):
        reduce_only = self._post('https://fapi.binance.com/fapi/v1/order',
                                 'symbol=BTCUSDT&side=BUY&type=STOP_MARKET&reduceOnly=true')
        self.assertEqual(utils.config.NET_RETRIES, self._count_attempts(reduce_only, socket.timeout('x')))
        spot_sell = self._post('https://api.binance.com/api/v3/order', 'symbol=BTCUSDT&side=SELL&type=MARKET')
        self.assertEqual(utils.config.NET_RETRIES, self._count_attempts(spot_sell, socket.timeout('x')))
        oco = self._post('https://api.binance.com/api/v3/order/oco', 'symbol=BTCUSDT&side=SELL')
        self.assertEqual(utils.config.NET_RETRIES, self._count_attempts(oco, socket.timeout('x')))
        self.assertEqual(utils.config.NET_RETRIES,
                         self._count_attempts('https://api.binance.com/api/v3/ticker/price', socket.timeout('x')))


if __name__ == '__main__':
    unittest.main()
