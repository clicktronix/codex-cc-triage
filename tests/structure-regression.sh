#!/usr/bin/env bash
set -u

ROOT="$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)"
TMP="$(mktemp -d)" || exit 1
MUTANT="$TMP/repo"

cleanup() {
  rm -rf "$TMP"
}
trap cleanup EXIT

mkdir -p "$MUTANT"
cp -R \
  "$ROOT/.agents" \
  "$ROOT/plugins" \
  "$MUTANT/" || exit 1

agent_file="$MUTANT/plugins/codex-cc-triage/skills/claude-plan/agents/openai.yaml"
sed 's/allow_implicit_invocation: true/allow_implicit_invocation: false/' \
  "$agent_file" > "$agent_file.tmp" || exit 1
mv "$agent_file.tmp" "$agent_file" || exit 1

if CODEX_CC_TRIAGE_REPO_ROOT="$MUTANT" \
  python3 "$ROOT/tests/validate_structure.py" >/dev/null 2>&1; then
  echo "FAIL hidden plan skill survived structure validation" >&2
  exit 1
fi

echo "PASS hidden plan skill is rejected"

cp "$ROOT/plugins/codex-cc-triage/skills/claude-plan/agents/openai.yaml" "$agent_file" || exit 1

maintenance="$MUTANT/plugins/codex-cc-triage/skills/claude-thread-new/agents/openai.yaml"
sed 's/allow_implicit_invocation: true/allow_implicit_invocation: false/' \
  "$maintenance" > "$maintenance.tmp" || exit 1
mv "$maintenance.tmp" "$maintenance" || exit 1
if CODEX_CC_TRIAGE_REPO_ROOT="$MUTANT" \
  python3 "$ROOT/tests/validate_structure.py" >/dev/null 2>&1; then
  echo "FAIL disabled autonomous maintenance survived structure validation" >&2
  exit 1
fi
echo "PASS disabled autonomous maintenance mutation is rejected"
cp "$ROOT/plugins/codex-cc-triage/skills/claude-thread-new/agents/openai.yaml" "$maintenance" || exit 1

thread="$MUTANT/plugins/codex-cc-triage/skills/claude-thread/agents/openai.yaml"
sed 's/allow_implicit_invocation: false/allow_implicit_invocation: true/' "$thread" > "$thread.tmp" || exit 1
mv "$thread.tmp" "$thread" || exit 1
if CODEX_CC_TRIAGE_REPO_ROOT="$MUTANT" python3 "$ROOT/tests/validate_structure.py" >/dev/null 2>&1; then
  echo "FAIL implicit thread dispatch was allowed" >&2
  exit 1
fi
cp "$ROOT/plugins/codex-cc-triage/skills/claude-thread/agents/openai.yaml" "$thread" || exit 1

# This plugin knows no other plugin; only the archive keeps historical mentions.
foreign=(-rnE --exclude-dir=.git --exclude-dir=ARCHIVE --exclude-dir=__pycache__ --exclude=structure-regression.sh
  'cc-tuner|codex-tuner|cc-codex-triage|CC_TUNER|CODEX_TUNER|CC_CODEX_|heavy\.sh|merge\.sh|codex-thread')
grep "${foreign[@]}" "$ROOT"
[ "$?" -eq 1 ] || { echo "FAIL another plugin is named outside docs/ARCHIVE" >&2; exit 1; }
printf 'Pair with cc-tuner.\n' >> "$MUTANT/plugins/codex-cc-triage/skills/references/ownership.md"
grep -q "${foreign[@]}" "$MUTANT" || { echo "FAIL a planted plugin name was not detected" >&2; exit 1; }
echo "PASS no other plugin is named outside docs/ARCHIVE"
