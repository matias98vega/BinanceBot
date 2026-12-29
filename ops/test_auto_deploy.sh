#!/usr/bin/env bash
# Offline harness for ops/auto_deploy.sh. Everything lives in a temporary
# directory: a local bare "origin", a worktree, a fake current release and a
# stub deploy script. No systemd, network, Binance or root access is used.
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AUTO_DEPLOY="${SCRIPT_DIR}/auto_deploy.sh"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
PASS=0

fail() { printf '[FAIL] %s\n' "$*"; exit 1; }
pass() { PASS=$((PASS + 1)); printf '[PASS] %s\n' "$*"; }

export GIT_AUTHOR_NAME=test GIT_AUTHOR_EMAIL=test@example.invalid
export GIT_COMMITTER_NAME=test GIT_COMMITTER_EMAIL=test@example.invalid

git init -q --bare -b main "$TMP/origin.git"
git clone -q "$TMP/origin.git" "$TMP/worktree" 2>/dev/null
git -C "$TMP/worktree" commit -q --allow-empty -m base
git -C "$TMP/worktree" push -q origin HEAD:main 2>/dev/null
BASE="$(git -C "$TMP/worktree" rev-parse HEAD)"

mkdir -p "$TMP/release/trading"
printf '%s\n' "$BASE" > "$TMP/release/.release-commit"
ln -s "$TMP/release" "$TMP/current"

cat > "$TMP/deploy_stub.sh" <<'STUB'
#!/usr/bin/env bash
printf 'called\n' >> "$STUB_CALLS"
cat "$AGENT_STATE" > "$AGENT_STATE.during" 2>/dev/null || true
printf '%s\n' "${GIT_CONFIG_KEY_0:-}=${GIT_CONFIG_VALUE_0:-}" > "$STUB_GITCFG"
[[ -n "${STUB_PRINT:-}" ]] && printf '%s\n' "$STUB_PRINT"
[[ "$STUB_RESULT" == KILLED ]] && exit 137
printf '[RESULT] %s\n' "$STUB_RESULT"
[[ "$STUB_RESULT" == IMMUTABLE_RELEASE_DEPLOYED ]]
STUB
cat > "$TMP/notify_stub.sh" <<'STUB'
#!/usr/bin/env bash
[[ -e "$NOTIFY_FAIL" ]] && exit 1
printf '%s|%s\n' "$1" "$2" >> "$NOTIFY_LOG"
STUB
# Fake systemctl for the optional agent unit: its state is one file.
cat > "$TMP/systemctl_stub.sh" <<'STUB'
#!/usr/bin/env bash
[[ "${*: -1}" == binancebot-agent.service ]] || exit 9
case "$1" in
  is-active) cat "$AGENT_STATE" 2>/dev/null || printf 'inactive\n'; [[ "$(cat "$AGENT_STATE" 2>/dev/null)" == active ]] ;;
  is-enabled) cat "$AGENT_ENABLED" 2>/dev/null || printf 'enabled\n' ;;
  stop) printf 'stop\n' >> "$AGENT_LOG"; [[ -e "$AGENT_STOP_FAIL" ]] && exit 1; printf 'inactive\n' > "$AGENT_STATE" ;;
  start) printf 'start\n' >> "$AGENT_LOG"; [[ -e "$AGENT_START_FAIL" ]] && exit 1; printf 'active\n' > "$AGENT_STATE" ;;
esac
STUB
chmod +x "$TMP/deploy_stub.sh" "$TMP/notify_stub.sh" "$TMP/systemctl_stub.sh"
export AUTO_DEPLOY_SYSTEMCTL="$TMP/systemctl_stub.sh"
export AGENT_STATE="$TMP/agent_state" AGENT_LOG="$TMP/agent_log"
export AGENT_ENABLED="$TMP/agent_enabled"
export AGENT_STOP_FAIL="$TMP/agent_stop_fail" AGENT_START_FAIL="$TMP/agent_start_fail"

export AUTO_DEPLOY_HARNESS=1
export AUTO_DEPLOY_WORKTREE="$TMP/worktree"
export AUTO_DEPLOY_CURRENT_LINK="$TMP/current"
export AUTO_DEPLOY_STATE_DIR="$TMP/state"
export AUTO_DEPLOY_LOCK_FILE="$TMP/lock"
export AUTO_DEPLOY_BOT_USER="$(id -un)"
export AUTO_DEPLOY_DEPLOY_SCRIPT="$TMP/deploy_stub.sh"
export AUTO_DEPLOY_NOTIFY_CMD="$TMP/notify_stub.sh"
export STUB_CALLS="$TMP/calls" NOTIFY_LOG="$TMP/notify"
export STUB_GITCFG="$TMP/gitcfg" NOTIFY_FAIL="$TMP/notify_fail"
export AUTO_DEPLOY_BACKOFF_BASE_SECONDS=0
export AUTO_DEPLOY_DRAIN_FLAG="$TMP/drain"
export STUB_RESULT=IMMUTABLE_RELEASE_DEPLOYED
export AUTO_DEPLOY_RELEASES_ROOT="$TMP/releases" AUTO_DEPLOY_VENVS_ROOT="$TMP/venvs"
export AUTO_DEPLOY_PROC_ROOT="$TMP/proc" AUTO_DEPLOY_TMP_ROOT="$TMP/vartmp"
mkdir -p "$TMP/releases" "$TMP/venvs" "$TMP/proc" "$TMP/vartmp"

run() { bash -c 'source "$1"; main' _ "$AUTO_DEPLOY" 2>&1; }
calls() { [[ -f "$STUB_CALLS" ]] && wc -l < "$STUB_CALLS" | tr -d ' ' || printf 0; }
notifies() { grep -c "$1" "$NOTIFY_LOG" 2>/dev/null || true; }
positions() { printf '{"positions": %s}\n' "$1" > "$TMP/release/trading/state.json"; }
new_commit() {
  local clone="$TMP/dev"
  [[ -d "$clone" ]] || git clone -q "$TMP/origin.git" "$clone" 2>/dev/null
  git -C "$clone" pull -q origin main 2>/dev/null
  git -C "$clone" commit -q --allow-empty -m "$1"
  git -C "$clone" push -q origin HEAD:main 2>/dev/null
  git -C "$clone" rev-parse HEAD
}
set_current() { printf '%s\n' "$1" > "$TMP/release/.release-commit"; }

# A1 up to date: nothing happens.
positions '[]'
out="$(run)"
[[ "$out" == *UP_TO_DATE* && "$(calls)" == 0 ]] || fail "A1 up to date: $out"
pass "A1 up to date does not deploy"

# A2 new commit with an open position: wait, notify once, no deploy.
T1="$(new_commit feature1)"
positions '[{"id": "long_X"}]'
out="$(run)"
[[ "$out" == *WAITING_FOR_FLAT*positions=1* && "$(calls)" == 0 ]] || fail "A2 waiting: $out"
run >/dev/null
[[ "$(notifies 'Deploy pendiente')" == 1 ]] || fail "A2 waiting notified more than once"
[[ "$(git -C "$TMP/worktree" rev-parse HEAD)" == "$T1" ]] || fail "A2 worktree not fast-forwarded"
[[ -e "$TMP/drain" ]] || fail "A2 waiting must request the entry drain"
pass "A2 open position waits, drains entries and notifies once"

# A3 unreadable state is treated as not flat.
rm -f "$TMP/release/trading/state.json"
out="$(run)"
[[ "$out" == *WAITING_FOR_FLAT*positions=unknown* && "$(calls)" == 0 ]] || fail "A3 unknown state: $out"
pass "A3 unknown state fails closed"

# A4 flat but safety gate not ready: retry later, no failed marker.
positions '[]'
out="$(STUB_RESULT=BLOCKED_PRE_CUTOVER run)"
[[ "$out" == *outcome=retry* && ! -e "$TMP/state/failed-$T1" ]] || fail "A4 retry: $out"
STUB_RESULT=BLOCKED_PRE_CUTOVER run >/dev/null
[[ "$(calls)" == 2 && "$(notifies 'Deploy pospuesto')" == 1 ]] || fail "A4 retry should run again and notify once"
pass "A4 pre-cutover block retries next tick"

# A5 flat and deploy succeeds.
out="$(run)"
[[ "$out" == *outcome=deployed* && "$(notifies 'Deploy completado')" == 1 ]] || fail "A5 deployed: $out"
set_current "$T1"
out="$(run)"
[[ "$out" == *UP_TO_DATE* ]] || fail "A5 after deploy should be up to date: $out"
[[ "$(cat "$STUB_GITCFG")" == "safe.directory=$TMP/worktree" ]] || fail "A5 safe.directory not passed: $(cat "$STUB_GITCFG")"
[[ ! -e "$TMP/drain" ]] || fail "A5 drain flag must be removed after deploy"
pass "A5 successful deploy (git safe.directory scoped to the worktree)"

# A6 rollback marks the commit failed and is not retried.
T2="$(new_commit feature2)"
before="$(calls)"
out="$(STUB_RESULT=IMMUTABLE_RELEASE_DEPLOY_ROLLED_BACK run)"
[[ "$out" == *outcome=failed* && -e "$TMP/state/failed-$T2" ]] || fail "A6 rollback: $out"
out="$(run)"
[[ "$out" == *SKIP_FAILED_COMMIT* && "$(calls)" == $((before + 1)) ]] || fail "A6 should not retry: $out"
[[ "$(notifies 'Deploy fallido')" == 1 ]] || fail "A6 failure not notified"
[[ ! -e "$TMP/drain" ]] || fail "A6 drain flag must be removed after a failed deploy"
pass "A6 rollback is not retried and is notified"

# A7 a newer commit after a failure is attempted again.
T3="$(new_commit fix)"
out="$(run)"
[[ "$out" == *outcome=deployed* ]] || fail "A7 newer commit: $out"
set_current "$T3"
pass "A7 newer commit after failure deploys"

# A8 dirty worktree blocks without deploying.
T4="$(new_commit feature4)"
before="$(calls)"
printf 'x\n' > "$TMP/worktree/untracked.txt"
out="$(run)"
[[ "$out" == *BLOCKED_WORKTREE_NOT_CLEAN* && "$(calls)" == "$before" ]] || fail "A8 dirty: $out"
rm -f "$TMP/worktree/untracked.txt"
pass "A8 dirty worktree blocks"

# A9 concurrent run is skipped.
exec 8>"$TMP/lock"
flock -n 8
out="$(run)"
[[ "$out" == *SKIP_ALREADY_RUNNING* ]] || fail "A9 lock: $out"
exec 8>&-
pass "A9 concurrent run skipped"

# A10 unknown deploy output is a failure, never a success.
out="$(STUB_RESULT=SOMETHING_NEW run)"
[[ "$out" == *outcome=failed* && -e "$TMP/state/failed-$T4" ]] || fail "A10 unknown: $out"
pass "A10 unknown result fails closed"

# A11 retryable results back off between attempts.
T5="$(new_commit feature5)"
before="$(calls)"
out="$(STUB_RESULT=BLOCKED_PRE_CUTOVER AUTO_DEPLOY_BACKOFF_BASE_SECONDS=3600 run)"
[[ "$out" == *outcome=retry* ]] || fail "A11 first attempt: $out"
out="$(STUB_RESULT=BLOCKED_PRE_CUTOVER AUTO_DEPLOY_BACKOFF_BASE_SECONDS=3600 run)"
[[ "$out" == *BACKOFF*attempts=1* && "$(calls)" == $((before + 1)) ]] || fail "A11 backoff: $out"
pass "A11 retry backs off"

# A12 pre-cutover failures retry a bounded number of times, then stop.
T6="$(new_commit feature6)"
for i in 1 2; do
  out="$(STUB_RESULT=DEPLOY_FAILED_BEFORE_CUTOVER run)"
  [[ "$out" == *outcome=retry* && ! -e "$TMP/state/failed-$T6" ]] || fail "A12 attempt $i: $out"
done
out="$(STUB_RESULT=DEPLOY_FAILED_BEFORE_CUTOVER run)"
[[ "$out" == *outcome=failed* && -e "$TMP/state/failed-$T6" ]] || fail "A12 third attempt: $out"
pass "A12 pre-cutover failure retried 3 times then stops"

# A13 a failed notification is retried on the next run.
T7="$(new_commit feature7)"
positions '[{"id": "long_Y"}]'
touch "$NOTIFY_FAIL"
run >/dev/null
[[ ! -e "$TMP/state/notified-waiting-$T7" ]] || fail "A13 marker written despite failed send"
rm -f "$NOTIFY_FAIL"
run >/dev/null
[[ -e "$TMP/state/notified-waiting-$T7" && "$(notifies 'Deploy pendiente')" == 2 ]] || fail "A13 notification not retried"
pass "A13 failed notification is retried"

# A14 a dirty worktree never keeps entries paused.
touch "$TMP/drain"
T8="$(new_commit feature8)"
printf 'x\n' > "$TMP/worktree/untracked.txt"
run >/dev/null
[[ ! -e "$TMP/drain" ]] || fail "A14 blocked worktree must release the drain"
rm -f "$TMP/worktree/untracked.txt"
pass "A14 blocked deploy releases the entry drain"

# A15 the drain is capped per release: after the limit, entries resume and a
# CRITICAL notice is sent while the deploy keeps waiting.
T9="$(new_commit feature9)"
positions '[{"id": "long_stuck"}]'
run >/dev/null
[[ -e "$TMP/drain" ]] || fail "A15 drain should start"
printf '%s\n' "$(( $(date +%s) - 100000 ))" > "$TMP/state/drain-since-$T9"
out="$(run)"
[[ "$out" == *DRAIN_EXPIRED* && ! -e "$TMP/drain" ]] || fail "A15 drain must expire: $out"
[[ "$(notifies 'Deploy bloqueado')" -ge 1 ]] || fail "A15 expiry not notified"
pass "A15 drain is capped per release"

# A16 leftovers of an interrupted build are removed before the next attempt.
positions '[]'
T10="$(new_commit feature10)"
mkdir -p "$TMP/releases/$T10.building/trading" "$TMP/venvs/$T10.building"
out="$(run)"
[[ "$out" == *CLEANED_INTERRUPTED_CANDIDATE* && ! -e "$TMP/releases/$T10.building" && ! -e "$TMP/venvs/$T10.building" ]] || fail "A16 cleanup: $out"
[[ "$out" == *DEPLOY_START* ]] || fail "A16 deploy after cleanup: $out"
pass "A16 interrupted build leftovers are cleaned"

# A17 a leftover that is not a plain directory is never removed.
T11="$(new_commit feature11)"
ln -s "$TMP/release" "$TMP/releases/$T11.building"
before="$(calls)"
out="$(run)"
[[ "$out" == *BLOCKED_CANDIDATE_LEFTOVER_INVALID* && -L "$TMP/releases/$T11.building" && "$(calls)" == "$before" ]] || fail "A17 symlink: $out"
rm "$TMP/releases/$T11.building"
pass "A17 suspicious leftover blocks instead of deleting"

# A18 a deploy killed before the cutover pause is retried, a bounded number of times.
T12="$(new_commit feature12)"
out="$(STUB_RESULT=KILLED run)"
[[ "$out" == *code=DEPLOY_INTERRUPTED_BEFORE_CUTOVER* && "$out" == *outcome=retry* ]] || fail "A18 killed: $out"
STUB_RESULT=KILLED run >/dev/null
out="$(STUB_RESULT=KILLED run)"
[[ "$out" == *outcome=failed* && -e "$TMP/state/failed-$T12" ]] || fail "A18 bounded: $out"
pass "A18 killed before cutover retries then stops"

# A19 a deploy killed after the cutover pause started is never retried.
T13="$(new_commit feature13)"
out="$(STUB_RESULT=KILLED STUB_PRINT='[PAUSE] 2026-12-03T00:00:00Z Short cutover pause' run)"
[[ "$out" == *code=NO_RESULT_RC_* && "$out" == *outcome=failed* ]] || fail "A19 killed in cutover: $out"
pass "A19 killed during cutover fails closed"

# A20 the whole unit was killed mid-deploy (systemd OOM policy): the next run
# books the attempt, retries, and gives up after a bounded number of deaths.
T14="$(new_commit feature14)"
for i in 1 2; do
  printf '%s\n' "$(sed -n '1p' "$TMP/release/.release-commit")" > "$TMP/state/inflight-$T14"
  printf '[PREPARE] validating\n' > "$TMP/state/inflight-$T14.log"
  mkdir -p "$TMP/releases/$T14.building"
  out="$(run)"
  [[ "$out" == *DEPLOY_INTERRUPTED_BEFORE_CUTOVER*outcome=retry* && ! -e "$TMP/state/failed-$T14" ]] || fail "A20 death $i: $out"
  [[ ! -e "$TMP/state/inflight-$T14" && ! -e "$TMP/releases/$T14.building" ]] || fail "A20 cleanup $i"
done
printf '%s\n' "$(sed -n '1p' "$TMP/release/.release-commit")" > "$TMP/state/inflight-$T14"
before="$(calls)"
out="$(run)"
[[ "$out" == *outcome=failed* && -e "$TMP/state/failed-$T14" && "$(calls)" == "$before" ]] || fail "A20 bounded: $out"
[[ "$(notifies 'Deploy interrumpido')" -ge 1 ]] || fail "A20 not notified"
pass "A20 unit killed mid-deploy is counted and bounded"

# A21 a unit killed after the cutover pause started is never retried.
T15="$(new_commit feature15)"
printf '%s\n' "$(sed -n '1p' "$TMP/release/.release-commit")" > "$TMP/state/inflight-$T15"
printf '[PAUSE] 2026-12-03T00:00:00Z pause\n' > "$TMP/state/inflight-$T15.log"
before="$(calls)"
out="$(run)"
[[ "$out" == *DEPLOY_DIED_DURING_CUTOVER* && -e "$TMP/state/failed-$T15" && "$(calls)" == "$before" ]] || fail "A21: $out"
pass "A21 unit killed during cutover fails closed"

# A22 a running deploy (or a process inside a leftover) blocks the cleanup.
T16="$(new_commit feature16)"
mkdir -p "$TMP/releases/$T16.building" "$TMP/proc/4242"
printf 'bash\0/home/binancebot/BinanceBot/ops/deploy_immutable_release.sh\0' > "$TMP/proc/4242/cmdline"
before="$(calls)"
out="$(run)"
[[ "$out" == *SKIP_DEPLOY_ACTIVITY* && -d "$TMP/releases/$T16.building" && "$(calls)" == "$before" ]] || fail "A22 running: $out"
printf 'less\0/home/binancebot/BinanceBot/ops/deploy_immutable_release.sh\0' > "$TMP/proc/4242/cmdline"
out="$(run)"
[[ "$out" == *CLEANED_INTERRUPTED_CANDIDATE* ]] || fail "A22 a pager is not a deploy: $out"
rm -rf "$TMP/proc/4242"
pass "A22 running deploy blocks the cleanup, a pager does not"

# A23 a deploy script that never ran is not mistaken for an interruption.
T17="$(new_commit feature17)"
out="$(AUTO_DEPLOY_DEPLOY_SCRIPT="$TMP/missing.sh" run)"
[[ "$out" == *code=NO_RESULT_RC_127* && "$out" == *outcome=failed* ]] || fail "A23: $out"
pass "A23 missing deploy script fails closed"

# A24 leftovers of an older commit and a venv renamed before its release are swept.
T18="$(new_commit feature18)"
mkdir -p "$TMP/releases/oldcommit.building" "$TMP/venvs/oldcommit2" "$TMP/releases/oldcommit2.building" "$TMP/venvs/$BASE"
out="$(run)"
[[ ! -e "$TMP/releases/oldcommit.building" && ! -e "$TMP/venvs/oldcommit2" && ! -e "$TMP/releases/oldcommit2.building" ]] || fail "A24 sweep: $out"
[[ -d "$TMP/venvs/$BASE" ]] || fail "A24 a finished venv without leftovers is kept"
pass "A24 older leftovers and half-renamed venvs are swept"

# A25 old releases and their venvs are pruned; the current one and the two
# newest others are kept for rollback, and in-use releases are never touched.
for i in 1 2 3 4 5; do
  mkdir -p "$TMP/releases/rel$i" "$TMP/venvs/rel$i"
  touch -d "2026-12-0${i}T00:00:00Z" "$TMP/releases/rel$i"
done
rm -f "$TMP/current" && ln -s "$TMP/releases/rel1" "$TMP/current"
printf '%s\n' "$(sed -n '1p' "$TMP/release/.release-commit")" > "$TMP/releases/rel1/.release-commit"
mkdir -p "$TMP/releases/rel1/trading" && printf '{"positions": []}\n' > "$TMP/releases/rel1/trading/state.json"
mkdir -p "$TMP/proc/5151"
printf 'python3\0%s/releases/rel2/trading/bot.py\0' "$TMP" > "$TMP/proc/5151/cmdline"
# rel6 is the newest but failed (rolled back): it never counts as a keeper.
mkdir -p "$TMP/releases/rel6" "$TMP/venvs/rel6" && touch "$TMP/state/failed-rel6"
# rel0 is old but its venv is the current one: the release is kept.
mkdir -p "$TMP/releases/rel0" && touch -d "2026-11-01T00:00:00Z" "$TMP/releases/rel0"
mkdir -p "$TMP/venvs/rel0" && ln -s "$TMP/venvs/rel0" "$TMP/releases/rel1/.venv"
out="$(AUTO_DEPLOY_KEEP_RELEASES=2 run)"
[[ ! -e "$TMP/releases/rel6" && ! -e "$TMP/venvs/rel6" ]] || fail "A25 failed release must be pruned: $out"
[[ -d "$TMP/releases/rel0" && -d "$TMP/venvs/rel0" && "$out" == *PRUNE_SKIPPED_CURRENT_VENV* ]] || fail "A25 current venv kept: $out"
for keep in rel1 rel5 rel4 rel2; do
  [[ -d "$TMP/releases/$keep" ]] || fail "A25 $keep must be kept: $out"
done
[[ -d "$TMP/venvs/rel1" && -d "$TMP/venvs/rel2" ]] || fail "A25 current and in-use venvs kept"
[[ ! -e "$TMP/releases/rel3" && ! -e "$TMP/venvs/rel3" ]] || fail "A25 rel3 must be pruned: $out"
[[ "$out" == *PRUNED*rel3* && "$out" == *PRUNE_SKIPPED_IN_USE*rel2* ]] || fail "A25 log: $out"
# A build in progress (protected from the leftover sweep by a running deploy)
# is never pruned either.
mkdir -p "$TMP/releases/rel7.building" "$TMP/proc/4343"
touch -d "2026-10-01T00:00:00Z" "$TMP/releases/rel7.building"
printf 'bash\0/x/ops/deploy_immutable_release.sh\0' > "$TMP/proc/4343/cmdline"
AUTO_DEPLOY_KEEP_RELEASES=0 run >/dev/null
[[ -d "$TMP/releases/rel7.building" ]] || fail "A25 a build in progress is never pruned"
rm -rf "$TMP/proc/4343" "$TMP/releases/rel7.building" "$TMP/proc/5151"
rm -f "$TMP/current" && ln -s "$TMP/release" "$TMP/current"
pass "A25 old releases pruned, current, newest two and in-use kept"

# A26 low free disk alerts once a day even when up to date, blocks a pending
# deploy before waiting for flat (no entry drain), and nothing is built.
set_current "$(git -C "$TMP/origin.git" rev-parse main)"
positions '[]'
out="$(AUTO_DEPLOY_MIN_FREE_MB=999999999 run)"
[[ "$out" == *LOW_DISK* && "$out" == *UP_TO_DATE* ]] || fail "A26 up to date low disk: $out"
[[ "$(notifies 'Poco disco')" == 1 ]] || fail "A26 low disk must alert while up to date"
T19="$(new_commit feature19)"
before="$(calls)"
positions '[{"id": "long_X"}]'
out="$(AUTO_DEPLOY_MIN_FREE_MB=999999999 run)"
[[ "$out" == *BLOCKED_LOW_DISK* && "$out" != *WAITING_FOR_FLAT* && "$(calls)" == "$before" ]] || fail "A26 low disk: $out"
[[ ! -e "$TMP/drain" ]] || fail "A26 low disk must not hold entries"
positions '[]'
AUTO_DEPLOY_MIN_FREE_MB=999999999 run >/dev/null
[[ "$(notifies 'Poco disco')" == 1 ]] || fail "A26 low disk must alert once a day"
out="$(run)"
[[ "$out" == *outcome=deployed* ]] || fail "A26 deploys once there is space: $out"
pass "A26 low disk blocks the deploy without pausing trading"

# A27 deploy work dirs in /var/tmp: validation sandboxes are removed, the
# three newest deploy dirs are kept, and nothing is touched while a deploy runs.
for i in 1 2 3 4 5; do
  mkdir -p "$TMP/vartmp/binancebot-immutable-deploy-2026120${i}T000000Z" "$TMP/vartmp/binancebot-candidate-validation-2026120${i}T000000Z"
  touch -d "2026-12-0${i}T00:00:00Z" "$TMP/vartmp/binancebot-immutable-deploy-2026120${i}T000000Z"
done
mkdir -p "$TMP/vartmp/unrelated" "$TMP/proc/4444"
printf 'bash\0/x/ops/deploy_immutable_release.sh\0' > "$TMP/proc/4444/cmdline"
out="$(run)"
[[ "$out" == *PRUNE_TMP_SKIPPED_IN_USE* && -d "$TMP/vartmp/binancebot-candidate-validation-20261201T000000Z" ]] || fail "A27 running deploy: $out"
rm -rf "$TMP/proc/4444"
out="$(run)"
[[ -z "$(ls -d "$TMP/vartmp"/binancebot-candidate-validation-* 2>/dev/null)" ]] || fail "A27 sandboxes must be removed: $out"
for keep in 3 4 5; do
  [[ -d "$TMP/vartmp/binancebot-immutable-deploy-2026120${keep}T000000Z" ]] || fail "A27 newest deploy dir $keep kept"
done
[[ ! -e "$TMP/vartmp/binancebot-immutable-deploy-20261201T000000Z" && -d "$TMP/vartmp/unrelated" ]] || fail "A27 old deploy dirs pruned, others untouched"
pass "A27 deploy work dirs in /var/tmp are pruned safely"

# A28 a "Deploy completado" that failed to send is retried on later runs, even
# though they return early as up to date, and is sent only once.
rm -rf "$TMP/vartmp"/* "$TMP/releases"/* "$TMP/venvs"/* "$TMP/proc"/*
positions '[]'
T28="$(new_commit feature28)"
touch "$NOTIFY_FAIL"
out="$(run)"
[[ "$out" == *outcome=deployed* && -e "$TMP/state/announce-deployed-$T28" ]] || fail "A28 pending notice kept: $out"
set_current "$T28"
before="$(notifies 'Deploy completado')"
run >/dev/null
[[ "$(notifies 'Deploy completado')" == "$before" ]] || fail "A28 must not send while the channel fails"
rm -f "$NOTIFY_FAIL"
out="$(run)"
[[ "$out" == *UP_TO_DATE* && "$(notifies 'Deploy completado')" == $((before + 1)) ]] || fail "A28 retried notice: $out"
[[ ! -e "$TMP/state/announce-deployed-$T28" ]] || fail "A28 pending notice removed after sending"
run >/dev/null
[[ "$(notifies 'Deploy completado')" == $((before + 1)) ]] || fail "A28 notice sent only once"
pass "A28 completed notice is retried until sent, once"

# A29 an expired pending notice is dropped instead of retried forever.
printf 'WARNING\nDeploy completado\nviejo\n' > "$TMP/state/announce-deployed-0000000"
touch -d '2 days ago' "$TMP/state/announce-deployed-0000000"
before="$(notifies 'Deploy completado')"
out="$(run)"
[[ "$out" == *ANNOUNCE_EXPIRED* && ! -e "$TMP/state/announce-deployed-0000000" ]] || fail "A29 expiry: $out"
[[ "$(notifies 'Deploy completado')" == "$before" ]] || fail "A29 expired notice not sent"
pass "A29 stale pending notice expires"

# A30 a docs-only commit is not deployed and does not pause entries; a later
# code commit deploys everything.
docs_commit() {
  local clone="$TMP/dev"
  git -C "$clone" pull -q origin main 2>/dev/null
  mkdir -p "$(dirname "$clone/$2")"
  printf '%s\n' "$1" >> "$clone/$2"
  git -C "$clone" add -A && git -C "$clone" commit -q -m "$1"
  git -C "$clone" push -q origin HEAD:main 2>/dev/null
  git -C "$clone" rev-parse HEAD
}
positions '[{"id": "short_X"}]'
before="$(calls)"
T30="$(docs_commit notes docs/NOTES.md)"
T30b="$(docs_commit readme README.md)"
out="$(run)"
[[ "$out" == *SKIP_DOCS_ONLY* && "$(calls)" == "$before" && ! -e "$TMP/drain" ]] || fail "A30 docs-only skipped: $out"
positions '[]'
T30c="$(docs_commit code trading/x.py)"
out="$(run)"
[[ "$out" == *outcome=deployed* && "$(calls)" == $((before + 1)) ]] || fail "A30 code commit deploys: $out"
pass "A30 docs-only commits are not deployed"

# A31 a move into docs/ or a Markdown file outside docs/ and the root is code.
positions '[]'
git -C "$TMP/dev" pull -q origin main 2>/dev/null
git -C "$TMP/dev" mv trading/x.py docs/x.py && git -C "$TMP/dev" commit -q -m move
git -C "$TMP/dev" push -q origin HEAD:main 2>/dev/null
set_current "$T30c"
before="$(calls)"
out="$(run)"
[[ "$out" == *outcome=deployed* && "$(calls)" == $((before + 1)) ]] || fail "A31 renamed code deploys: $out"
set_current "$(git -C "$TMP/dev" rev-parse HEAD)"
docs_commit prompt trading/prompts/x.md >/dev/null
out="$(run)"
[[ "$out" == *outcome=deployed* ]] || fail "A31 runtime Markdown deploys: $out"
pass "A31 renames into docs/ and runtime Markdown still deploy"

# A32 the same commit deployed again reports its outcome again.
T32="$(git -C "$TMP/dev" rev-parse HEAD)"
before="$(notifies 'Deploy completado')"
set_current "$BASE"
out="$(run)"
[[ "$out" == *outcome=deployed* && "$(notifies 'Deploy completado')" == $((before + 1)) ]] || fail "A32 redeploy notice: $out"
set_current "$T32"
pass "A32 a redeploy of the same commit is announced again"

# A33 a running agent is stopped during the deploy and started again whatever
# the outcome; nothing is touched when there is nothing to deploy.
[[ ! -e "$AGENT_LOG" ]] || fail "A33 an inactive agent must never be touched: $(cat "$AGENT_LOG")"
printf 'active\n' > "$AGENT_STATE"
run >/dev/null
[[ ! -e "$AGENT_LOG" ]] || fail "A33 up to date must not touch the agent"
for result in IMMUTABLE_RELEASE_DEPLOYED BLOCKED_PRE_CUTOVER IMMUTABLE_RELEASE_DEPLOY_ROLLED_BACK KILLED; do
  T33="$(new_commit "agent-$result")"
  : > "$AGENT_LOG"
  out="$(STUB_RESULT="$result" run)"
  [[ "$(tr '\n' ' ' < "$AGENT_LOG")" == "stop start " && "$(cat "$AGENT_STATE")" == active ]] || fail "A33 $result: $out"
  [[ "$(cat "$AGENT_STATE.during")" == inactive && ! -e "$TMP/state/agent-paused" ]] || fail "A33 $result agent ran during deploy"
  set_current "$T33"
done
pass "A33 the agent is stopped during a deploy and always started again"

# A34 a deploy that died leaves the agent stopped: the next run starts it, and
# a failed start is retried.
printf 'inactive\n' > "$AGENT_STATE"; touch "$TMP/state/agent-paused" "$AGENT_START_FAIL"
out="$(run)"
[[ "$out" == *AGENT_RESUME_FAILED* && -e "$TMP/state/agent-paused" ]] || fail "A34 failed start kept: $out"
rm -f "$AGENT_START_FAIL"
out="$(run)"
[[ "$out" == *AGENT_RESUMED* && "$(cat "$AGENT_STATE")" == active && ! -e "$TMP/state/agent-paused" ]] || fail "A34 resume: $out"
pass "A34 an agent left stopped by a dead deploy is started again"

# A35 an agent the operator stopped stays stopped, and a failed stop never
# blocks the deploy.
printf 'inactive\n' > "$AGENT_STATE"; : > "$AGENT_LOG"
T35="$(new_commit agent-off)"
out="$(run)"
[[ "$out" == *outcome=deployed* && ! -s "$AGENT_LOG" ]] || fail "A35 stopped agent untouched: $out"
set_current "$T35"
printf 'active\n' > "$AGENT_STATE"; touch "$AGENT_STOP_FAIL"
T35b="$(new_commit agent-stuck)"
out="$(run)"
[[ "$out" == *AGENT_PAUSE_FAILED* && "$out" == *outcome=deployed* && ! -e "$TMP/state/agent-paused" ]] || fail "A35 failed stop: $out"
rm -f "$AGENT_STOP_FAIL"; set_current "$T35b"
pass "A35 a stopped agent stays stopped and a stuck one never blocks a deploy"

# A36 an agent disabled while a deploy had it paused is not started again.
printf 'inactive\n' > "$AGENT_STATE"; printf 'disabled\n' > "$AGENT_ENABLED"; : > "$AGENT_LOG"
touch "$TMP/state/agent-paused"
out="$(run)"
[[ "$out" == *AGENT_LEFT_DISABLED* && ! -s "$AGENT_LOG" && ! -e "$TMP/state/agent-paused" ]] || fail "A36 disabled: $out"
pass "A36 an agent disabled during a deploy stays off"

printf 'AUTO_DEPLOY_TESTS_PASSED=%s\n' "$PASS"
