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


class _CycleHarness(unittest.TestCase):
    def _run(self, state, btc=BTC_OK, long_candidate=None, long_paused=False, short_candidate=None,
             partial_short=None):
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
            check_partial_long_fn=Mock(), check_partial_short_fn=Mock(side_effect=partial_short), handle_close_fn=Mock(),
        )
        mocks = {'handle_close': runner.handle_close}
        with ExitStack() as stack, tempfile.TemporaryDirectory() as tmp:
            stack.enter_context(patch.dict(os.environ, {'BINANCEBOT_DEPLOY_DRAIN_FLAG': os.path.join(tmp, 'none')}))
            stack.enter_context(patch('utils.load_state', return_value=state))
            stack.enter_context(patch('utils.save_state'))
            mocks['alert'] = stack.enter_context(patch('utils.send_alert'))
            stack.enter_context(patch('utils.log_analysis'))
            for name in ('record_cycle_start', 'record_cycle_end', 'record_event', 'record_signal_rejected',
                         'record_signal_evaluated'):
                mocks[name] = stack.enter_context(patch(f'decision_timeline.{name}'))
            stack.enter_context(patch.object(cycle_runner.config, 'LONG_ENTRIES_PAUSED', long_paused))
            mocks['open_long'] = stack.enter_context(patch.object(
                cycle_runner.longs, 'open_long', return_value=(None, 'test: not opened')))
            stack.enter_context(patch.object(cycle_runner.feature_registry, 'enrich_bot_context'))
            stack.enter_context(patch.object(cycle_runner.pre_entry_gate_observability, 'evaluate_and_record',
                                             return_value={}))
            stack.enter_context(patch.object(cycle_runner.pre_entry_gate_observability, 'record_entry_outcome'))
            stack.enter_context(patch.object(cycle_runner.market, 'get_btc_context', return_value=dict(btc)))
            stack.enter_context(patch.object(cycle_runner.market, 'check_btc_momentum_close',
                                             return_value=(False, False, None)))
            stack.enter_context(patch.object(cycle_runner.market, 'reset_decision_candidates'))
            mocks['scan_longs'] = stack.enter_context(patch.object(
                cycle_runner.market, 'scan_longs',
                return_value=(long_candidate, {} if long_candidate else {'MERCADO': 'offline'})))
            mocks['scan_shorts'] = stack.enter_context(patch.object(
                cycle_runner.market, 'scan_shorts',
                return_value=(short_candidate, {} if short_candidate else {'MERCADO': 'offline'})))
            mocks['open_short'] = stack.enter_context(patch.object(
                cycle_runner.shorts, 'open_short', return_value=(None, 'test: not opened')))
            mocks['manage_short'] = stack.enter_context(patch.object(
                cycle_runner.shorts, 'manage_short', return_value=('hold', 10.0, 0.0)))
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


class CycleRiskPathTests(_CycleHarness):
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


class LongEntryPauseTests(_CycleHarness):
    """Operator-approved LONG pause (audit S-05)."""

    CANDIDATE = {'symbol': 'SOLUSDT', 'score': 7, 'rsi': 45.0, 'reasons': ['test'], 'price': 100.0}

    def test_paused_long_signal_is_recorded_and_not_opened(self):
        mocks = self._run(_state(), long_candidate=dict(self.CANDIDATE), long_paused=True)
        mocks['scan_longs'].assert_called_once()
        mocks['open_long'].assert_not_called()
        rejected = [c for c in mocks['record_signal_rejected'].call_args_list
                    if c.args[:3] == ('SOLUSDT', 'LONG', cycle_runner.LONG_PAUSED_REASON)]
        self.assertEqual(1, len(rejected))
        self.assertEqual(7, rejected[0].kwargs['details']['score'])
        mocks['record_signal_evaluated'].assert_not_called()

    def test_decision_snapshot_relabels_the_paused_candidate(self):
        import market
        market.LAST_DECISION_CANDIDATES['long'] = [
            {'symbol': 'SOLUSDT', 'side': 'LONG', 'decision': 'accepted', 'reason': None},
            {'symbol': 'ETHUSDT', 'side': 'LONG', 'decision': 'skipped', 'reason': 'not selected'},
        ]
        try:
            market.mark_accepted_decision_rejected('long', 'SOLUSDT', cycle_runner.LONG_PAUSED_REASON)
            records = market.get_last_decision_candidates()['long']
        finally:
            market.reset_decision_candidates()
        self.assertEqual('rejected', records[0]['decision'])
        self.assertEqual(cycle_runner.LONG_PAUSED_REASON, records[0]['reason'])
        self.assertEqual('skipped', records[1]['decision'])

    def test_paused_cycle_calls_the_relabel(self):
        with patch.object(cycle_runner.market, 'mark_accepted_decision_rejected') as relabel:
            self._run(_state(), long_candidate=dict(self.CANDIDATE), long_paused=True)
        relabel.assert_called_once_with('long', 'SOLUSDT', cycle_runner.LONG_PAUSED_REASON)

    def test_pause_keeps_managing_open_longs_and_rebalancing(self):
        mocks = self._run(_state(positions=[_long()]), long_candidate=dict(self.CANDIDATE), long_paused=True)
        mocks['manage_long'].assert_called_once()
        mocks['rebalance'].assert_called_once()
        mocks['open_long'].assert_not_called()

    def test_pause_does_not_touch_shorts(self):
        mocks = self._run(_state(), long_candidate=dict(self.CANDIDATE), long_paused=True)
        mocks['scan_shorts'].assert_called_once()

    def test_without_pause_the_long_candidate_is_attempted(self):
        mocks = self._run(_state(), long_candidate=dict(self.CANDIDATE), long_paused=False)
        mocks['open_long'].assert_called_once()

    SHORT_CANDIDATE = {'symbol': 'UNIUSDT', 'score': 9, 'rsi': 45.0, 'reasons': ['test'], 'price': 4.5}

    def test_short_opens_only_in_bearish_while_longs_are_paused(self):
        for trend, attempts in (('neutral', 0), ('bearish', 1)):
            with self.subTest(trend=trend):
                mocks = self._run(_state(), btc=dict(BTC_OK, trend=trend), long_paused=True,
                                  short_candidate=dict(self.SHORT_CANDIDATE))
                self.assertEqual(attempts, mocks['open_short'].call_count)
                rejected = [c for c in mocks['record_signal_rejected'].call_args_list
                            if c.args[:3] == ('UNIUSDT', 'SHORT', cycle_runner.SHORT_REGIME_PAUSED_REASON)]
                self.assertEqual(1 - attempts, len(rejected))

    def test_neutral_short_is_attempted_when_longs_are_active(self):
        mocks = self._run(_state(), short_candidate=dict(self.SHORT_CANDIDATE), long_paused=False)
        mocks['open_short'].assert_called_once()

    def test_open_shorts_are_managed_in_neutral(self):
        short = {'id': 'short_UNIUSDT_1', 'symbol': 'UNIUSDT', 'direction': 'short',
                 'entry_price': 10.0, 'quantity': 1.0, 'sl': 11.0, 'tp': 8.0}
        mocks = self._run(_state(positions=[short]), long_paused=True)
        mocks['manage_short'].assert_called_once()

    def test_residual_closed_with_the_partial_is_booked(self):
        short = {'id': 'short_KORUUSDT_1', 'symbol': 'KORUUSDT', 'direction': 'short',
                 'entry_price': 6.486, 'quantity': 0.39, 'sl': 6.7, 'tp': 6.3}

        def partial(pos, _state_arg):
            pos.update(closed_by_residual_cleanup=True, residual_close_price=6.41, residual_close_pnl=0.0271)

        state = _state(positions=[short])
        mocks = self._run(state, btc=dict(BTC_OK, trend='bearish'), partial_short=partial)
        self.assertEqual(('closed_residual', 6.41, 0.0271), mocks['handle_close'].call_args.args[2:5])
        mocks['manage_short'].assert_not_called()
        self.assertEqual([], state['positions'])

    def test_runtime_config_pauses_longs(self):
        import config
        self.assertTrue(config.LONG_ENTRIES_PAUSED)

    def _diagnostics(self, paused, trend='bullish'):
        import bot_state
        with patch.object(cycle_runner.config, 'LONG_ENTRIES_PAUSED', paused), \
             patch.object(cycle_runner.config, 'DIRECTIONAL_MODE', True):
            return bot_state._build_diagnostics(
                state={}, btc_ctx={'trend': trend}, spot_real=50.0, futures_real=50.0,
                spot_target=50.0, futures_target=50.0, total_authorized=100.0, capital_note=None,
                rebalance_info={}, longs=[], shorts=[], max_longs=1, max_shorts=1, system_health='OK')

    def test_bot_state_reports_the_operator_pause(self):
        diag = self._diagnostics(True)
        self.assertEqual('BLOCKED', diag['long_entries_status'])
        self.assertEqual('LONG pausado por el operador', diag['long_entries_reason'])
        self.assertNotEqual('Esperando señal LONG', diag['next_expected_action'])

    def test_bot_state_reports_shorts_blocked_outside_bearish(self):
        self.assertEqual('BLOCKED', self._diagnostics(True, 'bullish')['short_entries_status'])
        neutral = self._diagnostics(True, 'neutral')
        self.assertEqual('BLOCKED', neutral['short_entries_status'])
        self.assertIn('BTC bajista', neutral['short_entries_reason'])
        self.assertEqual('ENABLED', self._diagnostics(True, 'bearish')['short_entries_status'])
        self.assertEqual('ENABLED', self._diagnostics(False, 'neutral')['short_entries_status'])

    def test_bot_state_without_pause_is_unchanged(self):
        diag = self._diagnostics(False)
        self.assertEqual('ENABLED', diag['long_entries_status'])
        self.assertEqual('Esperando señal LONG', diag['next_expected_action'])


class ResidualCloseBookingTests(unittest.TestCase):
    """The rest of a SHORT closed right after its partial is a close (F-40)."""

    def test_real_fill_is_used_and_price_is_the_fallback(self):
        from orchestration import position_lifecycle
        pos = {'symbol': 'KORUUSDT', 'entry_price': 6.486, 'quantity': 0.39}
        client = Mock()
        client.fut_signed.return_value = {'executedQty': '0.39', 'avgPrice': '6.41'}
        price, pnl = position_lifecycle._residual_close_result(pos, {'order_id': 5}, client, 6.415)
        self.assertEqual(6.41, price)
        self.assertAlmostEqual((6.486 - 6.41) * 0.39 - (6.486 + 6.41) * 0.39 * 0.0005, pnl, places=6)
        client.fut_signed.side_effect = RuntimeError('timeout')
        price, pnl = position_lifecycle._residual_close_result(pos, {'order_id': 5}, client, 6.415)
        self.assertEqual(6.415, price)
        self.assertGreater(pnl, 0)

    def test_handle_close_books_it_once_and_not_as_a_stop(self):
        from orchestration import position_lifecycle
        pos = {'id': 'short_KORUUSDT_1', 'symbol': 'KORUUSDT', 'direction': 'short', 'entry_price': 6.486,
               'quantity': 0.39, 'partial_taken': True}
        state = _state(consec_sl=1, daily_start_capital=1000.0)
        binance, log_close = Mock(), Mock()
        binance.get_usdt_spot.return_value = 0.0
        binance.get_total_futures.return_value = 25.0
        with patch.object(position_lifecycle.rebalance, 'rebalance', return_value=(False, '')), \
             patch('utils.save_state'), patch('utils.send_alert'), patch('utils.log_trade'), \
             patch.object(position_lifecycle.risk_bookkeeping, 'record_stop_loss') as stop, \
             patch('decision_timeline.record_event'):
            position_lifecycle.handle_close(state, pos, 'closed_residual', 6.41, 0.0271, dict(BTC_OK),
                                            binance, Mock(), log_close)
        log_close.assert_called_once_with(pos, 6.41, 'PARTIAL_TP', 0.0271)
        stop.assert_not_called()
        self.assertEqual(0.0271, state['total_pnl_usdt'])


class PostCloseRebalanceTests(unittest.TestCase):
    """A close inside a paused cycle must not move funds (F-04 review)."""

    def _close(self, state, btc=BTC_OK):
        from orchestration import position_lifecycle
        pos = dict(_long(), exit_quantity=1.0)
        state['positions'] = [pos]
        state.setdefault('daily_start_capital', 1000.0)
        binance = Mock()
        binance.get_usdt_spot.return_value = 100.0
        binance.get_total_futures.return_value = 100.0
        with patch.object(position_lifecycle.rebalance, 'rebalance', return_value=(False, '')) as rb, \
             patch('utils.save_state'), patch('utils.send_alert'), patch('utils.log_analysis'), \
             patch('utils.format_trade_close_alert', return_value='', create=True), \
             patch('decision_timeline.record_event'):
            try:
                position_lifecycle.handle_close(state, pos, 'closed_tp', 11.0, 1.0, dict(btc), binance, Mock(), Mock())
            except Exception as exc:  # pragma: no cover - surfaced in the assertion below
                self.fail(f'handle_close raised {exc!r}')
        return rb

    def test_reason_helper(self):
        from orchestration.position_lifecycle import rebalance_skip_reason
        now = 1000.0
        self.assertIsNone(rebalance_skip_reason({'status': 'active'}, BTC_OK, now=now))
        self.assertEqual(rebalance_skip_reason({'status': 'paused'}, BTC_OK, now=now), 'bot pausado')
        self.assertEqual(rebalance_skip_reason({'pause_until': now + 60}, BTC_OK, now=now), 'circuit breaker activo')
        self.assertIsNone(rebalance_skip_reason({'pause_until': now - 60}, BTC_OK, now=now))
        self.assertEqual(rebalance_skip_reason({}, BTC_ERROR, now=now), 'contexto BTC no disponible')
        self.assertEqual(rebalance_skip_reason({}, None, now=now), 'contexto BTC no disponible')

    def test_close_during_daily_pause_does_not_rebalance(self):
        self._close(_state(status='paused')).assert_not_called()

    def test_close_during_breaker_does_not_rebalance(self):
        self._close(_state(pause_until=int(time.time()) + 3600)).assert_not_called()

    def test_close_with_btc_unavailable_does_not_rebalance(self):
        self._close(_state(), btc=BTC_ERROR).assert_not_called()

    def test_normal_close_still_rebalances(self):
        self._close(_state()).assert_called_once()


if __name__ == '__main__':
    unittest.main()
