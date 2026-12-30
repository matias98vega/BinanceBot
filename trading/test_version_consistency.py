import contextlib
import io
import json
import os
import tempfile
import unittest

import capability_history
import check_version_consistency
import version_history


class CapabilityHistoryTests(unittest.TestCase):
    def test_registry_ids_and_commits_are_valid(self):
        ids = capability_history.capability_ids()
        self.assertEqual(len(ids), len(set(ids)))
        report = check_version_consistency.validate(trades_path='/missing', commit_checker=lambda commit: bool(commit))
        self.assertTrue(report['valid'], report)

    def test_behavioral_and_non_behavioral_contract(self):
        sizing = next(x for x in capability_history.CAPABILITIES if x['id'] == 'sizing-v2')
        capture = next(x for x in capability_history.CAPABILITIES if x['id'] == 'feature-capture-v2')
        self.assertTrue(sizing['behavioral'])
        self.assertEqual(('v1.2-sizing-v2',), sizing['bot_versions'])
        self.assertFalse(capture['behavioral'])

    def test_spot_market_guard_capability_references_behavior_commit(self):
        capability = next(x for x in capability_history.CAPABILITIES if x['id'] == 'spot-market-status-guard-v1')
        self.assertEqual('ACTIVE', capability['status'])
        self.assertTrue(capability['behavioral'])
        self.assertTrue(capability['affects_execution'])
        self.assertFalse(capability['affects_trade_selection'])
        self.assertFalse(capability['affects_trade_management'])
        self.assertFalse(capability['affects_accounting'])
        self.assertTrue(capability['affects_observability'])
        self.assertEqual(('v1.4-spot-market-status-guard',), capability['bot_versions'])
        self.assertEqual('partial-quantity-integrity-v1', capability['predecessor'])
        self.assertEqual('7f3c8dcffdeb699a913b6324159b88a081b04d22', capability['introduced_by_commit'])
        self.assertTrue(capability_history.requires_bot_version({'affects_execution': True}))

    def test_preventive_futures_close_capability_references_fix_commit(self):
        capability = next(
            item for item in capability_history.CAPABILITIES
            if item['id'] == 'preventive-futures-close-confirmation-v1'
        )
        self.assertEqual('IMPLEMENTED', capability['status'])
        self.assertTrue(capability['behavioral'])
        self.assertTrue(capability['affects_execution'])
        self.assertTrue(capability['affects_trade_management'])
        self.assertTrue(capability['affects_observability'])
        self.assertFalse(capability['affects_trade_selection'])
        self.assertFalse(capability['affects_accounting'])
        self.assertEqual(('v1.5-preventive-futures-close-fix',), capability['bot_versions'])
        self.assertEqual('spot-market-status-guard-v1', capability['predecessor'])
        self.assertEqual('7b181a17be705febb6b0a4d941a51ff356b609c0', capability['introduced_by_commit'])
        self.assertIn('LONG Spot is not covered', capability['notes'])

    def test_preventive_spot_close_capability_references_fix_commit(self):
        capability = next(
            item for item in capability_history.CAPABILITIES
            if item['id'] == 'preventive-spot-close-confirmation-v1'
        )
        self.assertEqual('IMPLEMENTED', capability['status'])
        self.assertTrue(capability['behavioral'])
        self.assertTrue(capability['affects_execution'])
        self.assertTrue(capability['affects_trade_management'])
        self.assertTrue(capability['affects_observability'])
        self.assertFalse(capability['affects_trade_selection'])
        self.assertFalse(capability['affects_accounting'])
        self.assertEqual(('v1.6-preventive-spot-close-fix',), capability['bot_versions'])
        self.assertEqual('preventive-futures-close-confirmation-v1', capability['predecessor'])
        self.assertEqual('8e79c537ecc2e66a532d4ecbb86559f84c989391', capability['introduced_by_commit'])
        self.assertIn('SHORT Futures behavior is unchanged', capability['notes'])
        self.assertIn('historical records are not backfilled', capability['notes'])

    def test_gate_and_model_modes(self):
        self.assertFalse(capability_history.requires_bot_version({'pre_entry_gate_mode': 'AUDIT_ONLY'}))
        self.assertTrue(capability_history.requires_bot_version({'pre_entry_gate_mode': 'ENFORCE'}))
        self.assertFalse(capability_history.requires_bot_version({'model_mode': 'SHADOW_READ_ONLY'}))
        self.assertTrue(capability_history.requires_bot_version({'model_mode': 'LIVE_FILTER'}))

    def test_feature_schema_is_independent_and_no_model_is_deployed(self):
        report = check_version_consistency.validate(trades_path='/missing', commit_checker=lambda commit: True)
        self.assertTrue(report['feature_schema_independent'])
        self.assertIsNone(report['deployed_model_version'])
        self.assertEqual('v1.19-short-only-capital', version_history.current_version())

    def test_partial_spot_quantity_safety_references_behavior_commit(self):
        capability = next(
            item for item in capability_history.CAPABILITIES
            if item['id'] == 'partial-spot-quantity-safety-v1'
        )
        self.assertEqual('IMPLEMENTED', capability['status'])
        self.assertTrue(capability['behavioral'])
        self.assertTrue(capability['affects_execution'])
        self.assertTrue(capability['affects_trade_management'])
        self.assertEqual(('v1.7-partial-spot-quantity-safety',), capability['bot_versions'])
        self.assertEqual('preventive-spot-close-confirmation-v1', capability['predecessor'])
        self.assertEqual('140eb12631fc3b5381b4b44b7989f75e5b4ef3ba', capability['introduced_by_commit'])

    def test_canonical_spot_quantity_serialization_references_behavior_commit(self):
        capability = next(
            item for item in capability_history.CAPABILITIES
            if item['id'] == 'spot-quantity-serialization-v1'
        )
        self.assertEqual('IMPLEMENTED', capability['status'])
        self.assertTrue(capability['behavioral'])
        self.assertTrue(capability['affects_execution'])
        self.assertTrue(capability['affects_trade_management'])
        self.assertEqual(('v1.7-partial-spot-quantity-safety',), capability['bot_versions'])
        self.assertEqual('partial-spot-quantity-safety-v1', capability['predecessor'])
        self.assertEqual('eeadd0a2ccdb064f34df202acf67a7b64a37895b', capability['introduced_by_commit'])

    def test_guardian_short_close_confirmation_references_behavior_commit(self):
        capability = next(
            item for item in capability_history.CAPABILITIES
            if item['id'] == 'guardian-short-close-confirmation-v1'
        )
        self.assertEqual('IMPLEMENTED', capability['status'])
        self.assertTrue(capability['behavioral'])
        self.assertTrue(capability['affects_execution'])
        self.assertTrue(capability['affects_trade_management'])
        self.assertEqual(('v1.8-guardian-short-close-fix',), capability['bot_versions'])
        self.assertEqual('spot-quantity-serialization-v1', capability['predecessor'])
        self.assertEqual('4edc6e751796b643b2dbb14661f65ddfd34dd4b0', capability['introduced_by_commit'])

    def test_short_cycle_close_confirmation_references_behavior_commit(self):
        capability = next(
            item for item in capability_history.CAPABILITIES
            if item['id'] == 'short-cycle-close-confirmation-v1'
        )
        self.assertEqual('IMPLEMENTED', capability['status'])
        self.assertTrue(capability['behavioral'])
        self.assertEqual(('v1.8-guardian-short-close-fix',), capability['bot_versions'])
        self.assertEqual('guardian-short-close-confirmation-v1', capability['predecessor'])
        self.assertEqual('bcae7d94206cc322ae08cb8622b5c2ad9000333a', capability['introduced_by_commit'])

    def test_idempotent_entry_orders_references_behavior_commit(self):
        capability = next(
            item for item in capability_history.CAPABILITIES
            if item['id'] == 'idempotent-entry-orders-v1'
        )
        self.assertEqual('IMPLEMENTED', capability['status'])
        self.assertTrue(capability['behavioral'])
        self.assertEqual(('v1.9-idempotent-entry-orders',), capability['bot_versions'])
        self.assertEqual('short-cycle-close-confirmation-v1', capability['predecessor'])
        self.assertEqual('05b36c13601fdf31c5254a48951c52e9c9d4af49', capability['introduced_by_commit'])

    def test_deploy_entry_drain_references_behavior_commit(self):
        capability = next(
            item for item in capability_history.CAPABILITIES
            if item['id'] == 'deploy-entry-drain-v1'
        )
        self.assertTrue(capability['behavioral'])
        self.assertTrue(capability['affects_trade_selection'])
        self.assertEqual(('v1.9-idempotent-entry-orders',), capability['bot_versions'])
        self.assertEqual('5462f028e1c0a413fb3ebc55f75f61e9879a9a1c', capability['introduced_by_commit'])

    def test_risk_state_safety_references_behavior_commit(self):
        capability = next(
            item for item in capability_history.CAPABILITIES
            if item['id'] == 'risk-state-safety-v1'
        )
        self.assertTrue(capability['behavioral'])
        self.assertEqual(('v1.9-idempotent-entry-orders',), capability['bot_versions'])
        self.assertEqual('0bbccf1bbba9d8284b4cf2ca38513e0ca283a117', capability['introduced_by_commit'])

    def test_long_oco_protection_recovery_references_behavior_commit(self):
        capability = next(
            item for item in capability_history.CAPABILITIES
            if item['id'] == 'long-oco-protection-recovery-v1'
        )
        self.assertEqual('IMPLEMENTED', capability['status'])
        self.assertTrue(capability['behavioral'])
        self.assertEqual(('v1.10-long-oco-protection-recovery',), capability['bot_versions'])
        self.assertEqual('bcdd187aae4afd6146f2ab6c925aaa11d8dc8b24', capability['introduced_by_commit'])

    def test_protective_order_idempotency_references_behavior_commit(self):
        capability = next(
            item for item in capability_history.CAPABILITIES
            if item['id'] == 'protective-order-idempotency-v1'
        )
        self.assertEqual('IMPLEMENTED', capability['status'])
        self.assertTrue(capability['behavioral'])
        self.assertEqual(('v1.11-protective-order-idempotency',), capability['bot_versions'])
        self.assertEqual('74d85cfe9097f13c417baac37ce8770030040136', capability['introduced_by_commit'])

    def test_approved_risk_guards_reference_behavior_commit(self):
        capability = next(
            item for item in capability_history.CAPABILITIES
            if item['id'] == 'approved-risk-guards-v1'
        )
        self.assertEqual('IMPLEMENTED', capability['status'])
        self.assertTrue(capability['behavioral'])
        self.assertEqual(('v1.12-approved-risk-guards',), capability['bot_versions'])
        self.assertEqual('6aebfca8a45681a78cf9a720fc13ba5b5a01a754', capability['introduced_by_commit'])

    def test_execution_follow_ups_reference_behavior_commit(self):
        capability = next(
            item for item in capability_history.CAPABILITIES
            if item['id'] == 'execution-follow-ups-v1'
        )
        self.assertEqual('IMPLEMENTED', capability['status'])
        self.assertTrue(capability['behavioral'])
        self.assertEqual(('v1.13-execution-follow-ups',), capability['bot_versions'])
        self.assertEqual('e194d7451b2f4692aa926020115650b12df96349', capability['introduced_by_commit'])

    def test_closed_candle_volume_references_behavior_commit(self):
        capability = next(
            item for item in capability_history.CAPABILITIES
            if item['id'] == 'closed-candle-volume-v1'
        )
        self.assertEqual('IMPLEMENTED', capability['status'])
        self.assertTrue(capability['behavioral'])
        self.assertEqual(('v1.14-closed-candle-volume',), capability['bot_versions'])
        self.assertEqual('29be2be77cc68738e8919429386edd43f6cd1c14', capability['introduced_by_commit'])

    def test_long_entry_pause_references_behavior_commit(self):
        capability = next(
            item for item in capability_history.CAPABILITIES
            if item['id'] == 'long-entry-pause-v1'
        )
        self.assertEqual('IMPLEMENTED', capability['status'])
        self.assertTrue(capability['behavioral'])
        self.assertEqual(('v1.15-long-entry-pause',), capability['bot_versions'])
        self.assertEqual('3384b09b969d5163f3a90733e4d12c26882934dd', capability['introduced_by_commit'])

    def test_net_pnl_accounting_references_behavior_commit(self):
        capability = next(
            item for item in capability_history.CAPABILITIES
            if item['id'] == 'net-pnl-accounting-v1'
        )
        self.assertEqual('IMPLEMENTED', capability['status'])
        self.assertTrue(capability['behavioral'])
        self.assertEqual(('v1.16-net-pnl-accounting',), capability['bot_versions'])
        self.assertEqual('e1b775df925e5b5a831f62b803500fb70706883b', capability['introduced_by_commit'])

    def test_dust_cleaning_references_behavior_commit(self):
        capability = next(
            item for item in capability_history.CAPABILITIES
            if item['id'] == 'dust-cleaning-v1'
        )
        self.assertEqual('IMPLEMENTED', capability['status'])
        self.assertTrue(capability['behavioral'])
        self.assertEqual(('v1.17-dust-cleaning',), capability['bot_versions'])
        self.assertEqual('68ac5312b6b1a98bb6383cc8db706b7582c43268', capability['introduced_by_commit'])

    def test_native_algo_stops_references_behavior_commit(self):
        capability = next(
            item for item in capability_history.CAPABILITIES
            if item['id'] == 'native-algo-stops-v1'
        )
        self.assertEqual('IMPLEMENTED', capability['status'])
        self.assertTrue(capability['behavioral'])
        self.assertEqual(('v1.18-native-algo-stops',), capability['bot_versions'])
        self.assertEqual('8355ef36a81aaacdf04053485a5b8aa5b78b53bf', capability['introduced_by_commit'])

    def test_short_only_capital_references_behavior_commit(self):
        capability = next(
            item for item in capability_history.CAPABILITIES
            if item['id'] == 'short-only-capital-v1'
        )
        self.assertEqual('IMPLEMENTED', capability['status'])
        self.assertTrue(capability['behavioral'])
        self.assertEqual(('v1.19-short-only-capital',), capability['bot_versions'])
        self.assertEqual('8f658baaab871d341be0a669b81735dedaab9cbc', capability['introduced_by_commit'])

    def _write_release_metadata(self, directory, *, tamper=False):
        release_commit = '9cb86796645b913c844e1170729a745f482fbb98'
        commits = sorted({str(item.get('introduced_by_commit') or '') for item in capability_history.CAPABILITIES})
        if tamper:
            commits = commits[:-1]
        metadata = {
            'schema_version': 1,
            'release_commit': release_commit,
            'registry_sha256': check_version_consistency._registry_sha256(),
            'verified_commits': commits,
        }
        with open(os.path.join(directory, '.release-commit'), 'w', encoding='ascii') as stream:
            stream.write(release_commit + '\n')
        with open(os.path.join(directory, '.release-version-commits.json'), 'w', encoding='utf-8') as stream:
            json.dump(metadata, stream)

    def test_gitless_release_uses_registry_bound_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._write_release_metadata(tmp)
            report = check_version_consistency.validate(project_dir=tmp, trades_path='/missing')
        self.assertTrue(report['strict_valid'], report)
        self.assertEqual('release_metadata', report['commit_validation_source'])
        self.assertEqual('9cb86796645b913c844e1170729a745f482fbb98', report['release_commit'])

    def test_gitless_tree_without_release_metadata_remains_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = check_version_consistency.validate(project_dir=tmp, trades_path='/missing')
        self.assertFalse(report['strict_valid'])
        self.assertEqual('unavailable', report['commit_validation_source'])
        self.assertTrue(all(item['code'] == 'UNKNOWN_INTRODUCING_COMMIT' for item in report['errors']))

    def test_tampered_release_metadata_remains_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._write_release_metadata(tmp, tamper=True)
            report = check_version_consistency.validate(project_dir=tmp, trades_path='/missing')
        self.assertFalse(report['strict_valid'])
        self.assertEqual('unavailable', report['commit_validation_source'])


class TradeVersionConsistencyTests(unittest.TestCase):
    def _report(self, rows):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'trades.jsonl')
            with open(path, 'w', encoding='utf-8') as stream:
                for row in rows:
                    stream.write(json.dumps(row) + '\n')
            with open(path, 'rb') as stream:
                before = stream.read()
            report = check_version_consistency.validate(trades_path=path, commit_checker=lambda commit: True)
            with open(path, 'rb') as stream:
                after = stream.read()
            self.assertEqual(before, after, 'validator must be read-only')
            return report

    def test_opening_version_survives_close_and_partial(self):
        rows = [
            {'event_type':'TRADE_OPEN','status':'OPEN','trade_id':'t1','bot_version':'v1.0-alpha'},
            {'event_type':'TRADE_CLOSE','status':'CLOSED','trade_id':'t1:partial','bot_version':'v1.0-alpha'},
            {'event_type':'TRADE_CLOSE','status':'CLOSED','trade_id':'t1','bot_version':'v1.0-alpha'},
        ]
        self.assertTrue(self._report(rows)['valid'])

    def test_legacy_unknown_is_explicit_warning(self):
        report = self._report([{'event_type':'TRADE_CLOSE','trade_id':'legacy-close'}])
        self.assertTrue(report['valid'])
        self.assertEqual('LEGACY_OR_UNMATCHED_CLOSE', report['warnings'][0]['code'])

    def test_known_conflict_is_warning_and_strict_valid(self):
        trade_id = 'short_EWYUSDT_1783476970'
        report = self._report([
            {'event_type':'TRADE_OPEN','status':'OPEN','trade_id':trade_id,'bot_version':'v1.0-alpha'},
            {'event_type':'TRADE_CLOSE','trade_id':trade_id,'bot_version':'v1.1-observability-hardening'},
        ])
        self.assertTrue(report['strict_valid'])
        self.assertEqual('KNOWN_IMMUTABLE_HISTORICAL_VERSION_CONFLICT', report['warnings'][0]['code'])
        self.assertEqual('v1.0-alpha', report['warnings'][0]['canonical_version'])

    def test_new_conflict_fails_strict(self):
        report = self._report([
            {'event_type':'TRADE_OPEN','status':'OPEN','trade_id':'new','bot_version':'v1.0-alpha'},
            {'event_type':'TRADE_CLOSE','trade_id':'new','bot_version':'v1.1-observability-hardening'},
        ])
        self.assertFalse(report['strict_valid'])
        self.assertEqual('NEW_HISTORICAL_VERSION_CONFLICT', report['errors'][0]['code'])

    def test_cli_json_explain_and_strict(self):
        for args in (['--json'], ['--explain'], ['--strict']):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = check_version_consistency.main(args + ['--trades', '/missing'])
            self.assertEqual(0, code)
            self.assertTrue(output.getvalue().strip())


if __name__ == '__main__':
    unittest.main()
