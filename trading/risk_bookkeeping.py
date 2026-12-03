#!/usr/bin/env python3
"""Risk counters shared by the cycle and the Guardian after a close.

The Guardian used to book SL closes with its own partial rules (audit F-14):
it counted a breakeven half as a consecutive SL and never set the post-SL
skip, the per-symbol SL history or the daily loss pause. The "3 SL in 5 days"
blacklist also lived only in memory and was lost on the next run (F-10).
Both paths now apply these same rules.
"""

import logging
import time

import config
import utils

SL_HISTORY_WINDOW_SECONDS = 5 * 86400
SL_BLACKLIST_COUNT = 3
SL_BLACKLIST_REASON = '3 SLs reales en 5 días'
POST_SL_SKIP_CYCLES = 2


def _noop(_message):
    return None


def record_stop_loss(state, symbol, *, had_partial, out_fn=None, now=None):
    """Book an SL close: counters, cooldown, SL history and persistent blacklist."""
    out_fn = out_fn or _noop
    now = int(now if now is not None else time.time())
    if not had_partial:
        state['consec_sl'] = state.get('consec_sl', 0) + 1
        state['last_sl_time'] = now
        state['skip_next_cycles'] = POST_SL_SKIP_CYCLES
    if config.COOLDOWN_AFTER_SL:
        utils.add_cooldown(state, symbol)
    if had_partial:
        return
    history = state.get('sl_history_by_symbol')
    if not isinstance(history, dict):
        history = {}
    cutoff = now - SL_HISTORY_WINDOW_SECONDS
    recent = [ts for ts in history.get(symbol, []) if ts > cutoff] + [now]
    history[symbol] = recent
    state['sl_history_by_symbol'] = history
    if len(recent) >= SL_BLACKLIST_COUNT and symbol not in config.BLACKLIST_SYMBOLS:
        blacklist_after_stop_losses(symbol, out_fn)


def blacklist_after_stop_losses(symbol, out_fn=None):
    """Add ``symbol`` to the blacklist and persist it (audit F-10)."""
    out_fn = out_fn or _noop
    config.BLACKLIST_SYMBOLS.add(symbol)
    out_fn(f'⛔ {symbol} auto-blacklisted: {SL_BLACKLIST_REASON}')
    try:
        import market
        market._persist_blacklist(symbol, SL_BLACKLIST_REASON)  # alerts once when added
    except Exception as exc:
        logging.warning('SL blacklist persist failed for %s: %s', symbol, exc)
        utils.send_alert(f'⛔ {symbol} agregado a BLACKLIST automática: {SL_BLACKLIST_REASON} (no persistido: {exc})')


def record_non_stop_close(state, symbol):
    state['consec_sl'] = 0
    utils.remove_cooldown(state, symbol)


def apply_daily_loss_limit(state, daily_start_capital, out_fn=None):
    """Pause the bot for the day when the daily PnL breaches the limit."""
    out_fn = out_fn or _noop
    try:
        daily_start = float(daily_start_capital)
    except (TypeError, ValueError):
        return False
    if daily_start <= 0:
        return False
    daily_loss_pct = (state.get('daily_pnl_usdt', 0) / daily_start) * 100
    if daily_loss_pct > -config.DAILY_LOSS_LIMIT_PCT:
        return False
    already_paused = state.get('status') == 'paused'
    state['status'] = 'paused'
    out_fn(f'⛔ Límite diario alcanzado ({daily_loss_pct:.2f}%). Bot pausado hasta mañana.')
    if not already_paused:
        utils.send_alert(f'⛔ Bot pausado por límite diario: {daily_loss_pct:.2f}%')
    return True


def sl_history_blocks_rehabilitation(sl_history, symbol, now=None):
    """An SL-blacklisted symbol stays out while it has >=2 SLs in 5 days."""
    if not isinstance(sl_history, dict):
        return True  # unknown history: keep it blacklisted (callers decide for non-SL entries)
    now = now if now is not None else time.time()
    cutoff = now - SL_HISTORY_WINDOW_SECONDS
    return len([ts for ts in sl_history.get(symbol, []) if ts > cutoff]) >= 2
