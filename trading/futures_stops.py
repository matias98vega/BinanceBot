#!/usr/bin/env python3
"""Native SHORT stop-loss orders through the Binance Algo Order API (audit F-38).

Since 2025-12-09 Binance USD-M Futures no longer accepts conditional order
types (STOP_MARKET and friends) on ``/fapi/v1/order``: it answers -4120 and
serves them from ``/fapi/v1/algoOrder`` (``algoType=CONDITIONAL``,
``triggerPrice``). The bot treated -4120 as "not supported" and every SHORT
was protected only by the Guardian software stop, which needs the VPS, runs
once a minute and closes at market after the cross.

Stop ids are stored in ``pos['sl_order_id']``: ``algo:<algoId>`` for an algo
stop, a bare number for a legacy regular order (kept for positions opened
before this change). Every helper dispatches on that prefix.
"""

ALGO_PREFIX = 'algo:'
ALGO_PATH = '/fapi/v1/algoOrder'
OPEN_ALGO_PATH = '/fapi/v1/openAlgoOrders'

ACTIVE = 'ACTIVE'
EXECUTED = 'EXECUTED'
GONE = 'GONE'

_ALGO_ACTIVE = {'NEW', 'TRIGGERING'}
_ALGO_EXECUTED = {'TRIGGERED', 'FINISHED'}
_ALGO_GONE = {'CANCELED', 'CANCELLED', 'EXPIRED', 'REJECTED'}
_ORDER_GONE = {'CANCELED', 'EXPIRED', 'REJECTED', 'EXPIRED_IN_MATCH'}


def is_algo(stop_id):
    return str(stop_id or '').startswith(ALGO_PREFIX)


def _algo_id(stop_id):
    return int(str(stop_id)[len(ALGO_PREFIX):])


def place(client, symbol, side, trigger_price, quantity):
    """Create a reduce-only STOP_MARKET algo order. Returns its stop id.

    Raises on any HTTP error or when the answer carries no algoId, so the
    caller keeps the Guardian fallback and alerts as before.
    """
    order = client.fut_signed('POST', ALGO_PATH, {
        'algoType': 'CONDITIONAL',
        'symbol': symbol,
        'side': side,
        'type': 'STOP_MARKET',
        'triggerPrice': str(trigger_price),
        'quantity': str(quantity),
        'reduceOnly': 'true',
        'workingType': 'CONTRACT_PRICE',
    })
    algo_id = (order or {}).get('algoId') if isinstance(order, dict) else None
    if algo_id in (None, ''):
        raise RuntimeError(f'algoOrder for {symbol} returned no algoId')
    return f'{ALGO_PREFIX}{algo_id}'


def cancel(client, symbol, stop_id):
    """Cancel one stop (algo or legacy). Raises on error."""
    if is_algo(stop_id):
        return client.fut_signed('DELETE', ALGO_PATH, {'symbol': symbol, 'algoId': _algo_id(stop_id)})
    return client.fut_signed('DELETE', '/fapi/v1/order', {'symbol': symbol, 'orderId': int(stop_id)})


def status(client, symbol, stop_id):
    """ACTIVE, EXECUTED (triggered or filled) or GONE (cancelled, expired,
    rejected). Raises when it cannot be read: callers keep the id then."""
    if is_algo(stop_id):
        info = client.fut_signed('GET', ALGO_PATH, {'symbol': symbol, 'algoId': _algo_id(stop_id)})
        raw = str((info or {}).get('algoStatus') or '').upper()
        if raw in _ALGO_EXECUTED:
            return EXECUTED
        if raw in _ALGO_GONE:
            return GONE
        if raw in _ALGO_ACTIVE:
            return ACTIVE
        raise ValueError(f'unknown algoStatus {raw!r}')
    info = client.fut_signed('GET', '/fapi/v1/order', {'symbol': symbol, 'orderId': int(stop_id)})
    raw = str((info or {}).get('status') or '').upper()
    if raw == 'FILLED':
        return EXECUTED
    if raw in _ORDER_GONE:
        return GONE
    return ACTIVE


def _order_fill(client, symbol, order_id):
    details = client.fut_signed('GET', '/fapi/v1/order', {'symbol': symbol, 'orderId': int(order_id)})
    if str(details.get('status') or '').upper() != 'FILLED':
        return None
    fill = float(details.get('avgPrice') or 0)
    executed = float(details.get('executedQty') or 0)
    if fill <= 0 or executed <= 0:
        return None
    return fill, executed


def fill(client, symbol, stop_id):
    """(avg_price, executed_qty) of an executed stop, or None (audit F-15).

    An algo stop that triggered placed a regular order (``actualOrderId``);
    its fill is read from there. Anything unreadable answers None and the
    caller estimates as before.
    """
    if stop_id in (None, ''):
        return None
    try:
        if not is_algo(stop_id):
            return _order_fill(client, symbol, stop_id)
        info = client.fut_signed('GET', ALGO_PATH, {'symbol': symbol, 'algoId': _algo_id(stop_id)})
        if str((info or {}).get('algoStatus') or '').upper() not in _ALGO_EXECUTED:
            return None
        actual = (info or {}).get('actualOrderId')
        if actual in (None, '', 0, '0'):
            return None
        return _order_fill(client, symbol, actual)
    except Exception:
        return None


def _truthy(value):
    return value is True or str(value).lower() == 'true'


def open_stops(client, symbol):
    """Open reduce-only/closePosition algo orders of ``symbol``.

    Raises when the list cannot be read: callers decide what unknown means.
    """
    rows = client.fut_signed('GET', OPEN_ALGO_PATH, {'symbol': symbol})
    if isinstance(rows, dict):
        rows = rows.get('orders') or rows.get('rows') or []
    result = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or row.get('symbol') not in (None, symbol):
            continue
        if not (_truthy(row.get('reduceOnly')) or _truthy(row.get('closePosition'))):
            continue
        result.append(row)
    return result


def sweep(client, symbol, keep=None):
    """Cancel open reduce-only algo orders of ``symbol`` except ``keep``.

    A stop left behind by a closed SHORT could close the next SHORT on the
    same symbol (audit F-19). Only reduce-only or closePosition orders are
    touched; they can never open a position. Returns the list of errors.
    """
    errors = []
    try:
        rows = open_stops(client, symbol)
    except Exception as exc:
        return [f'list:{type(exc).__name__}']
    for row in rows:
        algo_id = row.get('algoId')
        if algo_id in (None, '') or f'{ALGO_PREFIX}{algo_id}' == keep:
            continue
        try:
            client.fut_signed('DELETE', ALGO_PATH, {'symbol': symbol, 'algoId': int(algo_id)})
        except Exception as exc:
            errors.append(f'{algo_id}:{type(exc).__name__}')
    return errors
