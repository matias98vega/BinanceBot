#!/usr/bin/env python3
"""Idempotent entry orders: never send a second MARKET order blindly (audit F-03).

A POST that times out or gets a 5xx may still have been executed by Binance.
Every entry attempt therefore carries its own deterministic
``newClientOrderId``; when the outcome is ambiguous the order is looked up by
that id before anything is resent:

- found with execution  -> use that order as the result (no second order);
- confirmed absent      -> safe to send the next attempt (new id);
- anything else         -> stop: the outcome is unknown and must be reconciled.
"""
import hashlib
import socket
import time
import urllib.error

ORDER_DOES_NOT_EXIST = -2013
TERMINAL_UNFILLED = {'CANCELED', 'EXPIRED', 'REJECTED', 'EXPIRED_IN_MATCH'}

EXECUTED = 'executed'
ABSENT = 'absent'
UNKNOWN = 'unknown'


def client_order_id(prefix, symbol, nonce, attempt):
    """Binance-safe id (<= 36 chars of [A-Za-z0-9_]) unique per entry attempt."""
    digest = hashlib.sha256(f'{prefix}|{symbol}|{nonce}'.encode('utf-8')).hexdigest()[:20]
    return f'{prefix}_{digest}_{int(attempt)}'


def _error_code(error):
    """Binance error code of an exception, if any.

    For a real urllib HTTPError ``.code`` is the HTTP status, so the Binance
    code is read from the response body; other error types (test doubles,
    wrapped errors) may expose it as ``.code`` directly.
    """
    body = getattr(error, 'binance_body', None)
    if body:
        try:
            import json
            return json.loads(body).get('code')
        except Exception:
            return None
    if isinstance(error, urllib.error.HTTPError):
        return None
    return getattr(error, 'code', None)


def is_ambiguous_post_error(error):
    """True when a POST error leaves open whether Binance executed the order.

    Transport errors (timeouts, resets, URL errors) and HTTP 5xx are ambiguous.
    A 4xx with a Binance error code (including 429/418 rate limits) means the
    request was rejected before execution.
    """
    if isinstance(error, urllib.error.HTTPError):
        return int(getattr(error, 'code', 0) or 0) >= 500
    return isinstance(error, (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, OSError))


def _executed_qty(order):
    try:
        return float(order.get('executedQty') or 0)
    except (TypeError, ValueError):
        return 0.0


def resolve_ambiguous(lookup, client_id, *, sleep=None, polls=3, delays=(2, 3, 3)):
    """Look an ambiguous order up by client id. Returns (status, order).

    ``lookup(params)`` performs the signed GET for the order. The order must be
    reported absent twice in a row (Binance may expose a new order with a small
    delay) before it is treated as never placed.
    """
    sleep = sleep or time.sleep
    absent_reads = 0
    last_order = None
    for attempt in range(polls):
        sleep(delays[min(attempt, len(delays) - 1)])
        try:
            order = lookup({'origClientOrderId': client_id})
        except Exception as exc:
            if _error_code(exc) == ORDER_DOES_NOT_EXIST:
                absent_reads += 1
                if absent_reads >= 2:
                    return ABSENT, None
                continue
            absent_reads = 0
            continue
        absent_reads = 0
        if not isinstance(order, dict):
            continue
        last_order = order
        status = str(order.get('status') or '').upper()
        executed = _executed_qty(order)
        if executed > 0 and status not in ('NEW',):
            return EXECUTED, order
        if status in TERMINAL_UNFILLED and executed <= 0:
            return ABSENT, order
    if last_order is not None and _executed_qty(last_order) > 0:
        return EXECUTED, last_order
    return UNKNOWN, last_order
