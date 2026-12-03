#!/usr/bin/env python3
"""Offline regressions for shared SL risk bookkeeping (audit F-10, F-14)."""

import contextlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, os.path.dirname(__file__))

import market
import risk_bookkeeping
import sl_guardian
from test_guardian_short_close import OfflineFuturesClient, _short_state


class _TempBlacklist(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.blacklist_file = os.path.join(tmp.name, 'blacklist_dynamic.json')
        for patcher in (patch.object(market, '_DYNAMIC_BL_FILE', self.blacklist_file),
                        patch.object(risk_bookkeeping.config, 'BLACKLIST_SYMBOLS', set()),
                        patch('utils.send_alert'),
                        patch('utils.add_cooldown'),
                        patch('utils.remove_cooldown')):
            patcher.start()
            self.addCleanup(patcher.stop)

    def persisted(self):
        try:
            with open(self.blacklist_file, encoding='utf-8') as handle:
                return json.load(handle)['symbols']
        except FileNotFoundError:
            return []


class RecordStopLossTests(_TempBlacklist):
    def test_full_sl_updates_every_counter(self):
        state = {}
        risk_bookkeeping.record_stop_loss(state, 'AAAUSDT', had_partial=False, now=1000)
        self.assertEqual(state['consec_sl'], 1)
        self.assertEqual(state['last_sl_time'], 1000)
        self.assertEqual(state['skip_next_cycles'], 2)
        self.assertEqual(state['sl_history_by_symbol'], {'AAAUSDT': [1000]})

    def test_breakeven_half_after_partial_is_not_a_consecutive_sl(self):
        state = {'consec_sl': 1}
        risk_bookkeeping.record_stop_loss(state, 'AAAUSDT', had_partial=True, now=1000)
        self.assertEqual(state['consec_sl'], 1)
        self.assertNotIn('skip_next_cycles', state)
        self.assertNotIn('sl_history_by_symbol', state)

    def test_third_sl_in_five_days_persists_the_blacklist(self):
        # F-10: before, the symbol lived only in memory and was lost next run.
        now = int(time.time())
        state = {'sl_history_by_symbol': {'AAAUSDT': [now - 3600, now - 7200]}}
        risk_bookkeeping.record_stop_loss(state, 'AAAUSDT', had_partial=False, now=now)
        self.assertIn('AAAUSDT', risk_bookkeeping.config.BLACKLIST_SYMBOLS)
        self.assertEqual(self.persisted(), ['AAAUSDT'])

    def test_old_sls_do_not_count(self):
        now = int(time.time())
        old = now - risk_bookkeeping.SL_HISTORY_WINDOW_SECONDS - 10
        state = {'sl_history_by_symbol': {'AAAUSDT': [old, old]}}
        risk_bookkeeping.record_stop_loss(state, 'AAAUSDT', had_partial=False, now=now)
        self.assertEqual(self.persisted(), [])
        self.assertEqual(state['sl_history_by_symbol']['AAAUSDT'], [now])


class DailyLossLimitTests(unittest.TestCase):
    def test_breach_pauses_and_alerts_once(self):
        state = {'daily_pnl_usdt': -6.0}
        with patch('utils.send_alert') as alert:
            self.assertTrue(risk_bookkeeping.apply_daily_loss_limit(state, 100.0))
            self.assertTrue(risk_bookkeeping.apply_daily_loss_limit(state, 100.0))
        self.assertEqual(state['status'], 'paused')
        self.assertEqual(alert.call_count, 1)

    def test_unknown_start_capital_does_nothing(self):
        state = {'daily_pnl_usdt': -60.0}
        self.assertFalse(risk_bookkeeping.apply_daily_loss_limit(state, None))
        self.assertNotIn('status', state)


class RehabilitationTests(_TempBlacklist):
    def _write(self, *reasons):
        added = time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(time.time() - 72 * 3600))
        log = [{'symbol': 'AAAUSDT', 'reason': reason, 'added': added} for reason in reasons]
        with open(self.blacklist_file, 'w', encoding='utf-8') as handle:
            json.dump({'symbols': ['AAAUSDT'], 'log': log}, handle)

    def _review(self, sl_history):
        calm = [[0, 0, '100.1', '99.9', '100', 0]] * 48
        with patch.object(market.BINANCE, 'get_klines', return_value=calm):
            return market.review_dynamic_blacklist(sl_history)

    def test_sl_blacklist_stays_while_sls_are_recent(self):
        self._write(risk_bookkeeping.SL_BLACKLIST_REASON)
        now = time.time()
        self.assertEqual(self._review({'AAAUSDT': [now - 3600, now - 7200]}), [])
        self.assertEqual(self.persisted(), ['AAAUSDT'])

    def test_sl_blacklist_stays_without_history(self):
        self._write(risk_bookkeeping.SL_BLACKLIST_REASON)
        self.assertEqual(self._review(None), [])

    def test_volatility_entry_stays_while_sls_are_recent(self):
        # Listed for volatility first: _persist_blacklist added no SL entry.
        self._write('volatilidad extrema 5.0%/h')
        now = time.time()
        self.assertEqual(self._review({'AAAUSDT': [now - 3600, now - 7200, now - 9000]}), [])

    def test_volatility_entry_without_sls_is_rehabilitated(self):
        self._write('volatilidad extrema 5.0%/h')
        self.assertEqual(self._review(None), ['AAAUSDT'])

    def test_duplicate_log_entries_rehabilitate_once(self):
        self._write('volatilidad extrema 5.0%/h', 'rango 48h 61%')
        import utils
        with patch.object(utils, 'send_alert') as alert:
            self.assertEqual(self._review({}), ['AAAUSDT'])
        self.assertEqual(alert.call_count, 1)

    def test_sl_blacklist_is_rehabilitated_once_sls_age_out(self):
        self._write(risk_bookkeeping.SL_BLACKLIST_REASON)
        self.assertEqual(self._review({'AAAUSDT': []}), ['AAAUSDT'])
        self.assertEqual(self.persisted(), [])


class GuardianBookkeepingTests(_TempBlacklist):
    def _run(self, state):
        saved = []
        with patch.object(sl_guardian, 'BINANCE', OfflineFuturesClient(position_amt='-1.0')), \
             patch.object(sl_guardian, 'ANALYTICS', Mock()), \
             patch.object(sl_guardian.time, 'sleep'), \
             patch('utils.load_state', return_value=state), \
             patch('utils.save_state', side_effect=lambda s: saved.append(json.loads(json.dumps(s)))), \
             patch('utils.rearm_telegram_alert_event'), \
             patch('decision_timeline.record_guardian_event'), \
             contextlib.redirect_stdout(io.StringIO()):
            sl_guardian._run()
        return saved[-1]

    def test_guardian_sl_sets_post_sl_skip_and_history(self):
        # F-14: the Guardian now applies the cycle's SL rules.
        state = _short_state()
        state['positions'][0]['sl_order_id'] = ''
        saved = self._run(state)
        self.assertEqual(saved['positions'], [])
        self.assertEqual(saved['consec_sl'], 1)
        self.assertEqual(saved['skip_next_cycles'], 2)
        self.assertIn('ETHUSDT', saved['sl_history_by_symbol'])

    def test_guardian_breakeven_half_is_not_a_consecutive_sl(self):
        state = _short_state()
        state['positions'][0].update(sl_order_id='', partial_taken=True, partial_pnl=1.0)
        saved = self._run(state)
        self.assertEqual(saved['consec_sl'], 0)
        self.assertNotIn('skip_next_cycles', saved)

    def test_guardian_applies_the_daily_loss_limit(self):
        state = _short_state()
        state['positions'][0]['sl_order_id'] = ''
        state['daily_start_capital'] = 50.0
        state['daily_pnl_usdt'] = -2.0
        state['pnl_date'] = time.strftime('%Y-%m-%d', time.gmtime())
        saved = self._run(state)
        self.assertEqual(saved['status'], 'paused')

    def test_guardian_skips_the_limit_on_a_stale_day(self):
        # The cycle resets daily counters; yesterday's PnL must not pause today.
        state = _short_state()
        state['positions'][0]['sl_order_id'] = ''
        state.update(daily_start_capital=50.0, daily_pnl_usdt=-2.0, pnl_date='2000-01-01')
        saved = self._run(state)
        self.assertNotEqual(saved.get('status'), 'paused')


if __name__ == '__main__':
    unittest.main()
