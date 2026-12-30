# Functional versioning and capability epochs

BinanceBot separates trading behavior from schemas, tooling and observability. The current candidate runtime is `v1.19-short-only-capital`, which keeps the capital in Futures and opens SHORTs only in a bearish BTC regime while LONG entries stay paused.

## Taxonomy

| Field | Meaning | Changes trading by itself? |
|---|---|---|
| `bot_version` | Effective entry, exit, risk, sizing and execution behavior | Yes |
| `strategy_version` | Named rule set; future epochs should replace vague values such as `current` | Potentially |
| `feature_schema_version` | Shape and semantics of passively captured features | No |
| `data_schema_version` | Persisted record format | No |
| `model_version` | Identity of an offline, shadow or live model | Only when it affects decisions |
| `capability_epoch` | A deployed capability independent of the bot label | Not necessarily |
| `release_version` | Human-facing group of commits and capabilities | No |

Fields must never be reused with a second meaning. The declarative registry is `trading/capability_history.py`.

## Behavioral boundary

`BEHAVIORAL_VERSION_CHANGE` requires a new `bot_version`: changes to signals, scoring, entry/exit filters, sizing, exposure, leverage, operational position limits, TP/SL, trailing, circuit breakers, Guardian close policy, decision-affecting reconciliation, execution assumptions, any rule that permits/blocks trades, or a model used in live decisions.

`NON_BEHAVIORAL_CAPABILITY_CHANGE` does not: UI, docs, logs, tests, auditors, Fake/Replay, passive observability, accounting ledger, presentation fixes, passive feature capture, offline analysis and behavior-preserving refactors.

## Trade ownership

- Canonical membership is always `bot_version` on `TRADE_OPEN`.
- A close never relabels the trade; a `:partial` inherits its base opening.
- Recovered records preserve opening evidence. Without it they are `legacy/unknown`; never infer the current runtime version.
- Future safe opening contracts may add `active_capability_epochs`, `feature_schema_version`, `pre_entry_gate_mode` and `model_version`. This task adds no writes.

Two immutable historical conflicts are allowlisted and remain warnings: `short_EWYUSDT_1783476970` and `short_SAMSUNGUSDT_1783477221`. Both opened as `v1.0-alpha`; partial/close events say `v1.1-observability-hardening`; their classification is `KNOWN_IMMUTABLE_HISTORICAL_VERSION_CONFLICT` and analytics membership remains the opening version. No backfill is permitted. Any other conflict is an error in strict validation.

## Gate and ML epochs

`preentry-audit-v1` is non-behavioral while `AUDIT_ONLY`. Moving to `ENFORCE` can block entries and therefore requires an approved future `bot_version` (recommended descriptive candidate: `v1.3-preentry-enforce`, not activated). Preconditions: at least 24 hours of observation, false-block review, tuned tolerances, validated freshness/protection/capacity, full tests, feature flag, rollback and changelog evidence.

`feature-capture-v2` is passive and independent. A read-only `model-shadow-v1` may use its own `model_version` without changing `bot_version`. A live `model-filter-v1` or `adaptive-sizing-v1` is behavioral and requires a new bot version, explicit rollout and compatibility tests.

## Statistical comparison

Compare by opening version and report period, sample size, win rate, PnL, expectancy, profit factor, drawdown, side, regime, capital and exposure. Do not compare raw PnL without sizing context, mix market periods silently, or claim causality. Report confidence intervals. A segment is insufficient when class/side/regime coverage is absent, temporal validation is not viable, or uncertainty is too broad for the decision; the dataset auditor and walk-forward tools provide the operative evidence.

## Releases

- v1.0: Core Trading Engine.
- v1.1: Observability Hardening.
- v1.2: Sizing v2.
- v1.2.x: reliability, accounting, replay and offline evaluation capabilities.
- v1.3: exact partial quantity integrity; remaining derives from confirmed executedQty.
- v1.4: Spot Long requires exchange status `TRADING` and deterministic 4xx order failures do not retry.
- v1.5: preventive Futures SHORT closes require attributable exchange evidence.
- v1.6: preventive Spot LONG closes require attributable exchange evidence.
- v1.7: all productive Spot LONG order quantities use fixed decimals; partial and OCO recovery remain capped to managed inventory.
- v1.8: the Guardian SHORT software stop-loss can execute (UTF-8 safe alert) and books a close only after the order is confirmed FILLED; a failed close keeps the position and its TP/SL (audit F-01/F-02). The cycle's SHORT software SL and stale exits use the same confirmed close, closed SHORTs cancel both TP and native SL, and transient lookups no longer erase the native SL id (audit F-19/F-20).
- v1.9: entry orders are idempotent (per-attempt client order id and lookup before any resend) and the HTTP layer never resends entry orders or transfers (audit F-03).
- v1.10: a LONG whose OCO ended without a fill (for example after a failed trailing replace) is re-protected, and a failed trailing replace no longer hides the missing OCO from the Guardian (audit F-26).
- v1.11: protective OCOs are idempotent (listClientOrderId and lookup after any create error, audit F-23); SHORT closes use the real smaller size (F-22); close alerts are sent once per episode (F-21); Guardian native-SL cleanup books the real fill (F-15).
- v1.12: operator-approved risk guards: persistent 3-SL blacklist (audit F-10), Guardian SL closes use the cycle risk rules (F-14), and at most 3 open positions in total (S-04).
- v1.13: earlier unconfirmed SHORT closes are booked (audit F-28); unknown protective OCO outcomes fall back to open lists and the Guardian keeps LONGs with locked balance (F-29); repeated alerts skip openclaw (F-21).
- v1.14: the volume filter uses the last closed 1h candle (operator-approved S-01); orphans with an unknown protective OCO outcome are tracked for adoption (F-30).
- v1.15: new LONG entries are paused by operator decision (S-05); the best would-be LONG candidate is recorded as rejected when the cycle scans LONGs.
- v1.16: trade PnL is net of estimated fees and the LONG entry cost includes the unsellable remainder (audit F-34); each close is booked in the capital ledger (F-33).
- v1.17: the weekly Spot dust conversion runs for real by default, skipping tracked LONG coins (F-35); a one-off script books the pre-v1.16 trading result in the ledger with operator confirmation (F-33).
- v1.18: the SHORT native stop-loss is a CONDITIONAL STOP_MARKET on the Binance Algo Order API instead of a rejected `/fapi/v1/order` STOP_MARKET; stale reduce-only algo stops are swept (audit F-38).
- v1.19: while LONG entries are paused, the capital stays in Futures in every regime and SHORTs open only in bearish BTC (S-06, operator-approved); a residual SHORT closed right after its partial is booked (audit F-40).

Validate read-only with `.venv/bin/python trading/check_version_consistency.py [--json|--explain|--strict]`.

## Durable pre-entry evidence epoch

`preentry-evidence-v1` succeeds `preentry-audit-v1` as non-behavioral observability. It does not affect trade selection, management, accounting or ML datasets and does not change `bot_version`, `strategy_version` or feature schemas. Candidate tolerance policies remain offline; connecting one to `safe_to_enter` or `entry_allowed` would be behavioral and requires separate authorization and versioning.

`preentry-tolerance-shadow-v2` is also non-behavioral while its result is only appended to evidence and replayed by read-only analysis. Its policy version is the additive identity; runtime remains `v1.4-spot-market-status-guard`. A registry capability should be added only with a truthful introducing commit, never by pointing at a prior unrelated commit. Feeding v2 into CURRENT, `safe_to_enter` or `entry_allowed` remains a behavioral change requiring separate approval and bot versioning.
