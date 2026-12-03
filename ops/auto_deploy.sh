#!/usr/bin/env bash
# Timer-driven automatic deployment of origin/main.
#
# Runs as root from binancebot-auto-deploy.timer. Each run is cheap and
# idempotent:
#   1. fetch origin/main as the binancebot user;
#   2. exit quietly when the running release already is origin/main;
#   3. wait (exit, retry next tick) while the bot holds any open position;
#   4. otherwise fast-forward the worktree and run the existing
#      ops/deploy_immutable_release.sh, which keeps all of its own fresh
#      GET-only safety gates, cutover checks and automatic rollback.
#
# It never places orders, never edits state and never forces anything. A
# commit whose deploy failed or rolled back is not retried automatically:
# a newer commit on origin/main (or removing its marker) is required.
# Operator-facing events are sent once per commit through Telegram.

if [[ "${BASH_SOURCE[0]}" != "$0" && "${AUTO_DEPLOY_HARNESS:-}" != "1" ]]; then
  printf '[AUTO_DEPLOY] BLOCKED_SOURCED_EXECUTION\n'
  return 1
fi

set -Eeuo pipefail

WORKTREE="${AUTO_DEPLOY_WORKTREE:-/home/binancebot/BinanceBot}"
CURRENT_LINK="${AUTO_DEPLOY_CURRENT_LINK:-/opt/binancebot/current}"
STATE_DIR="${AUTO_DEPLOY_STATE_DIR:-/var/lib/binancebot-auto-deploy}"
LOCK_FILE="${AUTO_DEPLOY_LOCK_FILE:-/run/binancebot-auto-deploy.lock}"
BOT_USER="${AUTO_DEPLOY_BOT_USER:-binancebot}"
DEPLOY_SCRIPT="${AUTO_DEPLOY_DEPLOY_SCRIPT:-${WORKTREE}/ops/deploy_immutable_release.sh}"
# Read by the bot (trading/deploy_drain.py): while present and fresh, the cycle
# opens no new positions so the bot reaches zero exposure and the deploy runs.
DRAIN_FLAG="${AUTO_DEPLOY_DRAIN_FLAG:-/run/binancebot-deploy-drain}"
# Never pause entries for one release longer than this: a position that never
# closes (e.g. locked in recovery) must not halt trading indefinitely.
DRAIN_MAX_SECONDS="${AUTO_DEPLOY_DRAIN_MAX_SECONDS:-86400}"
RELEASES_ROOT="${AUTO_DEPLOY_RELEASES_ROOT:-/opt/binancebot/releases}"
VENVS_ROOT="${AUTO_DEPLOY_VENVS_ROOT:-/opt/binancebot/venvs}"

drain_on() {
  touch "$DRAIN_FLAG" 2>/dev/null && chmod 0644 "$DRAIN_FLAG" 2>/dev/null || say "DRAIN_FLAG_WRITE_FAILED"
}

drain_off() {
  rm -f "$DRAIN_FLAG" 2>/dev/null || true
}

# Drain entries for this target, at most DRAIN_MAX_SECONDS since it started.
drain_for_target() {
  local target="$1" since_file="${STATE_DIR}/drain-since-${1}" since now
  [[ -e "$since_file" ]] || date +%s > "$since_file"
  since="$(cat "$since_file" 2>/dev/null || date +%s)"
  now="$(date +%s)"
  if (( now - since > DRAIN_MAX_SECONDS )); then
    drain_off
    say "DRAIN_EXPIRED target=${target}"
    notify_once drain-expired "$target" CRITICAL "Deploy bloqueado" \
      "El bot no quedó sin posiciones en $(( DRAIN_MAX_SECONDS / 3600 )) h para desplegar ${target:0:7}. Reanudo entradas nuevas; revisar posiciones que no cierran."
    return 0
  fi
  drain_on
}

say() {
  printf '[AUTO_DEPLOY] %s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"
}

as_bot() {
  if [[ "$(id -un)" == "$BOT_USER" ]]; then
    "$@"
  else
    runuser -u "$BOT_USER" -- "$@"
  fi
}

bot_git() {
  as_bot git -C "$WORKTREE" "$@"
}

# Send a Telegram alert through the running release's own alert module.
# Never fails the run: notification problems are only logged.
notify() {
  local level="$1" title="$2" message="$3"
  if [[ -n "${AUTO_DEPLOY_NOTIFY_CMD:-}" ]]; then
    "$AUTO_DEPLOY_NOTIFY_CMD" "$level" "$title" "$message"
    return
  fi
  local runtime python
  runtime="$(readlink -f "$CURRENT_LINK" 2>/dev/null || true)"
  python="${runtime}/.venv/bin/python"
  if [[ -z "$runtime" || ! -x "$python" ]]; then
    say "NOTIFY_SKIPPED no runtime python"
    return 1
  fi
  # Deploy events must reach the operator even when routine Telegram alerts are
  # disabled or filtered by level: fall back to a direct send with the same
  # configured bot token and chat id. Exit status reports whether it was sent.
  if as_bot env -C "$runtime" PYTHONPATH="${runtime}/trading" PYTHONDONTWRITEBYTECODE=1 \
    "$python" -c '
import sys, telegram_alerts as t
level, title, message = sys.argv[1:4]
if t.send_telegram_alert(level, title, message):
    raise SystemExit(0)
_, token, chat_id, _, _ = t._configured()
ok = bool(token and chat_id) and t._send_raw(token, chat_id, t._format_alert(level, title, message))
raise SystemExit(0 if ok else 1)
' "$level" "$title" "$message" >/dev/null 2>&1; then
    return 0
  fi
  say "NOTIFY_FAILED ${title}"
  return 1
}

# Notify at most once per (event, commit) pair; a failed send is retried on
# the next run because the marker is written only after a successful send.
notify_once() {
  local event="$1" commit="$2" level="$3" title="$4" message="$5"
  local marker="${STATE_DIR}/notified-${event}-${commit}"
  [[ -e "$marker" ]] && return 0
  if notify "$level" "$title" "$message"; then
    touch "$marker"
  fi
  return 0
}

deploy_process_running() {
  command -v pgrep >/dev/null 2>&1 || return 0  # cannot tell: assume running
  pgrep -f -- 'deploy_immutable_release[.]sh' >/dev/null 2>&1
}

# A deploy interrupted before cutover (OOM killer, reboot, failed validation)
# leaves the target's *.building directories behind, and every later attempt
# then stops at BLOCKED_INCOMPLETE_CANDIDATE_EXISTS. They are never part of
# the running release: remove them while no deploy process is running.
clean_interrupted_candidate() {
  local target="$1" path current current_venv
  current="$(readlink -f "$CURRENT_LINK" 2>/dev/null || true)"
  current_venv="$(readlink -f "${current}/.venv" 2>/dev/null || true)"
  for path in "${RELEASES_ROOT}/${target}.building" "${VENVS_ROOT}/${target}.building"; do
    [[ -e "$path" || -L "$path" ]] || continue
    if [[ -L "$path" || ! -d "$path" || -z "$current" ]]; then
      say "BLOCKED_CANDIDATE_LEFTOVER_INVALID ${path}"
      return 1
    fi
    case "${current}/" in "${path}/"*) say "BLOCKED_CANDIDATE_IN_USE ${path}"; return 1 ;; esac
    case "${current_venv}/" in "${path}/"*) say "BLOCKED_CANDIDATE_IN_USE ${path}"; return 1 ;; esac
    if deploy_process_running; then
      say "SKIP_DEPLOY_PROCESS_RUNNING"
      return 1
    fi
    rm -rf --one-file-system -- "$path"
    say "CLEANED_INTERRUPTED_CANDIDATE ${path}"
  done
  return 0
}

# Classify the [RESULT] code printed by deploy_immutable_release.sh.
#   deployed  -> new release is live
#   retry     -> nothing changed: the safety gate was not ready, or a
#                pre-cutover step failed (possibly transient); retried with
#                backoff, and pre-cutover failures only a few times
#   failed    -> rollback, structural block or unknown result; never retried
classify_result() {
  local code="$1"
  case "$code" in
    IMMUTABLE_RELEASE_DEPLOYED) printf 'deployed' ;;
    BLOCKED_PRE_CUTOVER|DEPLOY_FAILED_BEFORE_CUTOVER|DEPLOY_INTERRUPTED_BEFORE_CUTOVER) printf 'retry' ;;
    *) printf 'failed' ;;
  esac
}

MAX_FAILED_BEFORE_CUTOVER=3
BACKOFF_BASE_SECONDS="${AUTO_DEPLOY_BACKOFF_BASE_SECONDS:-600}"
BACKOFF_MAX_SECONDS="${AUTO_DEPLOY_BACKOFF_MAX_SECONDS:-21600}"

counter_get() {
  local file="${STATE_DIR}/$1-$2"
  [[ -f "$file" ]] && cat "$file" || printf '0'
}

counter_bump() {
  local file="${STATE_DIR}/$1-$2" value
  value=$(( $(counter_get "$1" "$2") + 1 ))
  printf '%s\n' "$value" > "$file"
  printf '%s' "$value"
}

# Seconds to wait after N retryable attempts: base * 2^(N-1), capped.
backoff_seconds() {
  local attempts="$1" delay="$BACKOFF_BASE_SECONDS" i
  for (( i = 1; i < attempts; i++ )); do
    delay=$(( delay * 2 ))
    if (( delay >= BACKOFF_MAX_SECONDS )); then
      delay="$BACKOFF_MAX_SECONDS"
      break
    fi
  done
  printf '%s' "$delay"
}

open_position_count() {
  local state_file="${CURRENT_LINK}/trading/state.json"
  python3 - "$state_file" <<'PY'
import json, sys
try:
    with open(sys.argv[1], encoding='utf-8') as handle:
        positions = json.load(handle).get('positions')
except Exception:
    print('unknown')
    raise SystemExit(0)
print(len(positions) if isinstance(positions, list) else 'unknown')
PY
}

main() {
  if [[ "${AUTO_DEPLOY_HARNESS:-}" != "1" && "$EUID" -ne 0 ]]; then
    say "BLOCKED_NOT_ROOT"
    return 1
  fi
  mkdir -p "$STATE_DIR"
  chmod 0700 "$STATE_DIR"

  exec 9>"$LOCK_FILE"
  if ! flock -n 9; then
    say "SKIP_ALREADY_RUNNING"
    return 0
  fi

  # Bounded: the unit has no timeout (so a deploy is never killed midway), and a
  # hung fetch would otherwise hold the lock and block every later run.
  if ! as_bot timeout 120 git -C "$WORKTREE" fetch --quiet origin main; then
    say "SKIP_FETCH_FAILED"
    return 0
  fi
  local target current
  target="$(bot_git rev-parse origin/main)"
  current="$(sed -n '1p' "${CURRENT_LINK}/.release-commit" 2>/dev/null || true)"
  if [[ "$target" == "$current" ]]; then
    say "UP_TO_DATE ${current}"
    drain_off
    return 0
  fi
  if [[ -e "${STATE_DIR}/failed-${target}" ]]; then
    say "SKIP_FAILED_COMMIT ${target}"
    drain_off
    return 0
  fi

  local branch dirty
  branch="$(bot_git branch --show-current)"
  dirty="$(bot_git status --porcelain)"
  if [[ "$branch" != "main" || -n "$dirty" ]]; then
    say "BLOCKED_WORKTREE_NOT_CLEAN branch=${branch}"
    drain_off
    notify_once worktree "$target" WARNING "Auto-deploy bloqueado" \
      "La carpeta ${WORKTREE} no está limpia en main; no se puede desplegar ${target:0:7}."
    return 0
  fi
  if ! bot_git merge --ff-only --quiet origin/main; then
    say "BLOCKED_FAST_FORWARD ${target}"
    drain_off
    notify_once fastforward "$target" WARNING "Auto-deploy bloqueado" \
      "No se pudo avanzar main a ${target:0:7} por fast-forward."
    return 0
  fi
  if [[ "$(bot_git rev-parse HEAD)" != "$target" ]]; then
    say "BLOCKED_HEAD_MISMATCH"
    drain_off
    return 0
  fi

  local positions
  positions="$(open_position_count)"
  if [[ "$positions" != "0" ]]; then
    say "WAITING_FOR_FLAT positions=${positions} target=${target}"
    drain_for_target "$target"
    notify_once waiting "$target" WARNING "Deploy pendiente" \
      "Versión ${target:0:7} lista. Pauso entradas nuevas y se despliega sola cuando se cierren las posiciones abiertas (ahora: ${positions})."
    return 0
  fi

  local attempts last_attempt now wait
  attempts="$(counter_get attempts "$target")"
  if (( attempts > 0 )); then
    last_attempt="$(stat -c %Y "${STATE_DIR}/attempts-${target}")"
    now="$(date +%s)"
    wait="$(backoff_seconds "$attempts")"
    if (( now - last_attempt < wait )); then
      say "BACKOFF attempts=${attempts} wait=${wait}s target=${target}"
      if (( attempts < 6 )); then drain_for_target "$target"; else drain_off; fi
      return 0
    fi
  fi

  if ! clean_interrupted_candidate "$target"; then
    drain_off
    notify_once leftover "$target" WARNING "Auto-deploy bloqueado" \
      "Quedó una compilación incompleta de ${target:0:7} que no se puede limpiar sola; revisar /opt/binancebot."
    return 0
  fi

  say "DEPLOY_START ${current} -> ${target}"
  local output rc code outcome
  set +e
  # The deploy runs git as root inside the bot-owned worktree; allow exactly
  # that directory via command-line-scoped config (honored for safe.directory).
  output="$(GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0="$WORKTREE" \
    bash "$DEPLOY_SCRIPT" 2>&1)"
  rc=$?
  set -e
  printf '%s\n' "$output"
  code="$(printf '%s\n' "$output" | sed -n 's/^\[RESULT\] \([A-Z_]*\).*/\1/p' | tail -1)"
  if [[ -z "$code" ]]; then
    # Killed without a result (e.g. OOM). Before the cutover pause nothing
    # changed and the attempt is retried like a pre-cutover failure; once the
    # pause started the runtime may be stopped: never retry, alert.
    if ! grep -q '^\[PAUSE\] ' <<< "$output" && \
       [[ "$(sed -n '1p' "${CURRENT_LINK}/.release-commit" 2>/dev/null || true)" == "$current" ]]; then
      code="DEPLOY_INTERRUPTED_BEFORE_CUTOVER"
    else
      code="NO_RESULT_RC_${rc}"
    fi
  fi
  outcome="$(classify_result "$code")"
  if [[ "$outcome" == "deployed" && "$rc" -ne 0 ]]; then
    outcome="failed"
  fi
  if [[ "$outcome" == "retry" ]]; then
    attempts="$(counter_bump attempts "$target")"
    if [[ "$code" == "DEPLOY_FAILED_BEFORE_CUTOVER" || "$code" == "DEPLOY_INTERRUPTED_BEFORE_CUTOVER" ]] && \
       (( $(counter_bump prefail "$target") >= MAX_FAILED_BEFORE_CUTOVER )); then
      outcome="failed"
    fi
  fi
  say "DEPLOY_RESULT code=${code} rc=${rc} outcome=${outcome}"

  case "$outcome" in
    deployed)
      drain_off
      notify WARNING "Deploy completado" "Versión ${target:0:7} desplegada y verificada (3 ciclos)."
      ;;
    retry)
      # Keep entries paused while retrying, but never hold trading for a
      # persistently blocked deploy (sixth blocked attempt onwards).
      if (( attempts < 6 )); then drain_for_target "$target"; else drain_off; fi
      notify_once gate "$target" WARNING "Deploy pospuesto" \
        "El deploy de ${target:0:7} no avanzó (${code}); se reintenta automáticamente con espera creciente."
      if (( attempts == 6 )); then
        notify_once gate-persistent "$target" WARNING "Deploy sigue bloqueado" \
          "El deploy de ${target:0:7} lleva ${attempts} intentos bloqueados (${code}); revisar posiciones u órdenes en el exchange."
      fi
      ;;
    *)
      drain_off
      touch "${STATE_DIR}/failed-${target}"
      notify CRITICAL "Deploy fallido" \
        "Deploy de ${target:0:7} terminó en ${code}. No se reintenta este commit; revisar /var/log/binancebot."
      ;;
  esac
  return 0
}

if [[ "${AUTO_DEPLOY_HARNESS:-}" != "1" ]]; then
  main "$@"
fi
