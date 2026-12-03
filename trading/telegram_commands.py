#!/usr/bin/env python3
"""Read-only Telegram interactive dashboard for BinanceBot."""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from config_loader import ENV_FILES, load_config, load_dotenv
import capital_manager
import bot_state as bot_state_module
import analytics_engine
import decision_timeline
import fee_reconciliation
import health_alignment
import futures_reconciliation
import futures_recovery
import insights_engine
import short_performance
import trade_inspector
import version_history


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(BASE_DIR)
CONFIG = load_config(require_api=False)
OFFSET_FILE = os.path.join(BASE_DIR, 'telegram_offset.json')
BOT_STATE_FILE = os.path.join(BASE_DIR, 'bot_state.json')
UY_TZ = timezone(timedelta(hours=-3), 'UY')
DAILY_PNL_FALLBACK_PATHS = None
DAILY_PNL_FALLBACK_NOW = None


def _futures_reconciliation_status():
    data = _read_json(futures_reconciliation.DEFAULT_STATUS_FILE, {}) or {}
    return data if isinstance(data, dict) else {}


def _futures_reconciliation_positions():
    data = _futures_reconciliation_status()
    positions = data.get('positions') if isinstance(data.get('positions'), dict) else {}
    return positions


def _futures_reconciliation_entry(symbol):
    return _futures_reconciliation_positions().get(str(symbol or '').upper()) or {}


def _env():
    load_dotenv()
    return (
        os.environ.get('TELEGRAM_BOT_TOKEN', '').strip(),
        os.environ.get('TELEGRAM_CHAT_ID', '').strip(),
    )


def _env_diagnostic():
    load_dotenv()
    detected = [path for path in ENV_FILES if os.path.exists(path)]
    print('TELEGRAM COMMANDS DIAGNOSTIC')
    print(f'cwd: {os.getcwd()}')
    print('env files detected:')
    if detected:
        for path in detected:
            print(f'- {path}')
    else:
        print('- none')
    print(f'BOT_TOTAL_CAPITAL_LIMIT_USDT present: {bool(os.environ.get("BOT_TOTAL_CAPITAL_LIMIT_USDT"))}')
    print(f'BOT_SPOT_CAPITAL_LIMIT_USDT present: {bool(os.environ.get("BOT_SPOT_CAPITAL_LIMIT_USDT"))}')
    print(f'TELEGRAM_BOT_TOKEN present: {bool(os.environ.get("TELEGRAM_BOT_TOKEN"))}')
    print(f'TELEGRAM_CHAT_ID present: {bool(os.environ.get("TELEGRAM_CHAT_ID"))}')


def _read_json(path, default=None):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return default


def _read_jsonl(path):
    records = []
    corrupt = 0
    if not os.path.exists(path):
        return records, corrupt
    try:
        with open(path, encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    corrupt += 1
                    continue
                if isinstance(record, dict):
                    records.append(record)
    except Exception:
        return records, corrupt + 1
    return records, corrupt


def _mtime_iso(path):
    if not os.path.exists(path):
        return None
    return datetime.fromtimestamp(os.path.getmtime(path), timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def _mtime_short(path):
    value = _mtime_iso(path)
    return value.replace('T', ' ') if value else 'N/A'


def _parse_time(value):
    if value in (None, ''):
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, timezone.utc)
    text = str(value).strip()
    try:
        if text.isdigit():
            return datetime.fromtimestamp(int(text), timezone.utc)
        return datetime.fromisoformat(text.replace('Z', '+00:00'))
    except Exception:
        return None


def _fmt_uy(value):
    dt = _parse_time(value)
    if not dt:
        return 'N/A'
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(UY_TZ).strftime('%d/%m %H:%M UY')


def _fmt_uy_time(value):
    dt = _parse_time(value)
    if not dt:
        return 'N/A'
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(UY_TZ).strftime('%H:%M UY')


def _mtime_uy(path):
    if not os.path.exists(path):
        return 'N/A'
    return _fmt_uy(os.path.getmtime(path))


def _mtime_uy_time(path):
    if not os.path.exists(path):
        return 'N/A'
    return _fmt_uy_time(os.path.getmtime(path))


def _safety_pause_lines(snapshot=None):
    snapshot = snapshot if isinstance(snapshot, dict) else _bot_state()
    pause = snapshot.get('safety_pause') if isinstance(snapshot.get('safety_pause'), dict) else {}
    if not pause.get('active'):
        return []
    reason = pause.get('reason') or 'No disponible'
    reason_label = '4 SL diarios' if reason == 'daily_stop_loss_limit' else str(reason)
    return [
        '',
        '🛑 Pausa de seguridad activa',
        f'Motivo: {reason_label}',
        f'Hasta: {_fmt_uy_time(pause.get("until"))}',
    ]


def _is_recent(path, max_age_seconds):
    return os.path.exists(path) and time.time() - os.path.getmtime(path) <= max_age_seconds


def _is_test_mode():
    env_test = str(os.environ.get('BINANCEBOT_TEST_MODE') or '').lower() in {'1', 'true', 'yes'}
    argv = ' '.join(str(arg).lower() for arg in sys.argv)
    return env_test or 'unittest' in argv or 'discover' in argv


def _fmt(value):
    return 'N/A' if value is None or value == '' else str(value)


def _fmt_money(value):
    try:
        return f'{float(value):.2f} USDT'
    except (TypeError, ValueError):
        return 'N/A'


def _fmt_money_or_unavailable(value):
    try:
        if value is None:
            return 'No disponible'
        return f'{float(value):.2f} USDT'
    except (TypeError, ValueError):
        return 'No disponible'


def _fmt_pnl(value):
    try:
        return f'{float(value):+.2f} USDT'
    except (TypeError, ValueError):
        return 'N/A'


def _money_free(real, used):
    real = _to_float(real)
    used = _to_float(used)
    if real is None or used is None:
        return None
    return max(0.0, real - used)


def _fmt_equity(metrics):
    return _fmt_money(metrics.get('total_real'))


def _total_used(metrics):
    spot_used = _to_float(metrics.get('spot_used'))
    futures_used = _to_float(metrics.get('futures_used'))
    if spot_used is None and futures_used is None:
        return None
    return (spot_used or 0.0) + (futures_used or 0.0)


def _fmt_number(value, digits=2):
    if value is None:
        return 'N/A'
    try:
        return f'{float(value):.{digits}f}'
    except (TypeError, ValueError):
        return 'N/A'


def _fmt_count(value):
    try:
        return str(int(value or 0))
    except (TypeError, ValueError):
        return '0'


def _fmt_ratio(value):
    if value is None: return "N/A"
    try:
        if float(value) == float("inf"): return "∞"
    except (TypeError, ValueError): pass
    return _fmt_number(value, 2)


def _fmt_stat_pct(value):
    return f'{_fmt_number(value, 1)}%'


def _fmt_pct_plain(value):
    try:
        return f'{float(value):.1f}%'
    except (TypeError, ValueError):
        return 'N/A'


def _fmt_pct_or_unavailable(value):
    try:
        if value is None:
            return 'No disponible'
        return f'{float(value):.2f}%'
    except (TypeError, ValueError):
        return 'No disponible'


def _fmt_price(value):
    try:
        return f'{float(value):.4f}'
    except (TypeError, ValueError):
        return 'N/A'


def _fmt_price_or_unavailable(value):
    try:
        if value is None:
            return 'No disponible'
        return f'{float(value):.4f}'
    except (TypeError, ValueError):
        return 'No disponible'


def _fmt_pnl_or_unavailable(value):
    try:
        if value is None:
            return 'No disponible'
        return f'{float(value):+.2f} USDT'
    except (TypeError, ValueError):
        return 'No disponible'


def _fmt_signed_pct_or_unavailable(value):
    try:
        if value is None:
            return 'No disponible'
        return f'{float(value):+.1f}%'
    except (TypeError, ValueError):
        return 'No disponible'


def _fmt_distance_or_unavailable(value, sign):
    try:
        if value is None:
            return 'No disponible'
        return f'{sign}{abs(float(value)):.1f}%'
    except (TypeError, ValueError):
        return 'No disponible'


def _display_capacity(current, maximum):
    try:
        current_i = int(current)
    except (TypeError, ValueError):
        current_i = 0
    try:
        max_i = int(maximum)
    except (TypeError, ValueError):
        return str(maximum)
    return max(current_i, max_i)


def _to_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _reconciliation_allowed_count(metrics, reconciliation):
    allowed = reconciliation.get('allowed_count') if isinstance(reconciliation, dict) else None
    if allowed is None:
        allowed = metrics.get('max_shorts')
    return allowed


def _reconciliation_observed_count(metrics, reconciliation):
    if not isinstance(reconciliation, dict):
        return _to_int(metrics.get('short_count'))
    observed = reconciliation.get('observed_count')
    if observed is None or (_to_int(observed) == 0 and _to_int(metrics.get('short_count')) > 0):
        observed = metrics.get('short_count')
    return _to_int(observed)


def _reconciliation_status_label(reconciliation):
    if not isinstance(reconciliation, dict) or not reconciliation:
        return 'NO DISPONIBLE'
    status = reconciliation.get('status')
    if status:
        return status
    return 'ALINEADO' if reconciliation.get('aligned') is True else 'NO ALINEADO'


def _futures_reconciliation_has_risk(metrics, reconciliation):
    if not isinstance(reconciliation, dict) or not reconciliation:
        return False
    observed = _reconciliation_observed_count(metrics, reconciliation)
    allowed = _reconciliation_allowed_count(metrics, reconciliation)
    allowed_i = None
    try:
        if allowed is not None:
            allowed_i = int(allowed)
    except (TypeError, ValueError):
        allowed_i = None
    return (
        (allowed_i is not None and observed > allowed_i)
        or _to_int(reconciliation.get('unmanaged_count')) > 0
        or _to_int(reconciliation.get('orphan_count')) > 0
        or _to_int(reconciliation.get('unprotected_count')) > 0
        or _to_int(reconciliation.get('desynced_count')) > 0
    )


def _public_price(symbol, direction):
    if not symbol:
        return None
    base = CONFIG.futures_base if str(direction).lower() == 'short' else CONFIG.spot_base
    try:
        qs = urllib.parse.urlencode({'symbol': symbol})
        with urllib.request.urlopen(f'{base}/api/v3/ticker/price?{qs}' if 'fapi' not in base else f'{base}/fapi/v1/ticker/price?{qs}', timeout=4) as r:
            data = json.loads(r.read())
        return float(data.get('price'))
    except Exception:
        return None


def _compact_symbol(symbol):
    text = str(symbol or 'N/D').upper()
    return text[:-4] if text.endswith('USDT') and len(text) > 4 else text


def _side_abbrev(side):
    text = str(side or '').upper()
    if text.startswith('LONG') or text == 'L':
        return 'L'
    if text.startswith('SHORT') or text == 'S':
        return 'S'
    return text or 'N/D'


def _first_value(data, keys):
    if not isinstance(data, dict):
        return None
    for key in keys:
        value = data.get(key)
        if value is not None:
            return value
    return None


def _spot_position_view(pos):
    direction = str(pos.get('direction', '')).lower()
    side = _side_abbrev(direction.upper())
    raw_symbol = pos.get('symbol') or 'N/D'
    symbol = _compact_symbol(raw_symbol)
    icon = '🟢' if direction == 'long' else '🔴'
    entry = _to_float(pos.get('entry_price'))
    qty = _to_float(pos.get('quantity'))
    tp = _to_float(pos.get('tp'))
    sl = _to_float(pos.get('sl'))
    price = _public_price(raw_symbol, direction) or _to_float(pos.get('current_price')) or entry
    duration = _duration_short(pos.get('entry_time'))

    pnl = pnl_pct = tp_dist = sl_dist = tp_gain = sl_loss = None
    if entry and price and qty:
        if direction == 'short':
            pnl = (entry - price) * qty
            pnl_pct = (entry - price) / entry * 100
        else:
            pnl = (price - entry) * qty
            pnl_pct = (price - entry) / entry * 100
    if price and qty and tp is not None and sl is not None:
        if direction == 'short':
            tp_dist = max(0.0, (price - tp) / price * 100)
            sl_dist = max(0.0, (sl - price) / price * 100)
            tp_gain = max(0.0, (price - tp) * qty)
            sl_loss = -abs((sl - price) * qty)
        else:
            tp_dist = max(0.0, (tp - price) / price * 100)
            sl_dist = max(0.0, (price - sl) / price * 100)
            tp_gain = max(0.0, (tp - price) * qty)
            sl_loss = -abs((price - sl) * qty)

    return '\n'.join([
        f'{icon} {symbol} {side} | abierto {duration}',
        f'PnL: {_fmt_pnl_or_unavailable(pnl)} ({_fmt_signed_pct_or_unavailable(pnl_pct)})',
        (
            f'TP: {_fmt_distance_or_unavailable(tp_dist, "+")} ({_fmt_pnl_or_unavailable(tp_gain)}) | '
            f'SL: {_fmt_distance_or_unavailable(sl_dist, "-")} ({_fmt_pnl_or_unavailable(sl_loss)})'
        ),
    ])


def _position_symbol(pos):
    if not isinstance(pos, dict):
        return ''
    return str(pos.get('symbol') or '').upper()


def _spot_positions():
    return [
        pos for pos in _positions()
        if isinstance(pos, dict) and str(pos.get('direction', '')).lower() == 'long'
    ]


def _state_futures_positions():
    return [
        pos for pos in _positions()
        if isinstance(pos, dict) and str(pos.get('direction', '')).lower() == 'short'
    ]


def _observed_futures_positions():
    snapshot = _bot_state()
    positions_state = snapshot.get('positions') if isinstance(snapshot.get('positions'), dict) else {}
    short_state = positions_state.get('short') if isinstance(positions_state.get('short'), dict) else {}
    observed = short_state.get('observed')
    if isinstance(observed, list):
        return [pos for pos in observed if isinstance(pos, dict)]
    symbols = short_state.get('symbols')
    if isinstance(symbols, list):
        return [{'symbol': symbol, 'side': 'SHORT'} for symbol in symbols if symbol]
    return []


def _state_short_as_futures(pos):
    symbol = pos.get('symbol')
    entry = _to_float(pos.get('entry_price'))
    qty = _to_float(pos.get('quantity'))
    leverage = _to_float(pos.get('leverage'))
    mark = _public_price(symbol, 'short') or _to_float(pos.get('current_price')) or entry
    notional = abs(entry * qty) if entry is not None and qty is not None else None
    pnl = (entry - mark) * qty if entry is not None and mark is not None and qty is not None else None
    return {
        'symbol': symbol,
        'side': 'SHORT',
        'quantity': qty,
        'notional': notional,
        'entry_price': entry,
        'mark_price': mark,
        'unrealized_pnl': pnl,
        'leverage': leverage,
        'margin_type': pos.get('margin_type') or pos.get('marginType'),
        'tp': pos.get('tp'),
        'sl': pos.get('sl'),
        'tp_price': pos.get('tp_price'),
        'sl_price': pos.get('sl_price'),
        'take_profit': pos.get('take_profit'),
        'stop_loss': pos.get('stop_loss'),
        'entry_time': pos.get('entry_time'),
        'opened_at': pos.get('opened_at'),
    }


def _futures_positions_for_display():
    by_symbol = {
        _position_symbol(pos): dict(pos)
        for pos in _observed_futures_positions()
        if _position_symbol(pos)
    }
    for pos in _state_futures_positions():
        symbol = _position_symbol(pos)
        if not symbol:
            continue
        state_view = _state_short_as_futures(pos)
        if symbol in by_symbol:
            merged = by_symbol[symbol]
            for key, value in state_view.items():
                if merged.get(key) is None and value is not None:
                    merged[key] = value
        else:
            by_symbol[symbol] = state_view
    return list(by_symbol.values())


def _spot_open_pnl(pos):
    entry = _to_float(pos.get('entry_price'))
    qty = _to_float(pos.get('quantity'))
    symbol = pos.get('symbol')
    direction = str(pos.get('direction') or '').lower()
    price = _to_float(pos.get('current_price'))
    if price is None:
        price = _public_price(symbol, direction)
    if entry is None or qty is None or price is None:
        return None
    if direction == 'short':
        return (entry - price) * qty
    return (price - entry) * qty


def _open_pnl_total(spot_positions=None, futures_positions=None):
    values = []
    for pos in spot_positions if spot_positions is not None else _spot_positions():
        pnl = _spot_open_pnl(pos)
        if pnl is not None:
            values.append(pnl)
    for pos in futures_positions if futures_positions is not None else _futures_positions_for_display():
        pnl = _to_float(pos.get('unrealized_pnl'))
        if pnl is not None:
            values.append(pnl)
    return sum(values) if values else None


def _fmt_leverage(value):
    value = _to_float(value)
    if value is None:
        return 'No disponible'
    if value.is_integer():
        return f'x{int(value)}'
    return f'x{value:.2f}'


def _futures_position_view(pos):
    side_full = str(pos.get('side') or pos.get('direction') or 'UNKNOWN').upper()
    side = _side_abbrev(side_full)
    raw_symbol = pos.get('symbol') or 'N/D'
    symbol = _compact_symbol(raw_symbol)
    icon = '🟢' if side == 'L' else '🔴'
    entry = _to_float(pos.get('entry_price'))
    mark = _to_float(pos.get('mark_price') or pos.get('current_price'))
    qty = _to_float(pos.get('quantity'))
    notional = _to_float(pos.get('notional'))
    if qty is None and notional is not None and mark:
        qty = abs(notional) / mark
    pnl = _to_float(pos.get('unrealized_pnl'))
    if pnl is None and entry is not None and mark is not None and qty is not None:
        pnl = (mark - entry) * qty if side == 'L' else (entry - mark) * qty
    pnl_pct = None
    if entry and mark:
        pnl_pct = (mark - entry) / entry * 100 if side == 'L' else (entry - mark) / entry * 100
    tp = _to_float(_first_value(pos, ('tp', 'tp_price', 'take_profit', 'take_profit_price')))
    sl = _to_float(_first_value(pos, ('sl', 'sl_price', 'stop_loss', 'stop_loss_price')))
    duration = _duration_short(_first_value(pos, ('entry_time', 'opened_at', 'timestamp')))
    tp_dist = sl_dist = tp_gain = sl_loss = None
    if mark and qty is not None and tp is not None:
        if side == 'L':
            tp_dist = max(0.0, (tp - mark) / mark * 100)
            tp_gain = max(0.0, (tp - mark) * qty)
        else:
            tp_dist = max(0.0, (mark - tp) / mark * 100)
            tp_gain = max(0.0, (mark - tp) * qty)
    if mark and qty is not None and sl is not None:
        if side == 'L':
            sl_dist = max(0.0, (mark - sl) / mark * 100)
            sl_loss = -abs((mark - sl) * qty)
        else:
            sl_dist = max(0.0, (sl - mark) / mark * 100)
            sl_loss = -abs((sl - mark) * qty)
    reconciliation = _futures_reconciliation_entry(raw_symbol)
    classes = reconciliation.get('classification') or []
    tags = []
    if 'managed_futures_position' in classes:
        tags.append('Gestionada por bot')
    elif reconciliation:
        tags.append('Observada en Binance')
    if 'unmanaged_futures_position' in classes or 'orphan_futures_position' in classes:
        tags.append('No gestionada / huerfana')
    if 'unprotected_futures_position' in classes:
        tags.append('Sin proteccion')
    if 'desynced_closed_but_open_on_exchange' in classes:
        tags.append('Cerrada en historial, abierta en exchange')
    status_line = f'Estado: {" | ".join(tags)}' if tags else None
    return '\n'.join([
        f'{icon} {symbol} {side} | abierto {duration}',
        f'PnL: {_fmt_pnl_or_unavailable(pnl)} ({_fmt_signed_pct_or_unavailable(pnl_pct)})',
        (
            f'TP: {_fmt_distance_or_unavailable(tp_dist, "+")} ({_fmt_pnl_or_unavailable(tp_gain)}) | '
            f'SL: {_fmt_distance_or_unavailable(sl_dist, "-")} ({_fmt_pnl_or_unavailable(sl_loss)})'
        ),
        *([status_line] if status_line else []),
    ])


def _to_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _duration_short(entry_time):
    dt = _parse_time(entry_time)
    if dt is None:
        value = _to_float(entry_time)
        if value is not None:
            dt = datetime.fromtimestamp(value, timezone.utc)
    if dt is None:
        return 'N/A'
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    seconds = max(0, int((datetime.now(timezone.utc) - dt.astimezone(timezone.utc)).total_seconds()))
    hours, rem = divmod(seconds, 3600)
    minutes = rem // 60
    return f'{hours}h {minutes}m' if hours else f'{minutes}m'


def _load_offset():
    data = _read_json(OFFSET_FILE, {}) or {}
    try:
        return int(data.get('offset', 0))
    except (TypeError, ValueError):
        return 0


def _save_offset(offset):
    try:
        with open(OFFSET_FILE, 'w', encoding='utf-8') as f:
            json.dump({'offset': int(offset)}, f, separators=(',', ':'))
            f.write('\n')
    except Exception as exc:
        print(f'Telegram offset write failed: {exc}', file=sys.stderr)


def _state():
    data = _read_json(CONFIG.state_file, {}) or {}
    return data if isinstance(data, dict) else {}


def _bot_state():
    data = _read_json(BOT_STATE_FILE, {}) or {}
    return data if isinstance(data, dict) else {}


def _positions():
    positions = _state().get('positions')
    return positions if isinstance(positions, list) else []


def _capital_limits():
    return capital_manager.get_limits()


def _max_longs(spot_total):
    return _config_int('MAX_LONG_POSITIONS', 2)


def _max_shorts(futures_total):
    return _config_int('MAX_SHORT_POSITIONS', 2)


def _config_int(name, default):
    try:
        with open(os.path.join(BASE_DIR, 'config.py'), encoding='utf-8') as f:
            text = f.read()
        match = re.search(rf'^\s*{re.escape(name)}\s*=\s*([0-9]+)', text, re.MULTILINE)
        if match:
            return int(match.group(1))
    except Exception:
        pass
    return default


def _exposure_metrics():
    snapshot = _bot_state()
    capital = snapshot.get('capital') if isinstance(snapshot.get('capital'), dict) else None
    positions_state = snapshot.get('positions') if isinstance(snapshot.get('positions'), dict) else None
    if capital and positions_state:
        long_state = positions_state.get('long') or {}
        short_state = positions_state.get('short') or {}
        spot_target = capital.get('spot_target')
        futures_target = capital.get('futures_target')
        return {
            'long_count': long_state.get('current', 0),
            'short_count': short_state.get('current', 0),
            'max_longs': long_state.get('max', 'N/D'),
            'max_shorts': short_state.get('max', 'N/D'),
            'target_max_longs': long_state.get('target_max'),
            'target_max_shorts': short_state.get('target_max'),
            'long_capacity_status': long_state.get('target_capacity_status'),
            'long_new_entries_allowed': long_state.get('new_entries_allowed'),
            'total_real': capital.get('total_real'),
            'total_limit': capital.get('total_limit'),
            'total_authorized': capital.get('total_authorized'),
            'spot_real': capital.get('spot_real'),
            'spot_target': spot_target,
            'spot_used': capital.get('spot_used'),
            'spot_reserved': capital.get('spot_reserved'),
            'spot_total': spot_target,
            'futures_real': capital.get('futures_real'),
            'futures_target': futures_target,
            'futures_used': capital.get('futures_used'),
            'futures_available_balance': capital.get('futures_available_balance'),
            'futures_position_margin': capital.get('futures_position_margin'),
            'futures_wallet_balance': capital.get('futures_wallet_balance'),
            'futures_reserved': capital.get('futures_reserved'),
            'futures_total': futures_target,
            'warning': capital.get('warning'),
            'note': capital.get('note'),
            'rebalance': snapshot.get('rebalance') if isinstance(snapshot.get('rebalance'), dict) else {},
            'futures_reconciliation': short_state.get('reconciliation') if isinstance(short_state.get('reconciliation'), dict) else futures_reconciliation.reconciliation_summary_from_status(),
            'max_exposure_percent': capital.get('max_exposure_percent'),
            'max_position_percent': None,
        }
    positions = _positions()
    try:
        limits = _capital_limits()
        spot_total = limits.spot_capital_limit_usdt
        futures_total = limits.futures_capital_limit_usdt
    except Exception:
        spot_total = None
        futures_total = None

    long_positions = [p for p in positions if isinstance(p, dict) and p.get('direction') == 'long']
    short_positions = [p for p in positions if isinstance(p, dict) and p.get('direction') == 'short']
    spot_used = sum(float(p.get('entry_price') or 0) * float(p.get('quantity') or 0) for p in long_positions)
    futures_used = 0.0
    for pos in short_positions:
        leverage = float(pos.get('leverage') or 1)
        if leverage <= 0:
            leverage = 1.0
        futures_used += float(pos.get('entry_price') or 0) * float(pos.get('quantity') or 0) / leverage

    return {
        'long_count': len(long_positions),
        'short_count': len(short_positions),
        'max_longs': 'N/D',
        'max_shorts': 'N/D',
        'target_max_longs': None,
        'target_max_shorts': None,
        'long_capacity_status': None,
        'long_new_entries_allowed': None,
        'total_real': None,
        'total_limit': None,
        'total_authorized': None,
        'spot_real': None,
        'spot_target': spot_total,
        'spot_used': spot_used,
        'spot_reserved': None,
        'spot_total': spot_total,
        'futures_real': None,
        'futures_target': futures_total,
        'futures_used': futures_used,
        'futures_available_balance': None,
        'futures_position_margin': None,
        'futures_wallet_balance': None,
        'futures_reserved': None,
        'futures_total': futures_total,
        'warning': None,
        'note': None,
        'rebalance': {},
        'futures_reconciliation': futures_reconciliation.reconciliation_summary_from_status(),
        'max_exposure_percent': _env_number('BOT_MAX_EXPOSURE_PERCENT'),
        'max_position_percent': None,
    }


def _env_number(name):
    load_dotenv()
    try:
        return float(os.environ.get(name, ''))
    except ValueError:
        return None


def _max_longs_diagnostic():
    snapshot = _bot_state()
    capital = snapshot.get('capital') if isinstance(snapshot.get('capital'), dict) else {}
    positions = snapshot.get('positions') if isinstance(snapshot.get('positions'), dict) else {}
    long_state = positions.get('long') if isinstance(positions.get('long'), dict) else {}
    spot_real = capital.get('spot_real')
    spot_target = capital.get('spot_target')
    input_used = spot_target if spot_target is not None else spot_real
    reported_max = long_state.get('max')
    try:
        dynamic_result = _max_longs(float(input_used)) if input_used is not None else None
    except Exception as exc:
        dynamic_result = f'ERROR: {exc}'
    print('MAX LONGS DIAGNOSTIC')
    print(f'total_limit: {capital.get("total_limit")}')
    print(f'total_authorized: {capital.get("total_authorized")}')
    print(f'spot_real: {spot_real}')
    print(f'spot_target: {spot_target}')
    print(f'long_max_input_used: {input_used}')
    print('long_max_function: Telegram reads bot_state positions.long.max without visual override')
    print(f'long_max_fallback_config_result: {dynamic_result}')
    print(f'long_max_current_bot_state: {reported_max}')


def _merged_trades():
    records, corrupt = _read_jsonl(CONFIG.analytics_file)
    trades = {}
    for record in records:
        trade_id = record.get('trade_id')
        if not trade_id:
            continue
        trades.setdefault(trade_id, {}).update({k: v for k, v in record.items() if v is not None})
    return trades, corrupt


def _health_summary():
    state_exists = os.path.exists(CONFIG.state_file)
    state = _state()
    state_valid = state_exists and isinstance(state, dict)
    positions = state.get('positions', []) if isinstance(state.get('positions'), list) else []
    trades, corrupt_trades = _merged_trades()
    snapshots, corrupt_snapshots = _read_jsonl(CONFIG.decision_snapshots_file)
    open_trades = [t for t in trades.values() if t.get('status') == 'OPEN']
    alignment = health_alignment.classify_trade_state_alignment(
        open_trades,
        positions,
        state.get('spot_position_reconciliations'),
    )

    warnings = []
    errors = []
    if not state_valid:
        errors.append('state.json missing or invalid')
    if not os.path.exists(CONFIG.analytics_file):
        errors.append('trade_analytics.jsonl missing')
    if not os.path.exists(CONFIG.decision_snapshots_file):
        errors.append('decision_snapshots.jsonl missing')
    if corrupt_trades or corrupt_snapshots:
        errors.append(f'corrupt JSONL lines: {corrupt_trades + corrupt_snapshots}')
    if alignment['state_missing_in_analytics']:
        warnings.append('state positions missing in analytics')
    if alignment['analytics_missing_in_state']:
        warnings.append('analytics OPEN trades missing in state')
    if any(isinstance(s, dict) and s.get('candidates') == [] for s in snapshots[-5:]):
        warnings.append('recent snapshots without candidates')

    status = 'OK'
    if errors:
        status = 'ERROR'
    elif warnings:
        status = 'WARNING'
    return status, warnings, errors


def _bot_status():
    return bot_state_module.get_system_statuses().get('bot', 'UNKNOWN')


def _guardian_status():
    return bot_state_module.get_system_statuses().get('guardian', 'UNKNOWN')


def _dashboard_status():
    return bot_state_module.get_system_statuses().get('dashboard', 'UNKNOWN')


def _telegram_service_status():
    return bot_state_module.get_system_statuses().get('telegram', 'UNKNOWN')


def _diagnostics():
    snapshot = _bot_state()
    diagnostics = snapshot.get('diagnostics') if isinstance(snapshot.get('diagnostics'), dict) else {}
    rebalance = snapshot.get('rebalance') if isinstance(snapshot.get('rebalance'), dict) else {}
    return {
        'entries_allowed': diagnostics.get('entries_allowed'),
        'entries_status': diagnostics.get('entries_status') or ('ENABLED' if diagnostics.get('entries_allowed') is True else 'BLOCKED' if diagnostics.get('entries_allowed') is False else 'UNKNOWN'),
        'entries_reason': diagnostics.get('entries_reason') or 'No disponible',
        'long_entries_status': diagnostics.get('long_entries_status') or 'UNKNOWN',
        'long_entries_reason': diagnostics.get('long_entries_reason') or 'No disponible',
        'short_entries_status': diagnostics.get('short_entries_status') or 'UNKNOWN',
        'short_entries_reason': diagnostics.get('short_entries_reason') or 'No disponible',
        'rebalance': rebalance,
        'rebalance_status': rebalance.get('status') or diagnostics.get('rebalance_status') or 'UNKNOWN',
        'rebalance_reason': rebalance.get('reason') or diagnostics.get('rebalance_reason') or 'No disponible',
        'next_expected_action': diagnostics.get('next_expected_action') or 'No disponible',
        'capital_note': diagnostics.get('capital_note') or 'Ninguna',
        'last_warning': diagnostics.get('last_warning') or 'Ninguno',
        'last_error': diagnostics.get('last_error') or 'Ninguno',
    }


def _entries_label(status, allowed=None):
    status = str(status or '').upper()
    if status == 'ENABLED':
        return '\u2705 Habilitadas'
    if status == 'PARTIAL':
        return '\u26a0\ufe0f Parcialmente bloqueadas'
    if status == 'BLOCKED':
        return '\u274c Bloqueadas'
    if allowed is True:
        return '\u2705 Habilitadas'
    if allowed is False:
        return '\u274c Bloqueadas'
    return '\u26aa No disponible'


def _side_label(status):
    status = str(status or '').upper()
    if status == 'ENABLED':
        return '\u2705 Habilitados'
    if status == 'BLOCKED':
        return '\u26d4 Bloqueados'
    if status == 'WAITING':
        return '\u23f3 Esperando capital'
    return '\u26aa No disponible'


def _rebalance_label(status):
    labels = {
        'PENDING': '\u23f3 Pendiente',
        'NOT_REQUIRED': '\u2705 Alineado',
        'IN_PROGRESS': '\U0001F504 En progreso',
        'DONE': '\u2705 Completado',
        'RECONCILED': '✅ Alineado',
        'BLOCKED': '\u26d4 Bloqueado',
    }
    return labels.get(str(status or '').upper(), f'\u26aa {status or "UNKNOWN"}')


def _compact_waiting_reason(reason):
    text = str(reason or 'No disponible')
    match = re.search(r'([0-9]+(?:\.[0-9]+)?)\s*/\s*objetivo\s*([0-9]+(?:\.[0-9]+)?)\s*USDT', text, re.IGNORECASE)
    if match:
        return f'{float(match.group(1)):.2f} / {float(match.group(2)):.2f} USDT'
    return text


def _direction_label(direction):
    return {
        'SPOT_TO_FUTURES': 'Spot \u2192 Futures',
        'FUTURES_TO_SPOT': 'Futures \u2192 Spot',
        'NONE': 'Ninguno',
    }.get(str(direction or 'NONE'), str(direction or 'NONE'))


def _market_regime_label(value):
    key = str(value or 'unknown').lower()
    labels = {
        'bull': 'Bull',
        'bullish': 'Bull',
        'bear': 'Bear',
        'bearish': 'Bear',
        'sideways': 'Neutral',
        'neutral': 'Neutral',
        'unknown': 'Unknown',
    }
    icons = {
        'bull': '\U0001F7E2',
        'bullish': '\U0001F7E2',
        'bear': '\U0001F534',
        'bearish': '\U0001F534',
        'sideways': '\U0001F7E1',
        'neutral': '\U0001F7E1',
        'unknown': '\u26AA',
    }
    return icons.get(key, '\u26AA'), labels.get(key, str(value or 'No disponible').capitalize())


def _presentation_regime(value):
    key = str(value or 'unknown').strip().lower()
    return 'neutral' if key in {'neutral', 'sideways', 'sideway'} else key


def _merge_visual_buckets(*buckets):
    rows = [bucket for bucket in buckets if isinstance(bucket, dict)]
    merged = {}
    for key in ('trades', 'open', 'closed', 'win', 'loss', 'breakeven', 'pnl_total', 'gross_profit', 'gross_loss'):
        values = [_to_float(row.get(key)) for row in rows]
        merged[key] = sum(value for value in values if value is not None)
    closed = merged['closed'] or merged['win'] + merged['loss'] + merged['breakeven']
    merged['closed'] = closed
    merged['win_rate'] = (100.0 * merged['win'] / closed) if closed else None
    merged['expectancy'] = (merged['pnl_total'] / closed) if closed else None
    gross_loss = abs(merged['gross_loss'])
    merged['profit_factor'] = (merged['gross_profit'] / gross_loss) if gross_loss else (float('inf') if merged['gross_profit'] > 0 else None)
    return merged


FEATURES_HISTORY_FILE = os.path.join(PROJECT_DIR, 'data', 'history', 'features.jsonl')
TRADES_HISTORY_FILE = os.path.join(PROJECT_DIR, 'data', 'history', 'trades.jsonl')


def _feature_schema_progress(features_file=FEATURES_HISTORY_FILE, trades_file=TRADES_HISTORY_FILE):
    if not os.path.exists(features_file) or not os.path.exists(trades_file):
        return {"schema": "v2", "status": "BLOQUEADO POR CALIDAD", "available": False}
    if _is_test_mode() and features_file == FEATURES_HISTORY_FILE and trades_file == TRADES_HISTORY_FILE:
        return {"schema": "v2", "captures": 0, "closed": 0, "long_closed": 0, "short_closed": 0, "days": 0, "available": True, "status": "ACUMULANDO DATOS"}
    features, feature_errors = _read_jsonl(features_file)
    if feature_errors:
        return {'schema': 'v2', 'status': 'BLOQUEADO POR CALIDAD', 'available': False}
    v2 = [row for row in features if _to_int(row.get('feature_schema_version') or row.get('schema_version')) >= 2]
    ids = {str((row.get('identification') or {}).get('trade_id') or row.get('trade_id')) for row in v2}
    ids.discard('None')
    trades, trade_errors = _read_jsonl(trades_file)
    closed = {}
    for row in trades:
        trade_id = str(row.get('trade_id') or '')
        if trade_id in ids and str(row.get('status') or '').upper() == 'CLOSED':
            closed[trade_id] = str(row.get('side') or row.get('direction') or '').upper()
    timestamps = [_parse_time((row.get('identification') or {}).get('timestamp') or row.get('recorded_at')) for row in v2]
    timestamps = [value for value in timestamps if value]
    days = max(0, int((max(timestamps) - min(timestamps)).total_seconds() / 86400)) if len(timestamps) > 1 else 0
    long_closed = sum(side == 'LONG' for side in closed.values())
    short_closed = sum(side == 'SHORT' for side in closed.values())
    unavailable = bool(feature_errors or trade_errors)
    ready = not unavailable and len(closed) >= 150 and long_closed >= 50 and short_closed >= 50 and days >= 28
    status = 'BLOQUEADO POR CALIDAD' if unavailable else 'LISTO PARA REEVALUAR' if ready else 'ACUMULANDO DATOS'
    return {'schema': 'v2', 'captures': len(v2), 'closed': len(closed), 'long_closed': long_closed,
            'short_closed': short_closed, 'days': days, 'available': not unavailable, 'status': status}


def _feature_progress_lines(progress=None):
    progress = progress if isinstance(progress, dict) else _feature_schema_progress()
    if not progress.get('available'):
        return ['Schema features: v2', 'Datos v2: N/A', 'Estado: ' + str(progress.get('status') or 'BLOQUEADO POR CALIDAD')]
    return [
        'Schema features: ' + str(progress.get('schema', 'v2')),
        'Capturas: ' + str(progress.get('captures', 0)),
        'Cierres: ' + str(progress.get('closed', 0)) + ' / 150',
        'LONG: ' + str(progress.get('long_closed', 0)) + ' / 50 | SHORT: ' + str(progress.get('short_closed', 0)) + ' / 50',
        'Tiempo: ' + str(progress.get('days', 0)) + ' / 28 dias',
        'Estado: ' + str(progress.get('status', 'ACUMULANDO DATOS')),
    ]


def _market_info(snapshot=None):
    data = snapshot if isinstance(snapshot, dict) else _bot_state()
    market_info = data.get('market') if isinstance(data.get('market'), dict) else {}
    return market_info


def _current_market_regime(snapshot=None):
    return _market_regime_label(_market_info(snapshot).get('regime'))


def _fmt_signed_pct(value):
    try:
        return f'{float(value):+.2f}%'
    except (TypeError, ValueError):
        return 'No disponible'


def _fmt_usd_price(value):
    try:
        return f'${float(value):,.2f}'
    except (TypeError, ValueError):
        return 'No disponible'


def _market_summary_lines(snapshot=None):
    market_info = _market_info(snapshot)
    regime_icon, regime_label = _market_regime_label(market_info.get('regime'))
    directional = market_info.get('directional_mode')
    if directional is True:
        directional_label = 'Activo'
    elif directional is False:
        directional_label = 'Inactivo'
    else:
        directional_label = 'No disponible'
    return [
        f'{regime_icon} Régimen actual: {regime_label}',
        f'BTC 4h: {_fmt_signed_pct(market_info.get("btc_change_4h"))}',
        f'BTC precio: {_fmt_usd_price(market_info.get("btc_price"))}',
        f'Modo direccional: {directional_label}',
    ]


def _market_home_lines(snapshot=None):
    market_info = _market_info(snapshot)
    regime_icon, regime_label = _market_regime_label(market_info.get('regime'))
    return [
        f'{regime_icon} {regime_label} | BTC 4h {_fmt_signed_pct(market_info.get("btc_change_4h"))}',
        f'BTC: {_fmt_usd_price(market_info.get("btc_price"))}',
    ]


def _rebalance_reason_lines(rebalance):
    lines = []
    pending_reason = rebalance.get('pending_reason')
    blocked_reason = rebalance.get('blocked_reason')
    if pending_reason:
        lines.append(str(pending_reason))
    if blocked_reason:
        lines.append(f'Bloqueo: {blocked_reason}')
    http_status = rebalance.get('last_http_status')
    code = rebalance.get('last_binance_code')
    message = rebalance.get('last_message') or rebalance.get('last_error')
    if http_status or code is not None or message:
        if http_status:
            lines.append(f'HTTP {http_status}')
        if code is not None:
            lines.append(f'code={code}')
        if message and str(message) not in lines:
            lines.append(str(message))
        return lines
    return lines or ['Motivo desconocido.']


def _rebalance_pending_lines(rebalance, direction_label, amount):
    available = rebalance.get('available_balance')
    if available is None:
        available = rebalance.get('fut_free') if str(rebalance.get('direction') or '').upper() == 'FUTURES_TO_SPOT' else rebalance.get('spot_free')
    position_margin = rebalance.get('position_margin')
    if position_margin is None:
        position_margin = rebalance.get('futures_position_margin')
    lines = [
        '\u23f3 Rebalance pendiente',
        '',
        'Dirección:',
        direction_label,
        '',
        'Desbalance pendiente:',
        _fmt_money(amount),
        '',
        'Disponible para transferir:',
        _fmt_money(available),
        '',
        'Capital Futures comprometido:',
        _fmt_money(position_margin),
        '',
        'Buffer aplicado:',
        _fmt_money(rebalance.get('buffer_applied')),
        '',
        'Intentos:',
        str(rebalance.get('attempts') or 0),
        '',
        'Ultimo check:',
        _fmt_uy(rebalance.get('last_check')) if rebalance.get('last_check') else 'No disponible',
        '',
        'Último intento:',
        _fmt_uy(rebalance.get('last_attempt')) if rebalance.get('last_attempt') else 'No disponible',
        '',
        'Motivo / bloqueo:',
    ]
    lines.extend(_rebalance_reason_lines(rebalance))
    return lines


def _rebalance_display_status(rebalance):
    if not isinstance(rebalance, dict) or not rebalance:
        return 'unknown'
    status = str(rebalance.get('status') or '').upper()
    if status in {'NOT_REQUIRED', 'DONE'} or rebalance.get('reconciled') or rebalance.get('recovered'):
        return 'aligned'
    if status == 'BLOCKED':
        return 'blocked'
    if status == 'PENDING':
        has_check = bool(rebalance.get('last_check'))
        has_reason = bool(
            rebalance.get('pending_reason')
            or rebalance.get('blocked_reason')
            or rebalance.get('last_error')
            or rebalance.get('last_message')
            or rebalance.get('last_http_status')
            or rebalance.get('last_binance_code') is not None
        )
        return 'pending' if has_check or has_reason else 'incomplete'
    return 'unknown'


def _rebalance_has_context(rebalance):
    if not isinstance(rebalance, dict):
        return False
    return bool(
        rebalance.get('last_check')
        or rebalance.get('pending_reason')
        or rebalance.get('blocked_reason')
        or rebalance.get('last_error')
        or rebalance.get('last_message')
        or rebalance.get('last_http_status')
        or rebalance.get('last_binance_code') is not None
    )


def _capital_target_tolerance(rebalance):
    for key in ('tolerance', 'alignment_tolerance', 'rebalance_tolerance'):
        value = _to_float(rebalance.get(key) if isinstance(rebalance, dict) else None)
        if value is not None:
            return max(0.0, value)
    return 0.20


def _capital_targets_available(metrics):
    return all(
        _to_float(metrics.get(key)) is not None
        for key in ("spot_real", "futures_real", "spot_target", "futures_target")
    )


def _capital_targets_consistent(metrics, rebalance):
    spot_real = _to_float(metrics.get('spot_real'))
    futures_real = _to_float(metrics.get('futures_real'))
    spot_target = _to_float(metrics.get('spot_target'))
    futures_target = _to_float(metrics.get('futures_target'))
    if None in (spot_real, futures_real, spot_target, futures_target):
        return False
    tolerance = _capital_target_tolerance(rebalance)
    return abs(spot_real - spot_target) <= tolerance and abs(futures_real - futures_target) <= tolerance


def _capital_target_lines(metrics, rebalance, display_status):
    if display_status == 'aligned':
        if _capital_targets_consistent(metrics, rebalance):
            return [
                f'Spot objetivo: {_fmt_money(metrics.get("spot_target"))}',
                f'Futures objetivo: {_fmt_money(metrics.get("futures_target"))}',
            ]
        return [
            'Objetivo: No disponible',
            'Detalle: objetivo reportado no coincide con el estado actual.',
        ]
    if (display_status in {'pending', 'blocked'} and _rebalance_has_context(rebalance)
            and _capital_targets_available(metrics)):
        return [
            f'Spot objetivo: {_fmt_money(metrics.get("spot_target"))}',
            f'Futures objetivo: {_fmt_money(metrics.get("futures_target"))}',
        ]
    if display_status in {'pending', 'blocked'}:
        return ['Objetivo: No disponible']
    if display_status == 'incomplete':
        return ['Objetivo: No disponible']
    return [
        f'Spot objetivo: {_fmt_money(metrics.get("spot_target"))}',
        f'Futures objetivo: {_fmt_money(metrics.get("futures_target"))}',
    ]


def _rebalance_transferable_amount(rebalance, metrics):
    available = rebalance.get('available_balance')
    if available is not None:
        return available
    direction = str(rebalance.get('direction') or '').upper()
    if direction == 'FUTURES_TO_SPOT':
        return rebalance.get('fut_free') if rebalance.get('fut_free') is not None else metrics.get('futures_available_balance')
    if direction == 'SPOT_TO_FUTURES':
        return rebalance.get('spot_free') if rebalance.get('spot_free') is not None else _money_free(metrics.get('spot_real'), metrics.get('spot_used'))
    return None


def _rebalance_position_margin(rebalance, metrics):
    position_margin = rebalance.get('position_margin')
    if position_margin is None:
        position_margin = rebalance.get('futures_position_margin')
    if position_margin is None:
        position_margin = metrics.get('futures_position_margin')
    return position_margin


def _rebalance_reason_text(rebalance):
    lines = _rebalance_reason_lines(rebalance)
    if not lines or lines == ['Motivo desconocido.']:
        return 'No disponible'
    return ' | '.join(str(line) for line in lines if line)


def _rebalance_pending_lines_v2(rebalance, direction_label, amount, metrics):
    status = _rebalance_display_status(rebalance)
    if status == 'incomplete':
        return [
            'Estado: \u26a0\ufe0f Datos de rebalance incompletos',
            'Detalle: hay informacion pendiente sin timestamp o motivo confiable.',
        ]
    state_label = '\u26d4 Bloqueado' if status == 'blocked' else '\u23f3 Pendiente'
    lines = [
        f'Estado: {state_label}',
        f'Direccion: {direction_label}',
        f'Desbalance: {_fmt_money(amount)}',
        f'Transferible: {_fmt_money(_rebalance_transferable_amount(rebalance, metrics))}',
        f'Capital Futures comprometido: {_fmt_money(_rebalance_position_margin(rebalance, metrics))}',
    ]
    if rebalance.get('buffer_applied') is not None:
        lines.append(f'Buffer aplicado: {_fmt_money(rebalance.get("buffer_applied"))}')
    lines.extend([
        f'Intentos: {rebalance.get("attempts") or 0}',
        f'Ultimo check: {_fmt_uy(rebalance.get("last_check")) if rebalance.get("last_check") else "No disponible"}',
        f'Ultimo intento: {_fmt_uy(rebalance.get("last_attempt")) if rebalance.get("last_attempt") else "No disponible"}',
        f'Motivo: {_rebalance_reason_text(rebalance)}',
    ])
    return lines


def _rebalance_recovered_lines(rebalance):
    lines = [
        '\u2705 Recuperado autom\u00e1ticamente.',
    ]
    if rebalance.get('final_amount') is not None:
        lines.extend(['Monto final:', _fmt_money(rebalance.get('final_amount'))])
    if rebalance.get('buffer_applied') is not None:
        lines.extend(['Buffer aplicado:', _fmt_money(rebalance.get('buffer_applied'))])
    return lines


def _rebalance_reconciled_lines(rebalance):
    return [
        '✅ Rebalance reconciliado automáticamente por alineación observada.',
        'Capital alineado dentro de la tolerancia.',
    ]


def _status_icon(status):
    if status in {'ONLINE', 'RUNNING', 'OK'}:
        return '\U0001F7E2'
    if status == 'PAUSED':
        return '\u23f8\ufe0f'
    if status == 'WARNING':
        return '\U0001F7E1'
    return '\U0001F534'


def _version():
    return version_history.current_version()


def _version_metadata_lines():
    metadata = version_history.get_current_version_metadata()
    return [
        f'Bot version: {metadata.get("bot_version")}',
        f'Strategy version: {metadata.get("strategy_version")}',
        f'Schema version: {metadata.get("data_schema_version")}',
    ]


def _run_local(args):
    try:
        proc = subprocess.run(
            args,
            cwd=PROJECT_DIR,
            text=True,
            capture_output=True,
            timeout=3,
            check=False,
        )
        if proc.returncode == 0:
            return (proc.stdout or '').strip() or 'N/A'
    except Exception:
        pass
    return 'N/A'


def _git_commit():
    return _run_local(['git', 'rev-parse', '--short', 'HEAD'])


def _git_deploy_time():
    value = _run_local(['git', 'log', '-1', '--format=%ci'])
    if value == 'N/A':
        return value
    try:
        dt = datetime.strptime(value, '%Y-%m-%d %H:%M:%S %z')
        return dt.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
    except Exception:
        return value


def _systemd_active_since(service):
    value = _run_local(['systemctl', 'show', service, '--property=ActiveEnterTimestamp', '--value'])
    if not value or value == 'N/A':
        return 'N/A'
    try:
        clean = ' '.join(value.split()[1:])
        dt = datetime.strptime(clean, '%Y-%m-%d %H:%M:%S %Z').replace(tzinfo=timezone.utc)
        return _fmt_uy(dt)
    except Exception:
        return value


def _server_uptime():
    try:
        with open('/proc/uptime', encoding='utf-8') as f:
            seconds = float(f.read().split()[0])
        days = int(seconds // 86400)
        hours = int((seconds % 86400) // 3600)
        minutes = int((seconds % 3600) // 60)
        if days:
            return f'{days}d {hours}h {minutes}m'
        if hours:
            return f'{hours}h {minutes}m'
        return f'{minutes}m'
    except Exception:
        return 'N/A'


def _button(text, data):
    return {'text': text, 'callback_data': data}


def _stats_payload():
    warning = None
    stats_file = analytics_engine.DEFAULT_STATS_FILE
    if not os.path.exists(stats_file):
        warning = 'Stats no existia; reconstruido desde historial.'
    else:
        try:
            with open(stats_file, encoding='utf-8') as f:
                json.load(f)
        except Exception:
            warning = 'WARNING: stats.json corrupto; reconstruido desde historial.'
    try:
        stats = analytics_engine.load_stats()
    except Exception as exc:
        return analytics_engine._empty_stats(), f'WARNING: no pude cargar estadisticas ({exc}).'
    return stats, warning


def _stats_warning_lines(warning):
    return [warning, ''] if warning else []


def _bucket_line(label, bucket, include_duration=False):
    parts = [
        f'{label}:',
        f'Trades {_fmt_count(bucket.get("trades"))}',
        f'WR {_fmt_stat_pct(bucket.get("win_rate"))}',
        f'PnL {_fmt_pnl(bucket.get("pnl_total"))}',
        f'PF {_fmt_ratio(bucket.get("profit_factor"))}',
        f'Exp {_fmt_pnl(bucket.get("expectancy"))}',
    ]
    if include_duration:
        parts.append(f'Dur {_fmt_number(bucket.get("duration_average_minutes"), 1)}m')
    return ' | '.join(parts)


def _version_metric(value, formatter, closed):
    return formatter(value) if closed else 'N/A'


def _current_version_lines(stats):
    version = version_history.current_version()
    bucket = (stats.get('by_bot_version') or {}).get(version) or {}
    closed = _safe_count(bucket.get('closed'))
    return [
        f'Version actual: {version}',
        f'Trades {_fmt_count(bucket.get("trades"))} | Abiertos {_fmt_count(bucket.get("open"))} | Cerrados {_fmt_count(closed)}',
        f'Win {_fmt_count(bucket.get("win"))} | Loss {_fmt_count(bucket.get("loss"))} | WR {_version_metric(bucket.get("win_rate"), _fmt_stat_pct, closed)}',
        f'PnL {_fmt_pnl(bucket.get("pnl_total"))} | PF {_version_metric(bucket.get("profit_factor"), _fmt_ratio, closed)} | Exp {_version_metric(bucket.get("expectancy"), _fmt_pnl, closed)}',
    ]


def _version_sort_key(item):
    version, bucket = item
    return version == version_history.current_version(), bucket.get('last_trade') or bucket.get('first_trade') or '', version


def _render_versions_page(page_number=1, page_size=4):
    stats, warning = _stats_payload()
    versions = sorted((stats.get('by_bot_version') or {}).items(), key=_version_sort_key, reverse=True)
    total_pages = max(1, (len(versions) + page_size - 1) // page_size)
    page_number = min(max(1, int(page_number)), total_pages)
    start = (page_number - 1) * page_size
    lines = [f'Por version ({page_number}/{total_pages})', '']
    lines.extend(_stats_warning_lines(warning))
    for version, bucket in versions[start:start + page_size]:
        closed = _safe_count(bucket.get('closed'))
        lines.extend([
            str(version),
            f'T {_fmt_count(bucket.get("trades"))} | A {_fmt_count(bucket.get("open"))} | C {_fmt_count(closed)} | PnL {_fmt_pnl(bucket.get("pnl_total"))}',
            f'WR {_version_metric(bucket.get("win_rate"), _fmt_stat_pct, closed)} | PF {_version_metric(bucket.get("profit_factor"), _fmt_ratio, closed)} | Exp {_version_metric(bucket.get("expectancy"), _fmt_pnl, closed)}',
            f'Primera {_fmt_uy(bucket.get("first_trade"))} | Ultima {_fmt_uy(bucket.get("last_trade"))}',
        ])
    keyboard = []
    nav = []
    if page_number > 1:
        nav.append(_button('Anterior', f'stats_versions:{page_number - 1}'))
    if page_number < total_pages:
        nav.append(_button('Siguiente', f'stats_versions:{page_number + 1}'))
    if nav:
        keyboard.append(nav)
    keyboard.extend([[_button('Estadisticas', 'stats')], [_button('Actualizar', f'r:stats_versions:{page_number}')]])
    return {'page_id': 'stats_versions', 'text': '\n'.join(lines).rstrip(), 'reply_markup': {'inline_keyboard': keyboard}}


def _diag_metric(bucket, key, formatter):
    return formatter(bucket.get(key)) if bucket.get('closed', 0) else 'N/A'


def _diag_bucket_line(label, bucket):
    return (
        f'{label}: T {_fmt_count(bucket.get("trades"))} | C {_fmt_count(bucket.get("closed"))} | '
        f'WR {_diag_metric(bucket, "win_rate", _fmt_stat_pct)} | PnL {_fmt_pnl(bucket.get("pnl_total"))} | '
        f'PF {_diag_metric(bucket, "profit_factor", _fmt_ratio)} | Exp {_diag_metric(bucket, "expectancy", _fmt_pnl)}'
    )


def _fmt_optional(value, formatter):
    return formatter(value) if value is not None else 'N/A'


def _render_version_diagnostic_page(page_number=1):
    diagnostic = analytics_engine.get_version_diagnostic()
    page_number = min(max(int(page_number), 1), 4)
    summary = diagnostic.get('summary') or {}
    lines = [f'Diagnostico version ({page_number}/4)', str(diagnostic.get('version')), '']
    if page_number == 1:
        lines.extend([
            f'Trades {_fmt_count(summary.get("trades"))} | A {_fmt_count(summary.get("open"))} | C {_fmt_count(summary.get("closed"))}',
            f'Win {_fmt_count(summary.get("win"))} | Loss {_fmt_count(summary.get("loss"))} | WR {_diag_metric(summary, "win_rate", _fmt_stat_pct)}',
            f'PnL {_fmt_pnl(summary.get("pnl_total"))} | PF {_diag_metric(summary, "profit_factor", _fmt_ratio)} | Exp {_diag_metric(summary, "expectancy", _fmt_pnl)}',
            f'Primera {_fmt_uy(summary.get("first_trade"))}',
            f'Ultima {_fmt_uy(summary.get("last_trade"))}',
            '',
            'Long vs Short',
        ])
        for key in ('LONG', 'SHORT', 'UNKNOWN'):
            bucket = (diagnostic.get('by_side') or {}).get(key)
            if bucket:
                lines.append(_diag_bucket_line(key, bucket))
        lines.append('')
        lines.append('Regimen')
        for key in ('BULL', 'BEAR', 'NEUTRAL', 'UNKNOWN'):
            bucket = (diagnostic.get('by_regime') or {}).get(key)
            if bucket:
                lines.append(_diag_bucket_line(key.title(), bucket))
    elif page_number == 2:
        lines.append('Motivos de cierre')
        labels = {
            'TP': 'TP', 'SL': 'SL', 'PREVENTIVE': 'Preventivo', 'MANUAL': 'Manual',
            'RECONCILIATION': 'Reconciliacion', 'OTHER_UNKNOWN': 'Otros/Unknown',
        }
        for key, label in labels.items():
            item = (diagnostic.get('by_exit_reason') or {}).get(key) or {}
            lines.append(
                f'{label}: C {_fmt_count(item.get("closed"))} | PnL {_fmt_pnl(item.get("pnl_total"))} | '
                f'Prom {_fmt_optional(item.get("pnl_average"), _fmt_pnl)} | {_fmt_optional(item.get("closed_percent"), _fmt_stat_pct)}'
            )
        concentration = diagnostic.get('concentration') or {}
        lines.extend([
            '',
            'Concentracion de perdidas',
            f'PnL negativo: {_fmt_pnl(-(concentration.get("total_negative_pnl") or 0))}',
            f'Top 3 simbolos: {_fmt_optional(concentration.get("top3_symbol_loss_percent"), _fmt_stat_pct)}',
            f'Top 5 simbolos: {_fmt_optional(concentration.get("top5_symbol_loss_percent"), _fmt_stat_pct)}',
            f'Lado: {_fmt(concentration.get("largest_loss_side"))} {_fmt_optional(concentration.get("largest_loss_side_percent"), _fmt_stat_pct)}',
            f'Regimen: {_fmt(concentration.get("largest_loss_regime"))} {_fmt_optional(concentration.get("largest_loss_regime_percent"), _fmt_stat_pct)}',
            f'SL + preventivos: {_fmt_optional(concentration.get("sl_preventive_loss_percent"), _fmt_stat_pct)}',
            f'Flags: {", ".join(diagnostic.get("flags") or []) or "ninguno"}',
        ])
    elif page_number == 3:
        ranking = diagnostic.get('symbol_ranking') or []
        lines.append('5 peores simbolos')
        for item in ranking[:5]:
            lines.append(_diag_bucket_line(item.get('symbol'), item))
        lines.extend(['', '5 mejores simbolos'])
        best = list(reversed(ranking[-5:]))
        for item in best:
            lines.append(_diag_bucket_line(item.get('symbol'), item))
    else:
        sizing = diagnostic.get('sizing') or {}
        bounds = sizing.get('tercile_bounds') or {}
        distribution = sizing.get('distribution')
        lines.extend([
            'Tamano y exposicion',
            f'Muestra: {_fmt_count(sizing.get("sample_size"))}',
            f'Promedio: {_fmt_optional(sizing.get("average"), _fmt_money)}',
            f'Ganadores: {_fmt_optional(sizing.get("winner_average"), _fmt_money)}',
            f'Perdedores: {_fmt_optional(sizing.get("loser_average"), _fmt_money)}',
            f'PnL/unidad: {_fmt_optional(sizing.get("pnl_per_unit"), lambda value: _fmt_number(value, 6))}',
        ])
        if distribution:
            lines.extend([
                f'Bandas: pequeno <= {_fmt_money(bounds.get("small_max"))}; medio <= {_fmt_money(bounds.get("medium_max"))}',
                f'Distribucion: P {distribution.get("SMALL")} | M {distribution.get("MEDIUM")} | G {distribution.get("LARGE")}',
            ])
        else:
            lines.append('Bandas/distribucion: N/A')
        lines.extend(['', 'Reglas reproducibles:', (diagnostic.get('normalization_rules') or {}).get('size_bands', 'N/A')])
    nav = []
    if page_number > 1:
        nav.append(_button('Anterior', f'version_diag:{page_number - 1}'))
    if page_number < 4:
        nav.append(_button('Siguiente', f'version_diag:{page_number + 1}'))
    keyboard = [nav] if nav else []
    keyboard.extend([[_button('Estadisticas', 'stats')], [_button('Actualizar', f'r:version_diag:{page_number}')]])
    return {'page_id': 'version_diag', 'text': '\n'.join(lines), 'reply_markup': {'inline_keyboard': keyboard}}



def _short_report():
    return short_performance.build_report(version_history.current_version(), min_sample=5, top=10)


def _short_bucket_line(label, bucket):
    return f'{label}: C {_fmt_count(bucket.get("closed"))} | WR {_fmt_stat_pct(bucket.get("win_rate"))} | PnL {_fmt_pnl(bucket.get("pnl_total"))} | PF {_fmt_ratio(bucket.get("profit_factor"))}'


def _render_short_diagnostic_page(page_number=1):
    report = _short_report()
    page_number = min(max(int(page_number), 1), 4)
    universe, summary = report['universe'], report['summary']
    lines = [f'Diagnostico SHORT ({page_number}/4)', str(report['version']), 'Exploratorio; no cambia trading.', '']
    if page_number == 1:
        lines.extend([
            f'Total {_fmt_count(universe["total"])} | A {_fmt_count(universe["open"])} | C {_fmt_count(universe["closed"])}',
            f'Win {_fmt_count(universe["winners"])} | Loss {_fmt_count(universe["losers"])} | WR {_fmt_stat_pct(summary.get("win_rate"))}',
            f'PnL {_fmt_pnl(summary.get("pnl_total"))} | PF {_fmt_ratio(summary.get("profit_factor"))} | Exp {_fmt_pnl(summary.get("expectancy"))}',
            '', 'Regimen',
        ])
        for name in ('BULL', 'BEAR', 'NEUTRAL', 'UNKNOWN'):
            bucket = report['regimes'][name]
            if bucket.get('trades'):
                lines.append(_short_bucket_line(name.title(), bucket))
        lines.extend(['', 'Cierres'])
        for name in ('TP', 'SL', 'PREVENTIVE', 'MANUAL', 'RECONCILIATION', 'OTHER_UNKNOWN'):
            bucket = report['exit_reasons'][name]
            if bucket.get('closed'):
                lines.append(f'{name}: C {bucket["closed"]} | PnL {_fmt_pnl(bucket.get("pnl_total"))}')
    elif page_number == 2:
        comparisons = [
            (name, data) for name, data in report['winner_loser_comparison'].items()
            if name not in ('pnl_usdt', 'pnl_pct')
        ]
        comparisons.sort(key=lambda item: abs(item[1].get('cohen_d') or 0), reverse=True)
        lines.append('Ganadores vs perdedores')
        for name, data in comparisons[:8]:
            lines.append(f'{name}: n {data["valid"]} | diff {_fmt_number(data.get("mean_difference"), 3)} | d {_fmt_number(data.get("cohen_d"), 2)}')
        quality = report['data_quality']
        lines.extend([
            '', 'Calidad de datos',
            f'Snapshots: {quality["opening_snapshot_found"]}/{universe["total"]}',
            f'Completos {quality["complete"]} | Parciales {quality["partial"]} | Recovered {quality["recovered"]}',
            'Mayor missingness:',
        ])
        missing = sorted(quality['missingness'].items(), key=lambda item: item[1].get('missing_percent') or 0, reverse=True)
        for name, data in missing[:5]:
            lines.append(f'{name}: {_fmt_stat_pct(data.get("missing_percent"))}')
    elif page_number == 3:
        lines.append('Peores simbolos')
        for item in report['symbols']['worst'][:5]:
            lines.append(_short_bucket_line(item['symbol'], item))
        lines.extend(['', 'Mejores simbolos'])
        for item in report['symbols']['best'][:5]:
            lines.append(_short_bucket_line(item['symbol'], item))
        concentration = report['symbols']['concentration']
        lines.extend([
            '', 'Concentracion de perdidas',
            f'Top 1 {_fmt_stat_pct(concentration.get("top1_loss_percent"))}',
            f'Top 3 {_fmt_stat_pct(concentration.get("top3_loss_percent"))}',
            f'Top 5 {_fmt_stat_pct(concentration.get("top5_loss_percent"))}',
        ])
    else:
        lines.append('Reglas candidatas offline')
        for rule in report['candidate_rules']:
            lines.extend([
                rule['name'],
                f'Ret {rule["retained"]} | Desc {rule["discarded"]} | Cob {_fmt_stat_pct(rule.get("coverage_percent"))}',
                f'PnL {_fmt_pnl(rule["original"].get("pnl_total"))} -> {_fmt_pnl(rule["filtered"].get("pnl_total"))} | PF {_fmt_ratio(rule["filtered"].get("profit_factor"))}',
            ])
        lines.extend(['', f'Flags: {", ".join(report["flags"])}', 'No se selecciona ni aplica ninguna regla.'])
    nav = []
    if page_number > 1:
        nav.append(_button('Anterior', f'short_diag:{page_number - 1}'))
    if page_number < 4:
        nav.append(_button('Siguiente', f'short_diag:{page_number + 1}'))
    keyboard = [nav] if nav else []
    keyboard.extend([[_button('Diagnostico version', 'version_diag:1')], [_button('Actualizar', f'r:short_diag:{page_number}')]])
    return {'page_id': 'short_diag', 'text': '\n'.join(lines), 'reply_markup': {'inline_keyboard': keyboard}}


def _pnl_for_period(stats, key):
    today = datetime.now(UY_TZ)
    if key == 'day':
        return stats.get('general', {}).get('pnl_daily', {}).get(today.date().isoformat())
    if key == 'week':
        iso = today.isocalendar()
        return stats.get('general', {}).get('pnl_weekly', {}).get(f'{iso.year}-W{iso.week:02d}')
    if key == 'month':
        return stats.get('general', {}).get('pnl_monthly', {}).get(f'{today.year:04d}-{today.month:02d}')
    return None


def _closed_trade_timestamp(record):
    if not isinstance(record, dict):
        return None
    return (
        record.get('exit_time')
        or record.get('closed_at')
        or record.get('timestamp')
        or record.get('event_time')
    )


def _is_closed_trade_record(record):
    if not isinstance(record, dict):
        return False
    status = str(record.get('status') or '').upper()
    event_type = str(record.get('event_type') or '').upper()
    return status == 'CLOSED' or event_type == 'TRADE_CLOSE'


def _pnl_today_from_records(records, now=None):
    now = now or datetime.now(UY_TZ)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UY_TZ)
    today_uy = now.astimezone(UY_TZ).date()
    values = []
    for record in records or []:
        if not _is_closed_trade_record(record):
            continue
        pnl = _to_float(record.get('pnl_usdt'))
        if pnl is None:
            continue
        dt = _parse_time(_closed_trade_timestamp(record))
        if not dt:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        if dt.astimezone(UY_TZ).date() == today_uy:
            values.append(pnl)
    return sum(values) if values else None


def _daily_closed_trade_pnl_from_history(paths, now=None):
    values = []
    for path in paths or []:
        records, _corrupt = _read_jsonl(path)
        pnl = _pnl_today_from_records(records, now=now)
        if pnl is not None:
            values.append(pnl)
    return sum(values) if values else None


def _fallback_today_pnl_from_closed_trades(paths=None, now=None):
    explicit_paths = paths is not None
    if paths is None:
        paths = DAILY_PNL_FALLBACK_PATHS
    if paths is None and _is_test_mode():
        return None
    if paths is None:
        paths = (
            CONFIG.analytics_file,
            os.path.join(PROJECT_DIR, 'data', 'history', 'trades.jsonl'),
        )
    if not explicit_paths and paths is DAILY_PNL_FALLBACK_PATHS and paths is None:
        return None
    return _daily_closed_trade_pnl_from_history(paths, now=now or DAILY_PNL_FALLBACK_NOW)


def _analytics_pnl_summary(snapshot=None):
    snapshot = snapshot if isinstance(snapshot, dict) else None
    pnl_state = snapshot.get('pnl') if isinstance((snapshot or {}).get('pnl'), dict) else {}
    try:
        stats, _warning = _stats_payload()
        general = stats.get('general') if isinstance(stats, dict) else {}
        pnl = {
            'today': _pnl_for_period(stats, 'day') if isinstance(stats, dict) else None,
            'total': (general or {}).get('pnl_total'),
        }
        if pnl.get('today') is None:
            pnl['today'] = _fallback_today_pnl_from_closed_trades()
        if pnl.get('today') is not None or pnl.get('total') is not None:
            return pnl
    except Exception:
        pass
    if pnl_state.get('today') is not None or pnl_state.get('total') is not None:
        return {
            'today': pnl_state.get('today') if pnl_state.get('today') is not None else _fallback_today_pnl_from_closed_trades(),
            'total': pnl_state.get('total'),
        }
    return {'today': _fallback_today_pnl_from_closed_trades(), 'total': None}


def _capital_accounting_payload(metrics=None):
    metrics = metrics or _exposure_metrics()
    current_equity = metrics.get('total_real')
    starting_equity = (
        metrics.get('capital_accounting_starting_equity')
        if metrics.get('capital_accounting_starting_equity') is not None
        else metrics.get('starting_equity')
    )
    has_reliable_baseline = starting_equity is not None
    try:
        summary = analytics_engine.get_live_capital_accounting_stats() or {}
    except Exception:
        summary = {}
    payload = {
        'external_deposits': summary.get('external_deposits', 0.0),
        'external_withdrawals': summary.get('external_withdrawals', 0.0),
        'net_external_flows': summary.get('net_external_flows', 0.0),
        'commissions': summary.get('commissions', 0.0),
        'funding': summary.get('funding', 0.0),
        'realized_trading_pnl': summary.get('realized_trading_pnl', 0.0),
        'adjusted_equity': summary.get('adjusted_equity') if current_equity is not None else None,
        'adjusted_pnl': summary.get('adjusted_pnl') if current_equity is not None and has_reliable_baseline else None,
        'adjusted_roi': summary.get('adjusted_roi') if current_equity is not None and has_reliable_baseline else None,
        'initial_capital': summary.get('initial_capital'),
        'net_contributed_capital': summary.get('net_contributed_capital'),
        'realized_pnl_net_of_fees': summary.get('realized_pnl_net_of_fees'),
        'trading_fees_informational': summary.get('trading_fees_informational'),
        'funding_net': summary.get('funding_net'),
        'trading_pnl_net': summary.get('trading_pnl_net'),
        'trading_roi_pct': summary.get('trading_roi_pct'),
        'accounting_status': summary.get('accounting_status', 'INCOMPLETE_DATA'),
        'accounting_complete': bool(summary.get('accounting_complete')),
        'accounting_start_timestamp': summary.get('accounting_start_timestamp'),
        'baseline_unrealized_pnl': summary.get('baseline_unrealized_pnl'),
        'current_unrealized_pnl': summary.get('current_unrealized_pnl'),
        'unrealized_change_since_bootstrap': summary.get('unrealized_change_since_bootstrap'),
        'current_spot_unrealized_pnl': summary.get('current_spot_unrealized_pnl'),
        'current_futures_unrealized_pnl': summary.get('current_futures_unrealized_pnl'),
        'observation_timestamp': summary.get('observation_timestamp'),
        'observation_complete': bool(summary.get('observation_complete')),
        'missing_fields': summary.get('missing_fields') or [],
        'has_reliable_baseline': has_reliable_baseline,
        'observed_equity': summary.get('observed_equity'),
        'spot_untracked_coins_value': summary.get('spot_untracked_coins_value'),
        'spot_bnb_value': summary.get('spot_bnb_value'),
        'fee_reconciliation': _fee_reconciliation_summary(),
    }
    return payload


def _fee_reconciliation_summary():
    try:
        return fee_reconciliation.summary()
    except Exception:
        return None


def _fee_reconciliation_lines(accounting):
    rec = accounting.get('fee_reconciliation') or {}
    if not rec.get('reconciled') and not rec.get('skipped'):
        return ['Conciliado con Binance: sin trades todavia']
    return [
        f'Conciliado con Binance: {rec.get("reconciled", 0)} trades (omitidos {rec.get("skipped", 0)})',
        f'- PnL estimado / real: {_fmt_money_or_unavailable(rec.get("estimated_pnl"))} / {_fmt_money_or_unavailable(rec.get("exchange_pnl"))}',
        f'- Comisiones reales: {_fmt_money_or_unavailable(rec.get("fees_usdt"))}',
    ]


def _capital_accounting_lines(metrics=None, compact=False, accounting=None):
    accounting = accounting if accounting is not None else _capital_accounting_payload(metrics)
    if compact:
        lines = [
            'Trading ajustado:',
            f'PnL Trading: {_fmt_money_or_unavailable(accounting.get("adjusted_pnl"))}',
            f'ROI Trading: {_fmt_pct_or_unavailable(accounting.get("adjusted_roi"))}',
        ]
        if not accounting.get('has_reliable_baseline'):
            lines.append('Motivo: faltan aportes/retiros/base inicial confiable')
        lines.extend([
            f'Aportes netos: {_fmt_money_or_unavailable(accounting.get("net_external_flows"))}',
            f'Comisiones: {_fmt_money_or_unavailable(accounting.get("commissions"))}',
            f'Funding: {_fmt_money_or_unavailable(accounting.get("funding"))}',
        ])
        return lines
    return [
        'Contabilidad:',
        f'Contabilidad desde: {accounting.get("accounting_start_timestamp") or "N/A"}',
        f'Capital inicial: {_fmt_money_or_unavailable(accounting.get("initial_capital"))}',
        f'Depositos externos: {_fmt_money_or_unavailable(accounting.get("external_deposits"))}',
        f'Retiros externos: {_fmt_money_or_unavailable(accounting.get("external_withdrawals"))}',
        f'Flujo externo neto: {_fmt_money_or_unavailable(accounting.get("net_external_flows"))}',
        f'PnL Trading neto: {_fmt_money_or_unavailable(accounting.get("trading_pnl_net"))}',
        f'ROI Trading: {_fmt_pct_or_unavailable(accounting.get("trading_roi_pct"))}',
        *_fee_reconciliation_lines(accounting),
        f'PnL no realizado inicial: {_fmt_money_or_unavailable(accounting.get("baseline_unrealized_pnl"))}',
        f'PnL no realizado Spot/Futures: {_fmt_money_or_unavailable(accounting.get("current_spot_unrealized_pnl"))} / {_fmt_money_or_unavailable(accounting.get("current_futures_unrealized_pnl"))}',
        f'Observacion actual: {"completa" if accounting.get("observation_complete") else "incompleta"}',
        f'Cambio no realizado: {_fmt_money_or_unavailable(accounting.get("unrealized_change_since_bootstrap"))}',
        f'Estado contable: {accounting.get("accounting_status") or "INCOMPLETE_DATA"}',
        f'Equity ajustado: {_fmt_money_or_unavailable(accounting.get("adjusted_equity"))}',
        f'PnL ajustado: {_fmt_money_or_unavailable(accounting.get("adjusted_pnl"))}',
        f'ROI ajustado: {_fmt_pct_or_unavailable(accounting.get("adjusted_roi"))}',
    ]


def _safe_count(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _live_open_positions_count():
    metrics = _exposure_metrics()
    return _safe_count(metrics.get('long_count')) + _safe_count(metrics.get('short_count'))


def _stats_live_trade_counts(general):
    closed = _safe_count((general or {}).get('closed_trades'))
    opened = _live_open_positions_count()
    return {
        'total': closed + opened,
        'opened': opened,
        'closed': closed,
    }


def _timeline_category_label(category):
    return decision_timeline.CATEGORY_LABELS_ES.get(str(category or '').upper(), str(category or ''))


MIN_INSIGHT_SAMPLE = 5


def _closed_count(bucket):
    try:
        return int((bucket or {}).get('closed') or (bucket or {}).get('closed_trades') or 0)
    except (TypeError, ValueError):
        return 0


def _has_comparable_sample(buckets, minimum=MIN_INSIGHT_SAMPLE):
    return sum(1 for bucket in buckets if _closed_count(bucket) >= minimum) >= 2


def _insufficient_insight_lines(stats):
    lines = []
    general = stats.get('general') or {}
    closed = _closed_count(general)
    if closed < MIN_INSIGHT_SAMPLE:
        lines.append('Aún no hay suficientes operaciones para determinar la mayor pérdida.')
        lines.append('Todavía no hay muestra suficiente para validar Profit Factor o Win Rate.')

    symbols = (stats.get('by_symbol') or {}).values()
    if not _has_comparable_sample(symbols):
        lines.append('Muestra insuficiente para comparar símbolos.')

    directions = stats.get('by_direction') or {}
    if _closed_count(directions.get('LONG')) < MIN_INSIGHT_SAMPLE or _closed_count(directions.get('SHORT')) < MIN_INSIGHT_SAMPLE:
        lines.append('Muestra insuficiente para comparar LONG vs SHORT.')

    regimes = [bucket for name, bucket in (stats.get('by_regime') or {}).items() if str(name).lower() != 'unknown']
    if not _has_comparable_sample(regimes):
        lines.append('Muestra insuficiente para comparar regímenes.')

    hours = (stats.get('time') or {}).get('hour') or {}
    if not _has_comparable_sample(hours.values()):
        lines.append('Muestra insuficiente para determinar mejor o peor hora.')
    return lines


def _insight_has_enough_sample(item):
    text = str(item.get('texto') or '').lower()
    data = item.get('datos_utilizados') or item.get('datos') or item.get('data') or {}
    if any(term in text for term in (
        'mayor perdida',
        'mayor pérdida',
        'profit factor actual',
        'mayor ganancia',
    )):
        return _closed_count(data) >= MIN_INSIGHT_SAMPLE
    if any(term in text for term in ('simbolo mas', 'símbolo mas', 'simbolo menos', 'símbolo menos', 'mayor win rate')):
        return _closed_count(data) >= MIN_INSIGHT_SAMPLE
    if any(term in text for term in ('regimen mas', 'régimen mas', 'regimen menos', 'régimen menos')):
        return _closed_count(data) >= MIN_INSIGHT_SAMPLE
    if any(term in text for term in ('mejor hora', 'peor hora', 'mejor dia', 'peor dia', 'mejor día', 'peor día')):
        return _closed_count(data) >= MIN_INSIGHT_SAMPLE
    if 'rinde mejor' in text and ('long' in text or 'short' in text):
        long_b = data.get('LONG') if isinstance(data, dict) else {}
        short_b = data.get('SHORT') if isinstance(data, dict) else {}
        return _closed_count(long_b) >= MIN_INSIGHT_SAMPLE and _closed_count(short_b) >= MIN_INSIGHT_SAMPLE
    return True


def _nav_keyboard(page_id):
    if page_id == 'home':
        return [[_button('🔄 Actualizar', 'r:home')]]
    return [[_button('◀ Menú', 'home')], [_button('🔄 Actualizar', f'r:{page_id}')]]


def _timeline_text(filter_text=None):
    category = "OPERATIONAL"
    symbol = None
    if filter_text:
        value = filter_text.strip().upper()
        if value in decision_timeline.CATEGORIES or value in decision_timeline.EVENT_CATEGORIES:
            category = value
        elif re.fullmatch(r'[A-Z0-9]{2,20}', value):
            symbol = value
    events = decision_timeline.read_recent_events(limit=10, category=category, symbol=symbol)
    title = '\U0001F4DC Timeline'
    if category:
        title += f' | {_timeline_category_label(category)}'
    if symbol:
        title += f' | {symbol}'
    lines = [title, '']
    if not events:
        lines.append('Sin eventos registrados.')
    for event in events:
        timestamp = event.get("occurred_at") or event.get("timestamp") or event.get("recorded_at")
        label = str(event.get("message") or event.get("summary") or event.get("event_type") or event.get("event") or "Evento").replace("_", " ")
        reason = event.get("reason_code") or (event.get("details") or {}).get("reason")
        lines.append(f"{_fmt_uy_time(timestamp)} — {label}")
        if reason:
            lines.append(str(reason).replace("_", " ").lower())
        lines.append("")
    return '\n'.join(lines).rstrip()


def _insights_payload():
    try:
        return insights_engine.load_insights()
    except Exception as exc:
        return {'warnings': [f'WARNING: no pude cargar insights ({exc}).'], 'summary': []}


def _trade_inspector_text(mode='latest', trade_id=None):
    if trade_id:
        report = trade_inspector.inspect_trade(trade_id=trade_id)
        return trade_inspector.format_for_telegram(report)
    if mode == 'winner':
        return trade_inspector.format_for_telegram(trade_inspector.inspect_latest(result='WIN'))
    if mode == 'loser':
        return trade_inspector.format_for_telegram(trade_inspector.inspect_latest(result='LOSS'))
    if mode == 'list':
        rows = trade_inspector.list_recent_trades(limit=8)
        lines = ['\U0001F50D Seleccionar trade', '']
        if not rows:
            lines.append('Sin trades registrados.')
        for row in rows:
            lines.append(
                f'{row.get("trade_id")} | {row.get("symbol")} {row.get("direction")} | '
                f'{_fmt_pnl(row.get("pnl_usdt"))} | {row.get("exit_reason")}'
            )
        lines.extend(['', 'Use /inspect <trade_id> para ver el detalle.'])
        return '\n'.join(lines)
    return trade_inspector.format_for_telegram(trade_inspector.inspect_latest())


class MenuPage:
    page_id = ''

    def title(self):
        return ''

    def render(self):
        return self.title()

    def keyboard(self):
        return _nav_keyboard(self.page_id)


class HomePage(MenuPage):
    page_id = 'home'

    def render(self):
        snapshot = _bot_state()
        system = snapshot.get('system') if isinstance(snapshot.get('system'), dict) else {}
        pnl, metrics = _analytics_pnl_summary(snapshot), _exposure_metrics()
        bot, guardian = _bot_status(), _guardian_status()
        reconciliation = metrics.get('futures_reconciliation') or {}
        shorts = f"{_reconciliation_observed_count(metrics, reconciliation)} obs / {_to_int(reconciliation.get('managed_count'))} gest ⚠️" if _futures_reconciliation_has_risk(metrics, reconciliation) else f"{metrics['short_count']}/{_display_capacity(metrics['short_count'], metrics['max_shorts'])}"
        return '\n'.join(['🤖 BinanceBot', f'Bot: {_status_icon(bot)} {bot} | Guardian: {_status_icon(guardian)} {guardian}', '',
            f'💰 Equity: {_fmt_equity(metrics)}', f'Hoy: {_fmt_pnl(pnl.get("today"))} | Total: {_fmt_pnl(pnl.get("total"))}', '',
            f'📈 Longs: {metrics["long_count"]}/{_display_capacity(metrics["long_count"], metrics["max_longs"])}', f'📉 Shorts: {shorts}', '',
            f'💼 Spot: {_fmt_money(metrics["spot_used"])} / {_fmt_money(metrics["spot_real"])}', f'💼 Futures: {_fmt_money(metrics["futures_used"])} / {_fmt_money(metrics["futures_real"])}', '',
            '🌐 Mercado: ' + _current_market_regime(snapshot)[1], f'BTC 4h: {_fmt_signed_pct(_market_info(snapshot).get("btc_change_4h"))} | BTC: {_fmt_usd_price(_market_info(snapshot).get("btc_price"))}', '',
            f'🕒 Ultimo ciclo: {_fmt_uy_time(system.get("last_execution")) if system.get("last_execution") else _mtime_uy_time(CONFIG.state_file)}'])

    def keyboard(self):
        return [[_button('💰 Capital', 'capital'), _button('📂 Posiciones', 'positions')], [_button('📈 Trades', 'trades'), _button('🔎 Inspeccionar Trade', 'inspect')],
            [_button('❤️ Salud', 'health')], [_button('🩺 Diagnostico', 'diagnostics'), _button('📸 Snapshots', 'snapshots')],
            [_button('📜 Timeline', 'timeline'), _button('💡 Insights', 'insights')], [_button('📊 Estadisticas', 'stats'), _button('⚙ Sistema', 'system')], [_button('🔄 Actualizar', 'r:home')]]


class CapitalPage(MenuPage):
    page_id = 'capital'

    def render(self):
        metrics = _exposure_metrics()
        snapshot = _bot_state()
        max_exposure = metrics.get('max_exposure_percent')
        max_position = metrics.get('max_position_percent')
        rebalance = metrics.get('rebalance') or {}
        direction_label = _direction_label(rebalance.get('direction'))
        accounting = _capital_accounting_payload(metrics)
        lines = [
            '\U0001F4B0 Capital',
            '',
            'Mercado:',
            *_market_summary_lines(snapshot),
            '',
            'Total:',
            f'Real: {_fmt_money(metrics["total_real"])}',
            f'Usado: {_fmt_money(_total_used(metrics))}',
            f'Libre: {_fmt_money(_money_free(metrics.get("total_real"), _total_used(metrics)))}',
            f'Autorizado: {_fmt_money(metrics["total_authorized"])}',
            f'Limite: {_fmt_money(metrics["total_limit"])}',
            f'Con monedas Spot (mercado): {_fmt_money_or_unavailable(accounting.get("observed_equity") if accounting.get("observation_complete") else None)}',
            '',
            'Spot:',
            f'Real: {_fmt_money(metrics["spot_real"])}',
            f'Usado: {_fmt_money(metrics["spot_used"])}',
            f'Libre: {_fmt_money(_money_free(metrics.get("spot_real"), metrics.get("spot_used")))}',
            f'Monedas fuera de posiciones: {_fmt_money_or_unavailable(accounting.get("spot_untracked_coins_value"))}',
            f'BNB: {_fmt_money_or_unavailable(accounting.get("spot_bnb_value"))}',
        ]
        if metrics.get('spot_reserved'):
            lines.append(f'Reserva: {_fmt_money(metrics.get("spot_reserved"))}')
        lines.extend([
            '',
            'Futures:',
            f'Real: {_fmt_money(metrics["futures_real"])}',
            f'Margen usado: {_fmt_money(metrics["futures_used"])}',
            f'Libre: {_fmt_money(_money_free(metrics.get("futures_real"), metrics.get("futures_used")))}',
        ])
        if metrics.get('futures_position_margin') is not None:
            lines.append(f'Comprometido: {_fmt_money(metrics.get("futures_position_margin"))}')
        if metrics.get('futures_available_balance') is not None:
            lines.append(f'Disponible: {_fmt_money(metrics.get("futures_available_balance"))}')
        reconciliation = metrics.get('futures_reconciliation') or {}
        if reconciliation:
            observed_display = _reconciliation_observed_count(metrics, reconciliation)
            allowed = _reconciliation_allowed_count(metrics, reconciliation)
            status = _reconciliation_status_label(reconciliation)
            if _futures_reconciliation_has_risk(metrics, reconciliation):
                lines.extend([
                    'Shorts:',
                    f'- Observadas: {observed_display}',
                    f'- Gestionadas: {_to_int(reconciliation.get("managed_count"))}',
                    f'- Permitidas ahora: {allowed}',
                    f'- Sin proteccion: {_to_int(reconciliation.get("unprotected_count"))}',
                    f'- Estado: {status}',
                ])
            else:
                compact_line = f'Shorts: {metrics.get("short_count")}/{metrics.get("max_shorts")}'
                if status == 'ALINEADO':
                    compact_line += ' | Reconciliacion: ALINEADA'
                lines.append(compact_line)
            if _futures_reconciliation_has_risk(metrics, reconciliation) and observed_display and (metrics.get('futures_available_balance') == 0 or metrics.get('futures_position_margin')):
                lines.extend([
                    'Bloqueo:',
                    'Rebalance bloqueado porque hay posiciones Futures abiertas.',
                ])
        if metrics.get('futures_reserved'):
            lines.append(f'Reserva: {_fmt_money(metrics.get("futures_reserved"))}')
        pending_amount = rebalance.get("amount_pending") if rebalance else None
        lines.extend([
            '',
            'Objetivo/Rebalance:',
        ])
        if rebalance:
            rebalance_display_status = _rebalance_display_status(rebalance)
            if rebalance_display_status in {'pending', 'blocked', 'incomplete'}:
                lines.extend(_capital_target_lines(metrics, rebalance, rebalance_display_status))
                lines.extend(_rebalance_pending_lines_v2(rebalance, direction_label, pending_amount, metrics))
            elif rebalance_display_status == 'aligned':
                lines.append('Estado: \u2705 Alineado')
                lines.extend(_capital_target_lines(metrics, rebalance, rebalance_display_status))
                if rebalance.get('reconciled'):
                    lines.extend([''])
                    lines.extend(_rebalance_reconciled_lines(rebalance))
                if rebalance.get('recovered'):
                    lines.extend([''])
                    lines.extend(_rebalance_recovered_lines(rebalance))
                if not rebalance.get('reconciled') and not rebalance.get('recovered'):
                    lines.append('Sin rebalance pendiente.')
            else:
                lines.extend(_capital_target_lines(metrics, rebalance, rebalance_display_status))
                lines.append(f'Estado: {_rebalance_label(rebalance.get("status"))}')
                lines.append(f'Monto pendiente: {_fmt_money(pending_amount)}')
        else:
            lines.extend(_capital_target_lines(metrics, rebalance, 'unknown'))
            lines.extend([
                f'Estado: {_rebalance_label(None)}',
                f'Monto pendiente: {_fmt_money(None)}',
            ])
        if metrics.get('warning'):
            lines.extend(['', 'Info:', metrics.get('warning')])
        lines.extend([''])
        lines.extend(_capital_accounting_lines(metrics, accounting=accounting))
        risk_lines = []
        if max_exposure is not None:
            risk_lines.append(f'Max exposicion: {max_exposure:.2f}%')
        if max_position is not None:
            risk_lines.append(f'Max por operacion: {max_position:.2f}%')
        if risk_lines:
            lines.extend(['', '\u2699\ufe0f Riesgo'])
            lines.extend(risk_lines)
        return '\n'.join(lines)


class PositionsPage(MenuPage):
    page_id = 'positions'

    def render(self):
        spot_positions = _spot_positions()
        futures_positions = _futures_positions_for_display()
        open_pnl = _open_pnl_total(spot_positions, futures_positions)
        lines = ['📂 Posiciones abiertas', '', f'PnL abierto total: {_fmt_pnl(open_pnl)}', '']
        if not spot_positions and not futures_positions:
            lines.append('✅ No existen posiciones abiertas.')
            return '\n'.join(lines)

        lines.append('📈 Spot')
        if spot_positions:
            for pos in spot_positions[:10]:
                lines.append(_spot_position_view(pos))
                lines.append('')
        else:
            lines.append('- Sin posiciones Spot.')
            lines.append('')

        lines.append('📉 Futures')
        if futures_positions:
            for pos in futures_positions[:12]:
                lines.append(_futures_position_view(pos))
                lines.append('')
        else:
            lines.append('- Sin posiciones Futures.')

        return '\n'.join(lines)


class HealthPage(MenuPage):
    page_id = 'health'

    def render(self):
        status, warnings, errors = _health_summary()
        lines = [
            '❤️ Estado del sistema',
            '',
            f'{_status_icon(status)} Healthcheck: {status}',
            '',
            'Warnings:',
        ]
        lines.extend([f'- {w}' for w in warnings[:6]] or ['- none'])
        lines.append('')
        lines.append('Errores:')
        lines.extend([f'- {e}' for e in errors[:6]] or ['- none'])
        lines.extend(['', f'Última verificación: {_mtime_uy(CONFIG.state_file)}', '', '────────────'])
        return '\n'.join(lines)


class DiagnosticsPage(MenuPage):
    page_id = 'diagnostics'

    def render(self):
        snapshot, metrics = _bot_state(), _exposure_metrics()
        gate = snapshot.get('pre_entry_safety_summary') if isinstance(snapshot.get('pre_entry_safety_summary'), dict) else {}
        mode, status, safe = str(gate.get('mode') or 'N/A').upper(), str(gate.get('status') or 'N/A').upper(), gate.get('safe_to_enter')
        reasons = gate.get('blocking_reasons') or []
        reason = str(reasons[0]).replace('BLOCKED_', '').replace('_', ' ').lower() if reasons else 'sin bloqueo'
        reconciliation = metrics.get('futures_reconciliation') or {}
        positions = _state().get('positions') or []
        protected = all(p.get('direction') != 'long' or p.get('oco_order_list_id') for p in positions) and _to_int(reconciliation.get('unprotected_count')) == 0
        health = str((snapshot.get('system') or {}).get('health') or 'UNKNOWN').upper()
        return '\n'.join(['🩺 Diagnostico', '', f'Sistema: {"✅" if health == "OK" else "⚠️"} {health}', f'Pre-entry: {"🟡" if mode == "AUDIT_ONLY" else "❔"} {mode}',
            f'Evaluacion: {"✅ SAFE" if safe is True else "⚠️ " + status if safe is False else "❔ N/A"}',
            f'Entrada real: {"permitida por modo auditoria" if mode == "AUDIT_ONLY" else "permitida" if safe else "bloqueada"}', f'Motivo: {reason}', '',
            f'Posiciones: {"✅ Protegidas" if protected else "⛔ Revisar proteccion"}',
            f'Reconciliacion: {"✅ Alineada" if not _futures_reconciliation_has_risk(metrics, reconciliation) else "🟡 Pendiente"}',
            f'Capacidad: L {metrics["long_count"]}/{metrics["max_longs"]} | S {metrics["short_count"]}/{metrics["max_shorts"]}',
            f'Auditor: {"⚠️ REVISAR" if safe is False or snapshot.get("operational_state") == "BLOCKED_RECONCILIATION" else "N/A"}', '', *_feature_progress_lines(), '',
            f'Actualizado: {_fmt_uy(snapshot.get("last_successful_cycle") or (snapshot.get("system") or {}).get("last_execution"))}'])

    def keyboard(self):
        return [[_button('Detalle tecnico', 'diagnostics_detail')], [_button('◀ Menu', 'home'), _button('🔄 Actualizar', 'r:diagnostics')]]


class DiagnosticsDetailPage(MenuPage):
    page_id = 'diagnostics_detail'

    def render(self):
        snapshot = _bot_state()
        gate = snapshot.get('pre_entry_safety_summary') if isinstance(snapshot.get('pre_entry_safety_summary'), dict) else {}
        freshness = gate.get('freshness') or {}
        return '\n'.join(['🧰 Detalle tecnico', '', f'Gate: {gate.get("status") or "N/A"}', f'Modo: {gate.get("mode") or "N/A"}',
            f'safe_to_enter: {gate.get("safe_to_enter") if "safe_to_enter" in gate else "N/A"}', f'entry_allowed: {True if gate.get("mode") == "AUDIT_ONLY" else gate.get("safe_to_enter")}',
            'Razones: ' + (', '.join(gate.get('blocking_reasons') or []) or 'ninguna'), f'Simbolo/lado: {gate.get("symbol") or "N/A"} {gate.get("side") or ""}'.rstrip(),
            f'Freshness: {freshness.get("exchange") or "N/A"}', f'Observado: {_fmt_uy(gate.get("observed_at"))}',
            f'Operational state: {snapshot.get("operational_state") or "N/A"}', f'Operational reason: {snapshot.get("operational_reason") or "N/A"}'])

    def keyboard(self):
        return [[_button('◀ Diagnostico', 'diagnostics')], [_button('🔄 Actualizar', 'r:diagnostics_detail')]]


class TradesPage(MenuPage):
    page_id = 'trades'

    def render(self):
        trades, _ = _merged_trades()
        closed = [t for t in trades.values() if t.get('status') == 'CLOSED']
        closed.sort(key=lambda t: t.get('exit_time') or '', reverse=True)
        lines = ['📈 Últimos trades', '']
        if not closed:
            lines.append('Sin trades cerrados.')
        for trade in closed[:5]:
            try:
                pnl = float(trade.get('pnl_usdt') or 0)
            except (TypeError, ValueError):
                pnl = 0
            icon = '🟢' if pnl >= 0 else '🔴'
            lines.append(
                f'{icon} {_fmt_uy(trade.get("exit_time"))} | {trade.get("symbol")} {trade.get("side")} | '
                f'{_fmt_pnl(trade.get("pnl_usdt"))} | {_fmt(trade.get("exit_reason"))}'
            )
        lines.extend(['', '────────────'])
        return '\n'.join(lines)


class TradeInspectorPage(MenuPage):
    page_id = 'inspect'

    def render(self):
        return '\n'.join([
            '\U0001F50D Inspeccionar Trade',
            '',
            'Seleccione una opcion.',
            '',
            'Tambien puede usar:',
            '/inspect <trade_id>',
        ])

    def keyboard(self):
        return [
            [_button('Ultimo trade', 'inspect:latest')],
            [_button('Ultimo ganador', 'inspect:winner'), _button('Ultimo perdedor', 'inspect:loser')],
            [_button('Historial', 'inspect:list')],
            [_button('\u25C0 Menu', 'home'), _button('\U0001F504 Actualizar', 'r:inspect')],
        ]


class SnapshotsPage(MenuPage):
    page_id = 'snapshots'

    def render(self):
        snapshots, _ = _read_jsonl(CONFIG.decision_snapshots_file)
        lines = ['📸 Últimos snapshots', '']
        if not snapshots:
            lines.append('Sin snapshots.')
        for snapshot in reversed(snapshots[-3:]):
            candidates = snapshot.get('candidates') or []
            counts = {'accepted': 0, 'rejected': 0, 'skipped': 0}
            for candidate in candidates:
                if isinstance(candidate, dict) and candidate.get('decision') in counts:
                    counts[candidate.get('decision')] += 1
            regime = str(snapshot.get('market_regime') or 'N/A').capitalize()
            icon = '🟥' if regime.lower() == 'bearish' else '🟩' if regime.lower() == 'bullish' else '🟨'
            lines.append(
                f'📸 {_fmt_uy(snapshot.get("timestamp"))}\n'
                f'{icon} {regime} | 🎯 {len(candidates)} | '
                f'✅ {counts["accepted"]} | 🚫 {counts["rejected"]} | ⏭ {counts["skipped"]}'
            )
            lines.extend(['', '─' * 12, ''])
        return '\n'.join(lines)


class TimelinePage(MenuPage):
    page_id = 'timeline'

    def render(self):
        return _timeline_text()

    def keyboard(self):
        return [
            [_button("Operativo", "timeline:OPERATIONAL"), _button("Diagnostico", "timeline:DIAGNOSTIC")],
            [_button("Debug", "timeline:DEBUG")],
            [_button("\u25C0 Menu", "home"), _button("\U0001F504 Actualizar", "r:timeline")],
        ]


class InsightsPage(MenuPage):
    page_id = 'insights'

    def render(self):
        data = _insights_payload()
        stats, _warning = _stats_payload()
        lines = ['💡 Insights', '']
        for warning in data.get('warnings') or []:
            lines.append(str(warning))
            lines.append('')
        summary = [item for item in (data.get('summary') or []) if _insight_has_enough_sample(item)]
        insufficient = _insufficient_insight_lines(stats)
        if not summary:
            lines.append('Todavia no hay conclusiones suficientes.')
        for item in insufficient[:6]:
            lines.append(f'- {item}')
        for item in summary[:8]:
            lines.append(f'- {item.get("texto")}')
        return '\n'.join(lines).rstrip()


class StatsMenuPage(MenuPage):
    page_id = 'stats'

    def render(self):
        stats, warning = _stats_payload()
        general = stats.get('general', {})
        counts = _stats_live_trade_counts(general)
        metrics = _exposure_metrics()
        pnl = _analytics_pnl_summary(_bot_state())
        lines = ['\U0001F4CA Estadisticas', '']
        lines.extend(_stats_warning_lines(warning))
        lines.extend([
            'Operacion:',
            f'Trades: {_fmt_count(counts["total"])}',
            f'Abiertos: {_fmt_count(counts["opened"])}',
            f'Cerrados: {_fmt_count(counts["closed"])}',
            f'Win Rate: {_fmt_stat_pct(general.get("win_rate"))}',
            f'Profit Factor: {_fmt_ratio(general.get("profit_factor"))}',
            f'Expectancy: {_fmt_pnl(general.get("expectancy"))}',
            '',
            'PnL:',
            f'Hoy: {_fmt_pnl(pnl.get("today"))}',
            f'Semana: {_fmt_pnl(_pnl_for_period(stats, "week"))}',
            f'Mes: {_fmt_pnl(_pnl_for_period(stats, "month"))}',
            f'Total: {_fmt_pnl(pnl.get("total"))}',
            '',
            'Capital:',
            f'Real: {_fmt_money(metrics.get("total_real"))}',
            f'Autorizado: {_fmt_money(metrics.get("total_authorized"))}',
            f'Limite: {_fmt_money(metrics.get("total_limit"))}',
            '',
        ])
        lines.extend(_capital_accounting_lines(metrics, compact=True))
        lines.extend([
            '',
            *_current_version_lines(stats),
            '',
            'Seleccione una vista.',
        ])
        return '\n'.join(lines)

    def keyboard(self):
        return [
            [_button('\U0001F4C8 General', 'stats_general'), _button('\U0001FA99 Simbolos', 'stats_symbols')],
            [_button('\U0001F535 Long/Short', 'stats_directions'), _button('\U0001F4C8 Regimen', 'stats_regimes')],
            [_button('\u23F0 Temporal', 'stats_time'), _button('\U0001F6AA Salidas', 'stats_exits')],
            [_button('Historial', 'stats_history'), _button('Versiones', 'stats_versions:1')],
            [_button('Diagnostico version', 'version_diag:1')],
            [_button('Diagnostico SHORT', 'short_diag:1')],
            [_button('\u25C0 Menu', 'home'), _button('\U0001F504 Actualizar', 'r:stats')],
        ]


class StatsGeneralPage(MenuPage):
    page_id = 'stats_general'

    def render(self):
        stats, warning = _stats_payload()
        general = stats.get('general', {})
        counts = _stats_live_trade_counts(general)
        metrics = _exposure_metrics()
        pnl = _analytics_pnl_summary(_bot_state())
        best = general.get('best_trade') or {}
        worst = general.get('worst_trade') or {}
        lines = ['\U0001F4C8 Resumen General', '']
        lines.extend(_stats_warning_lines(warning))
        lines.extend([
            'Operacion:',
            f'Trades totales: {_fmt_count(counts["total"])}',
            f'Abiertos: {_fmt_count(counts["opened"])}',
            f'Cerrados: {_fmt_count(counts["closed"])}',
            f'Win: {_fmt_count(general.get("win"))}',
            f'Loss: {_fmt_count(general.get("loss"))}',
            f'Breakeven: {_fmt_count(general.get("breakeven"))}',
            f'Win Rate: {_fmt_stat_pct(general.get("win_rate"))}',
            f'Profit Factor: {_fmt_ratio(general.get("profit_factor"))}',
            f'Expectancy: {_fmt_pnl(general.get("expectancy"))}',
            '',
            'PnL:',
            f'Total: {_fmt_pnl(pnl.get("total"))}',
            f'Hoy: {_fmt_pnl(pnl.get("today"))}',
            f'PnL semana: {_fmt_pnl(_pnl_for_period(stats, "week"))}',
            f'PnL mes: {_fmt_pnl(_pnl_for_period(stats, "month"))}',
            '',
            'Capital:',
            f'Real: {_fmt_money(metrics.get("total_real"))}',
            f'Autorizado: {_fmt_money(metrics.get("total_authorized"))}',
            f'Limite: {_fmt_money(metrics.get("total_limit"))}',
            '',
            'Detalle:',
            f'Duracion promedio: {_fmt_number(general.get("duration_average_minutes"), 1)}m',
            '',
            f'Mejor: {_fmt(best.get("symbol"))} {_fmt_pnl(best.get("pnl_usdt"))} ({_fmt_stat_pct(best.get("pnl_pct"))})',
            f'Peor: {_fmt(worst.get("symbol"))} {_fmt_pnl(worst.get("pnl_usdt"))} ({_fmt_stat_pct(worst.get("pnl_pct"))})',
            f'Drawdown: {_fmt_pnl(general.get("max_drawdown_usdt"))}',
        ])
        lines.extend([''])
        lines.extend(_capital_accounting_lines(metrics, compact=True))
        return '\n'.join(lines)

    def keyboard(self):
        return [[_button('\u25C0 Estadisticas', 'stats')], [_button('\U0001F504 Actualizar', f'r:{self.page_id}')]]


def _render_stats_symbols_page(page_number=1, page_size=7):
    stats, warning = _stats_payload()
    ranking = sorted(stats.get('symbol_ranking') or [], key=lambda item: (-_to_int(item.get('trades')), -(_to_float(item.get('pnl_total')) or 0), str(item.get('symbol') or '')))
    total_pages = max(1, (len(ranking) + page_size - 1) // page_size)
    page_number = min(max(1, _to_int(page_number, 1)), total_pages)
    start = (page_number - 1) * page_size
    lines = [f'🪙 Por simbolo ({page_number}/{total_pages})', '']
    lines.extend(_stats_warning_lines(warning))
    if not ranking:
        lines.append('Sin estadisticas por simbolo.')
    for item in ranking[start:start + page_size]:
        symbol = str(item.get('symbol') or 'UNKNOWN')[:24]
        lines.extend([f'{symbol} — {_fmt_count(item.get("trades"))} trades',
                      f'WR {_fmt_stat_pct(item.get("win_rate"))} | PnL {_fmt_pnl(item.get("pnl_total"))} | PF {_fmt_ratio(item.get("profit_factor"))}', ''])
    nav = []
    if page_number > 1:
        nav.append(_button('Anterior', f'stats_symbols:{page_number - 1}'))
    if page_number < total_pages:
        nav.append(_button('Siguiente', f'stats_symbols:{page_number + 1}'))
    keyboard = [nav] if nav else []
    keyboard.extend([[_button('◀ Estadisticas', 'stats')], [_button('🔄 Actualizar', f'stats_symbols:{page_number}')]])
    return {'page_id': 'stats_symbols', 'text': '\n'.join(lines).rstrip(), 'reply_markup': {'inline_keyboard': keyboard}}


class StatsSymbolsPage(MenuPage):
    page_id = 'stats_symbols'

    def render(self):
        return _render_stats_symbols_page(1)['text']

    def keyboard(self):
        return _render_stats_symbols_page(1)['reply_markup']['inline_keyboard']


class StatsDirectionsPage(MenuPage):
    page_id = 'stats_directions'

    def render(self):
        stats, warning = _stats_payload()
        data = stats.get('by_direction') or {}
        lines = ['\U0001F535 LONG vs SHORT', '']
        lines.extend(_stats_warning_lines(warning))
        for key in ('LONG', 'SHORT'):
            lines.append(_bucket_line(key, data.get(key, {}), include_duration=True))
        return '\n'.join(lines)

    def keyboard(self):
        return [[_button('\u25C0 Estadisticas', 'stats')], [_button('\U0001F504 Actualizar', f'r:{self.page_id}')]]


class StatsRegimesPage(MenuPage):
    page_id = 'stats_regimes'

    def render(self):
        stats, warning = _stats_payload()
        data = stats.get('by_regime') or {}
        def buckets(*names):
            return [value for key, value in data.items() if _presentation_regime(key) in names]
        groups = [('Bull', buckets('bull', 'bullish')), ('Bear', buckets('bear', 'bearish')),
                  ('Neutral', buckets('neutral')), ('Unknown', [value for key, value in data.items() if _presentation_regime(key) not in {'bull', 'bullish', 'bear', 'bearish', 'neutral'}])]
        lines = ['📈 Por regimen', '']
        lines.extend(_stats_warning_lines(warning))
        for label, items in groups:
            bucket = _merge_visual_buckets(*items)
            lines.append(f'{label}: Trades {_fmt_count(bucket.get("trades"))} | WR {_fmt_stat_pct(bucket.get("win_rate"))} | PnL {_fmt_pnl(bucket.get("pnl_total"))} | PF {_fmt_ratio(bucket.get("profit_factor"))}')
        return '\n'.join(lines)

    def keyboard(self):
        return [[_button('◀ Estadisticas', 'stats')], [_button('🔄 Actualizar', f'r:{self.page_id}')]]


class StatsTimePage(MenuPage):
    page_id = 'stats_time'

    def render(self):
        stats, warning = _stats_payload()
        time_stats = stats.get('time') or {}
        lines = ['\u23F0 Temporal', '']
        lines.extend(_stats_warning_lines(warning))
        sections = [('hour', 'Hora'), ('day', 'Dia'), ('week', 'Semana'), ('month', 'Mes')]
        for key, label in sections:
            lines.append(label)
            rows = time_stats.get(key) or {}
            if not rows:
                lines.append('- sin datos')
            for period, bucket in sorted(rows.items(), reverse=True)[:12]:
                lines.append(f'{period}: {_fmt_pnl(bucket.get("pnl_total"))} | T {_fmt_count(bucket.get("closed"))} | WR {_fmt_stat_pct(bucket.get("win_rate"))}')
            lines.append('')
        return '\n'.join(lines).rstrip()

    def keyboard(self):
        return [[_button('\u25C0 Estadisticas', 'stats')], [_button('\U0001F504 Actualizar', f'r:{self.page_id}')]]


class StatsExitsPage(MenuPage):
    page_id = 'stats_exits'

    def render(self):
        stats, warning = _stats_payload()
        data = stats.get('by_exit_reason') or {}
        total = sum((bucket or {}).get('closed', 0) for bucket in data.values()) or 0
        labels = [('TP', 'TP'), ('SL', 'SL'), ('TRAILING', 'Trailing'), ('PARTIAL', 'Partial'), ('RECOVERY', 'Recovery'), ('EMERGENCY', 'Emergency'), ('MANUAL', 'Manual'), ('STALE', 'Stale')]
        lines = ['\U0001F6AA Motivos de salida', '']
        lines.extend(_stats_warning_lines(warning))
        for key, label in labels:
            count = (data.get(key) or {}).get('closed', 0)
            pct = (count / total * 100) if total else 0
            lines.append(f'{label}: {_fmt_count(count)} | {_fmt_stat_pct(pct)}')
        return '\n'.join(lines)

    def keyboard(self):
        return [[_button('\u25C0 Estadisticas', 'stats')], [_button('\U0001F504 Actualizar', f'r:{self.page_id}')]]


class StatsHistoryPage(MenuPage):
    page_id = 'stats_history'

    def render(self):
        stats, warning = _stats_payload()
        hist = stats.get('history') or {}
        lines = ['\U0001F4F7 Historial', '']
        lines.extend(_stats_warning_lines(warning))
        lines.extend([
            f'Trades registrados: {_fmt_count(hist.get("trades_registered"))}',
            f'Snapshots registrados: {_fmt_count(hist.get("snapshots_registered"))}',
            f'Decisiones registradas: {_fmt_count(hist.get("decisions_registered"))}',
            '',
            f'Primer registro: {_fmt_uy(hist.get("first_record"))}',
            f'Ultimo registro: {_fmt_uy(hist.get("last_record"))}',
        ])
        return '\n'.join(lines)

    def keyboard(self):
        return [[_button('\u25C0 Estadisticas', 'stats')], [_button('\U0001F504 Actualizar', f'r:{self.page_id}')]]


class SystemPage(MenuPage):
    page_id = 'system'

    def render(self):
        snapshot = _bot_state()
        system = snapshot.get('system') if isinstance(snapshot.get('system'), dict) else {}
        gate = snapshot.get('pre_entry_safety_summary') if isinstance(snapshot.get('pre_entry_safety_summary'), dict) else {}
        return '\n'.join(['⚙ Sistema', '', f'{_status_icon(_bot_status())} Bot: {_bot_status()}',
            f'{_status_icon(_guardian_status())} Guardian: {_guardian_status()}',
            f'Ciclo: {system.get("health") or "N/A"}', f'Ultimo ciclo: {_fmt_uy(system.get("last_execution") or snapshot.get("last_successful_cycle"))}',
            f'Operational state: {snapshot.get("operational_state") or "N/A"}', f'Gate mode: {gate.get("mode") or "N/A"}', *_safety_pause_lines(snapshot),
            *_feature_progress_lines(), *_version_metadata_lines()])


MENU_PAGES = {
    'home': HomePage(),
    'capital': CapitalPage(),
    'positions': PositionsPage(),
    'health': HealthPage(),
    'diagnostics': DiagnosticsPage(),
    'diagnostics_detail': DiagnosticsDetailPage(),
    'trades': TradesPage(),
    'inspect': TradeInspectorPage(),
    'snapshots': SnapshotsPage(),
    'timeline': TimelinePage(),
    'insights': InsightsPage(),
    'stats': StatsMenuPage(),
    'stats_general': StatsGeneralPage(),
    'stats_symbols': StatsSymbolsPage(),
    'stats_directions': StatsDirectionsPage(),
    'stats_regimes': StatsRegimesPage(),
    'stats_time': StatsTimePage(),
    'stats_exits': StatsExitsPage(),
    'stats_history': StatsHistoryPage(),
    'system': SystemPage(),
}


COMMAND_ALIASES = {
    '/menu': 'home',
    '/status': 'home',
    '/capital': 'capital',
    '/positions': 'positions',
    '/health': 'health',
    '/diagnostics': 'diagnostics',
    '/lasttrades': 'trades',
    '/inspect': 'inspect',
    '/snapshots': 'snapshots',
    '/timeline': 'timeline',
    '/insights': 'insights',
    '/stats': 'stats',
    '/estadisticas': 'stats',
}


def command_help():
    return '\n'.join([
        '🤖 BinanceBot',
        '',
        'Utilice:',
        '',
        '/menu',
        '',
        'para abrir el panel interactivo.',
        '',
        'También disponibles:',
        '',
        '/status',
        '/health',
        '/diagnostics',
        '/capital',
        '/positions',
        '/lasttrades',
        '/inspect',
        '/snapshots',
        '/timeline',
        '/insights',
        '/stats',
        '/futures_recovery_preview',
        '/futures_recovery_close SYMBOL CONFIRM',
        '',
        'Los comandos de recovery requieren confirmacion explicita.',
    ])


def _render_page(page_id):
    page = MENU_PAGES.get(page_id) or MENU_PAGES['home']
    return {
        'page_id': page.page_id,
        'text': page.render(),
        'reply_markup': {'inline_keyboard': page.keyboard()},
    }


def _dispatch_text(text):
    parts = (text or '').strip().split()
    command = parts[0].lower() if parts else ''
    if command == '/help':
        return {'text': command_help()}
    if command == '/timeline':
        return {
            'page_id': 'timeline',
            'text': _timeline_text(parts[1] if len(parts) > 1 else None),
            'reply_markup': {'inline_keyboard': MENU_PAGES['timeline'].keyboard()},
        }
    if command == '/inspect' and len(parts) > 1:
        return {
            'page_id': 'inspect',
            'text': _trade_inspector_text(trade_id=parts[1]),
            'reply_markup': {'inline_keyboard': MENU_PAGES['inspect'].keyboard()},
        }
    if command == '/futures_recovery_preview':
        return {'text': futures_recovery.format_preview_text(futures_recovery.preview_recovery())}
    if command == '/futures_recovery_close':
        symbol = parts[1].upper() if len(parts) > 1 else ''
        confirm = parts[2] if len(parts) > 2 else None
        return {'text': futures_recovery.format_close_result(futures_recovery.close_position(symbol, confirm=confirm))}
    page_id = COMMAND_ALIASES.get(command)
    if page_id:
        return _render_page(page_id)
    if command:
        return {'text': 'Use /menu para abrir el panel interactivo o /help para ayuda.'}
    return None


def _dispatch_callback(data):
    data = (data or '').strip()
    if data.startswith('r:'):
        data = data.split(':', 1)[1] or 'home'
    if data == 'refresh':
        data = 'home'
    if data.startswith('stats_symbols:'):
        try:
            page_number = int(data.split(':', 1)[1])
        except (TypeError, ValueError):
            page_number = 1
        return _render_stats_symbols_page(page_number)
    if data.startswith("timeline:"):

        timeline_filter = data.split(":", 1)[1] or "OPERATIONAL"
        return {
            "page_id": "timeline",
            "text": _timeline_text(timeline_filter),
            "reply_markup": {"inline_keyboard": MENU_PAGES["timeline"].keyboard()},
        }
    if data.startswith('inspect:'):
        mode = data.split(':', 1)[1] or 'latest'
        return {
            'page_id': 'inspect',
            'text': _trade_inspector_text(mode=mode),
            'reply_markup': {'inline_keyboard': MENU_PAGES['inspect'].keyboard()},
        }
    if data.startswith('stats_versions:'):
        try:
            page_number = int(data.split(':', 1)[1])
        except (TypeError, ValueError):
            page_number = 1
        return _render_versions_page(page_number)
    if data.startswith('version_diag:'):
        try:
            page_number = int(data.split(':', 1)[1])
        except (TypeError, ValueError):
            page_number = 1
        return _render_version_diagnostic_page(page_number)
    if data.startswith('short_diag:'):
        try:
            page_number = int(data.split(':', 1)[1])
        except (TypeError, ValueError):
            page_number = 1
        return _render_short_diagnostic_page(page_number)
    return _render_page(data if data in MENU_PAGES else 'home')


def _telegram_request(token, method, params=None, timeout=20):
    try:
        from notification_guard import external_notifications_disabled, log_suppressed
        if external_notifications_disabled():
            log_suppressed(f'telegram_commands.{method}')
            return {'ok': False, 'suppressed': True}
    except Exception:
        pass
    data = urllib.parse.urlencode(params or {}).encode('utf-8')
    req = urllib.request.Request(
        f'https://api.telegram.org/bot{token}/{method}',
        data=data,
        method='POST',
        headers={'Content-Type': 'application/x-www-form-urlencoded'},
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:
        body = response.read().decode('utf-8')
    return json.loads(body) if body else {}


def _split_text(text, limit=3900):
    text = text or ''
    if len(text) <= limit:
        return [text]
    chunks = []
    current = ''
    for line in text.splitlines():
        candidate = f'{current}\n{line}' if current else line
        if len(candidate) <= limit:
            current = candidate
            continue
        if current:
            chunks.append(current)
        while len(line) > limit:
            chunks.append(line[:limit])
            line = line[limit:]
        current = line
    if current:
        chunks.append(current)
    return chunks or ['']


def _send_message(token, chat_id, response):
    if not response:
        return
    try:
        chunks = _split_text(response.get('text', ''))
        for index, chunk in enumerate(chunks):
            params = {
                'chat_id': chat_id,
                'text': chunk,
                'disable_web_page_preview': 'true',
            }
            if index == len(chunks) - 1 and response.get('reply_markup'):
                params['reply_markup'] = json.dumps(response['reply_markup'], separators=(',', ':'))
            _telegram_request(token, 'sendMessage', params, timeout=8)
    except Exception as exc:
        print(f'Telegram sendMessage failed: {exc}', file=sys.stderr)


def _edit_message(token, chat_id, message_id, response):
    if not response:
        return
    try:
        chunks = _split_text(response.get('text', ''))
        params = {
            'chat_id': chat_id,
            'message_id': message_id,
            'text': chunks[0],
            'disable_web_page_preview': 'true',
        }
        if len(chunks) == 1 and response.get('reply_markup'):
            params['reply_markup'] = json.dumps(response['reply_markup'], separators=(',', ':'))
        _telegram_request(token, 'editMessageText', params, timeout=8)
        for index, chunk in enumerate(chunks[1:], start=1):
            params = {
                'chat_id': chat_id,
                'text': chunk,
                'disable_web_page_preview': 'true',
            }
            if index == len(chunks) - 1 and response.get('reply_markup'):
                params['reply_markup'] = json.dumps(response['reply_markup'], separators=(',', ':'))
            _telegram_request(token, 'sendMessage', params, timeout=8)
    except Exception as exc:
        message = str(exc)
        if 'message is not modified' not in message.lower():
            print(f'Telegram editMessageText failed: {exc}', file=sys.stderr)


def _answer_callback_query(token, callback_query_id):
    if not callback_query_id:
        return
    try:
        _telegram_request(token, 'answerCallbackQuery', {'callback_query_id': callback_query_id}, timeout=5)
    except Exception as exc:
        print(f'Telegram answerCallbackQuery failed: {exc}', file=sys.stderr)


def _process_updates(token, allowed_chat_id, once=False):
    offset = _load_offset()
    params = {
        'timeout': 0 if once else 25,
        'limit': 20,
        'allowed_updates': json.dumps(['message', 'edited_message', 'callback_query']),
    }
    if offset:
        params['offset'] = offset
    try:
        payload = _telegram_request(token, 'getUpdates', params, timeout=35)
    except Exception as exc:
        print(f'Telegram getUpdates failed: {exc}', file=sys.stderr)
        return

    if not payload.get('ok'):
        print('Telegram getUpdates returned not ok', file=sys.stderr)
        return

    max_update_id = offset - 1 if offset else 0
    for update in payload.get('result', []):
        update_id = int(update.get('update_id', 0))
        max_update_id = max(max_update_id, update_id)

        callback = update.get('callback_query')
        if callback:
            message = callback.get('message') or {}
            chat = message.get('chat') or {}
            chat_id = str(chat.get('id', ''))
            if chat_id != str(allowed_chat_id):
                continue
            _answer_callback_query(token, callback.get('id'))
            response = _dispatch_callback(callback.get('data'))
            _edit_message(token, chat_id, message.get('message_id'), response)
            _save_offset(update_id + 1)
            continue

        message = update.get('message') or update.get('edited_message') or {}
        chat = message.get('chat') or {}
        chat_id = str(chat.get('id', ''))
        if chat_id != str(allowed_chat_id):
            _save_offset(update_id + 1)
            continue
        response = _dispatch_text(message.get('text') or '')
        _send_message(token, chat_id, response)
        _save_offset(update_id + 1)

    if max_update_id >= 0:
        _save_offset(max_update_id + 1)


def run(once=False):
    if once:
        _env_diagnostic()
        _max_longs_diagnostic()
    token, chat_id = _env()
    if not token or not chat_id:
        print('Telegram commands inactive: TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID missing')
        return 0
    while True:
        _process_updates(token, chat_id, once=once)
        if once:
            break
    return 0


def main():
    parser = argparse.ArgumentParser(description='Read-only Telegram dashboard for BinanceBot.')
    parser.add_argument('--once', action='store_true', help='Poll once and exit.')
    args = parser.parse_args()
    return run(once=args.once)


if __name__ == '__main__':
    raise SystemExit(main())
