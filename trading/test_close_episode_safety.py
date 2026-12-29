#!/usr/bin/env python3
"""Offline regressions for SHORT/Guardian close follow-ups (audit F-15, F-21, F-22).

- F-22: a retried SHORT close uses the real (smaller) position size.
- F-21: close alerts are sent once per position episode, not every run.
- F-15: the Guardian books a native stop's real fill, not the mark price.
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
import sl_guardian
from test_guardian_short_close import OfflineFuturesClient, _short_state
from test_short_cycle_close import OfflineShortClient, _short


class ShortCloseResyncTests(unittest.TestCase):
    def _manage(self, client, pos):
        with patch.object(shorts, 'BINANCE', client), \
             patch.object(shorts.time, 'sleep'), \
             patch('utils.send_alert') as alert, \
             patch('utils.rearm_telegram_alert_event') as rearm, \
             patch('decision_timeline.record_guardian_event'), \
             patch('decision_timeline.record_order_event') as event:
            result = shorts.manage_short(pos, {'positions': [pos]})
        return result, alert, rearm, event

    def _close_quantities(self, client):
        return [c[2]['quantity'] for c in client.calls if c[0] == 'POST']

    def test_retry_after_partial_close_uses_the_real_size(self):
        # A previous close executed 0.6: the exchange holds 0.4 but state says 1.0.
        client = OfflineShortClient(position_amt='-0.4', executed_qty='0.4')
        pos = _short(entry_time=time.time() - 13 * 3600)
        (action, _, _), _, _, event = self._manage(client, pos)
        self.assertEqual(self._close_quantities(client), ['0.4'])
        self.assertEqual(pos['quantity'], 0.4)
        self.assertEqual(action, 'closed_manual')
        self.assertIn('short_quantity_resynced', [c.args[0] for c in event.call_args_list])

    def test_larger_real_size_is_never_closed(self):
        client = OfflineShortClient(position_amt='-3.0')
        pos = _short(entry_time=time.time() - 13 * 3600)
        self._manage(client, pos)
        self.assertEqual(self._close_quantities(client), ['1.0'])

    def test_unreadable_size_keeps_the_local_quantity(self):
        client = OfflineShortClient(position_amt=[None, None, None])
        pos = _short(entry_time=time.time() - 13 * 3600)
        self._manage(client, pos)
        self.assertEqual(self._close_quantities(client), ['1.0'])

    def test_failure_alerts_carry_a_stable_episode_key(self):
        client = OfflineShortClient(close_error=TimeoutError('simulated'))
        pos = _short(entry_time=time.time() - 13 * 3600)
        (action, _, _), alert, rearm, _ = self._manage(client, pos)
        self.assertEqual(action, 'close_failed')
        keys = {c.kwargs.get('event_key') for c in alert.call_args_list}
        self.assertEqual(keys, {'short_close:short_ETHUSDT_1'})
        rearm.assert_not_called()

    def test_confirmed_close_rearms_the_episode(self):
        client = OfflineShortClient()
        pos = _short(entry_time=time.time() - 13 * 3600)
        _, _, rearm, _ = self._manage(client, pos)
        rearm.assert_any_call('short_close:short_ETHUSDT_1')
        rearm.assert_any_call('short_close:short_ETHUSDT_1:unconfirmed')

    def test_unconfirmed_close_has_its_own_episode(self):
        # A partially filled close must not hide behind an earlier 'no enviado'.
        client = OfflineShortClient(order_status='NEW', executed_qty='0.3')
        pos = _short(entry_time=time.time() - 13 * 3600)
        (action, _, _), alert, _, _ = self._manage(client, pos)
        self.assertEqual(action, 'close_failed')
        keys = {c.kwargs.get('event_key') for c in alert.call_args_list}
        self.assertEqual(keys, {'short_close:short_ETHUSDT_1:unconfirmed'})

    def test_price_back_under_sl_rearms_the_episode(self):
        client = OfflineShortClient(price=100.0)
        pos = _short(sl_order_id='')
        _, _, rearm, _ = self._manage(client, pos)
        rearm.assert_any_call('short_close:short_ETHUSDT_1')

    def test_close_quantity_helper(self):
        client = OfflineShortClient(position_amt='-0.25')
        self.assertEqual(futures_close.close_quantity(client, 'ETHUSDT', 1.0), 0.25)
        client = OfflineShortClient(position_amt='0')
        self.assertEqual(futures_close.close_quantity(client, 'ETHUSDT', 1.0), 1.0)


class GuardianEpisodeTests(unittest.TestCase):
    def _alerts(self, client, state):
        import contextlib, io, json
        from unittest.mock import Mock
        saved, events = [], []
        self.analytics = Mock()
        self.details = []
        with patch.object(sl_guardian, 'BINANCE', client), \
             patch.object(sl_guardian, 'ANALYTICS', self.analytics), \
             patch.object(sl_guardian.time, 'sleep'), \
             patch('utils.load_state', return_value=state), \
             patch('utils.save_state', side_effect=lambda s: saved.append(json.loads(json.dumps(s)))), \
             patch('utils.send_alert') as alert, \
             patch('utils.rearm_telegram_alert_event') as rearm, \
             patch('decision_timeline.record_guardian_event',
                   side_effect=lambda event, *a, **k: (events.append(event),
                                                       self.details.append((event, k.get('details'))))), \
             contextlib.redirect_stdout(io.StringIO()):
            sl_guardian._run()
        return alert, rearm, saved, events

    def test_guardian_failure_alerts_are_keyed_per_position(self):
        client = OfflineFuturesClient(close_error=TimeoutError('simulated'))
        alert, rearm, _, _ = self._alerts(client, _short_state())
        keys = [c.kwargs.get('event_key') for c in alert.call_args_list]
        self.assertTrue(keys)
        self.assertTrue(all(k and k.startswith('guardian_sl:short_ETHUSDT_1') for k in keys), keys)

    def test_guardian_closes_only_the_real_smaller_size(self):
        client = OfflineFuturesClient(position_amt='-0.4', executed_qty='0.4')
        self._alerts(client, _short_state())
        posts = [c[2]['quantity'] for c in client.calls if c[0] == 'POST']
        self.assertEqual(posts, ['0.4'])

    def test_native_stop_cleanup_books_the_real_fill(self):
        # The native STOP_MARKET (id 111) already closed the SHORT at 110; the
        # mark price is now 112. PnL must use 110 (audit F-15).
        client = OfflineFuturesClient(price=112.0, position_amt='0')
        _, _, saved, events = self._alerts(client, _short_state())
        self.assertIn('guardian_state_cleanup', events)
        expected = round(futures_close.short_pnl(100.0, 110.0, 1.0), 4)
        self.assertEqual(saved[-1]['total_pnl_usdt'], expected)
        self.assertEqual(self.analytics.log_trade_close.call_args.kwargs['exit_reason'], 'SL')

    def test_software_close_keeps_the_guardian_reason(self):
        client = OfflineFuturesClient()
        self._alerts(client, _short_state())
        self.assertEqual(self.analytics.log_trade_close.call_args.kwargs['exit_reason'], 'GUARDIAN_SL')

    def test_guardian_stops_count_as_stops_in_statistics(self):
        import analytics_engine
        self.assertEqual(analytics_engine._diagnostic_exit_reason('GUARDIAN_SL'), 'SL')

    def test_unreadable_size_with_filled_native_stop_cleans_up(self):
        # positionRisk unusable but the native stop is FILLED: no resend (review of F-15).
        client = OfflineFuturesClient(price=112.0, position_amt=None)
        _, _, saved, events = self._alerts(client, _short_state())
        self.assertIn('guardian_state_cleanup', events)
        self.assertEqual([c for c in client.calls if c[0] == 'POST'], [])
        self.assertEqual(saved[-1]['positions'], [])

    def test_failed_close_event_records_the_quantity_sent(self):
        client = OfflineFuturesClient(position_amt='-0.4', close_error=TimeoutError('simulated'))
        self._alerts(client, _short_state())
        failed = [d for e, d in self.details if e == 'guardian_close_failed']
        self.assertEqual(failed[0]['quantity'], 0.4)
        self.assertEqual(failed[0]['local_quantity'], 1.0)

    def test_guardian_keeps_unconfirmed_close_ids(self):
        # F-28: an unconfirmed Guardian close is persisted for later booking.
        client = OfflineFuturesClient(order_status='NEW', executed_qty='0.3')
        state = _short_state()
        state['positions'][0]['sl_order_id'] = ''
        _, _, saved, _ = self._alerts(client, state)
        self.assertEqual(saved[-1]['positions'][0][futures_close.UNCONFIRMED_CLOSES_KEY], [9001])

    def test_guardian_native_stop_cleanup_books_earlier_close(self):
        # F-28: a partial earlier close plus a native stop fill both count.
        class _Client(OfflineFuturesClient):
            def fut_signed(self, method, path, params=None):
                if method == 'GET' and path == '/fapi/v1/order':
                    self.calls.append((method, path, dict(params or {})))
                    if int(params['orderId']) == 5000:
                        return {'orderId': 5000, 'status': 'FILLED', 'executedQty': '0.6', 'avgPrice': '101'}
                    return {'orderId': 111, 'status': 'FILLED', 'executedQty': '0.4', 'avgPrice': '106'}
                return super().fut_signed(method, path, params)

        state = _short_state()
        state['positions'][0][futures_close.UNCONFIRMED_CLOSES_KEY] = [5000]
        _, _, saved, _ = self._alerts(_Client(position_amt='0'), state)
        expected = futures_close.short_pnl(100.0, 101.0, 0.6) + futures_close.short_pnl(100.0, 106.0, 0.4)
        self.assertEqual(saved[-1]['positions'], [])
        self.assertAlmostEqual(saved[-1]['total_pnl_usdt'], expected, places=6)

    def test_recovered_price_rearms_the_episode(self):
        client = OfflineFuturesClient(price=101.0)
        _, rearm, _, _ = self._alerts(client, _short_state())
        rearm.assert_any_call('guardian_sl:short_ETHUSDT_1')



class _OrderBook(OfflineShortClient):
    """Per-order fills: each close POST gets its own id and response."""

    def __init__(self, fills, **kwargs):
        super().__init__(**kwargs)
        self.fills = list(fills)   # (status, executedQty, avgPrice) per POST, in order
        self.orders = {}
        self.next_id = 9001

    def fut_signed(self, method, path, params=None):
        params = dict(params or {})
        if method == 'POST' and path == '/fapi/v1/order':
            self.calls.append((method, path, params))
            order_id = self.next_id
            self.next_id += 1
            status, executed, price = self.fills.pop(0)
            self.orders[order_id] = {'orderId': order_id, 'status': status,
                                     'executedQty': executed, 'avgPrice': price}
            return {'orderId': order_id}
        if method == 'GET' and path == '/fapi/v1/order' and params.get('orderId') in self.orders:
            self.calls.append((method, path, params))
            return dict(self.orders[params['orderId']])
        if method == 'GET' and path == '/fapi/v1/order' and params.get('orderId') != 111:
            raise TimeoutError('unknown order lookup failed')
        return super().fut_signed(method, path, params)


class EarlierCloseBookingTests(unittest.TestCase):
    """F-28: a retry at the real size books what the earlier close executed."""

    def _manage(self, client, pos, events):
        with patch.object(shorts, 'BINANCE', client), \
             patch.object(shorts.time, 'sleep'), \
             patch('utils.send_alert'), \
             patch('utils.rearm_telegram_alert_event'), \
             patch('decision_timeline.record_guardian_event'), \
             patch('decision_timeline.record_order_event',
                   side_effect=lambda event, *a, **k: events.append((event, k.get('details')))):
            return shorts.manage_short(pos, {'positions': [pos]})

    def test_retry_books_the_earlier_partial_close(self):
        client = _OrderBook([('PARTIALLY_FILLED', '0.6', '101'), ('FILLED', '0.4', '102')],
                            position_amt=['-1.0', '-0.4'])
        pos = _short(entry_time=time.time() - 13 * 3600)
        events = []
        first = self._manage(client, pos, events)
        self.assertEqual(first[0], 'close_failed')
        self.assertEqual(pos[futures_close.UNCONFIRMED_CLOSES_KEY], [9001])
        action, _, pnl = self._manage(client, pos, events)
        self.assertEqual(action, 'closed_manual')
        expected = futures_close.short_pnl(100.0, 101.0, 0.6) + futures_close.short_pnl(100.0, 102.0, 0.4)
        self.assertAlmostEqual(pnl, expected, places=8)
        self.assertNotIn(futures_close.UNCONFIRMED_CLOSES_KEY, pos)
        self.assertIn('short_earlier_close_booked', [e for e, _ in events])

    def test_unreadable_earlier_order_is_reported(self):
        client = _OrderBook([('FILLED', '1.0', '102')])
        pos = _short(entry_time=time.time() - 13 * 3600)
        pos[futures_close.UNCONFIRMED_CLOSES_KEY] = [4242]  # lookup will fail
        events = []
        action, _, pnl = self._manage(client, pos, events)
        self.assertEqual(action, 'closed_manual')
        booked = [d for e, d in events if e == 'short_earlier_close_booked']
        self.assertEqual(booked[0]['unresolved_order_ids'], ['4242'])
        self.assertAlmostEqual(pnl, futures_close.short_pnl(100.0, 102.0, 1.0), places=8)

    def test_flat_position_books_earlier_close_and_only_the_rest_at_mark(self):
        import config
        client = _OrderBook([], position_amt=['0', '0'], price=98.0)
        client.orders[5000] = {'orderId': 5000, 'status': 'FILLED', 'executedQty': '0.6', 'avgPrice': '101'}
        pos = _short()
        pos[futures_close.UNCONFIRMED_CLOSES_KEY] = [5000]
        events = []
        action, _, pnl = self._manage(client, pos, events)
        self.assertEqual(action, 'closed_tp')
        expected = (futures_close.short_pnl(100.0, 101.0, 0.6)
                    + (100.0 - 98.0) * 0.4 - (100.0 + 98.0) * 0.4 * config.FUTURES_FEE_RATE)
        self.assertAlmostEqual(pnl, expected, places=8)
        self.assertNotIn(futures_close.UNCONFIRMED_CLOSES_KEY, pos)
        self.assertIn('short_earlier_close_booked', [e for e, _ in events])


if __name__ == '__main__':
    unittest.main()
