---
name: claude-thread
description: Send a message to a named Claude conversation. Only an explicit --write permits edits for this message.
---

# Claude Thread

Use `[--write] <thread> <message>` on the user's request. Follow the
[ownership and dispatch rules](../references/ownership.md). Keep the name unchanged.
For plans and reviews use [reply](../claude-reply/SKILL.md). To inspect or reset a thread use
[status](../claude-status/SKILL.md), [list](../claude-thread-list/SKILL.md) or [reset](../claude-thread-new/SKILL.md).

If the request looks like an old maintenance command (`status`, `resolve`, `name` or `new`),
resolve the intent before sending any message. Inspection and reset never call Claude.

```bash
bash "<plugin-root>/scripts/claude-thread.sh" thread "<thread>" <<'<DELIMITER>'
<message>
<DELIMITER>
```

Insert `--write` before the name only when the user supplied that flag for this message.
Check the target directory (`CODEX_CC_TRIAGE_PROJECT_DIR` or the current directory, resolved
to the Git root inside a checkout). Name the allowed files. Claude cannot run commands.
Inspect the diff even on failure. Outside Git, save the original files before dispatch and
compare them afterwards. Verify the changes yourself.
Append `--oneshot` after the name for a call without saved conversation state.

Return Claude's response. Never switch threads, reset a failed session or retry with write access silently.
