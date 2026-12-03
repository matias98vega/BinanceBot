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

CLOSED = 'closed'
FAILED = 'failed'
UNCONFIRMED = 'unconfirmed'

TERMINAL_UNFILLED = {'CANCELED', 'EXPIRED', 'REJECTED', 'EXPIRED_IN_MATCH'}
CONFIRM_ATTEMPTS = 3


def short_pnl(entry, fill, qty):
    return (entry - fill) * qty * (1 - config.FUTURES_FEE_RATE * 2)


def close_short_market(client, symbol, qty, entry, price_now, *, alert=None, sleep=None,
                       label='Cierre CORTO'):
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

    def _alert(message):
        if alert is None:
            return
        try:
            alert(message)
        except Exception:
            pass

    try:
        order = client.fut_signed('POST', '/fapi/v1/order', {
            'symbol': symbol, 'side': 'BUY', 'type': 'MARKET',
            'quantity': str(qty), 'reduceOnly': 'true',
        })
    except Exception as exc:
        _alert(f'🚨 {label} {symbol} no enviado: {exc}')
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
            _alert(f'🚨 {label} {symbol} no ejecutado (status {last_status})')
            return FAILED, None
    _alert(
        f'🚨 {label} {symbol} sin confirmar (status {last_status or "desconocido"}); '
        'posición conservada hasta reconciliar'
    )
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
