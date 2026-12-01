#!/usr/bin/env python3
"""
SL Guardian — corre cada 2 min via cron.
Solo verifica si alguna posición activa tocó su SL y cierra con MARKET.
Ultra liviano: no hace análisis, no abre posiciones.
"""
import sys, os, time, json
sys.path.insert(0, os.path.dirname(__file__))
import utils, config, decision_timeline, binance_client
from quantity_integrity import format_decimal_quantity
from spot_recovery_lock import is_spot_long_recovery_pending
from analytics import AnalyticsLogger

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
                if price <= sl:
                    partial_info = ''
                    if pos.get('partial_taken'):
                        ppnl = pos.get('partial_pnl')
                        ppnl_str = f'+${ppnl:.4f}' if ppnl is not None else 'registrado'
                        partial_info = f' (parcial TP ya cobrado: {ppnl_str} — esta mitad sale en breakeven ✅)'
                    msg = f'🛡️ GUARDIAN SL LONG {sym}: precio {price:.4f} <= SL {sl:.4f} → cerrando{partial_info}'
                    print(msg)
                    critical_alerts.append(msg)
                    utils.send_alert(msg)
                    close_status, closed_qty = _close_spot_market(sym, qty, price)
                    if close_status in {'closed', 'already_closed'}:
                        decision_timeline.record_guardian_event(
                            'guardian_close',
                            sym,
                            'LONG',
                            f'Guardian LONG close {close_status} for {sym}',
                            level='WARNING',
                            details={'price': price, 'sl': sl, 'closed_qty': closed_qty},
                            related_trade_id=pos.get('id'),
                        )
                        pnl = (price - entry) * closed_qty if close_status == 'closed' else 0.0
                        triggered.append((pos.get('id'), sym, 'long', price, pnl))
                    else:
                        decision_timeline.record_guardian_event(
                            'guardian_close_failed',
                            sym,
                            'LONG',
                            f'Guardian LONG close skipped for {sym}: {close_status}',
                            level='CRITICAL' if close_status == 'failed' else 'WARNING',
                            details={'price': price, 'sl': sl, 'status': close_status},
                            related_trade_id=pos.get('id'),
                        )

            elif direction == 'short':
                price = BINANCE.get_fut_price(sym)
                dist_pct = (sl - price) / price * 100

                if price >= sl:
                    # Si hay SL nativo registrado, es posible que ya se ejecutó en el exchange.
                    # El bot.py / manage_short lo detecta por positionAmt==0.
                    # Guardian como fallback: solo actuar si no hay SL nativo O si la posición sigue abierta.
                    sl_order_id = pos.get('sl_order_id', '')
                    pos_still_open = True
                    if sl_order_id:
                        try:
                            positions_check = BINANCE.fut_signed('GET', '/fapi/v2/positionRisk', {'symbol': sym})
                            pos_amt = next((abs(float(p['positionAmt'])) for p in positions_check
                                            if float(p.get('positionAmt', 0)) < 0), 0.0)
                            pos_still_open = pos_amt > 0
                        except Exception:
                            pass

                    if pos_still_open:
                        partial_info = ''
                        if pos.get('partial_taken'):
                            ppnl = pos.get('partial_pnl')
                            ppnl_str = f'+${ppnl:.4f}' if ppnl is not None else 'registrado'
                            partial_info = f' (parcial TP ya cobrado: {ppnl_str} \u2014 esta mitad sale en breakeven \u2705)'
                        msg = f'\U0001f6e1\ufe0f GUARDIAN SL SHORT {sym}: precio {price:.4f} >= SL {sl:.4f} \u2192 cerrando{partial_info}'
                        print(msg)
                        critical_alerts.append(msg)
                        utils.send_alert(msg)
                        close_status, pnl = _close_fut_market(sym, qty, entry, price)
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
                                details={'price': price, 'sl': sl, 'quantity': qty, 'status': close_status},
                                related_trade_id=pos.get('id'),
                            )
                            continue
                        decision_timeline.record_guardian_event(
                            'guardian_close',
                            sym,
                            'SHORT',
                            f'Guardian SHORT close executed for {sym}',
                            level='WARNING',
                            details={'price': price, 'sl': sl, 'quantity': qty},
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
                                BINANCE.fut_signed('DELETE', '/fapi/v1/order', {
                                    'symbol': sym, 'orderId': int(sl_order_id)
                                })
                            except Exception:
                                pass
                        triggered.append((pos.get('id'), sym, 'short', price, pnl))
                    else:
                        # SL nativo ya cerró la posición — solo limpiar state
                        msg = f'🛡️ SL nativo ejecutado {sym} → limpiando state'
                        print(msg)
                        critical_alerts.append(msg)
                        utils.send_alert(msg)
                        pnl = (entry - price) * qty * (1 - config.FUTURES_FEE_RATE * 2)
                        decision_timeline.record_guardian_event(
                            'guardian_state_cleanup',
                            sym,
                            'SHORT',
                            f'Guardian cleanup for native SL {sym}',
                            level='WARNING',
                            details={'price': price, 'sl': sl},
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
            state['consec_sl']      = state.get('consec_sl', 0) + 1
            if config.COOLDOWN_AFTER_SL:
                utils.add_cooldown(state, sym)
            try:
                ANALYTICS.log_trade_close(
                    trade_id=trade_id,
                    symbol=sym,
                    side=direction.upper(),
                    entry_time=original_pos.get('entry_time'),
                    entry_price=original_pos.get('entry_price'),
                    exit_price=price,
                    exit_reason='GUARDIAN_SL',
                    pnl_usdt=pnl,
                )
            except Exception:
                pass

        state['positions'] = positions_new
        utils.save_state(state)
    else:
        # Sin SL tocados — solo alertar si hay critical_alerts (SL muy cerca)
        if not critical_alerts:
            print('HEARTBEAT_OK')
        # Si hay critical_alerts, ya se imprimieron arriba y el agente los entrega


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
        return 0.0, 0.0


def _close_spot_market(symbol, qty, price_now):
    qty_sell, free_balance = _sellable_spot_qty(symbol, qty, price_now)
    if qty_sell <= 0:
        decision_timeline.record_guardian_event(
            'guardian_spot_skip',
            symbol,
            'LONG',
            'Guardian spot sell skipped: no sellable quantity',
            level='WARNING',
            details={'requested_qty': qty, 'free_balance': free_balance, 'price': price_now},
        )
        return ('already_closed' if free_balance <= 0 else 'not_sellable'), 0.0
    params = {
        'symbol': symbol, 'side': 'SELL', 'type': 'MARKET',
        'quantity': format_decimal_quantity(qty_sell),
    }
    try:
        BINANCE.spot_signed('POST', '/api/v3/order', params)
        decision_timeline.record_guardian_event(
            'guardian_spot_sell',
            symbol,
            'LONG',
            f'Guardian spot sell executed for {symbol}',
            level='WARNING',
            details=params,
        )
        return 'closed', qty_sell
    except Exception as e:
        details = {}
        if hasattr(e, 'code'):
            details = utils.log_binance_http_error('guardian spot market sell', symbol, 'SELL', 'MARKET', params, e)
        _, free_retry = _sellable_spot_qty(symbol, qty, price_now)
        if details.get('code') == -2010 and free_retry <= 0:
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
        if free_retry > 0:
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
                f'Balance real disponible={free_retry:.8f}. Intervencion manual urgente.'
            )
        return 'failed', 0.0


_FUTURES_TERMINAL_UNFILLED = {'CANCELED', 'EXPIRED', 'REJECTED', 'EXPIRED_IN_MATCH'}
_CLOSE_CONFIRM_ATTEMPTS = 3


def _close_fut_market(symbol, qty, entry, price_now):
    """Send a reduceOnly MARKET BUY and return (status, pnl).

    status is 'closed' only when the order lookup confirms it FILLED for the
    full quantity. Every other outcome keeps the position and its TP/SL
    protections instead of booking PnL for a close that may not have happened:

    - 'failed': the POST was not accepted, or the order ended unfilled;
    - 'unconfirmed': the order was accepted but its fill could not be confirmed
      (lookup errors, still NEW, or partially filled). The next cycle or
      Guardian run re-checks the real position through positionRisk.
    """
    try:
        order = BINANCE.fut_signed('POST', '/fapi/v1/order', {
            'symbol': symbol, 'side': 'BUY', 'type': 'MARKET',
            'quantity': str(qty), 'reduceOnly': 'true',
        })
    except Exception as e:
        utils.send_alert(f'🚨 Guardian no pudo cerrar CORTO {symbol}: {e}')
        return 'failed', None
    order_id = order.get('orderId') if isinstance(order, dict) else None
    try:
        decision_timeline.record_guardian_event(
            'guardian_futures_buy',
            symbol,
            'SHORT',
            f'Guardian futures close order sent for {symbol}',
            level='WARNING',
            details={'order_id': order_id, 'quantity': qty},
        )
    except Exception:
        pass

    last_status = None
    for attempt in range(_CLOSE_CONFIRM_ATTEMPTS):
        time.sleep(2 if attempt == 0 else 1)
        try:
            d = BINANCE.fut_signed('GET', '/fapi/v1/order', {
                'symbol': symbol, 'orderId': order_id,
            })
        except Exception:
            continue
        last_status = str(d.get('status') or '').upper()
        try:
            executed = float(d.get('executedQty') or 0)
        except (TypeError, ValueError):
            executed = 0.0
        if last_status == 'FILLED' and executed > 0 and executed >= float(qty) * (1 - 1e-9):
            try:
                fill = float(d.get('avgPrice') or 0)
            except (TypeError, ValueError):
                fill = 0.0
            if fill <= 0:
                fill = price_now
            return 'closed', (entry - fill) * executed * (1 - config.FUTURES_FEE_RATE * 2)
        if last_status in _FUTURES_TERMINAL_UNFILLED and executed <= 0:
            utils.send_alert(f'🚨 Guardian: cierre CORTO {symbol} no ejecutado (status {last_status})')
            return 'failed', None
    utils.send_alert(
        f'🚨 Guardian: cierre CORTO {symbol} sin confirmar (status {last_status or "desconocido"}); '
        'posición conservada hasta reconciliar'
    )
    return 'unconfirmed', None


if __name__ == '__main__':
    main()
