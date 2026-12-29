---
name: claude-plan
description: Stress-test a proposed implementation plan or architecture with Claude on the user's request or when the owning workflow's review step requires it.
---

# Claude Plan

Read the plan, constraints, existing evidence and relevant repository rules. Follow the [ownership and dispatch rules](../references/ownership.md). Send the decisions, affected boundaries and what would falsify the approach.
Use `--lens stress-test` by default. For `pre-mortem` trace a likely failure, for `devils-advocate`
argue against the plan, for `alternatives` compare options and for `adr` draft the decision record.

```bash
bash "<plugin-root>/scripts/claude-thread.sh" dispatch plan "<thread>" <<'<DELIMITER>'
<plan, decisions to scrutinize and what would falsify them>
<DELIMITER>
```

Validate each objection against code or current primary sources. When a revised plan needs another assessment, reuse the thread. Finish when no material objection remains, at the requested `--cap N` (default five calls in this invocation), or after the first response with `--once` or `--oneshot`. Report the recommendation, remaining uncertainty and, for persistent sessions, the thread name.
