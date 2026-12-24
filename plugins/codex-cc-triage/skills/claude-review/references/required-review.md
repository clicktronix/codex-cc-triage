# Required review

Use `--required --base <ref> --spec <repo-relative-path> --thread <name> [--cap N]` for a clean commit, on a persistent thread. The first claim pins the contract: base, spec and round cap. The cap is seven unless the user sets another number from 1 to 7. Request, model and process rules are in [ownership](../../references/ownership.md).

## Claim

Resolve the base to a literal commit and use a tracked spec. Add `--cap <n>` only to the first claim of a thread, when the user set one.

```bash
bash "<plugin-root>/scripts/review-state.sh" begin "<thread>" --base "<base-sha>" --spec '<spec-path>'
```

It prints `PENDING ... claim=<claim> attempt=<n>/<cap>`; keep the claim. If `begin` refuses:

- Exit 10 `PENDING`: a round is already claimed. Dispatch, record or abort it; the message says where its claim is saved.
- Exit 10 `CONTRACT_EXISTS`: continue on the thread it names.
- Exit 10 `CAP_REACHED`: see [the next round](#next-round).
- Exit 13 for a dirty checkout: run the round from a detached worktree of the candidate.
- Any other refusal: fix what the message names and run `begin` again.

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
- The same failure again: abort, report the failure and leave approval pending. If the Claude session cannot be resumed, follow [Recovery](../../claude-thread/SKILL.md#recovery) after the abort.

`review-state.sh abort "<thread>" dispatch-failure "<claim>"` gives the round back and exits 10 with `ABORTED`.

## Record

Record every saved answer, including blocking findings, before the next round:

```bash
bash "<plugin-root>/scripts/review-state.sh" record "<thread>" foreground "<claim>"
```

- Exit 0: approved. Pass the printed `CODEX_CC_REQUIRED_REVIEW` line on unchanged; `review-state.sh check "<thread>"` prints it again. The owning workflow decides where it may publish.
- Exit 10 `REQUEST_CHANGES`, `NO_DECISION` or `CAP_REACHED`: see [the next round](#next-round).
- Exit 11 `STALE (<reason>)`: the answer does not belong to this claim and the round is used. Begin a new one.
- Exit 11 with the approval kept, also from `check`: run `check` from a clean checkout of the commit it names; a detached worktree works.

A thread keeps only its latest approval, and it stays valid until Claude answers again for the same commit. Any other commit needs its own round, including a merge of an advanced target: name the merged range in the request.

## Next round

Rounds stay on the same thread.

- `REQUEST_CHANGES`: validate the findings, make authorized repairs, verify the affected criteria and begin again.
- `NO_DECISION`: Claude gave no verdict and the round is used; begin again.
- Refuted findings, or findings the user waived: put the evidence or the decision in the next request; the same commit is fine. If Claude repeats a refuted finding, give the user both positions and continue other work.
- The user accepts the candidate without approval: report their decision and the missing approval, and spend no more rounds.
- `CAP_REACHED`: report the missing approval once and continue safe repairs. Unless the user already allowed a number of further rounds, ask for one from 1 to 7. Then run `review-state.sh renew "<thread>" --by "<user>" --rounds <n>` and begin again.
- `INVALID_CLAIM_STATE`: follow [Recovery](../../claude-thread/SKILL.md#recovery).
