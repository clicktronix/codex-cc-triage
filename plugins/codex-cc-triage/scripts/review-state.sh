#!/usr/bin/env bash
# Machine-readable required Claude review bound to one clean candidate.
#
# begin <thread> --base <ref> --spec <path> [--cap 1..7] [--closing|--integration]
# mode|header <thread>
# preflight <thread> <mode> <base-sha> <fingerprint>   (prompt on stdin)
# record <thread> foreground <claim-token>
# abort <thread> <dispatch-failure|timeout|tool-failure> <claim-token>
# check <thread>
# renew <thread> --by <who> [--rounds 1..7]
# reset <thread>
set -u
umask 077

SELF_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
# shellcheck source=lock-lib.sh
. "$SELF_DIR/lock-lib.sh"
STATE_HELPER="$SELF_DIR/state-dir.sh"
SNAPSHOT="$SELF_DIR/repo_snapshot.py"
PYTHON_BIN="${CODEX_CC_TRIAGE_PYTHON_BIN:-python3}"

die() { code="$1"; shift; echo "codex-cc-triage: $*" >&2; exit "$code"; }
usage() {
  die 2 "usage: review-state.sh begin <thread> --base <ref> --spec <path> [--cap 1..7] [--closing|--integration] | mode|header <thread> | preflight <thread> <mode> <base-sha> <fingerprint> (prompt on stdin) | record <thread> foreground <claim-token> | abort <thread> <dispatch-failure|timeout|tool-failure> <claim-token> | check <thread> | renew <thread> --by <who> [--rounds 1..7] | reset <thread>"
}

VERB="${1:-}"; THREAD="${2:-}"
[ -n "$VERB" ] && [ -n "$THREAD" ] || usage
[ "${#THREAD}" -le 80 ] || die 2 "thread name exceeds 80 characters"
case "$THREAD" in
  [A-Za-z0-9]*) ;;
  *) die 2 "thread name must start with an ASCII letter or digit" ;;
esac
case "$THREAD" in *[!A-Za-z0-9._-]*) die 2 "invalid thread name" ;; esac

ROOT="${CODEX_CC_TRIAGE_PROJECT_DIR:-$PWD}"
cd "$ROOT" 2>/dev/null || die 7 "cannot enter repository"
if ! ROOT="$(git rev-parse --show-toplevel 2>/dev/null)"; then
  [ "$#" -eq 2 ] || die 7 "required review needs a Git repository"
  case "$VERB" in
    mode) echo advisory; exit 0 ;;
    *) die 7 "required review needs a Git repository" ;;
  esac
fi
cd "$ROOT" || die 7 "cannot enter repository root"
ROOT="$(pwd -P)" || die 7 "cannot canonicalize repository root"
export CODEX_CC_TRIAGE_PROJECT_DIR="$ROOT"
case "$VERB" in
  mode|header|preflight|check) STATE_DIR="$(bash "$STATE_HELPER" --read-only)" || exit $? ;;
  *) STATE_DIR="$(bash "$STATE_HELPER")" || exit $? ;;
esac
STATE_REL=".agent-state/codex-cc-triage"
CANDIDATE="$STATE_DIR/$THREAD.candidate"
PREPARED="$STATE_DIR/$THREAD.claim-prep"
REVIEW_STATE="$STATE_DIR/$THREAD.review-state"
LOOP_STATE="$STATE_DIR/$THREAD.review-loop"
APPROVED="$STATE_DIR/$THREAD.approved"
ACTIVE_LEASE="$STATE_DIR/$THREAD.active"
REVIEW_LOCK="$STATE_DIR/$THREAD.review-lock"
RECLAIM_LOCK="$STATE_DIR/$THREAD.review-lock-reclaim"

field() { sed -n "s/^${2}=//p" "$1" 2>/dev/null | head -1; }
valid_decimal() {
  value="$1"; max_length="$2"
  case "$value" in ''|0[0-9]*|*[!0-9]*) return 1 ;; esac
  [ "${#value}" -le "$max_length" ]
}
timestamp() { date -u +%FT%TZ; }
atomic_write() {
  destination="$1"
  temporary="$(mktemp "$destination.tmp.XXXXXX")" || return 1
  if cat > "$temporary" && mv -f "$temporary" "$destination"; then return 0; fi
  rm -f "$temporary" 2>/dev/null
  return 1
}
assert_state_files_safe() {
  local suffix
  for suffix in $CODEX_CC_THREAD_SUFFIXES; do
    assert_regular_or_missing "$STATE_DIR/$THREAD.$suffix" "required-review state"
  done
  assert_directory_or_missing "$ACTIVE_LEASE" "dispatch lease"
  assert_regular_or_missing "$ACTIVE_LEASE/pid" "dispatch lease owner"
}
assert_review_lock_safe() {
  assert_directory_or_missing "$REVIEW_LOCK" "required-review lock"
  assert_regular_or_missing "$REVIEW_LOCK/owner" "required-review lock owner"
}
assert_reclaim_lock_safe() {
  assert_directory_or_missing "$RECLAIM_LOCK" "review reclaim lock"
  assert_regular_or_missing "$RECLAIM_LOCK/owner" "review reclaim lock owner"
}
remove_owned_review_lock() {
  codex_cc_lock_release_owned "$REVIEW_LOCK" owner "$$"
}
remove_owned_reclaim_lock() {
  codex_cc_lock_release_owned "$RECLAIM_LOCK" owner "$$"
}
lock_is_stale() {
  codex_cc_lock_is_stale "$1" owner
}
acquire_reclaim_lock() {
  local rc
  codex_cc_lock_acquire_reclaim "$RECLAIM_LOCK" owner "$$" 100
  rc=$?
  [ "$rc" -ne 7 ] || die 7 "unsafe review reclaim lock"
  return "$rc"
}
cleanup_review_locks() {
  remove_owned_reclaim_lock
  remove_owned_review_lock
}
try_reclaim_review_lock() {
  acquire_reclaim_lock || return 1

  # Re-read the current generation only after holding the reclamation guard.
  # No contender may act on an owner sampled before another process acquired
  # a fresh main lock.
  assert_review_lock_safe
  if [ ! -d "$REVIEW_LOCK" ]; then
    remove_owned_reclaim_lock
    return 0
  fi
  reclaim=false
  lock_is_stale "$REVIEW_LOCK" && reclaim=true
  if $reclaim; then
    owner="$(cat "$REVIEW_LOCK/owner" 2>/dev/null)"
    [ "$(cat "$RECLAIM_LOCK/owner" 2>/dev/null)" = "$$" ] \
      || die 7 "lost review reclaim lock"
    stale_lock="$REVIEW_LOCK.stale.$$"
    [ ! -e "$stale_lock" ] && [ ! -L "$stale_lock" ] \
      || die 7 "stale review-state lock path already exists"
    if mv "$REVIEW_LOCK" "$stale_lock" 2>/dev/null; then
      [ ! -L "$stale_lock" ] \
        || { rm -f "$stale_lock"; die 7 "refused symlinked stale review lock"; }
      [ ! -L "$stale_lock/owner" ] \
        || die 7 "refused symlinked stale review lock owner"
      [ "$(cat "$stale_lock/owner" 2>/dev/null)" = "$owner" ] \
        || die 7 "review lock generation changed during reclaim"
      modified="$(codex_cc_lock_mtime_epoch "$stale_lock")"
      case "$modified" in ''|*[!0-9]*) age=unknown ;; *) age="$(( $(date +%s) - modified ))s" ;; esac
      echo "codex-cc-triage: took over a stale review-state lock (owner '$owner', age $age)" >&2
      rm -f "$stale_lock/owner" 2>/dev/null
      rmdir "$stale_lock" 2>/dev/null || true
    fi
  fi
  remove_owned_reclaim_lock
  $reclaim
}
acquire_review_lock() {
  [ ! -d "$STATE_DIR" ] || [ -w "$STATE_DIR" ] || die 7 "cannot write state in $STATE_DIR"
  trap cleanup_review_locks EXIT
  trap 'exit 129' HUP
  trap 'exit 130' INT
  trap 'exit 143' TERM
  waits=0
  while :; do
    assert_review_lock_safe
    assert_reclaim_lock_safe
    if mkdir "$REVIEW_LOCK" 2>/dev/null; then
      # A caller that finds another owner in its new directory waits like any contender.
      (set -C; printf '%s\n' "$$" > "$REVIEW_LOCK/owner") 2>/dev/null \
        && [ "$(cat "$REVIEW_LOCK/owner" 2>/dev/null)" = "$$" ] && return 0
    elif try_reclaim_review_lock; then
      continue
    fi
    waits=$((waits + 1))
    [ "$waits" -lt 100 ] || die 10 "review-state lock is busy"
    sleep 0.05 2>/dev/null || sleep 1
  done
}
assert_no_live_dispatch() {
  allowed_pid="${1:-}"
  [ -d "$ACTIVE_LEASE" ] || return 0
  [ -z "$allowed_pid" ] || [ "$(cat "$ACTIVE_LEASE/pid" 2>/dev/null)" != "$allowed_pid" ] || return 0
  codex_cc_lock_is_stale "$ACTIVE_LEASE" pid || die 10 "thread dispatch is active: $THREAD"
  # Leave the dead lease for the driver's ownership-checked reclaim. Recovery
  # of an unfinished claim must preserve the session id and conversation log.
  return 0
}
head_sha() { git rev-parse --verify HEAD 2>/dev/null; }
tree_sha() { git rev-parse --verify 'HEAD^{tree}' 2>/dev/null; }
fingerprint() {
  "$PYTHON_BIN" "$SNAPSHOT" fingerprint --root "$ROOT" --state-rel "$STATE_REL"
}
assert_clean_candidate() { # exit code and message for a checkout that differs from its commit
  tracked="$(git ls-files -- "$STATE_REL")" || die 7 "cannot inspect the checkout with git ls-files"
  [ -z "$tracked" ] || die "$1" "$2 ($STATE_REL is tracked: remove it from the commit)"
  status="$(git status --porcelain -uall --ignore-submodules=none)" \
    || die 7 "cannot inspect the checkout with git status"
  dirty="$(printf '%s\n' "$status" \
    | grep -vE '^.. \.agent-state/codex-cc-triage(/|$)' || true)"
  [ -z "$dirty" ] || die "$1" "$2"
}
approval_covers() { [ -n "$1" ] && [ "$(field "$APPROVED" head)" = "$1" ]; }
result_verdict() {
  "$PYTHON_BIN" - "$STATE_DIR/$THREAD.last-result" <<'PY'
import re
import sys
from pathlib import Path

path = Path(sys.argv[1])
try:
    lines = path.read_text(encoding="utf-8").splitlines()
except (OSError, UnicodeError):
    raise SystemExit(1)
verdicts = []
last_line = None
fence = None
for raw in lines:
    if raw.strip():
        last_line = raw.rstrip()
    marker = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", raw)
    if marker:
        sequence, rest = marker.groups()
        current = (sequence[0], len(sequence))
        if fence is None:
            if current[0] == "`" and "`" in rest:
                continue
            fence = current
        elif current[0] == fence[0] and current[1] >= fence[1] and not rest.strip():
            fence = None
        continue
    if fence is not None:
      continue
    if not raw.strip():
      continue
    raw = raw.rstrip()
    if raw in {"APPROVE", "REQUEST_CHANGES"}:
        verdicts.append(raw)
if fence is not None or len(verdicts) != 1 or last_line != verdicts[0]:
    raise SystemExit(10)
print(verdicts[0])
PY
}
scope_header() { # base head spec
  local kind parent target
  kind="$(field "$CANDIDATE" kind)"
  printf 'REQUIRED_REVIEW\nBASE_SHA: %s\nCANDIDATE_SHA: %s\nSPEC_PATH: %s\n' "$1" "$2" "$3"
  [ -n "$kind" ] || return 0
  parent="$(field "$CANDIDATE" from_head)"
  [ -n "$parent" ] || return 1
  case "$kind" in
    closing) echo "CLOSING_ROUND: review fixes in $parent..$2 and affected callers." ;;
    integration)
      target="$(git rev-parse --verify "$2^2" 2>/dev/null)" || return 1
      echo "INTEGRATION_ROUND: review the merge of target $target into $parent and every conflict resolution." ;;
    *) return 1 ;;
  esac
}
prompt_scope_exact() { # file or - for stdin; 0 exact, 1 mismatch, 2 unreadable
  local expected
  expected="$(scope_header "$2" "$3" "$4")" || return 1
  "$PYTHON_BIN" - "$1" "$expected" 3<&0 <<'PY'
import os
import sys
from pathlib import Path

path, header = sys.argv[1:]
try:
    with (os.fdopen(3, encoding="utf-8") if path == "-" else Path(path).open(encoding="utf-8")) as prompt:
        lines = prompt.read().split("\n")
except (OSError, UnicodeError):
    raise SystemExit(2)
expected = header.split("\n")
if lines[:len(expected)] != expected or any(lines.count(line) != 1 for line in expected):
    raise SystemExit(1)
PY
}
write_state() { # status verdict reason; the rest describes the candidate of the claim
  {
    printf 'version=1\nstatus=%s\nverdict=%s\n' "$1" "$2"
    grep -E '^(head|tree|fingerprint|base_sha|spec_path|cap)=' "$CANDIDATE"
    printf 'reason=%s\ntimestamp=%s\n' "$3" "$(timestamp)"
  } | atomic_write "${4:-$REVIEW_STATE}" || die 7 "cannot write review state"
}
# The allowance and its exceptions are published together. A replayed record
# for the same claim must make exactly the same budget decision.
read_contract() {
  LOOP_BASE="$(field "$LOOP_STATE" base_sha)"
  LOOP_SPEC="$(field "$LOOP_STATE" spec_path)"
  LOOP_CAP="$(field "$LOOP_STATE" cap)"
  ATTEMPTS="$(field "$LOOP_STATE" attempts)"
  [ -n "$LOOP_BASE" ] && [ -n "$LOOP_SPEC" ] \
    || die 7 "invalid required review loop contract"
  case "$LOOP_CAP" in [1-7]) ;; *) die 7 "invalid required review loop cap" ;; esac
  valid_decimal "$ATTEMPTS" 7 && [ "$ATTEMPTS" -le "$LOOP_CAP" ] || invalid_claim
}
read_set() {
  REVIEWED="$(field "$LOOP_STATE" reviewed)"
  CLOSED="$(field "$LOOP_STATE" closed)"
  REFUND="$(field "$LOOP_STATE" refund)"
  MERGE_RETRY="$(field "$LOOP_STATE" merge_retry)"
}
write_loop_state() { # base spec cap attempts [renewed_by]; renewed_by is carried over
  renewed_by="${5-$(field "$LOOP_STATE" renewed_by)}"
  {
    printf 'version=1\nbase_sha=%s\nspec_path=%s\ncap=%s\nattempts=%s\n' "$1" "$2" "$3" "$4"
    if [ "$VERB" != renew ]; then
      [ -z "$REVIEWED" ] || printf 'reviewed=%s\n' "$REVIEWED"
      [ -z "$CLOSED" ] || printf 'closed=%s\n' "$CLOSED"
      [ -z "$REFUND" ] || printf 'refund=%s\n' "$REFUND"
      [ -z "$MERGE_RETRY" ] || printf 'merge_retry=%s\n' "$MERGE_RETRY"
    fi
    [ -z "$renewed_by" ] || printf 'renewed_by=%s\n' "$renewed_by"
    printf 'timestamp=%s\n' "$(timestamp)"
  } | atomic_write "$LOOP_STATE" || die 7 "cannot write review loop"
}
no_findings() {
  write_state NO_FINDINGS REQUEST_CHANGES missing_location
  die 10 "NO_FINDINGS: REQUEST_CHANGES without a file:line. Repeat this round and ask for locations"
}
invalid_claim() { die 10 "INVALID_CLAIM_STATE: inspect saved state; follow Recovery in claude-thread-new before resetting"; }
# The spec path as Git tracks it, or nothing: docs/./plan.md and docs/plan.md are one spec.
tracked_spec() { git --literal-pathspecs ls-files -z --error-unmatch -- "$1" 2>/dev/null | tr -d '\0'; }
refuse_second_contract() { # The cap belongs to one line of commits on a base and spec, not to a thread name.
  local kind path name head
  # A claim writes its loop before it removes its journal, so scanning journals first misses neither.
  for kind in claim-prep review-loop; do
    for path in "$STATE_DIR"/*."$kind"; do
      name="${path##*/}"; name="${name%.*}"
      [ "$name" != "$THREAD" ] && [ -f "$path" ] && [ ! -L "$path" ] || continue
      head="$(field "$path" head)"; [ -n "$head" ] || head="$(field "$STATE_DIR/$name.candidate" head)"
      [ "$(field "$path" base_sha)" = "$BASE_SHA" ] \
        && [ "$(tracked_spec "$(field "$path" spec_path)")" = "$SPEC_PATH" ] \
        && git merge-base --is-ancestor "$head" "$HEAD_SHA" 2>/dev/null || continue
      rm -f "$PREPARED"
      [ "$kind" = review-loop ] \
        || die 10 "CONTRACT_EXISTS: thread $name has an unfinished begin on this base and spec; retry, or run begin on that thread if nobody else is"
      die 10 "CONTRACT_EXISTS: thread $name already reviews this base and spec; continue or renew it there"
    done
  done
}
is_required() { [ -f "$LOOP_STATE" ] || [ -f "$PREPARED" ] || [ -f "$CANDIDATE" ] || [ -f "$REVIEW_STATE" ] || [ -f "$APPROVED" ]; }
publish_claim() {
  write_loop_state "$BASE_SHA" "$SPEC_PATH" "$CAP" "$ATTEMPT"
  rm -f "$STATE_DIR/$THREAD.last-prompt" "$STATE_DIR/$THREAD.last-result" "$STATE_DIR/$THREAD.last-fingerprint" \
    || die 7 "cannot clear previous result"
  atomic_write "$CANDIDATE" < "$PREPARED" || die 7 "cannot publish candidate"
  printf '%s\n' "$ROOT" | atomic_write "$STATE_DIR/$THREAD.worktree" || die 7 "cannot publish worktree"
  write_state PENDING NONE awaiting_verdict
  rm "$PREPARED" || die 7 "cannot finish claim publication"
  echo "PENDING head=$HEAD_SHA tree=$TREE_SHA fingerprint=$FP claim=$CLAIM_TOKEN attempt=$ATTEMPT/$CAP${PARENT:+ ${KIND}_of=$PARENT}"
}
can_renew() {
  [ "$STATUS" != PENDING ] && valid_decimal "$ATTEMPTS" 7 && [ "$ATTEMPTS" -ge "$LOOP_CAP" ] \
    && ! approval_covers "$(head_sha)"
}
assert_claim() {
  provided="$1"; expected="$(field "$CANDIDATE" claim_token)"
  case "$expected" in ''|*[!0-9a-f]*) invalid_claim ;; esac
  case "${#expected}" in 40|64) ;; *) invalid_claim ;; esac
  [ "$provided" = "$expected" ] \
    || die 10 "CLAIM_MISMATCH: required-review round belongs to another invocation"
}

if [ "$VERB" = check ]; then
  [ "$#" -eq 2 ] || usage
  assert_regular_or_missing "$APPROVED" "approval"
  HEAD_SHA="$(field "$APPROVED" head)"; TREE_SHA="$(field "$APPROVED" tree)"; FP="$(field "$APPROVED" fingerprint)"
  BASE_SHA="$(field "$APPROVED" base_sha)"; SPEC_PATH="$(field "$APPROVED" spec_path)"
  [ "$(field "$APPROVED" verdict)" = APPROVE ] && [ -n "$HEAD_SHA" ] && [ -n "$TREE_SHA" ] \
    && [ -n "$FP" ] && [ -n "$BASE_SHA" ] && [ -n "$SPEC_PATH" ] || die 10 "NO_APPROVAL"
  [ "$(head_sha)" = "$HEAD_SHA" ] && [ "$(tree_sha)" = "$TREE_SHA" ] \
    || die 11 "APPROVAL_KEPT: commit $HEAD_SHA stays approved; HEAD is another candidate and needs its own round"
  assert_clean_candidate 11 "APPROVAL_KEPT: commit $HEAD_SHA stays approved, but the worktree has other changes; set them aside, then run check"
  echo "CODEX_CC_REQUIRED_REVIEW APPROVE thread=$THREAD head=$HEAD_SHA tree=$TREE_SHA fingerprint=$FP base_sha=$BASE_SHA spec_path=$SPEC_PATH"
  exit 0
fi
assert_state_files_safe
if [ "$VERB" = mode ]; then
  [ "$#" -eq 2 ] || usage
  if is_required; then echo required; else echo advisory; fi
  exit 0
fi
if [ ! -d "$STATE_DIR" ]; then
  case "$VERB" in
    header) die 10 "NO_PENDING_REVIEW" ;;
    preflight) [ "$#" -eq 5 ] || usage; exit 0 ;;
  esac
fi
[ "$VERB" = header ] || acquire_review_lock
incomplete_claim() {
  local kind
  kind="$(field "$PREPARED" kind)"
  [ -n "$kind" ] || die 10 "CLAIM_INCOMPLETE: an interrupted begin left no claim; run begin again"
  die 10 "CLAIM_INCOMPLETE: retry begin --$kind on commit $(field "$PREPARED" head) with the original base and spec"
}
if [ -f "$PREPARED" ]; then
  case "$VERB" in begin|reset) ;; *) incomplete_claim ;; esac
fi

case "$VERB" in
  begin|record|abort) read_set ;;
esac
case "$VERB" in
  header|preflight)
    if [ "$VERB" = header ]; then
      [ "$#" -eq 2 ] || usage
    else
      [ "$#" -eq 5 ] || usage
      is_required || exit 0
      [ "$3" = review ] \
        || die 10 "REQUIRED_THREAD_RESERVED: this thread holds a required review; use another thread name for an advisory call"
    fi
    [ "$(field "$REVIEW_STATE" status)" = PENDING ] && [ -f "$CANDIDATE" ] \
      || die 10 "REQUIRED_THREAD_RESERVED: no round is claimed; use another thread name for an advisory call, or begin a required round"
    [ "$VERB" = header ] || [ ! -f "$STATE_DIR/$THREAD.last-result" ] \
      || die 10 "ROUND_COMPLETED: record the finished result first"
    # abort returns the attempt before publishing ABORTED. Only a retry of
    # abort can finish that transition; the claim cannot pay for a dispatch.
    [ "$(field "$CANDIDATE" attempt)" = "$(field "$LOOP_STATE" attempts)" ] || [ -f "$STATE_DIR/$THREAD.last-result" ] \
      || die 10 "INVALID_CLAIM_STATE: attempt already returned; finish the interrupted abort"
    base="$(field "$CANDIDATE" base_sha)"; head="$(field "$CANDIDATE" head)"; spec="$(field "$CANDIDATE" spec_path)"
    [ -n "$base" ] && [ -n "$head" ] && [ -n "$spec" ] || invalid_claim
    if [ "$VERB" = header ]; then
      scope_header "$base" "$head" "$spec" || invalid_claim
      exit 0
    fi
    [ "$4" = "$base" ] && [ "$(head_sha)" = "$head" ] && [ "$5" = "$(field "$CANDIDATE" fingerprint)" ] \
      || die 11 "STALE: the checkout does not match the claim; restore it, or abort the claim and begin again"
    prompt_scope_exact - "$base" "$head" "$spec"
    case "$?" in
      0) ;;
      1) die 14 "PROMPT_SCOPE_MISMATCH: start with review-state.sh header $THREAD, or use another thread name for an advisory call" ;;
      *) die 7 "Cannot read the required prompt; restore the runtime and retry" ;;
    esac
    ;;

  begin)
    assert_no_live_dispatch
    shift 2; BASE_REF=""; SPEC_PATH=""; CAP=""
    KIND=normal; PARENT=""
    BASE_SEEN=false; SPEC_SEEN=false; CAP_SEEN=false
    while [ "$#" -gt 0 ]; do
      case "$1" in
        --closing|--integration)
          [ "$KIND" = normal ] || usage
          KIND="${1#--}"; shift ;;
        --base)
          [ "$#" -ge 2 ] || usage
          ! $BASE_SEEN || die 2 "duplicate --base"
          BASE_SEEN=true; BASE_REF="$2"; shift 2
          ;;
        --spec)
          [ "$#" -ge 2 ] || usage
          ! $SPEC_SEEN || die 2 "duplicate --spec"
          SPEC_SEEN=true; SPEC_PATH="$2"; shift 2
          ;;
        --cap)
          [ "$#" -ge 2 ] || usage
          ! $CAP_SEEN || die 2 "duplicate --cap"
          CAP_SEEN=true; CAP="$2"; shift 2
          ;;
        *) usage ;;
      esac
    done
    [ -n "$BASE_REF" ] && [ -n "$SPEC_PATH" ] || usage
    if ! $CAP_SEEN; then
      CAP="$(field "$PREPARED" cap)"; [ -n "$CAP" ] || CAP="$(field "$LOOP_STATE" cap)"
      CAP="${CAP:-7}"
    fi
    case "$CAP" in [1-7]) ;; *) die 2 "required review cap must be 1..7" ;; esac
    case "$SPEC_PATH" in
      /*|..|../*|*/..|*/../*|*[[:cntrl:]]*) die 2 "spec must be a stable, single-line repo-relative path" ;;
    esac
    [ ! -L "$SPEC_PATH" ] || die 13 "required review spec must not be a symlink"
    [ -f "$SPEC_PATH" ] || die 2 "spec file not found: $SPEC_PATH"
    SPEC_PATH="$(tracked_spec "$SPEC_PATH")"
    [ -n "$SPEC_PATH" ] || die 13 "required review spec must be tracked"
    BASE_SHA="$(git rev-parse --verify --end-of-options "$BASE_REF^{commit}" 2>/dev/null)" \
      || die 2 "cannot resolve review base: $BASE_REF"
    HEAD_SHA="$(head_sha)" || die 13 "required review needs an existing HEAD"
    git merge-base --is-ancestor "$BASE_SHA" "$HEAD_SHA" 2>/dev/null \
      || die 2 "review base is not an ancestor of candidate"
    [ "$BASE_SHA" != "$HEAD_SHA" ] || die 2 "review base equals the candidate HEAD: there is nothing to review"
    assert_clean_candidate 13 "required review needs a clean candidate commit"
    TREE_SHA="$(tree_sha)" || die 13 "cannot resolve candidate tree"
    FP="$(fingerprint)" && [ -n "$FP" ] || die 7 "fingerprint_unavailable: restore the runtime and retry"
    # Review state without its loop cannot start a fresh lifecycle.
    [ -f "$LOOP_STATE" ] || { [ ! -f "$CANDIDATE" ] && [ ! -f "$REVIEW_STATE" ] && [ ! -f "$APPROVED" ]; } \
      || invalid_claim
    STATUS="$(field "$REVIEW_STATE" status)"
    [ "$STATUS" != PENDING ] || [ -f "$PREPARED" ] \
      || die 10 "PENDING: finish or abort the claimed review round before begin; its token is the claim_token line of $CANDIDATE"
    if [ -f "$LOOP_STATE" ]; then
      read_contract
      [ "$LOOP_BASE" = "$BASE_SHA" ] \
        && [ "$(tracked_spec "$LOOP_SPEC")" = "$SPEC_PATH" ] \
        || die 10 "REVIEW_CONTRACT_CHANGED: restore the pinned base and spec; if the user agreed to change them, reset the thread with claude-thread.sh new $THREAD"
      [ "$LOOP_CAP" = "$CAP" ] \
        || die 10 "REVIEW_CONTRACT_CHANGED: the cap of this thread is $LOOP_CAP; run begin without --cap"
    else
      [ ! -s "$STATE_DIR/$THREAD.id" ] \
        || { [ "$(cat "$STATE_DIR/$THREAD.mode" 2>/dev/null)" = review ] \
          && [ "$(cat "$STATE_DIR/$THREAD.base" 2>/dev/null)" = "$BASE_SHA" ]; } \
        || die 10 "ADVISORY_THREAD: this thread holds another conversation; use a new name for the required review"
      ATTEMPTS=0
    fi
    if [ -f "$PREPARED" ]; then
      # An interrupted begin never showed its token to anyone: a new claim takes its attempt number.
      ATTEMPTS="$(field "$PREPARED" attempt)"
      valid_decimal "$ATTEMPTS" 7 && [ "$ATTEMPTS" -gt 0 ] || invalid_claim
      if [ -z "$(field "$PREPARED" kind)" ]; then
        ATTEMPTS=$((ATTEMPTS - 1))
      else
        [ "$KIND" = "$(field "$PREPARED" kind)" ] && [ "$HEAD_SHA" = "$(field "$PREPARED" head)" ] \
          || incomplete_claim
      fi
    fi
    valid_decimal "$ATTEMPTS" 7 || die 7 "invalid required review attempt state"
    if [ "$KIND" = integration ]; then
      PARENT="$(field "$APPROVED" head)"
      # Only a technical interruption or the first missing location permits
      # a retry on the same merge. Never reuse a rejected merge as approval.
      case "$STATUS" in
        APPROVED) ;;
        ABORTED|NO_FINDINGS|PENDING)
          [ "$(field "$CANDIDATE" kind)" = integration ] && [ "$(field "$CANDIDATE" head)" = "$HEAD_SHA" ] \
            || die 10 "INTEGRATION_REFUSED: no integration to retry on this commit"
          PARENT="$(field "$CANDIDATE" from_head)" ;;
        *) die 10 "INTEGRATION_REFUSED: an approved first parent is required" ;;
      esac
      [ -n "$PARENT" ] || die 10 "INTEGRATION_REFUSED: no approved first parent"
      "$PYTHON_BIN" "$SELF_DIR/check-integration.py" "$PARENT" "$HEAD_SHA" ||
        die 10 "INTEGRATION_REFUSED: review the candidate in a normal round"
      ATTEMPT="$ATTEMPTS"
    elif [ "$KIND" = closing ]; then
      [ "$ATTEMPTS" -eq "$CAP" ] || die 10 "CLOSING_REFUSED: normal rounds remain"
      [ -z "$CLOSED" ] || die 10 "CLOSING_REFUSED: the closing round was already used"
      [ -n "$REVIEWED" ] || die 10 "CLOSING_REFUSED: no prior verdict in this set"
      [ "$REVIEWED" != "$HEAD_SHA" ] && git merge-base --is-ancestor "$REVIEWED" "$HEAD_SHA" \
        || die 10 "CLOSING_REFUSED: commit fixes on top of $REVIEWED first"
      PARENT="$REVIEWED"
      ATTEMPT="$ATTEMPTS"
    elif [ "$ATTEMPTS" -ge "$CAP" ]; then
      ! approval_covers "$HEAD_SHA" \
        || die 10 "CAP_REACHED: all $CAP attempt(s) are used and the recorded approval covers this commit; run check"
      # A cap probe must preserve eligibility for a merge or a retry.
      case "$STATUS" in
        APPROVED|NO_FINDINGS|ABORTED|CAP_REACHED) ;;
        *) write_state CAP_REACHED NONE cap ;;
      esac
      die 10 "CAP_REACHED: no normal rounds remain. See Next round in required-review.md"
    else
      ATTEMPT=$((ATTEMPTS + 1))
    fi
    CLAIMED_AT="$(date +%s 2>/dev/null)"
    case "$CLAIMED_AT" in ''|*[!0-9]*) die 7 "cannot timestamp required-review claim" ;; esac
    CLAIM_TOKEN="$(printf '%s\n' "$ROOT" "$THREAD" "$HEAD_SHA" "$FP" "$ATTEMPT" "$$" "$CLAIMED_AT" \
      | git hash-object --stdin 2>/dev/null)"
    [ -n "$CLAIM_TOKEN" ] || die 7 "cannot create required-review claim token"
    {
      printf 'version=1\nhead=%s\ntree=%s\nfingerprint=%s\nbase_sha=%s\nspec_path=%s\ncap=%s\nattempt=%s\nclaim_token=%s\ntimestamp=%s\n' \
        "$HEAD_SHA" "$TREE_SHA" "$FP" "$BASE_SHA" "$SPEC_PATH" "$CAP" "$ATTEMPT" "$CLAIM_TOKEN" \
        "$(timestamp)"
      if [ "$KIND" != normal ]; then
        printf 'kind=%s\nfrom_head=%s\n' "$KIND" "$PARENT"
      fi
    } | atomic_write "$PREPARED" \
      || die 7 "cannot prepare claim"
    # Checked after the journal exists: of two first claims in parallel, each then sees the other.
    [ -f "$LOOP_STATE" ] || refuse_second_contract
    publish_claim
    ;;

  record)
    [ "$#" -eq 4 ] && [ "$3" = foreground ] || usage
    assert_no_live_dispatch
    [ -f "$CANDIDATE" ] || die 10 "NO_REQUIRED_CANDIDATE"
    [ "$(field "$REVIEW_STATE" status)" = PENDING ] \
      || die 10 "NO_PENDING_REVIEW: begin a required-review round first"
    assert_claim "$4"
    PROMPT="$STATE_DIR/$THREAD.last-prompt"; RESULT="$STATE_DIR/$THREAD.last-result"
    DISPATCH_FP="$(cat "$STATE_DIR/$THREAD.last-fingerprint" 2>/dev/null || true)"
    C_HEAD="$(field "$CANDIDATE" head)"; C_FP="$(field "$CANDIDATE" fingerprint)"
    C_BASE="$(field "$CANDIDATE" base_sha)"; C_SPEC="$(field "$CANDIDATE" spec_path)"
    C_CAP="$(field "$CANDIDATE" cap)"; ATTEMPT="$(field "$CANDIDATE" attempt)"
    # A runtime failure keeps the claim PENDING so the finished result can still be recorded.
    [ -f "$RESULT" ] || die 11 "NO_REPLY: no dispatch completed for this claim; retry the dispatch or abort the claim"
    VERDICT="$(result_verdict)"; verdict_rc=$?
    case "$verdict_rc:$VERDICT" in
      0:APPROVE|0:REQUEST_CHANGES|10:) ;;
      *) die 7 "Cannot read the saved verdict; restore the runtime and retry record on this claim" ;;
    esac
    # The loop owns the budget. A damaged claim must never overwrite it.
    read_contract
    STALE_REASON=""
    if [ "$C_CAP" != "$LOOP_CAP" ]; then STALE_REASON=malformed_cap
    elif [ "$C_BASE" != "$LOOP_BASE" ] || [ "$C_SPEC" != "$LOOP_SPEC" ]; then STALE_REASON=malformed_candidate_scope
    elif [ "$ATTEMPT" != "$ATTEMPTS" ] && [ "$REFUND" != "$4" ]; then STALE_REASON=malformed_attempt
    elif [ ! -f "$PROMPT" ] || [ "$DISPATCH_FP" != "$C_FP" ]; then
      STALE_REASON=verdict_not_attributable_to_this_candidate
    elif [ "$(cat "$STATE_DIR/$THREAD.last-base" 2>/dev/null)" != "$C_BASE" ]; then
      STALE_REASON=dispatch_base_mismatch
    else
      prompt_scope_exact "$PROMPT" "$C_BASE" "$C_HEAD" "$C_SPEC"
      case "$?" in
        0) ;;
        1) STALE_REASON=prompt_scope_mismatch ;;
        *) die 7 "Cannot read the saved prompt; retry record on this claim" ;;
      esac
    fi
    KIND="$(field "$CANDIDATE" kind)"
    if [ "$KIND" = closing ]; then
      CLOSED=true
    fi
    if [ -n "$STALE_REASON" ]; then
      [ "$KIND" != closing ] || write_loop_state "$LOOP_BASE" "$LOOP_SPEC" "$LOOP_CAP" "$ATTEMPTS"
      write_state STALE "${VERDICT:-NONE}" "$STALE_REASON"
      die 11 "STALE ($STALE_REASON): the result does not belong to this claim"
    fi
    # A replay after the refund was saved must not recalculate eligibility.
    if [ "$VERDICT" = REQUEST_CHANGES ] && [ "$KIND" != closing ]; then
      if [ "$REFUND" = "$4" ] || [ "$MERGE_RETRY" = "$C_HEAD:$4" ]; then
        no_findings
      fi
      if { [ "$KIND" = integration ] && [ "${MERGE_RETRY%:*}" != "$C_HEAD" ]; } ||
         { [ -z "$KIND" ] && [ -z "$REFUND" ]; }; then
        "$PYTHON_BIN" "$SELF_DIR/finding-location.py" "$RESULT" "$C_BASE" "$C_HEAD"
        case $? in
          0) ;;
          10)
            if [ "$KIND" = integration ]; then
              MERGE_RETRY="$C_HEAD:$4"
            else
              REFUND="$4"
              ATTEMPTS=$((ATTEMPTS - 1))
            fi
            write_loop_state "$LOOP_BASE" "$LOOP_SPEC" "$LOOP_CAP" "$ATTEMPTS"
            no_findings ;;
          *) die 7 "cannot check finding locations; retry record" ;;
        esac
      fi
    fi
    if [ -n "$VERDICT" ] || [ "$KIND" = closing ]; then
      [ -z "$VERDICT" ] || REVIEWED="$C_HEAD"
      write_loop_state "$LOOP_BASE" "$LOOP_SPEC" "$LOOP_CAP" "$ATTEMPTS"
    fi
    case "$VERDICT" in
      APPROVE)
        write_state APPROVED APPROVE exact_candidate_approved "$APPROVED"
        write_state APPROVED APPROVE exact_candidate_approved
        bash "$SELF_DIR/review-state.sh" check "$THREAD"
        ;;
      REQUEST_CHANGES)
        if [ "$ATTEMPT" -ge "$C_CAP" ]; then
          write_state CAP_REACHED REQUEST_CHANGES cap
          die 10 "CAP_REACHED: blocking findings remain after $C_CAP attempt(s)"
        fi
        write_state REQUEST_CHANGES REQUEST_CHANGES blocking_findings_open
        die 10 "REQUEST_CHANGES: commit valid fixes as a new candidate, or keep the same candidate for refuted or waived findings; then begin and review again"
        ;;
      *)
        if [ "$ATTEMPT" -ge "$C_CAP" ]; then
          write_state CAP_REACHED NONE cap
          die 10 "CAP_REACHED: no verdict in the last of $C_CAP attempt(s)"
        fi
        write_state NO_DECISION NONE no_approve_verdict
        die 10 "NO_DECISION: required review did not return APPROVE"
        ;;
    esac
    ;;

  abort)
    [ "$#" -eq 4 ] || usage
    assert_no_live_dispatch
    case "$3" in dispatch-failure|timeout|tool-failure) ;; *) usage ;; esac
    [ -f "$CANDIDATE" ] || die 10 "NO_REQUIRED_CANDIDATE"
    [ "$(field "$REVIEW_STATE" status)" = PENDING ] || die 10 "NO_PENDING_REVIEW"
    assert_claim "$4"
    [ ! -e "$STATE_DIR/$THREAD.last-result" ] \
      || die 10 "ROUND_COMPLETED: record the finished result instead of aborting its claim"
    ATTEMPT="$(field "$CANDIDATE" attempt)"; ATTEMPTS="$(field "$LOOP_STATE" attempts)"
    valid_decimal "$ATTEMPT" 7 && valid_decimal "$ATTEMPTS" 7 && [ "$ATTEMPT" -gt 0 ] || invalid_claim
    if [ -n "$(field "$CANDIDATE" kind)" ]; then
      write_state ABORTED NONE "$3"
      die 10 "ABORTED: uncounted review released after $3"
    fi
    # One less than the claim's attempt means an abort was interrupted after returning the round.
    [ "$ATTEMPTS" -eq "$ATTEMPT" ] || [ "$ATTEMPTS" -eq $((ATTEMPT - 1)) ] || invalid_claim
    write_loop_state "$(field "$LOOP_STATE" base_sha)" "$(field "$LOOP_STATE" spec_path)" \
      "$(field "$LOOP_STATE" cap)" "$((ATTEMPT - 1))"
    write_state ABORTED NONE "$3"
    die 10 "ABORTED: required-review round released after $3"
    ;;

  renew)
    # The user authorized more rounds: base, spec and the Claude session stay. A number above the cap raises it.
    shift 2; BY=""; ROUNDS=""
    while [ "$#" -gt 0 ]; do
      [ "$#" -ge 2 ] && [ -n "$2" ] || usage
      case "$1" in
        --by) [ -z "$BY" ] || die 2 "duplicate --by"; BY="$2" ;;
        --rounds) [ -z "$ROUNDS" ] || die 2 "duplicate --rounds"; ROUNDS="$2" ;;
        *) usage ;;
      esac
      shift 2
    done
    [ -n "$BY" ] || usage
    case "$BY" in *[[:cntrl:]]*) die 2 "--by needs a single-line name" ;; esac
    case "$ROUNDS" in ''|[1-7]) ;; *) die 2 "--rounds must be 1..7" ;; esac
    assert_no_live_dispatch
    [ -f "$LOOP_STATE" ] || die 10 "INVALID_CLAIM_STATE: no review loop to renew"
    STATUS="$(field "$REVIEW_STATE" status)"
    read_contract
    can_renew \
      || die 10 "RENEW_REFUSED: renew needs a used-up cap and no approval of this candidate; the thread is ${STATUS:-without a status}"
    ROUNDS="${ROUNDS:-$LOOP_CAP}"
    [ "$ROUNDS" -le "$LOOP_CAP" ] || LOOP_CAP="$ROUNDS"
    ATTEMPTS=$((LOOP_CAP - ROUNDS))
    write_loop_state "$LOOP_BASE" "$LOOP_SPEC" "$LOOP_CAP" "$ATTEMPTS" "$BY"
    write_state RENEWED NONE renewed
    echo "RENEWED thread=$THREAD attempts=$ATTEMPTS/$LOOP_CAP authorized_by=$BY"
    ;;
  reset)
    [ "$#" -eq 2 ] || usage
    assert_no_live_dispatch "${CODEX_CC_TRIAGE_REVIEW_RESET_LEASE_PID:-}"
    rm -f "$PREPARED" "$CANDIDATE" "$REVIEW_STATE" "$LOOP_STATE" "$APPROVED" \
      || die 7 "cannot reset required-review state"
    echo "RESET required-review state for $THREAD"
    ;;
  *) usage ;;
esac
