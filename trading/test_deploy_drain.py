#!/usr/bin/env python3
"""Offline tests for the pre-deploy entry drain.

While ops/auto_deploy.sh waits for zero exposure it writes a flag file; the
cycle must then skip new entries (open positions are still managed) so the
bot drains and the deploy can run. A stale flag is ignored.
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

import deploy_drain
from orchestration import cycle_runner


class DrainStatusTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.flag = os.path.join(self.tmp.name, 'drain')

    def test_absent_flag_is_inactive(self):
        self.assertFalse(deploy_drain.drain_status(path=self.flag)['active'])

    def test_fresh_flag_is_active(self):
        open(self.flag, 'w').close()
        self.assertTrue(deploy_drain.drain_status(path=self.flag)['active'])

    def test_stale_flag_is_ignored(self):
        open(self.flag, 'w').close()
        old = time.time() - deploy_drain.MAX_AGE_SECONDS - 60
        os.utime(self.flag, (old, old))
        status = deploy_drain.drain_status(path=self.flag)
        self.assertFalse(status['active'])
        self.assertEqual('stale_flag_ignored', status['reason'])


class CycleDrainTests(unittest.TestCase):
    def _run_cycle(self, flag_path, gate_status=None, positions=None):
        binance = Mock()
        binance.get_usdt_spot.return_value = 100.0
        binance.get_usdt_futures.return_value = 100.0
        binance.get_total_futures.return_value = 100.0
        binance.get_futures_summary.return_value = (100.0, 100.0, 0.0)
        binance.futures_account.return_value = {}
        binance.futures_position_risk.return_value = []
        state = {
            'status': 'active', 'positions': [], 'pnl_date': time.strftime('%Y-%m-%d', time.gmtime()),
            'last_bl_review': time.time(), 'total_pnl_usdt': 0.0, 'daily_pnl_usdt': 0.0,
        }
        if gate_status:
            state['_last_pre_entry_gate'] = {'status': gate_status}
        if positions:
            state['positions'] = positions
        runner = cycle_runner.CycleRunner(
            out_fn=Mock(), analytics=Mock(), binance=binance,
            safe_log_open_fn=Mock(), safe_log_close_fn=Mock(),
            safe_log_decision_snapshot_fn=Mock(), safe_persist_bot_state_fn=Mock(),
            audit_orphans_fn=Mock(), maybe_clean_dust_fn=Mock(),
            check_partial_long_fn=Mock(), check_partial_short_fn=Mock(), handle_close_fn=Mock(),
        )
        with ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ, {'BINANCEBOT_DEPLOY_DRAIN_FLAG': flag_path}))
            stack.enter_context(patch('utils.load_state', return_value=state))
            stack.enter_context(patch('utils.save_state'))
            stack.enter_context(patch('utils.send_alert'))
            stack.enter_context(patch('utils.log_analysis'))
            stack.enter_context(patch('decision_timeline.record_cycle_start'))
            stack.enter_context(patch('decision_timeline.record_cycle_end'))
            stack.enter_context(patch('decision_timeline.record_event'))
            stack.enter_context(patch('decision_timeline.record_signal_rejected'))
            stack.enter_context(patch.object(cycle_runner.market, 'get_btc_context', return_value={
                'trend': 'neutral', 'btc_price': 100000, 'change_4h': 0, 'change_1h': 0}))
            stack.enter_context(patch.object(cycle_runner.market, 'check_btc_momentum_close',
                                             return_value=(False, False, None)))
            stack.enter_context(patch.object(cycle_runner.market, 'reset_decision_candidates'))
            scan_longs = stack.enter_context(patch.object(cycle_runner.market, 'scan_longs',
                                                          return_value=(None, {'MERCADO': 'offline'})))
            scan_shorts = stack.enter_context(patch.object(cycle_runner.market, 'scan_shorts',
                                                           return_value=(None, {'MERCADO': 'offline'})))
            stack.enter_context(patch.object(cycle_runner.rebalance, 'rebalance', return_value=(False, '')))
            stack.enter_context(patch.object(cycle_runner, 'sync_preventive_telegram_alert'))
            stack.enter_context(patch.object(cycle_runner.futures_residuals, 'has_unprotected_futures_risk',
                                             return_value=(False, '')))
            stack.enter_context(patch.object(cycle_runner.futures_reconciliation, 'collect_open_orders',
                                             return_value={}))
            self.transition = stack.enter_context(patch.object(cycle_runner.operational_state, 'transition'))
            stack.enter_context(patch.object(cycle_runner.operational_state, 'cycle_completed'))
            stack.enter_context(patch.object(cycle_runner.operational_state, 'heartbeat'))
            stack.enter_context(patch.object(cycle_runner.bot_state, 'persist_bot_state'))
            stack.enter_context(patch.object(cycle_runner.longs, 'manage_long', return_value=('hold', 100.0, 0.0)))
            stack.enter_context(patch.object(cycle_runner.utils, 'get_max_long_positions', return_value=5))
            stack.enter_context(patch.object(cycle_runner.utils, 'get_max_short_positions', return_value=5))
            stack.enter_context(patch.object(cycle_runner.bot_state, 'load_bot_state', return_value={}))
            runner.run()
        return scan_longs, scan_shorts

    def test_active_drain_skips_new_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            flag = os.path.join(tmp, 'drain')
            open(flag, 'w').close()
            scan_longs, scan_shorts = self._run_cycle(flag)
        scan_longs.assert_not_called()
        scan_shorts.assert_not_called()
        # F-25: the pause is visible as an operational reason, not IDLE_NO_SIGNAL.
        args, kwargs = self.transition.call_args
        self.assertEqual(args[:2], ('MAINTENANCE', 'DEPLOY_DRAIN'))
        self.assertTrue(kwargs['blocking_new_entries'])

    def test_blocking_gate_status_stays_visible_during_drain(self):
        with tempfile.TemporaryDirectory() as tmp:
            flag = os.path.join(tmp, 'drain')
            open(flag, 'w').close()
            self._run_cycle(flag, gate_status='BLOCKED_ORPHAN_POSITION')
        self.assertEqual(self.transition.call_args.args[:2],
                         ('BLOCKED_RECONCILIATION', 'BLOCKED_ORPHAN_POSITION'))

    def _longs(self, count):
        return [{'id': f'long_{i}', 'symbol': f'S{i}USDT', 'direction': 'long', 'entry_price': 100.0,
                 'quantity': 0.1, 'sl': 90.0, 'tp': 120.0, 'oco_order_list_id': '1'}
                for i in range(count)]

    def test_s04_total_position_limit_blocks_new_entries(self):
        # S-04 (approved): 3 open positions in total block new LONGs and SHORTs.
        with tempfile.TemporaryDirectory() as tmp:
            scan_longs, scan_shorts = self._run_cycle(os.path.join(tmp, 'absent'), positions=self._longs(3))
        scan_longs.assert_not_called()
        scan_shorts.assert_not_called()

    def test_s04_below_the_limit_entries_are_scanned(self):
        with tempfile.TemporaryDirectory() as tmp:
            scan_longs, scan_shorts = self._run_cycle(os.path.join(tmp, 'absent'), positions=self._longs(2))
        scan_longs.assert_called_once()
        scan_shorts.assert_called_once()

    def test_without_drain_entries_are_scanned(self):
        with tempfile.TemporaryDirectory() as tmp:
            scan_longs, scan_shorts = self._run_cycle(os.path.join(tmp, 'absent'))
        scan_longs.assert_called_once()
        scan_shorts.assert_called_once()
        self.assertEqual(self.transition.call_args.args[:2], ('IDLE_NO_SIGNAL', 'NO_SIGNAL'))

    def test_stale_drain_does_not_block_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            flag = os.path.join(tmp, 'drain')
            open(flag, 'w').close()
            old = time.time() - deploy_drain.MAX_AGE_SECONDS - 60
            os.utime(flag, (old, old))
            scan_longs, scan_shorts = self._run_cycle(flag)
        scan_longs.assert_called_once()
        scan_shorts.assert_called_once()


if __name__ == '__main__':
    unittest.main()
