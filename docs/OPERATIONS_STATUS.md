# Operational status snapshot

Observed at: `2026-09-13T06:04:23Z`

This is a reconstruction checkpoint. Runtime files and exchange state may change
after the timestamp; obtain fresh evidence before any production action.

## Git and release

- Git branch: `main` before local diagnostic work.
- Git integration commit: `2b210e7201cf1fe1f4e72004cf58548985004320`.
- `origin/main`: same commit at observation time.
- Production release commit: `44fe2268deae2dd8c2d0ec05888ca0c1d82d5133`.
- Git version: `v1.6-preventive-spot-close-fix`.
- Deployed version: `v1.5-preventive-futures-close-fix`.
- The v1.6 cutover was intentionally deferred while positions were open.
- During the audit, the remaining WLDUSDT position closed naturally; the last
  observed Futures reconciliation had zero positions and was aligned. This does
  not authorize deployment without a new pre-cutover check.

Local diagnostic branch:

- `codex/healthcheck-reconciliation`
- Commit `e4f7c1f`: terminal Spot reconciliations no longer appear as unexplained
  analytics/state mismatches, and healthcheck notification is opt-in.
- Not pushed and not deployed at this snapshot.

## Services

- Bot timer: active/waiting; bot service is a successful oneshot between cycles.
- Guardian timer: active/waiting; Guardian service is a successful oneshot
  between cycles.
- Dashboard: active/running.
- Telegram: active/running.
- Effective working directory: `/opt/binancebot/current`.

## Current prioritized work

1. **P1 — Timeline retention:** `timeline.jsonl` was 4,705,829 bytes, 89.76% of
   the 5 MiB destructive-rotation threshold, with 537,051 bytes of headroom.
   Current shadow and dual-reader validation passed for 5,601 logical records;
   no production manifest or shard exists.
2. **P1 — Health alignment:** local fix committed and validated; publication and
   deployment remain unauthorized.
3. **P2 — Telegram recovery boundary:** command is intentionally mutating but
   lacks canonical locking, explicit status-age rejection and request
   idempotency. No recovery candidate existed at observation time.
4. **P2 — Local secret-file permissions:** repository `.env` was mode `664`;
   the effective `/etc/binancebot/runtime.env` was `640`. No credential exposure
   was reported, but local permissions should be corrected through an explicit
   operational task.
5. **P2 — Documentation:** reconcile remaining mutable-path, version and release
   claims with the immutable production layout.

## Known historical debt

- Append-only Spot open events can remain without financial close events after
  a terminal state reconciliation. The current state contains 213 explicit
  reconciliation tombstones: 199 closed-on-exchange and 14 stale non-operable
  quantities. Do not backfill or relabel those records silently.
- Version consistency permits only the documented immutable EWYUSDT and
  SAMSUNGUSDT historical opening-version conflicts.
- Multi-shard storage remains shadow-only.

## Validation evidence

- Full offline suite: 850 tests, OK.
- Version consistency strict: 0 errors; four authorized historical warnings.
- Data-quality auditor: 0 critical errors, 0 recent operational warnings,
  operational state OK.
- Timeline shadow: valid; plain/GZIP fingerprints equal.
- Timeline dual-reader: valid; effective source remains monolithic-only.
- No Binance mutation, restart, deploy or push was performed.
