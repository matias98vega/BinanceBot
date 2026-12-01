import importlib.util
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from unittest.mock import patch

import health_alignment
import healthcheck
import post_cycle_check
import telegram_commands


TERMINAL_RECONCILIATION = {
    'source': 'automatic_spot_position_reconciliation',
    'classification': 'CLOSED_ON_EXCHANGE_OPEN_IN_STATE',
    'reason': 'exchange_sell_fill_and_non_operable_residual',
}


class HealthAlignmentTests(unittest.TestCase):
    def test_terminal_spot_reconciliations_resolve_historical_open(self):
        for source, classification, reason in health_alignment.TERMINAL_SPOT_RECONCILIATIONS:
            with self.subTest(classification=classification, reason=reason):
                reconciliation = {
                    'source': source,
                    'classification': classification,
                    'reason': reason,
                }
                result = health_alignment.classify_trade_state_alignment(
                    [{'trade_id': 'long_ADAUSDT_1', 'status': 'OPEN'}],
                    [],
                    {'long_ADAUSDT_1': reconciliation},
                )

                self.assertEqual(result['terminal_spot_reconciled'], {'long_ADAUSDT_1'})
                self.assertEqual(result['analytics_missing_in_state'], set())

    def test_new_or_incomplete_reconciliation_does_not_hide_mismatch(self):
        for reconciliation in (
            {'classification': 'CLOSED_ON_EXCHANGE_OPEN_IN_STATE'},
            {**TERMINAL_RECONCILIATION, 'source': 'unknown_source'},
            {**TERMINAL_RECONCILIATION, 'classification': 'INSUFFICIENT_EVIDENCE'},
            {**TERMINAL_RECONCILIATION, 'reason': 'new_unreviewed_reason'},
        ):
            with self.subTest(reconciliation=reconciliation):
                result = health_alignment.classify_trade_state_alignment(
                    [{'trade_id': 'long_ADAUSDT_1', 'status': 'OPEN'}],
                    [],
                    {'long_ADAUSDT_1': reconciliation},
                )
                self.assertEqual(result['terminal_spot_reconciled'], set())
                self.assertEqual(result['analytics_missing_in_state'], {'long_ADAUSDT_1'})

    def test_state_position_without_analytics_remains_visible(self):
        result = health_alignment.classify_trade_state_alignment(
            [],
            [{'id': 'short_ETHUSDT_1'}],
            {},
        )

        self.assertEqual(result['state_missing_in_analytics'], {'short_ETHUSDT_1'})


class HealthcheckIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state_file = os.path.join(self.tmp.name, 'state.json')
        self.analytics_file = os.path.join(self.tmp.name, 'analytics.jsonl')
        self.snapshots_file = os.path.join(self.tmp.name, 'snapshots.jsonl')
        self.log_file = os.path.join(self.tmp.name, 'trades.log')
        self.lock_file = os.path.join(self.tmp.name, 'bot.lock')
        with open(self.snapshots_file, 'w', encoding='utf-8') as stream:
            stream.write('{}\n')

    def tearDown(self):
        self.tmp.cleanup()

    def _write_fixture(self, reconciliation=None):
        state = {'positions': []}
        if reconciliation is not None:
            state['spot_position_reconciliations'] = {'long_ADAUSDT_1': reconciliation}
        with open(self.state_file, 'w', encoding='utf-8') as stream:
            json.dump(state, stream)
        with open(self.analytics_file, 'w', encoding='utf-8') as stream:
            stream.write(json.dumps({'trade_id': 'long_ADAUSDT_1', 'status': 'OPEN'}) + '\n')

    def _patch_paths(self):
        return patch.multiple(
            healthcheck,
            STATE_FILE=self.state_file,
            TRADE_ANALYTICS=self.analytics_file,
            DECISION_SNAPSHOTS=self.snapshots_file,
            TRADES_LOG=self.log_file,
            LOCK_FILE=self.lock_file,
        )

    def test_default_healthcheck_is_local_and_reconciliation_is_healthy(self):
        self._write_fixture(TERMINAL_RECONCILIATION)
        output = io.StringIO()
        with self._patch_paths(), \
                patch.object(healthcheck, 'send_telegram_alert') as send_alert, \
                redirect_stdout(output):
            status = healthcheck.main()

        self.assertEqual(status, 'OK')
        send_alert.assert_not_called()
        self.assertIn('terminal Spot reconciliations for historical OPEN trades: 1', output.getvalue())

    def test_unexplained_open_warns_but_does_not_notify_by_default(self):
        self._write_fixture()
        with self._patch_paths(), \
                patch.object(healthcheck, 'send_telegram_alert') as send_alert, \
                redirect_stdout(io.StringIO()):
            status = healthcheck.main()

        self.assertEqual(status, 'WARNING')
        send_alert.assert_not_called()

    def test_notify_requires_explicit_opt_in(self):
        self._write_fixture()
        with self._patch_paths(), \
                patch.object(healthcheck, 'send_telegram_alert') as send_alert, \
                redirect_stdout(io.StringIO()):
            status = healthcheck.main(notify=True)

        self.assertEqual(status, 'WARNING')
        send_alert.assert_called_once()


class ConsumerIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state_file = os.path.join(self.tmp.name, 'state.json')
        self.analytics_file = os.path.join(self.tmp.name, 'analytics.jsonl')
        self.snapshots_file = os.path.join(self.tmp.name, 'snapshots.jsonl')
        state = {
            'positions': [],
            'spot_position_reconciliations': {'long_ADAUSDT_1': TERMINAL_RECONCILIATION},
        }
        with open(self.state_file, 'w', encoding='utf-8') as stream:
            json.dump(state, stream)
        with open(self.analytics_file, 'w', encoding='utf-8') as stream:
            stream.write(json.dumps({'trade_id': 'long_ADAUSDT_1', 'status': 'OPEN'}) + '\n')
        with open(self.snapshots_file, 'w', encoding='utf-8') as stream:
            stream.write(json.dumps({'candidates': [{'decision': 'rejected'}]}) + '\n')

    def tearDown(self):
        self.tmp.cleanup()

    def test_post_cycle_reports_reconciled_history_without_mismatch(self):
        with patch.multiple(
            post_cycle_check,
            STATE_FILE=self.state_file,
            TRADE_ANALYTICS=self.analytics_file,
            DECISION_SNAPSHOTS=self.snapshots_file,
        ):
            metrics = post_cycle_check._current_metrics()

        self.assertEqual(metrics['terminal_spot_reconciled'], ['long_ADAUSDT_1'])
        self.assertEqual(metrics['analytics_missing_in_state'], [])

    def test_telegram_health_uses_terminal_reconciliation(self):
        config = replace(
            telegram_commands.CONFIG,
            state_file=self.state_file,
            analytics_file=self.analytics_file,
            decision_snapshots_file=self.snapshots_file,
        )
        with patch.object(telegram_commands, 'CONFIG', config):
            status, warnings, errors = telegram_commands._health_summary()

        self.assertEqual(status, 'OK')
        self.assertEqual(warnings, [])
        self.assertEqual(errors, [])

    def test_dashboard_health_exposes_reconciled_count(self):
        dashboard_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'dashboard', 'app.py')
        spec = importlib.util.spec_from_file_location('dashboard_app_for_health_alignment_test', dashboard_path)
        dashboard_app = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(dashboard_app)
        config = replace(
            dashboard_app.CONFIG,
            state_file=self.state_file,
            analytics_file=self.analytics_file,
            decision_snapshots_file=self.snapshots_file,
        )
        with patch.object(dashboard_app, 'CONFIG', config):
            payload = dashboard_app._health_payload()

        self.assertEqual(payload['healthcheck'], 'OK')
        self.assertTrue(payload['state_alignment'])
        self.assertEqual(payload['terminal_spot_reconciled_open_trades'], 1)
        self.assertEqual(payload['unexplained_analytics_open_trades'], 0)


if __name__ == '__main__':
    unittest.main()
