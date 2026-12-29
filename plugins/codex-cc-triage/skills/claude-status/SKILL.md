---
name: claude-status
description: Inspect Claude sessions, required-review state and retained archives without starting a model call.
---

# Claude Status

Run `bash "<plugin-root>/scripts/claude-thread.sh" status ["<thread>"]`. Omit the name to inspect
all threads. Report session, activity, failures, review state and archive counts as needed.
Only `review-state.sh check "<thread>"` establishes approval for the current commit.
Keep the state directory private. For a failed resume see [recovery](../claude-thread-new/SKILL.md#recovery).
