#!/usr/bin/env python3
"""Canonical read-only registry for functional capabilities and version policy."""

CAPABILITY_SCHEMA_VERSION = 1
CAPABILITY_STATUSES = {'PLANNED', 'IMPLEMENTED', 'DEPLOYED', 'OBSERVING', 'ACTIVE', 'SUPERSEDED', 'RETIRED', 'BLOCKED'}
CHANGE_CLASSES = {'BEHAVIORAL_VERSION_CHANGE', 'NON_BEHAVIORAL_CAPABILITY_CHANGE'}

KNOWN_HISTORICAL_VERSION_CONFLICTS = {
    'short_EWYUSDT_1783476970': {
        'opening_version': 'v1.0-alpha', 'conflicting_event_version': 'v1.1-observability-hardening',
        'canonical_version': 'v1.0-alpha', 'classification': 'KNOWN_IMMUTABLE_HISTORICAL_VERSION_CONFLICT',
        'analytics_membership': 'opening_version',
    },
    'short_SAMSUNGUSDT_1783477221': {
        'opening_version': 'v1.0-alpha', 'conflicting_event_version': 'v1.1-observability-hardening',
        'canonical_version': 'v1.0-alpha', 'classification': 'KNOWN_IMMUTABLE_HISTORICAL_VERSION_CONFLICT',
        'analytics_membership': 'opening_version',
    },
}


def _capability(capability_id, name, status, introduced_at, commit, behavioral=False,
                bot_versions=(), predecessor=None, **effects):
    return {
        'id': capability_id, 'name': name, 'status': status, 'introduced_at': introduced_at,
        'introduced_by_commit': commit, 'behavioral': behavioral,
        'change_class': 'BEHAVIORAL_VERSION_CHANGE' if behavioral else 'NON_BEHAVIORAL_CAPABILITY_CHANGE',
        'affects_trade_selection': bool(effects.get('affects_trade_selection')),
        'affects_execution': bool(effects.get('affects_execution')),
        'affects_trade_management': bool(effects.get('affects_trade_management')),
        'affects_accounting': bool(effects.get('affects_accounting')),
        'affects_observability': bool(effects.get('affects_observability')),
        'affects_ml_dataset': bool(effects.get('affects_ml_dataset')),
        'bot_versions': tuple(bot_versions), 'predecessor': predecessor, 'notes': effects.get('notes', ''),
    }


CAPABILITIES = (
    _capability('core-v1', 'Core trading engine', 'DEPLOYED', '2026-06-01T00:00:00Z', 'be264e3', True,
                ('v1.0-alpha',), affects_trade_selection=True, affects_trade_management=True,
                notes='Historical anchor; start date comes from version_history.'),
    _capability('observability-v1', 'Observability hardening', 'DEPLOYED', '2026-07-08T00:00:00Z', '9df9777',
                affects_observability=True),
    _capability('sizing-v2', 'Sizing v2 exposure model', 'ACTIVE', '2026-07-12T18:04:31Z', 'cd4a5f5', True,
                ('v1.2-sizing-v2',), predecessor='core-v1', affects_trade_selection=True,
                notes='Changes entry quantity and exposure.'),
    _capability('partial-quantity-integrity-v1', 'Exact partial close quantity integrity', 'DEPLOYED',
                '2026-07-25T00:00:00Z', 'fa759ad', True, ('v1.3-partial-quantity-fix',),
                predecessor='sizing-v2', affects_trade_management=True, affects_observability=True,
                notes='Remaining equals normalized initial minus confirmed executedQty; no historical backfill.'),
    _capability('spot-market-status-guard-v1', 'Spot market status entry guard', 'ACTIVE',
                '2026-08-17T23:57:36Z', '7f3c8dcffdeb699a913b6324159b88a081b04d22', True,
                ('v1.4-spot-market-status-guard',), predecessor='partial-quantity-integrity-v1',
                affects_execution=True, affects_observability=True,
                notes='Blocks non-TRADING Spot Long execution; does not alter strategic candidate selection.'),
    _capability('preventive-futures-close-confirmation-v1',
                'Confirmed preventive Futures SHORT close', 'IMPLEMENTED',
                '2026-08-19T17:16:32Z', '7b181a17be705febb6b0a4d941a51ff356b609c0', True,
                ('v1.5-preventive-futures-close-fix',), predecessor='spot-market-status-guard-v1',
                affects_execution=True, affects_trade_management=True, affects_observability=True,
                notes='Preventive SHORT Futures uses real reduce-only MARKET execution and exchange-flat confirmation before local close; LONG Spot is not covered.'),
    _capability('preventive-spot-close-confirmation-v1',
                'Confirmed preventive Spot LONG close', 'IMPLEMENTED',
                '2026-08-28T00:41:08Z', '8e79c537ecc2e66a532d4ecbb86559f84c989391', True,
                ('v1.6-preventive-spot-close-fix',),
                predecessor='preventive-futures-close-confirmation-v1',
                affects_execution=True, affects_trade_management=True, affects_observability=True,
                notes='Preventive LONG Spot closes only after confirmed MARKET SELL execution and fresh balance evidence; SHORT Futures behavior is unchanged and historical records are not backfilled.'),
    _capability('partial-spot-quantity-safety-v1',
                'Managed Spot LONG partial quantity safety', 'IMPLEMENTED',
                '2026-09-21T19:55:00Z', '140eb12631fc3b5381b4b44b7989f75e5b4ef3ba', True,
                ('v1.7-partial-spot-quantity-safety',),
                predecessor='preventive-spot-close-confirmation-v1',
                affects_execution=True, affects_trade_management=True, affects_observability=True,
                notes='Partial LONG Spot uses fixed-point quantities, canonical pre-cancel OCO evidence and managed-only recovery. Recovery-pending Spot LONG lifecycle is deferred in the cycle, Guardian and preventive close until its origin-specific evidence is reconciled; strategy, sizing, SHORT and exit thresholds are unchanged.'),
    _capability('spot-quantity-serialization-v1',
                'Canonical Spot quantity serialization', 'IMPLEMENTED',
                '2026-09-22T17:45:00Z', 'eeadd0a2ccdb064f34df202acf67a7b64a37895b', True,
                ('v1.7-partial-spot-quantity-safety',),
                predecessor='partial-spot-quantity-safety-v1',
                affects_execution=True, affects_trade_management=True, affects_observability=True,
                notes='Every productive Spot quantity boundary uses step-normalized fixed-point serialization for entry BUY, OCO, MARKET SELL, Guardian, preventive close, partial and recovery. Strategy, sizing, TP/SL, SHORT, Guardian thresholds and recovery ownership are unchanged.'),
    _capability('guardian-short-close-confirmation-v1',
                'Confirmed Guardian SHORT software stop-loss close', 'IMPLEMENTED',
                '2026-12-01T19:41:02Z', '4edc6e751796b643b2dbb14661f65ddfd34dd4b0', True,
                ('v1.8-guardian-short-close-fix',),
                predecessor='spot-quantity-serialization-v1',
                affects_execution=True, affects_trade_management=True, affects_observability=True,
                notes='Guardian SHORT software SL alerts are UTF-8 safe and a close is booked only after the reduceOnly MARKET order is confirmed FILLED; a failed, expired, partial or unconfirmed close keeps the position and its TP/SL. Strategy, sizing, LONG Guardian and preventive exits are unchanged.'),
    _capability('short-cycle-close-confirmation-v1',
                'Confirmed cycle SHORT exits and native SL lifecycle', 'IMPLEMENTED',
                '2026-12-01T21:17:58Z', 'bcae7d94206cc322ae08cb8622b5c2ad9000333a', True,
                ('v1.8-guardian-short-close-fix',),
                predecessor='guardian-short-close-confirmation-v1',
                affects_execution=True, affects_trade_management=True, affects_observability=True,
                notes='Cycle SHORT software SL and stale exits share the confirmed reduceOnly MARKET close; unconfirmed closes keep the position. Closed or vanished SHORTs cancel both TP and native SL, and transient lookups no longer erase sl_order_id. Strategy, sizing and exit thresholds are unchanged.'),
    _capability('idempotent-entry-orders-v1',
                'Idempotent entry orders and no blind POST resends', 'IMPLEMENTED',
                '2026-12-03T01:18:50Z', '05b36c13601fdf31c5254a48951c52e9c9d4af49', True,
                ('v1.9-idempotent-entry-orders',),
                predecessor='short-cycle-close-confirmation-v1',
                affects_execution=True, affects_observability=True,
                notes='Entry attempts carry a per-attempt newClientOrderId and ambiguous outcomes are looked up by client id before any resend; the HTTP layer no longer resends orders, transfers or dust conversion. Strategy, sizing and exits are unchanged.'),
    _capability('deploy-entry-drain-v1',
                'Pause new entries while an automatic deploy waits for zero exposure', 'IMPLEMENTED',
                '2026-12-03T01:58:38Z', '5462f028e1c0a413fb3ebc55f75f61e9879a9a1c', True,
                ('v1.9-idempotent-entry-orders',),
                predecessor='idempotent-entry-orders-v1',
                affects_trade_selection=True, affects_observability=True,
                notes='While ops/auto_deploy.sh keeps a fresh /run/binancebot-deploy-drain flag, the cycle opens no new positions and keeps managing open ones; stale flags are ignored. Strategy, scoring, sizing and exits are unchanged.'),
    _capability('risk-state-safety-v1',
                'Risk pauses manage open positions, safe state persistence and no trading without BTC context', 'IMPLEMENTED',
                '2026-12-03T02:19:57Z', '0bbccf1bbba9d8284b4cf2ca38513e0ca283a117', True,
                ('v1.9-idempotent-entry-orders',),
                predecessor='deploy-entry-drain-v1',
                affects_trade_selection=True, affects_trade_management=True, affects_observability=True,
                notes='Risk pauses keep managing open positions; state is saved atomically and right after every entry; Guardian LONG keeps positions when balance is unknown; a failed BTC read skips entries and rebalance. Closes during a pause or without BTC context skip the post-close rebalance. Strategy, scoring, sizing and thresholds are unchanged.'),
    _capability('process-lock-safety-v1',
                'Permanent process lock file and offline test guard', 'IMPLEMENTED',
                '2026-12-03T02:30:51Z', '09d9d47268d25ad7f7d520044ad949cfc45cdb23', False,
                ('v1.9-idempotent-entry-orders',),
                predecessor='risk-state-safety-v1',
                affects_execution=True, affects_observability=True,
                notes='The bot/Guardian lock file is never deleted, so a second process can no longer lock a fresh inode while the first holds the old one; test processes block non-local network access. Strategy, scoring, sizing and exits are unchanged.'),
    _capability('long-oco-protection-recovery-v1',
                'Re-protect LONGs whose OCO ended without a fill', 'IMPLEMENTED',
                '2026-12-03T10:22:21Z', 'bcdd187aae4afd6146f2ab6c925aaa11d8dc8b24', True,
                ('v1.10-long-oco-protection-recovery',),
                predecessor='process-lock-safety-v1',
                affects_trade_management=True, affects_observability=True,
                notes='A LONG whose OCO list finished with no filled leg drops the dead id and re-places protection; a failed trailing replace alerts CRITICAL and clears the id unless the old OCO is still EXECUTING, so the Guardian software SL covers it. Strategy, scoring, sizing, TP/SL levels and trailing thresholds are unchanged.'),
    _capability('protective-order-idempotency-v1',
                'Idempotent protective OCOs and confirmed-size SHORT closes', 'IMPLEMENTED',
                '2026-12-03T15:51:04Z', '74d85cfe9097f13c417baac37ce8770030040136', True,
                ('v1.11-protective-order-idempotency',),
                predecessor='long-oco-protection-recovery-v1',
                affects_execution=True, affects_trade_management=True, affects_observability=True,
                notes='Protective OCOs carry a listClientOrderId and are looked up by it after any create error; SHORT closes use the real position size when smaller; close alerts are sent once per episode; Guardian native-SL cleanup books the real fill. Strategy, scoring, sizing, TP/SL levels and trailing thresholds are unchanged.'),
    _capability('version-metrics-v1', 'Trade metrics by opening version', 'DEPLOYED', '2026-07-20T19:00:34Z',
                '4566c32', affects_observability=True),
    _capability('accounting-v2', 'Capital ledger schema v2 and bootstrap accounting', 'DEPLOYED',
                '2026-07-20T21:24:37Z', '8ded902', affects_accounting=True, affects_observability=True),
    _capability('rebalance-reconciliation-v1', 'Automatic aligned rebalance reconciliation', 'DEPLOYED',
                '2026-07-20T20:35:23Z', '335da04', affects_accounting=True, affects_observability=True),
    _capability('spot-stale-reconciliation-v1', 'Conservative Spot stale reconciliation', 'DEPLOYED',
                '2026-07-20T21:37:58Z', '5fc9fe6', affects_observability=True),
    _capability('fake-exchange-v1', 'FakeBinanceClient end-to-end harness', 'IMPLEMENTED',
                '2026-07-21T17:51:10Z', '1804253'),
    _capability('replay-v1', 'Deterministic offline ReplayClient', 'IMPLEMENTED', '2026-07-21T19:28:50Z', '861c659'),
    _capability('incident-replay-v1', 'Sanitized replay incident library', 'IMPLEMENTED',
                '2026-07-21T19:46:31Z', '86765c1', predecessor='replay-v1'),
    _capability('operational-evidence-v1', 'Operational timeline and gap evidence', 'DEPLOYED',
                '2026-07-21T19:09:41Z', '8d7bcf8', affects_observability=True),
    _capability('preentry-audit-v1', 'Pre-entry safety gate in AUDIT_ONLY', 'OBSERVING',
                '2026-07-21T18:34:01Z', 'a68cc3c', affects_observability=True, affects_ml_dataset=True,
                notes='AUDIT_ONLY records evidence and cannot block entries.'),
    _capability('preentry-evidence-v1', 'Durable pre-entry mismatch evidence', 'OBSERVING',
                '2026-07-22T22:25:57Z', '4546d86', predecessor='preentry-audit-v1',
                affects_observability=True,
                notes='Append-only sanitized evidence and offline tolerance policies; no decision integration.'),
    _capability('feature-capture-v2', 'Passive feature capture schema v2', 'OBSERVING',
                '2026-07-21T02:57:15Z', 'b64fd3f', affects_ml_dataset=True),
    _capability('statistical-baseline-v1', 'Reproducible statistical baseline', 'IMPLEMENTED',
                '2026-07-21T02:08:06Z', '46546ed', affects_ml_dataset=True),
    _capability('xgboost-offline-v1', 'Offline CPU XGBoost experiment', 'IMPLEMENTED',
                '2026-07-21T02:30:02Z', '03999b5', affects_ml_dataset=True,
                notes='No deployed model_version and no trading integration.'),
    _capability('telegram-diagnostics-v1', 'Telegram diagnostics presentation polish', 'DEPLOYED',
                '2026-07-21T20:23:50Z', 'c64ef06', affects_observability=True),
)

# Registry iteration is chronological even though declarations are grouped for readability.
CAPABILITIES = tuple(sorted(CAPABILITIES, key=lambda item: (item['introduced_at'], item['id'])))


def capability_ids():
    return tuple(item['id'] for item in CAPABILITIES)


def requires_bot_version(change):
    """Classify a proposed capability without changing runtime state."""
    if not isinstance(change, dict):
        return False
    if change.get('pre_entry_gate_mode') == 'ENFORCE' or change.get('model_mode') == 'LIVE_FILTER':
        return True
    if change.get('model_mode') == 'SHADOW_READ_ONLY':
        return False
    return any(bool(change.get(key)) for key in ('affects_trade_selection', 'affects_trade_management',
                                                  'affects_sizing', 'affects_risk', 'affects_execution'))
