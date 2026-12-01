import json
import os
import tempfile
import unittest
from unittest import mock

import statistical_baseline as sb


def row(i, win=None, version='v1', side='LONG', regime='bull', hour=None):
    hour = i if hour is None else hour
    return {
        'trade_id': f't{i}', 'classification': 'TRUSTED', 'is_closed': win is not None,
        'opening_timestamp': f'2026-01-{1 + hour // 24:02d}T{hour % 24:02d}:00:00Z',
        'closing_timestamp': f'2026-01-{1 + hour // 24:02d}T{hour % 24:02d}:30:00Z',
        'bot_version': version, 'side': side, 'regime': regime, 'symbol': f'S{i%4}',
        'features': {'atr': float(i + 1), 'side': side, 'regime': regime,
                     'symbol': f'S{i%4}', 'bot_version': version},
        'labels': {'binary_win': win, 'pnl_usdt': 1.0 if win else -1.0},
    }


class BaselineTests(unittest.TestCase):
    @staticmethod
    def _version_groups(size=150):
        rows = [row(i, i % 2, version='v1', hour=i * 2) for i in range(size)]
        rows += [row(200 + i, i % 2, version='v2', hour=400 + i * 2)
                 for i in range(size)]
        return sb.dependency_groups(rows)[0]

    def test_version_aware_temporal_evaluation_is_separate_and_reproducible(self):
        groups = self._version_groups()
        first = sb.version_aware_evaluation(groups, (60, 25, 25), seed=42)
        second = sb.version_aware_evaluation(groups, (60, 25, 25), seed=42)
        self.assertEqual(first, second)
        self.assertEqual({'v1', 'v2'}, set(first['cohorts']))
        for name, cohort in first['cohorts'].items():
            self.assertEqual('EVALUATED_EXPLORATORY', cohort['status'])
            self.assertEqual('MEETS_SAMPLE_FLOOR', cohort['sample_policy']['status'])
            self.assertEqual(150, cohort['eligible_rows'])
            self.assertEqual({name}, set(cohort['train']['versions']))
            self.assertEqual({name}, set(cohort['validation']['versions']))
            self.assertEqual({name}, set(cohort['test']['versions']))
            self.assertLess(cohort['train']['end'], cohort['validation']['start'])
            self.assertLess(cohort['validation']['end'], cohort['test']['start'])
            self.assertIn('majority', cohort['rules'])
            self.assertTrue(all(set(rule) == {'validation'}
                                for rule in cohort['rules'].values()))
            self.assertIn('selected_test_metrics', cohort)
            self.assertIn('majority_test_metrics', cohort)
            self.assertIn('difference_vs_majority_ci95', cohort)
        self.assertEqual('NO_CROSS_VERSION_WINNER_CLAIM', first['comparison_policy'])

    def test_sample_floor_counts_groups_and_classes_independently(self):
        rows = [row(i, i % 2, hour=2 * (i // 2)) for i in range(150)]
        groups, _ = sb.dependency_groups(rows)
        cohort = sb.version_aware_evaluation(groups)['cohorts']['v1']
        self.assertEqual('EVALUATED_EXPLORATORY', cohort['status'])
        self.assertEqual('BELOW_SAMPLE_FLOOR', cohort['sample_policy']['status'])
        self.assertEqual(['LOW_VALIDATION_GROUPS', 'LOW_TEST_GROUPS'],
                         cohort['sample_policy']['reasons'])

        rows = [row(i, i % 2, hour=i * 2) for i in range(90)]
        groups, _ = sb.dependency_groups(rows)
        cohort = sb.version_aware_evaluation(groups, (40, 15, 15))['cohorts']['v1']
        self.assertEqual('EVALUATED_EXPLORATORY', cohort['status'])
        self.assertEqual('BELOW_SAMPLE_FLOOR', cohort['sample_policy']['status'])
        self.assertIn('LOW_VALIDATION_TRADES', cohort['sample_policy']['reasons'])
        self.assertIn('LOW_VALIDATION_CLASS_COUNT', cohort['sample_policy']['reasons'])

    def test_sample_floor_is_not_assessed_without_evaluable_split(self):
        groups, _ = sb.dependency_groups([row(i, i % 2) for i in range(20)])
        cohort = sb.version_aware_evaluation(groups)['cohorts']['v1']
        self.assertEqual('NOT_ASSESSED', cohort['sample_policy']['status'])
        self.assertEqual(['INSUFFICIENT_SAMPLE'], cohort['sample_policy']['reasons'])

    def test_version_aware_fingerprint_changes_with_result_inputs(self):
        groups = self._version_groups()
        baseline = sb.version_aware_evaluation(groups, (60, 25, 25), seed=42)
        repeated = sb.version_aware_evaluation(groups, (60, 25, 25), seed=42)
        stricter = sb.version_aware_evaluation(groups, (60, 25, 60), seed=42)
        different_seed = sb.version_aware_evaluation(groups, (60, 25, 25), seed=43)
        self.assertEqual(baseline['fingerprint'], repeated['fingerprint'])
        self.assertNotEqual(baseline['fingerprint'], stricter['fingerprint'])
        self.assertNotEqual(baseline['fingerprint'], different_seed['fingerprint'])
        sourced = sb.version_aware_evaluation(
            groups, (60, 25, 25), seed=42, source_fingerprint='source-a',
        )
        self.assertNotEqual(baseline['fingerprint'], sourced['fingerprint'])
        self.assertEqual('EVALUATED_EXPLORATORY', baseline['cohorts']['v1']['status'])
        self.assertEqual('TEMPORAL_SPLIT_UNVIABLE', stricter['cohorts']['v1']['status'])

        changed = self._version_groups()
        changed[0][0]['labels']['binary_win'] = 1
        changed_result = sb.version_aware_evaluation(changed, (60, 25, 25), seed=42)
        self.assertNotEqual(baseline['fingerprint'], changed_result['fingerprint'])

    def test_version_aware_excludes_mixed_groups_without_losing_counts(self):
        groups = self._version_groups()
        mixed, _ = sb.dependency_groups([
            row(900, 1, version='v1', hour=700),
            row(901, 0, version='v2', hour=700),
        ])
        result = sb.version_aware_evaluation(groups + mixed, (60, 25, 25))
        self.assertEqual(1, result['mixed_version_groups']['count'])
        self.assertEqual(2, result['mixed_version_groups']['rows'])
        self.assertEqual(1, result['cohorts']['v1']['excluded_mixed_group_rows'])
        self.assertEqual(1, result['cohorts']['v2']['excluded_mixed_group_rows'])
        self.assertEqual(150, result['cohorts']['v1']['eligible_rows'])

    def test_version_aware_insufficient_sample_and_class_gap_fail_closed(self):
        groups, _ = sb.dependency_groups([
            row(i, i % 2, version='small', hour=i * 2) for i in range(20)
        ])
        result = sb.version_aware_evaluation(groups, (60, 25, 25))
        self.assertEqual('INSUFFICIENT_SAMPLE', result['cohorts']['small']['status'])
        self.assertNotIn('rules', result['cohorts']['small'])

        groups, _ = sb.dependency_groups([
            row(i, 1, version='one_class', hour=i * 2) for i in range(150)
        ])
        result = sb.version_aware_evaluation(groups, (60, 25, 25))
        self.assertEqual('CLASS_GAP', result['cohorts']['one_class']['status'])
        self.assertNotIn('rules', result['cohorts']['one_class'])

    def test_version_aware_requires_independent_groups_per_partition(self):
        hours = [0] * 60 + [2] * 30 + [4] * 30 + [6] * 30
        groups, _ = sb.dependency_groups([
            row(i, i % 2, version='v1', hour=hour) for i, hour in enumerate(hours)
        ])
        result = sb.version_aware_evaluation(groups, (60, 25, 25))
        cohort = result['cohorts']['v1']
        self.assertEqual('INSUFFICIENT_INDEPENDENT_GROUPS', cohort['status'])
        self.assertNotIn('rules', cohort)

    def test_version_aware_unknown_version_is_not_silently_promoted(self):
        items = [row(0, 1, version=None, hour=0),
                 row(1, 0, version='  ', hour=2)]
        groups, _ = sb.dependency_groups(items)
        result = sb.version_aware_evaluation(groups, (60, 25, 25))
        self.assertEqual('UNKNOWN_VERSION', result['cohorts']['UNKNOWN_VERSION']['status'])
        self.assertEqual(2, result['cohorts']['UNKNOWN_VERSION']['total_rows'])

    def test_run_baseline_exposes_version_report_even_when_global_split_blocks(self):
        rows = [row(i, i % 2, version='v1', hour=i * 2) for i in range(10)]
        with mock.patch.object(sb, 'load_trusted', return_value=(rows, {}, set())):
            result = sb.run_baseline()
            stricter = sb.run_baseline(min_test=60)
        self.assertFalse(result['ready_for_xgboost_experiment'])
        self.assertEqual('INSUFFICIENT_SAMPLE',
                         result['version_aware_evaluation']['cohorts']['v1']['status'])
        self.assertEqual(result['fingerprint'], stricter['fingerprint'])
        self.assertNotEqual(result['version_aware_evaluation']['fingerprint'],
                            stricter['version_aware_evaluation']['fingerprint'])

    def test_trusted_closed_only(self):
        rows = [row(0, 1), row(1, 0), row(2, None)]
        rows[1]['classification'] = 'PARTIAL'
        with tempfile.NamedTemporaryFile('w', delete=False) as f:
            for item in rows:
                f.write(json.dumps(item) + '\n')
            path = f.name
        try:
            loaded, _, _ = sb.load_trusted(path)
            self.assertEqual(['t0'], [x['trade_id'] for x in loaded])
        finally:
            os.unlink(path)

    def test_dependency_same_hour(self):
        groups, report = sb.dependency_groups([row(0, 1, hour=0), row(1, 0, hour=0), row(2, 1, hour=2)])
        self.assertEqual([2, 1], list(map(len, groups)))
        self.assertEqual(2, report['group_count'])

    def test_groups_never_cross_split(self):
        groups, _ = sb.dependency_groups([row(i, i % 2, hour=i * 2) for i in range(120)])
        split = sb.temporal_split(groups, (20, 10, 10))
        ids = [{r['dependency_group_id'] for r in part} for part in split['parts']]
        self.assertFalse(ids[0] & ids[1] or ids[1] & ids[2] or ids[0] & ids[2])

    def test_split_reproducible(self):
        groups, _ = sb.dependency_groups([row(i, i % 2, hour=i * 2) for i in range(120)])
        self.assertEqual(sb.temporal_split(groups, (20, 10, 10))['profiles'],
                         sb.temporal_split(groups, (20, 10, 10))['profiles'])

    def test_split_insufficient(self):
        self.assertFalse(sb.temporal_split([[row(0, 1)]], (2, 2, 2))['viable'])

    def test_majority_uses_train(self):
        train = [row(i, 1 if i < 8 else 0) for i in range(10)]
        self.assertEqual([1, 1], sb._rule(train, [row(11, 0), row(12, 0)], 'majority').tolist())

    def test_prior(self):
        train = [row(i, i < 3) for i in range(4)]
        self.assertEqual(.75, sb._rule(train, [row(5, 0)], 'prior')[0])

    def test_side_fallback(self):
        train = [row(i, i % 2, side='LONG') for i in range(12)]
        self.assertEqual(.5, sb._rule(train, [row(20, 1, side='SHORT')], 'side')[0])

    def test_regime_fallback(self):
        train = [row(i, i % 2, regime='bull') for i in range(12)]
        self.assertEqual(.5, sb._rule(train, [row(20, 1, regime='bear')], 'regime')[0])

    def test_metrics_single_class(self):
        result = sb.metrics([1, 1], sb.np.array([.6, .8]))
        self.assertIsNone(result['roc_auc'])
        self.assertIn('brier_score', result)

    def test_economic_no_gains(self):
        result = sb.economic([row(0, 0), row(1, 0)], [.9, .9])
        self.assertEqual(0.0, result['profit_factor'])
        self.assertGreaterEqual(result['drawdown'], 0)

    def test_stability_detects_psi(self):
        a = [row(i, i % 2) for i in range(30)]
        b = [row(i + 40, i % 2) for i in range(15)]
        c = [row(i + 70, i % 2) for i in range(15)]
        for r in b + c:
            r['features']['atr'] += 1000
        self.assertEqual('HIGH_SHIFT', sb.stability(a, b, c, ['atr'], [])['features']['atr']['status'])

    def test_unseen_category(self):
        a = [row(i, i % 2, side='LONG') for i in range(20)]
        b = [row(30 + i, i % 2, side='SHORT') for i in range(10)]
        result = sb.stability(a, b, b, [], ['side'])
        self.assertEqual(['SHORT'], result['features']['side']['unseen_categories'])

    def test_fingerprint_stable(self):
        self.assertEqual(sb._fp({'x': 1}), sb._fp({'x': 1}))

    def test_no_output_by_default(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(sb, 'run_baseline', return_value={'fingerprint':'x','dataset_profile':{'trades':0},'dependency_groups':{'group_count':0},'temporal_split':{},'ready_for_xgboost_experiment':False,'blocking_reasons':['x']}):
                sb.main([])
            self.assertEqual([], os.listdir(d))

    def test_output_artifacts(self):
        with tempfile.TemporaryDirectory() as d:
            sample = {'fingerprint':'x'}
            sb.write_artifacts(sample, d)
            self.assertEqual(13, len(os.listdir(d)))
            self.assertTrue(os.path.isfile(os.path.join(d, 'version_aware_evaluation.json')))


if __name__ == '__main__':
    unittest.main()
