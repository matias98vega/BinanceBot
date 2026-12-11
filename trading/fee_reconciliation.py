#!/usr/bin/env python3
"""Reconcile closed trades with the exchange fills (audits F-33/F-34).

Close paths book an estimated net PnL (``trade_pnl``). This job later reads
the trade's fills from Binance (signed GETs only) and computes the PnL the
exchange actually produced, with the real commissions. It then:

- appends one record per trade to ``fee_reconciliation.jsonl``;
- books the difference (exchange - estimated) in the capital ledger once, as
  ``realized_pnl`` with ``reference_id = fee-reconcile:<trade_id>``.

It never changes trades.jsonl, the trading state or the daily-loss counter,
so it does not affect trading decisions. Fills are matched by symbol and the
trade's time window; when another trade of the same symbol overlaps that
window, or quantities do not match, the trade is marked and left alone.

Known approximations: commissions paid in BNB are valued at the current BNB
price; for LONG trades the unsold remainder (dust) stays as a cost, as in the
estimate, while its coins remain in Spot.
"""

import json
import logging
import os
import time
import urllib.error
from datetime import datetime, timedelta, timezone

import capital_ledger
import history
import offline_guard

DEFAULT_STATUS_FILE = os.path.join(history.DEFAULT_HISTORY_DIR, 'fee_reconciliation.jsonl')
_PRODUCTION_STATUS_FILE = DEFAULT_STATUS_FILE

STATUS_RECONCILED = 'RECONCILED'
STATUS_AMBIGUOUS = 'AMBIGUOUS'
STATUS_MISMATCH = 'MISMATCH'
STATUS_COVERED = 'COVERED_BY_HISTORICAL_ADJUSTMENT'

# Reference of the one-off adjustment (record_historical_pnl_adjustment.py): it
# already absorbs the real result of every trade closed before it.
HISTORICAL_ADJUSTMENT_REFERENCE = 'historical-pnl-adjustment-pre-v1.16'
MAX_WINDOW = timedelta(days=7)
TIME_BUDGET_SECONDS = 20.0

OPEN_MARGIN = timedelta(seconds=120)
CLOSE_MARGIN = timedelta(seconds=60)
SETTLE_DELAY = timedelta(minutes=10)
LOOKBACK = timedelta(days=30)
SPOT_WINDOW = timedelta(hours=23)      # myTrades allows at most 24h per query
FUTURES_WINDOW = timedelta(days=6)     # userTrades allows at most 7 days
QTY_TOLERANCE = 0.02
MAX_PER_RUN = 3


def _parse(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _iso(dt):
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def _ms(dt):
    return int(dt.timestamp() * 1000)


def _float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _base_id(trade_id):
    return str(trade_id or '').split(':', 1)[0]


def _read_jsonl(path):
    rows = []
    try:
        with open(path, encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    rows.append(row)
    except FileNotFoundError:
        pass
    return rows


def _trades(trades_file):
    """Base trade id -> {symbol, side, opened_at, closed_at, quantity}."""
    trades = {}
    for row in _read_jsonl(trades_file):
        base = _base_id(row.get('trade_id'))
        if not base:
            continue
        item = trades.setdefault(base, {'trade_id': base, 'closes': 0})
        if row.get('event_type') == 'TRADE_OPEN':
            item.update(symbol=row.get('symbol'), side=str(row.get('side') or '').upper(),
                        opened_at=_parse(row.get('opened_at')), quantity=_float(row.get('quantity')))
        elif row.get('event_type') == 'TRADE_CLOSE':
            closed = _parse(row.get('closed_at'))
            item['symbol'] = item.get('symbol') or row.get('symbol')
            item['side'] = item.get('side') or str(row.get('side') or '').upper()
            item['opened_at'] = item.get('opened_at') or _parse(row.get('opened_at'))
            if ':' not in str(row.get('trade_id')):
                item['final_closed_at'] = closed
            if closed and (item.get('closed_at') is None or closed > item['closed_at']):
                item['closed_at'] = closed
            item['closes'] += 1
    return trades


def _booked_estimates(ledger_file):
    """Base trade id -> estimated net PnL booked by the close paths."""
    booked = {}
    for row in capital_ledger.read_history(ledger_file):
        ref = str(row.get('reference_id') or '')
        if ref.startswith('trade-close:'):
            base = _base_id(ref[len('trade-close:'):])
            booked[base] = booked.get(base, 0.0) + _float(row.get('amount'))
    return booked


def _historical_adjustment_time(ledger_file):
    rows = capital_ledger._matching_reference(ledger_file, HISTORICAL_ADJUSTMENT_REFERENCE)
    times = [t for t in (_parse(r.get('timestamp')) for r in rows) if t]
    return min(times) if times else None


def _window(trade):
    return trade['opened_at'] - OPEN_MARGIN, trade['closed_at'] + CLOSE_MARGIN


def _overlaps(trade, trades):
    start, end = _window(trade)
    for other in trades.values():
        if other is trade or other.get('symbol') != trade.get('symbol'):
            continue
        o_open = other.get('opened_at')
        o_close = other.get('closed_at')
        if o_open is None:
            continue
        if o_close is None and o_open + MAX_WINDOW < start:
            # An open record with no close older than MAX_WINDOW is a gap in
            # trades.jsonl (pre-v1.16), not a position still trading.
            continue
        if other.get('side') and trade.get('side') and other.get('side') != trade.get('side'):
            continue  # LONG is Spot, SHORT is Futures: their fills never mix
        if o_open - OPEN_MARGIN < end and (o_close is None or o_close + CLOSE_MARGIN > start):
            return True
    return False


def _chunks(start, end, size):
    while start < end:
        stop = min(end, start + size)
        yield start, stop
        start = stop


def _prices(client):
    try:
        return {p['symbol']: float(p['price']) for p in client.spot_ticker_prices()}
    except Exception:
        return {}


def _fee_usdt(amount, asset, base_asset, fill_price, prices):
    amount = _float(amount)
    if asset in ('USDT', 'USDC', 'FDUSD'):
        return amount
    if asset == base_asset:
        return amount * fill_price
    price = prices.get(f'{asset}USDT')
    return None if price is None else amount * price


def _long_fills(client, trade, prices):
    symbol = trade['symbol']
    base = symbol[:-4] if symbol.endswith('USDT') else symbol
    start, end = _window(trade)
    fills = []
    for a, b in _chunks(start, end, SPOT_WINDOW):
        fills.extend(client.my_trades({'symbol': symbol, 'startTime': _ms(a), 'endTime': _ms(b), 'limit': 1000}))
    bought = sold = buy_quote = sell_quote = fees = base_fee = 0.0
    for fill in fills:
        qty, quote, price = _float(fill.get('qty')), _float(fill.get('quoteQty')), _float(fill.get('price'))
        asset = fill.get('commissionAsset')
        if asset == base:
            # Paid in coins: fewer coins to sell; their cost is already in buy_quote.
            base_fee += _float(fill.get('commission'))
        else:
            fee = _fee_usdt(fill.get('commission'), asset, base, price, prices)
            if fee is None:
                return None, f'unpriced_commission:{asset}'
            fees += fee
        if fill.get('isBuyer'):
            bought += qty
            buy_quote += quote
        else:
            sold += qty
            sell_quote += quote
    expected = trade.get('quantity') or 0.0
    if bought <= 0 or sold <= 0:
        return None, 'missing_fills'
    if sold > bought - base_fee + 1e-9 or (expected and abs(sold - expected) > expected * QTY_TOLERANCE):
        return None, f'quantity_mismatch:bought={bought}:sold={sold}:expected={expected}'
    return {'exchange_pnl': sell_quote - buy_quote - fees, 'fees_usdt': fees,
            'unsold_qty': max(0.0, bought - base_fee - sold), 'fills': len(fills)}, None


def _short_fills(client, trade, prices):
    symbol = trade['symbol']
    start, end = _window(trade)
    fills = []
    for a, b in _chunks(start, end, FUTURES_WINDOW):
        fills.extend(client.futures_signed('GET', '/fapi/v1/userTrades',
                                           {'symbol': symbol, 'startTime': _ms(a), 'endTime': _ms(b), 'limit': 1000}))
    opened = closed = realized = fees = 0.0
    for fill in fills:
        qty = _float(fill.get('qty'))
        if str(fill.get('side')).upper() == 'SELL':
            opened += qty
        else:
            closed += qty
        realized += _float(fill.get('realizedPnl'))
        fee = _fee_usdt(fill.get('commission'), fill.get('commissionAsset'), None, 0.0, prices)
        if fee is None:
            return None, f"unpriced_commission:{fill.get('commissionAsset')}"
        fees += fee
    expected = trade.get('quantity') or 0.0
    if opened <= 0 or closed <= 0:
        return None, 'missing_fills'
    if abs(opened - closed) > opened * QTY_TOLERANCE or (expected and abs(opened - expected) > expected * QTY_TOLERANCE):
        return None, f'quantity_mismatch:opened={opened}:closed={closed}:expected={expected}'
    return {'exchange_pnl': realized - fees, 'fees_usdt': fees, 'fills': len(fills)}, None


def _append(path, record):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'a', encoding='utf-8') as f:
        f.write(json.dumps(record, sort_keys=True) + '\n')
        f.flush()
        os.fsync(f.fileno())


# Before 2026-12-11 the overlap check also matched trades of the other side
# (Spot LONG vs Futures SHORT); those AMBIGUOUS rows get one more attempt.
_LEGACY_AMBIGUOUS_REASON = 'another trade of the symbol overlaps the window'
AMBIGUOUS_REASON = 'another trade of the same side and symbol overlaps the window'


def _retryable(row):
    return row.get('status') == STATUS_AMBIGUOUS and row.get('reason') == _LEGACY_AMBIGUOUS_REASON


def _latest_rows(rows):
    latest, anonymous = {}, []
    for row in rows:
        if row.get('trade_id'):
            latest[row['trade_id']] = row
        else:
            anonymous.append(row)
    return list(latest.values()) + anonymous


def pending(trades_file=None, ledger_file=None, status_file=None, now=None):
    """Closed trades booked in the ledger and not yet reconciled, oldest first."""
    trades_file = trades_file or history.DEFAULT_TRADES_FILE
    ledger_file = ledger_file or capital_ledger.DEFAULT_LEDGER_FILE
    status_file = status_file or DEFAULT_STATUS_FILE
    now = now or datetime.now(timezone.utc)
    done = {row.get('trade_id') for row in _read_jsonl(status_file) if not _retryable(row)}
    booked = _booked_estimates(ledger_file)
    trades = _trades(trades_file)
    out = []
    for base, estimate in booked.items():
        trade = trades.get(base)
        if base in done or not trade or trade.get('side') not in ('LONG', 'SHORT'):
            continue
        if not trade.get('symbol') or not trade.get('opened_at') or not trade.get('final_closed_at'):
            continue
        if trade['closed_at'] > now - SETTLE_DELAY or trade['closed_at'] < now - LOOKBACK:
            continue
        out.append((trade, estimate))
    out.sort(key=lambda item: item[0]['closed_at'])
    return out, trades


def _client_error(exc):
    """HTTP 4xx other than 429: the request will never succeed."""
    code = getattr(exc, 'code', None)
    return isinstance(exc, urllib.error.HTTPError) and isinstance(code, int) and 400 <= code < 500 and code != 429


def run(client, trades_file=None, ledger_file=None, status_file=None, now=None, max_trades=MAX_PER_RUN,
        time_budget=TIME_BUDGET_SECONDS, clock=time.monotonic):
    """Reconcile up to ``max_trades`` trades. Returns the records written."""
    ledger_file = ledger_file or capital_ledger.DEFAULT_LEDGER_FILE
    status_file = status_file or DEFAULT_STATUS_FILE
    if offline_guard.production_write_blocked(status_file, _PRODUCTION_STATUS_FILE) or \
            offline_guard.production_write_blocked(ledger_file, capital_ledger._PRODUCTION_LEDGER_FILE):
        return []
    now = now or datetime.now(timezone.utc)
    items, trades = pending(trades_file, ledger_file, status_file, now)
    if not items:
        return []
    adjusted_at = _historical_adjustment_time(ledger_file)
    prices = None
    written = []
    started = clock()
    for trade, estimate in items[:max_trades]:
        if clock() - started > time_budget:
            break
        record = {'trade_id': trade['trade_id'], 'symbol': trade['symbol'], 'side': trade['side'],
                  'opened_at': _iso(trade['opened_at']), 'closed_at': _iso(trade['closed_at']),
                  'estimated_pnl': round(estimate, 8), 'reconciled_at': _iso(now)}
        if adjusted_at and trade['closed_at'] <= adjusted_at:
            record.update(status=STATUS_COVERED, reason='closed before the historical PnL adjustment')
        elif _overlaps(trade, trades):
            record.update(status=STATUS_AMBIGUOUS, reason=AMBIGUOUS_REASON)
        elif trade['closed_at'] - trade['opened_at'] > MAX_WINDOW:
            record.update(status=STATUS_MISMATCH, reason='window_too_long')
        else:
            if prices is None:
                prices = _prices(client)
            try:
                fetch = _long_fills if trade['side'] == 'LONG' else _short_fills
                result, reason = fetch(client, trade, prices)
            except Exception as exc:
                if not _client_error(exc):
                    logging.warning('fee reconciliation fetch failed trade=%s error=%s',
                                    trade['trade_id'], type(exc).__name__)
                    continue  # transient: retry next cycle
                result, reason = None, f'http_{exc.code}'
            if result is None:
                record.update(status=STATUS_MISMATCH, reason=reason)
            else:
                delta = result['exchange_pnl'] - estimate
                record.update(status=STATUS_RECONCILED,
                              exchange_pnl=round(result['exchange_pnl'], 8),
                              fees_usdt=round(result['fees_usdt'], 8),
                              delta=round(delta, 8), fills=result['fills'])
                if 'unsold_qty' in result:
                    record['unsold_qty'] = round(result['unsold_qty'], 12)
                reference = f"fee-reconcile:{trade['trade_id']}"
                if abs(delta) >= 1e-8 and not capital_ledger._matching_reference(ledger_file, reference):
                    capital_ledger.record_movement(
                        capital_ledger.TYPE_REALIZED_PNL, round(delta, 8), asset='USDT',
                        source='fee_reconciliation',
                        description='Exchange fills minus estimated net PnL',
                        reference_id=reference,
                        metadata={'trade_id': trade['trade_id'], 'symbol': trade['symbol'],
                                  'estimated_pnl': record['estimated_pnl'],
                                  'exchange_pnl': record['exchange_pnl'],
                                  'fees_usdt': record['fees_usdt']},
                        ledger_file=ledger_file)
        _append(status_file, record)
        written.append(record)
    return written


def summary(status_file=None):
    """Totals of reconciled trades, for Telegram."""
    rows = _latest_rows(_read_jsonl(status_file or DEFAULT_STATUS_FILE))
    done = [r for r in rows if r.get('status') == STATUS_RECONCILED]
    return {
        'reconciled': len(done),
        'skipped': len(rows) - len(done),
        'estimated_pnl': round(sum(_float(r.get('estimated_pnl')) for r in done), 4),
        'exchange_pnl': round(sum(_float(r.get('exchange_pnl')) for r in done), 4),
        'fees_usdt': round(sum(_float(r.get('fees_usdt')) for r in done), 4),
        'delta': round(sum(_float(r.get('delta')) for r in done), 4),
    }
