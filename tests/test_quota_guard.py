"""Owner chats route coding work through plan-pick instead of burning Antigravity quota."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / 'hooks/pacer-guard.py'
SUBAGENT = 'Do not burn Antigravity quota on coding or 4x subagents'
CLI = 'Do not launch coding CLIs directly from an owner chat'


class QuotaGuard(unittest.TestCase):
    def run_hook(self, data, harness='agy', env=None, cwd=None):
        return subprocess.run([sys.executable, str(HOOK), '--harness', harness],
                              input=json.dumps(data), capture_output=True, text=True,
                              timeout=20, env=env or self.owner_env(), cwd=cwd)

    def decision(self, data, harness='agy', env=None, cwd=None):
        result = self.run_hook(data, harness, env, cwd)
        self.assertEqual(result.returncode, 0, result.stderr)
        response = json.loads(result.stdout)
        return response['decision'], response.get('reason', '')

    def owner_env(self):
        """An owner chat, whatever launched this test run."""
        return {key: value for key, value in os.environ.items() if key != 'PLAN_PICK_WORKER'}

    def worker_env(self):
        return {**self.owner_env(), 'PLAN_PICK_WORKER': '1'}

    def repo(self, temp):
        repo = Path(temp) / 'repo'
        repo.mkdir()
        (repo / 'app.py').write_text('a\n')
        for args in (('init', '-q'), ('add', '-A'), ('commit', '-qm', 'base')):
            subprocess.run(['git', '-C', str(repo), '-c', 'user.email=guard@example.com',
                            '-c', 'user.name=guard', *args], check=True,
                           capture_output=True, text=True)
        return repo

    def subagent(self, kind):
        return self.decision({'toolName': 'invoke_subagent', 'tool_input': {'TypeName': kind}})

    def test_read_only_subagents_pass_and_four_x_agents_are_blocked(self):
        for kind in ('research', 'image-generator'):
            with self.subTest(kind=kind):
                self.assertEqual(self.subagent(kind), ('allow', ''))
        for kind in ('self', 'poteto-agent', 'comment-sicko', 'general-purpose',
                     'thermo-nuclear-review-subagent', 'pstack:poteto-agent',
                     'pstack:thermo-nuclear-code-quality-review-subagent'):
            with self.subTest(kind=kind):
                decision, reason = self.subagent(kind)
                self.assertEqual(decision, 'deny')
                self.assertIn(SUBAGENT, reason)
        self.assertEqual(self.decision({'hookEventName': 'PreToolUse', 'toolName': 'invoke_subagent',
                                        'toolCall': {'args': {'TypeName': 'self'}}}),
                         ('deny', self.subagent('self')[1]))

    def test_raw_coding_cli_launches_are_blocked(self):
        for command in ('claude -p "fix"', 'claude --print fix', 'codex exec "fix"',
                        'pi -p "fix"', 'pi --print fix', 'cursor-agent -p fix',
                        'opencode run fix', "bash -lc 'claude -p fix'", 'rtk claude -p fix'):
            with self.subTest(command=command):
                decision, reason = self.decision({'toolName': 'run_command',
                                                  'tool_input': {'CommandLine': command}})
                self.assertEqual(decision, 'deny')
                self.assertIn(CLI, reason)

    def test_plan_pick_help_and_quoted_text_stay_allowed(self):
        for command in ('plan-pick --run', '~/.local/bin/plan-pick --run --rung hard',
                        'claude --version', 'claude --help', 'codex --help',
                        'cursor-agent --version', 'git log --grep "claude -p"',
                        "cat > brief.txt <<'EOF'\nclaude -p fix\nEOF"):
            with self.subTest(command=command):
                self.assertEqual(self.decision({'tool_input': {'command': command}}),
                                 ('allow', ''))

    def test_worker_env_is_unrestricted(self):
        env = self.worker_env()
        self.assertEqual(self.decision({'toolName': 'run_command',
                                        'tool_input': {'CommandLine': 'claude -p fix'}},
                                       env=env), ('allow', ''))
        result = self.run_hook({'toolName': 'invoke_subagent', 'tool_input': {'TypeName': 'self'}},
                               env=env)
        self.assertEqual(json.loads(result.stdout), {'decision': 'allow'})

    def test_one_direct_file_edit_per_repo_on_antigravity(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = self.repo(temp)
            first = {'toolName': 'edit_file', 'tool_input': {'Path': 'app.py', 'cwd': str(repo)}}
            self.assertEqual(self.decision(first), ('allow', ''))
            (repo / 'app.py').write_text('b\n')
            self.assertEqual(self.decision(first), ('allow', ''), 'same file again')
            for path in ('brief.txt', '/tmp/x.txt', '.audit/notes.md'):
                with self.subTest(path=path):
                    self.assertEqual(self.decision(
                        {'toolName': 'write_file', 'tool_input': {'path': path, 'cwd': str(repo)}}),
                        ('allow', ''))
            second = {'toolName': 'write_file',
                      'tool_input': {'file_path': 'second.py', 'cwd': str(repo)}}
            decision, reason = self.decision(second)
            self.assertEqual(decision, 'deny')
            self.assertIn('1-file edits directly', reason)
            self.assertEqual(self.decision(second, env=self.worker_env()), ('allow', ''))

    def test_edit_guard_leaves_other_harnesses_alone(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = self.repo(temp)
            (repo / 'app.py').write_text('b\n')
            result = self.run_hook({'tool_name': 'Edit',
                                    'tool_input': {'file_path': 'second.py', 'cwd': str(repo)}},
                                   harness='claude')
            self.assertEqual((result.returncode, result.stdout), (0, ''))

    def test_bad_payloads_fail_open(self):
        for data in ({}, {'toolName': 'invoke_subagent'}, {'toolName': 'edit_file'},
                     {'toolName': 'edit_file', 'tool_input': {'path': 42}}):
            with self.subTest(data=data):
                self.assertEqual(self.decision(data), ('allow', ''))


if __name__ == '__main__':
    unittest.main()
