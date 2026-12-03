#!/usr/bin/env python3
"""One-off, operator-authorized close of the stuck BNBUSDT long (audit F-24).

Authorized by the operator on 2026-12-03 ("sí, vendé BNB"). Context:
long_BNBUSDT_1796142975 executed its partial SELL (0.017 @ 566.12, order
13132376373) but v1.7 could not account for the fee charged in BNB, so it
stayed locked in recovery with no OCO on the exchange. Its post-partial stop
(563.75) was already above the market, so the strategy would have closed it.

Run from the active release as the bot user:
    cd /opt/binancebot/current && PYTHONPATH=trading .venv/bin/python <this> [--execute]
Without --execute it only verifies preconditions and prints the plan.

Safety: holds the bot lock (no cycle or Guardian runs meanwhile), re-checks
every precondition, backs up state.json, sends one MARKET SELL with a
deterministic client id, never resends, and touches state only after the
exchange confirms the order FILLED for the exact quantity.
"""
import json
import os
import shutil
import sys
import time
from decimal import Decimal as D

import binance_client
import config
import utils
from analytics import AnalyticsLogger

TRADE_ID = 'long_BNBUSDT_1796142975'
SYMBOL = 'BNBUSDT'
QTY = D('0.017')
PARTIAL_PRICE = D('566.12')        # order 13132376373
PARTIAL_FEE_BNB = D('0.00001275')
ENTRY_FEE_BNB = D('0.0000255')     # order 13131592185
CLIENT_ID = 'oneoff_bnbfix_20261203'
BACKUP_DIR = '/home/binancebot/backups'


def log(*parts):
    print('[BNBFIX]', *parts, flush=True)


def main():
    execute = '--execute' in sys.argv
    client = binance_client.get_default_client()

    lock = None
    for _ in range(60):
        lock = utils.acquire_lock()
        if lock:
            break
        time.sleep(5)
    if not lock:
        log('RESULT=BLOCKED_LOCK_NOT_ACQUIRED')
        return 3
    try:
        state = utils.load_state()
        pos = next((p for p in state.get('positions', []) if p.get('id') == TRADE_ID), None)
        if pos is None:
            log('RESULT=BLOCKED_POSITION_NOT_FOUND')
            return 3
        if pos.get('recovery_pending') is not True:
            log('RESULT=BLOCKED_NOT_IN_RECOVERY', pos.get('recovery_pending'))
            return 3
        open_orders = client.spot_signed('GET', '/api/v3/openOrders', {'symbol': SYMBOL})
        if open_orders:
            log('RESULT=BLOCKED_OPEN_ORDERS', len(open_orders))
            return 3
        account = client.spot_signed('GET', '/api/v3/account', {})
        bnb = next((b for b in account.get('balances', []) if b.get('asset') == 'BNB'), None)
        free = D(bnb['free']) if bnb else D('0')
        if free < QTY:
            log('RESULT=BLOCKED_INSUFFICIENT_BNB', free)
            return 3
        try:
            client.spot_signed('GET', '/api/v3/order', {'symbol': SYMBOL, 'origClientOrderId': CLIENT_ID})
            log('RESULT=BLOCKED_CLIENT_ID_ALREADY_USED')
            return 3
        except Exception:
            pass  # expected: -2013, the one-off order has not been sent
        price = D(str(client.get_spot_price(SYMBOL)))
        entry = D(str(pos['entry_price']))
        log('PLAN', json.dumps({
            'trade_id': TRADE_ID, 'sell_qty': str(QTY), 'bnb_free': str(free),
            'price_now': str(price), 'entry': str(entry), 'state_quantity': pos.get('quantity'),
            'execute': execute,
        }))
        if not execute:
            log('RESULT=DRY_RUN_OK')
            return 0

        os.makedirs(BACKUP_DIR, exist_ok=True)
        backup = os.path.join(BACKUP_DIR, f'state-before-bnbfix-{int(time.time())}.json')
        shutil.copy2(config.STATE_FILE, backup)
        log('BACKUP', backup)

        try:
            client.spot_signed('POST', '/api/v3/order', {
                'symbol': SYMBOL, 'side': 'SELL', 'type': 'MARKET',
                'quantity': '0.017', 'newClientOrderId': CLIENT_ID,
            })
        except Exception as exc:
            log('POST_ERROR', type(exc).__name__, str(exc)[:200])

        order = None
        for _ in range(6):
            time.sleep(2)
            try:
                order = client.spot_signed('GET', '/api/v3/order', {'symbol': SYMBOL, 'origClientOrderId': CLIENT_ID})
            except Exception as exc:
                log('LOOKUP_ERROR', type(exc).__name__)
                continue
            if str(order.get('status')).upper() in ('FILLED', 'CANCELED', 'EXPIRED', 'REJECTED'):
                break
        if not order or str(order.get('status')).upper() != 'FILLED' or D(order['executedQty']) != QTY:
            log('RESULT=NOT_CONFIRMED_STATE_UNTOUCHED', json.dumps(order or {}, default=str)[:500])
            return 2

        fill = D(order['cummulativeQuoteQty']) / D(order['executedQty'])
        trades = client.spot_signed('GET', '/api/v3/myTrades', {'symbol': SYMBOL, 'orderId': order['orderId']})
        final_fee_bnb = sum((D(t['commission']) for t in trades if t.get('commissionAsset') == 'BNB'), D('0'))
        gross = (PARTIAL_PRICE - entry) * QTY + (fill - entry) * QTY
        fees_usdt = (ENTRY_FEE_BNB + PARTIAL_FEE_BNB + final_fee_bnb) * fill
        net = gross - fees_usdt

        state = utils.load_state()
        before = len(state.get('positions', []))
        state['positions'] = [p for p in state.get('positions', []) if p.get('id') != TRADE_ID]
        if len(state['positions']) != before - 1:
            log('RESULT=STATE_CHANGED_UNEXPECTEDLY_SOLD_NOT_RECORDED', before)
            return 2
        state['trade_count'] = state.get('trade_count', 0) + 1
        state['total_pnl_usdt'] = round(state.get('total_pnl_usdt', 0) + float(net), 4)
        state['daily_pnl_usdt'] = round(state.get('daily_pnl_usdt', 0) + float(net), 4)
        utils.save_state(state)
        AnalyticsLogger().log_trade_close(
            trade_id=TRADE_ID, symbol=SYMBOL, side='LONG',
            entry_time=pos.get('entry_time'), entry_price=float(entry),
            exit_price=float(fill), exit_reason='OPERATOR_RECOVERY_CLOSE', pnl_usdt=float(net),
            correction_reference='audit F-24', partial_exit_price=float(PARTIAL_PRICE),
            exit_order_id=str(order['orderId']), client_order_id=CLIENT_ID,
        )
        log('RESULT=CLOSED', json.dumps({
            'fill': str(fill), 'gross_usdt': str(gross), 'fees_usdt': str(fees_usdt),
            'net_usdt': str(net), 'order_id': order['orderId'], 'positions_left': len(state['positions']),
        }))
        return 0
    finally:
        utils.release_lock(lock)


if __name__ == '__main__':
    sys.exit(main())
