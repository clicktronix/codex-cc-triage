#!/usr/bin/env bash
set -u
export CODEX_CC_TRIAGE_REFRESH_CAPABILITIES=1

ROOT="$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)"
DRIVER="$ROOT/plugins/codex-cc-triage/scripts/claude-thread.sh"
FAKE="$ROOT/tests/fixtures/fake-claude.sh"
TMP="$(mktemp -d)" || exit 1
REPO="$TMP/repo"
ARGS_LOG="$TMP/args.log"
PROMPT_LOG="$TMP/prompt.log"
STATE_REL=".agent-state/codex-cc-triage"
failures=0

cleanup() {
  rm -rf "$TMP"
}
trap cleanup EXIT

pass() {
  echo "PASS $1"
}

fail() {
  echo "FAIL $1" >&2
  failures=$((failures + 1))
}

run_bridge() {
  prompt="$1"
  shift
  printf '%s' "$prompt" | env \
    CODEX_CC_TRIAGE_PROJECT_DIR="$REPO" \
    CODEX_CC_TRIAGE_CLAUDE_BIN="$FAKE" \
    CODEX_CC_TRIAGE_MODEL="haiku" \
    CODEX_CC_TRIAGE_MAX_BUDGET_USD="0.25" \
    FAKE_CLAUDE_ARGS_LOG="$ARGS_LOG" \
    FAKE_CLAUDE_PROMPT_LOG="$PROMPT_LOG" \
    FAKE_CLAUDE_PROJECT_DIR="$REPO" \
    "$@" \
    bash "$DRIVER" "${BRIDGE_ARGS[@]}"
}

mkdir -p "$REPO"
(
  cd "$REPO" || exit 1
  git init -q
  git config user.email test@example.com
  git config user.name test
  git checkout -qb main
  printf 'base\n' > tracked.txt
  printf 'stable\n' > mutable.txt
  git add tracked.txt mutable.txt
  git commit -qm init
  git checkout -qb feat/billing
  printf 'committed feature\n' >> tracked.txt
  git add tracked.txt
  git commit -qm feature
  printf 'unstaged feature\n' >> tracked.txt
  printf 'new file\n' > untracked.txt
) || exit 1
export CODEX_CC_TRIAGE_STATE_DIR="$REPO/$STATE_REL"
EXCLUDE_BEFORE="$(cat "$REPO/.git/info/exclude" 2>/dev/null || true)"
MAIN_BASE="$(git -C "$REPO" rev-parse main)"

# Without CODEX_CC_TRIAGE_MAX_BUDGET_USD the bridge sets no dollar ceiling.
for mode in ask plan review; do
  : > "$ARGS_LOG"
  BRIDGE_ARGS=(dispatch "$mode" "default-$mode" main)
  output="$(run_bridge "No ceiling" env -u CODEX_CC_TRIAGE_MAX_BUDGET_USD 2>&1)"
  rc=$?
  if [ "$rc" -eq 0 ] && grep -qx -- -p "$ARGS_LOG" && ! grep -qx -- --max-budget-usd "$ARGS_LOG"; then
    pass "$mode passes no dollar ceiling unless one is set"
  else
    fail "$mode default ceiling (rc=$rc, output=$output)"
  fi
done

BRIDGE_ARGS=(dispatch ask ceiling-capability main)
output="$(run_bridge "Unset ceiling" env -u CODEX_CC_TRIAGE_MAX_BUDGET_USD \
  -u CODEX_CC_TRIAGE_REFRESH_CAPABILITIES FAKE_CLAUDE_MISSING_FLAG=--max-budget-usd 2>&1)"
unset_rc=$?
output="$(run_bridge "Set ceiling" env -u CODEX_CC_TRIAGE_REFRESH_CAPABILITIES \
  FAKE_CLAUDE_MISSING_FLAG=--max-budget-usd 2>&1)"
set_rc=$?
if [ "$unset_rc" -eq 0 ] && [ "$set_rc" -eq 9 ] \
    && printf '%s' "$output" | grep -q 'required flag: --max-budget-usd'; then
  pass "the ceiling flag is capability-checked only when set, past a cached unset run"
else
  fail "ceiling capability check (unset=$unset_rc set=$set_rc, output=$output)"
fi

BRIDGE_ARGS=(dispatch review review-budget main)
: > "$ARGS_LOG"
output="$(run_bridge "Budget-limited review" env FAKE_CLAUDE_BUDGET_ERROR=1 2>&1)"
rc=$?
status_output="$(CODEX_CC_TRIAGE_PROJECT_DIR="$REPO" bash "$DRIVER" status review-budget)"
if [ "$rc" -eq 3 ] && printf '%s' "$output" | grep -q 'reached budget limit ($0.25)' \
  && [ "$(cat "$REPO/$STATE_REL/review-budget.id")" = 11111111-1111-4111-8111-111111111111 ] \
  && [ "$(cat "$REPO/$STATE_REL/review-budget.base")" = "$MAIN_BASE" ] \
  && [ ! -e "$REPO/$STATE_REL/review-budget.last-result" ] \
  && [ ! -e "$REPO/$STATE_REL/review-budget.approved" ] \
  && printf '%s' "$status_output" | grep -q 'rounds=0.*state=budget_exhausted' \
  && [ "$(awk '/^--max-budget-usd$/ {getline; print; exit}' "$ARGS_LOG")" = 0.25 ]; then
  pass "first budget error preserves identity/base without verdict and respects override"
else
  fail "first budget error (rc=$rc, output=$output, status=$status_output)"
fi

BRIDGE_ARGS=(reply review-budget)
: > "$ARGS_LOG"
output="$(run_bridge "Continue with existing authorization" env FAKE_CLAUDE_BUDGET_ERROR=1 2>&1)"
rc=$?
if [ "$rc" -eq 3 ] && grep -qx -- --resume "$ARGS_LOG" \
  && [ "$(cat "$REPO/$STATE_REL/review-budget.failed")" = budget_exhausted ]; then
  pass "repeated exhaustion resumes the same session and stays incomplete"
else
  fail "repeated exhaustion (rc=$rc, output=$output)"
fi

output="$(run_bridge "Reject mismatched identity" env FAKE_CLAUDE_BUDGET_ERROR=1 \
  FAKE_CLAUDE_RETURN_ID=22222222-2222-4222-8222-222222222222 2>&1)"
rc=$?
if [ "$rc" -eq 4 ] && printf '%s' "$output" | grep -q 'session changed id' \
  && [ "$(cat "$REPO/$STATE_REL/review-budget.id")" = 11111111-1111-4111-8111-111111111111 ]; then
  pass "budget error cannot replace a resumed identity"
else
  fail "budget identity mismatch (rc=$rc, output=$output)"
fi

: > "$ARGS_LOG"
output="$(run_bridge "Finish existing review" env 2>&1)"
rc=$?
if [ "$rc" -eq 0 ] && grep -qx -- --resume "$ARGS_LOG" \
  && [ ! -e "$REPO/$STATE_REL/review-budget.failed" ] \
  && [ ! -e "$REPO/$STATE_REL/review-budget.last-error.json" ] \
  && [ "$(cat "$REPO/$STATE_REL/review-budget.last-result")" = FAKE_RESUME ]; then
  pass "successful continuation clears failure and records the result"
else
  fail "successful continuation (rc=$rc, output=$output)"
fi

for budget_rc in 0 1; do
  BRIDGE_ARGS=(dispatch review "budget-invalid-$budget_rc" main)
  output="$(run_bridge "Invalid budget identity" env FAKE_CLAUDE_BUDGET_ERROR=1 \
    FAKE_CLAUDE_RETURN_ID=not-a-uuid FAKE_CLAUDE_BUDGET_RC="$budget_rc" 2>&1)"
  rc=$?
  if [ "$rc" -ne 0 ] && [ ! -e "$REPO/$STATE_REL/budget-invalid-$budget_rc.id" ]; then
    pass "invalid budget identity rejected with Claude exit $budget_rc"
  else
    fail "invalid budget identity accepted (rc=$rc, output=$output)"
  fi
done

BRIDGE_ARGS=(dispatch review budget-zero-exit main)
output="$(run_bridge "Budget error with exit zero" env FAKE_CLAUDE_BUDGET_ERROR=1 FAKE_CLAUDE_BUDGET_RC=0 2>&1)"
rc=$?
if [ "$rc" -eq 3 ] && [ -f "$REPO/$STATE_REL/budget-zero-exit.id" ] \
  && [ ! -e "$REPO/$STATE_REL/budget-zero-exit.last-result" ]; then
  pass "structured budget error remains incomplete even with exit zero"
else
  fail "zero-exit budget error (rc=$rc, output=$output)"
fi

cp "$REPO/mutable.txt" "$TMP/before-budget-mutation"
BRIDGE_ARGS=(dispatch review budget-mutation main)
output="$(run_bridge "Mutation keeps recovery" env FAKE_CLAUDE_BUDGET_ERROR=1 FAKE_CLAUDE_MUTATE=1 2>&1)"
rc=$?
if [ "$rc" -eq 3 ] && [ -e "$REPO/$STATE_REL/budget-mutation.id" ] \
  && printf '%s' "$output" | grep -q 'repository changed during the Claude call'; then
  pass "an advisory session stays recoverable when the repository changes"
else
  fail "advisory budget recovery (rc=$rc, output=$output)"
fi
cp "$TMP/before-budget-mutation" "$REPO/mutable.txt"

name_output="$(CODEX_CC_TRIAGE_PROJECT_DIR="$REPO" bash "$DRIVER" name review 2>&1)"
rc=$?
if [ "$rc" -eq 0 ] && printf '%s' "$name_output" \
  | grep -Eq '^review-feat-billing-[0-9a-f]{12}$'; then
  pass "thread name defaults to the normalized feature branch"
else
  fail "thread name defaults to the normalized feature branch (rc=$rc, output=$name_output)"
fi

name_output="$(CODEX_CC_TRIAGE_PROJECT_DIR="$REPO" bash "$DRIVER" name ask "Оплата / API v2" 2>&1)"
rc=$?
if [ "$rc" -eq 0 ] && printf '%s' "$name_output" \
  | grep -Eq '^ask-api-v2-[0-9a-f]{12}$'; then
  pass "thread name normalizes arbitrary task labels"
else
  fail "thread name normalizes arbitrary task labels (rc=$rc, output=$name_output)"
fi

long_source="$(printf 'a%.0s' {1..120})"
name_output="$(CODEX_CC_TRIAGE_PROJECT_DIR="$REPO" bash "$DRIVER" name plan "$long_source" 2>&1)"
rc=$?
if [ "$rc" -eq 0 ] && [ "${#name_output}" -eq 80 ] \
  && printf '%s' "$name_output" | grep -Eq '^plan-a+-[0-9a-f]{12}$'; then
  pass "long thread names retain a deterministic collision suffix"
else
  fail "long thread names retain a deterministic collision suffix (rc=$rc, output=$name_output)"
fi

slash_name="$(CODEX_CC_TRIAGE_PROJECT_DIR="$REPO" bash "$DRIVER" name review "feat/foo/bar")"
hyphen_name="$(CODEX_CC_TRIAGE_PROJECT_DIR="$REPO" bash "$DRIVER" name review "feat/foo-bar")"
if [ "$slash_name" != "$hyphen_name" ]; then
  pass "normalized thread labels retain collision-resistant identity"
else
  fail "normalized thread labels retain collision-resistant identity"
fi

name_output="$(CODEX_CC_TRIAGE_PROJECT_DIR="$REPO" \
  CODEX_CC_TRIAGE_PYTHON_BIN="$TMP/missing-python" \
  bash "$DRIVER" name ask "runtime-check" 2>&1)"
rc=$?
if [ "$rc" -eq 9 ] && printf '%s' "$name_output" | grep -q 'Python 3.8 or newer'; then
  pass "thread naming reports the Python preflight diagnostic"
else
  fail "thread naming reports the Python preflight diagnostic (rc=$rc, output=$name_output)"
fi

BRIDGE_ARGS=(dispatch plan plan-no-auth)
output="$(run_bridge "Auth preflight" env FAKE_CLAUDE_AUTHENTICATED=0 2>&1)"
rc=$?
status_output="$(CODEX_CC_TRIAGE_PROJECT_DIR="$REPO" bash "$DRIVER" status plan-no-auth 2>&1)"
if [ "$rc" -eq 9 ] && printf '%s' "$output" | grep -q "not authenticated" \
  && printf '%s' "$status_output" | grep -q 'state=failed'; then
  pass "preflight rejects an unauthenticated Claude CLI"
else
  fail "preflight rejects an unauthenticated Claude CLI (rc=$rc, output=$output)"
fi

BRIDGE_ARGS=(dispatch plan plan-missing-flag)
output="$(run_bridge "Capability preflight" env FAKE_CLAUDE_MISSING_FLAG=--safe-mode 2>&1)"
rc=$?
if [ "$rc" -eq 9 ] && printf '%s' "$output" | grep -q "required flag: --safe-mode"; then
  pass "preflight rejects an incompatible Claude CLI"
else
  fail "preflight rejects an incompatible Claude CLI (rc=$rc, output=$output)"
fi

BRIDGE_ARGS=(dispatch plan plan-missing-exact-flag)
output="$(run_bridge "Exact capability preflight" env FAKE_CLAUDE_MISSING_FLAG=--name 2>&1)"
rc=$?
if [ "$rc" -eq 9 ] && printf '%s' "$output" | grep -q "required flag: --name"; then
  pass "preflight requires an exact CLI option token"
else
  fail "preflight requires an exact CLI option token (rc=$rc, output=$output)"
fi

BRIDGE_ARGS=(dispatch plan plan-missing-print)
output="$(run_bridge "Print capability preflight" env FAKE_CLAUDE_MISSING_FLAG=-p 2>&1)"
rc=$?
if [ "$rc" -eq 9 ] && printf '%s' "$output" | grep -q "required flag: -p"; then
  pass "preflight requires Claude print mode"
else
  fail "preflight requires Claude print mode (rc=$rc, output=$output)"
fi

BRIDGE_ARGS=(dispatch plan plan-invalid-timeout)
output="$(run_bridge "Timeout preflight" env CODEX_CC_TRIAGE_TIMEOUT_SECONDS=invalid 2>&1)"
rc=$?
if [ "$rc" -eq 9 ] && printf '%s' "$output" | grep -q "must be a positive integer"; then
  pass "preflight rejects an invalid timeout"
else
  fail "preflight rejects an invalid timeout (rc=$rc, output=$output)"
fi

BRIDGE_ARGS=(dispatch plan plan-auth-timeout)
output="$(run_bridge "Bound auth preflight" env CODEX_CC_TRIAGE_TIMEOUT_SECONDS=1 FAKE_CLAUDE_AUTH_SLEEP_SECONDS=2 2>&1)"
rc=$?
if [ "$rc" -eq 9 ] && printf '%s' "$output" | grep -q "auth status timed out after 1 seconds"; then
  pass "authentication preflight obeys the timeout"
else
  fail "authentication preflight obeys the timeout (rc=$rc, output=$output)"
fi

cp "$REPO/mutable.txt" "$TMP/mutable-before-preflight" || exit 1
before_preflight_mutation="$(cat "$TMP/mutable-before-preflight")"
BRIDGE_ARGS=(dispatch plan plan-preflight-mutation)
output="$(run_bridge "Guard preflight mutation" env FAKE_CLAUDE_PREFLIGHT_MUTATE=1 2>&1)"
rc=$?
if [ "$rc" -eq 8 ] && [ "$(cat "$REPO/mutable.txt")" != "$before_preflight_mutation" ]; then
  pass "mutation guard covers Claude preflight processes"
else
  fail "mutation guard covers Claude preflight processes (rc=$rc, output=$output)"
fi
cp "$TMP/mutable-before-preflight" "$REPO/mutable.txt" || exit 1

: > "$ARGS_LOG"
BRIDGE_ARGS=(dispatch review review-feat-billing main)
output="$(run_bridge "Review billing changes" env 2>&1)"
rc=$?
if [ "$rc" -eq 0 ] && printf '%s' "$output" | grep -q 'FAKE_INITIAL' \
  && printf '%s' "$output" | grep -q '"cost_usd":0.0123' \
  && [ -f "$REPO/$STATE_REL/review-feat-billing.id" ] \
  && [ "$(cat "$REPO/$STATE_REL/review-feat-billing.base")" = "$MAIN_BASE" ] \
  && grep -q 'Review billing changes' "$PROMPT_LOG"; then
  pass "initial review persists session"
else
  fail "initial review persists session (rc=$rc, output=$output)"
fi

context="$REPO/$STATE_REL/review-feat-billing.context.md"
if grep -q 'committed feature' "$context" \
  && grep -q 'unstaged feature' "$context" \
  && grep -q 'new file' "$context"; then
  pass "review context covers committed, unstaged, and untracked changes"
else
  fail "review context covers committed, unstaged, and untracked changes"
fi

if grep -qx -- '--safe-mode' "$ARGS_LOG" \
  && grep -qx -- '--permission-mode' "$ARGS_LOG" \
  && grep -qx -- 'dontAsk' "$ARGS_LOG" \
  && grep -qx -- 'Read,Glob,Grep' "$ARGS_LOG" \
  && grep -qx -- '--strict-mcp-config' "$ARGS_LOG" \
  && ! grep -q 'Review billing changes' "$ARGS_LOG" \
  && ! grep -qx -- '--max-turns' "$ARGS_LOG"; then
  pass "Claude invocation enforces current read-only flags"
else
  fail "Claude invocation enforces current read-only flags"
fi

: > "$ARGS_LOG"
BRIDGE_ARGS=(dispatch review review-feat-billing main)
output="$(run_bridge "Re-review after fixes" env 2>&1)"
rc=$?
if [ "$rc" -eq 0 ] && printf '%s' "$output" | grep -q 'FAKE_RESUME' \
  && grep -qx -- '--resume' "$ARGS_LOG"; then
  pass "review resumes existing Claude session"
else
  fail "review resumes existing Claude session (rc=$rc, output=$output)"
fi

BRIDGE_ARGS=(dispatch plan review-feat-billing)
output="$(run_bridge "Wrong mode" env 2>&1)"
rc=$?
if [ "$rc" -eq 6 ] && printf '%s' "$output" | grep -q "belongs to mode 'review'"; then
  pass "mode mismatch refuses thread pollution"
else
  fail "mode mismatch refuses thread pollution (rc=$rc, output=$output)"
fi

BRIDGE_ARGS=(dispatch review review-feat-billing feat/billing)
output="$(run_bridge "Wrong base" env 2>&1)"
rc=$?
if [ "$rc" -eq 6 ] && printf '%s' "$output" | grep -q "already reviews '$MAIN_BASE'"; then
  pass "base mismatch refuses scope drift"
else
  fail "base mismatch refuses scope drift (rc=$rc, output=$output)"
fi

git -C "$REPO" branch -f main HEAD
BRIDGE_ARGS=(dispatch review review-feat-billing main)
output="$(run_bridge "Moved base" env 2>&1)"
rc=$?
if [ "$rc" -eq 6 ] && printf '%s' "$output" | grep -q "main.*now resolves"; then
  pass "moving target ref cannot change a review thread base"
else
  fail "moving target ref cannot change a review thread base (rc=$rc, output=$output)"
fi
git -C "$REPO" branch -f main "$MAIN_BASE"

BRIDGE_ARGS=(reply missing-thread)
output="$(run_bridge "Missing" env 2>&1)"
rc=$?
if [ "$rc" -eq 6 ]; then
  pass "reply requires existing thread"
else
  fail "reply requires existing thread (rc=$rc, output=$output)"
fi

BRIDGE_ARGS=(dispatch ask ask-architecture)
output="$(run_bridge "Which boundary owns this decision?
## prompt heading is not a round" env 2>&1)"
rc=$?
if [ "$rc" -eq 0 ] && printf '%s' "$output" | grep -q 'FAKE_INITIAL' \
  && [ "$(cat "$REPO/$STATE_REL/ask-architecture.mode" 2>/dev/null)" = "ask" ]; then
  pass "bounded question uses a resumable ask thread"
else
  fail "bounded question uses a resumable ask thread (rc=$rc, output=$output)"
fi

BRIDGE_ARGS=(reply ask-architecture)
run_bridge "Verbose resume failure" env FAKE_CLAUDE_FAIL=1 >/dev/null 2>&1
verbose_rc=$?
BRIDGE_ARGS=(reply ask-architecture)
output="$(run_bridge "Silent resume failure" env FAKE_CLAUDE_SILENT_FAIL=1 2>&1)"
rc=$?
status_output="$(CODEX_CC_TRIAGE_PROJECT_DIR="$REPO" bash "$DRIVER" status ask-architecture 2>&1)"
if [ "$verbose_rc" -eq 3 ] && [ "$rc" -eq 3 ] \
  && printf '%s' "$status_output" | grep -q 'state=failed' \
  && printf '%s' "$status_output" | grep -q 'rounds=1' \
  && printf '%s' "$status_output" | grep -q 'session=11111111-1111-4111-8111-111111111111' \
  && grep -q 'failed without diagnostic output' "$REPO/$STATE_REL/ask-architecture.last-error.stderr" \
  && [ ! -e "$REPO/$STATE_REL/ask-architecture.last-error.json" ]; then
  pass "silent failed resume replaces stale diagnostics"
else
  fail "silent failed resume replaces stale diagnostics (rc=$rc, status=$status_output, output=$output)"
fi

BRIDGE_ARGS=(reply ask-architecture)
output="$(run_bridge "Recover after silent failure" env 2>&1)"
rc=$?
status_output="$(CODEX_CC_TRIAGE_PROJECT_DIR="$REPO" bash "$DRIVER" status ask-architecture 2>&1)"
if [ "$rc" -eq 0 ] && printf '%s' "$status_output" | grep -q 'state=ready' \
  && printf '%s' "$status_output" | grep -q 'rounds=2' \
  && [ ! -e "$REPO/$STATE_REL/ask-architecture.failed" ] \
  && [ ! -e "$REPO/$STATE_REL/ask-architecture.last-error.stderr" ]; then
  pass "successful retry clears failed thread state"
else
  fail "successful retry clears failed thread state (rc=$rc, status=$status_output, output=$output)"
fi

BRIDGE_ARGS=(dispatch plan plan-failure)
output="$(run_bridge "Fail" env FAKE_CLAUDE_FAIL=1 2>&1)"
rc=$?
if [ "$rc" -eq 3 ] \
  && [ -s "$REPO/$STATE_REL/plan-failure.last-error.json" ] \
  && [ -s "$REPO/$STATE_REL/plan-failure.last-error.stderr" ]; then
  pass "Claude failure preserves diagnostics"
else
  fail "Claude failure preserves diagnostics (rc=$rc, output=$output)"
fi

status_output="$(CODEX_CC_TRIAGE_PROJECT_DIR="$REPO" bash "$DRIVER" status plan-failure 2>&1)"
rc=$?
if [ "$rc" -eq 0 ] && printf '%s' "$status_output" | grep -q 'state=failed' \
  && printf '%s' "$status_output" | grep -q 'rounds=0' \
  && printf '%s' "$status_output" | grep -q 'session=-'; then
  pass "status exposes a failed initial dispatch"
else
  fail "status exposes a failed initial dispatch (rc=$rc, output=$status_output)"
fi

BRIDGE_ARGS=(dispatch plan plan-timeout)
output="$(run_bridge "Timeout" env CODEX_CC_TRIAGE_TIMEOUT_SECONDS=1 FAKE_CLAUDE_SLEEP_SECONDS=2 2>&1)"
rc=$?
if [ "$rc" -eq 3 ] \
  && printf '%s' "$output" | grep -q 'timed out after 1 seconds' \
  && grep -q 'timed out after 1 seconds' "$REPO/$STATE_REL/plan-timeout.last-error.stderr"; then
  pass "wall-clock timeout terminates Claude and preserves diagnostics"
else
  fail "wall-clock timeout terminates Claude and preserves diagnostics (rc=$rc, output=$output)"
fi

BRIDGE_ARGS=(dispatch plan plan-child-124)
output="$(run_bridge "Child 124" env FAKE_CLAUDE_EXIT_124=1 2>&1)"
rc=$?
if [ "$rc" -eq 3 ] && printf '%s' "$output" | grep -q 'Claude exited 124' \
  && ! printf '%s' "$output" | grep -q 'timed out'; then
  pass "child exit 124 is not mislabeled as a wrapper timeout"
else
  fail "child exit 124 is not mislabeled as a wrapper timeout (rc=$rc, output=$output)"
fi

before_mutation="$(cat "$REPO/mutable.txt")"
BRIDGE_ARGS=(dispatch plan plan-mutation)
output="$(run_bridge "Mutate" env FAKE_CLAUDE_MUTATE=1 2>&1)"
rc=$?
if [ "$rc" -eq 0 ] && [ "$(cat "$REPO/mutable.txt")" != "$before_mutation" ] \
  && printf '%s' "$output" | grep -q 'repository changed during the Claude call'; then
  pass "mutation warning covers changed dirty content"
else
  fail "mutation warning covers changed dirty content (rc=$rc, output=$output)"
fi

BRIDGE_ARGS=(dispatch plan plan-stage-mutation)
output="$(run_bridge "Stage" env FAKE_CLAUDE_STAGE=1 2>&1)"
rc=$?
if [ "$rc" -eq 0 ] && ! git -C "$REPO" diff --cached --quiet -- tracked.txt \
  && printf '%s' "$output" | grep -q 'repository changed during the Claude call'; then
  pass "mutation warning covers index-only changes"
else
  fail "mutation warning covers index-only changes (rc=$rc, output=$output)"
fi
git -C "$REPO" reset -q HEAD -- tracked.txt

mkdir -p "$REPO/$STATE_REL/plan-locked.active"
printf '%s\n' "$$" > "$REPO/$STATE_REL/plan-locked.active/pid"
BRIDGE_ARGS=(dispatch plan plan-locked)
output="$(run_bridge "Locked" env 2>&1)"
rc=$?
if [ "$rc" -eq 10 ]; then
  pass "live lock serializes a thread"
else
  fail "live lock serializes a thread (rc=$rc, output=$output)"
fi
rm -f "$REPO/$STATE_REL/plan-locked.active/pid"
rmdir "$REPO/$STATE_REL/plan-locked.active"

mkdir -p "$REPO/$STATE_REL/plan-stale.active"
printf '99999999\n' > "$REPO/$STATE_REL/plan-stale.active/pid"
BRIDGE_ARGS=(dispatch plan plan-stale)
output="$(run_bridge "Stale" env 2>&1)"
rc=$?
if [ "$rc" -eq 0 ] && printf '%s' "$output" | grep -q 'FAKE_INITIAL'; then
  pass "stale lock is taken over"
else
  fail "stale lock is taken over (rc=$rc, output=$output)"
fi

status_output="$(CODEX_CC_TRIAGE_PROJECT_DIR="$REPO" bash "$DRIVER" status review-feat-billing 2>&1)"
rc=$?
if [ "$rc" -eq 0 ] && printf '%s' "$status_output" | grep -q 'mode=review' \
  && printf '%s' "$status_output" | grep -q "base=$MAIN_BASE" \
  && printf '%s' "$status_output" | grep -q 'rounds=2' \
  && printf '%s' "$status_output" | grep -q 'state=ready'; then
  pass "status reports mode and base"
else
  fail "status reports mode and base (rc=$rc, output=$status_output)"
fi

reset_output="$(CODEX_CC_TRIAGE_PROJECT_DIR="$REPO" bash "$DRIVER" new review-feat-billing 2>&1)"
rc=$?
if [ "$rc" -eq 0 ] && [ ! -e "$REPO/$STATE_REL/review-feat-billing.id" ]; then
  pass "new resets only named thread"
else
  fail "new resets only named thread (rc=$rc, output=$reset_output)"
fi

if git -C "$REPO" check-ignore -q "$STATE_REL/probe" \
  && [ "$(cat "$REPO/.git/info/exclude" 2>/dev/null || true)" = "$EXCLUDE_BEFORE" ]; then
  pass "thread state is locally ignored"
else
  fail "thread state is locally ignored"
fi

ORIGINAL_REPO="$REPO"
REPO="$TMP/head-repo"
export CODEX_CC_TRIAGE_STATE_DIR="$REPO/$STATE_REL"
mkdir -p "$REPO"
(
  cd "$REPO" || exit 1
  git init -q
  git config user.email test@example.com
  git config user.name test
  git checkout -qb main
  printf 'base\n' > tracked.txt
  printf 'stable\n' > mutable.txt
  git add tracked.txt mutable.txt
  git commit -qm init
  printf 'worktree change\n' >> tracked.txt
) || exit 1
expected_base="$(git -C "$REPO" rev-parse HEAD)"
BRIDGE_ARGS=(dispatch review review-main)
output="$(run_bridge "Review main worktree" env 2>&1)"
rc=$?
stored_base="$(cat "$REPO/$STATE_REL/review-main.base" 2>/dev/null || true)"
if [ "$rc" -eq 0 ] && [ "$stored_base" = "$expected_base" ]; then
  pass "HEAD fallback pins the original review base commit"
else
  fail "HEAD fallback pins the original review base commit (rc=$rc, base=$stored_base, output=$output)"
fi
REPO="$ORIGINAL_REPO"
export CODEX_CC_TRIAGE_STATE_DIR="$REPO/$STATE_REL"

BRIDGE_ARGS=(dispatch review review-too-large main)
output="$(run_bridge "Review bounded context" env CODEX_CC_TRIAGE_CONTEXT_LIMIT=256 2>&1)"
rc=$?
if [ "$rc" -eq 7 ] && printf '%s' "$output" | grep -q 'review context exceeds'; then
  pass "oversized review context fails instead of omitting files"
else
  fail "oversized review context fails instead of omitting files (rc=$rc, output=$output)"
fi

OUTSIDE_ID="$TMP/outside-id"
printf 'outside-safe\n' > "$OUTSIDE_ID"
ln -s "$OUTSIDE_ID" "$REPO/$STATE_REL/plan-file-link.id"
BRIDGE_ARGS=(dispatch plan plan-file-link)
output="$(run_bridge "Reject file symlink" env 2>&1)"
rc=$?
if [ "$rc" -eq 7 ] && [ "$(cat "$OUTSIDE_ID")" = "outside-safe" ]; then
  pass "symlinked thread file is rejected"
else
  fail "symlinked thread file is rejected (rc=$rc, output=$output)"
fi
rm -f "$REPO/$STATE_REL/plan-file-link.id"

mkdir "$REPO/$STATE_REL/plan-directory.id"
BRIDGE_ARGS=(dispatch plan plan-directory)
output="$(run_bridge "Reject non-file state" env 2>&1)"
rc=$?
if [ "$rc" -eq 7 ]; then
  pass "non-regular thread file is rejected"
else
  fail "non-regular thread file is rejected (rc=$rc, output=$output)"
fi
rmdir "$REPO/$STATE_REL/plan-directory.id"

SYMLINK_REPO="$TMP/symlink-repo"
SYMLINK_TARGET="$TMP/symlink-target"
mkdir -p "$SYMLINK_REPO" "$SYMLINK_TARGET"
(
  cd "$SYMLINK_REPO" || exit 1
  git init -q
  git config user.email test@example.com
  git config user.name test
  printf 'base\n' > tracked.txt
  git add tracked.txt
  git commit -qm init
  ln -s "$SYMLINK_TARGET" .agent-state
) || exit 1
REPO="$SYMLINK_REPO"
export CODEX_CC_TRIAGE_STATE_DIR="$REPO/$STATE_REL"
BRIDGE_ARGS=(dispatch plan plan-symlink)
output="$(run_bridge "Reject symlink" env 2>&1)"
rc=$?
if [ "$rc" -eq 7 ] && [ ! -e "$SYMLINK_TARGET/codex-cc-triage/plan-symlink.id" ]; then
  pass "symlinked state parent is rejected"
else
  fail "symlinked state parent is rejected (rc=$rc, output=$output)"
fi
REPO="$ORIGINAL_REPO"
export CODEX_CC_TRIAGE_STATE_DIR="$REPO/$STATE_REL"

exit "$failures"
