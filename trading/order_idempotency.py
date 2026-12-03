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


def _http_status(error):
    for attr in ('status', 'code'):
        value = getattr(error, attr, None)
        if isinstance(error, urllib.error.HTTPError) and attr == 'code':
            value = error.code
        try:
            value = int(value)
        except (TypeError, ValueError):
            continue
        if 100 <= value <= 599:
            return value
    return None


def is_ambiguous_post_error(error):
    """True unless the error proves Binance rejected the POST before executing.

    Only an HTTP 4xx answer (a Binance rejection, including 429/418 rate
    limits) is definitive. Timeouts, resets, 5xx, truncated or unreadable
    bodies and any unexpected exception leave open whether the order was
    executed, so they must be resolved by client id before anything is resent.
    """
    status = _http_status(error)
    return not (status is not None and 400 <= status < 500)


def _executed_qty(order):
    try:
        return float(order.get('executedQty') or 0)
    except (TypeError, ValueError):
        return 0.0


def _sleep(seconds):
    """Default wait between lookups; tests patch this, not ``time.sleep``."""
    time.sleep(seconds)


def resolve_ambiguous(lookup, client_id, *, sleep=None, polls=3, delays=(2, 3, 3)):
    """Look an ambiguous order up by client id. Returns (status, order).

    ``lookup(params)`` performs the signed GET for the order. The order must be
    reported absent twice in a row (Binance may expose a new order with a small
    delay) before it is treated as never placed.
    """
    sleep = sleep or _sleep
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
        if status == 'FILLED' or (status in TERMINAL_UNFILLED and executed > 0):
            return EXECUTED, order
        if status in TERMINAL_UNFILLED and executed <= 0:
            return ABSENT, order
        # NEW / PARTIALLY_FILLED: still executing, keep polling.
    return UNKNOWN, last_order


def recheck_previous(lookup, client_ids):
    """Look up earlier attempt ids once more right before a resend.

    Binance may expose an accepted order with a delay. Returns (EXECUTED,
    order) if any earlier attempt shows execution, (ABSENT, None) only when
    every earlier id is still reported as non-existent or ended unfilled, and
    (UNKNOWN, order_or_None) otherwise; only ABSENT allows the resend.
    """
    for client_id in client_ids:
        try:
            order = lookup({'origClientOrderId': client_id})
        except Exception as exc:
            if _error_code(exc) == ORDER_DOES_NOT_EXIST:
                continue
            return UNKNOWN, None
        if not isinstance(order, dict):
            return UNKNOWN, None
        status = str(order.get('status') or '').upper()
        executed = _executed_qty(order)
        if status == 'FILLED' or executed > 0:
            return EXECUTED, order
        if status not in TERMINAL_UNFILLED:
            return UNKNOWN, order
    return ABSENT, None


# --- Protective OCO creation (audit F-23) ---------------------------------
#
# A protective OCO whose response was lost may exist on the exchange. A blind
# resend then fails (its coins are locked) and the caller used to fall into
# emergency sells or recovery. Every OCO now carries its own
# ``listClientOrderId``; when the create call fails for any reason the list is
# looked up by that id first and, if it exists, used as the result.

OCO_PATH = '/api/v3/order/oco'


def protective_list_id(tag, symbol):
    """Fresh Binance-safe listClientOrderId for one OCO placement."""
    import uuid
    return client_order_id(f'po{tag}'[:4], symbol, uuid.uuid4().hex, 0)


def find_order_list(client, list_client_id, *, ambiguous=True, sleep=None, delays=(1, 2)):
    """Order list by listClientOrderId, or None when Binance says it does not exist.

    Raises when the lookup itself fails (unknown outcome). After an ambiguous
    error the list may appear with a delay, so it is read up to len(delays)+1
    times; after a definitive rejection one read is enough.
    """
    sleep = sleep or _sleep
    reads = (0,) + tuple(delays) if ambiguous else (0,)
    last_error = None
    for delay in reads:
        if delay:
            sleep(delay)
        try:
            found = client.spot_signed('GET', '/api/v3/orderList', {'origClientOrderId': list_client_id})
        except Exception as exc:
            if _error_code(exc) == ORDER_DOES_NOT_EXIST:
                last_error = None
                continue
            last_error = exc
            continue
        if isinstance(found, dict) and found.get('orderListId') not in (None, ''):
            return found
    if last_error is not None:
        raise last_error
    return None


def _find_open_list(client, list_client_id):
    """(list, readable): the EXECUTING list with this listClientOrderId.

    ``readable`` is False when openOrderList could not be read, so a read
    error is never mistaken for a confirmed absence.
    """
    try:
        groups = client.spot_signed('GET', '/api/v3/openOrderList', {})
    except Exception:
        return None, False
    if not isinstance(groups, list):
        return None, False
    for group in groups:
        if isinstance(group, dict) and str(group.get('listClientOrderId') or '') == list_client_id:
            return dict(group), True
    return None, True


def _duplicate_rejection(error):
    """A 4xx saying the client id was already used: an HTTP-level resend of a
    POST that succeeded, so the list exists even if not yet visible."""
    text = ' '.join(str(part) for part in (
        getattr(error, 'msg', ''), getattr(error, 'binance_body', ''), error,
    )).lower()
    return 'duplicate' in text or 'already used' in text


def place_protective_oco(client, params, *, tag='x', sleep=None, prefer_create_oco=False):
    """POST a SELL OCO idempotently; returns the created (or found) order list.

    ``prefer_create_oco`` keeps call sites that used ``client.create_oco``.
    ``params`` is not mutated; the listClientOrderId sent is available as
    ``result['listClientOrderId']``. On failure the original error is raised
    unless the list is found on the exchange.
    """
    payload = dict(params)
    payload.setdefault('listClientOrderId', protective_list_id(tag, payload.get('symbol', '')))
    try:
        if (prefer_create_oco and hasattr(client, 'create_oco')) or not hasattr(client, 'spot_signed'):
            return client.create_oco(payload)
        return client.spot_signed('POST', OCO_PATH, payload)
    except Exception as error:
        if not hasattr(client, 'spot_signed'):
            raise
        outcome_unknown = False
        ambiguous = is_ambiguous_post_error(error) or _duplicate_rejection(error)
        try:
            found = find_order_list(
                client, payload['listClientOrderId'],
                ambiguous=ambiguous,
                sleep=sleep,
            )
        except Exception:
            # The direct lookup failed: try the open lists before giving up (F-29).
            found, readable = _find_open_list(client, payload['listClientOrderId'])
            # An explicit rejection did not create the list; only an ambiguous
            # error with no readable lookup leaves the outcome unknown.
            outcome_unknown = ambiguous and not readable
        if found:
            found.setdefault('listClientOrderId', payload['listClientOrderId'])
            found['recovered_after_error'] = str(error)[:200]
            return found
        try:
            # Lets callers recognise a list they sent if it shows up later;
            # outcome_unknown means no lookup could rule out that it exists.
            error.protective_list_client_id = payload['listClientOrderId']
            error.protective_outcome_unknown = outcome_unknown
        except Exception:
            pass
        raise
