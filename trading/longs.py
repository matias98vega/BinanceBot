#!/usr/bin/env python3
"""
Módulo LONG — gestión de posiciones long en Spot.
Abre, monitorea, toma parcial, trailing stop, cierra.
"""
import sys, os, time, math
sys.path.insert(0, os.path.dirname(__file__))
import utils, config, capital_manager, decision_timeline, binance_client, residuals, pre_entry_safety_gate
import entry_spot_recovery
import order_idempotency
from quantity_integrity import format_decimal_quantity, normalize_quantity_to_step
from spot_recovery_lock import is_spot_long_recovery_pending
import trade_pnl

BINANCE = binance_client.get_default_client()


def _asset_from_symbol(symbol):
    return str(symbol).replace('USDT', '')


def _spot_free_asset(symbol):
    return BINANCE.get_asset_spot(_asset_from_symbol(symbol))


def _adjust_spot_qty(symbol, requested_qty, price=None, filters=None):
    filters = filters or BINANCE.get_spot_filters(symbol)
    step = filters.get('step_size', 0.001)
    min_qty = filters.get('min_qty', 0.001)
    min_notional = filters.get('min_notional', 5.0)
    free_balance = _spot_free_asset(symbol)
    qty = utils.round_step(min(float(requested_qty or 0), free_balance), step)
    if qty < min_qty:
        return 0.0, free_balance
    if price is not None and qty * float(price) < min_notional:
        return 0.0, free_balance
    return qty, free_balance


def _build_oco_params(sym, qty, tp, sl, tick):
    sl_limit = utils.round_tick(sl * 0.999, tick)
    return {
        'symbol':               sym,
        'side':                 'SELL',
        'quantity':             format_decimal_quantity(qty),
        'price':                str(tp),
        'stopPrice':            str(sl),
        'stopLimitPrice':       str(sl_limit),
        'stopLimitTimeInForce': 'GTC',
    }


def _recovery_pending_position(sym, actual_price, qty, real_sl, real_tp, atr, reason):
    return {
        'id':                f'long_{sym}_{int(time.time())}_UNPROTECTED',
        'direction':         'long',
        'symbol':            sym,
        'entry_price':       actual_price,
        'quantity':          qty,
        'sl':                real_sl,
        'tp':                real_tp,
        'atr':               atr,
        'oco_order_list_id': '',
        'oco_order_ids':     [],
        'entry_time':        int(time.time()),
        'partial_taken':     False,
        'trail_peak':        actual_price,
        'recovery_pending':  True,
        'protection_warning': reason,
    }


def open_long(candidate, state, max_longs=None, pre_entry_gate_result=None):
    """
    Abre una posición long en spot para el candidato dado.
    Retorna (posición dict, mensaje) o (None, error_msg).
    """
    sym    = candidate['symbol']
    sl     = candidate['sl']
    tp     = candidate['tp']
    try:
        decision_timeline.record_signal_evaluated(
            sym, 'LONG', 'LONG open flow started',
            details={'score': candidate.get('score'), 'reasons': candidate.get('reasons')},
        )
    except Exception:
        pass

    usdt = BINANCE.get_usdt_spot()
    if usdt < 5.0:
        return None, f'Capital spot insuficiente: ${usdt:.2f} USDT (mínimo $5)'
    # Total capital spot = libre + en posiciones abiertas
    spot_in_pos = sum(
        p['entry_price'] * p['quantity']
        for p in state.get('positions', []) if p['direction'] == 'long'
    )
    spot_total = usdt + spot_in_pos
    reduced_risk_context = state.get('consec_sl', 0) >= config.MAX_CONSEC_SL
    risk_pct = utils.get_spot_risk_pct(spot_total, state.get('consec_sl', 0))
    # Reducir riesgo si contexto macro es bajista
    if candidate.get('bearish_context'):
        risk_pct = min(risk_pct, config.SPOT_RISK_BEARISH)
        reduced_risk_context = True
    # Reducir riesgo si el token es volátil/riesgoso
    if candidate.get('risky'):
        risk_pct = min(risk_pct, config.RISKY_RISK_FACTOR)
        reduced_risk_context = True
    max_longs = max_longs if max_longs is not None else utils.get_max_long_positions(spot_total)
    ok_capacity, capacity_msg, _, _ = utils.validate_position_capacity(state, 'long', max_longs)
    if not ok_capacity:
        return None, capacity_msg
    capital_budget = utils.get_spot_capital_per_position(state, usdt, max_longs=max_longs)
    capital = capital_budget
    if reduced_risk_context:
        capital = min(capital, usdt * risk_pct)

    # Dry-run: simular sin ejecutar
    if config.DRY_RUN:
        price = BINANCE.get_spot_price(sym)
        try:
            ok, limit_msg, _ = capital_manager.validate_spot_order(
                state, spot_total, capital, max_longs
            )
        except Exception as e:
            return None, f'CAPITAL LIMIT ERROR SPOT: {e}'
        if not ok:
            return None, limit_msg
        atr_v = candidate['atr']
        real_sl = round(price - config.SL_ATR_MULT * atr_v, 8)
        real_tp = round(price + config.TP_ATR_MULT * atr_v, 8)
        pos = {
            'id': f'long_{sym}_{int(time.time())}_DRY',
            'direction': 'long', 'symbol': sym,
            'entry_price': price, 'quantity': round(capital / price, 4),
            'sl': real_sl, 'tp': real_tp, 'atr': atr_v,
            'oco_order_list_id': 'DRY', 'oco_order_ids': [],
            'entry_time': int(time.time()), 'partial_taken': False, 'trail_peak': price,
            'dry_run': True,
        }
        return pos, f'[DRY-RUN] LONG {sym} @ ${price:.4f} SL=${real_sl:.4f} TP=${real_tp:.4f}'

    # Filtros spot
    try:
        filters  = BINANCE.get_spot_filters(sym)
        step     = filters.get('step_size', 0.001)
        min_qty  = filters.get('min_qty', 0.001)
        min_not  = filters.get('min_notional', 5.0)
        tick     = filters.get('tick_size', 0.0001)
    except Exception as e:
        return None, f'Error filtros {sym}: {e}'

    spot_status = str(filters.get('status') or '').strip().upper()
    if spot_status != 'TRADING':
        return None, f'SPOT_SYMBOL_NOT_TRADING: {sym} status={spot_status or "UNKNOWN"}'

    price = BINANCE.get_spot_price(sym)
    qty_decimal = normalize_quantity_to_step(capital / price, step)
    qty = float(qty_decimal)
    qty_payload = format_decimal_quantity(qty_decimal)

    if qty < min_qty:
        return None, f'Cantidad mínima no alcanzada: {qty} < {min_qty}'
    if qty * price < min_not:
        return None, f'Notional mínimo no alcanzado: ${qty * price:.2f} < ${min_not}'
    try:
        ok, limit_msg, _ = capital_manager.validate_spot_order(
            state, spot_total, qty * price, max_longs
        )
    except Exception as e:
        return None, f'CAPITAL LIMIT ERROR SPOT: {e}'
    if not ok:
        return None, limit_msg

    # Redondear SL/TP al tick
    sl = utils.round_tick(sl, tick)
    tp = utils.round_tick(tp, tick)

    if pre_entry_gate_result is None and pre_entry_safety_gate.configured_mode() == pre_entry_safety_gate.ENFORCE:
        pre_entry_gate_result = pre_entry_safety_gate.evaluate_pre_entry_safety(
            client=BINANCE, local_state=state, side="LONG", symbol=sym,
            context={"capacity": {"current": sum(1 for p in state.get("positions", []) if p.get("direction") == "long"),
                                  "operational_max": max_longs, "new_entries_allowed": True}},
            mode=pre_entry_safety_gate.ENFORCE,
        )
    if pre_entry_gate_result and not pre_entry_gate_result.get("entry_allowed", False):
        return None, pre_entry_safety_gate.rejection_reason(pre_entry_gate_result)

    # Compra MARKET idempotente (audit F-03): cada intento lleva su propio
    # newClientOrderId y, ante un resultado ambiguo (timeout, reset, 5xx), se
    # consulta la orden por ese id antes de reenviar. Nunca se manda una segunda
    # compra sin confirmar que la anterior no se ejecutó.
    buy = None
    last_err = None
    attempts = 0
    outcome_unknown = False
    entry_nonce = f'{int(time.time() * 1000)}'
    ambiguous_ids = []
    spot_lookup = lambda lookup: BINANCE.spot_signed('GET', '/api/v3/order', dict(lookup, symbol=sym))
    for _attempt in range(4):
        attempts = _attempt + 1
        client_id = order_idempotency.client_order_id('bel', sym, entry_nonce, attempts)
        params = {
            'symbol':   sym,
            'side':     'BUY',
            'type':     'MARKET',
            'quantity': qty_payload,
            'newClientOrderId': client_id,
        }
        if ambiguous_ids:
            # Binance may expose an accepted order late: re-check every earlier
            # ambiguous attempt right before resending (audit F-03).
            status, found = order_idempotency.recheck_previous(spot_lookup, ambiguous_ids)
            if status == order_idempotency.EXECUTED:
                buy = found
                break
            if status != order_idempotency.ABSENT:
                outcome_unknown = True
                break
        try:
            decision_timeline.record_order_event('order_sent', sym, 'LONG', f'BUY MARKET {sym}', details=params)
            buy = BINANCE.spot_signed('POST', '/api/v3/order', params)
            decision_timeline.record_order_event('order_opened', sym, 'LONG', f'LONG {sym} buy filled', details=buy)
            break  # éxito
        except Exception as e:
            if hasattr(e, 'code') or hasattr(e, 'status'):
                utils.log_binance_http_error('spot market buy', sym, 'BUY', 'MARKET', params, e)
            last_err = e
            if order_idempotency.is_ambiguous_post_error(e):
                ambiguous_ids.append(client_id)
                status, found = order_idempotency.resolve_ambiguous(spot_lookup, client_id)
                if status == order_idempotency.EXECUTED:
                    buy = found
                    decision_timeline.record_order_event(
                        'order_opened', sym, 'LONG', f'LONG {sym} buy confirmed by client id after ambiguous error',
                        details={'client_order_id': client_id, 'status': found.get('status')},
                    )
                    break
                if status == order_idempotency.UNKNOWN:
                    outcome_unknown = True
                    break
                # ABSENT: la orden no llegó a ejecutarse; es seguro reintentar con otro id.
            elif not utils.is_retryable_binance_error(e):
                break
            if _attempt < 3:
                _delay = 10 * (2 ** _attempt)  # 10s, 20s, 40s
                import logging
                logging.warning(f'LONG {sym}: intento {_attempt+1} fallido ({e}), reintentando en {_delay}s')
                time.sleep(_delay)
    if buy is None and outcome_unknown:
        decision_timeline.record_order_event(
            'order_outcome_unknown', sym, 'LONG',
            f'LONG {sym} BUY outcome unknown; no retry sent', level='CRITICAL',
            details={'client_order_id': client_id},
        )
        return None, (
            f'URGENTE: resultado incierto de la compra {sym} (client id {client_id}); '
            'no se reintentó para no duplicar. La auditoría de huérfanos protegerá el activo si se compró.'
        )
    if buy is None:
        label = 'intento' if attempts == 1 else 'intentos'
        return None, f'Error al comprar {sym} tras {attempts} {label}: {utils.format_binance_error_for_user(last_err)}'

    # Precio real de fill
    exec_qty = float(buy.get('executedQty', qty))
    cum_quote = float(buy.get('cummulativeQuoteQty', qty * price))
    actual_price = cum_quote / exec_qty if exec_qty else price
    qty_for_oco, real_asset_balance = _adjust_spot_qty(sym, exec_qty, actual_price, filters)
    real_sl = utils.round_tick(actual_price - config.SL_ATR_MULT * candidate['atr'], tick)
    real_tp = utils.round_tick(actual_price + config.TP_ATR_MULT * candidate['atr'], tick)
    sl_dist = (actual_price - real_sl) / actual_price * 100
    if sl_dist < config.SL_MIN_DIST_PCT:
        real_sl = utils.round_tick(actual_price * (1 - config.SL_MIN_DIST_PCT / 100), tick)
    if qty_for_oco <= 0:
        pos = _recovery_pending_position(
            sym, actual_price, 0.0, real_sl, real_tp, candidate['atr'],
            f'Balance real no vendible/protegible despues de compra (balance={real_asset_balance:.8f})'
        )
        entry_spot_recovery.prepare_entry_recovery(BINANCE, pos, buy, 0)
        return pos, (
            f'LONG {sym} comprado pero balance real insuficiente para OCO '
            f'(balance={real_asset_balance:.8f}). Revisión manual requerida.'
        )

    # OCO (SL + TP)
    oco_id   = ''
    oco_oids = []
    oco_err  = None
    sent_list_ids = set()  # F-23: lists this entry sent, adoptable after errors
    for attempt in range(config.OCO_MAX_RETRIES):
        try:
            # SL debe estar bajo el precio, TP sobre el precio
            oco_params = _build_oco_params(sym, qty_for_oco, real_tp, real_sl, tick)
            oco = order_idempotency.place_protective_oco(BINANCE, oco_params, tag='l')
            decision_timeline.record_protection_event('oco_created', sym, 'LONG', f'OCO protection OK for {sym}', details=oco_params)
            oco_id   = str(oco.get('orderListId', ''))
            oco_oids = [str(o['orderId']) for o in oco.get('orders', [])]
            break
        except Exception as e:
            oco_err = e
            sent_list_ids.add(getattr(e, 'protective_list_client_id', None))
            if hasattr(e, 'code'):
                details = utils.log_binance_http_error('spot OCO create', sym, 'SELL', 'OCO', oco_params, e)
                oco_err = (
                    f'HTTP {details.get("status")} code={details.get("code")} msg={details.get("msg")}'
                    if details.get('code') is not None or details.get('msg') else str(e)
                )
                if details.get('code') == -2010:
                    qty_retry, real_asset_balance = _adjust_spot_qty(sym, qty_for_oco, actual_price, filters)
                    if qty_retry > 0:
                        qty_for_oco = qty_retry
                        try:
                            oco_params = _build_oco_params(sym, qty_for_oco, real_tp, real_sl, tick)
                            oco = order_idempotency.place_protective_oco(BINANCE, oco_params, tag='l')
                            decision_timeline.record_protection_event('oco_retry_created', sym, 'LONG', f'OCO retry protection OK for {sym}', details=oco_params)
                            oco_id = str(oco.get('orderListId', ''))
                            oco_oids = [str(o['orderId']) for o in oco.get('orders', [])]
                            break
                        except Exception as retry_error:
                            oco_err = retry_error
                            sent_list_ids.add(getattr(retry_error, 'protective_list_client_id', None))
                            if hasattr(retry_error, 'code'):
                                retry_details = utils.log_binance_http_error(
                                    'spot OCO create retry real balance', sym, 'SELL', 'OCO', oco_params, retry_error
                                )
                                oco_err = (
                                    f'HTTP {retry_details.get("status")} code={retry_details.get("code")} msg={retry_details.get("msg")}'
                                    if retry_details.get('code') is not None or retry_details.get('msg') else str(retry_error)
                                )
            time.sleep(2 ** attempt)

    # F-23: a create whose response and lookup both failed may still exist;
    # adopt an open OCO this entry sent (never another position's) before any emergency.
    sent_list_ids.discard(None)
    if not oco_id and sent_list_ids:
        try:
            for group in BINANCE.spot_signed('GET', '/api/v3/openOrderList', {}) or []:
                if (str(group.get('symbol') or '').upper() == sym.upper()
                        and group.get('listOrderStatus') == 'EXECUTING'
                        and str(group.get('listClientOrderId') or '') in sent_list_ids):
                    oco_id = str(group.get('orderListId', ''))
                    oco_oids = [str(o['orderId']) for o in group.get('orders', [])]
                    decision_timeline.record_protection_event(
                        'oco_adopted', sym, 'LONG', f'OCO {oco_id} de {sym} encontrada tras error ({oco_err})',
                        level='WARNING', details={'oco_order_list_id': oco_id},
                    )
                    break
        except Exception:
            pass

    # Si OCO falló, vender en mercado (emergencia)
    if not oco_id:
        pos = _recovery_pending_position(
            sym, actual_price, qty_for_oco, real_sl, real_tp, candidate['atr'],
            f'OCO inicial fallo ({oco_err}); salida de emergencia requiere evidencia de orden',
        )
        prepared = entry_spot_recovery.prepare_entry_recovery(BINANCE, pos, buy, qty_for_oco)
        result = (entry_spot_recovery.submit_entry_emergency_sell(BINANCE, pos)
                  if prepared['status'] == 'READY_FOR_EMERGENCY_SELL' else prepared)
        if result.get('confirmed_flat') and result.get('remaining_quantity') == 0:
            return None, f'OCO fallo ({oco_err}); SELL de emergencia confirmado plano por orden y balance'
        decision_timeline.record_protection_event(
            'recovery_pending', sym, 'LONG',
            f'LONG {sym} sin OCO inicial; salida de emergencia {result["status"]}',
            level='CRITICAL',
            details={'recovery_status': result['status'],
                     'entry_recovery_kind': pos['entry_spot_recovery']['kind']},
            related_trade_id=pos.get('id'),
        )
        return pos, (
            f'⚠️ LONG {sym} sin OCO inicial; recovery {result["status"]}. '
            'No repetir SELL ni gestionar la posición hasta reconciliar evidencia.'
        )

    pos = {
        'id':                f'long_{sym}_{int(time.time())}',
        'direction':         'long',
        'symbol':            sym,
        'entry_price':       actual_price,
        'quantity':          qty_for_oco,
        # Whole quote spent and quantity managed, for the net PnL (audit F-34).
        'entry_cost_usdt':   cum_quote,
        'entry_managed_qty': qty_for_oco,
        'sl':                real_sl,
        'tp':                real_tp,
        'atr':               candidate['atr'],
        'oco_order_list_id': oco_id,
        'oco_order_ids':     oco_oids,
        'entry_time':        int(time.time()),
        'partial_taken':     False,
        'trail_peak':        actual_price,
    }

    fee = qty_for_oco * actual_price * config.BNB_FEE_RATE
    pnl_tp = round((real_tp - actual_price) * qty_for_oco - fee * 2, 4)
    pnl_sl = round((real_sl - actual_price) * qty_for_oco - fee * 2, 4)

    msg = (
        f'📈 LONG abierto: {sym}\n'
        f'Entrada: ${actual_price:.4f} | Cant.: {qty_for_oco}\n'
        f'SL: ${real_sl:.4f} | TP: ${real_tp:.4f}\n'
        f'Si TP: +${pnl_tp:.4f} | Si SL: ${pnl_sl:.4f}'
    )
    return pos, msg


def manage_long(pos, state):
    """
    Gestiona una posición long activa. Verifica si el OCO se ejecutó,
    hace trailing stop, parcial, stale exit.
    Retorna (acción, mensaje):
      acción: 'hold' | 'closed_tp' | 'closed_sl' | 'closed_manual' | 'updated'
    """
    if is_spot_long_recovery_pending(pos):
        return 'deferred_recovery_pending', None, 0
    sym   = pos['symbol']
    entry = pos['entry_price']
    qty   = pos['quantity']
    oco_id = pos.get('oco_order_list_id', '')

    # Verificar si el OCO sigue activo
    if oco_id:
        try:
            oco_status = BINANCE.spot_signed('GET', '/api/v3/orderList', {'orderListId': int(oco_id)})
            list_status = oco_status.get('listOrderStatus', '')

            if list_status in ('ALL_DONE', 'FILLED', 'REJECT'):
                # Determinar si fue TP o SL
                for o in oco_status.get('orders', []):
                    order_detail = BINANCE.spot_signed('GET', '/api/v3/order', {
                        'symbol':  sym,
                        'orderId': o['orderId']
                    })
                    if order_detail.get('status') == 'FILLED':
                        exec_qty  = float(order_detail.get('executedQty', qty))
                        cum_quote = float(order_detail.get('cummulativeQuoteQty', 0))
                        fill_price = cum_quote / exec_qty if exec_qty else float(order_detail.get('price', 0))
                        order_type = order_detail.get('type', '')
                        pnl = trade_pnl.long_net_pnl(pos, fill_price, exec_qty)
                        if 'STOP' in order_type or fill_price < entry * 0.999:
                            return 'closed_sl', fill_price, pnl
                        else:
                            return 'closed_tp', fill_price, pnl
                # Audit F-26: the list is finished but no leg filled (cancelled
                # by a failed trailing replace, manually or by the exchange).
                # The LONG is unprotected: forget the dead id and re-protect.
                _record_partial_oco_legs(pos, oco_id, oco_status)
                _forget_dead_oco(pos, oco_id, list_status)
                return _reprotect_long(pos, state, 'OCO terminada sin ejecucion')

            elif list_status == 'EXECUTING':
                pass  # normal, sigue activo
        except Exception as e:
            if order_idempotency._error_code(e) in ORDER_LIST_MISSING_CODES:
                # The exchange no longer knows this list: it is dead (F-26).
                _forget_dead_oco(pos, oco_id, 'MISSING')
                return _reprotect_long(pos, state, 'OCO inexistente en el exchange')
            # Otherwise the check failed transiently: keep the id, retry next cycle.

    # Si no hay OCO válido, intentar recolocar
    if not oco_id:
        return _reprotect_long(pos, state, 'LONG sin OCO registrada')

    price_now = BINANCE.get_spot_price(sym)

    # Stale exit por tiempo máximo (12h) — aunque esté en profit
    elapsed_h = (time.time() - pos.get('entry_time', time.time())) / 3600
    if elapsed_h > config.STALE_MAX_HOURS:
        _cancel_oco(sym, oco_id)
        cum_quote, fill_price = _market_sell(sym, qty)
        pnl = trade_pnl.long_net_pnl(pos, fill_price, qty) if fill_price else 0.0
        return 'closed_manual', fill_price or price_now, pnl
    
    # Stale exit por poco movimiento (<0.5% en 5h)
    price_pct  = abs(price_now - entry) / entry * 100
    if elapsed_h > config.STALE_HOURS and price_pct < config.STALE_RANGE_PCT:
        _cancel_oco(sym, oco_id)
        cum_quote, fill_price = _market_sell(sym, qty)
        pnl = trade_pnl.long_net_pnl(pos, fill_price, qty) if fill_price else 0.0
        return 'closed_manual', fill_price or price_now, pnl

    # Trailing stop
    trail_peak = pos.get('trail_peak', entry)
    if price_now > trail_peak * (1 + config.TRAIL_STEP_PCT / 100):
        new_peak = price_now
        atr_v    = pos.get('atr', (price_now - pos['sl']))
        new_sl   = utils.round_tick(price_now - config.SL_ATR_MULT * atr_v, 0.0001)
        if new_sl > pos['sl']:
            # Cancelar OCO viejo y colocar nuevo
            _cancel_oco(sym, oco_id)
            # Nuevo OCO con SL subido
            tick = 0.0001
            try:
                filters = BINANCE.get_spot_filters(sym)
                tick    = filters.get('tick_size', 0.0001)
            except Exception:
                pass
            new_sl = utils.round_tick(new_sl, tick)
            new_tp = utils.round_tick(pos['tp'], tick)
            try:
                new_sl_limit = utils.round_tick(new_sl * 0.999, tick)
                oco = order_idempotency.place_protective_oco(BINANCE, {
                    'symbol':               sym,
                    'side':                 'SELL',
                    'quantity':             format_decimal_quantity(qty),
                    'price':                str(new_tp),
                    'stopPrice':            str(new_sl),
                    'stopLimitPrice':       str(new_sl_limit),
                    'stopLimitTimeInForce': 'GTC',
                }, tag='t')
                pos['oco_order_list_id'] = str(oco.get('orderListId', ''))
                pos['oco_order_ids']     = [str(o['orderId']) for o in oco.get('orders', [])]
                pos['sl']        = new_sl
                pos['trail_peak'] = new_peak
                return 'updated', price_now, 0
            except Exception as e:
                _handle_failed_trailing_replace(pos, sym, oco_id, new_sl, e)

    return 'hold', price_now, 0


ORDER_LIST_MISSING_CODES = (order_idempotency.ORDER_DOES_NOT_EXIST, -2011)


def _oco_list_status(oco_id):
    """Return the exchange listOrderStatus for an OCO, 'MISSING', or None if unknown."""
    try:
        status = BINANCE.spot_signed('GET', '/api/v3/orderList', {'orderListId': int(oco_id)})
        return str(status.get('listOrderStatus') or '') or None
    except Exception as error:
        if order_idempotency._error_code(error) in ORDER_LIST_MISSING_CODES:
            return 'MISSING'
        return None


def _find_live_oco(sym, state, pos):
    """Live SELL OCO for ``sym`` not owned by another position, or None.

    Raises when the open order lists cannot be read: the caller must not
    assume there is none (a lost OCO response may have created one, F-26).
    """
    lists = BINANCE.spot_signed('GET', '/api/v3/openOrderList', {}) or []
    owned = {str(p.get('oco_order_list_id') or '') for p in (state or {}).get('positions', [])
             if p is not pos}
    live = [group for group in lists
            if str(group.get('symbol') or '').upper() == sym.upper()
            and group.get('listOrderStatus') == 'EXECUTING'
            and str(group.get('orderListId')) not in owned]
    return max(live, key=lambda group: int(group.get('orderListId') or 0)) if live else None


def _adopt_oco(pos, group, reason):
    sym = pos.get('symbol')
    pos['oco_order_list_id'] = str(group.get('orderListId', ''))
    pos['oco_order_ids'] = [str(o['orderId']) for o in group.get('orders', [])]
    pos.pop('protection_warning', None)  # protected again (audit F-30 review)
    decision_timeline.record_protection_event(
        'oco_adopted', sym, 'LONG', f'OCO {pos["oco_order_list_id"]} de {sym} adoptada ({reason})',
        level='WARNING', details={'oco_order_list_id': pos['oco_order_list_id'], 'reason': reason},
        related_trade_id=pos.get('id'),
    )


def _reprotect_long(pos, state, reason):
    """Adopt a live OCO already on the exchange, otherwise re-place one."""
    try:
        live = _find_live_oco(pos['symbol'], state, pos)
    except Exception:
        live = None  # unknown: _recolocar_oco never books a close while coins are locked
    if live:
        _adopt_oco(pos, live, reason)
        return 'updated', None, 0
    return _recolocar_oco(pos, state, reason=reason)


def _record_partial_oco_legs(pos, oco_id, oco_status):
    """Surface legs that executed partially before the list ended (F-26 review)."""
    sym = pos.get('symbol')
    partial = []
    for leg in oco_status.get('orders', []):
        try:
            detail = BINANCE.spot_signed('GET', '/api/v3/order', {'symbol': sym, 'orderId': leg['orderId']})
        except Exception:
            continue
        if float(detail.get('executedQty') or 0) > 0:
            partial.append({'orderId': str(detail.get('orderId')), 'type': detail.get('type'),
                            'status': detail.get('status'), 'executedQty': detail.get('executedQty'),
                            'cummulativeQuoteQty': detail.get('cummulativeQuoteQty')})
    if not partial:
        return
    pos.setdefault('oco_partial_fills', []).extend(partial)
    decision_timeline.record_protection_event(
        'oco_partial_fill_unbooked', sym, 'LONG',
        f'OCO {oco_id} de {sym} termino con ejecucion parcial no contabilizada',
        level='CRITICAL', details={'oco_order_list_id': str(oco_id), 'legs': partial},
        related_trade_id=pos.get('id'),
    )
    utils.send_alert(
        f'\U0001f6a8 URGENTE: OCO de {sym} termino con ejecucion parcial ({partial}). '
        'Se protege el saldo restante; el PnL de la parte vendida requiere revision manual.'
    )


def _forget_dead_oco(pos, oco_id, list_status):
    sym = pos.get('symbol')
    pos['oco_order_list_id'] = ''
    pos['oco_order_ids'] = []
    decision_timeline.record_protection_event(
        'oco_missing', sym, 'LONG',
        f'OCO {oco_id} de {sym} terminada sin ejecucion ({list_status}); se recoloca la proteccion',
        level='CRITICAL', details={'oco_order_list_id': str(oco_id), 'list_status': list_status},
        related_trade_id=pos.get('id'),
    )


def _handle_failed_trailing_replace(pos, sym, oco_id, new_sl, error):
    """Trailing cancelled the OCO but the replacement failed (audit F-26).

    Keep the old id only while the exchange confirms that OCO is still live
    (for example the cancel itself failed). Otherwise clear it so the Guardian
    software SL covers the LONG at once and the next cycle re-places the OCO.
    """
    list_status = _oco_list_status(oco_id)
    still_live = list_status == 'EXECUTING'
    detail = 'OCO anterior sigue activa'
    if list_status is None:
        detail = 'estado de la OCO anterior desconocido; se reverifica el proximo ciclo'
    elif not still_live:
        # A lost response may still have created the new OCO: adopt it rather
        # than leave its coins locked behind an empty id.
        try:
            live = _find_live_oco(sym, None, pos)
        except Exception:
            live = False
        if live:
            _adopt_oco(pos, live, 'respuesta perdida del reemplazo del trailing')
            detail = 'la nueva OCO existe en el exchange y fue adoptada'
        elif live is None:
            _forget_dead_oco(pos, oco_id, list_status)
            detail = 'LONG sin OCO; el Guardian cubre el SL y el proximo ciclo recoloca'
        else:
            detail = 'no se pudieron leer las OCO abiertas; se reverifica el proximo ciclo'
    decision_timeline.record_protection_event(
        'trailing_oco_replace_failed', sym, 'LONG',
        f'Trailing {sym}: fallo la nueva OCO (SL {new_sl}): {error}',
        level='CRITICAL', details={'old_oco_order_list_id': str(oco_id), 'old_list_status': list_status,
                                   'new_sl': new_sl, 'error': str(error)},
        related_trade_id=pos.get('id'),
    )
    utils.send_alert(f'\U0001f6a8 URGENTE: trailing {sym}: fallo la nueva OCO con SL {new_sl}. {detail}.')


def _cancel_oco(symbol, oco_id):
    try:
        BINANCE.spot_signed('DELETE', '/api/v3/orderList', {
            'symbol':      symbol,
            'orderListId': int(oco_id),
        })
    except Exception:
        pass


def _market_sell(symbol, qty, price=None, filters=None):
    if price is None:
        try:
            price = BINANCE.get_spot_price(symbol)
        except Exception:
            price = None
    qty_to_sell, _ = _adjust_spot_qty(symbol, qty, price, filters)
    if qty_to_sell <= 0:
        return 0.0, 0.0
    params = {
        'symbol':   symbol,
        'side':     'SELL',
        'type':     'MARKET',
        'quantity': format_decimal_quantity(qty_to_sell),
    }
    try:
        order = BINANCE.spot_signed('POST', '/api/v3/order', params)
        # Calcular precio real de fill desde los fills
        fills = order.get('fills', [])
        if fills:
            total_quote = sum(float(f['price']) * float(f['qty']) for f in fills)
            total_qty   = sum(float(f['qty']) for f in fills)
            return float(order.get('cummulativeQuoteQty', 0)), total_quote / total_qty if total_qty else 0
        # Fallback: cummulativeQuoteQty / executedQty
        exec_qty   = float(order.get('executedQty', qty_to_sell))
        cum_quote  = float(order.get('cummulativeQuoteQty', 0))
        fill_price = cum_quote / exec_qty if exec_qty else 0
        return cum_quote, fill_price
    except Exception as e:
        if hasattr(e, 'code'):
            utils.log_binance_http_error('spot market sell', symbol, 'SELL', 'MARKET', params, e)
        return 0.0, 0.0


def _spot_locked_asset(symbol):
    """Locked balance of the base asset, or None when it cannot be read."""
    try:
        asset = _asset_from_symbol(symbol)
        for row in BINANCE.get_spot_account().get('balances', []):
            if row.get('asset') == asset:
                return float(row.get('locked') or 0)
        return 0.0
    except Exception:
        return None


def _recolocar_oco(pos, state, reason=None):
    """Intenta recolocar OCO si está vacío."""
    if is_spot_long_recovery_pending(pos):
        return 'deferred_recovery_pending', None, 0
    sym   = pos['symbol']
    sl    = pos['sl']
    tp    = pos['tp']
    qty   = pos['quantity']
    price_now = BINANCE.get_spot_price(sym)

    if price_now <= sl:
        # Ya tocó el SL, cerrar en mercado; solo se contabiliza si hubo fill.
        _cum_quote, fill_price = _market_sell(sym, qty, price=price_now)
        if not fill_price:
            decision_timeline.record_protection_event(
                'recovery_sell_failed', sym, 'LONG', f'Venta bajo SL de {sym} sin ejecucion confirmada',
                level='CRITICAL', details={'price': price_now, 'sl': sl, 'quantity': qty},
                related_trade_id=pos.get('id'),
            )
            utils.send_alert(
                f'\U0001f6a8 URGENTE: {sym} bajo SL y la venta MARKET no se ejecuto. '
                'La posicion sigue abierta y sin OCO; se reintenta el proximo ciclo.'
            )
            return 'hold', price_now, 0
        pnl = trade_pnl.long_net_pnl(pos, fill_price, qty)
        return 'closed_sl', fill_price, pnl

    try:
        filters = BINANCE.get_spot_filters(sym)
        tick = filters.get('tick_size', 0.0001)
        qty, real_asset_balance = _adjust_spot_qty(sym, qty, price_now, filters)
        if qty <= 0:
            if residuals.handle_unprotectable_spot_residual(
                sym,
                _asset_from_symbol(sym),
                real_asset_balance,
                price_now,
                filters,
            ):
                pos['quantity'] = real_asset_balance
                pos['recovery_pending'] = True
                return 'hold', price_now, 0
            locked = _spot_locked_asset(sym)
            if locked is None or locked > 0:
                # Coins held by an open order (or unknown): never book a close.
                decision_timeline.record_protection_event(
                    'recovery_balance_locked', sym, 'LONG',
                    f'{sym} sin saldo libre pero con saldo bloqueado ({locked}); no se cierra',
                    level='CRITICAL', details={'locked': locked, 'free': real_asset_balance},
                    related_trade_id=pos.get('id'),
                )
                return 'hold', price_now, 0
            pos['quantity'] = 0.0
            pos['recovery_pending'] = False
            pos['already_closed'] = True
            return 'closed_manual', price_now, 0
        sl_r = utils.round_tick(sl, tick)
        tp_r = utils.round_tick(tp, tick)
        sl_limit_r = utils.round_tick(sl_r * 0.999, tick)
        oco_params = {
            'symbol':               sym,
            'side':                 'SELL',
            'quantity':             format_decimal_quantity(qty),
            'price':                str(tp_r),
            'stopPrice':            str(sl_r),
            'stopLimitPrice':       str(sl_limit_r),
            'stopLimitTimeInForce': 'GTC',
        }
        if residuals.handle_unprotectable_spot_residual(
            sym,
            _asset_from_symbol(sym),
            real_asset_balance,
            price_now,
            filters,
            oco_payload=oco_params,
        ):
            pos['quantity'] = qty
            pos['recovery_pending'] = True
            return 'hold', price_now, 0
        oco = order_idempotency.place_protective_oco(BINANCE, oco_params, tag='l')
        pos['oco_order_list_id'] = str(oco.get('orderListId', ''))
        pos['oco_order_ids']     = [str(o['orderId']) for o in oco.get('orders', [])]
        pos['quantity']          = qty
        pos['recovery_pending']  = False
        pos.pop('protection_warning', None)
        decision_timeline.record_protection_event(
            'recovery_success', sym, 'LONG', f'OCO recovery successful for {sym}',
            details=oco_params, related_trade_id=pos.get('id'),
        )
        cause = reason or 'OCO inicial falló'
        utils.send_alert(f'⚠️ {sym}: {cause}; recuperación automática exitosa. Protección restablecida.')
        return 'updated', price_now, 0
    except Exception as e:
        reason = str(e)
        if hasattr(e, 'code'):
            residuals.log_spot_oco_payload_notional(
                sym,
                locals().get('oco_params', {}),
                locals().get('filters', {}),
                context='spot OCO recovery rejected',
            )
            details = utils.log_binance_http_error('spot OCO recovery', sym, 'SELL', 'OCO', locals().get('oco_params', {}), e)
            reason = details.get('msg') or details.get('raw_body') or reason
        utils.send_alert(
            f'🚨 {sym} LONG sigue SIN OCO. Cantidad={qty}. Motivo Binance={reason}. '
            f'Acción requerida: revisar/cerrar o proteger manualmente.'
        )
        decision_timeline.record_protection_event(
            'recovery_failed', sym, 'LONG', f'{sym} LONG remains without OCO',
            level='CRITICAL', details={'reason': reason}, related_trade_id=pos.get('id'),
        )
        return 'hold', price_now, 0
