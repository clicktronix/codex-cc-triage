# Required review

Use `--required --base <ref> --spec <repo-relative-path> --thread <name> [--cap N] [--integration | --closing]` for a clean commit, on a persistent thread. The first claim sets the base, spec and round cap. The cap is seven unless the user sets another number from 1 to 7. Request, model and process rules are in [ownership](../../references/ownership.md).

## Claim

Resolve the base to a literal commit and use a tracked spec. Add `--cap <n>` only to the first claim of a thread, when the user set one.

```bash
bash "<plugin-root>/scripts/review-state.sh" begin "<thread>" --base "<base-sha>" --spec '<spec-path>'
```

It prints `PENDING ... claim=<claim> attempt=<n>/<cap>`; keep the claim. If `begin` refuses:

- Exit 10 `CLAIM_INCOMPLETE`: retry `begin` with the flag and commit named in the message.
- Exit 10 `PENDING`: a round is already claimed. Dispatch, record or abort it; the message says where its claim is saved.
- Exit 10 `CONTRACT_EXISTS`: continue on the thread it names.
- Exit 10 `CAP_REACHED`: see [the next round](#next-round).
- Exit 13 for a dirty checkout: run the round from a detached worktree of the candidate.
- Any other refusal: fix what the message names and run `begin` again.

### Rounds outside the cap

Append the requested flag to `begin`. Keep the same thread, original base and spec. Each round needs a fresh verdict on the new SHA.

- `--integration` after merging the target into an approved commit. Confirm the second parent is the intended target. Git must reproduce the two-parent merge outside conflict paths. The header identifies both parents. Include the resolution diff.
- `--closing` once per exhausted set, for fixes committed on top of the last reviewed candidate. Supply the diff from `closing_of` to HEAD. Recording a saved reply spends the closing round, even on `STALE`.

If dispatch fails without saving a reply, retry or abort the claim. An abort permits a new claim for that round. On `INTEGRATION_REFUSED` or `CLOSING_REFUSED`, use a normal round if available. Otherwise follow [the next round](#next-round).

## Dispatch

```bash
header=$(bash "<plugin-root>/scripts/review-state.sh" header "<thread>") || exit $?
{ printf '%s\n' "$header"; cat; } <<'<DELIMITER>' | bash "<plugin-root>/scripts/claude-thread.sh" dispatch review "<thread>" "<base-sha>"
<complete review scope and acceptance evidence; ask for a file and line on every blocker>
<DELIMITER>
```

Do not edit the candidate while the review runs. If dispatch fails, the claim stays valid: fix what the message names and run this block again. Special cases:

- Exit 3 after a timeout: raise `CODEX_CC_TRIAGE_TIMEOUT_SECONDS` first.
- Exit 10 because a call is still running, or `ROUND_COMPLETED`: wait for the call if there is one, then record.
- Exit 11: restore the claimed checkout and base first.
- The same failure again: abort, report the failure and leave approval pending. If the Claude session cannot be resumed, follow [Recovery](../../claude-thread-new/SKILL.md#recovery) after the abort.

`review-state.sh abort "<thread>" dispatch-failure "<claim>"` gives the round back and exits 10 with `ABORTED`.

## Record

Record every saved answer, including blocking findings, before the next round:

```bash
bash "<plugin-root>/scripts/review-state.sh" record "<thread>" foreground "<claim>"
```

- Exit 0: approved. Pass the printed `CODEX_CC_REQUIRED_REVIEW` line on unchanged; `review-state.sh check "<thread>"` prints it again. The owning workflow decides where it may publish.
- Exit 11 `NO_REPLY`: no reply was saved. Follow [Dispatch](#dispatch) to retry or abort.
- Exit 10 `NO_FINDINGS`, `REQUEST_CHANGES`, `NO_DECISION` or `CAP_REACHED`: see [the next round](#next-round).
- Exit 11 `STALE (<reason>)`: the answer does not belong to this claim and the round is used. Begin a new one.
- Exit 11 with the approval kept, also from `check`: run `check` from a clean checkout of the commit it names; a detached worktree works.

A thread keeps only its latest approval, and it stays valid until Claude answers again for the same commit. Every other commit needs its own verdict.

## Next round

Rounds stay on the same thread.

- `NO_FINDINGS`: repeat the round and ask for a real `path:line` for each blocker. The first unlocated rejection returns one attempt per set. An integration gets one such retry for that merge. A closing round gets none.
- `REQUEST_CHANGES`: validate the findings, make authorized repairs, verify the affected criteria and begin again.
- `NO_DECISION`: Claude gave no verdict and the round is used; begin again.
- Refuted findings, or findings the user waived: put the evidence or the decision in the next request; the same commit is fine. If Claude repeats a refuted finding, give the user both positions and continue other work.
- The user accepts the candidate without approval: report their decision and the missing approval, and spend no more rounds.
- `CAP_REACHED`: validate any final findings and fix confirmed issues. Use the closing round if eligible. Otherwise report the missing approval once and continue safe work. Ask how many more rounds to allow, up to the agreed cap, unless already authorized. Mention that retries, closing and integration can add calls. Run `review-state.sh renew "<thread>" --by "<user>" --rounds <n>` once per authorization. Only raise the cap on explicit request (maximum seven).
- `INVALID_CLAIM_STATE`: follow [Recovery](../../claude-thread-new/SKILL.md#recovery).
