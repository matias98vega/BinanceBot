#!/usr/bin/env python3
"""Offline regressions for partial Spot exits whose fee is charged in the base asset (audit F-24).

Reproduces the production BNBUSDT incident: BNB pays trading fees, so after
the partial SELL the BNB balance is lower than (before - executed) by the fee.
The bot treated that as a balance mismatch, left the position unprotected and
locked in recovery indefinitely.
"""

import os
import sys
import unittest
from decimal import Decimal

sys.path.insert(0, os.path.dirname(__file__))

import partial_spot_long
from test_partial_spot_long import OfflinePartialClient, _position

MANAGED = '0.034'
EXTRA = '0.00085229'
EXECUTED = Decimal('0.017')
BASE_FEE = Decimal('0.00001275')


class BaseFeeClient(OfflinePartialClient):
    """Offline client whose SELL fee is taken from the base asset balance."""

    def __init__(self, trades_readable=True, extra=EXTRA):
        super().__init__(managed=MANAGED, extra=extra)
        self.executed = EXECUTED
        self.price = 566.12
        self.trades_readable = trades_readable
        self.filters.update({
            'step_size': '0.001', 'min_qty': '0.001', 'market_step_size': '0.001',
            'market_min_qty': '0.001', 'min_notional': '5', 'tick_size': '0.01',
        })

    def _fill(self, params):
        order = super()._fill(params)
        self.total -= BASE_FEE
        self.last_order['cummulativeQuoteQty'] = str(EXECUTED * Decimal('566.12'))
        order['cummulativeQuoteQty'] = self.last_order['cummulativeQuoteQty']
        return order

    def spot_signed(self, method, path, params=None):
        if method == 'GET' and path == '/api/v3/myTrades' and self.trades_readable:
            return [{'orderId': 500, 'symbol': 'BTCUSDT', 'qty': str(EXECUTED),
                     'commission': str(BASE_FEE), 'commissionAsset': 'BTC'}]
        raise RuntimeError(f'offline: {method} {path} unavailable')


def _bnb_like_position():
    pos = _position(quantity=float(MANAGED))
    pos.update(entry_price=562.06, tp=569.4, sl=556.44)
    return pos


class PartialSpotBaseFeeTests(unittest.TestCase):
    def test_partial_with_base_asset_fee_is_protected_not_locked(self):
        client = BaseFeeClient()
        pos = _bnb_like_position()
        result = partial_spot_long.attempt_partial_long_spot(client, pos, 566.12)

        self.assertEqual(result['status'], 'PARTIAL_EXECUTED_PROTECTED', result)
        self.assertEqual(client.oco_calls[-1]['quantity'], '0.017')
        self.assertFalse(pos.get('recovery_pending'))

    def test_unreadable_trades_keep_the_strict_fail_closed_check(self):
        client = BaseFeeClient(trades_readable=False)
        pos = _bnb_like_position()
        result = partial_spot_long.attempt_partial_long_spot(client, pos, 566.12)

        self.assertEqual(result['status'], 'BALANCE_EXECUTION_MISMATCH')
        self.assertTrue(pos.get('recovery_pending'))

    def test_fee_paid_from_managed_remainder_protects_what_is_free(self):
        # No spare base inventory: the fee comes out of the remainder itself,
        # so only 0.017 - fee is free; protect the step-floored free amount.
        client = BaseFeeClient(extra='0')
        pos = _bnb_like_position()
        result = partial_spot_long.attempt_partial_long_spot(client, pos, 566.12)

        self.assertEqual(result['status'], 'PARTIAL_EXECUTED_PROTECTED', result)
        self.assertEqual(client.oco_calls[-1]['quantity'], '0.016')
        self.assertFalse(pos.get('recovery_pending'))

    def test_locked_recovery_with_fee_from_managed_remainder_protects_free(self):
        client, pos = self._locked_like_production(extra='0')
        client.trades_readable = True

        result = partial_spot_long.reconcile_pending_partial_long_spot(client, pos)

        self.assertEqual(result['status'], 'CONFIRMED_PARTIAL_PROTECTED', result)
        self.assertEqual(client.oco_calls[-1]['quantity'], '0.016')
        self.assertFalse(pos.get('recovery_pending'))

    def test_unexplained_shortfall_larger_than_fee_stays_locked(self):
        client, pos = self._locked_like_production(extra='0')
        client.trades_readable = True
        client.total -= Decimal('0.002')  # missing balance not explained by the fee

        result = partial_spot_long.reconcile_pending_partial_long_spot(client, pos)

        self.assertEqual(result['status'], 'BALANCE_OR_ORDER_MISMATCH')
        self.assertTrue(pos.get('recovery_pending'))
        self.assertFalse(client.oco_calls)

    def _locked_like_production(self, extra=EXTRA):
        # Production shape: the partial SELL executed, the fee was taken in the
        # base asset and the bot (unable to account for it) locked the
        # position in recovery without protection.
        client = BaseFeeClient(trades_readable=False, extra=extra)
        pos = _bnb_like_position()
        result = partial_spot_long.attempt_partial_long_spot(client, pos, 566.12)
        self.assertEqual(result['status'], 'BALANCE_EXECUTION_MISMATCH')
        self.assertTrue(pos.get('recovery_pending'))
        return client, pos

    def test_locked_recovery_with_base_asset_fee_reconciles_and_protects(self):
        client, pos = self._locked_like_production()
        client.trades_readable = True

        result = partial_spot_long.reconcile_pending_partial_long_spot(client, pos)

        self.assertEqual(result['status'], 'CONFIRMED_PARTIAL_PROTECTED', result)
        self.assertEqual(client.oco_calls[-1]['quantity'], '0.017')
        self.assertFalse(pos.get('recovery_pending'))
        self.assertEqual(pos['quantity'], 0.017)

    def test_locked_recovery_without_fee_evidence_stays_locked(self):
        client, pos = self._locked_like_production()

        result = partial_spot_long.reconcile_pending_partial_long_spot(client, pos)

        self.assertEqual(result['status'], 'BALANCE_OR_ORDER_MISMATCH')
        self.assertTrue(pos.get('recovery_pending'))
        self.assertFalse(client.oco_calls)


if __name__ == '__main__':
    unittest.main()
