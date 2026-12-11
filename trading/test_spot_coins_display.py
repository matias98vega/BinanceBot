#!/usr/bin/env python3
"""Spot coins outside tracked positions in the Capital page (audit F-35)."""

import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault('BINANCE_API_KEY', 'test')
os.environ.setdefault('BINANCE_API_SECRET', 'test')

import analytics_engine
import reconcile_capital_ledger
import telegram_commands


class _Client:
    def get_spot_account(self):
        return {'balances': [
            {'asset': 'USDT', 'free': '10', 'locked': '0'},
            {'asset': 'SOL', 'free': '0.5', 'locked': '0'},   # 0.4 managed + 0.1 remainder
            {'asset': 'NEAR', 'free': '1', 'locked': '0'},    # dust
            {'asset': 'BNB', 'free': '0.01', 'locked': '0'},  # converted dust / fees
        ]}

    def futures_account(self):
        return {'totalUnrealizedProfit': '0', 'totalWalletBalance': '20', 'positions': []}

    def spot_ticker_prices(self):
        return [{'symbol': 'SOLUSDT', 'price': '100'}, {'symbol': 'NEARUSDT', 'price': '3'}]


def _observe(state):
    with patch.object(reconcile_capital_ledger, '_read_json',
                      side_effect=lambda path: state if path == reconcile_capital_ledger.STATE_FILE else {}), \
         patch.object(reconcile_capital_ledger, '_ticker_map',
                      return_value={'SOLUSDT': 100.0, 'NEARUSDT': 3.0, 'BNBUSDT': 600.0}):
        return reconcile_capital_ledger.observe_capital(client=_Client())


class ObservationTests(unittest.TestCase):
    def test_open_short_without_mark_price_keeps_observation_complete(self):
        # /fapi/v2/account positions have no markPrice (prod 2026-12-11).
        class _WithShort(_Client):
            def futures_account(self):
                return {'totalUnrealizedProfit': '-0.0767', 'totalWalletBalance': '20', 'positions': [
                    {'symbol': 'SKHYNIXUSDT', 'positionAmt': '-0.01', 'entryPrice': '898.25',
                     'unrealizedProfit': '-0.0767', 'notional': '-9.0592'},
                    {'symbol': 'NVDAUSDT', 'positionAmt': '-0.08', 'entryPrice': '125.08',
                     'unrealizedProfit': '-0.0056'},
                    {'symbol': 'BTCUSDT', 'positionAmt': '0', 'entryPrice': '0', 'unrealizedProfit': '0'}]}
        with patch.object(reconcile_capital_ledger, '_read_json', return_value={}), \
             patch.object(reconcile_capital_ledger, '_ticker_map',
                          return_value={'SOLUSDT': 100.0, 'NEARUSDT': 3.0, 'BNBUSDT': 600.0}):
            obs = reconcile_capital_ledger.observe_capital(client=_WithShort())
        self.assertEqual([], obs['errors'])
        marks = {p['symbol']: p['current_price'] for p in obs['open_positions_at_bootstrap']}
        self.assertAlmostEqual(905.92, marks['SKHYNIXUSDT'])
        self.assertAlmostEqual(125.08 + (-0.0056 / -0.08), marks['NVDAUSDT'])

    def test_zero_notional_keeps_observation_incomplete(self):
        class _Bad(_Client):
            def futures_account(self):
                return {'totalUnrealizedProfit': '0', 'totalWalletBalance': '20', 'positions': [
                    {'symbol': 'NVDAUSDT', 'positionAmt': '-0.08', 'entryPrice': '125.08',
                     'unrealizedProfit': '-0.0056', 'notional': '0'}]}
        with patch.object(reconcile_capital_ledger, '_read_json', return_value={}), \
             patch.object(reconcile_capital_ledger, '_ticker_map',
                          return_value={'SOLUSDT': 100.0, 'NEARUSDT': 3.0, 'BNBUSDT': 600.0}):
            obs = reconcile_capital_ledger.observe_capital(client=_Bad())
        self.assertIn('missing_futures_position_fields:NVDAUSDT:current_price', obs['errors'])

    def test_untracked_coins_exclude_usdt_and_managed_quantity(self):
        obs = _observe({'positions': [
            {'direction': 'long', 'symbol': 'SOLUSDT', 'quantity': 0.4, 'entry_price': 90.0}]})
        self.assertEqual([], obs['errors'])
        self.assertAlmostEqual(10 + 50 + 3 + 6, obs['spot_real'])
        # 0.1 SOL remainder (10) + NEAR (3); BNB is reported apart
        self.assertAlmostEqual(13.0, obs['spot_untracked_coins_value'])
        self.assertAlmostEqual(6.0, obs['spot_bnb_value'])

    def test_incomplete_observation_reports_no_value(self):
        obs = _observe({'positions': [
            {'direction': 'long', 'symbol': 'SOLUSDT', 'quantity': 5.0, 'entry_price': 90.0}]})
        self.assertTrue(obs['errors'])
        self.assertIsNone(obs['spot_untracked_coins_value'])

    def test_live_stats_expose_spot_values(self):
        obs = {'observed_equity': 83.0, 'spot_real': 63.0, 'futures_real': 20.0,
               'spot_untracked_coins_value': 13.0, 'baseline_unrealized_pnl': 0.0, 'errors': []}
        summary = analytics_engine.get_live_capital_accounting_stats(
            ledger_file='/nonexistent/ledger.jsonl', observer=lambda: obs)
        self.assertEqual(13.0, summary['spot_untracked_coins_value'])
        self.assertEqual(63.0, summary['observed_spot_real'])


class CapitalPageTests(unittest.TestCase):
    METRICS = {
        'long_count': 0, 'short_count': 0, 'max_longs': 1, 'max_shorts': 1,
        'total_real': 30.0, 'total_limit': 50.0, 'total_authorized': 50.0,
        'spot_real': 10.0, 'spot_target': 25.0, 'spot_used': 0.0, 'spot_reserved': 0,
        'futures_real': 20.0, 'futures_target': 25.0, 'futures_used': 0.0, 'futures_reserved': 0,
        'rebalance': {}, 'max_exposure_percent': None, 'max_position_percent': None, 'warning': None,
    }

    def _render(self, summary):
        with patch.object(telegram_commands, '_exposure_metrics', return_value=dict(self.METRICS)), \
             patch.object(analytics_engine, 'get_live_capital_accounting_stats', return_value=summary) as live:
            text = telegram_commands._render_page('capital')['text']
        return text, live

    def test_page_shows_coins_and_total_with_one_observation(self):
        text, live = self._render({'observation_complete': True, 'observed_equity': 37.36,
                                   'spot_untracked_coins_value': 7.36, 'spot_bnb_value': 0.5})
        self.assertIn('Con monedas Spot (mercado): 37.36 USDT', text)
        self.assertIn('Monedas fuera de posiciones: 7.36 USDT', text)
        self.assertIn('BNB: 0.50 USDT', text)
        self.assertEqual(1, live.call_count)

    def test_incomplete_observation_is_not_shown_as_zero(self):
        text, _ = self._render({'observation_complete': False, 'observed_equity': 30.0})
        self.assertIn('Con monedas Spot (mercado): No disponible', text)
        self.assertIn('Monedas fuera de posiciones: No disponible', text)


    def test_page_shows_fee_reconciliation(self):
        import fee_reconciliation
        with patch.object(fee_reconciliation, 'summary', return_value={
                'reconciled': 4, 'skipped': 1, 'estimated_pnl': 1.2, 'exchange_pnl': 1.05,
                'fees_usdt': 0.33, 'delta': -0.15}):
            text, _ = self._render({'observation_complete': True, 'observed_equity': 30.0})
        self.assertIn('Conciliado con Binance: 4 trades (omitidos 1)', text)
        self.assertIn('- PnL estimado / real: 1.20 USDT / 1.05 USDT', text)
        self.assertIn('- Comisiones reales: 0.33 USDT', text)

if __name__ == '__main__':
    unittest.main()
