#!/usr/bin/env python3
"""Confirmed reduceOnly MARKET close for managed Futures SHORT positions.

Shared by the Guardian software stop-loss and the cycle's own SHORT exits
(software SL and stale exits). A close is reported as done only when the
order lookup confirms it FILLED for the full requested quantity; every other
outcome keeps the position managed so its protections are never cancelled for
a close that may not have happened (audit F-02 and F-19).
"""
import time

import config
import trade_pnl

CLOSED = 'closed'
FAILED = 'failed'
UNCONFIRMED = 'unconfirmed'

TERMINAL_UNFILLED = {'CANCELED', 'EXPIRED', 'REJECTED', 'EXPIRED_IN_MATCH'}
CONFIRM_ATTEMPTS = 3


def short_pnl(entry, fill, qty):
    return trade_pnl.short_net_pnl(entry, fill, qty)


def short_amount(client, symbol):
    """Open SHORT size for symbol from positionRisk, or None when unusable.

    0.0 only when a row for the symbol exists and holds no short.
    """
    try:
        rows = client.fut_signed('GET', '/fapi/v2/positionRisk', {'symbol': symbol})
    except Exception:
        return None
    if not isinstance(rows, list):
        return None
    amounts = []
    for row in rows:
        if not isinstance(row, dict) or row.get('symbol') not in (None, symbol):
            continue
        try:
            amounts.append(float(row.get('positionAmt')))
        except (TypeError, ValueError):
            return None
    if not amounts:
        return None
    return max((abs(a) for a in amounts if a < 0), default=0.0)


def close_quantity(client, symbol, local_qty):
    """Quantity to close: the real SHORT size when it is smaller (audit F-22).

    After a partially executed close the local quantity overstates the
    position; resending it would only be clipped by reduceOnly. A larger real
    size is never used: the excess is not this position's to close.
    """
    amount = short_amount(client, symbol)
    if amount is not None and 0 < amount < float(local_qty) * (1 - 1e-9):
        return amount
    return local_qty


def stop_order_fill(client, symbol, order_id):
    """(avg_price, executed_qty) of a FILLED native stop order, or None (audit F-15)."""
    if order_id in (None, ''):
        return None
    try:
        details = client.fut_signed('GET', '/fapi/v1/order', {'symbol': symbol, 'orderId': int(order_id)})
        if str(details.get('status') or '').upper() != 'FILLED':
            return None
        fill = float(details.get('avgPrice') or 0)
        executed = float(details.get('executedQty') or 0)
    except Exception:
        return None
    if fill <= 0 or executed <= 0:
        return None
    return fill, executed


def order_fill(client, symbol, order_id):
    """(avg_price, executed_qty) of any order, (0.0, 0.0) without execution,
    or None when it cannot be read."""
    try:
        details = client.fut_signed('GET', '/fapi/v1/order', {'symbol': symbol, 'orderId': int(order_id)})
        executed = float(details.get('executedQty') or 0)
        fill = float(details.get('avgPrice') or 0)
    except Exception:
        return None
    if executed <= 0:
        return 0.0, 0.0
    if fill <= 0:
        return None
    return fill, executed


def earlier_closes_pnl(client, symbol, entry, order_ids):
    """PnL executed by earlier unconfirmed closes (audit F-28).

    Returns (pnl, executed_qty, unresolved_ids).
    """
    pnl, executed_total, unresolved = 0.0, 0.0, []
    for order_id in order_ids or []:
        fill = order_fill(client, symbol, order_id)
        if fill is None:
            unresolved.append(order_id)
            continue
        price, executed = fill
        if executed > 0:
            pnl += short_pnl(entry, price, executed)
            executed_total += executed
    return pnl, executed_total, unresolved


UNCONFIRMED_CLOSES_KEY = 'unconfirmed_close_order_ids'


def remember_unconfirmed_close(pos, order_id):
    ids = pos.setdefault(UNCONFIRMED_CLOSES_KEY, [])
    if str(order_id) not in [str(i) for i in ids]:
        ids.append(order_id)


def settle_earlier_closes(client, pos, pnl):
    """Add to ``pnl`` what earlier unconfirmed closes of ``pos`` executed.

    Returns (total_pnl, details or None). Clears the stored ids; ids that
    cannot be read are reported in details so the gap stays visible.
    """
    order_ids = pos.pop(UNCONFIRMED_CLOSES_KEY, None)
    if not order_ids:
        return pnl, None
    extra, executed, unresolved = earlier_closes_pnl(client, pos.get('symbol'), pos.get('entry_price'), order_ids)
    details = {'order_ids': [str(i) for i in order_ids], 'earlier_executed_qty': executed,
               'earlier_pnl': round(extra, 8), 'unresolved_order_ids': [str(i) for i in unresolved]}
    return (pnl or 0.0) + extra, details


def close_short_market(client, symbol, qty, entry, price_now, *, alert=None, sleep=None,
                       label='Cierre CORTO', on_unconfirmed=None):
    """Send a reduceOnly MARKET BUY and return (status, pnl).

    - ('closed', pnl): the lookup confirmed FILLED for the full quantity; pnl
      uses the executed price and quantity.
    - ('failed', None): the POST was not accepted, or the order ended
      CANCELED/EXPIRED/REJECTED without any execution.
    - ('unconfirmed', None): accepted but not confirmed (lookup errors, still
      NEW, or partially filled). The caller must keep the position; the next
      cycle or Guardian run re-checks the real position via positionRisk.
    """
    sleep = sleep or time.sleep

    def _alert(message, kind):
        # ``kind`` (not_sent, not_filled, unconfirmed) lets callers key alerts
        # per failure kind, so a worse state is not hidden (audit F-21).
        if alert is None:
            return
        try:
            try:
                alert(message, kind)
            except TypeError:
                alert(message)
        except Exception:
            pass

    try:
        order = client.fut_signed('POST', '/fapi/v1/order', {
            'symbol': symbol, 'side': 'BUY', 'type': 'MARKET',
            'quantity': str(qty), 'reduceOnly': 'true',
        })
    except Exception as exc:
        _alert(f'🚨 {label} {symbol} no enviado: {exc}', 'not_sent')
        return FAILED, None
    order_id = order.get('orderId') if isinstance(order, dict) else None

    last_status = None
    for attempt in range(CONFIRM_ATTEMPTS):
        sleep(2 if attempt == 0 else 1)
        try:
            details = client.fut_signed('GET', '/fapi/v1/order', {
                'symbol': symbol, 'orderId': order_id,
            })
        except Exception:
            continue
        last_status = str(details.get('status') or '').upper()
        try:
            executed = float(details.get('executedQty') or 0)
        except (TypeError, ValueError):
            executed = 0.0
        if last_status == 'FILLED' and executed > 0 and executed >= float(qty) * (1 - 1e-9):
            try:
                fill = float(details.get('avgPrice') or 0)
            except (TypeError, ValueError):
                fill = 0.0
            if fill <= 0:
                fill = price_now
            return CLOSED, short_pnl(entry, fill, executed)
        if last_status in TERMINAL_UNFILLED and executed <= 0:
            _alert(f'🚨 {label} {symbol} no ejecutado (status {last_status})', 'not_filled')
            return FAILED, None
    _alert(
        f'🚨 {label} {symbol} sin confirmar (status {last_status or "desconocido"}); '
        'posición conservada hasta reconciliar',
        'unconfirmed',
    )
    if on_unconfirmed is not None and order_id not in (None, ''):
        # The caller keeps the order id so a later close can book what it
        # executed (audit F-28).
        try:
            on_unconfirmed(order_id)
        except Exception:
            pass
    return UNCONFIRMED, None


def cancel_short_protections(client, pos):
    """Cancel the TP and native SL orders of a SHORT whose close was confirmed.

    Leaving the native STOP_MARKET behind could close a future SHORT on the
    same symbol. Returns the list of order ids whose cancel failed.
    """
    failed = []
    symbol = pos.get('symbol')
    for key in ('tp_order_id', 'sl_order_id'):
        order_id = pos.get(key)
        if not order_id:
            continue
        try:
            client.fut_signed('DELETE', '/fapi/v1/order', {'symbol': symbol, 'orderId': int(order_id)})
        except Exception:
            failed.append(str(order_id))
    return failed
