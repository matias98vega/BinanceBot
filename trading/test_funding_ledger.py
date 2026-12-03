#!/usr/bin/env python3
"""Futures funding booked in the capital ledger (audit F-33)."""

import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault('BINANCE_API_KEY', 'test')
os.environ.setdefault('BINANCE_API_SECRET', 'test')

import capital_ledger
import funding_ledger as fl

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)


def _ms(dt):
    return int(dt.timestamp() * 1000)


def _event(tran, when, income, symbol='XUSDT'):
    return {'tranId': tran, 'time': _ms(when), 'income': str(income), 'asset': 'USDT',
            'symbol': symbol, 'incomeType': 'FUNDING_FEE'}


class _Client:
    def __init__(self, events):
        self.events, self.calls = events, []

    def futures_signed(self, method, path, params):
        assert (method, path, params['incomeType']) == ('GET', '/fapi/v1/income', 'FUNDING_FEE')
        self.calls.append(params)
        return [e for e in self.events if params['startTime'] <= e['time'] <= params['endTime']][:params['limit']]


class FundingLedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ledger = os.path.join(self.tmp.name, 'capital_ledger.jsonl')
        self.status = os.path.join(self.tmp.name, 'funding_sync.json')

    def tearDown(self):
        self.tmp.cleanup()

    def _sync(self, client, now=NOW, force=False):
        return fl.sync(client, ledger_file=self.ledger, status_file=self.status, now=now, force=force)

    def _funding(self):
        return [r for r in capital_ledger.read_history(self.ledger) if r.get('type') == 'funding_fee']

    def test_books_each_event_once_with_event_time(self):
        events = [_event(1, NOW - timedelta(hours=16), -0.01), _event(2, NOW - timedelta(hours=8), 0.004)]
        self.assertEqual(2, self._sync(_Client(events)))
        rows = self._funding()
        self.assertEqual(['funding:1', 'funding:2'], [r['reference_id'] for r in rows])
        self.assertEqual(-0.01, rows[0]['amount'])
        self.assertEqual('2026-12-05T20:00:00Z', rows[0]['timestamp'])
        self.assertEqual(0, self._sync(_Client(events), now=NOW + timedelta(hours=2)))
        self.assertEqual(2, len(self._funding()))

    def test_runs_at_most_once_an_hour(self):
        client = _Client([_event(1, NOW - timedelta(hours=1), -0.01)])
        self._sync(client)
        self.assertEqual(0, self._sync(client, now=NOW + timedelta(minutes=30)))
        self.assertEqual(1, len(client.calls))

    def test_events_before_start_or_adjustment_are_not_booked(self):
        capital_ledger.record_movement(capital_ledger.TYPE_REALIZED_PNL, -19.6, source='operator',
                                       reference_id=fl.HISTORICAL_ADJUSTMENT_REFERENCE,
                                       timestamp='2026-12-05T10:00:00Z', ledger_file=self.ledger)
        events = [_event(1, datetime(2026, 12, 3, 16, tzinfo=timezone.utc), -0.5),
                  _event(2, datetime(2026, 12, 5, 8, tzinfo=timezone.utc), -0.2),
                  _event(3, datetime(2026, 12, 5, 16, tzinfo=timezone.utc), -0.1)]
        self.assertEqual(1, self._sync(_Client(events)))
        self.assertEqual(['funding:3'], [r['reference_id'] for r in self._funding()])

    def test_pages_until_short_page(self):
        events = [_event(i, NOW - timedelta(hours=40) + timedelta(seconds=i), -0.001) for i in range(1100)]
        self.assertEqual(1100, self._sync(_Client(events)))

    def test_same_millisecond_events_across_pages_are_all_booked(self):
        when = NOW - timedelta(hours=8)
        events = [_event(i, NOW - timedelta(hours=9) + timedelta(seconds=i), -0.001) for i in range(999)]
        events += [_event(1000 + i, when, -0.002, symbol=f'S{i}USDT') for i in range(3)]
        self.assertEqual(1002, self._sync(_Client(events)))

    def test_event_at_start_midnight_is_booked_and_non_usdt_skipped(self):
        events = [_event(1, fl.FUNDING_START, -0.02),
                  dict(_event(2, NOW - timedelta(hours=1), -0.0001), asset='BNB')]
        self.assertEqual(1, self._sync(_Client(events)))
        self.assertEqual(['funding:1'], [r['reference_id'] for r in self._funding()])

    def test_before_start_date_does_not_query(self):
        client = _Client([])
        with patch.object(fl, '_ledger_state') as ledger:
            self.assertEqual(0, self._sync(client, now=fl.FUNDING_START - timedelta(hours=1)))
        self.assertEqual([], client.calls)
        ledger.assert_not_called()

    def test_api_error_leaves_status_untouched(self):
        class _Bad(_Client):
            def futures_signed(self, *a):
                raise TimeoutError()
        with self.assertRaises(TimeoutError):
            self._sync(_Bad([]))
        self.assertFalse(os.path.exists(self.status))

    def test_test_process_never_writes_production_files(self):
        with patch.object(fl, '_load_status') as load:
            self.assertEqual(0, fl.sync(_Client([])))
        load.assert_not_called()

    def test_accounting_counts_booked_funding(self):
        import capital_accounting
        capital_ledger.record_movement(capital_ledger.TYPE_INITIAL_CAPITAL, 50.0, source='bootstrap',
                                       reference_id='bootstrap', metadata={'baseline_unrealized_pnl': 0.0},
                                       timestamp='2026-12-01T00:00:00Z', ledger_file=self.ledger)
        self._sync(_Client([_event(1, NOW - timedelta(hours=8), -0.25)]))
        summary = capital_accounting.get_accounting_summary(current_equity=49.75, ledger_file=self.ledger,
                                                            unrealized_pnl=0.0)
        self.assertEqual(-0.25, summary['funding'])
        self.assertEqual('ALIGNED', summary['accounting_status'])


if __name__ == '__main__':
    unittest.main()
