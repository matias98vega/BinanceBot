#!/usr/bin/env python3
"""Pure helpers for comparing active state with append-only trade analytics."""


TERMINAL_SPOT_RECONCILIATIONS = frozenset({
    (
        'automatic_spot_position_reconciliation',
        'CLOSED_ON_EXCHANGE_OPEN_IN_STATE',
        'exchange_sell_fill_and_non_operable_residual',
    ),
    (
        'automatic_spot_position_reconciliation',
        'CLOSED_ON_EXCHANGE_OPEN_IN_STATE',
        'exchange_closed_state_open',
    ),
    (
        'automatic_spot_position_reconciliation',
        'STATE_QUANTITY_STALE',
        'non_operable_exchange_quantity_differs_from_state',
    ),
})


def is_terminal_spot_reconciliation(record):
    """Return whether a persisted Spot reconciliation proves state is terminal.

    The exact source/classification/reason allowlist is intentionally narrow so
    a new or incomplete reconciliation cannot silently hide a real mismatch.
    """
    if not isinstance(record, dict):
        return False
    signature = (
        record.get('source'),
        record.get('classification'),
        record.get('reason'),
    )
    return signature in TERMINAL_SPOT_RECONCILIATIONS


def classify_trade_state_alignment(open_trades, positions, spot_reconciliations=None):
    """Classify analytics/state differences without rewriting historical data."""
    open_ids = {
        trade.get('trade_id')
        for trade in open_trades or ()
        if isinstance(trade, dict) and trade.get('trade_id')
    }
    state_ids = {
        position.get('id') or position.get('trade_id')
        for position in positions or ()
        if isinstance(position, dict) and (position.get('id') or position.get('trade_id'))
    }
    raw_missing_in_state = open_ids - state_ids
    reconciliations = spot_reconciliations if isinstance(spot_reconciliations, dict) else {}
    terminal_reconciled = {
        trade_id
        for trade_id in raw_missing_in_state
        if is_terminal_spot_reconciliation(reconciliations.get(trade_id))
    }
    return {
        'analytics_open_ids': open_ids,
        'state_position_ids': state_ids,
        'state_missing_in_analytics': state_ids - open_ids,
        'raw_analytics_missing_in_state': raw_missing_in_state,
        'terminal_spot_reconciled': terminal_reconciled,
        'analytics_missing_in_state': raw_missing_in_state - terminal_reconciled,
    }
