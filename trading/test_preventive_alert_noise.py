#!/usr/bin/env python3
"""Preventive BTC alerts: one when an episode closes positions, one when it ends."""

import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault('BINANCE_API_KEY', 'test')
os.environ.setdefault('BINANCE_API_SECRET', 'test')

from orchestration import cycle_runner

LONG = cycle_runner.PREVENTIVE_BTC_FALL_CLOSE_LONGS_EVENT
SHORT = cycle_runner.PREVENTIVE_BTC_RISE_CLOSE_SHORTS_EVENT


class PreventiveAlertNoiseTests(unittest.TestCase):
    def _sync(self, close_shorts, close_longs, positions, change, active=False, rearmed=False):
        with patch.object(cycle_runner.utils, 'send_alert') as send, \
             patch.object(cycle_runner.utils, 'alert_episode_notified', return_value=active), \
             patch.object(cycle_runner.utils, 'rearm_telegram_alert_event', return_value=rearmed) as rearm:
            cycle_runner.sync_preventive_telegram_alert(
                close_shorts, close_longs, 'BTC -4.4% en 4h — cierre preventivo de LONGS',
                positions=positions, change_4h=change)
        return send, rearm

    def test_no_long_open_sends_nothing(self):
        send, _ = self._sync(False, True, [{'direction': 'short', 'symbol': 'X'}], -4.4)
        send.assert_not_called()

    def test_open_longs_alert_with_count(self):
        send, _ = self._sync(False, True, [{'direction': 'long'}, {'direction': 'long'}], -4.4)
        send.assert_called_once()
        self.assertIn('(2 abiertas)', send.call_args.args[0])
        self.assertEqual(LONG, send.call_args.kwargs['event_key'])

    def test_active_episode_sends_nothing_on_any_channel(self):
        send, _ = self._sync(False, True, [{'direction': 'long'}], -4.6, active=True)
        send.assert_not_called()

    def test_inside_pause_band_does_not_end_episode(self):
        _, rearm = self._sync(False, False, [], -2.5)
        self.assertNotIn(LONG, [c.args[0] for c in rearm.call_args_list])

    def test_episode_ends_once_with_notice(self):
        send, rearm = self._sync(False, False, [], -1.8, rearmed=True)
        rearm.assert_any_call(LONG)
        notices = [c.args[0] for c in send.call_args_list]
        self.assertTrue(any('Terminó el cierre preventivo de LONGS' in n for n in notices))
        self.assertTrue(all('event_key' not in c.kwargs for c in send.call_args_list))

    def test_no_end_notice_without_active_episode(self):
        send, _ = self._sync(False, False, [], 0.5, rearmed=False)
        send.assert_not_called()

    def test_short_side_band(self):
        _, rearm = self._sync(False, False, [], 2.5)
        self.assertNotIn(SHORT, [c.args[0] for c in rearm.call_args_list])
        send, rearm = self._sync(False, False, [], 1.9, rearmed=True)
        rearm.assert_any_call(SHORT)
        self.assertTrue(any('SHORTS' in c.args[0] for c in send.call_args_list))

    def test_opposite_extreme_does_not_end_episode(self):
        _, rearm = self._sync(False, False, [], -3.0)
        self.assertNotIn(SHORT, [c.args[0] for c in rearm.call_args_list])

    def test_missing_btc_data_never_rearms(self):
        send, rearm = self._sync(False, False, [], None)
        rearm.assert_not_called()
        send.assert_not_called()

    def test_legacy_call_keeps_previous_behavior(self):
        with patch.object(cycle_runner.utils, 'send_alert') as send, \
             patch.object(cycle_runner.utils, 'rearm_telegram_alert_event') as rearm:
            cycle_runner.sync_preventive_telegram_alert(False, True, 'fixture')
        send.assert_called_once_with('fixture', event_key=LONG)
        rearm.assert_called_once_with(SHORT)


class CallSiteTest(unittest.TestCase):
    """run() must not rearm on the BTC error placeholder (change_4h=0) and
    must not count positions the preventive close skips."""

    def test_call_site_guards(self):
        import inspect
        src = inspect.getsource(cycle_runner.CycleRunner.run)
        call = src[src.index('sync_preventive_telegram_alert('):]
        call = call[:call.index('\n\n') if '\n\n' in call else len(call)]
        self.assertIn('None if btc_unavailable', call)
        self.assertIn('recovery_deferred_positions', call)
        self.assertLess(src.index('recovery_deferred_positions.add'),
                        src.index('sync_preventive_telegram_alert('))


class EpisodeStateTests(unittest.TestCase):
    """openclaw keeps its retry until it delivered once in the episode."""

    def test_notified_requires_openclaw_delivery(self):
        import tempfile, json, telegram_alerts
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'state.json')
            with patch.object(telegram_alerts, 'ALERT_STATE_FILE', path):
                with open(path, 'w') as f:
                    json.dump({'event_conditions': {LONG: {'active': True}}}, f)
                self.assertFalse(cycle_runner.utils.alert_episode_notified(LONG))
                telegram_alerts.record_openclaw_delivered(LONG, 'msg')
                self.assertTrue(cycle_runner.utils.alert_episode_notified(LONG))
                telegram_alerts.rearm_alert_event(LONG)
                self.assertFalse(cycle_runner.utils.alert_episode_notified(LONG))

if __name__ == '__main__':
    unittest.main()
