#!/usr/bin/env python3
"""Offline regressions for the Guardian LONG software stop-loss (audit F-07).

A failed balance or filter read must never be treated as "balance is zero,
position already closed": that dropped a live LONG from state.
"""

import json
import os
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault('BINANCE_API_KEY', 'test')
os.environ.setdefault('BINANCE_API_SECRET', 'test')

import sl_guardian

FILTERS = {'step_size': 0.1, 'min_qty': 0.1, 'min_notional': 1.0}


class GuardianLongCloseTests(unittest.TestCase):
    def test_balance_read_failure_is_unknown_not_closed(self):
        with patch.object(sl_guardian.BINANCE, 'get_spot_filters', return_value=FILTERS), \
             patch.object(sl_guardian.BINANCE, 'get_asset_spot', side_effect=TimeoutError('read failed')), \
             patch.object(sl_guardian.BINANCE, 'spot_signed') as post, \
             patch('decision_timeline.record_guardian_event'):
            status, qty = sl_guardian._close_spot_market('ETHUSDT', 5.0, 1.0)
        self.assertEqual(status, 'balance_unknown')
        self.assertEqual(qty, 0.0)
        post.assert_not_called()

    def test_filter_read_failure_is_unknown_not_closed(self):
        with patch.object(sl_guardian.BINANCE, 'get_spot_filters', side_effect=TimeoutError('read failed')), \
             patch.object(sl_guardian.BINANCE, 'spot_signed') as post, \
             patch('decision_timeline.record_guardian_event'):
            status, _ = sl_guardian._close_spot_market('ETHUSDT', 5.0, 1.0)
        self.assertEqual(status, 'balance_unknown')
        post.assert_not_called()

    def _zero_free(self, account):
        with patch.object(sl_guardian.BINANCE, 'get_spot_filters', return_value=FILTERS), \
             patch.object(sl_guardian.BINANCE, 'get_asset_spot', return_value=0.0), \
             patch.object(sl_guardian.BINANCE, 'get_spot_account', **account), \
             patch('decision_timeline.record_guardian_event'):
            status, _ = sl_guardian._close_spot_market('ETHUSDT', 5.0, 1.0)
        return status

    def test_real_zero_balance_is_still_already_closed(self):
        status = self._zero_free({'return_value': {'balances': [{'asset': 'ETH', 'free': '0', 'locked': '0'}]}})
        self.assertEqual(status, 'already_closed')

    def test_locked_balance_is_not_already_closed(self):
        # F-29: coins locked by an untracked OCO are not a closed position.
        status = self._zero_free({'return_value': {'balances': [{'asset': 'ETH', 'free': '0', 'locked': '5'}]}})
        self.assertEqual(status, 'locked')

    def test_unreadable_locked_balance_is_not_already_closed(self):
        status = self._zero_free({'side_effect': TimeoutError('simulated')})
        self.assertEqual(status, 'balance_unknown')

    def test_dust_lock_does_not_keep_a_closed_position(self):
        # A lock below the exchange minimums cannot be an untracked OCO.
        status = self._zero_free({'return_value': {'balances': [{'asset': 'ETH', 'free': '0', 'locked': '0.0001'}]}})
        self.assertEqual(status, 'already_closed')

    def test_sell_with_no_execution_is_not_closed(self):
        with patch.object(sl_guardian.BINANCE, 'get_spot_filters', return_value=FILTERS), \
             patch.object(sl_guardian.BINANCE, 'get_asset_spot', return_value=5.0), \
             patch.object(sl_guardian.BINANCE, 'spot_signed', return_value={'status': 'EXPIRED', 'executedQty': '0'}), \
             patch('decision_timeline.record_guardian_event'):
            status, qty = sl_guardian._close_spot_market('ETHUSDT', 5.0, 1.0)
        self.assertEqual(status, 'failed')
        self.assertEqual(qty, 0.0)

    def test_sell_books_executed_quantity(self):
        with patch.object(sl_guardian.BINANCE, 'get_spot_filters', return_value=FILTERS), \
             patch.object(sl_guardian.BINANCE, 'get_asset_spot', return_value=5.0), \
             patch.object(sl_guardian.BINANCE, 'spot_signed', return_value={'status': 'FILLED', 'executedQty': '4.0'}), \
             patch('decision_timeline.record_guardian_event'):
            status, qty = sl_guardian._close_spot_market('ETHUSDT', 5.0, 1.0)
        self.assertEqual(status, 'closed')
        self.assertEqual(qty, 4.0)

    def test_guardian_run_keeps_long_when_balance_is_unknown(self):
        state = {
            'positions': [{'id': 'long_ETHUSDT_1', 'symbol': 'ETHUSDT', 'direction': 'long',
                           'entry_price': 2.0, 'quantity': 5.0, 'sl': 1.5, 'tp': 3.0,
                           'oco_order_list_id': ''}],
            'trade_count': 0, 'total_pnl_usdt': 0.0, 'daily_pnl_usdt': 0.0, 'consec_sl': 0,
        }
        saved = []
        with patch.object(sl_guardian.BINANCE, 'get_spot_price', return_value=1.0), \
             patch.object(sl_guardian.BINANCE, 'get_spot_filters', return_value=FILTERS), \
             patch.object(sl_guardian.BINANCE, 'get_asset_spot', side_effect=TimeoutError('read failed')), \
             patch.object(sl_guardian.BINANCE, 'spot_signed') as post, \
             patch.object(sl_guardian, 'ANALYTICS', Mock()), \
             patch('utils.load_state', return_value=state), \
             patch('utils.save_state', side_effect=lambda s: saved.append(json.loads(json.dumps(s)))), \
             patch('utils.send_alert') as alert, \
             patch('decision_timeline.record_guardian_event'):
            sl_guardian._run()

        final = saved[-1] if saved else state
        self.assertEqual([p['id'] for p in final['positions']], ['long_ETHUSDT_1'])
        self.assertEqual(final['trade_count'], 0)
        post.assert_not_called()
        self.assertTrue(any('no se pudo cerrar LONG ETHUSDT' in str(c.args[0]) for c in alert.call_args_list))


if __name__ == '__main__':
    unittest.main()
