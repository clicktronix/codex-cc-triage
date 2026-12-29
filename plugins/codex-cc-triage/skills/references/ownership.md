# Working with a Claude opinion

The owning agent chooses the question, runs verification and decides findings. It publishes, changes the scope or waives acceptance only when the user authorized it. A Claude opinion starts on the user's request or when the owning workflow's review step requires it, because it sends repository content to another provider. Reuse the thread, model and effort already chosen for the task. Ask once before a further opinion that neither the user nor the workflow asked for, and continue independent work.

## Request

Send the question, relevant scope, available evidence and applicable rule paths. Claude has Read, Glob and Grep by default. Only an explicit user invocation of `claude-thread --write` may add Edit and Write for one message. Reject `--write` on any other skill. For evidence, run the tests, look up the sources and paste the relevant excerpts, including evidence kept elsewhere. Keep the request unbiased: do not seed the findings you suspect and do not cap how many Claude may report. Do not paste secrets or unrelated proprietary context.

The default model is Sonnet with provider-default effort. Pass an authorized model or effort through `CODEX_CC_TRIAGE_MODEL` and `CODEX_CC_TRIAGE_EFFORT`. `CODEX_CC_TRIAGE_MAX_BUDGET_USD` caps each Claude process in dollars only when it is set.

## Running the driver

`<plugin-root>` is the parent of `skills/`. A bare script name means `bash "<plugin-root>/scripts/<name>"`. Pass the request on stdin through a quoted heredoc:

```bash
bash "<plugin-root>/scripts/claude-thread.sh" dispatch ask "<thread>" <<'<DELIMITER>'
<request>
<DELIMITER>
```

In every recipe replace `<DELIMITER>` with a word you make up for this request and that does not occur in it. The shell runs whatever follows a line equal to the delimiter.

The driver needs outbound network access and writes state under the common Git directory. If the sandbox blocks either, request approval for the bridge commands; never recommend disabling the sandbox globally.

Use `--thread <name>` for an explicit thread. Otherwise prefer the thread identified in the task.
To generate a name, run `claude-thread.sh name ask|plan|review [task-label]`. Pass `--topic <text>`
as `CODEX_CC_TRIAGE_TOPIC` on the first dispatch to label the thread in listings. Use a distinct label on an integration branch, detached checkout, standalone context
or unrelated task on the same branch.

## Dispatch

- Map `--model` and `--effort` to the per-call variables above.
- For plan and review, `--once` makes one persistent call. For ask, plan, review and thread, append `--oneshot` to the driver command for one call without saved state.
- With `--background`, start the call once and follow its process handle. Keep required review in the foreground. After an interrupted wait check `claude-thread.sh status "<thread>"` before a retry.
- After a failure fix what the message names and use the same thread; it keeps its Claude session. A response stopped by the dollar cap is incomplete: the next call on the thread continues it. If the session must be replaced, tell the user why and follow [Recovery](../claude-thread-new/SKILL.md#recovery).

Return validated findings and the checks that support them. A reviewer can request evidence within the original task. Group genuine decisions for the user and continue the parts already requested.
