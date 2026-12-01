"""Startup injects personal rules, without arming a board loop."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / 'hooks/harness-start.py'


class HarnessStart(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        version = self.home / '.local/state/vstack/skills/valentin-mode/version.sh'
        version.parent.mkdir(parents=True)
        version.write_text('echo "valentin-mode v999 (latest)"\n')

    def run_hook(self, payload, harness='codex'):
        return subprocess.run([sys.executable, str(HOOK), '--harness', harness, '--event', 'start'],
                              input=json.dumps(payload), capture_output=True, text=True, timeout=10,
                              env={**os.environ, 'HOME': str(self.home)})

    def test_codex_injects_version_and_skill_once_per_session(self):
        result = self.run_hook({'session_id': 'one'})
        self.assertEqual(result.returncode, 0, result.stderr)
        output = json.loads(result.stdout)['hookSpecificOutput']
        self.assertEqual(output['hookEventName'], 'SessionStart')
        self.assertIn('valentin-mode v999 (latest)', output['additionalContext'])
        self.assertIn('valentin-mode/SKILL.md', output['additionalContext'])
        self.assertIn('poteto-mode', output['additionalContext'])
        self.assertIn('before your first reply', output['additionalContext'])
        self.assertNotIn('loop', output['additionalContext'])
        self.assertEqual(json.loads(self.run_hook({'session_id': 'one'}).stdout), {})
        self.assertIn('hookSpecificOutput', json.loads(self.run_hook({'session_id': 'two'}).stdout))

    def test_antigravity_injects_once_per_conversation(self):
        payload = {'conversationId': 'agy-one'}
        result = self.run_hook(payload, 'agy')
        text = json.loads(result.stdout)['injectSteps'][0]['systemMessage']['systemMessage']
        self.assertIn('valentin-mode v999 (latest)', text)
        self.assertIn('poteto-mode', text)
        self.assertEqual(json.loads(self.run_hook(payload, 'agy').stdout), {})

    def test_missing_session_does_not_suppress_future_chats(self):
        for _ in range(2):
            self.assertIn('hookSpecificOutput', json.loads(self.run_hook({}).stdout))

    def test_malformed_input_fails_open(self):
        result = subprocess.run([sys.executable, str(HOOK)], input='bad json', text=True,
                                capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout), {})

    def test_pi_extension_reads_version_without_deleted_startup_hooks(self):
        text = (ROOT / 'skills/valentin-mode/pi-start.ts').read_text()
        self.assertIn('"version.sh"', text)
        self.assertIn('valentin-mode/SKILL.md', text)
        self.assertIn('poteto-mode', text)
        self.assertNotIn('harness-start.py', text)


if __name__ == '__main__':
    unittest.main()
