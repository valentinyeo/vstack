"""Startup injects the personal version once, then one line when it changes."""
import hashlib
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
        self.version = self.home / '.local/state/vstack/skills/valentin-mode/version.sh'
        self.version.parent.mkdir(parents=True)
        self.say('valentin-mode v999 (latest)')
        for tail in ('.gemini/config/skills', '.codex/skills', '.claude/skills'):
            skill = self.home / tail / 'valentin-mode/SKILL.md'
            skill.parent.mkdir(parents=True)
            skill.write_text('---\nname: valentin-mode\n---\n')

    def say(self, line):
        self.version.write_text('echo "%s"\n' % line)

    def marker(self, session):
        key = hashlib.sha256(session.encode()).hexdigest()[:32]
        return self.home / '.local/state/vstack/harness-start' / key

    def run_hook(self, payload, harness='codex', event='start'):
        return subprocess.run(
            [sys.executable, str(HOOK), '--harness', harness, '--event', event],
            input=json.dumps(payload), capture_output=True, text=True, timeout=10,
            env={**os.environ, 'HOME': str(self.home)})

    def text(self, payload, harness='codex', event='start'):
        """The context a harness shows the chat, whatever its output shape."""
        result = self.run_hook(payload, harness, event)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        if harness == 'agy':
            return data['injectSteps'][0]['systemMessage']['systemMessage']
        return data['hookSpecificOutput']['additionalContext']

    def raw(self, payload, harness='codex', event='start'):
        result = self.run_hook(payload, harness, event)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_codex_injects_version_and_skill_once_per_session(self):
        output = self.raw({'session_id': 'one'})
        self.assertEqual(output['hookSpecificOutput']['hookEventName'], 'SessionStart')
        text = output['hookSpecificOutput']['additionalContext']
        self.assertIn('valentin-mode v999 (latest)', text)
        self.assertIn('valentin-mode/SKILL.md', text)
        self.assertIn('poteto-mode', text)
        self.assertIn('before your first reply', text)
        self.assertNotIn('loop', text)
        self.assertEqual(self.marker('one').read_text().strip(), 'v999')
        self.assertEqual(self.raw({'session_id': 'one'}), {})
        self.assertIn('hookSpecificOutput', self.raw({'session_id': 'two'}))

    def test_antigravity_injects_once_per_conversation(self):
        payload = {'conversationId': 'agy-one'}
        text = self.text(payload, 'agy')
        self.assertIn('valentin-mode v999 (latest)', text)
        self.assertIn('poteto-mode', text)
        self.assertIn('.gemini/config/skills/valentin-mode/SKILL.md', text)
        self.assertEqual(self.raw(payload, 'agy'), {})

    def test_a_version_bump_sends_one_line_to_an_active_chat(self):
        self.text({'session_id': 'bump'}, 'claude', 'prompt')
        self.say('valentin-mode v1000 (latest)')
        result = self.raw({'session_id': 'bump'}, 'claude', 'prompt')
        output = result['hookSpecificOutput']
        self.assertEqual(output['hookEventName'], 'UserPromptSubmit')
        self.assertEqual(
            output['additionalContext'],
            'Valentin mode updated from v999 to v1000. '
            'Re-read ~/.claude/skills/valentin-mode/SKILL.md before continuing.')
        self.assertEqual(self.marker('bump').read_text().strip(), 'v1000')
        self.assertEqual(self.raw({'session_id': 'bump'}, 'claude', 'prompt'), {})

    def test_a_legacy_empty_marker_counts_as_an_update(self):
        mark = self.marker('legacy')
        mark.parent.mkdir(parents=True)
        mark.write_text('')
        text = self.text({'session_id': 'legacy'}, 'codex', 'prompt')
        self.assertEqual(
            text, 'Valentin mode updated to v999. '
                  'Re-read ~/.codex/skills/valentin-mode/SKILL.md before continuing.')
        self.assertEqual(mark.read_text().strip(), 'v999')
        self.assertEqual(self.raw({'session_id': 'legacy'}, 'codex', 'prompt'), {})

    def test_a_missing_skill_falls_back_to_the_claude_path(self):
        (self.home / '.codex/skills/valentin-mode/SKILL.md').unlink()
        text = self.text({'session_id': 'codex-start'}, 'codex', 'start')
        self.assertIn('~/.claude/skills/valentin-mode/SKILL.md', text)

    def test_each_harness_and_event_keeps_its_output_shape(self):
        cases = {
            ('agy', 'start'): None,
            ('agy', 'prompt'): None,
            ('claude', 'start'): 'SessionStart',
            ('claude', 'prompt'): 'UserPromptSubmit',
            ('codex', 'start'): 'SessionStart',
            ('codex', 'prompt'): 'UserPromptSubmit',
        }
        for (harness, event), name in cases.items():
            with self.subTest(harness=harness, event=event):
                data = self.raw({'session_id': f'{harness}-{event}'}, harness, event)
                if harness == 'agy':
                    step = data['injectSteps'][0]['systemMessage']
                    self.assertIn('SKILL.md', step['systemMessage'])
                    self.assertEqual(data['terminationBehavior'], '')
                else:
                    self.assertEqual(data['hookSpecificOutput']['hookEventName'], name)
                    self.assertIn('SKILL.md', data['hookSpecificOutput']['additionalContext'])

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
