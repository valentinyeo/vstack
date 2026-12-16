"""Real hook payloads must use and maintain project-local verification skills."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
VERIFY = '.claude/skills/verify-app/SKILL.md'
FORMAL = '.agents/skills/app-formal/SKILL.md'
MAP = '.claude/skills/verify-app/features/editor.md'


class VerificationUsage(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.repo = self.home / 'repo'
        self.repo.mkdir()
        self.env = {**os.environ, 'HOME': str(self.home)}
        self.env.pop('MULTIBOT_SESSION_ID', None)
        self.env.pop('PLAN_PICK_WORKER', None)
        self.git('init', '-q', '-b', 'main')
        for path, text in {
            VERIFY: '---\nname: verify-app\ndescription: Drive the app.\n---\n' + 'Drive step.\n' * 10
                    + 'Run `scripts/drive-app`.\n',
            FORMAL: '---\nname: app-formal\ndescription: Prove invariants.\n---\n' +
                    'Check step.\n' * 10 + '`core.py`\n`tools/app-proof`\n',
            MAP: 'Editor.tsx exercises the editor.\n',
            '.ship-lane': 'fast\n',
            '.github/workflows/release.yml': 'on: push\njobs:\n  release:\n    runs-on: ubuntu-latest\n'
                '    timeout-minutes: 10\n    steps:\n      - run: smoke && release\n',
            'core.py': 'base\n', 'other.py': 'base\n',
            'scripts/drive-app': '#!/bin/sh\n', 'tools/app-proof': '#!/bin/sh\n',
        }.items():
            self.write(path, text)
        self.commit()
        self.git('checkout', '-qb', 'refactor')

    def git(self, *args):
        result = subprocess.run(['git', '-C', str(self.repo), '-c', 'user.name=fixture',
                                 '-c', 'user.email=fixture@example.com', *args],
                                capture_output=True, text=True, env=self.env, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def write(self, path, text):
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def commit(self):
        self.git('add', '-A')
        self.git('commit', '-qm', '[REFACTOR] fixture')

    def guard_module(self):
        spec = importlib.util.spec_from_file_location(
            'verification_skill_guard', ROOT / 'hooks/verification_skill_guard.py')
        guard = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(guard)
        return guard

    def call_guard(self, guard, command='', data=None, tool_name='Bash', cwd=None,
                   session='owner', transcript=None):
        target = str(cwd or self.repo)
        payload = {'tool_name': tool_name, 'cwd': target, 'session_id': session}
        if transcript is not None:
            payload['transcript_path'] = str(transcript)
        tool_data = dict(data or {})
        with mock.patch.dict(os.environ, {'HOME': str(self.home), 'MULTIBOT_SESSION_ID': ''}):
            guard.record_verification_activity(payload, tool_data, command, target)
            return guard.verification_usage_block(payload, tool_data, command, target) if command else None

    def read_both_in_process(self, guard, session='owner'):
        for rel in (VERIFY, FORMAL):
            self.call_guard(guard, data={'file_path': str(self.repo / rel)},
                            tool_name='Read', session=session)

    def hook(self, harness, command='', read=None, worker=False, session='owner', extra=None, reply=None, extra_payload=None):
        if harness == 'claude':
            payload = {'tool_name': 'Read' if read else 'Bash', 'tool_input':
                       {'file_path': str(self.repo / read)} if read else {'command': command}}
        elif harness == 'codex':
            payload = {'tool_name': 'exec_command', 'arguments': {'cmd':
                       f'cat {self.repo / read}' if read else command}}
        else:
            payload = {'toolCall': {'name': 'read_file' if read else 'run_command', 'args':
                       {'TargetFile': str(self.repo / read)} if read else {'CommandLine': command}}}
        payload.update(extra_payload or {})
        payload.update({'cwd': str(self.repo), 'session_id': session})
        payload.update(extra or {})
        hook = 'pacer-guard.py'
        if reply is not None:
            hook = 'no-bare-ids.py'
            payload['last_assistant_message'] = reply
        result = subprocess.run([sys.executable, str(ROOT / 'hooks' / hook), '--harness', harness],
                                input=json.dumps(payload), env={**self.env, 'PLAN_PICK_WORKER': str(int(worker))},
                                capture_output=True, text=True, timeout=10)
        if reply is not None:
            verdict = json.loads(result.stdout or '{}')
            return bool(verdict.get('reason')), verdict.get('reason', '')
        if harness == 'agy':
            verdict = json.loads(result.stdout)
            return verdict['decision'] == 'deny', verdict.get('reason', '')
        self.assertIn(result.returncode, (0, 2), result.stderr)
        return result.returncode == 2, result.stderr

    def read_both(self, harness='claude', **kwargs):
        for path in (VERIFY, FORMAL):
            self.assertFalse(self.hook(harness, read=path, **kwargs)[0])

    def test_skip_blocks_all_shipping_actions_for_every_harness_and_worker(self):
        self.write('other.py', 'optimized\n')
        self.commit()
        for harness in ('claude', 'codex', 'agy'):
            for worker in (False, True):
                session = f'{harness}-{worker}'
                for command in ('git push', 'gh pr create --fill', 'gh pr merge 1 --squash',
                                'hypertask task move VSTA-1 --section Done',
                                'hypertask task update VSTA-1 --section=Done',
                                "bash -lc 'hypertask task move VSTA-1 --section Done'"):
                    blocked, why = self.hook(harness, command, worker=worker, session=session)
                    self.assertTrue(blocked, (harness, worker, command))
                    self.assertIn(VERIFY, why)
                    self.assertIn(FORMAL, why)
                self.read_both(harness, worker=worker, session=session)
                for command in ('git push', 'gh pr create --fill'):
                    self.assertFalse(self.hook(harness, command, worker=worker, session=session)[0])
                # VSTA-433: a passive SKILL.md read never counts as a run.
                for command in ('gh pr merge 1 --squash',
                                'hypertask task move VSTA-1 --section Done',
                                'hypertask task update VSTA-1 --section=Done'):
                    blocked, why = self.hook(harness, command, worker=worker, session=session)
                    self.assertTrue(blocked, (harness, worker, command))
                    self.assertIn('read but not run', why)
                for command in (f'python3 {Path(VERIFY).parent}/drive.py',
                                f'python3 {Path(FORMAL).parent}/check-invariants.py'):
                    self.assertFalse(self.hook(harness, command, worker=worker, session=session)[0])
                for command in ('gh pr merge 1 --squash',
                                'hypertask task move VSTA-1 --section Done'):
                    self.assertFalse(self.hook(harness, command, worker=worker, session=session)[0])
        self.assertTrue(self.hook('claude', 'git push', session='another-session')[0])

    def test_execution_and_transcript_reads_count_but_prose_does_not(self):
        self.write('other.py', 'cleanup\n')
        self.commit()
        transcript = self.home / 'transcript.jsonl'
        transcript.write_text(json.dumps({'type': 'assistant', 'message': {'content': [
            {'type': 'text', 'text': f'cat {VERIFY}; cat {FORMAL}'}]}}) + '\n')
        extra = {'transcript_path': str(transcript)}
        self.assertTrue(self.hook('claude', 'git push', extra=extra)[0])
        transcript.write_text(json.dumps({'type': 'assistant', 'message': {'content': [
            {'type': 'tool_use', 'name': 'Read', 'input': {'file_path': str(self.repo / p)}}
            for p in (VERIFY, FORMAL)]}}) + '\n')
        self.assertFalse(self.hook('claude', 'git push', extra=extra)[0])
        self.assertFalse(self.hook('agy', 'git push', extra={'transcriptPath': str(transcript)})[0])
        for command in (f'python3 {Path(VERIFY).parent}/drive.py', 'tlc model.tla'):
            self.assertFalse(self.hook('codex', command)[0])
        self.assertFalse(self.hook('codex', 'git push')[0])

    def test_unmapped_ui_requires_same_pr_feature_map_update(self):
        self.write('MentionList.tsx', 'export default 1;\n')
        self.write('EmojiList.tsx', 'export default 2;\n')
        self.commit()
        self.read_both()
        blocked, why = self.hook('claude', 'git push')
        self.assertTrue(blocked)
        self.assertIn('MentionList.tsx', why)
        self.assertIn('EmojiList.tsx', why)
        self.assertIn('/maintain-verification-skill', why)
        self.write(MAP, 'MentionList.tsx and EmojiList.tsx exercise suggestions.\n')
        self.assertFalse(self.hook('claude', 'git push')[0])

    def test_formal_drift_needs_maintenance_or_current_tree_run_not_just_read(self):
        self.read_both()
        self.hook('claude', 'python3 .agents/skills/app-formal/check-invariants.py')
        self.write('core.py', 'new invariant\n')
        self.commit()
        blocked, why = self.hook('claude', 'git push')
        self.assertTrue(blocked)
        self.assertIn('/maintain-formal-verification-skill', why)
        self.hook('claude', read=FORMAL)
        self.assertTrue(self.hook('claude', 'git push')[0])
        self.hook('claude', 'python3 .agents/skills/app-formal/check-invariants.py')
        self.assertFalse(self.hook('claude', 'git push')[0])
        self.write('core.py', 'maintained invariant\n')
        self.commit()
        self.write(FORMAL, (self.repo / FORMAL).read_text() + 'Updated invariant.\n')
        self.assertFalse(self.hook('claude', 'git push')[0])

    def test_feature_map_drift_and_preexisting_ui_mapping(self):
        self.write('Editor.tsx', 'export default 1;\n')
        self.commit()
        self.read_both()
        self.assertIn('/maintain-verification-skill', self.hook('claude', 'git push')[1])
        self.hook('claude', f'python3 {Path(VERIFY).parent}/drive.py')
        self.assertFalse(self.hook('claude', 'git push')[0])

    def test_docs_and_setup_only_are_allowed_without_usage(self):
        self.write('docs/guide.md', 'Updated docs.\n')
        self.commit()
        for harness in ('claude', 'codex', 'agy'):
            self.assertFalse(self.hook(harness, 'git push')[0])
        self.git('checkout', '-qb', 'setup', 'main')
        self.write(VERIFY, (self.repo / VERIFY).read_text() + 'Setup improvement.\n')
        self.commit()
        for harness in ('claude', 'codex', 'agy'):
            self.assertFalse(self.hook(harness, 'git push')[0])

    def test_stop_claims_block_but_questions_and_status_pass(self):
        self.write('other.py', 'refactored\n')
        for harness in ('claude', 'codex', 'agy'):
            for worker in (False, True):
                for reply in ('Shipped the fix.', 'Refactored the parser.', 'Verified green.', 'Moved to Done.'):
                    self.assertTrue(self.hook(harness, reply=reply, worker=worker)[0])
                for reply in ('What was merged?', 'Not shipped; waiting on verification.', 'Status: PR opened.'):
                    self.assertFalse(self.hook(harness, reply=reply, worker=worker)[0])
        self.read_both()
        blocked, why = self.hook('claude', reply='Refactored the parser.')
        self.assertTrue(blocked)
        self.assertIn('verification run', why)
        for command in (f'python3 {Path(VERIFY).parent}/drive.py',
                        f'python3 {Path(FORMAL).parent}/check-invariants.py'):
            self.assertFalse(self.hook('claude', command)[0])
        self.assertFalse(self.hook('claude', reply='Refactored the parser.')[0])

    def test_documented_verify_command_counts_as_run(self):
        self.write('other.py', 'optimized\n')
        self.commit()
        self.read_both()
        for command in ('gh pr merge 1 --squash', 'hypertask task move VSTA-1 --section Done'):
            self.assertIn('read but not run', self.hook('claude', command)[1])
        # Neither command sits inside a skill folder: each SKILL.md documents it in backticks.
        for command in ('scripts/drive-app --live', 'tools/app-proof --check'):
            blocked, why = self.hook('claude', command)
            self.assertFalse(blocked, (command, why))
        for command in ('gh pr merge 1 --squash', 'hypertask task move VSTA-1 --section Done'):
            self.assertFalse(self.hook('claude', command)[0], command)
        # Reading the same command with cat or grep is not a run.
        self.read_both(session='reader')
        self.assertFalse(self.hook('claude', 'cat scripts/drive-app', session='reader')[0])
        self.assertFalse(self.hook('claude', 'grep -r app-proof tools', session='reader')[0])
        self.assertIn('read but not run',
                      self.hook('claude', 'gh pr merge 1 --squash', session='reader')[1])

    def test_one_of_two_verify_skills_satisfies_merge_and_done(self):
        self.write('.claude/skills/verify-design/SKILL.md',
                   '---\nname: verify-design\ndescription: Review the design.\n---\n'
                   + 'Check layout.\n' * 10)
        self.write('other.py', 'fix\n')
        self.commit()
        for harness in ('claude', 'codex', 'agy'):
            with self.subTest(harness=harness):
                self.read_both(harness, session=harness)
                for command in ('scripts/drive-app --live', 'tools/app-proof --check'):
                    self.assertFalse(self.hook(harness, command, session=harness)[0])
                for command in ('gh pr merge 1 --squash',
                                'hypertask task move VSTA-1 --section Done',
                                'hypertask task update VSTA-1 --section=Done'):
                    blocked, why = self.hook(harness, command, session=harness)
                    self.assertFalse(blocked, (command, why))

    def test_documented_commands_exclude_hyphenated_prose(self):
        spec = importlib.util.spec_from_file_location(
            'verification_skill_guard', ROOT / 'hooks/verification_skill_guard.py')
        guard = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(guard)
        self.write(VERIFY, '`read-only` `dry-run` `use read-only` '
                   '`ship-ready-check --repo .` `agent-loop list` '
                   '`scripts/drive-app` `hooks/check.py` `skills/verify/run.sh` '
                   '`tools/probe` `bin/check-live` `./custom/drive-live` '
                   '`check.py` `check.sh` `check.bash` `check.mjs` `check.cjs` '
                   '`check.js` `check.ts` `check.rb` `check.exe`')
        self.assertEqual(guard.documented_commands(self.repo / VERIFY), {
            'ship-ready-check', 'agent-loop', 'drive-app', 'check.py', 'run.sh',
            'probe', 'check-live', 'drive-live', 'check.sh', 'check.bash',
            'check.mjs', 'check.cjs', 'check.js', 'check.ts', 'check.rb', 'check.exe'})

    def test_cd_verification_records_worktree_head(self):
        wt = self.home / 'worktree with spaces'
        self.git('worktree', 'add', '-q', '-b', 'worktree-test', str(wt))
        (wt / 'core.py').write_text('worktree-only invariant\n')
        subprocess.run(['git', '-C', str(wt), 'add', 'core.py'], check=True, env=self.env)
        subprocess.run(['git', '-C', str(wt), '-c', 'user.name=fixture',
                        '-c', 'user.email=fixture@example.com', 'commit', '-qm', 'worktree'],
                       check=True, env=self.env)
        head = subprocess.check_output(['git', '-C', str(wt), 'rev-parse', 'HEAD'], text=True).strip()
        for cd in ('cd', 'pushd'):
            with self.subTest(cd=cd):
                command = f'{cd} "{wt}" && python3 .claude/skills/verify-formal/check-invariants.py'
                self.assertFalse(self.hook('claude', command)[0])
                ledgers = list((self.home / '.local/state/vstack/verify-usage').glob('*.json'))
                entry = json.loads(ledgers[0].read_text())['owner'][FORMAL]
                self.assertEqual(entry['tree'], head)
                self.assertTrue(entry['run'])

    def test_bugfix_pr_requires_test_for_code_changes(self):
        self.write('tests/existing.py', 'base\n')
        self.commit()
        self.git('update-ref', 'refs/remotes/origin/main', 'HEAD')
        self.write('other.py', 'fixed\n')
        self.commit()
        self.read_both()
        for title in ('[BUGFIX] behavior', '[bugfix] behavior', 'fix: behavior', 'fix(core): behavior'):
            for flag in ('--title', '--title='):
                command = f'gh pr create {flag}{" " if flag == "--title" else ""}"{title}"'
                self.assertIn('Bugfix PR missing regression test', self.hook('claude', command)[1])
        self.assertFalse(self.hook('claude', 'gh pr create --title "refactor: behavior"')[0])
        for branch in ('fix/behavior', 'bugfix/behavior', 'hotfix/behavior'):
            self.git('checkout', '-qb', branch)
            self.assertIn('Bugfix PR missing regression test', self.hook('claude', 'gh pr create --fill')[1])
        self.write('tests/existing.py', 'regression coverage\n')
        self.assertFalse(self.hook('claude', 'gh pr create --fill')[0])

    def test_bugfix_without_test_suite_or_with_only_docs_is_allowed(self):
        self.read_both()
        self.write('other.py', 'fixed\n')
        self.assertFalse(self.hook('claude', 'gh pr create --title "[BUGFIX] behavior"')[0])
        self.commit()
        self.write('tests/existing.py', 'base\n')
        self.commit()
        self.git('update-ref', 'refs/remotes/origin/main', 'HEAD')
        self.write('docs/guide.md', 'documentation fix\n')
        self.assertFalse(self.hook('claude', 'gh pr create --title "fix: docs"')[0])

    def test_bugfix_test_file_patterns(self):
        self.read_both()
        self.write('tests/existing.py', 'base\n')
        self.commit()
        self.git('update-ref', 'refs/remotes/origin/main', 'HEAD')
        self.write('other.py', 'fixed\n')
        for path in ('tests/regression.py', 'test/regression.rb', '__tests__/regression.js',
                     'spec/regression.rb', 'src/app.test.ts', 'src/app.spec.ts',
                     'app_test.py', 'src/test_app.py', 'test_app.py'):
            with self.subTest(path=path):
                self.write(path, 'regression\n')
                self.assertFalse(self.hook('claude', 'gh pr create --title "[BUGFIX] behavior"')[0])
                (self.repo / path).unlink()

    def test_two_failure_breaker_requires_premise_action(self):
        self.read_both()
        transcript = self.home / 'ci.jsonl'
        for action in ('file', 'ticket', 'comment', 'route', 'shell'):
            with self.subTest(action=action):
                transcript.write_text('')
                extra = {'transcript_path': str(transcript)}
                def call(command='', **kwargs):
                    return self.hook('claude', command, session=action, extra=extra, **kwargs)
                self.read_both(session=action)
                self.assertFalse(call('git push')[0])
                transcript.write_text('{"conclusion": "failure"}\n')
                for _ in range(3):
                    self.assertIn('Blind retry blocked', call('git push')[1])
                self.assertFalse(call('gh run view 42 --log-failed')[0])
                self.assertFalse(call('git push')[0])
                transcript.write_text(transcript.read_text() + '{"conclusion": "failure"}\n')
                self.assertFalse(call('gh run download 43 --dir /tmp/verifier')[0])
                self.assertIn('Two-failure circuit breaker', call('git push')[1])
                self.assertFalse(call(read='.audit/premise-branch.md')[0])
                self.assertIn('Two-failure circuit breaker', call('git push')[1])
                if action == 'file':
                    payload = {'tool_name': 'write_file', 'tool_input':
                               {'file_path': str(self.repo / '.audit/premise-branch.md'),
                                'content': 'The verifier setup, not the product code, is broken.'}}
                    self.assertFalse(call(extra_payload=payload)[0])
                else:
                    command = {'ticket': 'hypertask task create --name "Verifier setup defect"',
                               'comment': 'hypertask comment add VSTA-434 --markdown --body "Setup defect"',
                               'route': 'multibotd sessions send ci-owner "Verifier defect"',
                               'shell': 'printf diagnosis > .audit/premise-branch.md'}[action]
                    self.assertFalse(call(command)[0])
                self.assertFalse(call('git push')[0])

    def test_blind_push_retry_needs_failure_logs(self):
        self.write('other.py', 'fix\n')
        self.commit()
        self.read_both()
        transcript = self.home / 'ci.jsonl'
        transcript.write_text('')
        extra = {'transcript_path': str(transcript)}
        self.assertFalse(self.hook('claude', 'git push', extra=extra)[0])
        transcript.write_text('{"conclusion": "failure"}\n')
        blocked, why = self.hook('claude', 'git push', extra=extra)
        self.assertTrue(blocked)
        self.assertIn('Blind retry blocked', why)
        self.assertIn('gh run view --log-failed', why)
        self.assertFalse(self.hook('claude', 'gh run view 42 --log-failed', extra=extra)[0])
        self.assertFalse(self.hook('claude', 'git push', extra=extra)[0])
        # A repeated push with no new failure must not count another failed cycle.
        self.assertFalse(self.hook('claude', 'git push', extra=extra)[0])
        for i, artifact in enumerate(('/tmp/verifier-plan.json', '/tmp/evidence.json',
                                      '/tmp/ci-log.txt', '.audit/verifier-plan.json')):
            with self.subTest(artifact=artifact):
                session = f'artifact-{i}'
                self.read_both(session=session)
                self.assertFalse(self.hook('claude', 'git push', session=session, extra=extra)[0])
                transcript.write_text(transcript.read_text() + '{"conclusion": "failure"}\n')
                self.assertIn('Blind retry blocked',
                              self.hook('claude', 'git push', session=session, extra=extra)[1])
                self.assertFalse(self.hook('claude', read=artifact, session=session, extra=extra)[0])
                self.assertFalse(self.hook('claude', 'git push', session=session, extra=extra)[0])

    def test_rtk_wrapped_and_global_flag_ci_evidence_unblocks_retry(self):
        wt = self.home / 'wt-evidence'
        self.git('worktree', 'add', '-q', '-b', 'feat/evidence', str(wt))
        transcript = self.home / 'ci-evidence.jsonl'
        # One end-to-end subprocess check through pacer-guard.py, then exhaustive matrix in-process.
        transcript.write_text('')
        extra = {'cwd': str(wt), 'session_id': 'rtk-e2e', 'transcript_path': str(transcript)}
        self.read_both(session='rtk-e2e')
        self.assertFalse(self.hook('claude', 'git push', extra=extra)[0])
        transcript.write_text('{"conclusion": "failure"}\n')
        self.assertIn('Blind retry blocked', self.hook('claude', 'git push', extra=extra)[1])
        self.assertFalse(self.hook('claude', 'rtk proxy gh run download 42', extra=extra)[0])
        blocked, why = self.hook('claude', 'git push', extra=extra)
        self.assertFalse(blocked, why)
        guard = self.guard_module()
        commands = (
            'rtk gh run download 42',
            'rtk gh run view 42 --log-failed',
            'rtk proxy gh run download 42',
            'rtk bypass gh run view 42 --log-failed',
            'gh -R org/repo run view 42 --log-failed',
        )
        for index, command in enumerate(commands):
            with self.subTest(command=command):
                session = f'rtk-{index}'
                transcript.write_text('')
                self.read_both_in_process(guard, session=session)
                self.assertIsNone(self.call_guard(guard, 'git push', cwd=wt, session=session, transcript=transcript))
                transcript.write_text('{"conclusion": "failure"}\n')
                why = self.call_guard(guard, 'git push', cwd=wt, session=session, transcript=transcript)
                self.assertIn('Blind retry blocked', why or '')
                self.assertIsNone(self.call_guard(guard, command, cwd=wt, session=session, transcript=transcript))
                self.assertIsNone(self.call_guard(guard, 'git push', cwd=wt, session=session, transcript=transcript))

    def test_cross_worktree_inspection_from_production_and_detached_head(self):
        self.git('checkout', '-q', '-b', 'production')
        wt = self.home / 'wt-cross'
        self.git('worktree', 'add', '-q', '-b', 'feat/pr-1', str(wt))
        transcript = self.home / 'ci-cross.jsonl'
        guard = self.guard_module()
        for index, head in enumerate(('production', 'detached')):
            with self.subTest(head=head):
                if head == 'detached':
                    self.git('checkout', '-q', '--detach')
                session = f'cross-{index}'
                transcript.write_text('')
                self.read_both_in_process(guard, session=session)
                self.assertIsNone(self.call_guard(guard, 'git push', cwd=wt, session=session, transcript=transcript))
                transcript.write_text('{"conclusion": "failure"}\n')
                self.assertIn('Blind retry blocked',
                              self.call_guard(guard, 'git push', cwd=wt, session=session, transcript=transcript) or '')
                command = ('rtk gh run view 42 --log-failed' if head == 'production'
                           else 'gh run view 42 --log-failed')
                self.assertIsNone(self.call_guard(guard, command, cwd=self.repo, session=session, transcript=transcript))
                self.assertIsNone(self.call_guard(guard, 'git push', cwd=wt, session=session, transcript=transcript))
                transcript.write_text(transcript.read_text() + '{"conclusion": "failure"}\n')
                why = self.call_guard(guard, 'git push', cwd=wt, session=session, transcript=transcript)
                self.assertIn('Attack the Premise', why or '')

    def test_cross_worktree_circuit_breaker_and_production_evidence(self):
        self.git('checkout', '-q', '-b', 'production')
        wt = self.home / 'wt-breaker'
        self.git('worktree', 'add', '-q', '-b', 'feat/pr-1', str(wt))
        transcript = self.home / 'ci-breaker.jsonl'
        guard = self.guard_module()
        for index, head in enumerate(('production', 'detached')):
            with self.subTest(head=head):
                if head == 'detached':
                    self.git('checkout', '-q', '--detach')
                session = f'breaker-{index}'
                transcript.write_text('')
                self.read_both_in_process(guard, session=session)
                self.assertIsNone(self.call_guard(guard, 'git push', cwd=wt, session=session, transcript=transcript))
                transcript.write_text('{"conclusion": "failure"}\n')
                self.assertIn('Blind retry blocked',
                              self.call_guard(guard, 'git push', cwd=wt, session=session, transcript=transcript) or '')
                self.assertIsNone(self.call_guard(guard, 'gh run download 43 --dir /tmp/verifier',
                                                  cwd=wt, session=session, transcript=transcript))
                self.assertIsNone(self.call_guard(guard, 'git push', cwd=wt, session=session, transcript=transcript))
                transcript.write_text(transcript.read_text() + '{"conclusion": "failure"}\n')
                self.assertIsNone(self.call_guard(guard, 'gh run view 44 --log-failed',
                                                  cwd=wt, session=session, transcript=transcript))
                why = self.call_guard(guard, 'git push', cwd=wt, session=session, transcript=transcript)
                self.assertIn('Two-failure circuit breaker', why or '')
                self.call_guard(guard, data={'file_path': str(self.repo / '.audit/premise-pr-1.md'),
                                             'content': 'The verifier setup is broken.'},
                                tool_name='write_file', cwd=self.repo, session=session, transcript=transcript)
                self.assertIsNone(self.call_guard(guard, 'git push', cwd=wt, session=session, transcript=transcript))
        with mock.patch.dict(os.environ, {'HOME': str(self.home), 'MULTIBOT_SESSION_ID': ''}):
            path = guard.ledger_path(wt)
            path.parent.mkdir(parents=True, exist_ok=True)
            ledger = guard.load_ledger(path)
            now = time.time()
            ledger.setdefault(guard.RETRY_KEY, {}).update({
                'legacy|feat/pr-1': {'push_count': 1, 'last_push_at': now - 20,
                                     'failure_at_push': ''},
                'legacy|production': {'evidence_read_at': now - 5},
            })
            guard.write_ledger(path, ledger)
        transcript.write_text('{"conclusion": "failure"}\n')
        self.read_both_in_process(guard, session='legacy')
        self.assertIsNone(self.call_guard(guard, 'git push', cwd=wt, session='legacy', transcript=transcript))

    def test_git_dash_c_push_records_failed_cycle_on_worktree_branch(self):
        self.git('checkout', '-q', '-b', 'production')
        wt = self.home / 'wt-dash-c'
        self.git('worktree', 'add', '-q', '-b', 'feat/dash-c', str(wt))
        transcript = self.home / 'ci-dash-c.jsonl'
        transcript.write_text('')
        guard = self.guard_module()
        self.read_both_in_process(guard, session='dash-c')
        command = f'git -C {wt} push'
        self.assertIsNone(self.call_guard(guard, command, cwd=self.repo, session='dash-c', transcript=transcript))
        transcript.write_text('{"conclusion": "failure"}\n')
        why = self.call_guard(guard, command, cwd=self.repo, session='dash-c', transcript=transcript)
        self.assertIn('Blind retry blocked', why or '')
        with mock.patch.dict(os.environ, {'HOME': str(self.home), 'MULTIBOT_SESSION_ID': ''}):
            retry = guard.load_ledger(guard.ledger_path(self.repo))[guard.RETRY_KEY]
        state = retry['dash-c|feat/dash-c']
        self.assertEqual(state['push_count'], 1)
        self.assertEqual(state['failed_cycles'], 1)
        self.assertNotIn('dash-c|production', retry)
        self.assertNotIn('dash-c|main', retry)

    def test_sibling_feature_map_update_satisfies_shared_code_drift(self):
        hub = '.claude/skills/verify-app/features/hub.md'
        chats = '.claude/skills/verify-app/features/chats.md'
        page = 'apps/web/src/features/page.ts'
        for path in (hub, chats):
            self.write(path, f'{page}\n')
        self.commit()
        self.git('update-ref', 'refs/remotes/origin/main', 'HEAD')
        self.write(page, 'export const page = 1;\n')
        self.read_both()
        blocked, why = self.hook('claude', 'git push')
        self.assertTrue(blocked, why)
        self.assertIn('Verified-code drift', why)
        self.assertIn('chats.md', why)
        self.write(hub, f'{page}\nMaintained the shared page row.\n')
        blocked, why = self.hook('claude', 'git push')
        self.assertFalse(blocked, why)

    def test_ci_build_verify_allows_pr_branch_push_but_not_merge_done_or_formal_drift(self):
        page = 'apps/web/src/features/page.ts'
        self.write(VERIFY, (self.repo / VERIFY).read_text()
                   + '\npnpm install\npnpm --filter @sf-companion/web build\n')
        self.write(MAP, f'{page}\n')
        self.commit()
        self.git('update-ref', 'refs/remotes/origin/main', 'HEAD')
        self.git('checkout', '-qb', 'feat/dropdown')
        self.write(page, 'export const page = 1;\n')
        self.read_both()
        self.assertFalse(self.hook('claude', 'git push origin feat/dropdown')[0])
        for command in ('git push origin HEAD:main', 'git push origin main',
                        'gh pr merge 1 --squash',
                        'hypertask task move VSTA-1 --section Done'):
            blocked, why = self.hook('claude', command)
            self.assertTrue(blocked, (command, why))
        self.write('core.py', 'drifted invariant\n')
        blocked, why = self.hook('claude', 'git push origin feat/dropdown')
        self.assertTrue(blocked, why)
        self.assertIn('/maintain-formal-verification-skill', why)


if __name__ == '__main__':
    unittest.main()
