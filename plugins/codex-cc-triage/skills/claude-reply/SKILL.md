---
name: claude-reply
description: Continue an existing Claude opinion, plan or review when the current task authorizes the follow-up, including after a technical failure or a renewal.
---

# Claude Reply

Follow the [ownership and dispatch rules](../references/ownership.md).

1. Pass the explicit name, otherwise the thread known from this conversation, to `claude-thread.sh resolve "<name>"`. With neither, call `claude-thread.sh resolve`. It selects a single eligible thread. Exit 8 lists several and exit 6 means no such thread: show the listed names and ask once which to use.
2. Run `review-state.sh mode "<thread>"`. For `required`, continue the review by [required review](../claude-review/references/required-review.md), and ask an ordinary question on another thread.
3. For an advisory thread, answer the question or provide the relevant result of a delegated check. Send the follow-up:

```bash
bash "<plugin-root>/scripts/claude-thread.sh" reply "<thread>" <<'<DELIMITER>'
<follow-up>
<DELIMITER>
```

4. Validate the response and report what changed. Use `claude-thread.sh status "<thread>"` to diagnose a failed resume.
