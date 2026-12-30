# 2026-12-30 — v1.19-short-only-capital

- Operator-approved S-06: while LONG entries are paused (`config.LONG_ENTRIES_PAUSED` in directional mode), the rebalance keeps 100% of the capital in Futures in every BTC regime, and SHORTs open only in a bearish one. The best neutral SHORT candidate is recorded as rejected (`SHORT entries only in bearish BTC while LONGs are paused (audit S-06)`) so the decision can be measured. Open positions keep being managed. Both rules end when LONGs are resumed.
- Audit F-40: when the rest of a SHORT is closed right after its partial take-profit (3 USDT or less), that close is now booked with its real fill as `PARTIAL_TP`; it used to leave no base close record. Past records are not rewritten. New `bot_version`.
- BotState recalculates the Spot/Futures target every cycle; the saved value used to be reused forever, so Telegram could show an old target. Display only.

# 2026-12-29 — Native stops are labelled SL

- Audit F-39: when the Guardian finds that Binance already executed the native stop, the close is recorded as `SL` instead of `GUARDIAN_SL`, which now means only a software close. Statistics count both as SL (`GUARDIAN_SL` used to fall in "Otros"), including past rows (the saved exit-reason totals are recounted from `trades.jsonl` at the next close); history is not rewritten. Labels only; no new `bot_version`.
- F-38 confirmed in production: 41 native stops placed without errors and all 12 stop-outs found by the Guardian since the deploy were executed by Binance.

# 2026-12-29 — Optional Claude Code agent service

- `binancebot-agent.service` (opt-in, `ops/install_claude_agent.sh`, `docs/CLAUDE_AGENT.md`) keeps `claude remote-control` open under its own user: no credentials, no sudo, read-only history, bounded memory and first in line for the OOM killer. `ops/auto_deploy.sh` stops it before each deploy and starts it again after any outcome; the next run does so if the deploy died. Ops only; no new `bot_version`. Takes effect after the operator runs both installers.

# 2026-12-16 — v1.18-native-algo-stops

- Audit F-38: since 2025-12-09 Binance rejects STOP_MARKET on `/fapi/v1/order` (-4120), so every SHORT ran with only the Guardian software stop. The native stop is now a CONDITIONAL STOP_MARKET on `/fapi/v1/algoOrder`; status, fill, cancel and replace use the algo endpoints, and stale reduce-only algo stops are swept per symbol. New `bot_version`.
- Profitability review (2026-12-16): since 2026-12-03, 57 SHORTs, +0.90 USDT net reconciled with Binance; strategy unchanged pending more data.

# 2026-12-11 — Auto-deploy notices and docs-only commits

- `ops/auto_deploy.sh`: "Deploy completado" and "Deploy fallido" are kept pending and retried on every run until sent (up to 24 h), once each. Commits that only change Markdown under `docs/` or at the repository root are not deployed and do not pause entries. Takes effect after the operator reinstalls the root copy (`sudo bash ops/install_auto_deploy.sh`).
- Operations: the one-time historical PnL adjustment (audit F-33) was applied by the operator; accounting is `ALIGNED`.

# 2026-12-11 — Capital observation and fee reconciliation fixes

- Audit F-37: the capital observation derives the Futures mark price when `/fapi/v2/account` omits it, so an open SHORT no longer makes the accounting `INCOMPLETE_DATA`. Fee reconciliation only treats trades of the same side as overlapping, retries the earlier false AMBIGUOUS rows once, and its summary uses the latest row per trade. Accounting only; no new `bot_version`.

# 2026-12-09 — Preventive BTC alert: one at the close, one at the end

- Audit F-36 follow-up: an episode now ends when BTC is back inside the entry-pause band (`BTC_MOMENTUM_PAUSE_PCT`) and sends a single "Terminó el cierre preventivo" notice. While an episode is active nothing is resent on any channel (Telegram or openclaw). Notification-only; no new `bot_version`.

# 2026-12-04 — Preventive BTC alert noise

- Audit F-36: "cierre preventivo de LONGS/SHORTS" alerts are sent only while a position of that direction is open (with the count), and a direction rearms only after BTC moves 1.5 points back from the close threshold. The preventive close itself is unchanged; no new `bot_version`.

# 2026-12-03 — Fix: deploy rollback of 8086352

- `CycleRunner.run` had local `import logging` statements that made `logging` local to the whole function; the `except` around the new funding sync raised `UnboundLocalError` and the canary rolled back. Local imports removed; an AST test prevents them.
- `funding_ledger.sync` no longer queries Binance before `FUNDING_START` (Binance rejected a start after the end).

# 2026-12-03 — Futures funding in the capital ledger

- Audit F-33: `trading/funding_ledger.py` reads `/fapi/v1/income` (`FUNDING_FEE`, signed GET) once an hour and books each event once as `funding_fee` (`funding:<tranId>`, event time as timestamp).
- Only events from 2026-12-04 on, and after the historical PnL adjustment once it exists (that adjustment already absorbs earlier funding).
- The trading state, trades.jsonl and the daily-loss PnL are untouched; no new `bot_version`.

# 2026-12-03 — Exchange fee reconciliation

- Audits F-33/F-34: `trading/fee_reconciliation.py` reads the fills of each closed trade from Binance (signed GETs only; up to 3 trades per cycle, at least 10 minutes after the close) and computes the PnL with the real commissions. It appends one line per trade to `data/history/fee_reconciliation.jsonl` and books exchange minus estimated once in the capital ledger (`fee-reconcile:<id>`).
- Overlapping trades of the same symbol are marked `AMBIGUOUS`; quantity mismatches, windows over 7 days and HTTP 4xx are `MISMATCH`; trades closed before the historical adjustment are `COVERED_BY_HISTORICAL_ADJUSTMENT`. None of them books anything. Network errors, 429 and 5xx are retried the next cycle. The job runs after the state is saved, with a 20-second budget.
- trades.jsonl, the trading state and the daily-loss PnL are untouched, so trading decisions do not change and there is no new `bot_version`.
- The Telegram Capital page shows the reconciled count, estimated vs exchange PnL and the real commissions.

# 2026-12-03 — Spot coins in the Capital page

- Audit F-35: the Telegram Capital page shows "Con monedas Spot (mercado)" under Total and "Monedas fuera de posiciones" under Spot, from the read-only live observation (`spot_untracked_coins_value`). An incomplete observation shows "No disponible", never 0.
- `spot_real`, used by the rebalance, is unchanged. UI only; no new `bot_version`.

# 2026-12-03 — Dust cleaning v1.17

- New runtime `v1.17-dust-cleaning`; existing trades retain their opening version.
- Behavioral capability `dust-cleaning-v1` is anchored to commit `68ac5312b6b1a98bb6383cc8db706b7582c43268`.
- Operator-approved (2026-12-03): `AUTO_CLEAN_DUST` defaults to `True` and `DUST_CLEAN_DRY_RUN` to `False`. On `DUST_CLEAN_DAY` (Monday) the cycle converts Spot coins worth under 5 USDT to BNB, one asset per hour; USDT, USDC, BNB and the coins of a tracked LONG position are never converted. The `.env` can still disable it (audit F-35, partial).
- Operator-approved (2026-12-03): `trading/record_historical_pnl_adjustment.py` books once the pre-v1.16 trading result missing from the capital ledger. Read-only by default; `--apply --amount X` writes one `realized_pnl` entry only when the freshly computed difference matches X (audit F-33).
- New LONG entries stay paused (S-05).

# 2026-12-03 — Net PnL accounting v1.16

- New runtime `v1.16-net-pnl-accounting`; existing trades retain their opening version and their recorded (gross) PnL.
- Behavioral capability `net-pnl-accounting-v1` is anchored to commit `e1b775df925e5b5a831f62b803500fb70706883b`.
- Audit F-34: every close path (cycle, Guardian, LONG/SHORT partials, preventive closes) now subtracts estimated fees on both notionals through `trading/trade_pnl.py`, instead of `(exit - entry) * qty * (1 - 2 * fee)`, which booked a trade closed at entry as 0. New LONG positions store `entry_cost_usdt` and `entry_managed_qty`, so the unsellable remainder of the buy is charged as cost.
- Fee estimates: `SPOT_FEE_RATE` 0.1% (no BNB discount) and `FUTURES_FEE_RATE` 0.05% (standard taker).
- Audit F-33: each close books its net PnL in `data/history/capital_ledger.jsonl` once per trade id. Earlier closes are not backfilled (operator approval required), so the accounting status stays `UNEXPLAINED_DIFFERENCE` until then.
- The daily PnL that feeds the daily-loss limit is now net, which makes that limit stricter.
- Data note: compare PnL, win rate and profit factor only within `bot_version` >= v1.16; earlier versions report gross PnL. A trade at breakeven now counts as a small loss.
- New LONG entries stay paused (S-05).

# 2026-12-03 — LONG entry pause v1.15

- New runtime `v1.15-long-entry-pause`; existing trades retain their opening version.
- Behavioral capability `long-entry-pause-v1` is anchored to commit `3384b09b969d5163f3a90733e4d12c26882934dd`.
- Operator-approved S-05: new LONG entries are paused (`config.LONG_ENTRIES_PAUSED`). When the cycle would otherwise scan LONGs (LONG capacity from Spot capital and no other pause), it records the best LONG candidate as a rejected signal with its score (`LONG entries paused by operator (audit S-05)`) and relabels it 'rejected' in the decision snapshot. Open LONG positions, rebalance, SHORT entries, scoring, sizing and TP/SL are unchanged. BotState shows "LONG pausado por el operador".
- Data note: from v1.15 the LONG/SHORT trade mix reflects the pause; compare sides by `bot_version`, and use the rejected LONG signals for the counterfactual.
- Opened F-33 (capital ledger never receives realized PnL), F-34 (recorded trade PnL is gross and, for LONG Spot, does not match exchange fills) and F-35 (Telegram capital ignores Spot coins), with evidence from read-only Binance queries.

# 2026-12-03 — ENOSPC hardening (F-31 follow-up, F-32)

- `ops/auto_deploy.sh` also prunes the deploy work dirs left in `/var/tmp`: every `binancebot-candidate-validation-*` sandbox and all but the 3 newest `binancebot-immutable-deploy-*` dirs, never while a deploy runs or a process uses them.
- New `trading/jsonl_append.py`: JSONL appends write a whole line or nothing (flock, rollback by truncate on failure, new line after a cut tail). Used by every `data/history` JSONL writer, so a full disk no longer leaves truncated lines that make the data audit block deploys (audit F-32). Non-behavioral: no new `bot_version`.
- Incident record: on 2026-12-03 the VPS disk filled up (releases, venvs and `/var/tmp` deploy dirs). The operator approved freeing ~11 GB and quarantining 6 truncated JSONL lines into `data/history/backups/` (details in F-31 and F-32).

# 2026-12-03 — Auto-deploy release retention (ops)

- `ops/auto_deploy.sh` prunes old immutable releases and their venvs every run, keeping the current release and the 2 most recent others (`AUTO_DEPLOY_KEEP_RELEASES`); nothing building or in use is touched (audit F-31).
- Failed or rolled-back releases never count among the kept ones.
- Below `AUTO_DEPLOY_MIN_FREE_MB` (1024) free on the releases filesystem, it alerts CRITICAL once a day (also when up to date) and skips a pending deploy before waiting for flat, so entries are not paused.
- Ops-only change: no bot runtime behavior changes and no new `bot_version`. Takes effect after `sudo bash ops/install_auto_deploy.sh` on the VPS.

# 2026-12-03 — Closed-candle volume filter v1.14

- New runtime `v1.14-closed-candle-volume`; existing trades retain their opening version.
- Behavioral capability `closed-candle-volume-v1` is anchored to commit `29be2be77cc68738e8919429386edd43f6cd1c14`.
- Operator-approved S-01: the relative volume filter compares the last closed 1h candle with the average of closed candles; the 0.5 threshold is unchanged. Early-hour candidates are no longer discarded for the partial volume of the candle in progress.
- F-30: an orphan whose protective OCO outcome is unknown is tracked without an OCO id, so the next cycle adopts the live OCO or re-places one. Explicit 4xx rejections are no longer flagged as unknown.
- S-02 and S-03 stay unchanged (agent recommendation; the operator approved only S-01).
- Data note: the `volume_ratio` candidate feature now means last closed candle / closed-candle average; split analyses by `bot_version` around v1.14.

# 2026-12-03 — Execution follow-ups v1.13

- New runtime `v1.13-execution-follow-ups`; existing trades retain their opening version.
- Behavioral capability `execution-follow-ups-v1` is anchored to commit `e194d7451b2f4692aa926020115650b12df96349`.
- A SHORT closed in several attempts books what each earlier unconfirmed close executed (audit F-28).
- Protective OCO creation falls back to `openOrderList` when the direct lookup fails; the Guardian keeps a LONG whose coins are locked (or whose locked balance cannot be read) instead of treating it as closed (F-29).
- A SHORT found flat, or closed by its native stop, also books its earlier unconfirmed closes and estimates only the rest at the mark price (F-28).
- The Guardian ignores dust locks below the exchange minimums and reports an unreadable locked balance as `balance_unknown` (F-29).
- openclaw does not receive again a message it already delivered in the active episode; failed sends and different messages still go through (F-21 follow-up).
- Registered F-30: callers of the protective OCO still ignore an unknown outcome.
- Deploys happen only with zero exposure, now the documented policy (F-12).

# 2026-12-03 — Approved risk guards v1.12

- New runtime `v1.12-approved-risk-guards`; existing trades retain their opening version. Operator-approved changes.
- Behavioral capability `approved-risk-guards-v1` is anchored to commit `6aebfca8a45681a78cf9a720fc13ba5b5a01a754`.
- The "3 SL in 5 days" blacklist is persisted and only rehabilitated once the symbol has fewer than 2 SLs in 5 days (audit F-10).
- Guardian SL closes use the cycle's risk rules: breakeven halves after a partial TP are not consecutive SLs; post-SL skip, SL history and the daily loss limit apply (F-14).
- At most `MAX_OPEN_POSITIONS = 3` open positions in total; further entries are skipped (S-04). Entry frequency can drop versus v1.11.

# 2026-12-03 — Test isolation, docs and observability cleanups

- No trading decision changes (`bot_version` unchanged).
- Test processes get dummy Binance keys from the offline guard, so every test module imports on its own and a real `.env` never fills them (audit F-13). OCO lookup sleeps are mocked in tests (about 15 s less per run).
- Test processes never write real runtime files: residual and Futures reconciliation status, `trades_log.txt` and `analysis_log.txt` (F-27).
- The dynamic blacklist is written atomically through the release symlink (F-18).
- A cycle paused by a pending deploy reports `MAINTENANCE`/`DEPLOY_DRAIN` instead of `IDLE_NO_SIGNAL`, visible in Telegram Diagnóstico (F-25).
- Mojibake repaired in `cycle_runner.py` and `bot.py`, BOM removed (F-17); the default rejection reason stored in the timeline changes from `sin candidatos vÃ¡lidos` to `sin candidatos válidos`; README, VERSION_HISTORY and ROADMAP point to `VERSION` instead of stale versions (F-16).

# 2026-12-03 — Protective order idempotency v1.11

- New runtime `v1.11-protective-order-idempotency`; existing trades retain their opening version.
- Behavioral capability `protective-order-idempotency-v1` is anchored to commit `74d85cfe9097f13c417baac37ce8770030040136`.
- Every protective OCO carries its own `listClientOrderId`; after any create error the list is looked up by that id and reused when it exists, so a lost response no longer ends in an emergency sell or `recovery_pending` (audit F-23). A LONG entry also adopts its own `EXECUTING` OCO before any emergency exit.
- SHORT closes (cycle and Guardian) re-read `positionRisk` and use the real size when it is smaller than the local quantity (F-22).
- Close failure alerts use a stable `event_key` per position and are re-armed when the close is confirmed or the price recovers (F-21).
- Guardian cleanup after a native STOP_MARKET books the order's real fill (F-15).
- v1.10 was deployed on 2026-12-03 (release `61a9880`).

# 2026-12-03 — Deploy data validation no longer holds history in memory

- Tooling only, no runtime change (`bot_version` unchanged; the audit report is byte-identical): `audit_data_quality.py` validates history JSONL files line by line and keeps records only for `trades`, `features` and `capital_ledger`, which later checks need.
- Operational state and pre-entry gate evidence are also read line by line (keeping only counters), and ML source hashes are computed in chunks.
- On the VPS the candidate's data validation held every history line in memory and was OOM-killed (~725 MB on a ~1 GB host), so v1.10 could not deploy. A 160 MB synthetic timeline now peaks at ~18 MB instead of ~840 MB.

# 2026-12-03 — Auto-deploy recovers from interrupted builds

- Ops only, no runtime change (`bot_version` unchanged): `ops/auto_deploy.sh` removes leftovers of interrupted attempts before deploying (`*.building` and a venv renamed before its release). It only removes plain directories, never the active release or venv, and never while a deploy runs or any process references them. An OOM-killed validation therefore no longer ends in a permanent `BLOCKED_INCOMPLETE_CANDIDATE_EXISTS`.
- An `inflight-<commit>` marker and the deploy output are persisted, so a run killed together with its systemd unit is still counted. A deploy interrupted before the cutover pause is retried at most 3 times; once the pause started it fails closed with a CRITICAL alert.
- Requires re-running `sudo bash ops/install_auto_deploy.sh` on the VPS to refresh the root copy.

# 2026-12-03 — LONG OCO protection recovery v1.10

- New runtime `v1.10-long-oco-protection-recovery`; existing trades retain their opening version.
- Behavioral capability `long-oco-protection-recovery-v1` is anchored to commit `bcdd187aae4afd6146f2ab6c925aaa11d8dc8b24`.
- A LONG whose OCO list finished without any filled leg drops the dead id and re-places protection on the next cycle (audit F-26).
- When the trailing stop cancels the OCO and the replacement fails, a CRITICAL alert is sent and the dead id is cleared unless the exchange still reports the old OCO as EXECUTING, so the Guardian software SL covers the position.
- Before re-placing, or when a trailing replace fails ambiguously, a live OCO for the symbol that no other position owns is adopted (lost POST responses no longer leave coins locked behind an empty id).
- A recovery MARKET sell under the SL is booked only when it fills; locked balance is never booked as a manual close; legs partially executed before the list ended are recorded in `oco_partial_fills` with an URGENT alert; order lists the exchange no longer knows (-2011/-2013) count as dead.
- Test processes clear proxy variables so a loopback proxy cannot tunnel past the offline guard (F-11 follow-up).
- v1.9 was deployed on 2026-12-03 (release `2077d25`).

# 2026-12-03 — Idempotent entry orders v1.9

- New runtime `v1.9-idempotent-entry-orders`; existing trades retain their opening version.
- Behavioral capability `idempotent-entry-orders-v1` is anchored to commit `05b36c13601fdf31c5254a48951c52e9c9d4af49`.
- LONG/SHORT entries carry a per-attempt `newClientOrderId`; after a timeout, reset or 5xx the order is looked up by that id before any resend, so a lost response can no longer duplicate a position (audit F-03).
- The HTTP layer no longer resends Spot BUYs, non-reduceOnly Futures orders, wallet transfers or dust conversion; rate limits, Spot SELL exits, OCO and reduceOnly protection orders and GETs keep retrying.
- Earlier ambiguous attempts are re-checked by client id right before any resend; a SHORT is not opened when its leverage cannot be confirmed.
- Partial LONG exits whose fee is charged in the base asset (BNB) are reconciled and protected instead of locked without protection (audit F-24, production incident).
- New entries pause while an automatic deploy waits for zero exposure (`deploy-entry-drain-v1`), so pending releases no longer wait indefinitely.
- Risk pauses keep managing open positions (F-04); state is saved atomically and right after every entry (F-05, F-06); Guardian LONG keeps positions when balance is unknown (F-07); a failed BTC read skips entries and rebalance (F-08).
- v1.8 was never deployed on its own: the auto-deploy goes from v1.7 to v1.9 when the bot is flat.

# 2026-12-01 — Guardian SHORT close safety v1.8

- New runtime `v1.8-guardian-short-close-fix`; existing trades retain their opening version.
- Behavioral capability `guardian-short-close-confirmation-v1` is anchored to commit `4edc6e751796b643b2dbb14661f65ddfd34dd4b0`.
- Guardian SHORT software SL alert no longer raises `UnicodeEncodeError`, so the fallback close actually runs (audit F-01).
- A Guardian SHORT close is booked only when the order is confirmed FILLED; failed, expired, partial or unconfirmed closes keep the position, its TP and native SL (audit F-02).
- The cycle's SHORT software SL and stale exits use the same confirmed close; unconfirmed closes keep the position (audit F-19). Once a SHORT is gone or confirmed closed, both TP and native SL are cancelled.
- A transient native SL lookup error no longer erases `sl_order_id` (audit F-20).
- Audit findings and their resolutions are tracked in `docs/AUDIT_FINDINGS.md`.
- No strategy, scoring, sizing, TP/SL levels, LONG Guardian, preventive exits or historical-data changes.

# 2026-08-17 — Spot market status guard v1.4

- New runtime `v1.4-spot-market-status-guard`; existing trades retain their opening version.
- Behavioral capability `spot-market-status-guard-v1` is anchored to implementation commit `7f3c8dcffdeb699a913b6324159b88a081b04d22`.
- Spot Long rejects symbols whose exchange status is not `TRADING` before any order POST.
- Deterministic Binance 4xx order errors are not retried; transient rate-limit, server and network failures keep bounded retries.
- Binance error alerts retain sanitized code/message context without credentials or signatures.
- No strategy, scoring, sizing, TP/SL, Guardian, SHORT or historical-data changes.

# 2026-07-25 — Partial quantity integrity v1.3

- SHORT partials use Decimal, symbol stepSize and confirmed executedQty; remaining is exact subtraction.
- Unknown or mismatched outcomes remain reconciliation-pending; protection quantity follows the aligned remainder.
- New runtime `v1.3-partial-quantity-fix`; existing trades keep opening version; no backfill.

# 2026-07-25 — AMD residual corrective accounting

- Recorded the exchange-confirmed AMDUSDT 0.01 residual cleanup as idempotent REALIZED_PNL net of fee plus informational COMMISSION.
- Preserved the original CLOSED trade and trade counts; added auditor and regression coverage for the 0.03 odd-step split.
- No strategy, sizing, order payload, gate mode or bot version changed.

# 2026-07-22 — Durable pre-entry gate evidence

- Added forward-only sanitized GATE_EVALUATION/GATE_ENTRY_OUTCOME evidence with deterministic identity and Decimal metrics.
- Added offline CURRENT/STEP/RELATIVE/NOTIONAL/COMBINED policy analysis, read-only CLI and auditor checks.
- No tolerance, gate decision, entry behavior, Binance read/payload, strategy or bot version changed.

# 2026-07-21 — Telegram presentation polish

- Home compacta, Diagnóstico con detalle técnico y gate AUDIT_ONLY explícito.
- Neutral/Sideways consolidado sólo en presentación; símbolos paginados y progreso schema v2 liviano.
- Sistema usa estado persistido y Timeline mantiene Operativo por defecto con hora UY.

# 2026-07-21 — Biblioteca sanitizada de incidentes Replay

- Seis regresiones offline permanentes: ADA stale Spot, SOL orphan Futures, ONDO→XRP parcial, OCO post-fill, cierre Spot externo con dust y timeout incierto.
- Evidencia observada, datos sanitizados/sintéticos, inferencias, supuestos y faltantes quedan separados por schema y validados.
- Ninguna fixture se presenta como full fidelity ni sirve para validar PnL.

# 2026-07-21 — ReplayClient offline determinístico

- Tapes schema v1 inmutables, fingerprint canónico y cursor monotónico.
- Replay fixture, observación grabada e historia parcial con faltantes explícitos.
- Reutilización de FakeExchangeState para precios, balances, posiciones, órdenes, fills, OCO, errores, pausas, reconciliación y eventos operativos.
- Runner/CLI sin red, sin fallback productivo y sin integración live.

# 2026-07-21 — Passive pre-entry feature context v2

- Added forward-only feature schema/capture versioning.
- Added local pre-entry trend, momentum, volatility, volume, structure, BTC, risk and position-context features without new exchange calls.
- Added the read-only semantic audit, readiness gate and benchmark.
- Strategy, scoring, sizing, order payloads, bot version and historical records remain unchanged.

# 2026-07-21 — Pre-entry state/exchange safety gate

- Added a unified read-only safety evaluation with stable status codes and composable checks.
- Integrated AUDIT_ONLY before LONG/SHORT openings; ENFORCE remains inactive pending production observation.
- Added FakeBinanceClient end-to-end coverage, read-only CLI and compact BotState/timeline evidence.
- Strategy, scoring, sizing, TP/SL, Guardian, reconciliation, payloads and bot version remain unchanged.

# 2026-07-21 — Persistent operational gap evidence

- Added canonical operational states, transition evidence, spaced heartbeats and compact cycle completion.
- Added reproducible persisted-evidence-only gap analysis and explicit maintenance evidence CLI.
- Split Timeline views into Operational, Diagnostic and Debug without rewriting history.
- Trading logic, gate mode, Binance payloads and runtime version remain unchanged.

# Changelog

## v1.3-partial-quantity-fix — 2026-07-25

- Corrige el split SHORT impar: remaining = initial normalizada - executedQty confirmado.
- Usa Decimal y stepSize; mismatch o resultado desconocido queda pendiente de reconciliación.
- Preserva bot_version de apertura; sin backfill ni cambios al cleanup AMD.


Resumen de capacidades desplegadas. El historial Git conserva el detalle de cada cambio; este documento registra hitos de alto nivel sin inventar versiones runtime ni fechas no formalizadas.

Las releases agrupan documentación; `bot_version` identifica comportamiento de trading y las capability epochs identifican capacidades desplegadas. El registro canónico y su evidencia por commit están en `trading/capability_history.py`; ver `VERSIONING_POLICY.md`.

## v1.0 — Core Trading Engine

- Motor modular con ciclos y lock local.
- Long Spot y Short Futures.
- TP/SL, OCO, partial take profit, trailing y stale exit.
- Guardian de SL independiente.
- Rebalance inicial Spot/Futures.
- Cooldowns, pausa por racha de SL y guardrails de capital.
- Telegram y dashboard read-only iniciales.

## v1.1 — Observability Hardening

- Timeline cronológico y snapshots de decisiones.
- Memoria histórica JSONL y Feature Store pasivo.
- Analytics Engine, Insights Engine base y Trade Inspector.
- Auditor de calidad con agrupación por versión.
- Metadata `bot_version`, `strategy_version` y `data_schema_version` en nuevos registros.
- Telegram avanzado con estadísticas, timeline, insights y diagnóstico.
- Reconciliación de posiciones Futures observadas frente al estado local.

## v1.2 — Sizing v2

- Runtime vigente: `v1.2-sizing-v2`.
- Exposición Spot distribuida por slots Long disponibles.
- Exposición Futures definida como notional y margen derivado por leverage.
- Persistencia de versión de apertura en nuevos trades.
- Métricas históricas por versión de apertura y vista paginada en Telegram (`4566c32`).

## v1.2.x — Reliability & Accounting capability updates

Estos cambios son capabilities posteriores dentro de la versión runtime `v1.2-sizing-v2`; no constituyen nuevas etiquetas runtime.

### Diagnóstico y calidad

- Diagnóstico reproducible de rendimiento por versión (`d69402f`).
- Diagnóstico exploratorio específico de SHORT, sin cambios de estrategia (`ec4bc57`).
- Clasificación del auditor en errores críticos, warnings operativos, legacy, informativos y aceptados (`970bd97`).
- Los gaps sin evidencia reproducible permanecen operativos.

### Reconciliación

- Reconciliación automática e idempotente de rebalance pendiente cuando capital observado y targets ya están alineados (`335da04`).
- Reconciliación conservadora de posiciones Spot stale, sin crear cierres ni PnL (`5fc9fe6`).
- Distinción observable entre capacidad operativa, capacidad objetivo y exceso no incrementable (`3134e76`).

### Capital ledger y contabilidad

- Flujos externos de depósito/retiro separados del rendimiento (`5af249f`).
- Capital ledger schema v2, convención contable explícita y bootstrap seguro/idempotente (`8ded902`).
- Bootstrap productivo aplicado; contabilidad confiable desde `2026-07-20T21:47:14Z`.
- `REALIZED_PNL` neto de trading fees, `TRADING_FEE` informativo y `FUNDING_FEE` firmado.
- PnL Trading y ROI Trading calculados desde el inicio contable, sin reconstruir actividad previa.
- Observación read-only de uPnL Spot y Futures, con desglose por posición y fallos explícitos ante datos incompletos (`3134e76`).

### Telegram

- PnL unificado entre Home y Estadísticas.
- Capital real/usado/libre por wallet.
- PnL abierto total.
- Métricas contables, PnL Trading, ROI y uPnL Spot/Futures.
- Métricas y diagnósticos por versión y SHORT.
- Presentación de capacidad operativa frente a target visual.

## Convención de mantenimiento

- `VERSION` y `trading/version_history.py` son la fuente runtime; no se cambian por cada fix sin una decisión explícita de capability epoch.
- Este changelog se actualiza por capacidad desplegada, no por cada commit.
- Los cambios futuros de estrategia o ML deben registrarse como una fase/versionado separado antes de afectar live.
- `feature-capture-v2`, Replay, accounting y los experimentos offline son capabilities no conductuales de v1.2.x. `preentry-audit-v1` continúa OBSERVING/AUDIT_ONLY.
- Un gate ENFORCE o filtro ML live exige una nueva `bot_version` aprobada; todavía no existe v1.3.
