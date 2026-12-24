#!/usr/bin/env bash
# Resolve persistent plugin state to the repository's common Git directory.
#
# Unlike a worktree-local .claude directory, the common Git directory survives
# removal of a disposable worktree and is shared by every worktree of the same
# repository. CODEX_CC_TRIAGE_STATE_DIR is an explicit test/compatibility override.
#
# usage: state-dir.sh [--read-only]
set -u
umask 077

SELF_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
# shellcheck source=lock-lib.sh
. "$SELF_DIR/lock-lib.sh"

READ_ONLY=false
case "${1:-}" in
  "") ;;
  --read-only) READ_ONLY=true ;;
  *) echo "usage: state-dir.sh [--read-only]" >&2; exit 1 ;;
esac

ROOT="$(cd "${CODEX_CC_TRIAGE_PROJECT_DIR:-$PWD}" 2>/dev/null && pwd -P)" || { echo "cannot enter project directory" >&2; exit 7; }
GIT_ROOT="$(git -C "$ROOT" rev-parse --show-toplevel 2>/dev/null)" || GIT_ROOT=""
[ -z "$GIT_ROOT" ] || ROOT="$GIT_ROOT"
cd "$ROOT" || exit 7

die() { local code="$1"; shift; echo "codex-cc-triage: $*" >&2; exit "$code"; }

if [ -n "${CODEX_CC_TRIAGE_STATE_DIR:-}" ]; then
  case "$CODEX_CC_TRIAGE_STATE_DIR" in
    /*) STATE_DIR="$CODEX_CC_TRIAGE_STATE_DIR" ;;
    *)  STATE_DIR="$ROOT/$CODEX_CC_TRIAGE_STATE_DIR" ;;
  esac
  STATE_PARENT="$(dirname -- "$STATE_DIR")"
  [ ! -L "$STATE_PARENT" ] || die 7 "refusing symlinked state parent: $STATE_PARENT"
  assert_directory_or_missing "$STATE_DIR" "state directory"
  if ! $READ_ONLY; then
    mkdir -p "$STATE_DIR" || exit 7
    IGNORE_FILE="$STATE_DIR/.gitignore"
    assert_regular_or_missing "$IGNORE_FILE" "state ignore file"
    if ! grep -qxF '*' "$IGNORE_FILE" 2>/dev/null; then
      IGNORE_TMP="$(mktemp "$IGNORE_FILE.tmp.XXXXXX")" || exit 7
      printf '*\n' > "$IGNORE_TMP" && mv -f "$IGNORE_TMP" "$IGNORE_FILE" \
        || { rm -f "$IGNORE_TMP" 2>/dev/null; exit 7; }
    fi
  fi
  printf '%s\n' "$STATE_DIR"
  exit 0
fi

if [ -z "$GIT_ROOT" ]; then
  state_home="${XDG_STATE_HOME:-$HOME/.local/state}"
  case "$state_home" in /*) ;; *) echo "XDG_STATE_HOME must be absolute" >&2; exit 7 ;; esac
  context_key="$(printf '%s' "$ROOT" | git hash-object --stdin)" || exit 7
  parent="$state_home/codex-cc-triage"
  contexts="$parent/contexts"
  STATE_DIR="$contexts/$context_key"
  for path in "$parent" "$contexts" "$STATE_DIR"; do
    assert_directory_or_missing "$path" "standalone state directory"
  done
  $READ_ONLY || mkdir -p "$STATE_DIR" || exit 7
  printf '%s\n' "$STATE_DIR"
  exit 0
fi

COMMON_RAW="$(git rev-parse --git-common-dir 2>/dev/null)" || exit 7
case "$COMMON_RAW" in
  /*) COMMON_DIR="$COMMON_RAW" ;;
  *)  COMMON_DIR="$ROOT/$COMMON_RAW" ;;
esac
if ! COMMON_DIR="$(cd "$COMMON_DIR" 2>/dev/null && pwd -P)" || [ -z "$COMMON_DIR" ]; then
  echo "cannot resolve the common Git directory" >&2
  exit 7
fi
STATE_DIR="$COMMON_DIR/codex-cc-triage/threads"
assert_directory_or_missing "$COMMON_DIR/codex-cc-triage" "state parent"
assert_directory_or_missing "$STATE_DIR" "state directory"
$READ_ONLY || mkdir -p "$STATE_DIR" || exit 7
printf '%s\n' "$STATE_DIR"
