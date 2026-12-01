# Operations runbook

This document defines the stable, read-only procedure for reconstructing the
BinanceBot operational context. It must not contain credentials, authenticated
payloads, current balances or assumptions that replace fresh runtime evidence.

## Authority boundaries

Repository inspection, local edits and offline validation are reversible.
Push, deploy, `sudo`, systemd mutation, credential changes, historical rewrites
and any Binance order, cancellation, close, transfer or rebalance require
explicit authorization.

The effective production separation is release-based, not branch-based:

- Git integration currently uses `main`.
- `/opt/binancebot/current` selects the deployed immutable release.
- A commit on `main` is not live until an authorized release cutover changes
  the effective systemd target.

Never infer the deployed commit from the repository checkout alone.

## Read-only baseline

Run these commands without `sudo`:

```bash
cd /home/binancebot/BinanceBot
git status --short --branch
git rev-parse HEAD
git rev-parse origin/main
readlink -f /opt/binancebot/current
cat /opt/binancebot/current/.release-commit
cat /opt/binancebot/current/VERSION
systemctl show binancebot.timer binancebot.service \
  binancebot-guardian.timer binancebot-guardian.service \
  binancebot-dashboard.service binancebot-telegram.service \
  -p Id -p ActiveState -p SubState -p Result -p ExecMainStatus \
  -p WorkingDirectory
```

Use `.venv/bin/python` for repository Python commands. Inspect environment files
only by variable name; never print values.

The local healthcheck does not notify by default:

```bash
.venv/bin/python trading/healthcheck.py
```

`--notify` is an explicit external Telegram action. Do not use it during a
read-only audit unless notification was requested.

## Runtime layout

The installed base units may contain checkout paths, while effective systemd
drop-ins select `/opt/binancebot/current`. Always inspect effective properties,
not only unit-file text.

Immutable releases link approved mutable paths back to persistent storage,
including state, history, analytics, reports and Telegram cursor/alert state.
Those targets can change naturally while read-only validation runs. Classify
changes using timestamps, inode behavior, append boundaries and matching cycle
evidence; never restore them automatically.

## Safety evidence

Before any deploy or service interruption, require fresh evidence for:

- local positions and exchange-observed Futures positions;
- managed, orphan, unmanaged, unprotected and desynced counts;
- open and unknown orders;
- Futures reconciliation alignment;
- protection requirements for every managed position;
- pre-entry gate mode and freshness;
- effective release paths and rollback target.

`Result=success` is necessary but not sufficient: inspect recent application
logs for caught errors because a process can report an operational error and
still exit with status zero.

## Telegram boundary

Telegram is primarily a monitoring interface, but it is not wholly read-only.
`/futures_recovery_close SYMBOL CONFIRM` can submit one Futures MARKET
`reduceOnly` close for a persisted recovery candidate from the authorized chat.

Treat that command as a production mutation. Before relying on it, independently
audit status freshness, the canonical bot lock, current orders, position mode,
idempotency and concurrent bot/Guardian behavior. The preview command is not
authorization to execute the close command.

## Timeline retention

The current Timeline writer still uses destructive 5/4 MiB retention. The
multi-shard manifest, shadow migration and dual-reader tools are read-only and
do not protect production until an explicitly authorized writer/cutover change
is deployed.

Before cutover:

1. Capture a complete-line source prefix under an authorized temporary path.
2. Validate plain and gzip layouts, counts, checksums and logical fingerprint.
3. Prove dual-reader consumer equivalence and rollback by ignoring the manifest.
4. Account for concurrent bot and Guardian writers.
5. Publish shards/manifest only through an approved atomic procedure.
6. Keep the monolithic reader authoritative until post-cutover validation passes.

Never create a production manifest or shard merely because shadow validation
passed.

## Persistent status

[`OPERATIONS_STATUS.md`](OPERATIONS_STATUS.md) is a dated observation, not a
runtime authority. Refresh it after deployments, incidents or material storage
changes, and preserve the observation timestamp and evidence source.
