"""Enforce agent identity, Markdown formatting and AI Task Writer on Hypertask writes (VSTA-463)."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'hooks'))
from hypertask_write_guard import (FORMAT_MESSAGE, IDENTITY_BOGUS,  # noqa: E402
                                   IDENTITY_MISSING, hypertask_write_block)

PACER = ROOT / 'hooks/pacer-guard.py'
SESSION = {'MULTIBOT_SESSION_ID': 'session-1'}


class HypertaskWriteGuard(unittest.TestCase):
    def test_bogus_token_blocks_identity_fallback(self):
        command = ('HYPERTASK_API_TOKEN=abc hypertask task create --project 13556 '
                   '--title "x" --description "wall of text"')
        reason = hypertask_write_block(command, env=SESSION)
        self.assertEqual(reason, IDENTITY_BOGUS)
        self.assertIn('HYPERTASKS_JWT_TOKEN', reason)
        self.assertIn('~/.hypertask/config.json', reason)

    def test_bare_comment_without_agent_token_blocks(self):
        reason = hypertask_write_block(
            'hypertask comment add VSTA-460 --body "Done"', env=SESSION)
        self.assertEqual(reason, IDENTITY_MISSING)
        self.assertIn('HYPERTASKS_JWT_TOKEN', reason)

    def test_raw_bare_task_text_blocks_formatting(self):
        command = ('HYPERTASKS_JWT_TOKEN=tok hypertask task create --project 13556 '
                   '--title "x" --description "Problem: raw text\\n1. step one"')
        reason = hypertask_write_block(command, env=SESSION)
        self.assertEqual(reason, FORMAT_MESSAGE)
        self.assertIn('--markdown', reason)
        self.assertIn('hypertask ai write', reason)
        self.assertIn('--mode task-writer --apply', reason)

    def test_long_wall_of_text_blocks_even_with_markdown(self):
        text = 'This is a long wall of text without any structure at all. ' * 5
        command = ('HYPERTASKS_JWT_TOKEN=tok hypertask task create --project 13556 '
                   f'--title "x" --markdown --description "{text}"')
        self.assertEqual(hypertask_write_block(command, env=SESSION), FORMAT_MESSAGE)

    def test_structured_markdown_task_passes(self):
        command = ('HYPERTASKS_JWT_TOKEN=tok hypertask task create --project 13556 '
                   '--title "x" --markdown --description "## Problem\\n\\n- Short bullet."')
        self.assertIsNone(hypertask_write_block(command, env=SESSION))

    def test_markdown_file_passes_when_created_in_same_shell(self):
        with tempfile.TemporaryDirectory() as temp:
            path = str(Path(temp) / 'd.md')
            command = ('HYPERTASKS_JWT_TOKEN=tok hypertask task create --project 13556 '
                       f'--title "x" --description-file {path} --markdown')
            self.assertIsNone(hypertask_write_block(command, cwd=temp, env=SESSION))

    def test_ai_task_writer_passes(self):
        command = ('HYPERTASKS_JWT_TOKEN=tok hypertask ai write "Polish" --project 13556 '
                   '--task VSTA-460 --mode task-writer --apply')
        self.assertIsNone(hypertask_write_block(command, env=SESSION))

    def test_formatted_comment_passes(self):
        command = ('HYPERTASKS_JWT_TOKEN=tok hypertask comment add VSTA-460 --kind done '
                   '--markdown --body "**Done.**\\n\\n- Proof link."')
        self.assertIsNone(hypertask_write_block(command, env=SESSION))

    def test_read_only_commands_pass_without_token(self):
        for command in ('hypertask task list --project 13556', 'hypertask status',
                        'hypertask task get VSTA-460', 'hypertask comment list VSTA-460',
                        'hypertask --help'):
            self.assertIsNone(hypertask_write_block(command, env=SESSION), command)

    def test_activity_add_still_requires_identity_but_not_markdown(self):
        bare = 'hypertask activity add VSTA-460 --text "working on it"'
        self.assertEqual(hypertask_write_block(bare, env=SESSION), IDENTITY_MISSING)
        allowed = 'HYPERTASKS_JWT_TOKEN=tok ' + bare
        self.assertIsNone(hypertask_write_block(allowed, env=SESSION))


class PacerEndToEnd(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.home = Path(self.temp.name) / 'home'
        self.home.mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def run_hook(self, command):
        payload = {'tool_input': {'command': command}, 'cwd': self.temp.name}
        env = {**os.environ, 'HOME': str(self.home), 'MULTIBOT_SESSION_ID': 'session-1'}
        for name in ('HYPERTASKS_JWT_TOKEN', 'HYPERTASK_API_TOKEN', 'HYPERTASK_TOKEN'):
            env.pop(name, None)
        return subprocess.run([sys.executable, str(PACER)], input=json.dumps(payload),
                              capture_output=True, text=True, env=env, timeout=30)

    def test_pacer_blocks_unauthenticated_unformatted_write(self):
        result = self.run_hook('hypertask task create --project 13556 --title x '
                               '--description "bare wall of text"')
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn('Hypertask identity guard', result.stderr)

    def test_pacer_allows_authenticated_formatted_write(self):
        result = self.run_hook(
            'HYPERTASKS_JWT_TOKEN=tok hypertask task create --project 13556 --title x '
            '--markdown --description "## Problem\\n\\n- Short bullet."')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
