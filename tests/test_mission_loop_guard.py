"""A goal-owning session cannot stop idle below 100% without a persistent mission loop.

Valentin, 2026-12-03 (VSTA-420, /correct twice in the Poteto CI Advisor chat): goal-owning sessions
shipped one ticket, reported a scorecard under 100%, and stopped. They had armed only a `--once`
per-PR timer, so nothing woke them to finish the remaining waves. hooks/mission_loop_guard.py reads
the state files scripts/agent-loop writes and blocks a reply that reports open gaps or a sub-100%
scorecard unless a recurring (once=false) loop is armed for this MULTIBOT_SESSION_ID, or the reply is
explicitly `Blocked:` on Valentin.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'hooks'))
from mission_loop_guard import (MISSION_LOOP_MESSAGE, has_recurring_loop,  # noqa: E402
                                incomplete_goal_signals, mission_loop_violation, state_dir)

HOOK = ROOT / 'hooks/no-bare-ids.py'
SKILL = ROOT / 'skills/valentin-mode/SKILL.md'
SESSION = 'sess-1'
UNFINISHED = (
    'Scorecard is at 65% after shipping the first PR.',
    'We are 4 of 10 gaps done so far.',
    '3 open gaps remaining in the migration.',
    'Wave 2: 2 tickets left to ship.',
    'Progress: 80% complete.',
)
ALLOWED = (
    'Scorecard is at 100% complete with 0 open gaps remaining.',
    '10 of 10 gaps done.',
    'Blocked: waiting on Valentin to approve rotating the key.',
    'Waiting on Valentin for the pricing decision.',
    'Fixed the login bug and closed the ticket Done.',
)


class MissionLoopGuard(unittest.TestCase):
    def setUp(self):
        self.raw = tempfile.TemporaryDirectory()
        self.addCleanup(self.raw.cleanup)
        self.state = Path(self.raw.name)

    def env(self, session=SESSION, extra=None):
        clean = {key: value for key, value in os.environ.items()
                 if key not in ('MULTIBOT_SESSION_ID', 'PLAN_PICK_WORKER', 'AGENT_LOOP_STATE_DIR')}
        if session:
            clean['MULTIBOT_SESSION_ID'] = session
        return {**clean, 'AGENT_LOOP_STATE_DIR': str(self.state), **(extra or {})}

    def arm(self, name, session=SESSION, once=False):
        Path(self.state, f'{name}.json').write_text(
            json.dumps({'name': name, 'session': session, 'once': once}))

    def run_hook(self, text, env=None):
        return subprocess.run([sys.executable, str(HOOK)],
                              input=json.dumps({'last_assistant_message': text}),
                              capture_output=True, text=True, timeout=30, env=env or self.env())

    def blocked_by_hook(self, text, env=None):
        result = self.run_hook(text, env)
        self.assertEqual(result.returncode, 0, result.stderr)
        if not result.stdout.strip():
            return ''
        return json.loads(result.stdout).get('reason', '')

    def test_unfinished_work_is_blocked_without_a_recurring_loop(self):
        for text in UNFINISHED:
            with self.subTest(text=text):
                self.assertIn('no persistent recurring', self.blocked_by_hook(text))
                self.assertEqual(mission_loop_violation(text, self.env()), [text])

    def test_a_once_timer_or_another_session_loop_does_not_count(self):
        goal = UNFINISHED[0]
        self.arm('per-pr', once=True)
        self.assertIn('no persistent recurring', self.blocked_by_hook(goal))
        self.arm('other', session='sess-2', once=False)
        self.assertIn('no persistent recurring', self.blocked_by_hook(goal))
        self.assertFalse(has_recurring_loop(SESSION, self.env()))
        self.assertTrue(has_recurring_loop('sess-2', self.env()))

    def test_a_recurring_mission_loop_allows_unfinished_work(self):
        self.arm('mission', once=False)
        for text in UNFINISHED:
            with self.subTest(text=text):
                self.assertEqual(self.blocked_by_hook(text), '')
                self.assertEqual(mission_loop_violation(text, self.env()), [])
        self.assertTrue(has_recurring_loop(SESSION, self.env()))

    def test_finished_and_blocked_replies_pass(self):
        for text in ALLOWED:
            with self.subTest(text=text):
                self.assertEqual(self.blocked_by_hook(text), '')
                self.assertEqual(mission_loop_violation(text, self.env()), [])

    def test_quoted_and_inline_code_never_hold_a_session(self):
        for text in ('> Scorecard is at 65%.', '`Scorecard: 65%`',
                     'Run this:\n\n```\nScorecard is at 65%.\n```\n\nDone.'):
            with self.subTest(text=text):
                self.assertEqual(self.blocked_by_hook(text), '')

    def test_no_session_and_workers_are_untouched(self):
        for text in UNFINISHED:
            with self.subTest(text=text):
                self.assertEqual(self.blocked_by_hook(text, self.env(session=None)), '')
                self.assertEqual(self.blocked_by_hook(
                    text, self.env(extra={'PLAN_PICK_WORKER': '1'})), '')

    def test_unit_level_signals(self):
        self.assertEqual(incomplete_goal_signals('Scorecard is at 100%. No gaps left.'), [])
        self.assertEqual(incomplete_goal_signals('Gaps left: none.'), [])
        self.assertEqual(incomplete_goal_signals('0 open gaps remaining.'), [])
        self.assertEqual(incomplete_goal_signals('Never stop below 100%.'), [])
        self.assertEqual(incomplete_goal_signals('3 open gaps remaining. 2 tickets left to ship.'),
                         ['3 open gaps remaining.', '2 tickets left to ship.'])
        self.assertEqual(incomplete_goal_signals('0 of 4 gaps done.'), ['0 of 4 gaps done.'])
        self.assertEqual(incomplete_goal_signals('100% complete.'), [])
        self.assertEqual(MISSION_LOOP_MESSAGE.format(phrases='"x"').count('--once'), 2)

    def test_state_dir_honours_the_override_and_home(self):
        self.assertEqual(state_dir({'AGENT_LOOP_STATE_DIR': '/tmp/loops'}), Path('/tmp/loops'))
        self.assertEqual(state_dir({'HOME': '/home/tester'}),
                         Path('/home/tester/.local/state/agent-loop'))
        self.assertFalse(has_recurring_loop(SESSION, {'AGENT_LOOP_STATE_DIR': '/nope/missing'}))

    def test_a_once_only_loop_holds_even_a_clean_shipped_reply(self):
        self.arm('pecunia-vendors-deploy', once=True)
        text = 'The sortable Vendors overview page is live and verified with zero errors.'
        self.assertEqual(
            mission_loop_violation(text, self.env()),
            ['only --once loop(s) armed (pecunia-vendors-deploy) with no recurring loop'])
        self.assertIn('no persistent recurring', self.blocked_by_hook(text))

    def test_board_shipping_without_a_recurring_loop_is_blocked(self):
        raw = tempfile.TemporaryDirectory()
        self.addCleanup(raw.cleanup)
        home = Path(raw.name)
        login = home / '.config/hypertask-agents/credentials/sessions'
        login.mkdir(parents=True)
        (login / 'pecunia-oss-agent-token').write_text('token\n')
        repo = home / 'pecunia-oss'
        (repo / '.git').mkdir(parents=True)
        transcript = home / 'turn.jsonl'
        transcript.write_text(
            json.dumps({'type': 'USER_INPUT', 'content': 'ship the vendors page'}) + '\n'
            + json.dumps({'type': 'tool_use', 'content':
                          'hypertask task move PECU-16 --section Done && git push origin main'})
            + '\n')
        env = self.env(extra={'HOME': str(home)})
        payload = {'cwd': str(repo), 'transcript_path': str(transcript)}
        clean = 'Vendors overview is live and verified.'
        self.assertEqual(
            mission_loop_violation(clean, env, payload),
            ['shipped or updated board work with no recurring (once=false) mission/board loop armed'])
        self.assertEqual(mission_loop_violation(
            'No, UK residential rent does not need a monthly invoice.',
            env, {'cwd': str(home / 'scratch')}), [])
        for reply in ('Closed Done; board is clear with 0 open tickets.',
                      'Blocked: waiting on Valentin'):
            with self.subTest(reply=reply):
                self.assertEqual(mission_loop_violation(reply, env, payload), [])
        self.arm('pecunia-board', once=False)
        self.assertEqual(mission_loop_violation(clean, env, payload), [])

    def test_skill_and_rule_table_name_the_guard(self):
        body = SKILL.read_text()
        for phrase in ('poteto-mode/playbooks/autonomous-run.md', '~/.local/bin/agent-loop',
                       'never a centralized host daemon', 'once=false', 'persistent recurring',
                       'MULTIBOT_SESSION_ID', 'Blocked:'):
            self.assertIn(phrase, body)
        self.assertIn('hooks/mission_loop_guard.py', (ROOT / 'CLAUDE.md').read_text())


if __name__ == '__main__':
    unittest.main()
