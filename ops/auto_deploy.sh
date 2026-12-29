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
ANNOUNCE_MAX_AGE_SECONDS="${AUTO_DEPLOY_ANNOUNCE_MAX_AGE_SECONDS:-86400}"
[[ "$ANNOUNCE_MAX_AGE_SECONDS" =~ ^[0-9]+$ ]] || ANNOUNCE_MAX_AGE_SECONDS=86400
BOT_USER="${AUTO_DEPLOY_BOT_USER:-binancebot}"
DEPLOY_SCRIPT="${AUTO_DEPLOY_DEPLOY_SCRIPT:-${WORKTREE}/ops/deploy_immutable_release.sh}"
# Read by the bot (trading/deploy_drain.py): while present and fresh, the cycle
# opens no new positions so the bot reaches zero exposure and the deploy runs.
DRAIN_FLAG="${AUTO_DEPLOY_DRAIN_FLAG:-/run/binancebot-deploy-drain}"
# Never pause entries for one release longer than this: a position that never
# closes (e.g. locked in recovery) must not halt trading indefinitely.
DRAIN_MAX_SECONDS="${AUTO_DEPLOY_DRAIN_MAX_SECONDS:-86400}"
PROC_ROOT="${AUTO_DEPLOY_PROC_ROOT:-/proc}"
RELEASES_ROOT="${AUTO_DEPLOY_RELEASES_ROOT:-/opt/binancebot/releases}"
VENVS_ROOT="${AUTO_DEPLOY_VENVS_ROOT:-/opt/binancebot/venvs}"
# Old releases are pruned: the current one plus this many others are kept
# for rollback. Each release carries a full venv, so keeping every release
# eventually fills the disk (incident 2026-12-03, Errno 28).
KEEP_RELEASES="${AUTO_DEPLOY_KEEP_RELEASES:-2}"
# A deploy builds a new release and venv; never start one with less free space.
MIN_FREE_MB="${AUTO_DEPLOY_MIN_FREE_MB:-1024}"
# deploy_immutable_release.sh leaves its work dirs here after every attempt
# (~516 MB per candidate validation); they are pruned like old releases.
DEPLOY_TMP_ROOT="${AUTO_DEPLOY_TMP_ROOT:-/var/tmp}"
KEEP_DEPLOY_TMP="${AUTO_DEPLOY_KEEP_DEPLOY_TMP:-3}"
# Optional always-on Claude Code agent (ops/install_claude_agent.sh). It is
# stopped while a deploy runs: the host has ~1 GB of RAM.
AGENT_UNIT="${AUTO_DEPLOY_AGENT_UNIT:-binancebot-agent.service}"
SYSTEMCTL="${AUTO_DEPLOY_SYSTEMCTL:-systemctl}"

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

# Stop the agent before a deploy, only if it is running. The marker survives
# this process, so an agent stopped by a deploy that died is started again by
# the next run, and one the operator stopped by hand stays stopped. Never
# blocks a deploy.
agent_pause() {
  local state marker="${STATE_DIR}/agent-paused"
  state="$(timeout 10 "$SYSTEMCTL" is-active "$AGENT_UNIT" 2>/dev/null || true)"
  case "$state" in active|activating|reloading) ;; *) return 0 ;; esac
  if ! touch "$marker" 2>/dev/null; then
    say "AGENT_PAUSE_SKIPPED marker not writable"
    return 0
  fi
  if timeout 60 "$SYSTEMCTL" stop "$AGENT_UNIT" >/dev/null 2>&1; then
    say "AGENT_PAUSED ${AGENT_UNIT}"
  else
    say "AGENT_PAUSE_FAILED ${AGENT_UNIT}"
  fi
  return 0
}

# Start the agent again after any deploy outcome. A failed start keeps the
# marker and is retried on the next run.
agent_resume() {
  local marker="${STATE_DIR}/agent-paused"
  [[ -e "$marker" ]] || return 0
  # Disabled or removed by the operator while it was paused: leave it off. Only
  # a definite answer counts; an unreadable one falls through to the start.
  case "$(timeout 10 "$SYSTEMCTL" is-enabled "$AGENT_UNIT" 2>/dev/null || true)" in
    disabled|masked|not-found)
      rm -f -- "$marker"
      say "AGENT_LEFT_DISABLED ${AGENT_UNIT}"
      return 0 ;;
  esac
  if timeout 30 "$SYSTEMCTL" start --no-block "$AGENT_UNIT" >/dev/null 2>&1; then
    rm -f -- "$marker"
    say "AGENT_RESUMED ${AGENT_UNIT}"
  else
    say "AGENT_RESUME_FAILED ${AGENT_UNIT}"
  fi
  return 0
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

# Final deploy outcomes (completed/failed) must reach the operator even if the
# send fails, but the next run returns early (up to date / failed commit). The
# notice is kept in STATE_DIR and retried at the start of every run until it
# is sent, for at most ANNOUNCE_MAX_AGE_SECONDS.
announce() {
  local event="$1" commit="$2" level="$3" title="$4" message="$5"
  local pending="${STATE_DIR}/announce-${event}-${commit}"
  [[ -e "${STATE_DIR}/notified-${event}-${commit}" ]] && return 0
  printf '%s\n%s\n%s\n' "$level" "$title" "$message" > "$pending" 2>/dev/null || \
    say "ANNOUNCE_PERSIST_FAILED ${event} ${commit}"
  notify_once "$event" "$commit" "$level" "$title" "$message"
  [[ -e "${STATE_DIR}/notified-${event}-${commit}" ]] && rm -f -- "$pending"
  return 0
}

flush_announcements() {
  local pending name event commit level title message now age
  now="$(date +%s)"
  for pending in "$STATE_DIR"/announce-*; do
    [[ -f "$pending" ]] || continue
    name="${pending##*/announce-}"
    event="${name%-*}"
    commit="${name##*-}"
    age=$(( now - $(stat -c %Y "$pending") ))
    if (( age > ANNOUNCE_MAX_AGE_SECONDS )); then
      say "ANNOUNCE_EXPIRED ${event} ${commit}"
      rm -f -- "$pending"
      continue
    fi
    level="$(sed -n '1p' "$pending")"
    title="$(sed -n '2p' "$pending")"
    message="$(tail -n +3 "$pending")"
    notify_once "$event" "$commit" "$level" "$title" "$message"
    [[ -e "${STATE_DIR}/notified-${event}-${commit}" ]] && rm -f -- "$pending"
  done
  return 0
}

# True when every file changed between two commits is documentation: Markdown
# under docs/ or at the repository root. Such a commit is not deployed: the running release would
# only gain text, and a deploy drains and pauses entries for nothing. Any error
# (unknown commit, empty diff) answers false so the deploy proceeds as before.
docs_only_change() {
  local from="$1" to="$2" files path
  [[ -n "$from" && -n "$to" ]] || return 1
  # --no-renames: a file moved into docs/ must still count its old path.
  files="$(bot_git diff --name-only --no-renames "$from" "$to" 2>/dev/null)" || return 1
  [[ -n "$files" ]] || return 1
  while IFS= read -r path; do
    [[ "$path" == *.md && ( "$path" == docs/* || "$path" != */* ) ]] || return 1
  done <<< "$files"
  return 0
}

# True when a deploy may still be running or a process still uses one of the
# given paths: a shell running deploy_immutable_release.sh, or any process
# whose cwd, exe, root, open files, memory maps or arguments reference them.
deploy_activity() {
  local proc name resolved fd path
  local -a argv
  for proc in "$PROC_ROOT"/[0-9]*; do
    [[ -d "$proc" ]] || continue
    [[ "${proc##*/}" == "$$" || "${proc##*/}" == "$BASHPID" ]] && continue
    mapfile -t argv < <(tr '\0' '\n' < "$proc/cmdline" 2>/dev/null || true)
    case "${argv[0]:-}" in
      bash|sh|*/bash|*/sh)
        [[ "${argv[1]:-}" == *deploy_immutable_release.sh ]] && return 0 ;;
    esac
    for path in "$@"; do
      for name in cwd exe root; do
        resolved="$(readlink "$proc/$name" 2>/dev/null || true)"
        case "$resolved" in "$path"|"$path"/*) return 0 ;; esac
      done
      for fd in "$proc"/fd/*; do
        resolved="$(readlink "$fd" 2>/dev/null || true)"
        case "$resolved" in "$path"|"$path"/*) return 0 ;; esac
      done
      if [[ -r "$proc/maps" ]] && grep -Fq -- "$path" "$proc/maps" 2>/dev/null; then
        return 0
      fi
      if (( ${#argv[@]} )) && printf '%s\n' "${argv[@]}" | grep -Fq -- "$path"; then
        return 0
      fi
    done
  done
  return 1
}

# A deploy interrupted before cutover (OOM killer, reboot, failed validation)
# leaves *.building directories behind (and, if killed between its two
# renames, a finished venv whose release is still *.building); every later
# attempt then stops at BLOCKED_INCOMPLETE_CANDIDATE_EXISTS. They are never
# part of the running release. Returns 0 when nothing is left, 1 when a
# leftover cannot be removed safely, 2 when a deploy seems to be running.
clean_interrupted_candidates() {
  local current current_venv path commit
  local -a leftovers=()
  if [[ ! -L "$CURRENT_LINK" ]]; then
    say "BLOCKED_CANDIDATE_CHECK current is not a symlink"
    return 1
  fi
  current="$(readlink -f "$CURRENT_LINK" 2>/dev/null || true)"
  if [[ -z "$current" || ! -d "$current" ]]; then
    say "BLOCKED_CANDIDATE_CHECK current does not resolve"
    return 1
  fi
  current_venv="$(readlink -f "${current}/.venv" 2>/dev/null || true)"
  for path in "$RELEASES_ROOT"/*.building "$VENVS_ROOT"/*.building; do
    [[ -e "$path" || -L "$path" ]] && leftovers+=("$path")
  done
  for path in "$VENVS_ROOT"/*; do
    [[ "$path" == *.building || ! -e "$path" ]] && continue
    commit="${path##*/}"
    if [[ ! -e "${RELEASES_ROOT}/${commit}" && -e "${RELEASES_ROOT}/${commit}.building" ]]; then
      leftovers+=("$path")
    fi
  done
  (( ${#leftovers[@]} )) || return 0
  if deploy_activity "${leftovers[@]}"; then
    say "SKIP_DEPLOY_ACTIVITY"
    return 2
  fi
  for path in "${leftovers[@]}"; do
    if [[ -L "$path" || ! -d "$path" ]]; then
      say "BLOCKED_CANDIDATE_LEFTOVER_INVALID ${path}"
      return 1
    fi
    case "${current}/" in "${path}/"*) say "BLOCKED_CANDIDATE_IN_USE ${path}"; return 1 ;; esac
    case "${current_venv}/" in "${path}/"*) say "BLOCKED_CANDIDATE_IN_USE ${path}"; return 1 ;; esac
  done
  for path in "${leftovers[@]}"; do
    rm -rf --one-file-system -- "$path" || true
    if [[ -e "$path" || -L "$path" ]]; then
      say "BLOCKED_CANDIDATE_CLEANUP_FAILED ${path}"
      return 1
    fi
    say "CLEANED_INTERRUPTED_CANDIDATE ${path}"
  done
  return 0
}

# Remove old releases and their paired venvs (same commit name), keeping the
# current release and the KEEP_RELEASES most recent others. Never touches
# *.building paths, a venv without a pruned release, the current venv or
# anything a process still uses. Best effort: never fails.
prune_old_releases() {
  local current current_venv path commit venv kept=0
  local -a doomed=()
  current="$(readlink -f "$CURRENT_LINK" 2>/dev/null || true)"
  if [[ -z "$current" || ! -d "$current" ]]; then
    say "PRUNE_SKIPPED current does not resolve"
    return 0
  fi
  current_venv="$(readlink -f "${current}/.venv" 2>/dev/null || true)"
  while IFS= read -r path; do
    path="${path%/}"
    [[ -n "$path" && "$path" != *.building && ! -L "$path" && -d "$path" ]] || continue
    [[ "$(readlink -f "$path")" == "$current" ]] && continue
    # A failed or rolled-back release is no rollback target: never keep it
    # in place of an older release that ran fine.
    if [[ -e "${STATE_DIR}/failed-${path##*/}" ]]; then
      doomed+=("$path")
      continue
    fi
    if (( kept < KEEP_RELEASES )); then
      kept=$((kept + 1))
      continue
    fi
    doomed+=("$path")
  done < <(ls -1dt "$RELEASES_ROOT"/*/ 2>/dev/null || true)
  for path in "${doomed[@]}"; do
    commit="${path##*/}"
    venv="${VENVS_ROOT}/${commit}"
    if [[ "$(readlink -f "$venv" 2>/dev/null || true)" == "$current_venv" && -n "$current_venv" ]]; then
      say "PRUNE_SKIPPED_CURRENT_VENV ${venv}"
      continue
    fi
    if deploy_activity "$path" "$venv"; then
      say "PRUNE_SKIPPED_IN_USE ${path}"
      continue
    fi
    rm -rf --one-file-system -- "$path" 2>/dev/null || true
    if [[ -d "$venv" && ! -L "$venv" ]]; then
      rm -rf --one-file-system -- "$venv" 2>/dev/null || true
    fi
    if [[ -e "$path" ]]; then
      say "PRUNE_FAILED ${path}"
    else
      say "PRUNED ${path}"
    fi
  done
  return 0
}

# Remove deploy work dirs left in DEPLOY_TMP_ROOT: every candidate validation
# sandbox (only used while a deploy runs) and all but the KEEP_DEPLOY_TMP
# newest deploy dirs (small; they hold the rollback state of recent attempts).
# Skipped entirely while a deploy runs or a process uses one of them.
prune_deploy_temp() {
  local path kept=0
  local -a doomed=()
  for path in "$DEPLOY_TMP_ROOT"/binancebot-candidate-validation-*; do
    [[ -d "$path" && ! -L "$path" ]] && doomed+=("$path")
  done
  while IFS= read -r path; do
    path="${path%/}"
    [[ -n "$path" && -d "$path" && ! -L "$path" ]] || continue
    if (( kept < KEEP_DEPLOY_TMP )); then
      kept=$((kept + 1))
      continue
    fi
    doomed+=("$path")
  done < <(ls -1dt "$DEPLOY_TMP_ROOT"/binancebot-immutable-deploy-*/ 2>/dev/null || true)
  (( ${#doomed[@]} )) || return 0
  if deploy_activity "${doomed[@]}"; then
    say "PRUNE_TMP_SKIPPED_IN_USE"
    return 0
  fi
  for path in "${doomed[@]}"; do
    rm -rf --one-file-system -- "$path" 2>/dev/null || true
    if [[ -e "$path" ]]; then
      say "PRUNE_TMP_FAILED ${path}"
    else
      say "PRUNED_TMP ${path}"
    fi
  done
  return 0
}

# Free megabytes on the filesystem that holds the releases, or empty.
free_mb() {
  df -Pm "$RELEASES_ROOT" 2>/dev/null | awk 'NR == 2 { print $4 }'
}

# True (and alerts once a day) when free space is below MIN_FREE_MB, whether
# or not a deploy is pending: a full disk also stops the bot itself.
low_disk() {
  local free
  free="$(free_mb)"
  [[ -n "$free" ]] && (( free < MIN_FREE_MB )) || return 1
  say "LOW_DISK free_mb=${free} min_mb=${MIN_FREE_MB}"
  notify_once low-disk "$(date -u +%F)" CRITICAL "Poco disco en el VPS" \
    "Quedan ${free} MB libres (mínimo ${MIN_FREE_MB}). El bot puede fallar al escribir y no se despliegan versiones nuevas. Liberar espacio."
  return 0
}

# Book a pre-cutover interruption. Returns 1 when the commit is now failed.
record_interruption() {
  local target="$1" attempts
  attempts="$(counter_bump attempts "$target")"
  if (( $(counter_bump prefail "$target") >= MAX_FAILED_BEFORE_CUTOVER )); then
    return 1
  fi
  printf '%s' "$attempts"
}

# The previous run died while its deploy was running (systemd stops the whole
# unit on an OOM kill, so no result was ever recorded). Returns 1 when this
# run must stop.
handle_dead_attempt() {
  local target="$1" current="$2" marker="${STATE_DIR}/inflight-${1}"
  local before
  before="$(sed -n '1p' "$marker" 2>/dev/null || true)"
  if grep -q '^\[PAUSE\] ' "${marker}.log" 2>/dev/null || [[ "$before" != "$current" ]]; then
    say "DEPLOY_DIED_DURING_CUTOVER target=${target}"
    touch "${STATE_DIR}/failed-${target}"
    rm -f -- "$marker" "${marker}.log"
    drain_off
    notify CRITICAL "Deploy interrumpido" \
      "El deploy de ${target:0:7} se cortó durante el cutover; los servicios pueden estar detenidos. Revisar el VPS ya."
    return 1
  fi
  rm -f -- "$marker" "${marker}.log"
  if ! record_interruption "$target" >/dev/null; then
    say "DEPLOY_INTERRUPTED_BEFORE_CUTOVER target=${target} outcome=failed"
    touch "${STATE_DIR}/failed-${target}"
    drain_off
    notify CRITICAL "Deploy fallido" \
      "El deploy de ${target:0:7} se interrumpió ${MAX_FAILED_BEFORE_CUTOVER} veces antes del cutover (¿falta de memoria?). No se reintenta; revisar /var/log/binancebot."
    return 1
  fi
  say "DEPLOY_INTERRUPTED_BEFORE_CUTOVER target=${target} outcome=retry"
  notify_once interrupted "$target" WARNING "Deploy interrumpido" \
    "El deploy de ${target:0:7} se cortó antes del cutover (¿falta de memoria?); nada cambió y se reintenta con espera."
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
  agent_resume  # left stopped by a deploy that died
  flush_announcements
  prune_old_releases
  prune_deploy_temp
  local disk_low=0
  low_disk && disk_low=1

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
    rm -f -- "${STATE_DIR}/inflight-${target}" "${STATE_DIR}/inflight-${target}.log"
    drain_off
    return 0
  fi
  if [[ -e "${STATE_DIR}/failed-${target}" ]]; then
    say "SKIP_FAILED_COMMIT ${target}"
    drain_off
    return 0
  fi
  if [[ -e "${STATE_DIR}/inflight-${target}" ]]; then
    handle_dead_attempt "$target" "$current" || return 0
  fi

  if docs_only_change "$current" "$target"; then
    say "SKIP_DOCS_ONLY ${current} -> ${target}"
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

  # Checked before waiting for flat: a deploy that cannot run must not pause
  # entries while positions are open (low_disk already alerted).
  if (( disk_low )); then
    say "BLOCKED_LOW_DISK target=${target}"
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

  local cleanup_rc=0
  clean_interrupted_candidates || cleanup_rc=$?
  if (( cleanup_rc == 2 )); then
    return 0  # a deploy (or its leftovers' user) is still running: next tick
  fi
  if (( cleanup_rc != 0 )); then
    drain_off
    notify_once leftover "$target" WARNING "Auto-deploy bloqueado" \
      "Quedó una compilación incompleta que no se puede limpiar sola; no se despliega ${target:0:7}. Revisar /opt/binancebot."
    return 0
  fi

  say "DEPLOY_START ${current} -> ${target}"
  # A new attempt of the same commit (failed marker removed by hand, or a
  # redeploy after a manual rollback) must report its own outcome.
  rm -f -- "${STATE_DIR}/notified-deployed-${target}" "${STATE_DIR}/notified-failed-${target}" \
    "${STATE_DIR}/announce-deployed-${target}" "${STATE_DIR}/announce-failed-${target}"
  local output rc code outcome inflight="${STATE_DIR}/inflight-${target}"
  # Survives this process: if the whole unit is killed (OOM), the next run
  # still books the attempt and knows whether the cutover pause had started.
  printf '%s\n' "$current" > "$inflight"
  agent_pause
  set +e
  # The deploy runs git as root inside the bot-owned worktree; allow exactly
  # that directory via command-line-scoped config (honored for safe.directory).
  GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0="$WORKTREE" \
    bash "$DEPLOY_SCRIPT" > "${inflight}.log" 2>&1
  rc=$?
  set -e
  output="$(cat "${inflight}.log" 2>/dev/null || true)"
  rm -f -- "$inflight" "${inflight}.log"
  printf '%s\n' "$output"
  code="$(printf '%s\n' "$output" | sed -n 's/^\[RESULT\] \([A-Z_]*\).*/\1/p' | tail -1)"
  if [[ -z "$code" ]]; then
    # Killed by a signal without a result (e.g. OOM). Before the cutover pause
    # nothing changed and the attempt is retried like a pre-cutover failure;
    # once the pause started the runtime may be stopped: never retry, alert.
    if (( rc >= 128 )) && ! grep -q '^\[PAUSE\] ' <<< "$output" && \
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
      announce deployed "$target" WARNING "Deploy completado" "Versión ${target:0:7} desplegada y verificada (3 ciclos)."
      prune_old_releases
      prune_deploy_temp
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
      announce failed "$target" CRITICAL "Deploy fallido" \
        "Deploy de ${target:0:7} terminó en ${code}. No se reintenta este commit; revisar /var/log/binancebot."
      ;;
  esac
  agent_resume
  return 0
}

if [[ "${AUTO_DEPLOY_HARNESS:-}" != "1" ]]; then
  main "$@"
fi
