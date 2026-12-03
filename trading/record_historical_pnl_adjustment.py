#!/usr/bin/env python3
"""One-off historical PnL adjustment for the capital ledger (audit F-33).

Trades closed before v1.16 never reached the capital ledger, so the accounting
summary shows UNEXPLAINED_DIFFERENCE. The operator confirmed there were no
deposits or withdrawals and approved (2026-12-03) booking that difference once
as realized trading PnL.

Default mode is read-only: it observes the account (signed GETs only, no
orders, no transfers) and prints the difference. ``--apply --amount X`` writes
one ``realized_pnl`` record only if the freshly computed difference is within
``--tolerance`` of X, the observation is complete, no position is open, the
status is UNEXPLAINED_DIFFERENCE and the adjustment was not booked before. It never
rewrites or deletes ledger lines.
"""

import argparse
import sys

import analytics_engine
import capital_ledger
import offline_guard
import version_history

REFERENCE_ID = 'historical-pnl-adjustment-pre-v1.16'
DEFAULT_TOLERANCE = 0.50


def plan(ledger_file=None, observer=None):
    ledger_file = ledger_file or capital_ledger.DEFAULT_LEDGER_FILE
    summary = analytics_engine.get_live_capital_accounting_stats(ledger_file=ledger_file, observer=observer) or {}
    existing = capital_ledger._matching_reference(ledger_file, REFERENCE_ID)
    return {
        'ledger_file': ledger_file,
        'accounting_status': summary.get('accounting_status'),
        'observation_complete': bool(summary.get('observation_complete')),
        'observed_equity': summary.get('observed_equity'),
        'expected_equity': summary.get('expected_equity'),
        'difference': summary.get('unexplained_difference'),
        'trading_pnl_net': summary.get('trading_pnl_net'),
        'accounting_start': summary.get('accounting_start_timestamp'),
        'already_booked': bool(existing),
        'open_positions': len(summary.get('current_unrealized_pnl_by_position') or []),
    }


def apply(amount, tolerance=DEFAULT_TOLERANCE, ledger_file=None, observer=None):
    current = plan(ledger_file=ledger_file, observer=observer)
    if offline_guard.production_write_blocked(current['ledger_file'], capital_ledger._PRODUCTION_LEDGER_FILE):
        return False, 'proceso de test: no se escribe el ledger real', current
    if current['already_booked']:
        return False, 'ya registrado; no se escribe nada', current
    if not current['observation_complete']:
        return False, 'observación incompleta; no se escribe nada', current
    if current['open_positions']:
        return False, 'hay posiciones abiertas; aplicar sin posiciones para no dejar diferencias de comisiones', current
    if current['accounting_status'] != 'UNEXPLAINED_DIFFERENCE':
        return False, f"estado {current['accounting_status']}; no hace falta ajuste", current
    difference = current['difference']
    if difference is None or abs(float(difference) - float(amount)) > float(tolerance):
        return False, f'la diferencia actual ({difference}) no coincide con --amount {amount}; no se escribe nada', current
    record = capital_ledger.record_movement(
        capital_ledger.TYPE_REALIZED_PNL, round(float(difference), 8), asset='USDT', source='operator',
        description='Historical realized PnL of trades closed before v1.16 (audit F-33)',
        reference_id=REFERENCE_ID,
        metadata={
            'historical_backfill': True,
            'approved_by': 'operator 2026-12-03',
            'observed_equity': current['observed_equity'],
            'expected_equity_before': current['expected_equity'],
            'bot_version': version_history.current_version(),
        },
        ledger_file=current['ledger_file'],
    )
    return True, f"registrado {record.get('amount')} USDT ({record.get('event_id')})", plan(
        ledger_file=current['ledger_file'], observer=observer)


def _print(state):
    for key in ('accounting_status', 'observation_complete', 'observed_equity', 'expected_equity',
                'difference', 'trading_pnl_net', 'accounting_start', 'already_booked', 'open_positions'):
        print(f'{key}: {state.get(key)}')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--apply', action='store_true', help='write the adjustment (default: read-only)')
    parser.add_argument('--amount', type=float, help='difference confirmed from a read-only run')
    parser.add_argument('--tolerance', type=float, default=DEFAULT_TOLERANCE)
    args = parser.parse_args(argv)
    if not args.apply:
        _print(plan())
        print('\nSolo lectura. Para registrar: --apply --amount <difference>')
        return 0
    if args.amount is None:
        parser.error('--apply requires --amount')
    ok, message, state = apply(args.amount, tolerance=args.tolerance)
    print(message)
    _print(state)
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
