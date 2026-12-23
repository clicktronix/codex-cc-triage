# Required review

Use `--required --base <ref> --spec <repo-relative-path> --thread <name> [--cap N]` for a clean Git candidate. Use foreground, persistent mode. A new contract allows seven rounds. Pass an explicit cap of 1–7 when the user specifies one. Omit it on resume to preserve a pinned cap. Model and effort follow the [ownership rules](../../references/ownership.md).

## Claim and dispatch

Resolve the base to a literal commit, and keep it for the lifetime of the thread. Use a tracked spec. Quote paths throughout, including spaces and Unicode. From the candidate checkout, fill the placeholders and run:

```bash
thread='<thread>' base='<base-sha>' spec='<spec-path>' cap='<1-7, or empty to keep the pinned cap>'
gate="<plugin-root>/scripts/review-state.sh"
bash "$gate" begin "$thread" --base "$base" --spec "$spec" ${cap:+--cap} ${cap:+"$cap"} || exit $?
header=$(bash "$gate" header "$thread") || exit $?
{ printf '%s\n' "$header"; cat; } <<'CODEX_CC_TRIAGE_PROMPT' | bash "<plugin-root>/scripts/claude-thread.sh" dispatch review "$thread" "$base"
<complete review scope and acceptance evidence>
CODEX_CC_TRIAGE_PROMPT
```

`begin` prints `PENDING ... claim=<claim> attempt=<n>/<cap>`; keep that claim for `record`. `CONTRACT_EXISTS` names the thread that already reviews this base and spec: continue there. The header supplies the four scope lines exactly once. A blocker needs a file and line. A merge that integrates an advanced target is a new candidate and takes an ordinary round: name the merged target range in the request.

## Record the result before editing

After the foreground result, including blocking findings, immediately run:

```bash
bash "<plugin-root>/scripts/review-state.sh" record "<thread>" foreground "<claim>"
```

`record` exits 10 for `REQUEST_CHANGES` and `abort` exits 10 for `ABORTED`: both are normal results. If `record` or `check` says the approval is kept, it covers only the commit it names. Newer commits need a new round. To deliver the approved commit, check it out without discarding other work, then run `check`.

If there is no completed result to record:

- Dispatch still running (`claude-thread.sh status "<thread>"` shows `state=busy`): wait for that process to exit, then record.
- Response stopped by the dollar cap: dispatch the same request again on this claim; it continues the session. If the cap stops it again, record the incomplete round; after any other failure dispatch again on this claim.
- Exit 3, 4 or 5 on a claim the dollar cap never stopped: run `review-state.sh abort "<thread>" dispatch-failure "<claim>"` (or `timeout`, `tool-failure`); it returns the round. After a timeout raise `CODEX_CC_TRIAGE_TIMEOUT_SECONDS` before the retry.
- Exit 14: start the request with the `header` lines and dispatch again.
- Exit 11: restore the claimed checkout and base, or abort the claim and begin again.
- `ROUND_COMPLETED` from dispatch or `abort`: record the finished round.
- Any other code: no result was saved. Fix what the message names and dispatch again on the same claim.
- Lost claim: read it from the state directory, see [thread recovery](../../claude-thread/SKILL.md#recovery).

On approval `record` prints the evidence for the owning workflow. `review-state.sh check "<thread>"` prints it again:

```text
CODEX_CC_REQUIRED_REVIEW APPROVE thread=<thread> head=<sha> tree=<sha> fingerprint=<sha256> base_sha=<sha> spec_path=<path>
```

The final `spec_path=` value occupies the rest of the line. Preserve it intact. The owning workflow decides where it may publish.

## Continue on the same thread

- For `REQUEST_CHANGES`, validate the findings, make authorized repairs, verify affected criteria and begin a fresh round. If all findings are refuted or waived by the user, a fresh review can cover the same SHA.
- On `NO_DECISION` or `STALE (<reason>)` the round is used: begin a new one.
- At `CAP_REACHED`, report missing approval once and continue safe repairs. Each renewal needs the user's authorization: ask for a number of rounds, then run `review-state.sh renew "<thread>" --by "<user>" --rounds <n>`. Without `--rounds` it allows the whole pinned cap again. The base, spec, cap and Claude session stay.
- If a disagreement remains after a recorded round, give the user both positions and continue other work. Put their decision into the request of the next round.
- For a damaged contract follow [thread recovery](../../claude-thread/SKILL.md#recovery). Restore confirmed state. A thread reset adds no rounds.

The candidate must remain stable during review. A clean fingerprint at each endpoint cannot establish what happened between them.
