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

    def readiness(self, exit_code, line='Ship readiness: verify, board-login; run /ship-ready'):
        """A chat's own ready-check stand-in: this session writes it, nothing runs it."""
        script = self.home / '.local/bin/ship-ready-check'
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text(f'print({line!r})\nraise SystemExit({exit_code})\n')
        return script

    def repo(self, name='repo'):
        path = self.home / name
        (path / '.git').mkdir(parents=True)
        return path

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

    def test_turn_one_in_an_unready_repo_adds_the_red_line_and_coding_gate(self):
        self.readiness(1)
        text = self.text({'session_id': 'red', 'cwd': str(self.repo())})
        self.assertIn('valentin-mode v999 (latest)', text)
        self.assertIn('Ship readiness: verify, board-login; run /ship-ready', text)
        self.assertIn('You may answer pure questions immediately', text)
        self.assertIn('/create-verification-skill when verify is red', text)
        self.assertLess(text.index('before your first reply'), text.index('Ship readiness:'))

    def test_turn_one_stays_quiet_when_the_repo_is_ready(self):
        self.readiness(0)
        text = self.text({'session_id': 'green', 'cwd': str(self.repo())})
        self.assertIn('valentin-mode v999 (latest)', text)
        self.assertNotIn('Ship readiness', text)
        self.assertNotIn('before editing code', text)

    def test_turn_one_stays_quiet_and_costs_nothing_outside_a_git_repo(self):
        self.readiness(1)
        outside = self.home / 'scratch'
        outside.mkdir()
        text = self.text({'session_id': 'outside', 'cwd': str(outside)})
        self.assertNotIn('Ship readiness', text)
        # A ready-check that would hang proves the audit never started it.
        slow = self.home / '.local/bin/ship-ready-check'
        slow.write_text('import time\ntime.sleep(30)\nraise SystemExit(1)\n')
        self.assertEqual(self.text({'session_id': 'outside-two', 'cwd': str(outside)}).count('scratch'), 0)
        self.assertNotIn('Ship readiness', self.text({'session_id': 'outside-three', 'cwd': str(self.home / 'gone')}))

    def test_turn_one_falls_back_to_the_checkout_and_fails_open(self):
        # Without ~/.local/bin the audit uses the checkout's own copy, which has
        # no lane or login for this scratch HOME, so the line stays red.
        text = self.text({'session_id': 'fallback', 'cwd': str(self.repo())})
        self.assertIn('Ship readiness:', text)
        broken = self.readiness(1)
        broken.write_text('raise RuntimeError("boom")\n')
        text = self.text({'session_id': 'broken', 'cwd': str(self.repo('repo-two'))})
        self.assertIn('valentin-mode v999 (latest)', text)
        self.assertNotIn('Ship readiness', text)
        self.assertEqual(self.marker('broken').read_text().strip(), 'v999')

    def test_the_audit_never_runs_on_a_repeat_unchanged_turn(self):
        self.readiness(1)
        repo = self.repo()
        first = self.text({'session_id': 'repeat', 'cwd': str(repo)})
        self.assertIn('Ship readiness', first)
        self.assertEqual(self.raw({'session_id': 'repeat', 'cwd': str(repo)}), {})
        self.assertEqual(self.raw({'session_id': 'repeat', 'cwd': str(repo)}, 'claude', 'prompt'), {})
        self.assertEqual(self.raw({'session_id': 'repeat', 'cwd': str(repo)}, 'agy', 'start'), {})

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
