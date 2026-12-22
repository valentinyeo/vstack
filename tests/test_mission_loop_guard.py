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
from mission_loop_guard import (DRAIN_IDLE_MESSAGE, DRAIN_LOOP_OFF_MESSAGE,  # noqa: E402
                                MISSION_LOOP_MESSAGE, PULSE_FOOTER_MISSING_MESSAGE,
                                STOP_TIMESTAMP_MESSAGE, has_active_progress_watcher,
                                has_recurring_loop, incomplete_goal_signals,
                                live_session_worker_count, mission_loop_violation, pulse_dir,
                                read_session_pulse, state_dir, waiting_on_open_pr_ci)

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
    'Blocked: waiting on Valentin to approve rotating the key (20:05 CET).',
    'Waiting on Valentin for the pricing decision (20:05 CET).',
    'Fixed the login bug and closed the ticket Done.',
)


class MissionLoopGuard(unittest.TestCase):
    def setUp(self):
        self.raw = tempfile.TemporaryDirectory()
        self.addCleanup(self.raw.cleanup)
        self.state = Path(self.raw.name)

    def env(self, session=SESSION, extra=None):
        clean = {key: value for key, value in os.environ.items()
                 if key not in ('MULTIBOT_SESSION_ID', 'PLAN_PICK_WORKER',
                                'AGENT_LOOP_STATE_DIR', 'BOARD_PULSE_DIR',
                                'BOARD_PULSE_WORKERS_JSON')}
        if session:
            clean['MULTIBOT_SESSION_ID'] = session
        return {**clean, 'AGENT_LOOP_STATE_DIR': str(self.state),
                'BOARD_PULSE_DIR': str(self.state / 'pulses'),
                'BOARD_PULSE_WORKERS_JSON': '{}', **(extra or {})}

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
                      'Blocked on you (20:05 CET): waiting on Valentin'):
            with self.subTest(reply=reply):
                self.assertEqual(mission_loop_violation(reply, env, payload), [])
        self.arm('pecunia-board', once=False)
        self.assertEqual(mission_loop_violation(clean, env, payload), [])

    def test_view_pulse_drains_continuous_work(self):
        import time
        pulses = self.state / 'pulses'
        pulses.mkdir()
        env = self.env(extra={'BOARD_PULSE_DIR': str(pulses)})
        footer = 'Open: 5 · Done: 1h 0 · 3h 0 · 6h 0 · 12h 0 · Loop: on (5m) · 20:05 CET'
        clean = f'Checked the board.\n\n{footer}'
        wake = self.state / 'wake.jsonl'
        wake.write_text(json.dumps({
            'type': 'USER_INPUT', 'content': '[Message from CLI] drain the view'}) + '\n')
        detached = self.state / 'detached.jsonl'
        detached.write_text(
            json.dumps({'type': 'USER_INPUT', 'content': '[Message from CLI] drain the view'})
            + '\n' + json.dumps({'type': 'tool_use', 'content':
                                  'plan-pick --detached --run VSTA-1'}) + '\n')
        payload = {'transcript_path': str(wake)}

        def pulse(**fields):
            (pulses / f'session-{SESSION}.json').write_text(json.dumps(
                {'updated_at': time.time(), **fields}))

        # a) Loop OFF with actionable tickets blocks with the loop-off message.
        pulse(open=5, actionable=5, active_workers=0)
        self.assertEqual(mission_loop_violation(clean, env), [DRAIN_LOOP_OFF_MESSAGE])
        self.assertIn('agent-loop start', self.blocked_by_hook(clean, env))
        self.assertIn('--view <slug>', self.blocked_by_hook(clean, env))
        # VSTA-482: a pure human question with Loop: OFF and actionable tickets passes.
        question = self.state / 'monzo.jsonl'
        question.write_text(json.dumps({
            'type': 'USER_INPUT',
            'content': 'Did you ever reply to me when I asked how we can remove Monzo?'}) + '\n')
        answer = f'**No, I never replied to the Monzo question.**\n\n{clean}'
        self.assertEqual(mission_loop_violation(
            answer, env, {'transcript_path': str(question)}), [])
        # CLI wakes and payload=None still hit the Loop: OFF block.
        self.assertEqual(mission_loop_violation(clean, env, payload), [DRAIN_LOOP_OFF_MESSAGE])
        # b) Recurring loop armed, idle loop-wake turn still blocks.
        self.arm('mission', once=False)
        self.assertEqual(mission_loop_violation(clean, env, payload), [DRAIN_IDLE_MESSAGE])
        self.assertIn('plan-pick --detached', self.blocked_by_hook(
            f'Open: 5 actionable tickets remain.\n\n{footer}', env))
        # A pure human read-only Q&A turn with no wake or board report passes.
        self.assertEqual(mission_loop_violation(clean, env), [])
        # c) A turn that launched a detached worker is allowed.
        self.assertEqual(
            mission_loop_violation(clean, env, {'transcript_path': str(detached)}), [])
        # d) Active workers on the view are allowed.
        pulse(open=20, actionable=20, active_workers=4)
        self.assertEqual(mission_loop_violation(clean, env, payload), [])
        # e) A gated queue with no actionable tickets is allowed even with Loop OFF.
        Path(self.state, 'mission.json').unlink()
        pulse(open=5, actionable=0, active_workers=0)
        self.assertEqual(mission_loop_violation(clean, env, payload), [])
        # f) An explicit Blocked: escalation with a local time and footer is allowed.
        pulse(open=5, actionable=5, active_workers=0)
        self.assertEqual(mission_loop_violation(
            'Blocked on you (20:05 CET): waiting on Valentin for the design pick.\n\n'
            + footer, env, payload), [])
        # g) A stale pulse fails open.
        pulse(updated_at=time.time() - 3600, open=5, actionable=5, active_workers=0)
        self.assertEqual(mission_loop_violation(clean, env, payload), [])
        self.assertIsNone(read_session_pulse(SESSION, env))
        self.assertEqual(pulse_dir({'BOARD_PULSE_DIR': '/tmp/pulses'}), Path('/tmp/pulses'))
        self.assertEqual(pulse_dir({'HOME': '/home/tester'}),
                         Path('/home/tester/.local/state/board-pulse'))

    def test_live_systemd_workers_override_stale_zero_in_drain_guard(self):
        import time
        pulses = self.state / 'pulses'
        pulses.mkdir()
        footer = 'Open: 5 · Done: 1h 0 · 3h 0 · 6h 0 · 12h 0 · Loop: on (5m) · 20:05 CET'
        clean = f'Checked the board.\n\n{footer}'
        wake = self.state / 'wake.jsonl'
        wake.write_text(json.dumps({
            'type': 'USER_INPUT', 'content': '[Message from CLI] drain the view'}) + '\n')
        (pulses / f'session-{SESSION}.json').write_text(json.dumps({
            'updated_at': time.time(), 'actionable': 5, 'active_workers': 0}))
        self.arm('board', once=False)
        payload = {'transcript_path': str(wake)}
        live_env = self.env(extra={'BOARD_PULSE_WORKERS_JSON': json.dumps({SESSION: 2})})
        self.assertEqual(mission_loop_violation(clean, live_env, payload), [])
        self.assertEqual(live_session_worker_count(SESSION, live_env), 2)
        other_env = self.env(extra={
            'BOARD_PULSE_WORKERS_JSON': json.dumps({'other-sess': 3})})
        self.assertEqual(mission_loop_violation(clean, other_env, payload),
                         [DRAIN_IDLE_MESSAGE])
        null_env = self.env(extra={'BOARD_PULSE_WORKERS_JSON': 'null'})
        self.assertEqual(mission_loop_violation(clean, null_env, payload),
                         [DRAIN_IDLE_MESSAGE])
        Path(self.state, 'board.json').unlink()
        self.assertEqual(mission_loop_violation(clean, live_env, payload),
                         [DRAIN_LOOP_OFF_MESSAGE])

    def test_armed_pr_ci_deploy_watcher_allows_draining(self):
        import time
        pulses = self.state / 'pulses'
        pulses.mkdir()
        env = self.env(extra={'BOARD_PULSE_DIR': str(pulses)})
        footer = 'Open: 1 · Done: 1h 0 · 3h 0 · 6h 0 · 12h 0 · Loop: on (5m) · 20:05 CET'
        reply = f'Checked the board.\n\n{footer}'
        wake = self.state / 'wake.jsonl'
        wake.write_text(json.dumps({
            'type': 'USER_INPUT', 'content': '[Message from CLI] drain the view'}) + '\n')
        (pulses / f'session-{SESSION}.json').write_text(json.dumps({
            'updated_at': time.time(), 'actionable': 1, 'active_workers': 0}))
        self.arm('board', once=False)
        for check in (
                'agent-loop check pr --repo o/r --pr 42 --mode ready',
                'agent-loop check ci --repo o/r --pr 42',
                'agent-loop check deploy --repo o/r --run 9',
                'wait-checks o/r 42'):
            with self.subTest(check=check):
                Path(self.state, 'watcher.json').write_text(json.dumps({
                    'name': 'watcher', 'session': SESSION, 'once': True, 'check': check}))
                self.assertTrue(has_active_progress_watcher(SESSION, env))
                self.assertEqual(mission_loop_violation(
                    reply, env, {'transcript_path': str(wake)}), [])
        # Another session's watcher never counts for this session.
        Path(self.state, 'watcher.json').write_text(json.dumps({
            'name': 'watcher', 'session': 'sess-2', 'once': True,
            'check': 'agent-loop check deploy --repo o/r'}))
        self.assertFalse(has_active_progress_watcher(SESSION, env))
        self.assertEqual(mission_loop_violation(
            reply, env, {'transcript_path': str(wake)}), [DRAIN_IDLE_MESSAGE])
        # A PR watcher without a recurring loop still hits the Loop: OFF block.
        Path(self.state, 'watcher.json').write_text(json.dumps({
            'name': 'watcher', 'session': SESSION, 'once': True,
            'check': 'agent-loop check pr --repo o/r --pr 42'}))
        Path(self.state, 'board.json').unlink()
        self.assertEqual(mission_loop_violation(
            reply, env, {'transcript_path': str(wake)}), [DRAIN_LOOP_OFF_MESSAGE])

    def test_waiting_on_open_pr_ci_allows_draining(self):
        import time
        pulses = self.state / 'pulses'
        pulses.mkdir()
        env = self.env(extra={'BOARD_PULSE_DIR': str(pulses)})
        footer = 'Open: 2 · Done: 1h 0 · 3h 0 · 6h 0 · 12h 0 · Loop: on (5m) · 20:05 CET'
        pr_reply = (
            'Both Doing cards are on open PRs running CI: '
            'https://github.com/o/r/pull/42 and https://github.com/o/r/pull/43.\n\n'
            + footer)
        wake = self.state / 'wake.jsonl'
        wake.write_text(json.dumps({
            'type': 'USER_INPUT', 'content': '[Message from CLI] drain the view'}) + '\n')
        self.arm('board', once=False)

        def pulse(**fields):
            (pulses / f'session-{SESSION}.json').write_text(json.dumps(
                {'updated_at': time.time(), **fields}))

        pulse(actionable=2, active_workers=0,
              breakdown={'todo': 0, 'doing': 2, 'review': 0})
        self.assertTrue(waiting_on_open_pr_ci(
            {'breakdown': {'todo': 0, 'doing': 2, 'review': 0}}, pr_reply))
        self.assertEqual(mission_loop_violation(
            pr_reply, env, {'transcript_path': str(wake)}), [])
        # A Todo card means the view is not only waiting on PR checks.
        pulse(actionable=3, active_workers=0,
              breakdown={'todo': 1, 'doing': 2, 'review': 0})
        self.assertEqual(mission_loop_violation(
            pr_reply, env, {'transcript_path': str(wake)}), [DRAIN_IDLE_MESSAGE])
        # Abandoned Doing cards with no GitHub PR link still block.
        pulse(actionable=2, active_workers=0,
              breakdown={'todo': 0, 'doing': 2, 'review': 0})
        plain = f'Both Doing cards look stuck with no PR yet.\n\n{footer}'
        self.assertFalse(waiting_on_open_pr_ci(
            {'breakdown': {'todo': 0, 'doing': 2, 'review': 0}}, plain))
        self.assertEqual(mission_loop_violation(
            plain, env, {'transcript_path': str(wake)}), [DRAIN_IDLE_MESSAGE])

    def test_board_session_with_fresh_pulse_must_include_view_or_board_footer(self):
        import time
        pulses = self.state / 'pulses'
        pulses.mkdir()
        env = self.env(extra={'BOARD_PULSE_DIR': str(pulses)})
        plain = 'Checked the board.'
        # No pulse file: a plain reply is allowed.
        self.assertEqual(mission_loop_violation(plain, env), [])
        self.assertEqual(self.blocked_by_hook(plain, env), '')
        # Stale pulse file: a plain reply is allowed.
        (pulses / f'session-{SESSION}.json').write_text(json.dumps({
            'updated_at': time.time() - 3600, 'filters': {'scope': 'view'}}))
        self.assertEqual(mission_loop_violation(plain, env), [])
        # Fresh view pulse without the footer blocks.
        (pulses / f'session-{SESSION}.json').write_text(json.dumps({
            'updated_at': time.time(), 'filters': {'scope': 'view'}}))
        self.assertEqual(mission_loop_violation(plain, env),
                         [PULSE_FOOTER_MISSING_MESSAGE])
        self.assertIn('board-pulse --session "$MULTIBOT_SESSION_ID"',
                      self.blocked_by_hook(plain, env))
        # Fresh view pulse with a bare Open footer still blocks.
        bare = 'Checked the board.\n\n' + (
            'Open: 5 · Done: 1h 0 · 3h 0 · 6h 0 · 12h 0 · Loop: on (15m) · 20:05 CET')
        self.assertEqual(mission_loop_violation(bare, env),
                         [PULSE_FOOTER_MISSING_MESSAGE])
        # Fresh view pulse with the full View footer is allowed.
        view = (
            'Checked the view.\n\nView: [HT Product Lead]'
            '(https://app.hypertask.ai/project?id=15&view=ht-product-lead) '
            'Open: 5 · Done: 1h 0 · 3h 0 · 6h 0 · 12h 0 · 3 workers · '
            'Loop: on (15m) · 20:05 CET')
        self.assertEqual(mission_loop_violation(view, env), [])
        self.assertEqual(self.blocked_by_hook(view, env), '')
        # Fresh whole-board pulse with the full Board footer is allowed.
        (pulses / f'session-{SESSION}.json').write_text(json.dumps({
            'updated_at': time.time(), 'filters': {'scope': 'whole-board'}}))
        board = (
            'Checked the board.\n\nBoard: [Vstack]'
            '(https://app.hypertask.ai/project?id=13556) '
            'Open: 2 · Done: 1h 1 · 3h 1 · 6h 1 · 12h 1 · '
            'Loop: on (5m) · 20:05 CET')
        self.assertEqual(mission_loop_violation(board, env), [])
        self.assertEqual(self.blocked_by_hook(board, env), '')

    def test_stopped_and_blocked_replies_need_a_local_timestamp(self):
        untimed = 'Blocked: waiting on Valentin for the design pick.'
        self.assertEqual(mission_loop_violation(untimed, self.env()), [STOP_TIMESTAMP_MESSAGE])
        self.assertIn(STOP_TIMESTAMP_MESSAGE, self.blocked_by_hook(untimed))
        for text in (
                'Blocked on you (20:05 CET): waiting on Valentin for the design pick.',
                'Stopped at 20:05 CET: board is clear.',
                'Paused at 19:58: waiting on CI.',
                'Blocked: waiting on Valentin.\n\nBoard: [Vstack]'
                '(https://app.hypertask.ai/project?id=13556) Open: 1 · Done: 1h 0'
                ' · 3h 0 · 6h 0 · 12h 0 · Loop: on (5m) · 20:05 CET'):
            with self.subTest(text=text):
                self.assertEqual(self.blocked_by_hook(text), '')
                self.assertEqual(mission_loop_violation(text, self.env()), [])
        for text in (
                'Stopped: board is clear.',
                'Paused: waiting on CI.',
                'Blocked: waiting on Valentin.\n\nBoard: [Vstack]'
                '(https://app.hypertask.ai/project?id=13556) Open: 1 · Done: 1h 0'
                ' · 3h 0 · 6h 0 · 12h 0 · Loop: on (5m)'):
            with self.subTest(text=text):
                self.assertEqual(mission_loop_violation(text, self.env()),
                                 [STOP_TIMESTAMP_MESSAGE])

    def _board_login_repo(self, home, slug='vstack'):
        login = home / '.config/hypertask-agents/credentials/sessions'
        login.mkdir(parents=True, exist_ok=True)
        (login / f'{slug}-agent-token').write_text('token\n')
        repo = home / slug
        (repo / '.git').mkdir(parents=True, exist_ok=True)
        return repo

    def _antigravity_readonly_transcript(self, path):
        path.write_text('\n'.join([
            json.dumps({'type': 'USER_INPUT',
                        'content': 'review skills/valentin-mode/SKILL.md'}),
            json.dumps({'type': 'PLANNER_RESPONSE', 'tool_calls': [
                {'name': 'read_file', 'args': {
                    'Path': 'skills/valentin-mode/SKILL.md'}},
                {'name': 'run_command', 'args': {
                    'CommandLine': 'gh api repos/o/r/pulls?per_page=30'}},
                {'name': 'run_command', 'args': {
                    'CommandLine': 'curl -s https://example.com'}},
            ]}),
            json.dumps({'type': 'GENERIC', 'content': (
                'skills/valentin-mode/SKILL.md plan-pick --detached --run VSTA-1 '
                'agent-loop start --name x --once hypertask task create '
                'board-check app.hypertask.ai/detail/project-13556')}),
        ]) + '\n')
        return path

    def _claude_readonly_transcript(self, path):
        path.write_text('\n'.join([
            json.dumps({'type': 'user', 'message': {'role': 'user', 'content': [
                {'type': 'text', 'text': 'review skills/valentin-mode/SKILL.md'}]}}),
            json.dumps({'type': 'assistant', 'message': {'role': 'assistant', 'content': [
                {'type': 'tool_use', 'id': 't1', 'name': 'Read',
                 'input': {'file_path': 'skills/valentin-mode/SKILL.md'}}]}}),
            json.dumps({'type': 'user', 'message': {'role': 'user', 'content': [
                {'type': 'tool_result', 'tool_use_id': 't1', 'content': (
                    'plan-pick --detached --run VSTA-1 agent-loop start --name x --once '
                    'hypertask task create board-check app.hypertask.ai/detail/project-13556')}]}}),
            json.dumps({'type': 'assistant', 'message': {'role': 'assistant', 'content': [
                {'type': 'tool_use', 'id': 't2', 'name': 'Bash',
                 'input': {'command': 'curl -s https://example.com'}}]}}),
        ]) + '\n')
        return path

    def test_read_only_skill_reads_do_not_trip_active_work_or_once_start(self):
        raw = tempfile.TemporaryDirectory()
        self.addCleanup(raw.cleanup)
        home = Path(raw.name)
        repo = self._board_login_repo(home)
        non_board = home / 'scratch'
        (non_board / '.git').mkdir(parents=True)
        antigravity = self._antigravity_readonly_transcript(home / 'antigravity.jsonl')
        claude = self._claude_readonly_transcript(home / 'claude.jsonl')
        env = self.env(extra={'HOME': str(home)})
        clean = 'Checked the skill and the open PRs.'
        for repo_path in (repo, non_board):
            for label, transcript in (('antigravity', antigravity), ('claude', claude)):
                with self.subTest(repo=repo_path.name, transcript=label):
                    self.assertEqual(mission_loop_violation(clean, env, {
                        'cwd': str(repo_path),
                        'transcript_path': str(transcript)}), [])

    def test_real_shell_tool_calls_still_trip_mission_loop_guard(self):
        raw = tempfile.TemporaryDirectory()
        self.addCleanup(raw.cleanup)
        home = Path(raw.name)
        repo = self._board_login_repo(home)
        env = self.env(extra={'HOME': str(home)})
        clean = 'Shipped the update.'
        cases = (
            ('antigravity-push', 'hypertask task update VSTA-1 --section Done && '
             'git push origin main', 'ag'),
            ('antigravity-once', 'agent-loop start --name x --once', 'ag'),
            ('claude-push', 'git push origin main', 'claude'),
            ('claude-once', 'agent-loop start --name x --once', 'claude'),
        )
        for label, command, kind in cases:
            transcript = home / f'{label}.jsonl'
            if kind == 'ag':
                transcript.write_text('\n'.join([
                    json.dumps({'type': 'USER_INPUT', 'content': 'ship it'}),
                    json.dumps({'type': 'PLANNER_RESPONSE', 'tool_calls': [
                        {'name': 'run_command', 'args': {'CommandLine': command}}]}),
                ]) + '\n')
            else:
                transcript.write_text('\n'.join([
                    json.dumps({'type': 'user',
                                'message': {'role': 'user', 'content': 'ship it'}}),
                    json.dumps({'type': 'assistant', 'message': {
                        'role': 'assistant', 'content': [
                            {'type': 'tool_use', 'name': 'Bash',
                             'input': {'command': command}}]}}),
                ]) + '\n')
            payload = {'cwd': str(repo), 'transcript_path': str(transcript)}
            with self.subTest(case=label):
                self.assertNotEqual(mission_loop_violation(clean, env, payload), [])
                self.arm('mission', once=False)
                self.assertEqual(mission_loop_violation(clean, env, payload), [])
                Path(self.state, 'mission.json').unlink()

    def test_skill_and_rule_table_name_the_guard(self):
        body = SKILL.read_text()
        for phrase in ('poteto-mode/playbooks/autonomous-run.md', '~/.local/bin/agent-loop',
                       'never a centralized host daemon', 'once=false', 'persistent recurring',
                       'MULTIBOT_SESSION_ID', 'Blocked:', 'STOPPED (Loop: OFF)',
                       'HH:MM TZ', 'Stopped at', 'Blocked on you'):
            self.assertIn(phrase, body)
        self.assertIn('hooks/mission_loop_guard.py', (ROOT / 'CLAUDE.md').read_text())


if __name__ == '__main__':
    unittest.main()
