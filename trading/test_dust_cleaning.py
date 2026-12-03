#!/usr/bin/env python3
import os
import sys
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, os.path.dirname(__file__))

import config
import utils
from orchestration import audit_pipeline


class DustCleaningTests(unittest.TestCase):
    def _weekly_state(self):
        return {'last_dust_clean': 0, 'last_dust_conversion': 0}

    def test_maybe_clean_dust_skips_when_auto_clean_disabled(self):
        state = self._weekly_state()
        binance = Mock()
        out = Mock()

        with patch.object(config, 'AUTO_CLEAN_DUST', False), \
             patch.object(config, 'DUST_CLEAN_DAY', time.gmtime().tm_wday), \
             patch.object(config, 'DRY_RUN', False), \
             self.assertLogs(level='WARNING') as logs:
            audit_pipeline.maybe_clean_dust(state, binance, out)

        binance.clean_dust.assert_not_called()
        self.assertIn('DUST CLEAN SKIP: disabled by config', '\n'.join(logs.output))
        out.assert_called_once()

    def test_maybe_clean_dust_uses_dedicated_dry_run_flag(self):
        state = self._weekly_state()
        binance = Mock()
        binance.clean_dust.return_value = (['SOL'], '[DRY] Convertiria SOL')
        out = Mock()

        with patch.object(config, 'AUTO_CLEAN_DUST', True), \
             patch.object(config, 'DUST_CLEAN_DRY_RUN', True), \
             patch.object(config, 'DUST_CLEAN_DAY', time.gmtime().tm_wday), \
             patch.object(config, 'DRY_RUN', False), \
             patch('utils.send_alert') as send_alert, \
             self.assertLogs(level='WARNING') as logs:
            audit_pipeline.maybe_clean_dust(state, binance, out)

        binance.clean_dust.assert_called_once_with(dry_run=True, exclude_assets=set())
        send_alert.assert_not_called()
        self.assertIn('DUST CLEAN DRY RUN', '\n'.join(logs.output))

    def test_maybe_clean_dust_allows_real_conversion_only_with_explicit_config(self):
        state = self._weekly_state()
        binance = Mock()
        binance.clean_dust.return_value = (['SOL'], 'SOL -> 0.001000 BNB')
        out = Mock()

        with patch.object(config, 'AUTO_CLEAN_DUST', True), \
             patch.object(config, 'DUST_CLEAN_DRY_RUN', False), \
             patch.object(config, 'DUST_CLEAN_DAY', time.gmtime().tm_wday), \
             patch.object(config, 'DRY_RUN', True), \
             patch('utils.send_alert') as send_alert, \
             self.assertLogs(level='WARNING') as logs:
            audit_pipeline.maybe_clean_dust(state, binance, out)

        binance.clean_dust.assert_called_once_with(dry_run=False, exclude_assets=set())
        send_alert.assert_called_once()
        self.assertIn('DUST CLEAN EXECUTE', '\n'.join(logs.output))

    def test_maybe_clean_dust_does_not_use_global_trading_dry_run(self):
        state = self._weekly_state()
        binance = Mock()
        binance.clean_dust.return_value = ([], 'Sin polvo para convertir')

        with patch.object(config, 'AUTO_CLEAN_DUST', True), \
             patch.object(config, 'DUST_CLEAN_DRY_RUN', False), \
             patch.object(config, 'DUST_CLEAN_DAY', time.gmtime().tm_wday), \
             patch.object(config, 'DRY_RUN', True):
            audit_pipeline.maybe_clean_dust(state, binance, Mock())

        binance.clean_dust.assert_called_once_with(dry_run=False, exclude_assets=set())

    def test_clean_dust_default_is_safe_dry_run(self):
        with patch('utils.get_spot_account', return_value={'balances': []}), \
             patch('urllib.request.urlopen'):
            self.assertEqual(utils.clean_dust(), ([], 'Sin polvo para convertir'))

    def test_clean_dust_respects_protected_assets(self):
        account = {
            'balances': [
                {'asset': 'BNB', 'free': '1.0', 'locked': '0'},
                {'asset': 'SOL', 'free': '0.02', 'locked': '0'},
            ]
        }
        prices = [{'symbol': 'BNBUSDT', 'price': '500'}, {'symbol': 'SOLUSDT', 'price': '100'}]
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = __import__('json').dumps(prices).encode()

        with patch('utils.get_spot_account', return_value=account), \
             patch('urllib.request.urlopen', return_value=response), \
             patch('utils.spot_signed') as spot_signed:
            assets, msg = utils.clean_dust(dry_run=True)

        self.assertEqual(assets, ['SOL'])
        self.assertNotIn('BNB', msg)
        spot_signed.assert_not_called()


class DustCleaningEnabledTests(unittest.TestCase):
    """Operator-approved weekly conversion (audit F-35)."""

    def _price_response(self, prices):
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = __import__('json').dumps(prices).encode()
        return response

    def test_defaults_convert_for_real_unless_env_disables(self):
        with open(os.path.join(os.path.dirname(__file__), 'config.py'), encoding='utf-8') as f:
            source = f.read()
        self.assertIn("AUTO_CLEAN_DUST      = _env_bool('AUTO_CLEAN_DUST', True)", source)
        self.assertIn("DUST_CLEAN_DRY_RUN   = _env_bool('DUST_CLEAN_DRY_RUN', False)", source)
        with patch.dict(os.environ, {'AUTO_CLEAN_DUST': 'false'}):
            self.assertFalse(config._env_bool('AUTO_CLEAN_DUST', True))

    def test_tracked_position_coins_are_never_converted(self):
        account = {'balances': [
            {'asset': 'SOL', 'free': '0.02', 'locked': '0'},
            {'asset': 'NEAR', 'free': '0.4', 'locked': '0'},
        ]}
        prices = [{'symbol': 'SOLUSDT', 'price': '100'}, {'symbol': 'NEARUSDT', 'price': '3'}]
        with patch('utils.get_spot_account', return_value=account), \
             patch('urllib.request.urlopen', return_value=self._price_response(prices)), \
             patch('utils.spot_signed') as spot_signed:
            assets, _ = utils.clean_dust(dry_run=True, exclude_assets={'SOL'})
        self.assertEqual(['NEAR'], assets)
        spot_signed.assert_not_called()

    def test_scheduler_excludes_open_long_assets(self):
        state = {'last_dust_clean': 0, 'last_dust_conversion': 0,
                 'positions': [{'symbol': 'SOLUSDT', 'direction': 'long'},
                               {'symbol': 'ETHUSDT', 'direction': 'short'}]}
        binance = Mock()
        binance.clean_dust.return_value = ([], 'Sin polvo para convertir')
        with patch.object(config, 'AUTO_CLEAN_DUST', True), \
             patch.object(config, 'DUST_CLEAN_DRY_RUN', False), \
             patch.object(config, 'DUST_CLEAN_DAY', time.gmtime().tm_wday):
            audit_pipeline.maybe_clean_dust(state, binance, Mock())
        binance.clean_dust.assert_called_once_with(dry_run=False, exclude_assets={'SOL'})

    def test_nothing_convertible_ends_the_weekly_run(self):
        state = {'last_dust_clean': 0, 'last_dust_conversion': 0, 'dust_in_progress': True}
        binance = Mock()
        binance.clean_dust.return_value = ([], 'Ningún activo pudo convertirse en este ciclo')
        with patch.object(config, 'AUTO_CLEAN_DUST', True), \
             patch.object(config, 'DUST_CLEAN_DRY_RUN', False):
            audit_pipeline.maybe_clean_dust(state, binance, Mock())
        self.assertFalse(state['dust_in_progress'])
        self.assertGreater(state['last_dust_clean'], 0)


    def _convert_with_error(self, error):
        account = {'balances': [{'asset': 'NEAR', 'free': '0.4', 'locked': '0'}]}
        prices = [{'symbol': 'NEARUSDT', 'price': '3'}]
        with patch('utils.get_spot_account', return_value=account), \
             patch('urllib.request.urlopen', return_value=self._price_response(prices)), \
             patch('utils.spot_signed', side_effect=error):
            return utils.clean_dust(dry_run=False)

    def test_transient_failures_are_retried_not_ended(self):
        import io
        import urllib.error
        for error in (urllib.error.URLError('timeout'),
                      urllib.error.HTTPError('u', 503, 'down', {}, io.BytesIO(b'')),
                      urllib.error.HTTPError('u', 429, 'slow', {}, io.BytesIO(b''))):
            assets, msg = self._convert_with_error(error)
            self.assertEqual([], assets)
            self.assertNotIn('Ningún activo', msg)
            self.assertIn('transitorio', msg)

    def test_rejected_assets_end_the_run(self):
        import io
        import urllib.error
        _, msg = self._convert_with_error(
            urllib.error.HTTPError('u', 400, 'bad', {}, io.BytesIO(b'{"code":-1}')))
        self.assertIn('Ningún activo', msg)

    def test_transient_failure_keeps_the_weekly_run_open(self):
        state = {'last_dust_clean': 0, 'last_dust_conversion': 0, 'dust_in_progress': True}
        binance = Mock()
        binance.clean_dust.return_value = ([], 'Conversión de polvo fallida por un error transitorio; se reintenta')
        with patch.object(config, 'AUTO_CLEAN_DUST', True), \
             patch.object(config, 'DUST_CLEAN_DRY_RUN', False):
            audit_pipeline.maybe_clean_dust(state, binance, Mock())
        self.assertTrue(state['dust_in_progress'])
        self.assertEqual(0, state['last_dust_clean'])
        self.assertGreater(state['last_dust_conversion'], 0)

    def test_dry_run_reports_once_and_closes_the_week(self):
        state = {'last_dust_clean': 0, 'last_dust_conversion': 0}
        binance = Mock()
        binance.clean_dust.return_value = (['SOL'], '[DRY] Convertiria SOL')
        out = Mock()
        with patch.object(config, 'AUTO_CLEAN_DUST', True), \
             patch.object(config, 'DUST_CLEAN_DRY_RUN', True), \
             patch.object(config, 'DUST_CLEAN_DAY', time.gmtime().tm_wday), \
             patch('utils.send_alert') as send_alert:
            audit_pipeline.maybe_clean_dust(state, binance, out)
            audit_pipeline.maybe_clean_dust(state, binance, out)
        binance.clean_dust.assert_called_once()
        send_alert.assert_not_called()
        self.assertFalse(state['dust_in_progress'])
        self.assertGreater(state['last_dust_clean'], 0)


if __name__ == '__main__':
    unittest.main()
