#!/usr/bin/env python3
"""Main cycle orchestration extracted from bot.py without changing behavior."""

import time
from datetime import datetime, timezone

import bot_state
import capital_manager
import config
import decision_timeline
import deploy_drain
import futures_reconciliation
import futures_residuals
import feature_registry
import fee_reconciliation
import funding_ledger
import logging
import entry_spot_recovery
import longs
import market
import operational_state
import partial_spot_long
from orchestration import position_lifecycle
import pre_entry_gate_observability
import preventive_futures_close
import preventive_spot_close
import rebalance
import shorts
from spot_recovery_lock import is_spot_long_recovery_pending, spot_long_recovery_kind
import utils


PREVENTIVE_BTC_RISE_CLOSE_SHORTS_EVENT = 'preventive_btc_rise:close_shorts'
PREVENTIVE_BTC_FALL_CLOSE_LONGS_EVENT = 'preventive_btc_fall:close_longs'
LONG_PAUSED_REASON = 'LONG entries paused by operator (audit S-05)'
SHORT_REGIME_PAUSED_REASON = 'SHORT entries only in bearish BTC while LONGs are paused (audit S-06)'


# A preventive episode ends when BTC is back inside the entry-pause band
# (|change_4h| < BTC_MOMENTUM_PAUSE_PCT), the point where entries in that
# direction stop being blocked by BTC momentum.
_PREVENTIVE_LABEL = {'short': 'SHORTS', 'long': 'LONGS'}


def _count_direction(positions, direction):
    return sum(1 for p in positions or [] if isinstance(p, dict) and p.get('direction') == direction)


def _episode_cleared(change_4h):
    # Entries pause on both sides while |change_4h| >= the pause threshold.
    return abs(change_4h) < abs(float(config.BTC_MOMENTUM_PAUSE_PCT))


def sync_preventive_telegram_alert(close_shorts, close_longs, message, positions=None, change_4h=None):
    """One alert when a preventive BTC episode closes positions, one when it ends.

    ``positions`` (when given) suppresses the alert while no position of that
    direction is open; the episode is then not started. While an episode is
    active nothing is sent again on any channel. ``change_4h`` (when given)
    ends the episode once BTC is back inside the entry-pause band and sends a
    single end notice. Without them the previous behavior applies.
    """
    sides = (
        (close_shorts, 'short', PREVENTIVE_BTC_RISE_CLOSE_SHORTS_EVENT),
        (close_longs, 'long', PREVENTIVE_BTC_FALL_CLOSE_LONGS_EVENT),
    )
    for active, direction, event_key in sides:
        if active:
            count = None if positions is None else _count_direction(positions, direction)
            if count == 0:
                continue
            if count is not None and utils.alert_episode_notified(event_key):
                continue  # already notified on every channel for this episode
            text = message if count is None else f'{message} ({count} abierta{"s" if count != 1 else ""})'
            utils.send_alert(text, event_key=event_key)
        elif change_4h is None:
            if positions is None:  # legacy call: rearm as before
                utils.rearm_telegram_alert_event(event_key)
        elif _episode_cleared(float(change_4h)) and utils.rearm_telegram_alert_event(event_key):
            utils.send_alert(
                f'✅ Terminó el cierre preventivo de {_PREVENTIVE_LABEL[direction]}: '
                f'BTC {float(change_4h):+.1f}% en {config.BTC_MOMENTUM_WINDOW_H}h, '
                f'ya no bloquea entradas por momentum')


def format_cycle_summary(long_count, max_longs, short_count, max_shorts,
                         spot_used, spot_total, futures_used, futures_total):
    return (
        f'\n💼 Longs: {long_count}/{max_longs} | Shorts: {short_count}/{max_shorts} | '
        f'Spot: ${spot_used:.2f}/${spot_total:.2f} | Futures: ${futures_used:.2f}/${futures_total:.2f}'
    )


def format_open_failure_alert(direction, symbol, message):
    return f'⚠️ FALLÓ apertura {str(direction).upper()} {symbol}: {message}'


def should_skip_lifecycle_after_residual_cleanup(pos):
    return bool((pos or {}).get('closed_by_residual_cleanup'))


class CycleRunner:
    def __init__(
        self,
        *,
        out_fn,
        analytics,
        binance,
        safe_log_open_fn,
        safe_log_close_fn,
        safe_log_decision_snapshot_fn,
        safe_persist_bot_state_fn,
        audit_orphans_fn,
        maybe_clean_dust_fn,
        check_partial_long_fn,
        check_partial_short_fn,
        handle_close_fn,
    ):
        self.out = out_fn
        self.analytics = analytics
        self.binance = binance
        self.safe_log_open = safe_log_open_fn
        self.safe_log_close = safe_log_close_fn
        self.safe_log_decision_snapshot = safe_log_decision_snapshot_fn
        self.safe_persist_bot_state = safe_persist_bot_state_fn
        self.audit_orphans = audit_orphans_fn
        self.maybe_clean_dust = maybe_clean_dust_fn
        self.check_partial_long = check_partial_long_fn
        self.check_partial_short = check_partial_short_fn
        self.handle_close = handle_close_fn

    def _reconcile_pending_spot_long(self, state, pos, cycle_id):
        kind = spot_long_recovery_kind(pos)
        if kind == 'PARTIAL_EXIT':
            result = partial_spot_long.reconcile_pending_partial_long_spot(self.binance, pos)
        elif kind in {'ENTRY_PROTECTION', 'ENTRY_EMERGENCY_EXIT'}:
            result = entry_spot_recovery.reconcile_pending_entry_spot_long(self.binance, pos)
        else:
            result = {'status': f'UNKNOWN_RECOVERY_TYPE:{kind}', 'confirmed_execution': False}
        if result.get('confirmed_execution'):
            position_lifecycle.finalize_confirmed_partial_long(pos, state, result, self.out, self.analytics)
        status = result.get('status', 'RECOVERY_UNKNOWN')
        self.out(f'🚨 {pos["symbol"]}: lifecycle Spot LONG diferido por recovery ({kind}: {status})')
        try:
            decision_timeline.record_event(
                'spot_long_recovery_deferred',
                f'{pos["symbol"]} lifecycle deferred pending partial SELL reconciliation',
                level='CRITICAL' if is_spot_long_recovery_pending(pos) else 'WARNING',
                category='PROTECTION', symbol=pos['symbol'], direction='LONG',
                related_trade_id=pos.get('id'), cycle_id=cycle_id,
                details={'kind': kind, 'status': status,
                         'recovery_pending': is_spot_long_recovery_pending(pos)},
            )
        except Exception:
            pass
        return result

    def _append_preventive_trade_log(self, state, pos, pnl):
        now = time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())
        if utils._test_log_write_blocked(config.TRADES_LOG, config.PRODUCTION_TRADES_LOG):
            return  # audit F-27: test processes never write the real log
        try:
            with open(config.TRADES_LOG, encoding='utf-8') as existing_log:
                trade_id = sum(1 for _ in existing_log) + 1
            with open(config.TRADES_LOG, 'a', encoding='utf-8') as stream:
                symbol = pos['symbol'].replace('USDT', '')
                stream.write(
                    f'{trade_id:3d}  | S {symbol}/USDT | {"PREVENTIVO":13} | '
                    f'{pnl:+.4f}    | ${state["total_pnl_usdt"]:.4f}   | {now}\n'
                )
        except Exception as exc:
            self.out(f'Log trade write failed: {exc}')

    def _handle_preventive_short(self, state, active_positions, pos):
        result = preventive_futures_close.attempt_preventive_short_close(self.binance, pos)
        status = result['status']
        symbol = pos['symbol']
        if result.get('confirmed_close'):
            fill_price = result['fill_price']
            pnl = result['pnl']
            self.out(f'  🔴 {symbol} short: cierre preventivo PnL={pnl:+.2f}')
            self.safe_log_close(pos, fill_price, 'PREVENTIVE_BTC_MOMENTUM', pnl)
            if pos in active_positions:
                active_positions.remove(pos)
            state['total_pnl_usdt'] = state.get('total_pnl_usdt', 0) + pnl
            state['daily_pnl_usdt'] = state.get('daily_pnl_usdt', 0) + pnl
            self._append_preventive_trade_log(state, pos, pnl)
            if result.get('cleanup_errors'):
                self.out(f'⚠️ {symbol}: cierre confirmado; cleanup de protecciones incompleto')
            return result, False

        if status == 'RESIDUAL_POSITION':
            pos['quantity'] = result['remaining_quantity']
        self.out(f'⚠️ {symbol}: cierre preventivo no finalizado ({status})')
        # Flat without attributable execution is intentionally handed to the
        # existing lifecycle so it can determine TP/SL/reconciliation cause.
        defer_normal_lifecycle = status not in {'ALREADY_FLAT', 'FLAT_UNATTRIBUTED'}
        return result, defer_normal_lifecycle

    def _handle_preventive_long_spot(self, state, active_positions, pos):
        result = preventive_spot_close.attempt_preventive_long_spot_close(self.binance, pos)
        status = result['status']
        symbol = pos['symbol']
        if result.get('confirmed_close'):
            fill_price = result['fill_price']
            pnl = result['pnl']
            self.out(f'  🔴 {symbol} long Spot: cierre preventivo PnL={pnl:+.2f}')
            self.safe_log_close(pos, fill_price, 'PREVENTIVE_BTC_MOMENTUM', pnl)
            if pos in active_positions:
                active_positions.remove(pos)
            state['total_pnl_usdt'] = state.get('total_pnl_usdt', 0) + pnl
            state['daily_pnl_usdt'] = state.get('daily_pnl_usdt', 0) + pnl
            self._append_preventive_trade_log(state, pos, pnl)
            return result, False

        self.out(f'⚠️ {symbol}: cierre preventivo LONG Spot no finalizado ({status})')
        # Every unconfirmed outcome remains local and skips normal lifecycle for
        # this cycle. A later cycle can recover protection or reconcile safely.
        return result, True

    def run(self):
        cycle_id = f'cycle_{int(time.time())}'
        state = utils.load_state()
        cycle_started_epoch = time.time()
        cycle_started_at = datetime.fromtimestamp(cycle_started_epoch, timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        positions_before = len(state.get("positions", []))
        try:
            decision_timeline.record_cycle_start(cycle_id=cycle_id, details={'positions': len(state.get('positions', []))})
        except Exception:
            pass

        # ── Migrar cooldown_symbols de lista a dict si es necesario ─────────────
        if isinstance(state.get('cooldown_symbols'), list):
            state['cooldown_symbols'] = {s: 0 for s in state['cooldown_symbols']}

        # ── Reset diario ─────────────────────────────────────────────────────────
        today = time.strftime('%Y-%m-%d', time.gmtime())
        if state.get('pnl_date') != today:
            if state.get('status') == 'paused':
                state['status'] = 'active'
                self.out('✅ Nuevo día — bot reactivado.')
            state['pnl_date']            = today
            state['daily_pnl_usdt']      = 0.0
            spot_free = self.binance.get_usdt_spot()
            spot_in_pos = sum(
                p['entry_price'] * p['quantity']
                for p in state.get('positions', []) if p['direction'] == 'long'
            )
            state['daily_start_capital'] = spot_free + spot_in_pos + self.binance.get_total_futures()
            state['consec_sl']           = 0

        # ── Auditoría: activos huérfanos ─────────────────────────────────────────
        self.audit_orphans(state)

        # ── Revisión blacklist dinámica (cada 6h) ────────────────────────────────
        last_bl_review = state.get('last_bl_review', 0)
        if time.time() - last_bl_review > 21600:  # 6 horas
            rehabilitated = market.review_dynamic_blacklist(state.get('sl_history_by_symbol'))
            if rehabilitated:
                self.out(f'✅ Rehabilitados desde blacklist: {", ".join(rehabilitated)}')
            state['last_bl_review'] = int(time.time())

        risk_paused = False
        # ── Pausa global ─────────────────────────────────────────────────────────
        if state.get('status') == 'paused':
            self.out(f'⏸️ Bot pausado (límite diario). PnL hoy: {state.get("daily_pnl_usdt", 0):+.4f} USDT')
            operational_state.transition("PAUSED_RISK", state.get("pause_reason") or "RISK_PAUSE", cycle_id=cycle_id, expected_until=state.get("pause_until"), blocking_new_entries=True)
            if not state.get('positions'):
                self.safe_persist_bot_state(state, system_health='WARNING')
                utils.save_state(state)
                return
            # Open positions are still managed during a risk pause (audit F-04):
            # exits, trailing and preventive closes run; entries and rebalance don't.
            risk_paused = True

        # ── Circuit breaker: pausa 24h si ≥4 SLs consecutivos ─────────────────────
        # Unreachable during an active pause before F-04; keep it that way.
        if not risk_paused and state.get('consec_sl', 0) >= 4:
            pause_started_at = int(time.time())
            pause_until = pause_started_at + 86400
            state['status'] = 'paused'
            state['pause_until'] = pause_until  # 24h
            state['pause_started_at'] = pause_started_at
            state['pause_reason'] = 'daily_stop_loss_limit'
            state['pause_duration_hours'] = 24
            state['pause_sl_count'] = state.get('consec_sl', 0)
            self.out('⛔ Circuit breaker: 4 SLs consecutivos → bot pausado por 24h')
            utils.send_alert('⛔ Bot pausado por circuit breaker: 4 SLs consecutivos')
            try:
                decision_timeline.record_event(
                    'circuit_breaker_pause_started',
                    'Bot paused for 24h after daily SL limit',
                    category='RISK',
                    level='WARNING',
                    cycle_id=cycle_id,
                    details={
                        'event_type': 'CIRCUIT_BREAKER',
                        'reason': 'daily_stop_loss_limit',
                        'pause_started_at': datetime.fromtimestamp(pause_started_at, timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z'),
                        'pause_until': datetime.fromtimestamp(pause_until, timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z'),
                        'duration_hours': 24,
                        'sl_count': state.get('consec_sl', 0),
                        'consec_sl': state.get('consec_sl', 0),
                        'status': state.get('status'),
                    },
                )
            except Exception:
                pass
            operational_state.transition("PAUSED_RISK", state.get("pause_reason") or "RISK_PAUSE", cycle_id=cycle_id, expected_until=state.get("pause_until"), blocking_new_entries=True)
            if not state.get('positions'):
                self.safe_persist_bot_state(state, system_health='WARNING')
                utils.save_state(state)
                return
            # Open positions are still managed during a risk pause (audit F-04):
            # exits, trailing and preventive closes run; entries and rebalance don't.
            risk_paused = True

        # ── Verificar si pausa por circuit breaker ya expiró ───────────────────────
        pause_until = state.get('pause_until', 0)
        if risk_paused:
            pass  # already paused this cycle; expiry is only evaluated when not paused (pre-F-04 semantics)
        elif pause_until > 0 and int(time.time()) < pause_until:
            remaining_h = (pause_until - int(time.time())) / 3600
            self.out(f'⏸️ Bot pausado (circuit breaker). Restan {remaining_h:.1f}h')
            operational_state.transition("PAUSED_RISK", state.get("pause_reason") or "RISK_PAUSE", cycle_id=cycle_id, expected_until=state.get("pause_until"), blocking_new_entries=True)
            if not state.get('positions'):
                self.safe_persist_bot_state(state, system_health='WARNING')
                utils.save_state(state)
                return
            # Open positions are still managed during a risk pause (audit F-04):
            # exits, trailing and preventive closes run; entries and rebalance don't.
            risk_paused = True
        elif pause_until > 0 and int(time.time()) >= pause_until:
            # Pausa expiró, reactivar
            state['status'] = 'active'
            state['pause_until'] = 0
            state['consec_sl'] = 0
            self.out('✅ Circuit breaker expirado → bot reactivado')
            utils.save_state(state)

        # ── Máximo de posiciones abiertas simultáneas ──────────────────────────────
        # Máximo total de posiciones (config.MAX_OPEN_POSITIONS): se aplica más
        # abajo, con el conteo posterior a los cierres del ciclo (audit S-04).
        active_positions = state.get('positions', [])

        # ── Contexto de mercado (una sola vez) ───────────────────────────────────
        btc_ctx = market.get_btc_context()
        # A failed BTC read returns placeholder 'neutral' values; never trade or
        # rebalance on them (audit F-08). Open positions are still managed.
        btc_unavailable = bool(btc_ctx.get('error'))
        if btc_unavailable:
            self.out(f'Contexto BTC no disponible ({btc_ctx.get("error")}); sin entradas ni rebalance este ciclo')
            try:
                decision_timeline.record_event(
                    'btc_context_unavailable', 'BTC context unavailable; entries and rebalance skipped',
                    category='MARKET', level='WARNING', cycle_id=cycle_id,
                    details={'error': str(btc_ctx.get('error'))[:200]},
                )
            except Exception:
                pass
        trend   = btc_ctx['trend']
        chg4h   = btc_ctx['change_4h']
        force   = btc_ctx.get('force_mode')

        ctx_emoji = '🟢' if trend == 'bullish' else ('🔴' if trend == 'bearish' else '🟡')
        self.out(f'{ctx_emoji} Contexto BTC: {trend.upper()} | Precio: ${btc_ctx["btc_price"]:.0f} | 4h: {chg4h:+.2f}%')
        try:
            decision_timeline.record_event(
                'market_context',
                f'BTC {trend} 4h {chg4h:+.2f}%',
                category='MARKET',
                cycle_id=cycle_id,
                details=btc_ctx,
            )
        except Exception:
            pass
        if force:
            self.out(f'⚡ Modo forzado: {force}')

        # ── Rebalanceo de capital según contexto ─────────────────────────────────
        if not risk_paused and not btc_unavailable:
            rb_ok, rb_msg = rebalance.rebalance(state, btc_ctx)
            if rb_ok:
                self.out(rb_msg)
                utils.send_alert(utils.format_rebalance_alert(rb_msg))

        # ── 1. GESTIONAR posiciones activas ──────────────────────────────────────
        # ── 1a. Cierre preventivo por momentum extremo de BTC ─────────────────────
        close_shorts, close_longs, close_reason = market.check_btc_momentum_close(btc_ctx)
        preventive_deferred_positions = set()
        recovery_deferred_positions = set()
        for pos in active_positions:
            if is_spot_long_recovery_pending(pos):
                self._reconcile_pending_spot_long(state, pos, cycle_id)
                recovery_deferred_positions.add(id(pos))
        # Count only positions the preventive close can act on; without BTC data
        # (error placeholder reports change_4h=0) never rearm the episode.
        sync_preventive_telegram_alert(
            close_shorts, close_longs, close_reason,
            positions=[p for p in active_positions if id(p) not in recovery_deferred_positions],
            change_4h=None if btc_unavailable else (btc_ctx or {}).get('change_4h'))
        if close_shorts or close_longs:
            self.out(f'🚨 {close_reason}')

            # Cerrar posiciones afectadas
            for pos in active_positions[:]:
                if id(pos) in recovery_deferred_positions:
                    continue
                direction = pos['direction']
                sym = pos['symbol']

                should_close = (direction == 'short' and close_shorts) or (direction == 'long' and close_longs)
                if should_close:
                    if direction == 'short':
                        _, defer_normal = self._handle_preventive_short(state, active_positions, pos)
                        if defer_normal:
                            preventive_deferred_positions.add(id(pos))
                        continue

                    _, defer_normal = self._handle_preventive_long_spot(state, active_positions, pos)
                    if defer_normal:
                        preventive_deferred_positions.add(id(pos))

            # Recargar lista después de cierres
            active_positions = state.get('positions', [])

        # ── 1b. Gestión normal de posiciones restantes ────────────────────────────
        positions_to_keep = []
        position_prices = {}

        for pos in active_positions:
            direction = pos['direction']
            sym       = pos['symbol']

            if id(pos) in preventive_deferred_positions or id(pos) in recovery_deferred_positions:
                positions_to_keep.append(pos)
                continue

            if direction == 'long':
                # Chequear take profit parcial antes de la gestión normal
                self.check_partial_long(pos, state)
                if is_spot_long_recovery_pending(pos):
                    self.out(f'🚨 {sym}: partial ambiguo; lifecycle normal diferido')
                    positions_to_keep.append(pos)
                    continue
                action, price_close, pnl = longs.manage_long(pos, state)
            else:
                self.check_partial_short(pos, state)
                if should_skip_lifecycle_after_residual_cleanup(pos):
                    # The rest of the SHORT was closed with the partial: book it
                    # like any other close (audit F-40).
                    self.handle_close(state, pos, 'closed_residual', pos.get('residual_close_price'),
                                      pos.get('residual_close_pnl') or 0.0, btc_ctx)
                    continue
                action, price_close, pnl = shorts.manage_short(pos, state)

            if price_close is not None:
                position_prices[sym] = price_close

            if action in ('closed_tp', 'closed_sl', 'closed_manual'):
                self.handle_close(state, pos, action, price_close, pnl, btc_ctx)
            elif action == 'updated':
                self.out(f'🔄 {direction.upper()} {sym} actualizado (trailing stop)')
                utils.send_alert(f'⚠️ {direction.upper()} {sym} actualizado: protección/trailing restablecido.')
                positions_to_keep.append(pos)
            else:
                # hold — mostrar estado
                if direction == 'short':
                    upnl = (pos['entry_price'] - price_close) * pos['quantity']
                    sl_dist = (pos['sl'] - price_close) / price_close * 100
                    self.out(f'  📉 {sym}: ${price_close:.4f} | uPnL: {upnl:+.4f} | SL dist: {sl_dist:.2f}%')
                else:
                    upnl = (price_close - pos['entry_price']) * pos['quantity']
                    self.out(f'  📈 {sym}: ${price_close:.4f} | uPnL: {upnl:+.4f}')
                positions_to_keep.append(pos)

        state['positions'] = positions_to_keep

        if risk_paused or state.get('status') == 'paused':
            operational_state.transition("PAUSED_RISK", state.get("pause_reason") or "RISK_PAUSE", cycle_id=cycle_id, expected_until=state.get("pause_until"), blocking_new_entries=True)
            self.safe_persist_bot_state(state, btc_ctx=btc_ctx, system_health='WARNING')
            utils.save_state(state)
            return

        # ── 2. EVALUAR nuevas entradas ────────────────────────────────────────────
        active_symbols = {p['symbol'] for p in positions_to_keep}
        cooldowns      = utils.get_active_cooldowns(state)
        excluded       = active_symbols | cooldowns
        long_count     = sum(1 for p in positions_to_keep if p['direction'] == 'long')
        short_count    = sum(1 for p in positions_to_keep if p['direction'] == 'short')
        spot_free      = self.binance.get_usdt_spot()
        spot_in_positions = sum(
            p['entry_price'] * p['quantity']
            for p in positions_to_keep if p['direction'] == 'long'
        )
        spot_total_capital = spot_free + spot_in_positions
        fut_free       = self.binance.get_usdt_futures()
        max_longs      = utils.get_max_long_positions(spot_total_capital)
        max_shorts     = utils.get_max_short_positions(fut_free)

        if long_count >= max_longs:
            self.out(f'CAPACITY LIMIT REJECT: longs {long_count}/{max_longs}')
            try:
                decision_timeline.record_event(
                    'capacity_reject',
                    f'Long entries blocked: {long_count}/{max_longs}',
                    level='WARNING',
                    category='RISK',
                    cycle_id=cycle_id,
                    details={'direction': 'long', 'count': long_count, 'max': max_longs},
                )
            except Exception:
                pass
            if long_count > max_longs:
                self.out(f'Sobrecapacidad actual: Longs {long_count}/{max_longs}. No se abrirán nuevos longs hasta normalizar.')
        if short_count >= max_shorts:
            self.out(f'CAPACITY LIMIT REJECT: shorts {short_count}/{max_shorts}')
            try:
                decision_timeline.record_event(
                    'capacity_reject',
                    f'Short entries blocked: {short_count}/{max_shorts}',
                    level='WARNING',
                    category='RISK',
                    cycle_id=cycle_id,
                    details={'direction': 'short', 'count': short_count, 'max': max_shorts},
                )
            except Exception:
                pass
            if short_count > max_shorts:
                self.out(f'Sobrecapacidad actual: Shorts {short_count}/{max_shorts}. No se abrirán nuevos shorts hasta normalizar.')

        # Mostrar cooldowns activos si hay
        if cooldowns:
            cd_info = state.get('cooldown_symbols', {})
            now = int(time.time())
            cd_strs = []
            for sym in cooldowns:
                expiry = cd_info.get(sym, 0) if isinstance(cd_info, dict) else 0
                rem_h  = max(0, (expiry - now) / 3600) if expiry else 0
                cd_strs.append(f'{sym}({rem_h:.1f}h)')
            self.out(f'⏳ Cooldown: {", ".join(cd_strs)}')

        # ── Pausa post-SL: saltar entradas por 2 ciclos ───────────────────────────
        skip_cycles = state.get('skip_next_cycles', 0)
        if skip_cycles > 0:
            state['skip_next_cycles'] = skip_cycles - 1
            self.out(f'⏸️ Pausa post-SL: saltando ciclo de entradas ({skip_cycles} restantes)')
            # No retornar — igual gestionar posiciones existentes, solo no abrir nuevas
            skip_new_entries = True
        else:
            skip_new_entries = False

        # Deploy pendiente: no abrir posiciones nuevas para que el bot quede sin
        # exposición y el deploy automático pueda avanzar. Las posiciones abiertas
        # se siguen gestionando normalmente.
        if btc_unavailable:
            skip_new_entries = True

        drain = deploy_drain.drain_status()
        if drain['active']:
            skip_new_entries = True
            self.out('Deploy pendiente: sin entradas nuevas hasta cerrar las posiciones abiertas')
            try:
                decision_timeline.record_event(
                    'deploy_drain_skip_entries',
                    'New entries skipped while a deploy waits for zero exposure',
                    category='RISK', level='INFO', cycle_id=cycle_id,
                    details={'age_seconds': drain['age_seconds']},
                )
            except Exception:
                pass

        market.reset_decision_candidates()

        # ── 2a. LONGS ─────────────────────────────────────────────────────────────
        if len(state.get('positions', [])) >= config.MAX_OPEN_POSITIONS:
            # Total limit across longs and shorts (audit S-04): counted after this
            # cycle's closes; open positions keep being managed.
            skip_new_entries = True
            self.out(f'⏸️ Límite total de posiciones ({config.MAX_OPEN_POSITIONS}): sin entradas nuevas')

        if long_count < max_longs and force != 'short_only' and not skip_new_entries:
            best_long, descarte_long = market.scan_longs(btc_ctx, excluded_symbols=excluded)
            utils.log_analysis('long', best_long, descarte_long)

            if best_long and getattr(config, 'LONG_ENTRIES_PAUSED', False):
                # Operator pause (audit S-05): record the signal that would have
                # been taken so its counterfactual can be measured, open nothing.
                self.out(f'⏸️ LONG pausado por el operador: {best_long["symbol"]} score={best_long["score"]} (no se abre)')
                market.mark_accepted_decision_rejected('long', best_long.get('symbol'), LONG_PAUSED_REASON)
                try:
                    decision_timeline.record_signal_rejected(
                        best_long.get('symbol'), 'LONG', LONG_PAUSED_REASON,
                        cycle_id=cycle_id, details=best_long,
                    )
                except Exception:
                    pass
            elif best_long:
                self.out(f'🔍 Candidato LONG: {best_long["symbol"]} score={best_long["score"]} RSI={best_long["rsi"]:.0f} reasons={best_long["reasons"]}')
                try:
                    decision_timeline.record_signal_evaluated(
                        best_long.get('symbol'), 'LONG', 'LONG signal accepted for open attempt',
                        cycle_id=cycle_id, details=best_long,
                    )
                except Exception:
                    pass
                feature_registry.enrich_bot_context(best_long, state)
                gate_result = pre_entry_gate_observability.evaluate_and_record(
                    client=self.binance, local_state=state, bot_state=bot_state.load_bot_state({}),
                    side="LONG", symbol=best_long.get("symbol"), cycle_id=cycle_id,
                    reconciliation_status={"position_pending": state.get("position_reconciliation_pending")},
                    evidence_context={"mark_prices": position_prices},
                    context={"capacity": {"current": long_count, "operational_max": max_longs,
                                          "new_entries_allowed": long_count < max_longs}},
                )
                pos, msg = longs.open_long(best_long, state, max_longs=max_longs, pre_entry_gate_result=gate_result)
                pre_entry_gate_observability.record_entry_outcome(gate_result, pos, cycle_id=cycle_id)
                if pos:
                    state['positions'].append(pos)
                    # Persist the new position right away (audit F-05): a later
                    # error in this cycle must not lose track of real exposure.
                    utils.save_state(state)
                    self.safe_log_open(pos, best_long, btc_ctx, spot_total_capital)
                    self.out(msg)
                    if pos.get('protection_warning'):
                        utils.send_alert(f'⚠️ {pos["symbol"]}: {pos["protection_warning"]}. Reconciliación de protección pendiente.')
                    utils.send_alert(utils.format_trade_open_alert(pos, best_long, btc_ctx.get('trend')))
                else:
                    self.out(f'⚠️ LONG no abierto: {msg}')
                    utils.send_alert(format_open_failure_alert('LONG', best_long['symbol'], msg))
                    # Log detallado para debugging
                    logging.error(f'LONG fallido {best_long["symbol"]}: {msg}')
            else:
                motivo = descarte_long.get('MERCADO', 'sin candidatos válidos')
                try:
                    decision_timeline.record_signal_rejected('LONG_SCAN', 'LONG', motivo, cycle_id=cycle_id, details=descarte_long)
                except Exception:
                    pass
                # No mostrar en consola si es por modo direccional (ya está en config)
                if 'modo direccional' not in motivo:
                    self.out(f'🔍 LONG: sin entrada ({motivo})')

        # ── 2b. SHORTS ────────────────────────────────────────────────────────────
        futures_blocked, futures_block_reason = futures_residuals.has_unprotected_futures_risk()
        if state.get('futures_entries_blocked'):
            futures_blocked = True
            futures_block_reason = state.get('futures_entries_block_reason') or 'Futures unprotected position present'
        if futures_blocked:
            self.out(f'CAPACITY LIMIT REJECT: {futures_block_reason}')
            try:
                decision_timeline.record_signal_rejected(
                    'SHORT_SCAN',
                    'SHORT',
                    futures_block_reason,
                    cycle_id=cycle_id,
                    details={'source': 'futures_reconciliation'},
                )
            except Exception:
                pass
        if (
            not futures_blocked
            and short_count < max_shorts
            and force != 'long_only'
            and not skip_new_entries
            and len(state.get('positions', [])) < config.MAX_OPEN_POSITIONS  # S-04, after a new LONG
        ):
            excl_short = {p['symbol'] for p in state['positions']} | cooldowns
            best_short, descarte_short = market.scan_shorts(btc_ctx, excluded_symbols=excl_short)
            utils.log_analysis('short', best_short, descarte_short)

            if best_short and config.short_only_operation() and trend != 'bearish':
                # Operator decision (audit S-06): keep the signal so its
                # counterfactual can be measured, open nothing.
                self.out(f'⏸️ SHORT solo con BTC bajista: {best_short["symbol"]} score={best_short["score"]} (no se abre)')
                market.mark_accepted_decision_rejected('short', best_short.get('symbol'), SHORT_REGIME_PAUSED_REASON)
                try:
                    decision_timeline.record_signal_rejected(
                        best_short.get('symbol'), 'SHORT', SHORT_REGIME_PAUSED_REASON,
                        cycle_id=cycle_id, details=best_short,
                    )
                except Exception:
                    pass
            elif best_short:
                self.out(f'🔍 Candidato SHORT: {best_short["symbol"]} score={best_short["score"]} RSI={best_short["rsi"]:.0f} reasons={best_short["reasons"]}')
                try:
                    decision_timeline.record_signal_evaluated(
                        best_short.get('symbol'), 'SHORT', 'SHORT signal accepted for open attempt',
                        cycle_id=cycle_id, details=best_short,
                    )
                except Exception:
                    pass
                feature_registry.enrich_bot_context(best_short, state)
                gate_result = pre_entry_gate_observability.evaluate_and_record(
                    client=self.binance, local_state=state, bot_state=bot_state.load_bot_state({}),
                    side="SHORT", symbol=best_short.get("symbol"), cycle_id=cycle_id,
                    reconciliation_status={"position_pending": state.get("futures_entries_blocked")},
                    evidence_context={"mark_prices": position_prices},
                    context={"capacity": {"current": short_count, "operational_max": max_shorts,
                                          "new_entries_allowed": short_count < max_shorts}},
                )
                pos, msg = shorts.open_short(best_short, state, max_shorts=max_shorts, pre_entry_gate_result=gate_result)
                pre_entry_gate_observability.record_entry_outcome(gate_result, pos, cycle_id=cycle_id)
                if pos:
                    state['positions'].append(pos)
                    # Persist the new position right away (audit F-05): a later
                    # error in this cycle must not lose track of real exposure.
                    utils.save_state(state)
                    self.safe_log_open(pos, best_short, btc_ctx, fut_free)
                    self.out(msg)
                    utils.send_alert(utils.format_trade_open_alert(pos, best_short, btc_ctx.get('trend')))
                else:
                    self.out(f'⚠️ SHORT no abierto: {msg}')
                    utils.send_alert(format_open_failure_alert('SHORT', best_short['symbol'], msg))
                    # Log detallado para debugging
                    logging.error(f'SHORT fallido {best_short["symbol"]}: {msg}')
            else:
                motivo = descarte_short.get('MERCADO', 'sin candidatos válidos')
                try:
                    decision_timeline.record_signal_rejected('SHORT_SCAN', 'SHORT', motivo, cycle_id=cycle_id, details=descarte_short)
                except Exception:
                    pass
                # No mostrar en consola si es por modo direccional (ya está en config)
                if 'modo direccional' not in motivo:
                    self.out(f'🔍 SHORT: sin entrada ({motivo})')

        self.safe_log_decision_snapshot(btc_ctx, spot_total_capital, spot_free, fut_free)

        # ── Resumen ───────────────────────────────────────────────────────────────
        # Recalcular contadores reales (pueden haber cambiado si se abrio nueva posicion)
        long_count_final  = sum(1 for p in state['positions'] if p['direction'] == 'long')
        short_count_final = sum(1 for p in state['positions'] if p['direction'] == 'short')
        spot_bal  = self.binance.get_usdt_spot()
        # Total spot = USDT libre + valor de longs abiertos
        spot_in_positions = sum(
            p['entry_price'] * p['quantity']
            for p in state['positions'] if p['direction'] == 'long'
        )
        spot_total = round(spot_bal + spot_in_positions, 2)
        spot_used  = round(spot_in_positions, 2)
        fut_total, fut_avail, fut_margin = self.binance.get_futures_summary()
        futures_observability = {
            'futures_available_balance': fut_avail,
            'futures_position_margin': fut_margin,
        }
        try:
            futures_account = self.binance.futures_account()
            try:
                position_risk = self.binance.futures_position_risk()
            except Exception:
                position_risk = None
            futures_observability.update(bot_state.futures_observability_from_account(futures_account, position_risk))
            try:
                if isinstance(position_risk, list):
                    observed_positions = []
                    for position in position_risk:
                        if not isinstance(position, dict):
                            continue
                        try:
                            amount = float(position.get('positionAmt') or 0)
                        except (TypeError, ValueError):
                            amount = 0.0
                        if abs(amount) > 0:
                            observed_positions.append(position)
                else:
                    observed_positions = futures_observability.get('futures_positions') or []
                open_orders_by_symbol = futures_reconciliation.collect_open_orders(self.binance, observed_positions)
                reconciliation = futures_reconciliation.reconcile_observed_positions(
                    observed_positions,
                    state=state,
                    open_orders_by_symbol=open_orders_by_symbol,
                    alert_fn=utils.send_alert,
                    allowed_count=max_shorts,
                    position_margin_total=futures_observability.get('futures_position_margin'),
                )
                futures_observability['futures_reconciliation'] = reconciliation
                futures_observability['futures_reconciliation_summary'] = reconciliation.get('summary') or {}
                if futures_observability.get('futures_open_positions_count') and not reconciliation.get('summary', {}).get('observed_count'):
                    logging.warning('FUTURES RECONCILIATION MISMATCH observed_positions_missing')
            except Exception as e:
                self.out(f'Futures reconciliation warning: {e}')
        except Exception:
            pass
        # Valor nocional de posiciones short activas
        short_notional = sum(
            p['entry_price'] * p['quantity'] / p.get('leverage', config.FUTURES_LEVERAGE)
            for p in state['positions'] if p['direction'] == 'short'
        )
        try:
            short_count_observed = max(short_count_final, int(futures_observability.get('futures_open_positions_count')))
        except (TypeError, ValueError):
            short_count_observed = short_count_final
        futures_used_observed = futures_observability.get('futures_position_margin')
        if futures_used_observed is None:
            futures_used_observed = short_notional
        try:
            cap = capital_manager.snapshot(spot_total, fut_total)
            max_position_label = (
                f'{cap["max_position_percent"]:.2f}%'
                if cap.get('max_position_percent') is not None else 'off'
            )
            spot_max_op = capital_manager.max_margin_per_position(
                cap['spot_usable'], max_longs, cap['max_exposure_percent']
            )
            futures_max_op = capital_manager.max_margin_per_position(
                cap['futures_usable'], max_shorts, cap['max_exposure_percent']
            )
            self.out(
                f'Capital limits: Spot real ${cap["spot_real"]:.2f} usable ${cap["spot_usable"]:.2f} | '
                f'Futures real ${cap["futures_real"]:.2f} usable ${cap["futures_usable"]:.2f} | '
                f'Max op spot ${spot_max_op:.2f} futures ${futures_max_op:.2f} | '
                f'Max pos guardrail {max_position_label} | Max exposure {cap["max_exposure_percent"]:.2f}%'
            )
        except Exception as e:
            self.out(f'Capital limits: WARNING ({e})')
        bot_state_payload = None
        max_longs_console = max_longs
        max_shorts_console = max_shorts
        try:
            bot_state_payload = bot_state.build_bot_state(
                state=state,
                btc_ctx=btc_ctx,
                spot_real=spot_total,
                futures_real=fut_total,
                futures_observability=futures_observability,
                max_longs=max_longs,
                max_shorts=max_shorts,
                system_health='OK',
                bot_status='ONLINE',
            )
            position_state = bot_state_payload.get('positions') if isinstance(bot_state_payload.get('positions'), dict) else {}
            long_state = position_state.get('long') if isinstance(position_state.get('long'), dict) else {}
            short_state = position_state.get('short') if isinstance(position_state.get('short'), dict) else {}
            max_longs_console = long_state.get('max', max_longs)
            max_shorts_console = short_state.get('max', max_shorts)
        except Exception as e:
            self.out(f'BotState build warning: {e}')
        self.out(format_cycle_summary(
            long_count_final,
            max_longs_console,
            short_count_observed,
            max_shorts_console,
            spot_used,
            spot_total,
            futures_used_observed,
            fut_total,
        ))
        self.out(f'📊 PnL total: {state["total_pnl_usdt"]:+.4f} USDT | Hoy: {state["daily_pnl_usdt"]:+.4f} USDT')
        try:
            decision_timeline.record_cycle_end(
                cycle_id=cycle_id,
                message=f'Cycle summary: longs {long_count_final}/{max_longs_console}, shorts {short_count_observed}/{max_shorts_console}',
                details={
                    'longs': long_count_final,
                    'shorts': short_count_observed,
                    'max_longs': max_longs_console,
                    'max_shorts': max_shorts_console,
                    'spot_used': spot_used,
                    'spot_total': spot_total,
                    'futures_used': futures_used_observed,
                    'futures_total': fut_total,
                    'futures_available_balance': fut_avail,
                    'futures_position_margin': futures_observability.get('futures_position_margin'),
                    'pnl_total': state.get('total_pnl_usdt'),
                    'pnl_today': state.get('daily_pnl_usdt'),
                },
            )
        except Exception:
            pass
        gate_summary = state.get("_last_pre_entry_gate") if isinstance(state.get("_last_pre_entry_gate"), dict) else {}
        gate_status = str(gate_summary.get("status") or "")
        positions_after = len(state.get("positions", []))
        trades_opened = max(0, positions_after - positions_before)
        final_operational_state, final_reason = "IDLE_NO_SIGNAL", "NO_SIGNAL"
        if trades_opened:
            final_operational_state, final_reason = "RUNNING", "TRADE_OPENED"
        elif gate_status == "BLOCKED_CAPACITY" or (long_count_final >= max_longs and short_count_observed >= max_shorts):
            final_operational_state, final_reason = "BLOCKED_CAPACITY", "CAPACITY"
        elif gate_status in {"BLOCKED_RECONCILIATION_PENDING", "BLOCKED_ORPHAN_POSITION", "BLOCKED_POSITION_MISMATCH"}:
            final_operational_state, final_reason = "BLOCKED_RECONCILIATION", gate_status
        elif gate_status == "BLOCKED_EXCHANGE_STATE_UNKNOWN":
            final_operational_state, final_reason = "BLOCKED_EXCHANGE_UNKNOWN", gate_status
        elif drain.get("active"):
            # A deploy waits for zero exposure: entries are paused on purpose (audit F-25).
            # Reconciliation/exchange blocks above stay visible: they keep the drain from ending.
            final_operational_state, final_reason = "MAINTENANCE", "DEPLOY_DRAIN"
        completed_epoch = time.time()
        completed_at = datetime.fromtimestamp(completed_epoch, timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        transition_event = operational_state.transition(final_operational_state, final_reason, cycle_id=cycle_id, evidence={"gate_status": gate_status, "positions": positions_after}, blocking_new_entries=final_operational_state.startswith("BLOCKED") or final_reason == "DEPLOY_DRAIN")
        operational_state.cycle_completed(
            cycle_id=cycle_id, started_at=cycle_started_at, completed_at=completed_at,
            duration_ms=round((completed_epoch - cycle_started_epoch) * 1000, 3),
            operational_state=final_operational_state, reason_code=final_reason, regime=btc_ctx.get("trend"),
            candidates_seen=int(bool(locals().get("best_long"))) + int(bool(locals().get("best_short"))),
            candidates_accepted=trades_opened, orders_sent=None, trades_opened=trades_opened,
            trades_closed=None, positions_before=positions_before,
            positions_after=positions_after, blocking_reason=gate_status or None, error_count=0, warning_count=0,
        )
        heartbeat_event = operational_state.heartbeat(
            state=final_operational_state, cycle_id=cycle_id, last_successful_cycle_at=completed_at,
            last_exchange_observation_at=gate_summary.get("observed_at"), positions_managed=positions_after,
            positions_observed=short_count_observed, new_entries_allowed=final_operational_state not in {"PAUSED_RISK", "BLOCKED_RECONCILIATION", "BLOCKED_EXCHANGE_UNKNOWN", "MAINTENANCE"},
            pause_until=state.get("pause_until"), guardian_status=(bot_state_payload or {}).get("system", {}).get("guardian"),
            pre_entry_gate_mode=gate_summary.get("mode"),
        )
        previous_operational = state.get("_operational_summary") if isinstance(state.get("_operational_summary"), dict) else {}
        operational_since = (transition_event or {}).get("started_at") or previous_operational.get("since") or completed_at
        last_heartbeat = (heartbeat_event or {}).get("observed_at") or previous_operational.get("last_heartbeat")
        state["_operational_summary"] = {"state": final_operational_state, "reason": final_reason, "since": operational_since, "last_heartbeat": last_heartbeat, "last_successful_cycle": completed_at, "last_event": "cycle_completed", "unexplained_gap_count_recent": previous_operational.get("unexplained_gap_count_recent", 0), "last_unexplained_gap": previous_operational.get("last_unexplained_gap")}
        if isinstance(bot_state_payload, dict):
            bot_state_payload["operational_state"] = final_operational_state
            bot_state_payload["operational_reason"] = final_reason
            bot_state_payload["operational_state_since"] = operational_since
            bot_state_payload["last_operational_heartbeat"] = last_heartbeat
            bot_state_payload["last_successful_cycle"] = completed_at
            bot_state_payload["timeline_operational_last_event"] = "cycle_completed"
            bot_state_payload["unexplained_gap_count_recent"] = previous_operational.get("unexplained_gap_count_recent", 0)
            bot_state_payload["last_unexplained_gap"] = previous_operational.get("last_unexplained_gap")
        if bot_state_payload is not None:
            try:
                bot_state.persist_bot_state(bot_state_payload)
            except Exception as e:
                self.out(f'BotState write warning: {e}')
        else:
            self.safe_persist_bot_state(
                state,
                btc_ctx=btc_ctx,
                spot_real=spot_total,
                futures_real=fut_total,
                max_longs=max_longs,
                max_shorts=max_shorts,
                system_health='OK',
            )

        # ── Limpieza semanal de polvo ─────────────────────────────────────────────────────
        if not any(is_spot_long_recovery_pending(pos) for pos in state.get('positions', [])):
            self.maybe_clean_dust(state)

        utils.save_state(state)

        # ── Conciliación de comisiones reales (solo lectura en Binance; no toca el estado) ──
        # Después de guardar el estado y con presupuesto de tiempo propio.
        if not getattr(config, 'DRY_RUN', False):
            try:
                for rec in fee_reconciliation.run(self.binance):
                    if rec['status'] == fee_reconciliation.STATUS_RECONCILED:
                        detail = f"estimado {rec['estimated_pnl']:+.4f} real {rec['exchange_pnl']:+.4f}"
                    else:
                        detail = rec.get('reason', '')
                    self.out(f"🧾 Conciliado {rec['trade_id']}: {rec['status']} {detail}")
            except Exception as e:
                logging.warning('fee reconciliation skipped: %s', type(e).__name__)
            # Funding de Futures al ledger de capital (una vez por hora, solo lectura en Binance).
            try:
                funding_ledger.sync(self.binance)
            except Exception as e:
                logging.warning('funding ledger skipped: %s', type(e).__name__)


        # ── Helpers internos ──────────────────────────────────────────────────────────
