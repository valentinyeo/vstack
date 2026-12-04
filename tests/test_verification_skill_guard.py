"""Real hook payloads must use and maintain project-local verification skills."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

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

    def hook(self, harness, command='', read=None, worker=False, session='owner', extra=None, reply=None):
        if harness == 'claude':
            payload = {'tool_name': 'Read' if read else 'Bash', 'tool_input':
                       {'file_path': str(self.repo / read)} if read else {'command': command}}
        elif harness == 'codex':
            payload = {'tool_name': 'exec_command', 'arguments': {'cmd':
                       f'cat {self.repo / read}' if read else command}}
        else:
            payload = {'toolCall': {'name': 'read_file' if read else 'run_command', 'args':
                       {'TargetFile': str(self.repo / read)} if read else {'CommandLine': command}}}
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

    def test_blind_push_retry_needs_failure_logs(self):
        self.write('other.py', 'fix\n')
        self.commit()
        self.read_both()
        transcript = self.home / 'ci.jsonl'
        transcript.write_text(json.dumps({'type': 'user', 'message': {'content': [
            {'type': 'tool_result',
             'content': 'gh run view 42 --json conclusion\n{"conclusion": "failure"}'}]}}) + '\n')
        extra = {'transcript_path': str(transcript)}
        self.assertFalse(self.hook('claude', 'git push', extra=extra)[0])
        blocked, why = self.hook('claude', 'git push', extra=extra)
        self.assertTrue(blocked)
        self.assertIn('Blind retry blocked', why)
        self.assertIn('gh run view --log-failed', why)
        self.assertFalse(self.hook('claude', 'gh run view 42 --log-failed', extra=extra)[0])
        self.assertFalse(self.hook('claude', 'git push', extra=extra)[0])
        # gh run download also counts as reading the failure evidence.
        transcript.write_text(transcript.read_text() + json.dumps({'type': 'user', 'message': {
            'content': [{'type': 'tool_result', 'content': '{"conclusion": "failure"}'}]}}) + '\n')
        self.assertTrue(self.hook('claude', 'git push', extra=extra)[0])
        self.assertFalse(self.hook('claude', 'gh run download 42 --dir /tmp/verifier', extra=extra)[0])
        self.assertFalse(self.hook('claude', 'git push', extra=extra)[0])
        for artifact in ('/tmp/verifier-plan.json', '/tmp/evidence.json', '/tmp/ci-log.txt',
                         '.audit/verifier-plan.json'):
            with self.subTest(artifact=artifact):
                self.assertIn('Blind retry blocked', self.hook('claude', 'git push', extra=extra)[1])
                self.assertFalse(self.hook('claude', read=artifact, extra=extra)[0])
                self.assertFalse(self.hook('claude', 'git push', extra=extra)[0])


if __name__ == '__main__':
    unittest.main()
