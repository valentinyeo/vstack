"""Only heavy build/test commands are blocked, across harness payloads."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / 'hooks/pacer-guard.py'


class PacerGuard(unittest.TestCase):
    def run_hook(self, data, harness='codex'):
        return subprocess.run([sys.executable, str(HOOK), '--harness', harness],
                              input=json.dumps(data), capture_output=True, text=True, timeout=10)

    def test_heavy_commands_block_with_or_without_wrappers(self):
        commands = ['cargo test', 'cargo build --release', 'pnpm build', 'pnpm run build',
                    'npm test', 'pytest -q', 'python3 -m pytest', 'python3 -m unittest',
                    'unittest', 'timeout 60 cargo test', 'env CI=1 npm test',
                    "bash -lc 'pnpm build'", 'git status && pytest', 'pwd\ncargo build']
        for command in commands:
            with self.subTest(command=command):
                result = self.run_hook({'tool_input': {'command': command}})
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn('GitHub-hosted runners', result.stderr)

    def test_edits_and_light_commands_pass(self):
        for data in ({'tool_name': 'Edit', 'tool_input': {'file_path': 'app.py'}},
                     {'tool_name': 'apply_patch', 'tool_input': {'patch': '*** Update File: app.ts'}},
                     *({'tool_input': {'command': command}} for command in (
                         'echo text > app.py', 'git merge feature', 'npm install', 'pnpm lint',
                         'python3 hooks/pacer-guard.py --self-test', 'echo cargo test',
                         'gh pr checks 123', 'cat README.md',
                         "cat > brief.txt <<'EOF'\npytest tests\nEOF"))):
            with self.subTest(data=data):
                self.assertEqual(self.run_hook(data).returncode, 0)

    def test_codex_argv_and_agy_commandline_are_understood(self):
        result = self.run_hook({'arguments': json.dumps({'argv': ['cargo', 'test']})})
        self.assertEqual(result.returncode, 2)
        result = self.run_hook({'toolCall': {'args': {'CommandLine': 'pnpm build'}}}, 'agy')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)['decision'], 'deny')

    def test_bad_input_fails_open(self):
        for data in (None, [], {}, {'tool_input': 42}, {'tool_input': {'command': ['cargo', 1]}}):
            with self.subTest(data=data):
                result = self.run_hook(data)
                self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
