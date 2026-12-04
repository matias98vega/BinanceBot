#!/usr/bin/env python3
"""Preventive BTC alerts: only with something to close, with hysteresis."""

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
    def _sync(self, close_shorts, close_longs, positions, change):
        with patch.object(cycle_runner.utils, 'send_alert') as send, \
             patch.object(cycle_runner.utils, 'rearm_telegram_alert_event') as rearm:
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

    def test_hovering_near_threshold_does_not_rearm(self):
        _, rearm = self._sync(False, False, [], -3.6)
        self.assertNotIn(((LONG,),), [c[:1] for c in rearm.call_args_list])
        rearm.assert_called_once_with(SHORT)  # far from the pump threshold

    def test_clear_recovery_rearms(self):
        _, rearm = self._sync(False, False, [], -2.4)
        rearm.assert_any_call(LONG)

    def test_short_side_hysteresis(self):
        _, rearm = self._sync(False, False, [], 3.0)
        rearm.assert_called_once_with(LONG)
        _, rearm = self._sync(False, False, [], 2.4)
        rearm.assert_any_call(SHORT)

    def test_missing_btc_data_never_rearms(self):
        _, rearm = self._sync(False, False, [], None)
        rearm.assert_not_called()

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

if __name__ == '__main__':
    unittest.main()
