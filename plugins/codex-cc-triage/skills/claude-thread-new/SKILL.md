---
name: claude-thread-new
description: Archive an owned idle Claude thread before starting over. Use only for an authorized reset or recovery.
---

# Claude Thread New

Check [status](../claude-status/SKILL.md) and identify the exact thread first.
Run `bash "<plugin-root>/scripts/claude-thread.sh" new "<thread>"` to archive its state,
including the approval. The next call starts a fresh session. Exit 10 means busy. Wait for it.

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
