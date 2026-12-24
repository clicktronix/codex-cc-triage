---
name: claude-plan
description: Stress-test a proposed implementation plan or architecture with Claude on the user's request or when the owning workflow's review step requires it.
---

# Claude Plan

Read the plan, constraints, existing evidence and relevant repository rules. Follow the [ownership and dispatch rules](../references/ownership.md). Send the decisions that require scrutiny, affected boundaries and what would falsify the approach.

```bash
bash "<plugin-root>/scripts/claude-thread.sh" dispatch plan "<thread>" <<'<DELIMITER>'
<plan, decisions to scrutinize and what would falsify them>
<DELIMITER>
```

Validate each objection against code or current primary sources. When a revised plan needs another assessment, reuse the thread. Finish when no material objection remains, after five rounds per thread unless the user sets another number, or after the first response with `--once` or `--oneshot`. Report the recommendation, remaining uncertainty and, for persistent sessions, the thread name.
