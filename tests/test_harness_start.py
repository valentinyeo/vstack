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
        self.assertIn('/create-formal-verification-skill', text)
        self.assertIn('/maintain-verification-skill', text)
        self.assertIn('/maintain-formal-verification-skill', text)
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

    def daemon(self, sessions, body=None, name='fake-multibotd'):
        """A stand-in multibotd in this scratch HOME. The real daemon never runs."""
        script = self.home / name
        script.write_text(body if body is not None
                          else '#!/bin/sh\ncat <<\'EOF\'\n' + json.dumps(sessions) + '\nEOF\n')
        script.chmod(0o755)
        return script

    def test_a_duplicate_live_session_warns_on_turn_one(self):
        repo = self.repo()
        (repo / 'nested').mkdir()
        sessions = [
            {'id': 'mine', 'title': 'Fix the widget', 'cwd': str(repo),
             'agent': 'claude', 'working': True},
            {'id': 'twin', 'title': 'fix the WIDGET', 'cwd': str(self.home / 'elsewhere'),
             'agent': 'claude', 'working': True},
            {'id': 'sibling', 'title': 'Other work', 'cwd': str(repo / 'nested'),
             'agent': 'codex', 'working': True},
            {'id': 'archived', 'title': 'Fix the widget', 'cwd': str(self.home),
             'agent': 'claude', 'working': True, 'archived': True},
            {'id': 'idle', 'title': 'Fix the widget', 'cwd': str(self.home),
             'agent': 'claude', 'working': False},
            {'id': 'shell', 'title': 'Fix the widget', 'cwd': str(self.home),
             'agent': 'shell', 'working': True},
            {'id': 'term-4', 'title': 'Fix the widget', 'cwd': str(self.home),
             'agent': 'claude', 'working': True},
            {'id': 'mine', 'title': 'Fix the widget', 'cwd': str(repo),
             'agent': 'claude', 'working': True},
        ]
        daemon = self.daemon(sessions)
        env = {**os.environ, 'HOME': str(self.home),
               'MULTIBOT_SESSION_ID': 'mine', 'MULTIBOT_BIN': str(daemon)}
        result = subprocess.run(
            [sys.executable, str(HOOK), '--harness', 'codex', '--event', 'start'],
            input=json.dumps({'session_id': 'dup', 'cwd': str(repo)}),
            capture_output=True, text=True, timeout=10, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        text = (json.loads(result.stdout)['hookSpecificOutput']['additionalContext'])
        self.assertIn('WARNING: Duplicate live session detected: ', text)
        self.assertIn('"fix the WIDGET" (twin, claude in ', text)
        self.assertIn('(sibling, codex in ', text)
        self.assertIn('Stop, do not edit shared files, and alert Valentin immediately.', text)
        for ignored in ('archived', 'idle', 'shell', 'term-4'):
            self.assertNotIn(f'({ignored},', text)
        self.assertLess(text.index('before your first reply'), text.index('Duplicate live session'))
        # Turn one only: the marker exists, so a second turn adds nothing.
        again = subprocess.run(
            [sys.executable, str(HOOK), '--harness', 'codex', '--event', 'start'],
            input=json.dumps({'session_id': 'dup', 'cwd': str(repo)}),
            capture_output=True, text=True, timeout=10, env=env)
        self.assertEqual(json.loads(again.stdout), {})

    def test_turn_one_warns_when_a_board_repo_has_no_recurring_loop(self):
        repo = self.repo('boardrepo')
        login = self.home / '.config/hypertask-agents/credentials/sessions'
        login.mkdir(parents=True)
        (login / 'boardrepo-agent-token').write_text('token\n')
        loops = self.home / 'loops'
        loops.mkdir()

        def context(session_id, tag, extra=None, session=None):
            env = {key: value for key, value in os.environ.items()
                   if key not in ('MULTIBOT_SESSION_ID', 'PLAN_PICK_WORKER',
                                  'AGENT_LOOP_STATE_DIR')}
            env.update(HOME=str(self.home), AGENT_LOOP_STATE_DIR=str(loops))
            if session is not None:
                env['MULTIBOT_SESSION_ID'] = session
            env.update(extra or {})
            result = subprocess.run(
                [sys.executable, str(HOOK), '--harness', 'codex', '--event', 'start'],
                input=json.dumps({'session_id': session_id, 'cwd': str(repo)}),
                capture_output=True, text=True, timeout=10, env=env)
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)['hookSpecificOutput']['additionalContext']

        missing = context('board-missing', 'one', session='loop-sess')
        self.assertIn('Mission loop missing:', missing)
        self.assertIn('recurring (once=false) agent-loop', missing)
        (loops / 'board.json').write_text(json.dumps(
            {'name': 'boardrepo-board', 'session': 'loop-sess', 'once': False}))
        self.assertNotIn('Mission loop missing:', context('board-armed', 'two', session='loop-sess'))
        self.assertNotIn('Mission loop missing:', context(
            'board-worker', 'three', extra={'PLAN_PICK_WORKER': '1'}, session='loop-sess'))
        self.assertNotIn('Mission loop missing:', context('board-no-id', 'four'))

    def test_a_duplicate_check_stays_silent_without_a_session_or_daemon(self):
        repo = self.repo()
        sessions = [{'id': 'mine', 'title': 'Fix the widget', 'cwd': str(repo),
                     'agent': 'claude', 'working': True},
                    {'id': 'twin', 'title': 'Fix the widget', 'cwd': str(repo),
                     'agent': 'claude', 'working': True}]
        daemon = self.daemon(sessions)

        def start(session_id, binary, tag):
            env = {key: value for key, value in os.environ.items()
                   if key not in ('MULTIBOT_SESSION_ID', 'MULTIBOT_BIN')}
            env.update(HOME=str(self.home), MULTIBOT_BIN=str(binary))
            if session_id is not None:
                env['MULTIBOT_SESSION_ID'] = session_id
            finished = subprocess.run(
                [sys.executable, str(HOOK), '--harness', 'codex', '--event', 'start'],
                input=json.dumps({'session_id': tag, 'cwd': str(repo)}),
                capture_output=True, text=True, timeout=10, env=env)
            self.assertEqual(finished.returncode, 0, finished.stderr)
            return json.loads(finished.stdout)['hookSpecificOutput']['additionalContext']

        # No MULTIBOT_SESSION_ID: nothing changes for a chat outside Multibot.
        self.assertNotIn('Duplicate live session', start(None, daemon, 'no-id'))
        self.assertNotIn('Duplicate live session', start('  ', daemon, 'blank-id'))
        # A missing daemon, a failing one, and non-JSON output all stay quiet.
        self.assertNotIn('Duplicate live session', start('mine', self.home / 'gone', 'missing'))
        broken = self.daemon(None, body='#!/bin/sh\nexit 3\n', name='broken-multibotd')
        self.assertNotIn('Duplicate live session', start('mine', broken, 'failing'))
        garbled = self.daemon(None, body='#!/bin/sh\necho not-json\n', name='garbled-multibotd')
        self.assertNotIn('Duplicate live session', start('mine', garbled, 'garbled'))
        object_json = self.daemon(None, body='#!/bin/sh\necho "{}"\n', name='object-multibotd')
        self.assertNotIn('Duplicate live session', start('mine', object_json, 'object'))
        # The real daemon is never needed: this one warns again with a fresh chat.
        self.assertIn('Duplicate live session', start('mine', daemon, 'real'))


if __name__ == '__main__':
    unittest.main()
