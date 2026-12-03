#!/usr/bin/env python3
"""Offline tests for risk pauses (audit F-04) and missing BTC context (F-08).

During a risk pause the cycle must keep managing open positions (exits,
trailing, preventive closes) while opening nothing and moving no funds. A
failed BTC read must not be traded on as a 'neutral' market.
"""

import os
import sys
import tempfile
import time
import unittest
from contextlib import ExitStack
from unittest.mock import Mock, patch

sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault('BINANCE_API_KEY', 'test')
os.environ.setdefault('BINANCE_API_SECRET', 'test')

from orchestration import cycle_runner

BTC_OK = {'trend': 'neutral', 'btc_price': 100000, 'change_4h': 0, 'change_1h': 0}
BTC_ERROR = dict(BTC_OK, error='timeout')


def _long():
    return {'id': 'long_ETHUSDT_1', 'symbol': 'ETHUSDT', 'direction': 'long',
            'entry_price': 10.0, 'quantity': 1.0, 'sl': 9.0, 'tp': 12.0}


def _state(**overrides):
    state = {
        'status': 'active', 'positions': [], 'pnl_date': time.strftime('%Y-%m-%d', time.gmtime()),
        'last_bl_review': time.time(), 'total_pnl_usdt': 0.0, 'daily_pnl_usdt': 0.0, 'consec_sl': 0,
    }
    state.update(overrides)
    return state


class CycleRiskPathTests(unittest.TestCase):
    def _run(self, state, btc=BTC_OK):
        binance = Mock()
        binance.get_usdt_spot.return_value = 100.0
        binance.get_usdt_futures.return_value = 100.0
        binance.get_total_futures.return_value = 100.0
        binance.get_futures_summary.return_value = (100.0, 100.0, 0.0)
        binance.futures_account.return_value = {}
        binance.futures_position_risk.return_value = []
        runner = cycle_runner.CycleRunner(
            out_fn=Mock(), analytics=Mock(), binance=binance,
            safe_log_open_fn=Mock(), safe_log_close_fn=Mock(),
            safe_log_decision_snapshot_fn=Mock(), safe_persist_bot_state_fn=Mock(),
            audit_orphans_fn=Mock(), maybe_clean_dust_fn=Mock(),
            check_partial_long_fn=Mock(), check_partial_short_fn=Mock(), handle_close_fn=Mock(),
        )
        mocks = {}
        with ExitStack() as stack, tempfile.TemporaryDirectory() as tmp:
            stack.enter_context(patch.dict(os.environ, {'BINANCEBOT_DEPLOY_DRAIN_FLAG': os.path.join(tmp, 'none')}))
            stack.enter_context(patch('utils.load_state', return_value=state))
            stack.enter_context(patch('utils.save_state'))
            mocks['alert'] = stack.enter_context(patch('utils.send_alert'))
            stack.enter_context(patch('utils.log_analysis'))
            for name in ('record_cycle_start', 'record_cycle_end', 'record_event', 'record_signal_rejected'):
                stack.enter_context(patch(f'decision_timeline.{name}'))
            stack.enter_context(patch.object(cycle_runner.market, 'get_btc_context', return_value=dict(btc)))
            stack.enter_context(patch.object(cycle_runner.market, 'check_btc_momentum_close',
                                             return_value=(False, False, None)))
            stack.enter_context(patch.object(cycle_runner.market, 'reset_decision_candidates'))
            mocks['scan_longs'] = stack.enter_context(patch.object(
                cycle_runner.market, 'scan_longs', return_value=(None, {'MERCADO': 'offline'})))
            mocks['scan_shorts'] = stack.enter_context(patch.object(
                cycle_runner.market, 'scan_shorts', return_value=(None, {'MERCADO': 'offline'})))
            mocks['manage_long'] = stack.enter_context(patch.object(
                cycle_runner.longs, 'manage_long', return_value=('hold', 10.0, 0.0)))
            mocks['rebalance'] = stack.enter_context(patch.object(
                cycle_runner.rebalance, 'rebalance', return_value=(False, '')))
            stack.enter_context(patch.object(cycle_runner, 'sync_preventive_telegram_alert'))
            stack.enter_context(patch.object(cycle_runner.futures_residuals, 'has_unprotected_futures_risk',
                                             return_value=(False, '')))
            stack.enter_context(patch.object(cycle_runner.futures_reconciliation, 'collect_open_orders',
                                             return_value={}))
            for name in ('transition', 'cycle_completed', 'heartbeat'):
                stack.enter_context(patch.object(cycle_runner.operational_state, name))
            stack.enter_context(patch.object(cycle_runner.bot_state, 'persist_bot_state'))
            stack.enter_context(patch.object(cycle_runner.bot_state, 'load_bot_state', return_value={}))
            runner.run()
        return mocks

    def test_daily_pause_still_manages_open_positions(self):
        state = _state(status='paused', positions=[_long()])
        mocks = self._run(state)
        mocks['manage_long'].assert_called_once()
        mocks['scan_longs'].assert_not_called()
        mocks['scan_shorts'].assert_not_called()
        mocks['rebalance'].assert_not_called()

    def test_pause_without_positions_returns_early_as_before(self):
        mocks = self._run(_state(status='paused'))
        mocks['manage_long'].assert_not_called()
        mocks['rebalance'].assert_not_called()

    def test_active_circuit_breaker_manages_without_retriggering(self):
        # After the UTC daily reset the breaker keeps the bot paused through
        # pause_until with status 'active' and consec_sl reset to 0.
        until = int(time.time()) + 3600
        state = _state(pause_until=until, consec_sl=0, positions=[_long()])
        mocks = self._run(state)
        mocks['manage_long'].assert_called_once()
        mocks['scan_longs'].assert_not_called()
        self.assertEqual(state['pause_until'], until)

    def test_daily_pause_with_consecutive_sl_does_not_retrigger_breaker(self):
        state = _state(status='paused', consec_sl=5, positions=[_long()])
        mocks = self._run(state)
        self.assertNotIn('pause_until', state)
        self.assertFalse(any('circuit breaker' in str(c.args[0]).lower() for c in mocks['alert'].call_args_list))

    def test_daily_pause_is_not_lifted_by_an_expired_breaker(self):
        state = _state(status='paused', pause_until=int(time.time()) - 60, positions=[_long()])
        self._run(state)
        self.assertEqual(state['status'], 'paused')

    def test_breaker_trigger_with_positions_pauses_and_manages(self):
        state = _state(consec_sl=4, positions=[_long()])
        mocks = self._run(state)
        self.assertEqual(state['status'], 'paused')
        self.assertGreater(state['pause_until'], time.time())
        mocks['manage_long'].assert_called_once()
        mocks['scan_longs'].assert_not_called()

    def test_btc_context_failure_skips_entries_and_rebalance_but_manages(self):
        mocks = self._run(_state(positions=[_long()]), btc=BTC_ERROR)
        mocks['manage_long'].assert_called_once()
        mocks['scan_longs'].assert_not_called()
        mocks['scan_shorts'].assert_not_called()
        mocks['rebalance'].assert_not_called()

    def test_healthy_cycle_still_scans_and_rebalances(self):
        mocks = self._run(_state(positions=[_long()]))
        mocks['scan_longs'].assert_called_once()
        mocks['rebalance'].assert_called_once()


if __name__ == '__main__':
    unittest.main()
