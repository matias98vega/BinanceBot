#!/usr/bin/env python3
"""
SL Guardian — corre cada 2 min via cron.
Solo verifica si alguna posición activa tocó su SL y cierra con MARKET.
Ultra liviano: no hace análisis, no abre posiciones.
"""
import sys, os, time, json
sys.path.insert(0, os.path.dirname(__file__))
import utils, config, decision_timeline, binance_client, futures_close, futures_stops, risk_bookkeeping
from quantity_integrity import format_decimal_quantity
from spot_recovery_lock import is_spot_long_recovery_pending
from analytics import AnalyticsLogger
import trade_pnl

ANALYTICS = AnalyticsLogger()
BINANCE = binance_client.get_default_client()

def main():
    lock = utils.acquire_lock()
    if not lock:
        # Si el bot principal está corriendo, esperar un poco y reintentar
        time.sleep(5)
        lock = utils.acquire_lock()
        if not lock:
            print('HEARTBEAT_OK')
            sys.exit(0)

    try:
        _run()
    finally:
        utils.release_lock(lock)


def _run():
    state = utils.load_state()
    positions = state.get('positions', [])
    decision_timeline.record_guardian_event(
        'guardian_check',
        message='Guardian check started',
        details={'positions': len(positions)},
    )

    if not positions:
        decision_timeline.record_guardian_event('guardian_skip', message='Guardian skipped: no open positions')
        print('HEARTBEAT_OK')
        return

    triggered = []
    native_stop_ids = set()  # positions the exchange stop closed, not the Guardian
    state_dirty = False  # unconfirmed close ids to persist (audit F-28)
    critical_alerts = []   # alertas que sí se notifican al usuario

    for pos in positions:
        direction = pos['direction']
        sym       = pos['symbol']
        sl        = pos['sl']
        entry     = pos['entry_price']
        qty       = pos['quantity']

        try:
            if direction == 'long':
                if is_spot_long_recovery_pending(pos):
                    msg = f'🚨 GUARDIAN LONG {sym}: recovery pendiente; SELL diferido hasta reconciliar orden'
                    print(msg)
                    critical_alerts.append(msg)
                    decision_timeline.record_guardian_event(
                        'guardian_recovery_deferred', sym, 'LONG', msg,
                        level='CRITICAL', related_trade_id=pos.get('id'),
                        details={'recovery_status': (pos.get('partial_spot_recovery') or {}).get('status')},
                    )
                    continue
                # Long spot: el OCO se encarga, pero si por algún motivo no hay OCO → chequear
                oco_id = pos.get('oco_order_list_id', '')
                if oco_id:
                    continue  # OCO activo, Binance lo maneja solo

                price = BINANCE.get_spot_price(sym)
                if price > sl:
                    _rearm(_alert_key('guardian_sl', pos))  # episode over: next breach alerts again
                if price <= sl:
                    partial_info = ''
                    if pos.get('partial_taken'):
                        ppnl = pos.get('partial_pnl')
                        ppnl_str = f'+${ppnl:.4f}' if ppnl is not None else 'registrado'
                        partial_info = f' (parcial TP ya cobrado: {ppnl_str} — esta mitad sale en breakeven ✅)'
                    msg = f'🛡️ GUARDIAN SL LONG {sym}: precio {price:.4f} <= SL {sl:.4f} → cerrando{partial_info}'
                    print(msg)
                    critical_alerts.append(msg)
                    # One alert per position episode, not one per minute (audit F-21).
                    alert_key = _alert_key('guardian_sl', pos)
                    utils.send_alert(msg, event_key=alert_key)
                    close_status, closed_qty = _close_spot_market(sym, qty, price, event_key=alert_key + ':failed')
                    if close_status in {'closed', 'already_closed'}:
                        _rearm(alert_key)
                        decision_timeline.record_guardian_event(
                            'guardian_close',
                            sym,
                            'LONG',
                            f'Guardian LONG close {close_status} for {sym}',
                            level='WARNING',
                            details={'price': price, 'sl': sl, 'closed_qty': closed_qty},
                            related_trade_id=pos.get('id'),
                        )
                        pnl = trade_pnl.long_net_pnl(pos, price, closed_qty) if close_status == 'closed' else 0.0
                        triggered.append((pos.get('id'), sym, 'long', price, pnl))
                    else:
                        decision_timeline.record_guardian_event(
                            'guardian_close_failed',
                            sym,
                            'LONG',
                            f'Guardian LONG close skipped for {sym}: {close_status}',
                            level='CRITICAL' if close_status in ('failed', 'balance_unknown', 'locked') else 'WARNING',
                            details={'price': price, 'sl': sl, 'status': close_status},
                            related_trade_id=pos.get('id'),
                        )
                        if close_status in ('failed', 'balance_unknown', 'locked'):
                            utils.send_alert(
                                f'\U0001f6a8 GUARDIAN: no se pudo cerrar LONG {sym} bajo SL '
                                f'({close_status}). La posición sigue abierta; se reintenta '
                                f'en el próximo ciclo del Guardian.',
                                event_key=alert_key + ':failed',
                            )

            elif direction == 'short':
                price = BINANCE.get_fut_price(sym)
                dist_pct = (sl - price) / price * 100
                if price < sl:
                    _rearm(_alert_key('guardian_sl', pos))  # episode over: next breach alerts again

                if price >= sl:
                    # Si hay SL nativo registrado, es posible que ya se ejecutó en el exchange.
                    # El bot.py / manage_short lo detecta por positionAmt==0.
                    # Guardian como fallback: solo actuar si no hay SL nativo O si la posición sigue abierta.
                    sl_order_id = pos.get('sl_order_id', '')
                    pos_still_open = True
                    real_amount = futures_close.short_amount(BINANCE, sym)
                    if sl_order_id and real_amount is not None:
                        pos_still_open = real_amount > 0
                    elif sl_order_id and futures_close.stop_order_fill(BINANCE, sym, sl_order_id):
                        # Size unreadable (for example an empty positionRisk) but the
                        # native stop is FILLED: clean up instead of resending a close.
                        pos_still_open = False

                    if pos_still_open:
                        partial_info = ''
                        if pos.get('partial_taken'):
                            ppnl = pos.get('partial_pnl')
                            ppnl_str = f'+${ppnl:.4f}' if ppnl is not None else 'registrado'
                            partial_info = f' (parcial TP ya cobrado: {ppnl_str} \u2014 esta mitad sale en breakeven \u2705)'
                        msg = f'\U0001f6e1\ufe0f GUARDIAN SL SHORT {sym}: precio {price:.4f} >= SL {sl:.4f} \u2192 cerrando{partial_info}'
                        print(msg)
                        critical_alerts.append(msg)
                        alert_key = _alert_key('guardian_sl', pos)
                        utils.send_alert(msg, event_key=alert_key)
                        # Close what is really open when smaller than local (F-22).
                        close_qty = qty
                        if real_amount is not None and 0 < real_amount < float(qty) * (1 - 1e-9):
                            close_qty = real_amount
                        close_status, pnl = _close_fut_market(sym, close_qty, entry, price,
                                                              event_key=alert_key + ':failed', pos=pos)
                        if close_status != 'closed':
                            # The close was not confirmed: keep the position managed and
                            # keep its exchange TP/SL. The next Guardian run re-checks it.
                            fail_msg = f'\U0001f6a8 GUARDIAN SHORT {sym}: cierre no confirmado; posici\u00f3n y protecciones conservadas'
                            print(fail_msg)
                            critical_alerts.append(fail_msg)
                            decision_timeline.record_guardian_event(
                                'guardian_close_failed',
                                sym,
                                'SHORT',
                                f'Guardian SHORT close failed for {sym}: {close_status}',
                                level='CRITICAL',
                                details={'price': price, 'sl': sl, 'quantity': close_qty,
                                         'local_quantity': qty, 'status': close_status},
                                related_trade_id=pos.get('id'),
                            )
                            if pos.get(futures_close.UNCONFIRMED_CLOSES_KEY):
                                state_dirty = True  # keep the order id for F-28
                            continue
                        _rearm(alert_key)
                        decision_timeline.record_guardian_event(
                            'guardian_close',
                            sym,
                            'SHORT',
                            f'Guardian SHORT close executed for {sym}',
                            level='WARNING',
                            details={'price': price, 'sl': sl, 'quantity': close_qty},
                            related_trade_id=pos.get('id'),
                        )
                        # Cancelar TP y SL nativo si existen
                        tp_id = pos.get('tp_order_id', '')
                        if tp_id:
                            try:
                                BINANCE.fut_signed('DELETE', '/fapi/v1/order', {
                                    'symbol': sym, 'orderId': int(tp_id)
                                })
                            except Exception:
                                pass
                        if sl_order_id:
                            try:
                                futures_stops.cancel(BINANCE, sym, sl_order_id)
                            except Exception:
                                pass
                        futures_stops.sweep(BINANCE, sym)
                        triggered.append((pos.get('id'), sym, 'short', price, pnl))
                    else:
                        # SL nativo ya cerró la posición — solo limpiar state
                        msg = f'🛡️ SL nativo ejecutado {sym} → limpiando state'
                        print(msg)
                        critical_alerts.append(msg)
                        utils.send_alert(msg)
                        # Earlier unconfirmed closes keep their own fills (audit F-28).
                        earlier_pnl, settled = _book_earlier_closes(sym, pos, 0.0)
                        earlier_qty = float((settled or {}).get('earlier_executed_qty') or 0.0)
                        # Book the native stop's real fill when available (audit F-15).
                        fill = futures_close.stop_order_fill(BINANCE, sym, sl_order_id)
                        if fill:
                            price, filled_qty = fill
                            pnl = futures_close.short_pnl(entry, price, filled_qty)
                        else:
                            remaining = max(float(qty or 0) - earlier_qty, 0.0)
                            pnl = trade_pnl.short_net_pnl(entry, price, remaining)
                        pnl += earlier_pnl
                        decision_timeline.record_guardian_event(
                            'guardian_state_cleanup',
                            sym,
                            'SHORT',
                            f'Guardian cleanup for native SL {sym}',
                            level='WARNING',
                            details={'price': price, 'sl': sl, 'fill_source': 'order' if fill else 'mark_price'},
                            related_trade_id=pos.get('id'),
                        )
                        # Cancelar TP
                        tp_id = pos.get('tp_order_id', '')
                        if tp_id:
                            try:
                                BINANCE.fut_signed('DELETE', '/fapi/v1/order', {
                                    'symbol': sym, 'orderId': int(tp_id)
                                })
                            except Exception:
                                pass
                        native_stop_ids.add(pos.get('id'))
                        triggered.append((pos.get('id'), sym, 'short', price, pnl))
                elif dist_pct < 0.5:
                    # Muy cerca del SL — alerta de atención (con contexto de partial)
                    partial_info = ', ya cobró parcial TP (riesgo reducido 50%)' if pos.get('partial_taken') else ''
                    msg = f'⚠️ {sym} a {dist_pct:.2f}% del SL${sl:.4f}{partial_info}'
                    print(msg)
                    critical_alerts.append(msg)
                # else: monitoreo silencioso, no imprimir nada

        except Exception as e:
            decision_timeline.record_guardian_event(
                'guardian_error',
                sym,
                str(direction).upper() if direction else None,
                f'Guardian error for {sym}: {e}',
                level='ERROR',
                related_trade_id=pos.get('id'),
            )
            print(f'  ⚠️ Error al chequear {sym}: {e}')

    # Actualizar state si hubo cierres
    if triggered:
        positions_new = []
        triggered_ids = {t[0] for t in triggered if t[0]}
        triggered_syms = {t[1] for t in triggered}
        positions_by_id = {p.get('id'): p for p in positions}

        for pos in positions:
            if pos.get('id') not in triggered_ids and pos['symbol'] not in triggered_syms:
                positions_new.append(pos)

        for trade_id, sym, direction, price, pnl in triggered:
            original_pos = positions_by_id.get(trade_id, {})
            state['trade_count']    = state.get('trade_count', 0) + 1
            state['total_pnl_usdt'] = round(state.get('total_pnl_usdt', 0) + pnl, 4)
            state['daily_pnl_usdt'] = round(state.get('daily_pnl_usdt', 0) + pnl, 4)
            # Same SL rules as the cycle (audit F-14): a breakeven half after a
            # partial TP is not a consecutive SL; post-SL skip, SL history and
            # the persistent 3-SL blacklist apply here too.
            risk_bookkeeping.record_stop_loss(
                state, sym, had_partial=bool(original_pos.get('partial_taken')), out_fn=print)
            try:
                ANALYTICS.log_trade_close(
                    trade_id=trade_id,
                    symbol=sym,
                    side=direction.upper(),
                    entry_time=original_pos.get('entry_time'),
                    entry_price=original_pos.get('entry_price'),
                    exit_price=price,
                    # 'SL' as in the cycle when Binance executed the native stop.
                    exit_reason='SL' if trade_id in native_stop_ids else 'GUARDIAN_SL',
                    pnl_usdt=pnl,
                )
            except Exception:
                pass

        state['positions'] = positions_new
        # The cycle resets daily counters; a stale day must not trip today's limit.
        if state.get('pnl_date') == time.strftime('%Y-%m-%d', time.gmtime()):
            risk_bookkeeping.apply_daily_loss_limit(state, state.get('daily_start_capital'), print)
        utils.save_state(state)
    else:
        if state_dirty:
            utils.save_state(state)
        # Sin SL tocados — solo alertar si hay critical_alerts (SL muy cerca)
        if not critical_alerts:
            print('HEARTBEAT_OK')
        # Si hay critical_alerts, ya se imprimieron arriba y el agente los entrega


def _alert_key(kind, pos):
    return f'{kind}:{pos.get("id") or pos.get("symbol")}'


def _rearm(alert_key):
    for key in (alert_key, alert_key + ':failed', alert_key + ':failed:unconfirmed'):
        utils.rearm_telegram_alert_event(key)


def _asset_from_symbol(symbol):
    return str(symbol).replace('USDT', '')


def _sellable_spot_qty(symbol, qty, price_now):
    try:
        filters = BINANCE.get_spot_filters(symbol)
        step = filters.get('step_size', 0.001)
        min_qty = filters.get('min_qty', 0.001)
        min_notional = filters.get('min_notional', 5.0)
        free_balance = BINANCE.get_asset_spot(_asset_from_symbol(symbol))
        qty_sell = utils.round_step(min(float(qty or 0), free_balance), step)
        if qty_sell < min_qty or qty_sell * float(price_now or 0) < min_notional:
            return 0.0, free_balance
        return qty_sell, free_balance
    except Exception:
        # Unknown is not zero: a failed read must never look like "already
        # closed", which would drop a live position (audit F-07).
        return 0.0, None


def _locked_spot_qty(symbol):
    """Locked base balance, or None when it cannot be read."""
    try:
        asset = _asset_from_symbol(symbol)
        for row in BINANCE.get_spot_account().get('balances', []):
            if row.get('asset') == asset:
                return float(row.get('locked') or 0)
        return 0.0
    except Exception:
        return None


def _lock_is_dust(symbol, locked, price):
    """True when the locked amount could not back any order (below minQty/minNotional)."""
    try:
        filters = BINANCE.get_spot_filters(symbol)
        min_qty = float(filters.get('min_qty', 0.001))
        min_notional = float(filters.get('min_notional', 5.0))
    except Exception:
        return False
    if locked < min_qty:
        return True
    try:
        return float(price) > 0 and locked * float(price) < min_notional
    except (TypeError, ValueError):
        return False


def _no_free_balance_status(symbol, details, price=None):
    """'already_closed' only when nothing meaningful is locked either (audit F-29).

    Coins locked by an order the state no longer tracks (for example an OCO
    whose create response and lookups were lost) are not a closed position.
    Dust below the exchange minimums cannot back such an order and is ignored;
    an unreadable balance is 'balance_unknown', never 'already_closed'.
    """
    locked = _locked_spot_qty(symbol)
    if locked is None:
        decision_timeline.record_guardian_event(
            'guardian_spot_balance_unknown',
            symbol,
            'LONG',
            f'Guardian spot sell: no free balance and the locked {symbol} balance could not be read',
            level='CRITICAL',
            details={**details, 'locked_balance': None},
        )
        return 'balance_unknown'
    if locked > 0 and not _lock_is_dust(symbol, locked, price):
        decision_timeline.record_guardian_event(
            'guardian_spot_balance_locked',
            symbol,
            'LONG',
            f'Guardian spot sell: no free balance but {symbol} is locked by an open order',
            level='CRITICAL',
            details={**details, 'locked_balance': locked},
        )
        return 'locked'
    return 'already_closed'


def _close_spot_market(symbol, qty, price_now, event_key=None):
    qty_sell, free_balance = _sellable_spot_qty(symbol, qty, price_now)
    if free_balance is None:
        decision_timeline.record_guardian_event(
            'guardian_spot_balance_unknown',
            symbol,
            'LONG',
            'Guardian spot sell skipped: balance or filters could not be read',
            level='CRITICAL',
            details={'requested_qty': qty, 'price': price_now},
        )
        return 'balance_unknown', 0.0
    if qty_sell <= 0:
        decision_timeline.record_guardian_event(
            'guardian_spot_skip',
            symbol,
            'LONG',
            'Guardian spot sell skipped: no sellable quantity',
            level='WARNING',
            details={'requested_qty': qty, 'free_balance': free_balance, 'price': price_now},
        )
        if free_balance <= 0:
            return _no_free_balance_status(symbol, {'requested_qty': qty, 'price': price_now}, price_now), 0.0
        return 'not_sellable', 0.0
    params = {
        'symbol': symbol, 'side': 'SELL', 'type': 'MARKET',
        'quantity': format_decimal_quantity(qty_sell),
    }
    try:
        response = BINANCE.spot_signed('POST', '/api/v3/order', params)
        try:
            executed = float((response or {}).get('executedQty'))
        except (TypeError, ValueError, AttributeError):
            executed = qty_sell
        if executed <= 0:
            decision_timeline.record_guardian_event(
                'guardian_spot_sell_not_executed',
                symbol,
                'LONG',
                f'Guardian spot sell accepted but nothing executed for {symbol}',
                level='CRITICAL',
                details={'params': params, 'status': (response or {}).get('status')},
            )
            return 'failed', 0.0
        decision_timeline.record_guardian_event(
            'guardian_spot_sell',
            symbol,
            'LONG',
            f'Guardian spot sell executed for {symbol}',
            level='WARNING',
            details=params,
        )
        return 'closed', min(executed, qty_sell)
    except Exception as e:
        details = {}
        if hasattr(e, 'code'):
            details = utils.log_binance_http_error('guardian spot market sell', symbol, 'SELL', 'MARKET', params, e)
        _, free_retry = _sellable_spot_qty(symbol, qty, price_now)
        if details.get('code') == -2010 and free_retry is not None and free_retry <= 0:
            status = _no_free_balance_status(symbol, {'error': details}, price_now)
            if status != 'already_closed':
                return status, 0.0
            decision_timeline.record_guardian_event(
                'guardian_spot_already_closed',
                symbol,
                'LONG',
                f'Guardian spot sell found no balance for {symbol}',
                level='WARNING',
                details=details,
            )
            return 'already_closed', 0.0
        reason = details.get('msg') or str(e)
        if free_retry is None or free_retry > 0:
            decision_timeline.record_guardian_event(
                'guardian_spot_sell_failed',
                symbol,
                'LONG',
                f'Guardian spot sell failed for {symbol}: {reason}',
                level='CRITICAL',
                details={'error': details, 'free_balance': free_retry},
            )
            utils.send_alert(
                f'🚨 Guardian no pudo cerrar LARGO {symbol}: {reason}. '
                f'Balance real disponible={"desconocido" if free_retry is None else f"{free_retry:.8f}"}. '
                'Intervencion manual urgente.',
                event_key=event_key,
            )
        return 'failed', 0.0


def _book_earlier_closes(symbol, pos, pnl):
    """Add what earlier unconfirmed closes executed to ``pnl`` (audit F-28)."""
    pnl, settled = futures_close.settle_earlier_closes(BINANCE, pos, pnl)
    if settled:
        try:
            decision_timeline.record_guardian_event(
                'guardian_earlier_close_booked', symbol, 'SHORT',
                f'Guardian: PnL de cierres previos sin confirmar sumado ({symbol})',
                level='WARNING' if settled['unresolved_order_ids'] else 'INFO',
                details=settled, related_trade_id=pos.get('id'),
            )
        except Exception:
            pass
    return pnl, settled


def _close_fut_market(symbol, qty, entry, price_now, event_key=None, pos=None):
    """Send a reduceOnly MARKET BUY and return (status, pnl).

    Delegates to futures_close.close_short_market: 'closed' only when the order
    is confirmed FILLED for the full quantity; 'failed' or 'unconfirmed'
    otherwise, in which case the caller keeps the position and its TP/SL.
    """
    status, pnl = futures_close.close_short_market(
        BINANCE, symbol, qty, entry, price_now,
        alert=lambda message, kind='': utils.send_alert(
            message, event_key=f'{event_key}:unconfirmed' if event_key and kind == 'unconfirmed' else event_key),
        sleep=time.sleep, label='Guardian: cierre CORTO',
        on_unconfirmed=(lambda order_id: futures_close.remember_unconfirmed_close(pos, order_id))
        if pos is not None else None,
    )
    if status == futures_close.CLOSED and pos is not None:
        pnl, _ = _book_earlier_closes(symbol, pos, pnl)
    if status == futures_close.FAILED:
        return status, pnl
    try:
        decision_timeline.record_guardian_event(
            'guardian_futures_buy',
            symbol,
            'SHORT',
            f'Guardian futures close {status} for {symbol}',
            level='WARNING',
            details={'quantity': qty, 'status': status},
        )
    except Exception:
        pass
    return status, pnl


if __name__ == '__main__':
    main()
