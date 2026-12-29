---
name: claude-thread-list
description: List Claude threads in the current project to choose one to reuse or retire. Starts no model call.
---

# Claude Thread List

Run `bash "<plugin-root>/scripts/claude-thread.sh" list`. Show the names, topics, modes, round counts,
state and last activity. Empty output means no current threads. Leave busy threads alone. Threads marked `required` are reserved for their review.
For review evidence or archives use [status](../claude-status/SKILL.md).
