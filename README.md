# codex-cc-triage

Ask Claude Code for advice, reviews or a specific edit from Codex. Only `claude-thread` requires explicit invocation. The [ownership rules](plugins/codex-cc-triage/skills/references/ownership.md) govern when Codex may start an opinion.

**Breaking changes in 0.11.0.** Use `claude-ask` in place of `claude-second-opinion`.
`claude-thread` now sends a message. For example, `claude-thread status billing` could make a paid
call on a thread named `status`. Use `claude-status billing` to inspect it, `claude-thread-list`
to list conversations and `claude-thread-new billing` to archive the old session.

## Install

Use Git, Python 3.8+ and an authenticated Claude Code CLI. The Claude process needs outbound access to its configured provider.

```bash
codex plugin marketplace add clicktronix/codex-cc-triage --ref main
codex plugin add codex-cc-triage@codex-cc-triage
```

Start a fresh Codex session for skill discovery. You can also invoke any skill explicitly.

| Skill | Use |
| --- | --- |
| `claude-ask` | Ask a focused technical question. |
| `claude-plan` | Stress-test a design or implementation plan. |
| `claude-review` | Review a branch, check pasted findings, or run a required review. |
| `claude-research` | Assess evidence from primary sources gathered by Codex. |
| `claude-debate` | Compare rival positions and surface the disagreement that matters. |
| `claude-reply` | Continue the named, known or sole eligible thread. |
| `claude-thread` | Start or resume a named conversation. Add `--write` to delegate one edit. |
| `claude-thread-list` | List threads and activity without starting Claude. |
| `claude-status` | Inspect sessions, review state and archives. |
| `claude-thread-new` | Archive an idle thread before starting over. |

```text
$codex-cc-triage:claude-review --required --base <sha> --spec "docs/План работ.md" --thread billing-review
$codex-cc-triage:claude-reply re-evaluate the transaction after the fix
$codex-cc-triage:claude-thread billing Why did the totals change?
$codex-cc-triage:claude-thread --write billing Fix the rounding example in docs/billing.md
$codex-cc-triage:claude-thread-list
$codex-cc-triage:claude-status billing
```

A persistent advisory call resumes the same Claude session. Use `--once` for one persistent plan or review pass. Ask, plan, review and thread accept `--oneshot` for one advisory answer without a saved thread. Required review and branch snapshots need Git. Standalone advisory conversations use a separate context for each directory.

## Required review and evidence

A required review ties Claude's verdict to one clean commit, a pinned base and spec, and a limited number of ordinary rounds. Only a recorded approval of the exact commit produces `CODEX_CC_REQUIRED_REVIEW APPROVE`. A timeout, a response stopped by the dollar cap or an unresolved finding leaves delivery pending. See [the exact protocol](plugins/codex-cc-triage/skills/claude-review/references/required-review.md) and [recovery](plugins/codex-cc-triage/skills/claude-thread-new/SKILL.md#recovery).

## Claude's access and state

All calls use `--safe-mode` and `--strict-mcp-config`. By default Claude gets Read, Glob and Grep with `--permission-mode dontAsk`. Only `claude-thread --write` adds Edit and Write for that message in the current project. It requires CLI support for `--restricted` and `--permission-prompts none`. No shell is enabled. Inspect the diff even after failure. Later messages and `claude-reply` are read-only.

A review request includes committed, staged, unstaged and untracked changes. An oversized context fails before the model call. When the worktree changes during the call, an advisory answer comes with a warning and a required round is refused.

Thread state, including prompts and answers, lives under `<git-common-dir>/codex-cc-triage/threads/`, so named sessions survive worktree removal. The review context is written to the self-ignored `.agent-state/codex-cc-triage/`. A reset archives the thread; inspect archives before deleting them.

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `CODEX_CC_TRIAGE_CLAUDE_BIN` | `claude` | Claude Code executable |
| `CODEX_CC_TRIAGE_PYTHON_BIN` | `python3` | Python interpreter |
| `CODEX_CC_TRIAGE_MODEL` | `sonnet` | Claude model or alias |
| `CODEX_CC_TRIAGE_TOPIC` | Unset | One-line label for a new thread, up to 120 characters |
| `CODEX_CC_TRIAGE_EFFORT` | Provider default | Effort, capability-checked when supplied |
| `CODEX_CC_TRIAGE_MAX_BUDGET_USD` | Unset (no ceiling) | Dollar ceiling for one Claude process, passed only when set |
| `CODEX_CC_TRIAGE_TIMEOUT_SECONDS` | 900 | Per-process wall-clock timeout |
| `CODEX_CC_TRIAGE_TARGET_REF` | Detected | Default review base |
| `CODEX_CC_TRIAGE_CONTEXT_LIMIT` | 5242880 | Complete review context limit, bytes |
| `CODEX_CC_TRIAGE_FILE_LIMIT` | 1048576 | Inline limit per untracked text file, bytes |
| `CODEX_CC_TRIAGE_REFRESH_CAPABILITIES` | 0 | Set to 1 after changing a Claude wrapper to refresh the help cache |

Run `bash tests/run.sh` for the offline regression suite.

## Contract for callers

**Breaking changes in 0.10.0.** Handle `NO_FINDINGS` before publishing a rejection. A missing reply now leaves the claim pending (`NO_REPLY`, exit 11). Pass the entire generated header, including the scope line for integration and closing rounds.

Another tool can drive a required review through `plugins/codex-cc-triage/scripts/review-state.sh` without this plugin knowing it. These verbs, their exit codes, the marker line and the variable `CODEX_CC_TRIAGE_PROJECT_DIR`, which names the checkout when it is not the current directory, are a public contract.

| Verb | Result |
| --- | --- |
| `begin <thread> --base <ref> --spec <path> [--cap 1..7] [--integration \| --closing]` | Claims a round: `PENDING head=<sha> tree=<sha> fingerprint=<sha256> claim=<token> attempt=<n>/<cap>`. Special rounds append `integration_of=<sha>` or `closing_of=<sha>` |
| `header <thread>` | Four scope lines plus the merge parents or fix range on special rounds |
| `record <thread> foreground <claim>` | Records the dispatched result; the marker on approval. Exit 11 names the reason. `APPROVAL_KEPT` preserves approval for a different checkout. `NO_REPLY` keeps the claim pending for retry or abort. `STALE` consumes a round because the reply cannot be attributed to it |
| `abort <thread> dispatch-failure\|timeout\|tool-failure <claim>` | Returns a round without a saved result; exits 10 with `ABORTED`. The reason is only recorded |
| `check <thread>` | The marker, while the approval covers the clean `HEAD`, on any branch. Needs no write access. A thread keeps only its latest approval, and it stays valid until Claude answers again for the same commit |
| `renew <thread> --by <who> [--rounds 1..7]` | Once the cap is used up and no approval covers `HEAD`, allows exactly `--rounds` more rounds on the same thread, the whole cap by default; a number above the cap raises the cap. Prints `RENEWED thread=<thread> attempts=<n>/<cap> authorized_by=<who>`, where `cap` minus `n` rounds remain |
| `mode <thread>` | `required` or `advisory` |

A target merge into the approved commit and one closing review of fixes after exhaustion can run outside the cap. The first rejection without a file and line returns an ordinary attempt once per set. See [rounds outside the cap](plugins/codex-cc-triage/skills/claude-review/references/required-review.md#rounds-outside-the-cap) for eligibility and retries.

The request goes to `scripts/claude-thread.sh dispatch review <thread> <base>` on stdin and must start with the `header` lines.

`review-state.sh` exit codes: 0 for `begin`, `header`, `mode`, `renew`, and `record` or `check` with the marker; 2 usage, including a base equal to the candidate; 7 state or runtime failure, with a pending claim kept for retry; 10 refused by the lifecycle (`PENDING`, `REQUEST_CHANGES`, `NO_FINDINGS`, `CLOSING_REFUSED`, `INTEGRATION_REFUSED`, `NO_DECISION`, `CAP_REACHED`, `CONTRACT_EXISTS`, `RENEW_REFUSED`, `NO_APPROVAL`, `INVALID_CLAIM_STATE` and similar, named on stderr); 11 `APPROVAL_KEPT`, `NO_REPLY` or `STALE`; 13 the candidate is not clean or the spec is untracked or a symlink; 14 the request does not start with the `header` lines.

`dispatch` also exits 3 Claude failed, timed out or reached the dollar cap; 4 unusable output; 5 the repository changed during the call; 6 the thread does not fit the request; 8 the repository changed while the context was built; 9 a missing prerequisite. After 3, 4 or 5 no verdict is saved: dispatch again on the claim or abort it. A required answer refused with 5 or 7 is still printed.

The approval marker is one line:

```text
CODEX_CC_REQUIRED_REVIEW APPROVE thread=<thread> head=<sha> tree=<sha> fingerprint=<sha256> base_sha=<sha> spec_path=<path>
```

The first seven fields are separated by single spaces. `spec_path=` comes last and its value is the rest of the line: it may contain spaces and Unicode, so a caller reads it to the end of the line instead of splitting on whitespace.

## License

MIT
