#!/usr/bin/env python3
"""Book Futures funding fees in the capital ledger (audit F-33).

Funding is paid or received every few hours on open Futures positions and is
neither in the trade PnL nor in the exchange ``realizedPnl``. Once an hour this
job reads ``/fapi/v1/income?incomeType=FUNDING_FEE`` (signed GET only) and
books each event once as ``funding_fee`` with ``reference_id =
funding:<tranId>`` and the event time as timestamp.

Funding before the historical PnL adjustment is already absorbed by that
adjustment, so only later events are booked once it exists. It never touches
the trading state, trades.jsonl or the daily-loss counter.
"""

import json
import logging
import os
from datetime import datetime, timezone

import capital_ledger
import history
import offline_guard

DEFAULT_STATUS_FILE = os.path.join(history.DEFAULT_HISTORY_DIR, 'funding_sync.json')
_PRODUCTION_STATUS_FILE = DEFAULT_STATUS_FILE

# First funding event this job may book: the day after the job was introduced.
FUNDING_START = datetime(2026, 12, 4, tzinfo=timezone.utc)
HISTORICAL_ADJUSTMENT_REFERENCE = 'historical-pnl-adjustment-pre-v1.16'
REFERENCE_PREFIX = 'funding:'
RUN_INTERVAL_SECONDS = 3600
PAGE_LIMIT = 1000
MAX_PAGES = 5


def _parse(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _ms(dt):
    return int(dt.timestamp() * 1000)


def _load_status(path):
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, ValueError):
        return {}


def _save_status(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f'{path}.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _ledger_state(ledger_file):
    """Booked funding references, the latest booked event time and the adjustment time."""
    refs, latest, adjusted = set(), None, None
    for row in capital_ledger.read_history(ledger_file):
        ref = str(row.get('reference_id') or '')
        ts = _parse(row.get('timestamp'))
        if ref.startswith(REFERENCE_PREFIX):
            refs.add(ref)
            if ts and (latest is None or ts > latest):
                latest = ts
        elif ref == HISTORICAL_ADJUSTMENT_REFERENCE and ts:
            adjusted = ts if adjusted is None else min(adjusted, ts)
    return refs, latest, adjusted


def sync(client, ledger_file=None, status_file=None, now=None, force=False):
    """Book new funding events. Returns the number of records written."""
    ledger_file = ledger_file or capital_ledger.DEFAULT_LEDGER_FILE
    status_file = status_file or DEFAULT_STATUS_FILE
    if offline_guard.production_write_blocked(status_file, _PRODUCTION_STATUS_FILE) or \
            offline_guard.production_write_blocked(ledger_file, capital_ledger._PRODUCTION_LEDGER_FILE):
        return 0
    now = now or datetime.now(timezone.utc)
    status = _load_status(status_file)
    last_run = _parse(status.get('last_run'))
    if not force and last_run and (now - last_run).total_seconds() < RUN_INTERVAL_SECONDS:
        return 0
    if now <= FUNDING_START:
        return 0  # nothing to book yet; Binance rejects a start after the end
    refs, latest, adjusted = _ledger_state(ledger_file)
    floor = max(t for t in (FUNDING_START, adjusted) if t)
    start = max(floor, latest) if latest else floor
    if start >= now:
        return 0  # Binance rejects a start after the end
    written = 0
    cursor = _ms(start)
    for _ in range(MAX_PAGES):
        page = client.futures_signed('GET', '/fapi/v1/income', {
            'incomeType': 'FUNDING_FEE', 'startTime': cursor, 'endTime': _ms(now), 'limit': PAGE_LIMIT})
        for event in page or []:
            event_ms = int(event.get('time') or 0)
            event_time = datetime.fromtimestamp(event_ms / 1000, timezone.utc)
            reference = f"{REFERENCE_PREFIX}{event.get('tranId')}"
            if event_time < FUNDING_START or (adjusted and event_time <= adjusted):
                continue
            if reference in refs or event.get('tranId') in (None, ''):
                continue
            asset = event.get('asset') or 'USDT'
            if asset not in ('USDT', 'USDC'):
                logging.warning('FUNDING LEDGER skipped non-USDT asset=%s tran=%s', asset, event.get('tranId'))
                refs.add(reference)
                continue
            capital_ledger.register_funding_fee(
                round(float(event.get('income') or 0.0), 8), asset='USDT',
                source='binance_funding', description=f"Funding {event.get('symbol')}",
                reference_id=reference, metadata={'symbol': event.get('symbol'), 'tran_id': event.get('tranId')},
                timestamp=event_time.replace(microsecond=0).isoformat().replace('+00:00', 'Z'),
                ledger_file=ledger_file)
            refs.add(reference)
            written += 1
        if not page or len(page) < PAGE_LIMIT:
            break
        # Same-millisecond events may straddle the page; refs drops the repeats.
        next_cursor = int(page[-1].get('time') or cursor)
        if next_cursor <= cursor:
            break
        cursor = next_cursor
    status.update(last_run=now.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z'),
                  last_written=written)
    _save_status(status_file, status)
    if written:
        logging.warning('FUNDING LEDGER booked=%s', written)
    return written
