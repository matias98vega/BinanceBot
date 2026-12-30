#!/usr/bin/env python3
"""Historical BinanceBot version metadata.

This module is read-only metadata. It does not change trading behavior or
historical files; it only helps classify data by the bot capabilities and known
limitations that existed when records were produced.
"""
import os
from datetime import datetime, timezone


TRADING_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(TRADING_DIR)
VERSION_FILE = os.path.join(PROJECT_DIR, 'VERSION')
SCHEMA_VERSION = 1
BOT_VERSION = os.environ.get('BOT_VERSION') or 'v1.19-short-only-capital'
STRATEGY_VERSION = os.environ.get('STRATEGY_VERSION') or 'current'
DATA_SCHEMA_VERSION = os.environ.get('DATA_SCHEMA_VERSION') or 'v1'
VERSION_FIELDS = ('bot_version', 'strategy_version', 'data_schema_version')

UNKNOWN_VERSION = 'unknown'
UNKNOWN_RELIABILITY = 'unknown'


VERSION_HISTORY = [
    {
        'version': 'legacy-pre-history',
        'label': 'Legacy pre-history tracking',
        'started_at': None,
        'ended_at': '2026-06-01T00:00:00Z',
        'capabilities': [
            'Long Spot and Short Futures operation existed in earlier form',
            'Basic analytics and snapshots existed but version metadata was incomplete',
        ],
        'known_bugs': [
            'Historical records may miss bot_version or strategy_version',
            'Partial closes may not always link cleanly to base trade ids',
        ],
        'limitations': [
            'Data reliability must be judged with audit_data_quality.py before use',
            'Do not assume all records have enough context for learning datasets',
        ],
        'fixes': [],
        'data_policy': 'exclude_or_review',
        'confidence': 'low',
    },
    {
        'version': 'v1.0-alpha',
        'label': 'Alpha modular bot',
        'started_at': '2026-06-01T00:00:00Z',
        'ended_at': '2026-07-08T00:00:00Z',
        'capabilities': [
            'Modular cycle with Spot Long and Futures Short flows',
            'Guardian, rebalance, capital manager, Telegram and dashboard observability',
            'History, Feature Store, Timeline, Analytics, Insights and Trade Inspector',
            'Capital Ledger and Capital Accounting infrastructure',
            'Data quality auditor for runtime and historical JSON/JSONL files',
        ],
        'known_bugs': [
            'Earlier alpha records may predate Futures Reconciliation',
            'Earlier alpha Telegram Stats may have treated total_limit gap as trading PnL',
            'Earlier alpha Home/Stats may have used inconsistent PnL sources',
            'Earlier alpha Spot residual OCO recovery may have attempted OCO below NOTIONAL',
            'Known historical debt remains around short_WLDUSDT_1782763085',
        ],
        'limitations': [
            'VERSION is still coarse and does not yet identify every fix as a formal release',
            'Some historical records may need future dry-run repair reports before ML use',
        ],
        'fixes': [
            'Futures Reconciliation observability for exchange-vs-state desync',
            'Spot residual classification for OCO payload below min notional',
            'Telegram Home/Stats PnL source aligned to bot_state.pnl',
            'Capital metrics stopped using total_limit as invested-capital baseline',
        ],
        'data_policy': 'usable_with_audit_flags',
        'confidence': 'medium',
    },
    {
        'version': 'v1.1-observability-hardening',
        'label': 'Runtime metadata and observability hardening',
        'started_at': '2026-07-08T00:00:00Z',
        'ended_at': '2026-07-12T00:00:00Z',
        'capabilities': [
            'New runtime records carry bot_version, strategy_version and data_schema_version',
            'Telegram System/Diagnostics exposes runtime version metadata',
            'Data quality auditor groups records by bot version where metadata exists',
            'repair_data_quality.py can preview auditable version backfill in dry-run mode',
        ],
        'known_bugs': [
            'Historical records before runtime metadata may still be missing bot_version',
            'Known historical debt remains around short_WLDUSDT_1782763085',
        ],
        'limitations': [
            'Version backfill is diagnostic only; no historical rewrite is enabled',
            'Timestamp-based inference has lower confidence than explicit runtime metadata',
        ],
        'fixes': [
            'Runtime version metadata added to new bot state, trade, feature, timeline and status records',
        ],
        'data_policy': 'trusted_if_auditor_clean',
        'confidence': 'high',
    },
    {
        'version': 'v1.2-sizing-v2',
        'label': 'Sizing v2 capital exposure model',
        'started_at': '2026-07-12T00:00:00Z',
        'ended_at': '2026-07-25T00:00:00Z',
        'capabilities': [
            'Spot Long entries use target exposure slots instead of a decreasing free-balance percentage',
            'Futures Short entries size by target notional exposure and derive required margin from leverage',
            'Runtime records continue carrying bot_version, strategy_version and data_schema_version',
        ],
        'known_bugs': [
            'Historical records before this version used the previous sizing model',
            'Known historical debt remains around short_WLDUSDT_1782763085',
        ],
        'limitations': [
            'Sizing v2 only applies to new entries; historical trades are not backfilled',
            'Existing legacy positions, if any, keep their original quantities and exposure',
        ],
        'fixes': [
            'Long sizing now targets configured Spot exposure across available slots',
            'Short sizing now caps configured Futures exposure as notional rather than leveraged margin',
        ],
        'data_policy': 'trusted_if_auditor_clean',
        'confidence': 'high',
    },
    {
        'version': 'v1.3-partial-quantity-fix',
        'label': 'Exact partial quantity integrity',
        'started_at': '2026-07-25T00:00:00Z',
        'ended_at': '2026-08-17T23:50:18Z',
        'capabilities': [
            'Partial closes derive remaining managed quantity from confirmed executedQty',
            'Decimal stepSize arithmetic preserves partial plus remaining equals initial',
            'Position mismatches remain reconciliation-pending instead of understating local state',
        ],
        'known_bugs': [],
        'limitations': [
            'Applies to future management only; historical trades and AMD cleanup are immutable',
            'Open legacy trades retain their opening bot_version',
        ],
        'fixes': [
            'Odd step-aligned quantities no longer round both halves independently',
            'Remaining protection uses the confirmed exchange remainder',
        ],
        'data_policy': 'trusted_if_auditor_clean',
        'confidence': 'high',
    },
    {
        'version': 'v1.4-spot-market-status-guard',
        'label': 'Spot market status entry guard',
        'started_at': '2026-08-17T23:50:18Z',
        'ended_at': '2026-08-19T17:04:55Z',
        'capabilities': [
            'Spot Long entries require the exchange symbol status to be TRADING',
            'Deterministic Binance 4xx order rejections fail closed without retry',
            'Transient HTTP, rate-limit and network failures retain bounded retries',
        ],
        'known_bugs': [],
        'limitations': [
            'Applies only to future Spot Long entry attempts; historical trades are immutable',
            'Does not change candidate selection, scoring, sizing, protection or Short behavior',
        ],
        'fixes': [
            'Closed or halted Spot symbols are rejected before order submission',
            'Operator-facing failures preserve sanitized Binance code and message',
        ],
        'data_policy': 'trusted_if_auditor_clean',
        'confidence': 'high',
    },
    {
        'version': 'v1.5-preventive-futures-close-fix',
        'label': 'Confirmed preventive Futures SHORT closes',
        'started_at': '2026-08-19T17:04:55Z',
        'ended_at': '2026-08-28T00:17:46Z',
        'capabilities': [
            'Preventive SHORT Futures exits submit one real BUY MARKET reduce-only order',
            'Local close persistence requires fresh exchange-flat confirmation and attributable fill evidence',
            'Ambiguous, residual and direction-mismatch outcomes fail closed into existing lifecycle handling',
        ],
        'known_bugs': [],
        'limitations': [
            'Applies only to preventive SHORT Futures closes; LONG Spot preventive behavior is unchanged',
            'Historical preventive records remain immutable and are not backfilled',
        ],
        'fixes': [
            'Preventive SHORT Futures closes no longer log theoretical closes without exchange execution',
            'TP/SL protection remains active until the post-order exchange position is confirmed flat',
        ],
        'data_policy': 'trusted_if_auditor_clean',
        'confidence': 'high',
    },
    {
        'version': 'v1.6-preventive-spot-close-fix',
        'label': 'Confirmed preventive Spot LONG closes',
        'started_at': '2026-08-28T00:17:46Z',
        'ended_at': '2026-09-21T19:55:00Z',
        'capabilities': [
            'Preventive LONG Spot exits use one idempotent SELL MARKET order after canonical OCO validation',
            'Local close persistence requires attributable fill evidence and fresh post-order balance confirmation',
            'Failed or partial exits retain local state and restore canonical OCO protection when safely possible',
        ],
        'known_bugs': [],
        'limitations': [
            'Applies only to preventive LONG Spot closes; preventive SHORT Futures behavior is unchanged',
            'Historical preventive records remain immutable and are not backfilled',
            'Other legacy Spot exit paths are outside this behavioral fix',
        ],
        'fixes': [
            'Preventive LONG Spot no longer logs theoretical closes without exchange execution',
            'The flow uses oco_order_list_id and never treats legacy oco_id as valid protection',
            'Ambiguous execution and operable residuals fail closed without local deletion or total TRADE_CLOSE',
        ],
        'data_policy': 'trusted_if_auditor_clean',
        'confidence': 'high',
    },
    {
        'version': 'v1.7-partial-spot-quantity-safety',
        'label': 'Canonical Spot quantity safety',
        'started_at': '2026-09-21T19:55:00Z',
        'ended_at': '2026-12-01T19:41:02Z',
        'capabilities': [
            'Partial LONG Spot quantities use exact Decimal normalization and fixed-point serialization',
            'Entry BUY, OCO, MARKET SELL, Guardian and preventive Spot payloads use the same fixed-point formatter',
            'Canonical OCO validation completes before cancellation and recovery is capped to managed quantity',
            'Ambiguous SELL outcomes use deterministic order lookup and retain recoverable local state',
            'Recovery-pending Spot LONGs defer lifecycle, Guardian and preventive closes until origin-specific reconciliation',
        ],
        'known_bugs': [
            'Guardian SHORT software SL fallback raised UnicodeEncodeError before closing; also present in earlier versions (audit F-01)',
            'A failed Guardian SHORT close dropped the position and cancelled its TP/SL; also present in earlier versions (audit F-02)',
            'A failed cycle SHORT close (software SL or stale exit) dropped the position; also present in earlier versions (audit F-19)',
            'A transient native SL lookup error erased sl_order_id; also present in earlier versions (audit F-20)',
        ],
        'limitations': [
            'Applies only to future Spot LONG execution and management; historical trades are immutable',
            'Does not change partial percentage, TP/SL policy, strategy, sizing, Guardian or preventive thresholds',
        ],
        'fixes': [
            'Small Spot quantities are never sent in scientific notation',
            'OCO recovery no longer absorbs pre-existing free asset inventory',
            'A failed or ambiguous partial cannot invent PnL or delete the managed position',
        ],
        'data_policy': 'trusted_if_auditor_clean',
        'confidence': 'high',
    },
    {
        'version': 'v1.8-guardian-short-close-fix',
        'label': 'Confirmed Guardian SHORT software stop-loss closes',
        'started_at': '2026-12-01T19:41:02Z',
        'ended_at': '2026-12-03T01:18:50Z',
        'capabilities': [
            'Guardian SHORT software stop-loss alerts are valid UTF-8 and the reduceOnly MARKET close is attempted',
            'A Guardian SHORT close is booked only after the order lookup confirms it FILLED for the full quantity',
            'A failed, expired, partial or unconfirmed Guardian SHORT close keeps the position, its TP and native SL',
            'Cycle SHORT software SL and stale exits use the same confirmed close and keep the position when unconfirmed',
            'A SHORT that is gone or confirmed closed cancels both its TP and its native SL',
            'A transient native SL lookup error no longer erases sl_order_id from state',
        ],
        'known_bugs': [
            'Entry MARKET orders could be resent after a lost response, duplicating a position (audit F-03); also present in earlier versions',
        ],
        'limitations': [
            'Applies only to future Guardian SHORT closes; historical trades are immutable',
            'Does not change strategy, sizing, TP/SL levels, LONG Guardian behavior or preventive exits',
        ],
        'fixes': [
            'Lone UTF-16 surrogates removed from the Guardian SHORT alert (audit F-01)',
            'Failed Guardian SHORT closes no longer delete state, book PnL or cancel protections (audit F-02)',
            'Failed cycle SHORT closes no longer delete state or cancel the TP (audit F-19)',
            'Native SL ids survive transient lookup errors (audit F-20)',
        ],
        'data_policy': 'trusted_if_auditor_clean',
        'confidence': 'high',
    },
    {
        'version': 'v1.9-idempotent-entry-orders',
        'label': 'Idempotent entry orders',
        'started_at': '2026-12-03T01:18:50Z',
        'ended_at': '2026-12-03T10:22:21Z',
        'capabilities': [
            'Every LONG/SHORT entry attempt carries its own newClientOrderId',
            'After an ambiguous POST error the order is looked up by client id before any resend',
            'The HTTP layer never resends Spot BUYs, non-reduceOnly Futures orders, transfers or dust conversion',
            'New entries pause while an automatic deploy waits for zero exposure (fresh drain flag only)',
            'Risk pauses keep managing open positions; entries and rebalance stay blocked (audit F-04)',
            'State is saved atomically and right after every entry (audit F-05, F-06)',
            'Guardian LONG keeps the position when balance or filters cannot be read (audit F-07)',
            'A failed BTC context read skips entries and rebalance (audit F-08)',
            'An ambiguous earlier attempt is re-checked by client id right before any resend',
            'A SHORT entry is not opened when its leverage cannot be confirmed',
        ],
        'known_bugs': [
            'A failed trailing OCO replacement could leave a LONG with no exchange or software stop-loss (audit F-26); also present in earlier versions',
        ],
        'limitations': [
            'Applies to future entries; historical trades are immutable and keep their opening version',
            'Does not change strategy, scoring, sizing, TP/SL levels or exits',
        ],
        'fixes': [
            'A lost entry response can no longer open a second position (audit F-03)',
            'Wallet transfers are no longer resent after a timeout',
            'A partial LONG whose fee is charged in the base asset (BNB) is reconciled and protected instead of locked unprotected (audit F-24)',
        ],
        'data_policy': 'trusted_if_auditor_clean',
        'confidence': 'high',
    },
    {
        'version': 'v1.10-long-oco-protection-recovery',
        'label': 'LONG OCO protection recovery',
        'started_at': '2026-12-03T10:22:21Z',
        'ended_at': '2026-12-03T15:51:04Z',
        'capabilities': [
            'A LONG whose OCO finished without any filled leg drops the dead id and re-places protection',
            'A failed trailing OCO replacement alerts CRITICAL and keeps the old id only while the exchange reports it EXECUTING',
        ],
        'known_bugs': [
            'Protective OCO creation was not idempotent: a lost response could end in an emergency sell (audit F-23); also present in earlier versions',
        ],
        'limitations': [
            'Applies to future cycles; historical trades are immutable and keep their opening version',
            'Does not change strategy, scoring, sizing, TP/SL levels or trailing thresholds',
        ],
        'fixes': [
            'A LONG can no longer stay without exchange OCO and without Guardian software SL after a failed trailing replace (audit F-26)',
        ],
        'data_policy': 'trusted_if_auditor_clean',
        'confidence': 'high',
    },
    {
        'version': 'v1.11-protective-order-idempotency',
        'label': 'Protective order idempotency',
        'started_at': '2026-12-03T15:51:04Z',
        'ended_at': '2026-12-03T17:07:48Z',
        'capabilities': [
            'Every protective OCO carries its own listClientOrderId and is looked up by it after any create error',
            'A LONG entry adopts an open OCO it created before any emergency exit',
            'SHORT closes use the real position size when it is smaller than the local quantity',
            'Close failure alerts are sent once per position episode',
            'Guardian native-SL cleanup books the real fill price',
        ],
        'known_bugs': [
            'The 3-SL-in-5-days blacklist was kept only in memory and lost on the next run (audit F-10); also present in earlier versions',
            'Guardian SL closes counted breakeven halves as consecutive SLs and skipped the post-SL pause and daily loss limit (audit F-14); also present in earlier versions',
            'MAX_OPEN_POSITIONS=3 was only logged, not enforced (audit S-04); also present in earlier versions',
        ],
        'limitations': [
            'Applies to future cycles; historical trades are immutable and keep their opening version',
            'Does not change strategy, scoring, sizing, TP/SL levels or trailing thresholds',
        ],
        'fixes': [
            'A lost OCO response no longer leads to an emergency sell or recovery of a protected LONG (audit F-23)',
            'A retried SHORT close no longer resends the stale local quantity (audit F-22)',
            'Failing closes no longer alert every Guardian run (audit F-21)',
            'Guardian SHORT cleanup PnL uses the native stop fill (audit F-15)',
        ],
        'data_policy': 'trusted_if_auditor_clean',
        'confidence': 'high',
    },
    {
        'version': 'v1.12-approved-risk-guards',
        'label': 'Approved risk guards',
        'started_at': '2026-12-03T17:07:48Z',
        'ended_at': '2026-12-03T17:28:39Z',
        'capabilities': [
            'The 3-SL-in-5-days blacklist is persisted and kept while the symbol has 2+ SLs in 5 days',
            'Guardian SL closes apply the same risk rules as the cycle',
            'At most MAX_OPEN_POSITIONS=3 open positions in total; further entries are skipped',
        ],
        'known_bugs': [
            'A SHORT retried at its real size did not book what the earlier unconfirmed close executed (audit F-28); also present in earlier versions',
            'The Guardian could drop a LONG whose coins were locked by an untracked OCO (audit F-29); also present in earlier versions',
        ],
        'limitations': [
            'Applies to future cycles; historical trades are immutable and keep their opening version',
            'Entry frequency can drop versus v1.11 because of the total position limit and persisted blacklist; compare versions separately',
        ],
        'fixes': [
            'SL blacklist persists across runs (audit F-10)',
            'Guardian SL bookkeeping matches the cycle (audit F-14)',
            'Total open position limit enforced (audit S-04)',
        ],
        'data_policy': 'trusted_if_auditor_clean',
        'confidence': 'high',
    },
    {
        'version': 'v1.13-execution-follow-ups',
        'label': 'Execution follow-ups',
        'started_at': '2026-12-03T17:28:39Z',
        'ended_at': '2026-12-03T18:00:37Z',
        'capabilities': [
            'Earlier unconfirmed SHORT closes are booked into the trade PnL',
            'Protective OCO lookups fall back to the open order lists',
            'The Guardian keeps a LONG whose balance is locked instead of treating it as closed',
            'Repeated alerts of an active episode skip the openclaw channel',
        ],
        'known_bugs': [
            'The volume filter measured the 1h candle still in progress, biasing entries to the end of each hour (audit S-01); also present in earlier versions',
            'An orphan whose protective OCO outcome was unknown stayed untracked once its coins were locked (audit F-30); also present in earlier versions',
        ],
        'limitations': [
            'Applies to future cycles; historical trades are immutable and keep their opening version',
            'Does not change strategy, scoring, sizing or TP/SL levels',
        ],
        'fixes': [
            'Missing PnL of earlier partial SHORT closes (audit F-28)',
            'Unknown OCO outcome and locked-balance cleanup (audit F-29)',
        ],
        'data_policy': 'trusted_if_auditor_clean',
        'confidence': 'high',
    },
    {
        'version': 'v1.14-closed-candle-volume',
        'label': 'Closed-candle volume filter',
        'started_at': '2026-12-03T18:00:37Z',
        'ended_at': '2026-12-03T21:54:47Z',
        'capabilities': [
            'The relative volume filter uses the last closed 1h candle (operator-approved S-01)',
            'Orphans with an unknown protective OCO outcome are tracked so the cycle adopts or re-places the OCO',
        ],
        'known_bugs': [
            'Recorded trade PnL is gross of commissions and, for LONG Spot, does not match the exchange fills; the capital ledger never receives realized PnL (audits F-33, F-34); also present in earlier versions',
        ],
        'limitations': [
            'Applies to future cycles; historical trades are immutable and keep their opening version',
            'The volume threshold, sizing, leverage and TP/SL levels are unchanged',
            'Partial and preventive recovery reconcilers still stop for manual review when an untracked OCO is live',
        ],
        'fixes': [
            'Volume filter biased by the partial candle (audit S-01)',
            'Unknown OCO outcome in the orphan audit (audit F-30)',
        ],
        'data_policy': 'trusted_if_auditor_clean',
        'confidence': 'high',
    },
    {
        'version': 'v1.15-long-entry-pause',
        'label': 'LONG entry pause',
        'started_at': '2026-12-03T21:54:47Z',
        'ended_at': '2026-12-03T22:11:44Z',
        'capabilities': [
            'New LONG entries are paused by operator decision (audit S-05); when the cycle would have scanned LONGs, the best candidate is recorded as rejected with its score',
            'Open LONG positions, rebalance and SHORT entries keep their previous behavior',
        ],
        'known_bugs': [
            'Recorded trade PnL is gross of commissions and, for LONG Spot, does not match the exchange fills; the capital ledger never receives realized PnL (audits F-33, F-34)',
        ],
        'limitations': [
            'Applies to future cycles; historical trades are immutable and keep their opening version',
            'Strategy, scoring, sizing, leverage and TP/SL levels are unchanged',
            'With longs paused, capital the rebalance moves to Spot stays idle',
        ],
        'fixes': [],
        'data_policy': 'trusted_if_auditor_clean',
        'confidence': 'high',
    },
    {
        'version': 'v1.16-net-pnl-accounting',
        'label': 'Net PnL accounting',
        'started_at': '2026-12-03T22:11:44Z',
        'ended_at': '2026-12-03T22:24:40Z',
        'capabilities': [
            'Trade PnL is net of estimated fees on both notionals (audit F-34)',
            'New LONG positions charge the whole entry quote, including the unsellable remainder, to the managed coins',
            'Each close books its net PnL in the capital ledger once per trade id (audit F-33)',
            'New LONG entries stay paused (S-05)',
        ],
        'known_bugs': [],
        'limitations': [
            'Applies to future cycles; historical trades are immutable and keep their opening version and gross PnL',
            'Fees are estimated with SPOT_FEE_RATE and FUTURES_FEE_RATE, not read from the exchange fills; Futures funding is not booked',
            'Closes before this version are not in the capital ledger, so its accounting stays UNEXPLAINED_DIFFERENCE until an operator-approved backfill',
            'Strategy, scoring, sizing, leverage and TP/SL levels are unchanged',
        ],
        'fixes': [
            'Multiplicative fee formula that booked a trade closed at entry as 0 (audit F-34)',
            'Capital ledger never received realized PnL (audit F-33)',
        ],
        'data_policy': 'trusted_if_auditor_clean',
        'confidence': 'medium',
    },
    {
        'version': 'v1.17-dust-cleaning',
        'label': 'Weekly dust conversion and historical PnL adjustment',
        'started_at': '2026-12-03T22:24:40Z',
        'ended_at': '2026-12-16T16:59:20Z',
        'capabilities': [
            'The weekly Spot dust conversion to BNB runs for real by default (operator-approved 2026-12-03, audit F-35); coins of a tracked LONG position are never converted',
            'record_historical_pnl_adjustment.py books once, with operator confirmation, the pre-v1.16 trading result missing from the capital ledger (audit F-33)',
            'New LONG entries stay paused (S-05)',
        ],
        'known_bugs': [],
        'limitations': [
            'Applies to future cycles; historical trades are immutable and keep their opening version and PnL',
            'The historical adjustment is a single aggregate entry, not per trade',
            'Fees are still estimated, not read from the exchange fills; Futures funding is not booked',
            'Strategy, scoring, sizing, leverage and TP/SL levels are unchanged',
        ],
        'fixes': [
            'Spot dust accumulated because the weekly cleaner was disabled by default (audit F-35)',
        ],
        'data_policy': 'trusted_if_auditor_clean',
        'confidence': 'high',
    },
    {
        'version': 'v1.18-native-algo-stops',
        'label': 'Native SHORT stops through the Algo Order API',
        'started_at': '2026-12-16T16:59:20Z',
        'ended_at': '2026-12-30T03:03:15Z',
        'capabilities': [
            'The SHORT native stop-loss is placed as a CONDITIONAL STOP_MARKET on /fapi/v1/algoOrder (audit F-38); the Guardian software stop stays as fallback',
            'Status, fill, cancel and trailing/breakeven replace of the stop use the algo endpoints; positions opened earlier keep the legacy path',
            'Reduce-only algo stops left on a symbol are cancelled before a new stop and after a confirmed close',
            'New LONG entries stay paused (S-05)',
        ],
        'known_bugs': [],
        'limitations': [
            'If Binance rejects the algo stop (for example on a tokenized stock), the position keeps only the Guardian software stop and an alert is sent',
            'Strategy, scoring, sizing, leverage and TP/SL levels are unchanged',
        ],
        'fixes': [
            'Since 2025-12-09 every SHORT ran without a native stop: STOP_MARKET on /fapi/v1/order is rejected with -4120 and the bot fell back silently (audit F-38)',
        ],
        'data_policy': 'trusted_if_auditor_clean',
        'confidence': 'medium',
    },
    {
        'version': 'v1.19-short-only-capital',
        'label': 'Capital in Futures and bearish-only SHORT entries while LONGs are paused',
        'started_at': '2026-12-30T03:03:15Z',
        'ended_at': None,
        'capabilities': [
            'While LONG entries are paused in directional mode, the rebalance target is 100% Futures in every BTC regime (operator-approved 2026-12-30, audit S-06)',
            'While LONG entries are paused, SHORTs open only in a bearish BTC regime; the best neutral candidate is recorded as rejected',
            'The rest of a SHORT closed right after its partial take-profit is booked as a close with its real fill (audit F-40)',
            'New LONG entries stay paused (S-05)',
        ],
        'known_bugs': [],
        'limitations': [
            'Residual SHORT closes before this version are missing from trades.jsonl, state PnL and the capital ledger; history is not backfilled',
            'Neutral SHORT evidence is small (6 closed trades since 2026-12-03)',
            'Scoring, leverage and TP/SL levels are unchanged',
        ],
        'fixes': [
            'Capital moved back and forth between Spot and Futures although Spot could not be used (audit S-06)',
            'A residual SHORT closed with its partial left no base close record (audit F-40)',
        ],
        'data_policy': 'trusted_if_auditor_clean',
        'confidence': 'medium',
    },
]


def current_version():
    return BOT_VERSION


def file_version():
    try:
        with open(VERSION_FILE, encoding='utf-8') as f:
            return f.read().strip() or UNKNOWN_VERSION
    except Exception:
        return UNKNOWN_VERSION


def get_version_history():
    return {
        'schema_version': SCHEMA_VERSION,
        'current_version': current_version(),
        'versions': [dict(item) for item in VERSION_HISTORY],
    }


def get_current_version_metadata():
    return {
        'bot_version': BOT_VERSION,
        'strategy_version': STRATEGY_VERSION,
        'data_schema_version': DATA_SCHEMA_VERSION,
    }


def attach_version_metadata(record, overwrite=False):
    if not isinstance(record, dict):
        return record
    for key, value in get_current_version_metadata().items():
        if overwrite or record.get(key) in (None, ''):
            record[key] = value
    return record


def has_top_level_version_metadata(record):
    if not isinstance(record, dict):
        return False
    return all(record.get(key) not in (None, '') for key in VERSION_FIELDS)


def _parse_timestamp(value):
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        except Exception:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _within_range(timestamp, started_at, ended_at):
    dt = _parse_timestamp(timestamp)
    if dt is None:
        return False
    start = _parse_timestamp(started_at)
    end = _parse_timestamp(ended_at)
    if start is not None and dt < start:
        return False
    if end is not None and dt >= end:
        return False
    return True


def version_for_timestamp(timestamp):
    for item in VERSION_HISTORY:
        if _within_range(timestamp, item.get('started_at'), item.get('ended_at')):
            return dict(item)
    return None


def classify_record(record):
    if not isinstance(record, dict):
        return {
            'version': UNKNOWN_VERSION,
            'reliability': UNKNOWN_RELIABILITY,
            'reason': 'record_not_object',
            'known_bugs': [],
            'limitations': [],
        }

    explicit_version = record.get('bot_version')
    timestamp = (
        record.get('timestamp')
        or record.get('recorded_at')
        or record.get('opened_at')
        or record.get('closed_at')
        or record.get('entry_time')
        or record.get('exit_time')
        or record.get('updated_at')
        or record.get('last_seen')
    )
    metadata = None
    if explicit_version:
        metadata = next((item for item in VERSION_HISTORY if item.get('version') == explicit_version), None)
    if metadata is None:
        metadata = version_for_timestamp(timestamp)

    if metadata is None:
        return {
            'version': explicit_version or UNKNOWN_VERSION,
            'reliability': UNKNOWN_RELIABILITY,
            'reason': 'no_matching_version_range',
            'known_bugs': [],
            'limitations': ['Missing timestamp or version range metadata'],
        }

    return {
        'version': metadata.get('version'),
        'reliability': metadata.get('data_policy'),
        'confidence': metadata.get('confidence'),
        'reason': 'matched_explicit_version' if explicit_version else 'matched_timestamp_range',
        'known_bugs': list(metadata.get('known_bugs') or []),
        'limitations': list(metadata.get('limitations') or []),
    }
