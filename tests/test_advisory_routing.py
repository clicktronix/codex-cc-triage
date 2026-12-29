"""Exercise the public advisory bridge without network or a model account."""
import os
import signal
from pathlib import Path
import subprocess
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "plugins/codex-cc-triage/scripts"
DRIVER = SCRIPTS / "claude-thread.sh"


class AdvisoryRouting(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.args_log = self.tmp / "args"
        self.prompt_log = self.tmp / "prompt"
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("CODEX_CC_TRIAGE_", "FAKE_CLAUDE_"))}
        self.env.update(
            CODEX_CC_TRIAGE_CLAUDE_BIN=str(ROOT / "tests/fixtures/fake-claude.sh"),
            FAKE_CLAUDE_ARGS_LOG=str(self.args_log), FAKE_CLAUDE_PROMPT_LOG=str(self.prompt_log),
            XDG_STATE_HOME=str(self.tmp / "xdg"), TMPDIR=str(self.tmp),
        )
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "test")
        self.git("config", "user.email", "test@example.invalid")
        (self.repo / "spec.md").write_text("Subject\n")
        self.git("add", "spec.md")
        self.git("commit", "-qm", "baseline")
        (self.repo / "spec.md").write_text("Candidate\n")
        self.git("commit", "-qam", "candidate")

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True)

    def call(self, *args, cwd=None, prompt="", script=DRIVER, env=None, rc=0):
        result = subprocess.run(
            ["bash", script, *args], input=prompt, capture_output=True, text=True,
            timeout=20, cwd=cwd or self.repo, env=env or self.env,
        )
        self.assertEqual(result.returncode, rc, result)
        return result

    def state(self, cwd=None):
        return Path(self.call("--read-only", script=SCRIPTS / "state-dir.sh", cwd=cwd).stdout.strip())

    def test_write_is_explicit_and_limited_to_one_named_message(self):
        self.call("thread", "--write", "temporary", "--oneshot", prompt="edit")
        self.assertIn("--no-session-persistence", self.args_log.read_text())
        self.assertFalse(self.state().exists())
        self.call("thread", "topic", prompt="inspect")
        self.call("thread", "--write", "topic", prompt="edit", rc=9,
                  env={**self.env, "FAKE_CLAUDE_MISSING_FLAG": "--restricted"})
        self.args_log.write_text("")
        result = self.call("thread", "--write", "topic", prompt="edit",
                           env={**self.env, "FAKE_CLAUDE_MUTATE": "1", "FAKE_CLAUDE_PROJECT_DIR": str(self.repo)})
        self.assertIn("inspect the diff", result.stderr)
        args = self.args_log.read_text().splitlines()
        for arg in ("--resume", "--restricted", "--strict-mcp-config", "--safe-mode"):
            self.assertIn(arg, args)
        for flag, value in (("--tools", "Read,Glob,Grep,Edit,Write"),
                            ("--permission-mode", "acceptEdits"), ("--permission-prompts", "none")):
            self.assertEqual(args[args.index(flag) + 1], value)
        self.assertNotIn("read-only", self.prompt_log.read_text())
        for command in (("thread", "topic"), ("reply", "topic"), ("dispatch", "ask", "topic")):
            self.args_log.write_text("")
            self.call(*command, prompt="inspect")
            args = self.args_log.read_text().splitlines()
            self.assertIn("--resume", args)
            self.assertIn("dontAsk", args)
            self.assertIn("Read,Glob,Grep", args)
            self.assertNotIn("acceptEdits", args)
            self.assertIn("read-only", self.prompt_log.read_text())

    def test_write_refused_outside_named_conversations(self):
        self.call("begin", "reserved", "--base", "HEAD^", "--spec", "spec.md",
                  script=SCRIPTS / "review-state.sh")
        self.call("dispatch", "plan", "planning", prompt="plan")
        self.args_log.write_text("")
        for name in ("reserved", "planning"):
            self.call("thread", "--write", name, prompt="edit", rc=6)
        for mode in ("ask", "plan", "review"):
            self.call("dispatch", mode, "topic", "--write", prompt="edit", rc=2)
        self.call("reply", "planning", "--write", prompt="edit", rc=2)
        self.call("thread", "--write", "topic", prompt="REQUIRED_REVIEW", rc=2)
        self.assertFalse(self.args_log.read_text())

    def test_oneshot_isolated_from_reserved_name_and_no_claude_session(self):
        self.call("begin", "topic", "--base", "HEAD^", "--spec", "spec.md",
                  script=SCRIPTS / "review-state.sh")
        state = self.state()
        before = {p.name: p.read_bytes() for p in state.iterdir() if p.is_file()}
        output = self.call("dispatch", "review", "topic", "HEAD^", "--oneshot", prompt="review")
        self.assertEqual(output.stdout, "FAKE_INITIAL")
        args = self.args_log.read_text().splitlines()
        self.assertIn("--no-session-persistence", args)
        self.assertNotIn("--name", args)
        self.assertNotIn("--resume", args)
        self.assertIn("# codex-cc-triage review context", self.prompt_log.read_text())
        self.assertEqual(before, {p.name: p.read_bytes() for p in state.iterdir() if p.is_file()})
        self.assertEqual(list(self.tmp.glob("codex-cc-oneshot.*")), [])
        self.call("dispatch", "review", "topic", "--oneshot", prompt="REQUIRED_REVIEW\n", rc=2)
        self.call("reply", "topic", "--oneshot", prompt="follow up", rc=2)
        self.call("dispatch", "ask", "topic", "--oneshot", "--oneshot", prompt="question", rc=2)
        self.call("new", "topic", "--dry-run", rc=2)
        self.assertEqual(self.args_log.read_text().splitlines().count("-p"), 1)

    def test_ephemeral_failure_and_missing_capability_leave_no_state(self):
        before = set(self.repo.iterdir())
        state = self.state()
        for extra, code in [({"FAKE_CLAUDE_MISSING_FLAG": "--no-session-persistence"}, 9),
                            ({"FAKE_CLAUDE_BUDGET_ERROR": "1"}, 3)]:
            with self.subTest(code=code):
                result = self.call("dispatch", "ask", "ephemeral", "--oneshot", prompt="question",
                                   env={**self.env, **extra}, rc=code)
                self.assertNotIn("retained", result.stderr)
                self.assertNotIn("last-error", result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertFalse(state.exists())
                self.assertEqual(set(self.repo.iterdir()), before)
                self.assertEqual(list(self.tmp.glob("codex-cc-oneshot.*")), [])

    def test_standalone_contexts_are_scoped_and_readonly(self):
        a, b = self.tmp / "first", self.tmp / "second"
        a.mkdir(); b.mkdir()
        state_a, state_b = self.state(a), self.state(b)
        self.assertNotEqual(state_a, state_b)
        self.assertIn(str(self.tmp / "xdg"), str(state_a))
        result = self.call("thread", "--write", "temporary", "--oneshot", cwd=a, prompt="edit")
        self.assertIn("compare files", result.stderr)
        self.call("status", cwd=a)
        self.call("resolve", cwd=a, rc=6)
        self.assertFalse(state_a.exists())
        self.call("dispatch", "plan", "options", cwd=a, prompt="compare options")
        self.assertEqual(self.call("resolve", cwd=a).stdout.strip(), "options")
        answer = self.call("reply", "options", cwd=a, prompt="more detail")
        self.assertIn("FAKE_RESUME", answer.stdout)
        args = self.args_log.read_text().splitlines()
        self.assertIn("Read,Glob,Grep", args)
        self.assertIn("dontAsk", args)
        self.call("resolve", cwd=b, rc=6)
        self.call("dispatch", "review", "reject", cwd=b, prompt="review", rc=7)
        self.call("begin", "reject", "--base", "HEAD", "--spec", "spec.md",
                  script=SCRIPTS / "review-state.sh", cwd=b, rc=7)
        self.assertFalse(state_b.exists())
        self.call("new", "options", cwd=a)
        self.assertTrue(list(state_a.glob("options.archive.*")))
        self.assertEqual(list(a.iterdir()), [])

    def test_named_and_implicit_resolution_across_worktrees(self):
        other = self.tmp / "other"
        self.git("worktree", "add", "-qb", "side", str(other))
        self.call("dispatch", "ask", "question", prompt="first")
        self.call("dispatch", "plan", "design", cwd=other, prompt="second")
        self.assertEqual(self.call("resolve").stdout.strip(), "question")
        self.assertEqual(self.call("resolve", cwd=other).stdout.strip(), "design")
        self.assertEqual(self.call("resolve", "design").stdout.strip(), "design")
        self.assertIn("question", self.call("resolve", "missing", rc=6).stderr)
        self.call("begin", "gate", "--base", "HEAD^", "--spec", "spec.md", script=SCRIPTS / "review-state.sh")
        ambiguous = self.call("resolve", rc=8)
        self.assertIn("question", ambiguous.stderr)
        self.assertIn("gate", ambiguous.stderr)
        self.assertNotIn("design", ambiguous.stderr)
        self.assertEqual(self.call("resolve", "gate").stdout.strip(), "gate")
        self.call("new", "gate")
        (self.state() / "question.worktree").unlink()  # Legacy shared session.
        self.assertIn("question", self.call("resolve", rc=8).stderr)
        self.assertEqual(self.call("resolve", "question").stdout.strip(), "question")

    def test_quoted_transcripts_count_as_one_dispatch(self):
        heading = "## 2026-11-01T10:10:10Z mode=review"
        self.call("dispatch", "review", "archive", "HEAD^", prompt="Check this log\n" + heading,
                  env={**self.env, "FAKE_CLAUDE_RESULT": heading + "\nLooks fine"})
        self.assertIn("rounds=1\t", self.call("status", "archive").stdout)

    def test_first_worker_and_active_lease_status(self):
        env = {**self.env, "FAKE_CLAUDE_SLEEP_SECONDS": "3"}
        with subprocess.Popen(["bash", DRIVER, "dispatch", "ask", "live"], cwd=self.repo,
                              env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) as worker:
            worker.stdin.write("Question")
            worker.stdin.close()
            for _ in range(200):
                if self.prompt_log.exists():
                    break
                time.sleep(0.05)
            state = self.state()
            self.assertFalse((state / "live.id").exists())
            self.assertIn("state=busy", self.call("status", "live").stdout)
            self.assertEqual(self.call("resolve").stdout.strip(), "live")
            self.assertEqual(worker.wait(timeout=15), 0, worker.stderr.read())
        os.utime(state / "live.log", (946684800, 946684800))
        self.assertIn("last_activity=946684800", self.call("status", "live").stdout)
        lock = state / "dead.active"; lock.mkdir()
        (lock / "pid").write_text("999999999")
        self.assertNotIn("dead", self.call("status").stdout)
        self.assertEqual(self.call("resolve").stdout.strip(), "live")

    def test_default_base_follows_the_remote_default_branch(self):
        self.git("branch", "-m", "trunk")
        self.git("switch", "-qc", "feature")
        (self.repo / "spec.md").write_text("Feature\n")
        self.git("commit", "-qam", "feature")
        missing = self.call("dispatch", "review", "unknown", prompt="review", rc=2)
        self.assertIn("pass a base", missing.stderr)
        self.assertFalse(self.prompt_log.exists())
        self.git("update-ref", "refs/remotes/origin/trunk", "trunk")
        self.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
        self.call("dispatch", "review", "known", prompt="review")
        trunk = subprocess.check_output(["git", "rev-parse", "trunk"], cwd=self.repo, text=True)
        self.assertEqual((self.state() / "known.base").read_text(), trunk)
        self.git("update-ref", "refs/remotes/origin/main", "trunk^")
        self.call("dispatch", "review", "gitflow", prompt="review")
        self.assertEqual((self.state() / "gitflow.base").read_text(), trunk)

    def test_a_hangup_keeps_the_lease_and_the_answer(self):
        env = {**self.env, "FAKE_CLAUDE_SLEEP_SECONDS": "3"}
        with subprocess.Popen(["bash", DRIVER, "dispatch", "ask", "live"], cwd=self.repo,
                              env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) as worker:
            worker.stdin.write("Question")
            worker.stdin.close()
            for _ in range(200):
                if self.prompt_log.exists():
                    break
                time.sleep(0.05)
            worker.send_signal(signal.SIGHUP)
            time.sleep(0.5)
            self.assertIn("state=busy", self.call("status", "live").stdout)
            self.assertEqual(worker.wait(timeout=15), 0)
            self.assertIn("FAKE_INITIAL", worker.stdout.read())
        self.assertTrue((self.state() / "live.last-result").exists())
        self.assertFalse((self.state() / "live.active").exists())

    def test_ephemeral_failure_shows_claude_stderr(self):
        failed = self.call("dispatch", "ask", "ephemeral", "--oneshot", prompt="question",
                           env={**self.env, "FAKE_CLAUDE_FAIL": "1"}, rc=3)
        self.assertIn("fake Claude stderr", failed.stderr)

    def test_an_advisory_answer_survives_a_changed_worktree(self):
        env = {**self.env, "FAKE_CLAUDE_MUTATE": "1", "FAKE_CLAUDE_PROJECT_DIR": str(self.repo)}
        for extra in ((), ("--oneshot",)):
            changed = self.call("dispatch", "ask", "topic", *extra, prompt="question", env=env)
            self.assertIn("FAKE_INITIAL", changed.stdout)
            self.assertIn("repository changed during the Claude call", changed.stderr)
        self.assertIn("FAKE_RESUME", self.call("reply", "topic", prompt="follow up").stdout)

    def test_a_failed_first_call_does_not_pin_the_mode(self):
        self.call("dispatch", "ask", "topic", prompt="question", env={**self.env, "FAKE_CLAUDE_FAIL": "1"}, rc=3)
        self.call("dispatch", "plan", "topic", prompt="plan")
        self.assertIn("mode=plan", self.call("status", "topic").stdout)

    def test_reset_names_a_thread_that_does_not_exist(self):
        self.assertIn("does not exist", self.call("new", "typo", rc=6).stderr)

    def test_list_keeps_budget_limited_topic_and_flags_reserved_threads(self):
        self.call("thread", "billing", prompt="question", rc=3,
                  env={**self.env, "FAKE_CLAUDE_BUDGET_ERROR": "1", "CODEX_CC_TRIAGE_TOPIC": "Totals"})
        self.assertIn("topic=Totals", self.call("list").stdout)
        self.call("reply", "billing", prompt="continue")
        self.assertIn("topic=Totals", self.call("list").stdout)
        self.call("begin", "reserved", "--base", "HEAD^", "--spec", "spec.md",
                  script=SCRIPTS / "review-state.sh")
        row = next(line for line in self.call("list").stdout.splitlines() if line.startswith("reserved\t"))
        self.assertIn("required=PENDING", row)
        self.assertNotIn("approved=", row)

    def test_named_thread_list_and_retirement(self):
        self.assertFalse(self.call("list").stdout.strip())
        self.assertFalse(self.state().exists())
        self.call("list", "extra", rc=2)
        self.call("thread", "design", prompt="initial",
                  env={**self.env, "CODEX_CC_TRIAGE_TOPIC": "Billing\nrounding"})
        self.call("thread", "design", prompt="follow up",
                  env={**self.env, "CODEX_CC_TRIAGE_TOPIC": "another topic"})
        self.assertIn("--resume", self.args_log.read_text())
        calls = self.args_log.read_bytes()
        summary = self.call("list").stdout
        self.assertIn("design\tmode=ask", summary)
        self.assertIn("topic=Billing rounding", summary)
        self.assertEqual(len(summary.splitlines()), 1)
        self.assertIn("rounds=2", summary)
        self.assertNotIn("session=", summary)
        self.assertNotIn("Archives:", summary)
        self.assertIn("session=", self.call("status", "design").stdout)
        self.call("new", "design")
        self.assertFalse((self.state() / "design.topic").exists())
        self.assertFalse(self.call("list").stdout.strip())
        self.assertEqual(calls, self.args_log.read_bytes())

    def test_usage_lists_every_action(self):
        usage = self.call("unknown", rc=2).stderr
        for action in ("name", "dispatch", "thread", "reply", "resolve", "list", "status", "new"):
            self.assertIn(action, usage)

    def test_reply_does_not_recreate_a_concurrently_reset_thread(self):
        self.call("dispatch", "ask", "hello", prompt="first")
        shim = self.tmp / "bin"; shim.mkdir()
        reading = self.tmp / "reading"
        cat = shim / "cat"
        cat.write_text('#!/bin/sh\nif [ "$#" -eq 0 ]; then : > "$READING"; fi\nexec /bin/cat "$@"\n')
        cat.chmod(0o755)
        env = {**self.env, "PATH": str(shim) + ":" + self.env["PATH"], "READING": str(reading)}
        with subprocess.Popen(["bash", DRIVER, "reply", "hello"], cwd=self.repo, env=env,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True) as worker:
            for _ in range(200):
                if reading.exists():
                    break
                time.sleep(0.05)
            self.assertTrue(reading.exists())
            self.call("new", "hello")
            _, error = worker.communicate("follow up", timeout=20)
            self.assertEqual(worker.returncode, 6, error)
        self.assertEqual(self.args_log.read_text().splitlines().count("-p"), 1)


if __name__ == "__main__":
    unittest.main()
