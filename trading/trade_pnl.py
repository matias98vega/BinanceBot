#!/usr/bin/env python3
"""Net trade PnL estimates (audit F-34).

Before v1.16 every close path computed ``(exit - entry) * qty * (1 - 2 * fee)``.
That scales the profit instead of paying the fees, so a trade closed at its
entry price booked 0 instead of a loss, and LONG entries ignored the cost of
the bought coins that could not be sold (exchange fee in the base asset and
step-size remainder, the Spot "dust").

These helpers subtract the fees on the traded notional and, for LONG
positions opened from v1.16 on, use the full USDT cost of the entry spread
over the managed quantity. They remain estimates: the exact commission is in
the exchange fills (see F-33 for the ledger side).
"""

import config


def _rate(name, default):
    try:
        return float(getattr(config, name, default))
    except (TypeError, ValueError):
        return default


def spot_fee_rate():
    return _rate('SPOT_FEE_RATE', 0.001)


def futures_fee_rate():
    return _rate('FUTURES_FEE_RATE', 0.0005)


def _float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def long_cost_basis(pos):
    """USDT cost per managed unit of a LONG, and whether it already pays the entry fee.

    Positions opened from v1.16 store the whole quote spent on the buy
    (``entry_cost_usdt``) and the quantity the bot manages after fees and
    rounding (``entry_managed_qty``); the unsellable remainder is charged to the
    managed coins. Older positions fall back to the fill price.
    """
    pos = pos or {}
    cost = _float(pos.get('entry_cost_usdt'))
    managed = _float(pos.get('entry_managed_qty'))
    if cost and managed and cost > 0 and managed > 0:
        return cost / managed, True
    return float(pos.get('entry_price') or 0.0), False


def long_net_pnl(pos, exit_price, qty):
    """Net PnL of selling ``qty`` of a LONG at ``exit_price``."""
    exit_price = float(exit_price or 0.0)
    qty = float(qty or 0.0)
    basis, entry_fee_included = long_cost_basis(pos)
    rate = spot_fee_rate()
    fees = exit_price * qty * rate
    if not entry_fee_included:
        fees += basis * qty * rate
    return (exit_price - basis) * qty - fees


def short_net_pnl(entry_price, exit_price, qty):
    """Net PnL of buying back ``qty`` of a SHORT opened at ``entry_price``."""
    entry_price = float(entry_price or 0.0)
    exit_price = float(exit_price or 0.0)
    qty = float(qty or 0.0)
    return (entry_price - exit_price) * qty - (entry_price + exit_price) * qty * futures_fee_rate()
