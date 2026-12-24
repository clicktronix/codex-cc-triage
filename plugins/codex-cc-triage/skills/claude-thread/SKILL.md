---
name: claude-thread
description: Use to inspect codex-cc-triage Claude threads and archives, or maintain an owned idle thread during an authorized workflow. Starts no Claude call.
---

# Claude Thread

Follow [ownership.md](../references/ownership.md). Inspect state as needed without a new
permission question. Run one operation:

```bash
bash "<plugin-root>/scripts/claude-thread.sh" status ["<thread>"]
bash "<plugin-root>/scripts/claude-thread.sh" resolve ["<thread>"]
bash "<plugin-root>/scripts/claude-thread.sh" name ask|plan|review ["<task-label>"]
bash "<plugin-root>/scripts/claude-thread.sh" new "<thread>"
```

- `status` lists each thread's mode, base, completed rounds, state and Claude session ID, the
  required-review fields, and the archives. `review-state.sh check` alone decides approval. It
  also prints the state directory, which holds prompts and answers: do not copy it into committed files.
- `resolve` prints the thread a follow-up belongs to. A name can refer to a linked worktree.
- `name` turns a branch or task label into a valid thread name.
- `new` archives the thread's state and clears it, including the round count and approval. The
  next call with that name starts a fresh Claude session. Exit 10 means a call is still running:
  wait for it.

Reset only an idle thread you own, when it is an obsolete advisory thread, the user agreed to
change the base or spec of a required review, or Recovery says so.

## Recovery

Reset with `new` when the Claude session cannot be resumed, or when the saved state is damaged
(`INVALID_CLAIM_STATE`, a missing mode or an invalid base) and no matching `<thread>.archive.*` in
the state directory restores it. Never invent state fields or approval.

A reset adds no rounds. For a required thread first read `cap` and `attempts` in
`<thread>.review-loop`: `cap` minus `attempts` rounds remain. Begin again with
`--cap <remaining>` and put the open findings into the request. If none remain or the count is
unknown, more rounds need the user's authorization; continue safe work meanwhile.
