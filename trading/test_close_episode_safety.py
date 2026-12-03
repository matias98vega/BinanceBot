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
        self.details = []
        with patch.object(sl_guardian, 'BINANCE', client), \
             patch.object(sl_guardian, 'ANALYTICS', Mock()), \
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

    def test_recovered_price_rearms_the_episode(self):
        client = OfflineFuturesClient(price=101.0)
        _, rearm, _, _ = self._alerts(client, _short_state())
        rearm.assert_any_call('guardian_sl:short_ETHUSDT_1')


if __name__ == '__main__':
    unittest.main()
