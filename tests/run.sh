#!/usr/bin/env bash
set -euo pipefail

ROOT="$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)"

# The suites must not see the caller's own plugin settings.
unset ${!CODEX_CC_TRIAGE_@} ${!FAKE_CLAUDE_@}

for script in \
  "$ROOT/plugins/codex-cc-triage/scripts/lock-lib.sh" \
  "$ROOT/plugins/codex-cc-triage/scripts/claude-thread.sh" \
  "$ROOT/plugins/codex-cc-triage/scripts/review-state.sh" \
  "$ROOT/plugins/codex-cc-triage/scripts/state-dir.sh" \
  "$ROOT/tests/driver-regression.sh" \
  "$ROOT/tests/lock-lib-regression.sh" \
  "$ROOT/tests/review-contract-regression.sh" \
  "$ROOT/tests/structure-regression.sh" \
  "$ROOT/tests/timeout-runner-regression.sh" \
  "$ROOT/tests/fixtures/fake-claude.sh"; do
  bash -n "$script"
done

python3 -m py_compile \
  "$ROOT/plugins/codex-cc-triage/scripts/check-integration.py" \
  "$ROOT/plugins/codex-cc-triage/scripts/finding-location.py" \
  "$ROOT/plugins/codex-cc-triage/scripts/repo_snapshot.py" \
  "$ROOT/plugins/codex-cc-triage/scripts/parse_claude_json.py" \
  "$ROOT/plugins/codex-cc-triage/scripts/run_with_timeout.py" \
  "$ROOT/tests/validate_structure.py" \
  "$ROOT/tests/test_timeout_runner.py" \
  "$ROOT/tests/test_lock_races.py"

bash "$ROOT/tests/driver-regression.sh"
bash "$ROOT/tests/lock-lib-regression.sh"
bash "$ROOT/tests/review-contract-regression.sh"
python3 "$ROOT/tests/product-integrity.py"
python3 "$ROOT/tests/test_advisory_routing.py"
python3 "$ROOT/tests/test_lock_races.py"
python3 "$ROOT/tests/validate_structure.py"
bash "$ROOT/tests/structure-regression.sh"
bash "$ROOT/tests/timeout-runner-regression.sh"
python3 "$ROOT/tests/test_timeout_runner.py"
python3 -m json.tool "$ROOT/.agents/plugins/marketplace.json" >/dev/null
python3 -m json.tool "$ROOT/plugins/codex-cc-triage/.codex-plugin/plugin.json" >/dev/null

if grep -REn '\[TODO:' "$ROOT/plugins"; then
  echo "FAIL TODO placeholder found" >&2
  exit 1
else
  [[ $? == 1 ]] || exit 1
fi

echo "PASS all"
