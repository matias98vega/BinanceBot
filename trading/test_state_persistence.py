#!/usr/bin/env python3
"""Offline regressions for state persistence (audit F-05, F-06)."""

import json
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

import utils
from orchestration import cycle_runner


class AtomicSaveStateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, 'state.json')
        self.patcher = patch.object(utils.config, 'STATE_FILE', self.path)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def test_save_state_writes_valid_json(self):
        utils.save_state({'positions': [{'id': 'a'}]})
        with open(self.path, encoding='utf-8') as handle:
            self.assertEqual(json.load(handle)['positions'], [{'id': 'a'}])

    def test_failed_write_keeps_previous_state_intact(self):
        utils.save_state({'positions': [{'id': 'before'}]})
        with self.assertRaises(TypeError):
            utils.save_state({'positions': [object()]})  # not serializable
        with open(self.path, encoding='utf-8') as handle:
            self.assertEqual(json.load(handle)['positions'], [{'id': 'before'}])
        self.assertEqual(sorted(os.listdir(self.tmp.name)), ['state.json'])

    def test_symlinked_state_replaces_the_real_target(self):
        real = os.path.join(self.tmp.name, 'shared-state.json')
        os.remove(self.path) if os.path.exists(self.path) else None
        with open(real, 'w', encoding='utf-8') as handle:
            handle.write('{}')
        os.symlink(real, self.path)
        utils.save_state({'positions': []})
        self.assertTrue(os.path.islink(self.path))
        with open(real, encoding='utf-8') as handle:
            self.assertEqual(json.load(handle)['positions'], [])

    def test_existing_file_mode_is_preserved(self):
        with open(self.path, 'w', encoding='utf-8') as handle:
            handle.write('{}')
        os.chmod(self.path, 0o644)
        utils.save_state({'positions': []})
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o644)

    def test_new_file_is_private(self):
        utils.save_state({'positions': []})
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)


class SaveAfterOpenTests(unittest.TestCase):
    def test_new_position_is_saved_even_if_the_cycle_fails_afterwards(self):
        binance = Mock()
        binance.get_usdt_spot.return_value = 100.0
        binance.get_usdt_futures.return_value = 100.0
        binance.get_total_futures.return_value = 100.0
        # Fails after the entry: the end-of-cycle save is never reached.
        binance.get_futures_summary.side_effect = TimeoutError('summary failed')
        state = {
            'status': 'active', 'positions': [], 'pnl_date': time.strftime('%Y-%m-%d', time.gmtime()),
            'last_bl_review': time.time(), 'total_pnl_usdt': 0.0, 'daily_pnl_usdt': 0.0,
        }
        candidate = {'symbol': 'ETHUSDT', 'score': 9, 'rsi': 50, 'reasons': []}
        new_pos = {'id': 'long_ETHUSDT_1', 'symbol': 'ETHUSDT', 'direction': 'long',
                   'entry_price': 10.0, 'quantity': 1.0}
        saved = []
        runner = cycle_runner.CycleRunner(
            out_fn=Mock(), analytics=Mock(), binance=binance,
            safe_log_open_fn=Mock(), safe_log_close_fn=Mock(),
            safe_log_decision_snapshot_fn=Mock(), safe_persist_bot_state_fn=Mock(),
            audit_orphans_fn=Mock(), maybe_clean_dust_fn=Mock(),
            check_partial_long_fn=Mock(), check_partial_short_fn=Mock(), handle_close_fn=Mock(),
        )
        with ExitStack() as stack, tempfile.TemporaryDirectory() as tmp:
            stack.enter_context(patch.dict(os.environ, {'BINANCEBOT_DEPLOY_DRAIN_FLAG': os.path.join(tmp, 'none')}))
            stack.enter_context(patch('utils.load_state', return_value=state))
            stack.enter_context(patch('utils.save_state', side_effect=lambda s: saved.append(json.loads(json.dumps(s)))))
            for name in ('send_alert', 'log_analysis', 'format_trade_open_alert'):
                stack.enter_context(patch(f'utils.{name}'))
            for name in ('record_cycle_start', 'record_cycle_end', 'record_event', 'record_signal_rejected',
                         'record_signal_evaluated'):
                stack.enter_context(patch(f'decision_timeline.{name}'))
            stack.enter_context(patch.object(cycle_runner.market, 'get_btc_context', return_value={
                'trend': 'neutral', 'btc_price': 100000, 'change_4h': 0, 'change_1h': 0}))
            stack.enter_context(patch.object(cycle_runner.market, 'check_btc_momentum_close',
                                             return_value=(False, False, None)))
            stack.enter_context(patch.object(cycle_runner.market, 'reset_decision_candidates'))
            # Exercises the LONG open path, so it runs with the operator pause off (S-05).
            stack.enter_context(patch.object(cycle_runner.config, 'LONG_ENTRIES_PAUSED', False))
            stack.enter_context(patch.object(cycle_runner.market, 'scan_longs', return_value=(candidate, {})))
            stack.enter_context(patch.object(cycle_runner.market, 'scan_shorts',
                                             return_value=(None, {'MERCADO': 'offline'})))
            stack.enter_context(patch.object(cycle_runner.feature_registry, 'enrich_bot_context'))
            stack.enter_context(patch.object(cycle_runner.pre_entry_gate_observability, 'evaluate_and_record',
                                             return_value={'entry_allowed': True}))
            stack.enter_context(patch.object(cycle_runner.pre_entry_gate_observability, 'record_entry_outcome'))
            stack.enter_context(patch.object(cycle_runner.longs, 'open_long', return_value=(new_pos, 'opened')))
            stack.enter_context(patch.object(cycle_runner.rebalance, 'rebalance', return_value=(False, '')))
            stack.enter_context(patch.object(cycle_runner, 'sync_preventive_telegram_alert'))
            stack.enter_context(patch.object(cycle_runner.futures_residuals, 'has_unprotected_futures_risk',
                                             return_value=(False, '')))
            stack.enter_context(patch.object(cycle_runner.operational_state, 'transition'))
            stack.enter_context(patch.object(cycle_runner.bot_state, 'load_bot_state', return_value={}))
            with self.assertRaises(TimeoutError):
                runner.run()

        self.assertTrue(saved, 'state must be saved right after the entry')
        self.assertEqual([p['id'] for p in saved[-1]['positions']], ['long_ETHUSDT_1'])


if __name__ == '__main__':
    unittest.main()
