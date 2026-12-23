# Required review

Use `--required --base <ref> --spec <repo-relative-path> --thread <name> [--cap N]` for a clean Git candidate. Use foreground, persistent mode. A new contract allows seven rounds. Pass an explicit cap of 1–7 when the user specifies one. Omit it on resume to preserve a pinned cap. Model and effort follow the [ownership rules](../../references/ownership.md).

## Claim and dispatch

Resolve the base to a literal commit, and keep it for the lifetime of the thread. Use a tracked spec. Quote paths throughout, including spaces and Unicode. From the candidate checkout, fill the placeholders and run:

```bash
thread='<thread>' base='<base-sha>' spec='<spec-path>' cap='<1-7, or empty to keep the pinned cap>'
gate="<plugin-root>/scripts/review-state.sh"
bash "$gate" begin "$thread" --base "$base" --spec "$spec" ${cap:+--cap "$cap"} || exit $?
header=$(bash "$gate" header "$thread") || exit $?
{ printf '%s\n' "$header"; cat; } <<'CODEX_CC_TRIAGE_PROMPT' | bash "<plugin-root>/scripts/claude-thread.sh" dispatch review "$thread" "$base"
<complete review scope, acceptance evidence and the instruction to end with APPROVE or REQUEST_CHANGES>
CODEX_CC_TRIAGE_PROMPT
```

`begin` prints `PENDING ... claim=<claim> attempt=<n>/<cap>`; keep that claim for `record`. `CONTRACT_EXISTS` names the thread that already reviews this base and spec: continue there. The header supplies the four scope lines exactly once. A blocker needs a file and line. A merge that integrates an advanced target is a new candidate and takes an ordinary round.

## Record the result before editing

After the foreground result, including blocking findings, immediately run:

```bash
bash "<plugin-root>/scripts/review-state.sh" record "<thread>" foreground "<claim>"
```

If there is no completed result to record:

- Dispatch still running (`claude-thread.sh status "<thread>"` shows `state=busy`): wait for that process to exit, then record.
- Response stopped by the dollar cap: dispatch the same request again on this claim; it continues the session. If the cap stops it again, record the incomplete round.
- Dispatch failure without a completed result: run `review-state.sh abort "<thread>" dispatch-failure "<claim>"` (other reasons are `timeout` and `tool-failure`); it returns the round. If it reports `ROUND_COMPLETED`, record the result instead.
- Dispatch refused before Claude starts: the claim stays pending. On exit 10 or 14 correct the request and dispatch again. On exit 11 restore the claimed checkout and base, or abort the claim and begin again.
- Lost claim: read it from the state directory, see [thread recovery](../../claude-thread/SKILL.md#recovery).

Use `review-state.sh check "<thread>"` on the approved candidate. Its final line is the evidence for the owning workflow:

```text
CODEX_CC_REQUIRED_REVIEW APPROVE thread=<thread> head=<sha> tree=<sha> fingerprint=<sha256> base_sha=<sha> spec_path=<path>
```

The final `spec_path=` value occupies the rest of the line. Preserve it intact. The owning workflow decides where it may publish.

## Continue on the same thread

- For `REQUEST_CHANGES`, validate the findings, make authorized repairs, verify affected criteria and begin a fresh round. If all findings are refuted or waived by the user, a fresh review can cover the same SHA.
- At `CAP_REACHED`, report missing approval once and continue safe repairs. Each renewal needs the user's authorization: ask for a number of rounds, then run `review-state.sh renew "<thread>" --by "<user>" --rounds <n>`. Without `--rounds` it allows the whole pinned cap again. The base, spec, cap and Claude session stay.
- If a disagreement remains after a recorded round, give the user both positions and continue other work. Put their decision into the request of the next round.
- For a damaged contract follow [thread recovery](../../claude-thread/SKILL.md#recovery). Restore confirmed state. A thread reset adds no rounds.

The candidate must remain stable during review. A clean fingerprint at each endpoint cannot establish what happened between them.
