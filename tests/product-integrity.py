#!/usr/bin/env python3
"""Actual driver/gate routes with a fake Claude CLI; no model calls."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import tempfile
import tarfile
import time
import unittest

ROOT=Path(__file__).resolve().parents[1]
SCRIPTS=ROOT/'plugins/codex-cc-triage/scripts'


class ProductIntegrity(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name); self.repo=self.root/'repo'; self.repo.mkdir()
        self.env=dict(os.environ,CODEX_CC_TRIAGE_PROJECT_DIR=str(self.repo),
                      CODEX_CC_TRIAGE_CLAUDE_BIN=str(ROOT/'tests/fixtures/fake-claude.sh'),
                      FAKE_CLAUDE_ARGS_LOG=str(self.root/'args'),
                      FAKE_CLAUDE_PROMPT_LOG=str(self.root/'prompt'),FAKE_CLAUDE_RESULT='APPROVE')
        for args in [('init','-q','-b','main'),('config','user.name','test'),
                     ('config','user.email','test@example.invalid')]: self.git(*args)
        (self.repo/'spec.md').write_text('VALUE must be 1\n')
        (self.repo/'subject.py').write_text('VALUE = 1\n')
        self.git('add','spec.md','subject.py'); self.git('commit','-qm','base')
        self.base=self.git('rev-parse','HEAD').stdout.strip()
        (self.repo/'subject.py').write_text('VALUE = 2\n'); self.git('commit','-qam','candidate')
        self.head=self.git('rev-parse','HEAD').stdout.strip()
        self.prompt=f'REQUIRED_REVIEW\nBASE_SHA: {self.base}\nCANDIDATE_SHA: {self.head}\nSPEC_PATH: spec.md\nReview the full candidate.\n'
        self.sd=self.repo/'.git/codex-cc-triage/threads'

    def cmd(self,args,prompt=None):
        return subprocess.run([str(x) for x in args],cwd=self.repo,env=self.env,
                              input=prompt,text=True,capture_output=True,timeout=30)

    def git(self,*args):
        p=self.cmd(['git',*args]);self.assertEqual(p.returncode,0,p.stderr);return p

    def gate(self,*args): return self.cmd(['bash',SCRIPTS/'review-state.sh',*args])

    def begin(self):
        p=self.gate('begin','review','--base',self.base,'--spec','spec.md','--cap','3')
        self.assertEqual(p.returncode,0,p.stderr)
        return re.search(r'claim=([a-f0-9]+)',p.stdout)[1]

    def dispatch(self,base=None):
        return self.cmd(['bash',SCRIPTS/'claude-thread.sh','dispatch','review','review',base or self.base],self.prompt)

    def approve(self):
        claim=self.begin();p=self.dispatch();self.assertEqual(p.returncode,0,p.stderr)
        p=self.gate('record','review','foreground',claim);self.assertEqual(p.returncode,0,p.stderr)

    def test_wrong_actual_base_fails_before_dispatch(self):
        claim=self.begin();p=self.dispatch(self.head)
        self.assertEqual(p.returncode,11,p.stderr)
        self.assertFalse((self.root/'args').exists())
        self.assertNotEqual(self.gate('record','review','foreground',claim).returncode,0)
        self.assertNotEqual(self.gate('check','review').returncode,0)

    def test_actual_base_is_also_verified_when_recording(self):
        claim=self.begin();self.assertEqual(self.dispatch().returncode,0)
        (self.sd/'review.last-base').write_text(self.head+'\n')
        self.assertEqual(self.gate('record','review','foreground',claim).returncode,11)

    def test_parser_failure_keeps_the_result_for_record(self):
        claim = self.begin()
        self.assertEqual(self.dispatch().returncode, 0)
        broken = self.root/'python-stub'
        broken.write_text('#!/bin/sh\ncase "$2" in *.last-result) exit 42 ;; esac\nexec python3 "$@"\n')
        broken.chmod(0o755)
        self.env['CODEX_CC_TRIAGE_PYTHON_BIN'] = str(broken)
        result = self.gate('record','review','foreground',claim)
        self.assertEqual(result.returncode,7,result.stderr)
        self.assertIn('status=PENDING\n',(self.sd/'review.review-state').read_text())
        del self.env['CODEX_CC_TRIAGE_PYTHON_BIN']
        self.assertEqual(self.gate('record','review','foreground',claim).returncode,0)
        self.assertEqual((self.root/'args').read_text().splitlines().count('-p'),1)

    def test_rejected_advisory_reply_preserves_required_approval(self):
        self.approve();self.assertEqual(self.gate('check','review').returncode,0)
        self.env['FAKE_CLAUDE_RESULT']='subject.py:1 change this\nREQUEST_CHANGES'
        p=self.cmd(['bash',SCRIPTS/'claude-thread.sh','reply','review'],'Re-evaluate the candidate.\n')
        self.assertEqual(p.returncode,10,p.stderr)
        self.assertEqual(self.gate('check','review').returncode,0)
        claim=self.begin()
        self.assertEqual(self.dispatch().returncode,0)
        self.assertIn('REQUEST_CHANGES',self.gate('record','review','foreground',claim).stderr)
        self.assertNotEqual(self.gate('check','review').returncode,0)
        log=(self.sd/'review.log').read_text()
        self.assertIn('APPROVE',log);self.assertIn('REQUEST_CHANGES',log)

    def claim(self, *flags, spec='spec.md'):
        result = self.gate('begin', 'review', '--base', self.base, '--spec', spec, *flags)
        self.assertEqual(result.returncode, 0, result.stderr)
        return re.search(r'claim=([a-f0-9]+)', result.stdout)[1]

    def launch_and_record(self, token, result):
        self.env['FAKE_CLAUDE_RESULT'] = result
        header = self.gate('header', 'review')
        self.assertEqual(header.returncode, 0, header.stderr)
        self.prompt = header.stdout + 'Review the candidate.\n'
        dispatched = self.dispatch()
        self.assertEqual(dispatched.returncode, 0, dispatched.stderr)
        return self.gate('record', 'review', 'foreground', token)

    def live_process(self):
        process = subprocess.Popen(['sleep', '30'])
        self.addCleanup(process.wait); self.addCleanup(process.kill)
        return process

    def together(self, *calls):
        workers = [subprocess.Popen(['bash', str(SCRIPTS/'review-state.sh'), *args], cwd=self.repo, env=self.env,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for args in calls]
        results = []
        for worker in workers:
            out, err = worker.communicate(timeout=30)
            results.append((worker.returncode, out, err))
        return sorted(results)

    def test_record_without_reply_leaves_the_claim_abortable(self):
        token = self.claim('--cap', '1')
        result = self.gate('record', 'review', 'foreground', token)
        self.assertEqual(result.returncode, 11)
        self.assertIn('NO_REPLY', result.stderr)
        self.assertIn('ABORTED', self.gate('abort', 'review', 'timeout', token).stderr)
        self.assertIn('attempt=1/1', self.again().stdout)

    def test_no_findings_refunds_once_per_set(self):
        def reject():
            return self.launch_and_record(self.claim('--cap', '1'), 'missing.py:1\nREQUEST_CHANGES')
        self.assertIn('NO_FINDINGS', reject().stderr)
        self.assertEqual(self.gate('check', 'review').returncode, 10)
        self.assertIn('ABORTED', self.gate('abort', 'review', 'timeout', self.claim()).stderr)
        self.assertIn('CAP_REACHED', reject().stderr)
        self.assertEqual(self.gate('renew', 'review', '--by', 'owner').returncode, 0)
        self.assertIn('NO_FINDINGS', reject().stderr)

    def test_record_retry_refunds_the_same_claim_only_once(self):
        token = self.claim('--cap', '1')
        self.env['FAKE_CLAUDE_RESULT'] = 'REQUEST_CHANGES'
        self.assertEqual(self.dispatch().returncode, 0)
        self.shim('mv', 'case "$*" in *review.review-state) exit 1 ;; esac\nexec /bin/mv "$@"\n')
        record = ('record', 'review', 'foreground', token)
        self.assertEqual(self.gate(*record).returncode, 7)
        self.env['PATH'] = os.environ['PATH']
        self.assertIn('ROUND_COMPLETED', self.dispatch().stderr)
        self.assertIn('NO_FINDINGS', self.gate(*record).stderr)
        self.assertIn('attempt=1/1', self.again().stdout)

    def test_stale_closing_preserves_the_pinned_contract(self):
        self.launch_and_record(self.claim('--cap', '1'), 'subject.py:1 fix\nREQUEST_CHANGES')
        self.commit('VALUE = 3\n')
        token = self.claim('--closing')
        self.prompt = self.gate('header', 'review').stdout + 'Check the fix.\n'
        self.assertEqual(self.dispatch().returncode, 0)
        candidate = self.sd/'review.candidate'
        candidate.write_text(candidate.read_text().replace('cap=1\n', 'cap=\n'))
        result = self.gate('record', 'review', 'foreground', token)
        self.assertIn('STALE', result.stderr)
        self.assertIn('CLOSING_REFUSED', self.again('--closing').stderr)
        renewed = self.gate('renew', 'review', '--by', 'owner')
        self.assertIn('attempts=0/1', renewed.stdout, renewed.stderr)

    def test_closing_scope_skips_a_round_without_a_verdict(self):
        self.launch_and_record(self.claim('--cap', '2'), 'subject.py:1 fix\nREQUEST_CHANGES')
        self.commit('VALUE = 3\n')
        self.launch_and_record(self.claim(), 'COMMENT')
        head = self.commit('VALUE = 4\n')
        begun = self.again('--closing')
        self.assertIn('closing_of='+self.head, begun.stdout, begun.stderr)
        header = self.gate('header', 'review').stdout
        self.assertIn(f'CLOSING_ROUND: review fixes in {self.head}..{head}', header)
        self.prompt = '\n'.join(header.splitlines()[:4]) + '\nReview.\n'
        self.assertEqual(self.dispatch().returncode, 14)
        token = re.search(r'claim=([a-f0-9]+)', begun.stdout)[1]
        self.assertIn('CAP_REACHED', self.launch_and_record(token, 'COMMENT').stderr)
        self.commit('VALUE = 5\n')
        self.assertIn('already used', self.again('--closing').stderr)
        self.assertNotIn('--closing', self.again().stderr)

    def test_interrupted_integration_keeps_the_attempt_count(self):
        self.approve()
        self.merge_target()
        merge = self.git('rev-parse', 'HEAD').stdout.strip()
        target = self.git('rev-parse', 'HEAD^2').stdout.strip()
        self.shim('mv', 'case "$*" in *review.candidate) exit 1 ;; esac\nexec /bin/mv "$@"\n')
        self.assertEqual(self.again('--integration').returncode, 7)
        self.env['PATH'] = os.environ['PATH']
        self.assertIn('--integration on commit '+merge, self.again().stderr)
        begun = self.again('--integration')
        self.assertIn('attempt=1/3 integration_of='+self.head, begun.stdout, begun.stderr)
        header = self.gate('header', 'review').stdout
        self.assertIn(f'INTEGRATION_ROUND: review the merge of target {target} into {self.head}', header)
        self.prompt = header.replace(target, self.base)
        self.assertEqual(self.dispatch().returncode, 14)
        self.prompt = header + 'Review.\n'
        self.assertEqual(self.dispatch().returncode, 0)
        (self.sd/'review.last-prompt').write_text(header.replace(target, self.base))
        token = re.search(r'claim=([a-f0-9]+)', begun.stdout)[1]
        self.assertIn('prompt_scope_mismatch', self.gate('record', 'review', 'foreground', token).stderr)

    def test_unlocated_integration_gets_only_one_retry(self):
        self.approve()
        self.merge_target()
        def reject():
            return self.launch_and_record(self.claim('--integration'), 'REQUEST_CHANGES')
        self.assertIn('NO_FINDINGS', reject().stderr)
        self.assertIn('ABORTED', self.gate('abort', 'review', 'timeout', self.claim('--integration')).stderr)
        self.assertTrue(reject().stderr.startswith('codex-cc-triage: REQUEST_CHANGES:'))
        self.assertIn('INTEGRATION_REFUSED', self.again('--integration').stderr)
        self.assertIn('attempt=2/3', self.again().stdout)

    def test_finding_locations_use_the_reviewed_trees(self):
        file = self.repo/'План работ.md'
        file.write_text('review me\n')
        self.git('add', file.name)
        self.git('commit', '-qm', 'track plan')
        self.git('rm', 'subject.py')
        self.git('commit', '-qm', 'remove subject')
        (self.repo/'untracked').write_text('not reviewed\n')
        reply = self.root/'reply'
        cases = {
            '`План работ.md:1`': 0, '`План работ.md`:1': 0, 'План работ.md:1': 10,
            'subject.py:1': 0, f'{self.repo}/subject.py:1': 0, 'untracked:1': 10,
            f'{self.repo}/untracked:1': 10, 'missing/subject.py:1': 10,
            'https://example.invalid/subject.py:1': 10, 'spec.md:0': 10,
        }
        for citation, expected in cases.items():
            with self.subTest(citation=citation):
                reply.write_text(citation+' issue\nREQUEST_CHANGES\n')
                result = self.cmd(['python3', SCRIPTS/'finding-location.py', reply, self.base, 'HEAD'])
                self.assertEqual(result.returncode, expected, result.stderr)

    def test_closing_approval_only_covers_the_fix(self):
        self.launch_and_record(self.claim('--cap', '1'), 'subject.py:1 fix\nREQUEST_CHANGES')
        fix = self.commit('VALUE = 3\n')
        reply = self.launch_and_record(self.claim('--closing'), 'APPROVE')
        self.assertIn('head='+fix, reply.stdout, reply.stderr)
        self.commit('VALUE = 4\n')
        self.assertNotEqual(self.gate('check', 'review').returncode, 0)
        self.assertIn('CLOSING_REFUSED', self.again('--closing').stderr)

    def test_closing_only_for_new_fixes_and_only_once(self):
        self.assertIn('CLOSING_REFUSED', self.again('--closing').stderr)
        result = self.launch_and_record(self.claim('--cap', '1'), 'subject.py:1 fix\nREQUEST_CHANGES')
        self.assertIn('CAP_REACHED', result.stderr)
        self.assertIn('CLOSING_REFUSED', self.again('--closing').stderr)
        self.commit('VALUE = 3\n')
        token = self.claim('--closing')
        self.assertIn('ABORTED', self.gate('abort', 'review', 'timeout', token).stderr)
        self.assertIn('CAP_REACHED', self.launch_and_record(self.claim('--closing'), 'REQUEST_CHANGES').stderr)
        self.commit('VALUE = 4\n')
        self.assertIn('CLOSING_REFUSED', self.again('--closing').stderr)

    def merge_target(self, extra=False):
        self.git('checkout', '-qb', 'target', self.base)
        (self.repo/'other').write_text('target')
        self.git('add', 'other'); self.git('commit', '-qm', 'advance')
        self.git('checkout', '-q', 'main')
        self.git('merge', '--no-commit', 'target')
        if extra:
            (self.repo/'subject.py').write_text('extra')
        self.git('commit', '-qam', 'integrate')

    def test_integration_rechecks_the_merge_after_last_approval(self):
        self.assertEqual(self.launch_and_record(self.claim('--cap', '1'), 'APPROVE').returncode, 0)
        self.merge_target()
        self.assertNotEqual(self.gate('check', 'review').returncode, 0)
        self.assertIn('CAP_REACHED', self.again().stderr)
        self.assertIn('NO_FINDINGS', self.launch_and_record(self.claim('--integration'), 'REQUEST_CHANGES').stderr)
        result = self.launch_and_record(self.claim('--integration'), 'APPROVE')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('head='+self.git('rev-parse', 'HEAD').stdout.strip(), result.stdout)
        self.assertIn('attempts=1', (self.sd/'review.review-loop').read_text())

    def test_conflict_resolution_and_interrupted_integration(self):
        self.approve()
        self.git('checkout', '-qb', 'target', self.base)
        self.commit('VALUE = 9\n')
        self.git('checkout', '-q', 'main')
        self.assertEqual(self.cmd(['git', 'merge', '--no-commit', 'target']).returncode, 1)
        merged = self.commit('VALUE = 10\n')
        token = self.claim('--integration')
        self.assertIn('ABORTED', self.gate('abort', 'review', 'timeout', token).stderr)
        result = self.launch_and_record(self.claim('--integration'), 'APPROVE')
        self.assertIn('head='+merged, result.stdout, result.stderr)

    def test_integration_with_a_blocker_requires_a_normal_followup(self):
        self.approve()
        self.merge_target()
        result = self.launch_and_record(self.claim('--integration'), 'other:1 fix\nREQUEST_CHANGES')
        self.assertIn('REQUEST_CHANGES', result.stderr)
        self.assertIn('INTEGRATION_REFUSED', self.again('--integration').stderr)
        self.assertIn('attempt=2/3', self.again().stdout)

    def test_integration_rejects_extra_edits(self):
        self.approve()
        self.merge_target(extra=True)
        self.assertIn('INTEGRATION_REFUSED', self.again('--integration').stderr)
        self.assertIn('attempt=2/3', self.again().stdout)

    def test_each_owner_renewal_grants_a_new_round_on_the_same_session(self):
        changes = 'subject.py:1 fix\nREQUEST_CHANGES'
        self.assertIn('CAP_REACHED', self.launch_and_record(self.claim('--cap', '1'), changes).stderr)
        session = (self.sd/'review.id').read_text().strip()
        for verdict in (changes, 'APPROVE'):
            renewed = self.gate('renew', 'review', '--by', 'owner')
            self.assertEqual(renewed.returncode, 0, renewed.stderr)
            self.assertEqual(renewed.stdout, 'RENEWED thread=review attempts=0/1 authorized_by=owner\n')
            repeated = self.gate('renew', 'review', '--by', 'owner')
            self.assertEqual(repeated.returncode, 10, repeated.stdout)
            self.assertIn('RENEW_REFUSED', repeated.stderr)
            result = self.launch_and_record(self.claim(), verdict)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith('CODEX_CC_REQUIRED_REVIEW APPROVE thread=review '))
        self.assertEqual((self.sd/'review.id').read_text().strip(), session)
        args = (self.root/'args').read_text().splitlines()
        self.assertEqual([args[i + 1] for i, arg in enumerate(args) if arg == '--resume'], [session, session])
        loop = (self.sd/'review.review-loop').read_text().splitlines()
        for line in ('version=1', f'base_sha={self.base}', 'spec_path=spec.md', 'cap=1', 'attempts=1', 'renewed_by=owner'):
            self.assertIn(line, loop)

    def test_renew_refuses_unless_the_cap_was_reached(self):
        missing = self.gate('renew', 'review', '--by', 'owner')
        self.assertEqual(missing.returncode, 10, missing.stderr)
        self.assertIn('INVALID_CLAIM_STATE', missing.stderr)
        token = self.claim('--cap', '1')
        self.assertIn('RENEW_REFUSED', self.gate('renew', 'review', '--by', 'owner').stderr)
        self.assertIn('CAP_REACHED', self.launch_and_record(token, 'subject.py:1 fix\nREQUEST_CHANGES').stderr)
        for owner in ('', 'first\nsecond'):
            self.assertEqual(self.gate('renew', 'review', '--by', owner).returncode, 2)
        self.assertEqual(self.gate('renew', 'review', '--by').returncode, 2)
        worker = self.live_process()
        lease = self.sd/'review.active'; lease.mkdir(); (lease/'pid').write_text(f'{worker.pid}\n')
        loop = (self.sd/'review.review-loop').read_bytes()
        live = self.gate('renew', 'review', '--by', 'owner')
        self.assertEqual(live.returncode, 10, live.stderr)
        self.assertEqual((self.sd/'review.review-loop').read_bytes(), loop)
        worker.kill(); worker.wait()
        self.assertEqual(self.gate('renew', 'review', '--by', 'owner').returncode, 0)

    def test_concurrent_state_changes_on_one_thread_have_defined_results(self):
        begin = ('begin', 'review', '--base', self.base, '--spec', 'spec.md', '--cap', '1')
        for _ in range(5):
            subprocess.run(['rm', '-rf', str(self.repo/'.git/codex-cc-triage')], check=True)
            results = self.together(begin, begin)
            self.assertEqual([rc for rc, _, _ in results], [0, 10], results)
            self.assertIn('PENDING:', results[1][2])
        token = re.search(r'claim=([a-f0-9]+)', results[0][1])[1]
        self.assertIn('CAP_REACHED', self.launch_and_record(token, 'subject.py:1 fix\nREQUEST_CHANGES').stderr)
        renew = ('renew', 'review', '--by', 'owner')
        results = self.together(renew, renew)
        self.assertEqual([rc for rc, _, _ in results], [0, 10], results)
        self.assertTrue(results[0][1].startswith('RENEWED '))
        self.assertIn('RENEW_REFUSED', results[1][2])

    def fingerprint_0_7_1(self):
        """0.7.1 hashed the branch name too; a clean worktree adds only empty diffs."""
        text = f'head\0{self.head}\0branch\0refs/heads/main\0staged\0\0unstaged\0\0'
        return hashlib.sha256(text.encode()).hexdigest()

    def write_0_7_1_thread(self, attempts, status, rounds):
        """The files 0.7.1 writes for one required thread; it never wrote .worktree."""
        self.sd.mkdir(parents=True)
        tree = self.git('rev-parse', 'HEAD^{tree}').stdout.strip()
        fp = self.fingerprint_0_7_1(); token = 'a' * 40
        (self.sd/'review.review-loop').write_text(
            f'version=1\nbase_sha={self.base}\nspec_path=spec.md\ncap=5\nstart_round=0\nattempts={attempts}\n'
            'timestamp=2026-11-01T00:00:00Z\n')
        (self.sd/'review.candidate').write_text(
            f'version=1\nhead={self.head}\ntree={tree}\nfingerprint={fp}\nbase_sha={self.base}\nspec_path=spec.md\n'
            f'cap=5\nloop_start_round=0\nattempt={attempts}\nclaim_token={token}\nclaim_expires_at=9999999999\n'
            f'round_before={rounds - (status != "PENDING")}\nlog_bytes=0\ntimestamp=2026-11-01T00:00:00Z\n')
        (self.sd/'review.review-state').write_text(
            f'version=1\nstatus={status}\nverdict=NONE\ngate_eligible=false\nmode=foreground\nhead={self.head}\n'
            f'tree={tree}\nfingerprint={fp}\nbase_sha={self.base}\nspec_path=spec.md\ncap=5\nloop_start_round=0\n'
            f'claim_token={token}\nclaim_expires_at=9999999999\nround={rounds}\nreason=-\n'
            'timestamp=2026-11-01T00:00:00Z\n')
        if rounds:
            (self.sd/'review.id').write_text('11111111-1111-4111-8111-111111111111\n')
            (self.sd/'review.mode').write_text('review\n')
            (self.sd/'review.base').write_text(self.base + '\n')
            (self.sd/'review.log').write_text(''.join(
                f'\n## 2026-11-01T00:00:0{n}Z mode=review\n\n### prompt\n\nold\n' for n in range(rounds)))
        return token

    def test_a_thread_written_by_0_7_1_continues_at_its_pinned_cap(self):
        self.write_0_7_1_thread(2, 'REQUEST_CHANGES', 2)
        begun = self.gate('begin', 'review', '--base', self.base, '--spec', 'spec.md')
        self.assertEqual(begun.returncode, 0, begun.stderr)
        self.assertIn('attempt=3/5', begun.stdout)
        token = re.search(r'claim=([a-f0-9]+)', begun.stdout)[1]
        self.assertEqual(self.launch_and_record(token, 'APPROVE').returncode, 0)
        self.assertIn('--resume', (self.root/'args').read_text().splitlines())

    def test_a_round_dispatched_by_0_7_1_is_recorded(self):
        token = self.write_0_7_1_thread(1, 'PENDING', 0)
        header = self.gate('header', 'review').stdout
        for suffix, text in (('last-prompt', header + 'Review.'), ('last-result', 'APPROVE'),
                             ('last-fingerprint', self.fingerprint_0_7_1()), ('last-base', self.base),
                             ('log', '\n## 2026-11-01T00:00:00Z mode=review\n')):
            (self.sd/f'review.{suffix}').write_text(text + '\n')
        recorded = self.gate('record', 'review', 'foreground', token)
        self.assertEqual(recorded.returncode, 0, recorded.stderr)
        self.assertTrue(recorded.stdout.rstrip().endswith('spec_path=spec.md'))

    def test_an_undispatched_0_7_1_claim_is_aborted_and_begun_again(self):
        token = self.write_0_7_1_thread(1, 'PENDING', 0)
        self.prompt = self.gate('header', 'review').stdout + 'Review the candidate.\n'
        refused = self.dispatch()
        self.assertEqual(refused.returncode, 11, refused.stderr)
        self.assertIn('abort the claim and begin again', refused.stderr)
        self.assertIn('ABORTED', self.gate('abort', 'review', 'dispatch-failure', token).stderr)
        begun = self.gate('begin', 'review', '--base', self.base, '--spec', 'spec.md')
        self.assertIn('attempt=1/5', begun.stdout, begun.stderr)

    def test_a_0_7_1_thread_at_its_cap_holds_the_contract(self):
        self.write_0_7_1_thread(5, 'CAP_REACHED', 5)
        second = self.gate('begin', 'second', '--base', self.base, '--spec', 'spec.md')
        self.assertEqual(second.returncode, 10, second.stdout)
        self.assertIn('CONTRACT_EXISTS: thread review', second.stderr)

    def test_state_files_keep_the_0_7_1_format(self):
        self.assertEqual(self.launch_and_record(self.claim(), 'APPROVE').returncode, 0)
        for suffix in ('review-loop', 'candidate', 'review-state', 'approved'):
            text = (self.sd/f'review.{suffix}').read_text()
            self.assertTrue(text.startswith('version=1\n'), suffix)
            for key in ('allowance=', 'launches=', 'last_launch=', 'grants=', 'renewed_from=', 'integration'):
                self.assertNotIn(key, text, suffix)

    def test_refused_dispatch_writes_no_required_state(self):
        self.approve()
        self.begin()
        before = {p.name: p.read_bytes() for p in self.sd.iterdir()}
        (self.root/'args').unlink()
        self.prompt = 'Review without the scope header.\n'
        refused = self.dispatch()
        self.assertEqual(refused.returncode, 14, refused.stderr)
        self.assertFalse((self.root/'args').exists())
        self.assertEqual({p.name: p.read_bytes() for p in self.sd.iterdir()}, before)

    def test_seven_rounds_unicode_marker_and_pinned_cap(self):
        path = 'Документы/План работ.md'
        spec = self.repo/path
        spec.parent.mkdir()
        spec.write_text('Verify acceptance.\n')
        (self.repo/'Словарь').write_text('entry\n')
        self.git('add', '.'); self.git('commit','-qm','Add review spec')
        for n in range(7):
            token = self.claim(spec=path)
            result = self.launch_and_record(token, 'Словарь:1 incorrect\nREQUEST_CHANGES' if n < 6 else 'APPROVE')
            if n < 6:
                self.assertIn('REQUEST_CHANGES', result.stderr)
            else:
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(result.stdout.rstrip().endswith('spec_path='+path))
        loop = (self.sd/'review.review-loop').read_text().splitlines()
        self.assertIn('version=1', loop); self.assertIn('attempts=7', loop)
        for bad in ['0', '8']:
            self.assertEqual(self.gate('begin','review','--base',self.base,'--spec',path,'--cap',bad).returncode,2)

    def test_interrupted_first_claim_is_recoverable(self):
        token = self.claim('--cap','1')
        candidate = self.sd/'review.candidate'
        journal = self.sd/'review.claim-prep'
        # Interrupt publication after the durable journal, before the first loop.
        journal.write_bytes(candidate.read_bytes())
        for suffix in ('candidate', 'review-state', 'review-loop'):
            (self.sd/('review.'+suffix)).unlink()
        token = self.claim()
        self.assertIn('attempts=1\n', (self.sd/'review.review-loop').read_text())
        self.assertEqual(self.launch_and_record(token, 'APPROVE').returncode, 0)
        # An established lifecycle without its loop cannot start a fresh one.
        (self.sd/'review.review-loop').unlink()
        self.assertIn('INVALID_CLAIM_STATE',self.gate('begin','review','--base',self.base,'--spec','spec.md').stderr)

    def test_partial_staging_retains_both_patches(self):
        (self.repo/'subject.py').write_text('VALUE = 3\n');self.git('add','subject.py')
        (self.repo/'subject.py').write_text('VALUE = 2\n')
        p=self.cmd(['python3',SCRIPTS/'repo_snapshot.py','context','--root',self.repo,
                    '--state-rel','.agent-state/codex-cc-triage','--output',self.root/'context','--base-ref','HEAD'])
        self.assertEqual(p.returncode,0,p.stderr)
        context=(self.root/'context').read_text()
        staged,unstaged=context.split('## staged: HEAD to index\n')[1].split('## unstaged: index to worktree\n')
        self.assertIn('+VALUE = 3',staged);self.assertIn('-VALUE = 3',unstaged)
        self.assertIn('+VALUE = 2',unstaged)

    def test_dead_lease_recovery_preserves_history_and_resumes(self):
        self.approve();session=(self.sd/'review.id').read_text();log=(self.sd/'review.log').read_bytes()
        claim=self.begin()
        dead=subprocess.Popen(['true']);dead.wait()
        lease=self.sd/'review.active';lease.mkdir();(lease/'pid').write_text(str(dead.pid)+'\n')
        p=self.gate('abort','review','tool-failure',claim)
        self.assertEqual(p.returncode,10,p.stderr);self.assertIn('ABORTED',p.stderr)
        self.assertEqual((self.sd/'review.id').read_text(),session)
        self.assertEqual((self.sd/'review.log').read_bytes(),log)
        self.approve()
        self.assertEqual((self.sd/'review.id').read_text(),session)
        self.assertEqual(self.gate('check','review').returncode,0)

    def test_capabilities_cached_and_explicit_effort_capability_checked(self):
        help_log=self.root/'help-calls'
        self.env['FAKE_CLAUDE_HELP_LOG']=str(help_log)
        self.assertEqual(self.dispatch().returncode,0)
        self.assertEqual(self.dispatch().returncode,0)
        self.assertEqual(help_log.read_text().splitlines(),['help'])
        self.env['CODEX_CC_TRIAGE_EFFORT']='high'
        p=self.dispatch();self.assertEqual(p.returncode,0,p.stderr)
        self.assertEqual(len(help_log.read_text().splitlines()),2)
        args=(self.root/'args').read_text().splitlines()
        self.assertEqual(args[args.index('--effort')+1],'high')
        self.env['CODEX_CC_TRIAGE_REFRESH_CAPABILITIES']='1'
        self.env['FAKE_CLAUDE_MISSING_FLAG']='--effort'
        self.assertNotEqual(self.dispatch().returncode,0)


    def test_reset_archives_session_and_log_before_clearing(self):
        self.approve()
        session=(self.sd/'review.id').read_bytes()
        log=(self.sd/'review.log').read_bytes()
        p=self.cmd(['bash',SCRIPTS/'claude-thread.sh','new','review'])
        self.assertEqual(p.returncode,0,p.stderr)
        archives=list(self.sd.glob('review.archive.*'))
        self.assertEqual(len(archives),1)
        self.assertTrue(archives[0].is_file())
        with tarfile.open(archives[0]) as archive:
            self.assertEqual(archive.extractfile('review.id').read(),session)
            self.assertEqual(archive.extractfile('review.log').read(),log)
        self.assertFalse((self.sd/'review.id').exists())
        self.assertNotEqual(self.gate('check','review').returncode,0)

    def test_broken_python_is_reported_before_dispatch_changes_state(self):
        self.approve()
        before={p.name:p.read_bytes() for p in self.sd.iterdir()}
        (self.root/'args').unlink()
        interpreter=self.root/'broken-python'
        interpreter.write_text('#!/bin/sh\necho "broken interpreter" >&2\nexit 127\n')
        interpreter.chmod(0o755)
        self.env['CODEX_CC_TRIAGE_PYTHON_BIN']=str(interpreter)
        for args in [('dispatch','review','review',self.base),('reply','review'),
                     ('dispatch','plan','fresh')]:
            with self.subTest(args=args):
                p=self.cmd(['bash',SCRIPTS/'claude-thread.sh',*args],self.prompt)
                self.assertEqual(p.returncode,9,p.stderr)
                self.assertIn('Python 3.8 or newer',p.stderr)
                self.assertFalse((self.root/'args').exists())
                self.assertEqual({p.name:p.read_bytes() for p in self.sd.iterdir()},before)
        self.assertEqual(self.cmd(['bash',SCRIPTS/'claude-thread.sh','status']).returncode,0)
        self.assertEqual(self.cmd(['bash',SCRIPTS/'claude-thread.sh','new','review']).returncode,0)

    def test_first_dispatch_with_missing_python_creates_no_state(self):
        self.env['CODEX_CC_TRIAGE_PYTHON_BIN']=str(self.root/'missing-python')
        p=self.dispatch()
        self.assertEqual(p.returncode,9,p.stderr)
        self.assertFalse(self.sd.exists())
        self.assertFalse((self.repo/'.agent-state').exists())
        self.assertFalse((self.root/'args').exists())

    def test_archived_only_thread_is_visible_without_modifying_history(self):
        self.approve()
        self.assertEqual(self.cmd(['bash',SCRIPTS/'claude-thread.sh','new','review']).returncode,0)
        archives=list(self.sd.glob('review.archive.*'))
        self.assertEqual(len(archives),1)
        before={p.name:p.read_bytes() for p in self.sd.iterdir()}
        for args in [('status',),('status','review')]:
            p=self.cmd(['bash',SCRIPTS/'claude-thread.sh',*args])
            self.assertEqual(p.returncode,0,p.stderr)
            self.assertIn(f'Archives: 1 file(s), {archives[0].stat().st_size} bytes',p.stdout)
            self.assertIn(str(self.sd),p.stdout)
            self.assertEqual({p.name:p.read_bytes() for p in self.sd.iterdir()},before)
        self.assertEqual(self.cmd(['bash',SCRIPTS/'claude-thread.sh','status','absent']).returncode,6)

    def test_corrupt_claim_can_recover_from_intact_snapshot_without_reset(self):
        claim=self.begin()
        candidate=self.sd/'review.candidate'; saved=candidate.read_text()
        loop=(self.sd/'review.review-loop').read_bytes()
        candidate.write_text(saved.replace(claim,'invalid-token'))
        p=self.gate('record','review','foreground',claim)
        self.assertEqual(p.returncode,10,p.stderr)
        self.assertIn('INVALID_CLAIM_STATE',p.stderr)
        self.assertEqual((self.sd/'review.review-loop').read_bytes(),loop)
        candidate.write_text(saved)
        self.assertEqual(self.dispatch().returncode,0)
        self.assertEqual(self.gate('record','review','foreground',claim).returncode,0)
        self.assertEqual(self.gate('check','review').returncode,0)
        # Recording adds the reviewed commit without changing the restored contract or budget.
        before = dict(line.split('=', 1) for line in loop.decode().splitlines())
        after = dict(line.split('=', 1) for line in (self.sd/'review.review-loop').read_text().splitlines())
        self.assertEqual(after, {**before, 'reviewed': self.head, 'timestamp': after['timestamp']})

    def test_cap_refusal_keeps_the_approval_until_the_candidate_changes(self):
        self.assertEqual(self.launch_and_record(self.claim('--cap', '1'), 'APPROVE').returncode, 0)
        marker = self.gate('check', 'review').stdout
        again = self.gate('begin', 'review', '--base', self.base, '--spec', 'spec.md')
        self.assertEqual(again.returncode, 10, again.stdout)
        self.assertIn('CAP_REACHED', again.stderr)
        self.assertEqual(self.gate('check', 'review').stdout, marker)
        (self.repo/'scratch.txt').write_text('untracked\n')
        covered = self.gate('renew', 'review', '--by', 'user')
        self.assertEqual(covered.returncode, 10, covered.stdout)
        self.assertIn('RENEW_REFUSED', covered.stderr)
        (self.repo/'scratch.txt').unlink()
        self.assertEqual(self.gate('check', 'review').stdout, marker)
        (self.repo/'subject.py').write_text('VALUE = 1\n# note\n'); self.git('commit', '-qam', 'outdate the approval')
        self.assertIn('CAP_REACHED', self.gate('begin', 'review', '--base', self.base, '--spec', 'spec.md').stderr)
        renewed = self.gate('renew', 'review', '--by', 'user')
        self.assertEqual(renewed.returncode, 0, renewed.stderr)
        self.assertEqual(self.launch_and_record(self.claim(), 'APPROVE').returncode, 0)

    def test_renew_grants_only_the_authorized_rounds(self):
        changes = 'subject.py:1 fix\nREQUEST_CHANGES'
        for _ in range(3):
            result = self.launch_and_record(self.claim('--cap', '3'), changes)
        self.assertIn('CAP_REACHED', result.stderr)
        for bad in (('--rounds', '0'), ('--rounds', '8'), ('--rounds', 'x'), ('--rounds',), ('--rounds', '1', '--rounds', '2')):
            self.assertEqual(self.gate('renew', 'review', '--by', 'user', *bad).returncode, 2, bad)
        self.assertEqual(self.gate('renew', 'review', '--rounds', '1').returncode, 2)
        renewed = self.gate('renew', 'review', '--by', 'user', '--rounds', '2')
        self.assertEqual(renewed.stdout, 'RENEWED thread=review attempts=1/3 authorized_by=user\n', renewed.stderr)
        self.assertNotIn('CAP_REACHED', self.launch_and_record(self.claim(), changes).stderr)
        self.assertIn('CAP_REACHED', self.launch_and_record(self.claim(), changes).stderr)

    def test_a_second_thread_cannot_open_the_same_contract(self):
        docs = self.repo/'docs'; docs.mkdir(); (docs/'plan.md').write_text('Plan\n')
        self.git('add', 'docs'); self.git('commit', '-qm', 'plan')
        begin = ('--base', self.base, '--spec')
        self.assertEqual(self.gate('begin', 'first', *begin, 'docs/plan.md').returncode, 0)
        for spec in ('docs/plan.md', 'docs/./plan.md'):
            second = self.gate('begin', 'second', *begin, spec)
            self.assertEqual(second.returncode, 10, second.stdout)
            self.assertIn('CONTRACT_EXISTS: thread first', second.stderr)
            self.assertEqual(self.gate('mode', 'second').stdout, 'advisory\n')
        self.assertEqual(self.gate('begin', 'other-spec', *begin, 'spec.md').returncode, 0)

    def test_a_sibling_branch_reviews_the_same_contract_on_its_own_thread(self):
        self.approve()
        marker = self.gate('check', 'review').stdout
        self.git('switch', '-qc', 'feat-b', self.base)
        (self.repo/'subject.py').write_text('VALUE = 3\n'); self.git('commit', '-qam', 'sibling')
        begin = ('begin', 'sibling', '--base', self.base, '--spec', 'spec.md')
        sibling = self.gate(*begin)
        self.assertEqual(sibling.returncode, 0, sibling.stderr)
        self.git('switch', '-q', 'main')
        self.assertEqual(self.gate('check', 'review').stdout, marker)
        (self.repo/'subject.py').write_text('VALUE = 4\n'); self.git('commit', '-qam', 'follow up')
        renamed = self.gate('begin', 'renamed', *begin[2:])
        self.assertEqual(renamed.returncode, 10, renamed.stdout)
        self.assertIn('CONTRACT_EXISTS: thread review', renamed.stderr)

    def test_concurrent_threads_never_both_hold_one_contract(self):
        begin = ('--base', self.base, '--spec', 'spec.md')
        for _ in range(5):
            subprocess.run(['rm', '-rf', str(self.repo/'.git/codex-cc-triage')], check=True)
            results = self.together(('begin', 'first', *begin), ('begin', 'second', *begin))
            self.assertIn([rc for rc, _, _ in results], ([0, 10], [10, 10]), results)
            self.assertIn('CONTRACT_EXISTS', results[1][2])

    def test_an_empty_range_is_refused(self):
        empty = self.gate('begin', 'review', '--base', self.head, '--spec', 'spec.md')
        self.assertEqual(empty.returncode, 2, empty.stdout)
        self.assertIn('nothing to review', empty.stderr)
        self.assertEqual(self.gate('mode', 'review').stdout, 'advisory\n')

    def test_runtime_failures_are_reported_as_such(self):
        for name, value in (('CODEX_CC_TRIAGE_PYTHON_BIN', str(self.root/'missing-python')),
                            ('CODEX_CC_TRIAGE_CONTEXT_LIMIT', '5M')):
            self.env[name] = value
            begun = self.gate('begin', 'review', '--base', self.base, '--spec', 'spec.md')
            self.assertEqual(begun.returncode, 7, begun.stderr)
            self.assertIn(value, begun.stderr)
            del self.env[name]
        self.approve()
        self.env['CODEX_CC_TRIAGE_PYTHON_BIN'] = str(self.root/'missing-python')
        checked = self.gate('check', 'review')
        self.assertEqual(checked.returncode, 0, checked.stderr)

    def test_unwritable_state_is_a_state_failure(self):
        common = self.repo/'.git'
        common.chmod(0o555); self.addCleanup(common.chmod, 0o755)
        begun = self.gate('begin', 'review', '--base', self.base, '--spec', 'spec.md')
        self.assertEqual(begun.returncode, 7, begun.stderr)

    def test_review_covers_the_commit_under_any_branch_name(self):
        claim = self.begin()
        self.git('branch', '-m', 'renamed')
        self.assertEqual(self.dispatch().returncode, 0)
        self.git('switch', '-q', '--detach')
        recorded = self.gate('record', 'review', 'foreground', claim)
        self.assertEqual(recorded.returncode, 0, recorded.stderr)
        self.git('switch', '-qc', 'another')
        self.assertEqual(self.gate('check', 'review').stdout, recorded.stdout)

    def test_dollar_cap_continues_on_the_same_claim(self):
        claim = self.claim('--cap', '1')
        self.env['FAKE_CLAUDE_BUDGET_ERROR'] = '1'
        self.assertEqual(self.dispatch().returncode, 3)
        del self.env['FAKE_CLAUDE_BUDGET_ERROR']
        self.assertEqual(self.launch_and_record(claim, 'APPROVE').returncode, 0)
        self.assertIn('--resume', (self.root/'args').read_text().splitlines())

    def test_a_lost_claim_token_is_recoverable(self):
        claim = self.begin()
        pending = self.gate('begin', 'review', '--base', self.base, '--spec', 'spec.md')
        path = re.search(r'claim_token line of (.+)$', pending.stderr, re.M)[1]
        self.assertIn(f'claim_token={claim}\n', Path(path).read_text())

    def driver(self, *args, prompt=None):
        return self.cmd(['bash', SCRIPTS/'claude-thread.sh', *args], prompt)

    def test_begin_leaves_an_unrelated_advisory_conversation_alone(self):
        self.other = self.head; self.head = self.commit('VALUE = 8\n')
        self.assertEqual(self.driver('dispatch', 'plan', 'planned', prompt='Plan.').returncode, 0)
        self.assertEqual(self.driver('dispatch', 'review', 'elsewhere', self.other, prompt='Review.').returncode, 0)
        for thread in ('planned', 'elsewhere'):
            refused = self.gate('begin', thread, '--base', self.base, '--spec', 'spec.md')
            self.assertEqual(refused.returncode, 10, refused.stdout)
            self.assertIn('use a new name', refused.stderr)
            self.assertEqual(self.driver('reply', thread, prompt='More.').returncode, 0)
        self.assertEqual(self.driver('dispatch', 'review', 'review', self.base, prompt='Review.').returncode, 0)
        self.assertEqual(self.launch_and_record(self.claim(), 'APPROVE').returncode, 0)

    def test_a_changed_checkout_keeps_the_verdict(self):
        claim = self.begin(); self.assertEqual(self.dispatch().returncode, 0)
        stray = self.repo/'stray.txt'; stray.write_text('log\n')
        recorded = self.gate('record', 'review', 'foreground', claim)
        self.assertEqual(recorded.returncode, 11, recorded.stderr)
        self.assertIn('APPROVAL_KEPT', recorded.stderr)
        stray.unlink()
        self.assertEqual(self.gate('check', 'review').returncode, 0)
        claim = self.begin(); self.assertEqual(self.dispatch().returncode, 0)
        self.git('commit', '-q', '--allow-empty', '-m', 'early')
        self.assertIn(self.head, self.gate('record', 'review', 'foreground', claim).stderr)
        self.git('switch', '-q', '--detach', self.head)
        self.assertEqual(self.gate('check', 'review').returncode, 0)

    def test_a_second_dispatch_cannot_replace_a_finished_result(self):
        claim = self.begin(); self.assertEqual(self.dispatch().returncode, 0)
        again = self.dispatch()
        self.assertEqual(again.returncode, 10, again.stdout)
        self.assertIn('ROUND_COMPLETED', again.stderr)
        self.assertEqual((self.root/'args').read_text().splitlines().count('-p'), 1)
        self.assertEqual(self.gate('record', 'review', 'foreground', claim).returncode, 0)

    def test_an_ownerless_lease_blocks_only_while_it_is_fresh(self):
        claim = self.begin()
        lease = self.sd/'review.active'; lease.mkdir()
        fresh = self.gate('abort', 'review', 'tool-failure', claim)
        self.assertIn('dispatch is active', fresh.stderr)
        os.utime(lease, (946684800, 946684800))
        self.assertIn('ABORTED', self.gate('abort', 'review', 'tool-failure', claim).stderr)

    def test_required_prompt_states_the_verdict_line(self):
        rule = 'End with one line containing only APPROVE or REQUEST_CHANGES, without formatting. Write that line once.'
        self.assertEqual(self.launch_and_record(self.claim(), 'Fine.\nAPPROVE  \n').returncode, 0)
        self.assertTrue((self.root/'prompt').read_text().endswith(rule))
        self.assertEqual(self.driver('dispatch', 'ask', 'aside', prompt='Why?').returncode, 0)
        self.assertNotIn(rule, (self.root/'prompt').read_text())

    def test_mutating_reviewer_never_publishes_a_completed_result(self):
        claim=self.begin()
        self.env.update(FAKE_CLAUDE_MUTATE='1',FAKE_CLAUDE_PROJECT_DIR=str(self.repo))
        p=self.dispatch()
        self.assertEqual(p.returncode,5,p.stderr)
        self.assertFalse((self.sd/'review.last-result').exists())
        self.assertFalse((self.sd/'review.last-fingerprint').exists())
        self.assertNotEqual(self.gate('check','review').returncode,0)
        (self.repo/'mutable.txt').unlink()
        p=self.gate('abort','review','tool-failure',claim)
        self.assertEqual(p.returncode,10,p.stderr)
        self.assertIn('ABORTED',p.stderr)

    def commit(self, text):
        (self.repo/'subject.py').write_text(text); self.git('commit', '-qam', text.strip())
        return self.git('rev-parse', 'HEAD').stdout.strip()

    def again(self, *flags):
        return self.gate('begin', 'review', '--base', self.base, '--spec', 'spec.md', *flags)

    def stub(self, name, body):
        path = self.root/name; path.write_text('#!/bin/sh\n' + body); path.chmod(0o755)
        return path

    def shim(self, tool, body):
        directory = self.root/'shims'; directory.mkdir(exist_ok=True)
        path = directory/tool; path.write_text('#!/bin/sh\n' + body); path.chmod(0o755)
        self.env['PATH'] = f"{directory}:{os.environ['PATH']}"
        self.addCleanup(self.env.update, PATH=os.environ['PATH'])

    def test_an_approval_outlives_rounds_without_a_verdict(self):
        self.approve()
        marker = self.gate('check', 'review').stdout
        self.assertEqual(self.gate('abort', 'review', 'timeout', self.begin()).returncode, 10)
        self.assertEqual(self.gate('check', 'review').stdout, marker)
        self.commit('VALUE = 5\n')
        claim = self.begin()
        self.git('switch', '-q', '--detach', self.head)
        self.assertEqual(self.gate('check', 'review').stdout, marker)
        self.git('switch', '-q', 'main')
        self.assertIn('ABORTED', self.gate('abort', 'review', 'timeout', claim).stderr)
        changes = 'subject.py:1 fix\nREQUEST_CHANGES'
        for _ in range(2):
            stopped = self.launch_and_record(self.claim(), changes)
        self.assertIn('CAP_REACHED', stopped.stderr)
        self.assertEqual(self.gate('renew', 'review', '--by', 'user').returncode, 0)
        self.git('switch', '-q', '--detach', self.head)
        self.assertEqual(self.gate('check', 'review').stdout, marker)

    def test_an_answer_withdraws_only_the_approval_of_its_commit(self):
        self.approve()
        marker = self.gate('check', 'review').stdout
        self.env['FAKE_CLAUDE_FAIL'] = '1'
        claim = self.begin()
        self.assertEqual(self.dispatch().returncode, 3)
        del self.env['FAKE_CLAUDE_FAIL']
        self.assertIn('ABORTED', self.gate('abort', 'review', 'dispatch-failure', claim).stderr)
        self.assertEqual(self.gate('check', 'review').stdout, marker)
        self.commit('VALUE = 9\n')
        self.assertEqual(self.launch_and_record(self.claim(), 'subject.py:1 fix\nREQUEST_CHANGES').returncode, 10)
        self.git('switch', '-q', '--detach', self.head)
        self.assertEqual(self.gate('check', 'review').stdout, marker)

    def test_an_unrecorded_answer_withdraws_the_approval(self):
        self.approve()
        self.begin()
        self.env['FAKE_CLAUDE_RESULT'] = 'REQUEST_CHANGES'
        self.assertEqual(self.dispatch().returncode, 0)
        self.assertIn('NO_APPROVAL', self.gate('check', 'review').stderr)

    def test_an_unsaved_answer_withdraws_the_approval(self):
        self.approve()
        claim = self.begin()
        self.env['FAKE_CLAUDE_RESULT'] = 'REQUEST_CHANGES'
        self.shim('mv', 'case "$*" in *review.last-result) exit 1 ;; esac\nexec /bin/mv "$@"\n')
        self.assertEqual(self.dispatch().returncode, 7)
        self.assertIn('ABORTED', self.gate('abort', 'review', 'tool-failure', claim).stderr)
        self.assertIn('NO_APPROVAL', self.gate('check', 'review').stderr)

    def test_a_malformed_verdict_withdraws_the_approval(self):
        self.approve()
        self.assertIn('NO_DECISION', self.launch_and_record(self.claim(), '**REQUEST_CHANGES**').stderr)
        self.assertIn('NO_APPROVAL', self.gate('check', 'review').stderr)
        self.assertEqual(self.launch_and_record(self.claim(), 'APPROVE').returncode, 0)

    def test_an_answer_before_a_timeout_withdraws_the_approval(self):
        self.approve()
        fake = self.env['CODEX_CC_TRIAGE_CLAUDE_BIN']
        self.env['CODEX_CC_TRIAGE_CLAUDE_BIN'] = str(self.stub('slow-claude',
            f'"{fake}" "$@"; rc=$?\n[ "$1" != -p ] || sleep 60\nexit $rc\n'))
        self.env.update(CODEX_CC_TRIAGE_TIMEOUT_SECONDS='4', FAKE_CLAUDE_RESULT='REQUEST_CHANGES')
        claim = self.begin()
        stopped = self.dispatch()
        self.assertEqual(stopped.returncode, 3, stopped.stderr)
        self.assertIn('timed out', stopped.stderr)
        self.assertIn('ABORTED', self.gate('abort', 'review', 'timeout', claim).stderr)
        self.assertIn('NO_APPROVAL', self.gate('check', 'review').stderr)

    def test_a_timeout_without_an_answer_keeps_the_approval(self):
        self.approve()
        marker = self.gate('check', 'review').stdout
        self.env.update(CODEX_CC_TRIAGE_TIMEOUT_SECONDS='4', FAKE_CLAUDE_SLEEP_SECONDS='60')
        claim = self.begin()
        self.assertEqual(self.dispatch().returncode, 3)
        self.assertIn('ABORTED', self.gate('abort', 'review', 'timeout', claim).stderr)
        self.assertEqual(self.gate('check', 'review').stdout, marker)

    def signalled_dispatch(self, signum, group):
        (self.root/'prompt').unlink(missing_ok=True)
        worker = subprocess.Popen(['bash', str(SCRIPTS/'claude-thread.sh'), 'dispatch', 'review', 'review', self.base],
                                  cwd=self.repo, env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, start_new_session=True)
        self.addCleanup(lambda: worker.poll() is None and worker.kill())
        worker.stdin.write(self.prompt); worker.stdin.close(); worker.stdin = None
        for _ in range(400):
            if (self.root/'prompt').exists(): break
            time.sleep(0.05)
        started = time.monotonic()
        (os.killpg if group else os.kill)(worker.pid, signum)
        out, err = worker.communicate(timeout=60)
        return worker.returncode, out, err, time.monotonic() - started

    def test_a_signal_to_the_driver_alone_keeps_the_answer(self):
        for signum in (signal.SIGTERM, signal.SIGINT):
            with self.subTest(signum=signum):
                self.env.update(FAKE_CLAUDE_RESULT='APPROVE'); self.approve()
                self.env.update(FAKE_CLAUDE_RESULT='subject.py:1 fix\nREQUEST_CHANGES', FAKE_CLAUDE_SLEEP_SECONDS='3')
                claim = self.begin()
                code, out, err, _ = self.signalled_dispatch(signum, group=False)
                del self.env['FAKE_CLAUDE_SLEEP_SECONDS']
                self.assertEqual(code, 0, err)
                self.assertIn('REQUEST_CHANGES', out)
                self.assertIn('NO_APPROVAL', self.gate('check', 'review').stderr)
                self.assertIn('REQUEST_CHANGES', self.gate('record', 'review', 'foreground', claim).stderr)
                self.driver('new', 'review')

    def test_a_signal_to_the_group_stops_claude(self):
        self.begin()
        self.env['FAKE_CLAUDE_SLEEP_SECONDS'] = '40'
        code, out, _, seconds = self.signalled_dispatch(signal.SIGTERM, group=True)
        self.assertNotEqual(code, 0); self.assertEqual(out, '')
        self.assertLess(seconds, 20)

    def test_a_required_round_covers_an_empty_net_diff(self):
        (self.repo/'subject.py').write_text('VALUE = 1\n'); self.git('commit', '-qam', 'revert')
        self.assertEqual(self.launch_and_record(self.claim(), 'APPROVE').returncode, 0)

    def test_a_different_cap_is_answered_with_the_current_one(self):
        self.launch_and_record(self.claim('--cap', '1'), 'subject.py:1 fix\nREQUEST_CHANGES')
        self.assertEqual(self.gate('renew', 'review', '--by', 'user', '--rounds', '3').returncode, 0)
        refused = self.again('--cap', '1')
        self.assertEqual(refused.returncode, 10, refused.stdout)
        self.assertIn('the cap of this thread is 3', refused.stderr)
        self.assertNotIn('reset', refused.stderr)

    def test_renew_may_exceed_the_pinned_cap(self):
        changes = 'subject.py:1 fix\nREQUEST_CHANGES'
        self.launch_and_record(self.claim('--cap', '1'), changes)
        self.assertEqual(self.gate('renew', 'review', '--by', 'user', '--rounds', '8').returncode, 2)
        renewed = self.gate('renew', 'review', '--by', 'user', '--rounds', '3')
        self.assertEqual(renewed.returncode, 0, renewed.stderr)
        loop = dict(line.split('=', 1) for line in (self.sd/'review.review-loop').read_text().splitlines())
        self.assertEqual(int(loop['cap']) - int(loop['attempts']), 3)
        for left in (2, 1, 0):
            result = self.launch_and_record(self.claim(), changes)
            self.assertEqual('CAP_REACHED' in result.stderr, left == 0, result.stderr)

    def test_check_needs_no_lock_and_no_write_access(self):
        self.approve()
        marker = self.gate('check', 'review').stdout
        holder = self.live_process()
        for lock, owner in (('review-lock', 'owner'), ('active', 'pid')):
            path = self.sd/f'review.{lock}'; path.mkdir(); (path/owner).write_text(f'{holder.pid}\n')
        for suffix in ('candidate', 'review-state', 'log', 'last-base'):
            (self.sd/f'review.{suffix}').unlink()
        self.sd.chmod(0o555); self.addCleanup(self.sd.chmod, 0o755)
        checked = self.gate('check', 'review')
        self.assertEqual(checked.stdout, marker, checked.stderr)

    @unittest.skipIf(os.geteuid() == 0, 'root ignores the mode bits')
    def test_read_only_state_is_named(self):
        self.approve()
        self.sd.chmod(0o555); self.addCleanup(self.sd.chmod, 0o755)
        for result in (self.again(), self.driver('dispatch', 'ask', 'aside', prompt='Why?')):
            self.assertEqual(result.returncode, 7, result.stderr)
            self.assertIn('cannot write state in', result.stderr)

    def test_begin_replaces_a_claim_that_was_never_published(self):
        self.launch_and_record(self.claim(), 'subject.py:1 fix\nREQUEST_CHANGES')
        self.begin_output = self.again().stdout
        self.assertIn('attempt=2/7', self.begin_output)
        (self.sd/'review.claim-prep').write_bytes((self.sd/'review.candidate').read_bytes())
        self.head = self.commit('VALUE = 6\n')
        replaced = self.again()
        self.assertEqual(replaced.returncode, 0, replaced.stderr)
        self.assertIn('attempt=2/7', replaced.stdout)
        self.assertIn(f'head={self.head}', replaced.stdout)
        token = re.search(r'claim=([a-f0-9]+)', replaced.stdout)[1]
        self.assertEqual(self.launch_and_record(token, 'APPROVE').returncode, 0)

    def test_an_interrupted_abort_can_be_finished(self):
        claim = self.begin()
        loop = self.sd/'review.review-loop'
        loop.write_text(loop.read_text().replace('attempts=1\n', 'attempts=0\n'))
        self.assertIn('finish the interrupted abort', self.dispatch().stderr)
        self.assertFalse((self.root/'args').exists())
        self.assertIn('ABORTED', self.gate('abort', 'review', 'timeout', claim).stderr)
        self.assertIn('attempts=0\n', loop.read_text())
        self.assertIn('attempt=1/', self.again().stdout)

    def test_an_interrupted_renewal_preserves_the_authorized_attempt(self):
        token = self.claim('--cap', '1')
        self.assertIn('CAP_REACHED', self.launch_and_record(token, 'subject.py:1 fix\nREQUEST_CHANGES').stderr)
        self.shim('mv', 'case "$*" in *review.review-state) exit 1 ;; esac\nexec /bin/mv "$@"\n')
        self.assertEqual(self.gate('renew', 'review', '--by', 'owner').returncode, 7)
        self.env['PATH'] = os.environ['PATH']
        self.assertIn('attempt=1/1', self.again().stdout)

    def test_pasted_findings_can_be_classified_without_a_diff(self):
        prompt = 'Classify this finding against the code: subject.py:1 contradicts spec.md:1.'
        result = self.cmd(['bash', SCRIPTS/'claude-thread.sh', 'dispatch', 'ask', 'classify'], prompt)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(prompt, (self.root/'prompt').read_text())
        self.assertEqual(self.gate('check', 'classify').returncode, 10)

    def test_verdict_must_follow_the_last_fence(self):
        p = self.launch_and_record(self.claim(), 'APPROVE\n```text\nREQUEST_CHANGES\n```')
        self.assertIn('NO_DECISION', p.stderr)
        self.assertEqual(self.gate('check', 'review').returncode, 10)

    def test_relative_project_dir_survives_nested_calls(self):
        self.env['CODEX_CC_TRIAGE_PROJECT_DIR'] = 'subdir'
        (self.repo/'subdir').mkdir()
        self.approve()
        self.assertEqual(self.gate('check', 'review').returncode, 0)

    def test_a_failed_approval_write_keeps_the_claim(self):
        claim = self.begin(); self.assertEqual(self.dispatch().returncode, 0)
        self.shim('mv', 'case "$*" in *review.approved) exit 1 ;; esac\nexec /bin/mv "$@"\n')
        self.assertEqual(self.gate('record', 'review', 'foreground', claim).returncode, 7)
        self.env['PATH'] = os.environ['PATH']
        self.assertEqual(self.gate('record', 'review', 'foreground', claim).returncode, 0)

    @unittest.skipIf(os.geteuid() == 0, 'root ignores the mode bits')
    def test_a_failed_log_write_keeps_the_answer_and_the_round(self):
        self.approve()
        claim = self.begin()
        (self.sd/'review.log').chmod(0o400)
        failed = self.dispatch()
        self.assertEqual(failed.returncode, 7, failed.stderr)
        self.assertIn('APPROVE', failed.stdout)
        self.assertEqual(self.gate('record', 'review', 'foreground', claim).returncode, 0)

    def test_a_failed_fingerprint_is_not_a_changed_repository(self):
        self.env['CODEX_CC_TRIAGE_PYTHON_BIN'] = str(self.stub('python-stub',
            f'if [ "$2" = fingerprint ] && [ -e "{self.root}/prompt" ]; then echo "fingerprint broke" >&2; exit 1; fi\n'
            'exec python3 "$@"\n'))
        advisory = self.driver('dispatch', 'ask', 'aside', prompt='Why?')
        self.assertEqual(advisory.returncode, 0, advisory.stderr)
        self.assertIn('APPROVE', advisory.stdout)
        self.assertNotIn('repository changed', advisory.stderr)
        (self.root/'prompt').unlink()
        self.begin()
        required = self.dispatch()
        self.assertEqual(required.returncode, 7, required.stderr)
        self.assertIn('fingerprint broke', required.stderr)
        self.assertNotIn('repository changed', required.stderr)
        self.assertFalse((self.sd/'review.last-result').exists())

    def test_a_refused_round_still_shows_the_answer_and_keeps_the_session(self):
        claim = self.begin()
        self.env.update(FAKE_CLAUDE_MUTATE='1', FAKE_CLAUDE_PROJECT_DIR=str(self.repo),
                        FAKE_CLAUDE_RESULT='subject.py:1 fix\nREQUEST_CHANGES')
        refused = self.dispatch()
        self.assertEqual(refused.returncode, 5, refused.stderr)
        self.assertIn('subject.py:1 fix', refused.stdout)
        del self.env['FAKE_CLAUDE_MUTATE']
        (self.repo/'mutable.txt').unlink()
        self.assertEqual(self.launch_and_record(claim, 'APPROVE').returncode, 0)
        self.assertIn('--resume', (self.root/'args').read_text().splitlines())

    def test_an_advisory_call_on_a_required_thread_is_sent_elsewhere(self):
        self.begin()
        for prompt, code in (('Just asking.\n', 14),):
            refused = self.driver('dispatch', 'review', 'review', self.base, prompt=prompt)
            self.assertEqual(refused.returncode, code, refused.stderr)
            self.assertIn('another thread name', refused.stderr)
        self.launch_and_record(re.search(r'claim_token=(\w+)', (self.sd/'review.candidate').read_text())[1], 'APPROVE')
        refused = self.driver('reply', 'review', prompt='Just asking.\n')
        self.assertEqual(refused.returncode, 10, refused.stderr)
        self.assertIn('another thread name', refused.stderr)

    def test_a_claim_published_during_an_advisory_start_stops_the_call(self):
        pause = self.stub('python-pause', f'if [ "$2" = fingerprint ]; then : > "{self.root}/paused"\n'
                          f'while [ ! -e "{self.root}/go" ]; do sleep 0.05; done; fi\nexec python3 "$@"\n')
        begin = subprocess.Popen(['bash', str(SCRIPTS/'review-state.sh'), 'begin', 'review', '--base', self.base,
                                  '--spec', 'spec.md'], cwd=self.repo, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 env={**self.env, 'CODEX_CC_TRIAGE_PYTHON_BIN': str(pause)}, text=True)
        self.addCleanup(lambda: begin.poll() is None and begin.kill())
        for _ in range(400):
            if (self.root/'paused').exists(): break
            time.sleep(0.05)
        ask = subprocess.Popen(['bash', str(SCRIPTS/'claude-thread.sh'), 'dispatch', 'ask', 'review'], cwd=self.repo,
                               env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        ask.stdin.write('Why?'); ask.stdin.close(); ask.stdin = None
        for _ in range(400):
            if (self.sd/'review.active').exists(): break
            time.sleep(0.05)
        (self.root/'go').touch()
        _, begin_error = begin.communicate(timeout=30)
        self.assertEqual(begin.returncode, 0, begin_error)
        _, error = ask.communicate(timeout=30)
        self.assertEqual(ask.returncode, 10, error)
        self.assertFalse((self.root/'prompt').exists())

    def context(self, *options):
        built = self.cmd(['python3', SCRIPTS/'repo_snapshot.py', 'context', '--root', self.repo, '--state-rel',
                          '.agent-state/codex-cc-triage', '--output', self.root/'context', '--base-ref', self.base, *options])
        self.assertEqual(built.returncode, 0, built.stderr)
        return (self.root/'context').read_text()

    def test_the_snapshot_shows_ignored_submodules_and_plain_paths(self):
        self.git('config', 'color.ui', 'always'); self.git('config', 'color.diff', 'always')
        self.git('config', 'diff.ignoreSubmodules', 'all')
        (self.repo/'.gitmodules').write_text('[submodule "dep"]\n\tpath = dep\n\turl = ./dep\n\tignore = all\n')
        (self.repo/'План.md').write_text('text\n'); (self.repo/'dep').mkdir()
        self.git('add', '.gitmodules', 'План.md')
        self.git('update-index', '--add', '--cacheinfo', f'160000,{self.base},dep')
        self.git('commit', '-qm', 'pin the dependency')
        text = self.context()
        self.assertIn('A\tdep\n', text); self.assertIn(f'+Subproject commit {self.base}', text)
        self.assertIn('A\tПлан.md\n', text); self.assertIn('+++ b/План.md', text)
        self.assertNotIn('\x1b[', text)

    def test_empty_limit_variables_mean_the_defaults(self):
        self.env.update(CODEX_CC_TRIAGE_CONTEXT_LIMIT='', CODEX_CC_TRIAGE_FILE_LIMIT='')
        self.context()

    def test_a_malformed_session_id_never_reaches_the_command_line(self):
        self.assertEqual(self.driver('dispatch', 'ask', 'aside', prompt='Why?').returncode, 0)
        (self.root/'args').unlink()
        (self.sd/'aside.id').write_text('--add-dir=/\n')
        refused = self.driver('reply', 'aside', prompt='More.')
        self.assertEqual(refused.returncode, 6, refused.stderr)
        self.assertIn('claude-thread.sh new aside', refused.stderr)
        self.assertFalse((self.root/'args').exists())

    def test_an_empty_advisory_review_is_refused_before_the_call(self):
        refused = self.driver('dispatch', 'review', 'whole', self.head, prompt='Review everything.')
        self.assertEqual(refused.returncode, 2, refused.stderr)
        self.assertIn('dispatch ask', refused.stderr)
        self.assertFalse((self.root/'args').exists())

    def test_committed_state_files_are_never_read(self):
        self.approve()
        planted = self.repo/'.agent-state/codex-cc-triage'
        for path in self.sd.glob('review.*'):
            if path.is_file(): (planted/path.name).write_bytes(path.read_bytes())
        subprocess.run(['rm', '-rf', str(self.repo/'.git/codex-cc-triage')], check=True)
        self.assertIn('NO_APPROVAL', self.gate('check', 'review').stderr)
        self.git('add', '-f', '.agent-state'); self.git('commit', '-qm', 'plant state')
        begun = self.gate('begin', 'other', '--base', self.base, '--spec', 'spec.md')
        self.assertEqual(begun.returncode, 13, begun.stderr)
        self.assertIn('.agent-state/codex-cc-triage is tracked', begun.stderr)
        self.git('reset', '-q', '--hard', self.head)
        self.assertIn('NO_APPROVAL', self.gate('check', 'review').stderr)
        self.assertEqual(self.gate('mode', 'review').stdout, 'advisory\n')

    def test_a_git_failure_is_not_a_dirty_candidate(self):
        self.shim('git', 'case "$1" in status) echo "status broke" >&2; exit 128 ;; esac\n'
                  f'exec {shutil.which("git")} "$@"\n')
        begun = self.again()
        self.assertEqual(begun.returncode, 7, begun.stderr)
        self.assertIn('status broke', begun.stderr)

    def test_a_name_needs_a_label_on_the_default_branch(self):
        self.git('branch', '-m', 'trunk')
        self.git('update-ref', 'refs/remotes/origin/trunk', 'trunk')
        self.git('symbolic-ref', 'refs/remotes/origin/HEAD', 'refs/remotes/origin/trunk')
        self.assertEqual(self.driver('name', 'review').returncode, 2)
        self.git('switch', '-qc', 'feature')
        self.assertEqual(self.driver('name', 'review').returncode, 0)

    def test_the_contract_guard_reads_unpublished_claims_and_compares_the_base(self):
        self.approve()
        base = self.head; self.commit('VALUE = 7\n')
        later = self.gate('begin', 'later', '--base', base, '--spec', 'spec.md')
        self.assertEqual(later.returncode, 0, later.stderr)
        journal = self.sd/'later.claim-prep'
        journal.write_bytes((self.sd/'later.candidate').read_bytes())
        for suffix in ('candidate', 'review-state', 'review-loop'): (self.sd/f'later.{suffix}').unlink()
        second = self.gate('begin', 'second', '--base', base, '--spec', 'spec.md')
        self.assertEqual(second.returncode, 10, second.stdout)
        self.assertIn('CONTRACT_EXISTS: thread later', second.stderr)
        self.assertIn('retry', second.stderr)

    def test_the_claim_journal_is_written_before_the_contract_check(self):
        self.shim('mv', f'/bin/mv "$@" || exit $?\ncase "$*" in *first.claim-prep) [ -e "{self.root}/seen" ] || {{\n'
                  f': > "{self.root}/seen"; bash "{SCRIPTS}/review-state.sh" begin second --base {self.base} --spec spec.md '
                  f'> "{self.root}/second" 2>&1; }} ;; esac\n')
        self.gate('begin', 'first', '--base', self.base, '--spec', 'spec.md')
        self.assertIn('CONTRACT_EXISTS: thread first', (self.root/'second').read_text())

    def test_a_dollar_cap_stop_can_be_aborted(self):
        claim = self.begin()
        self.env['FAKE_CLAUDE_BUDGET_ERROR'] = '1'
        self.assertEqual(self.dispatch().returncode, 3)
        self.assertIn('ABORTED', self.gate('abort', 'review', 'dispatch-failure', claim).stderr)
        self.assertIn('attempt=1/3', self.again().stdout)

    def test_begin_refuses_a_linked_session_file(self):
        self.assertEqual(self.driver('dispatch', 'ask', 'aside', prompt='Why?').returncode, 0)
        (self.sd/'review.id').symlink_to(self.sd/'aside.id')
        self.assertEqual(self.again().returncode, 7)

    def test_prompts_fit_their_mode(self):
        self.assertEqual(self.launch_and_record(self.claim(), 'APPROVE').returncode, 0)
        self.assertNotIn('bounded follow-up', (self.root/'prompt').read_text())
        self.assertEqual(self.driver('dispatch', 'ask', 'aside', prompt='Why?').returncode, 0)
        self.assertNotIn('findings first', (self.root/'prompt').read_text())

    def test_a_closed_terminal_does_not_lose_the_answer(self):
        reader, writer = os.pipe(); os.close(reader)
        worker = subprocess.run(['bash', str(SCRIPTS/'claude-thread.sh'), 'dispatch', 'ask', 'aside'], cwd=self.repo,
                                env=self.env, input='Why?', text=True, stdout=writer, stderr=writer, timeout=30)
        os.close(writer)
        self.assertEqual((self.sd/'aside.last-result').read_text(), 'APPROVE\n', worker.returncode)

if __name__=='__main__': unittest.main()
