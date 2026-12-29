---
name: claude-review
description: Obtain a Claude review of a branch, working tree or pasted findings on the user's request or when the owning workflow's review step requires it. Use required mode for exact-candidate approval.
---

# Claude Review

Use the [ownership and dispatch rules](../references/ownership.md). Use `--lens correctness` by default. For `security`, `architecture`, `performance` or `ux`, include the chosen focus in the request. Label a `quick` pass as partial.
For `--required`, reject `--once` and `--oneshot`. Follow [required review](references/required-review.md) instead of the steps below. A focus never narrows the required review.

1. Resolve the requested scope, comparison base, evidence and relevant lens. For pasted third-party findings, request one classification pass against the actual code and consumers. If there is no diff, use `claude-thread.sh dispatch ask "<thread>"` on a fresh thread with the findings on stdin and skip the review dispatch below. This advisory classification grants no approval.
2. Use the explicit or ongoing thread, otherwise generate one with `claude-thread.sh name review [task-label]`.
3. Dispatch the review. Supply the pinned base when known; omit it if the driver should resolve it. The driver includes committed and working-tree changes and refuses a context over the size limit. Request a final `APPROVE`, `REQUEST_CHANGES` or `COMMENT`, with a location and consequence for every blocker.

```bash
bash "<plugin-root>/scripts/claude-thread.sh" dispatch review "<thread>" "<base>" <<'<DELIMITER>'
<scope, lens, evidence and the verdict instruction>
<DELIMITER>
```

4. Validate findings. Finish after one pass with `--once`, `--oneshot` or pasted findings, and on `APPROVE` or `COMMENT`. Within a requested fix-and-review loop, correct confirmed issues, rerun affected checks, and ask the same thread to reassess. Stop at `--cap N` (default seven calls in this invocation).
5. Return accepted and refuted findings, unresolved decisions and the evidence examined. Include the thread name for persistent reviews.
