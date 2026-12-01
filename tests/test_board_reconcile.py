import base64
import contextlib
import fcntl
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader('board_reconcile_test', str(ROOT / 'scripts/board-reconcile'))
spec = importlib.util.spec_from_loader(loader.name, loader)
b = importlib.util.module_from_spec(spec)
loader.exec_module(b)


def card(key='VSTA-1', **changes):
    return {'key': key, 'stage': 'backlog', 'labels': ['Maintainer'], 'waiting': '',
            'blocked': False, 'alive': False, 'urgent': False, 'idle_red': False,
            'reply_at': 0, 'wait_at': None, **changes}


def agent_token():
    payload = base64.urlsafe_b64encode(json.dumps({'agentId': 'test-agent'}).encode()).decode().rstrip('=')
    return 'header.' + payload + '.signature'


class Scratch(unittest.TestCase):
    """A scratch HOME with one legacy Multiprompt tab named Maintainer."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.env = patch.dict(os.environ, {'HOME': str(self.home), 'HT_TOKEN': agent_token(),
                                           'MULTIBOT_BIN': ''})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.state = self.home / '.local/state/board-reconcile/state.json'
        self.output = io.StringIO()
        self.redirect = contextlib.redirect_stdout(self.output)
        self.redirect.__enter__()
        self.addCleanup(self.redirect.__exit__, None, None, None)
        base = self.home / '.local/state/multiprompt'
        (base / 'agent-host').mkdir(parents=True)
        (base / 'chat-names.json').write_text(json.dumps({
            'tab': {'name': 'Maintainer', 'sid': 'sid', 'at': 1}}))
        (base / 'agent-host/chat.config.json').write_text(json.dumps({
            'tmux': 'tab', 'sid': 'sid', 'provider': 'codex'}))

    def pass_rows(self, rows):
        calls = []

        def run(command, **kwargs):
            calls.append((command, kwargs))
            if '--snapshot' in command:
                Path(command[command.index('--snapshot') + 1]).write_text(json.dumps(rows))
            return subprocess.CompletedProcess(command, 0)
        return calls, run


class BoardReconcileTest(Scratch):
    def test_lock_contention_exits_before_any_board_read(self):
        self.state.parent.mkdir(parents=True)
        with (self.state.parent / 'run.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = subprocess.run([str(ROOT / 'scripts/board-reconcile'), '--apply'],
                                    capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(result.stdout.splitlines()), 1)
        self.assertIn('already running', result.stdout)
        self.assertFalse(self.state.exists())

    def test_edges_dedupe_and_reenter(self):
        state, entered = b.edges([card()], {}, {'maintainer'}, 100)
        self.assertEqual(entered['maintainer']['todo'], ['VSTA-1'])
        same, entered = b.edges([card()], state, {'maintainer'}, 200)
        self.assertFalse(entered)
        gone, _ = b.edges([], same, {'maintainer'}, 300)
        _, entered = b.edges([card()], gone, {'maintainer'}, 400)
        self.assertEqual(entered['maintainer']['todo'], ['VSTA-1'])

    def test_wip_cap_is_per_label_and_allows_urgent_and_idle_red(self):
        active = [card(f'VSTA-{n}', stage=stage) for n, stage in enumerate(
            ['in_progress', 'in_progress', 'checks', 'review', 'review'], 10)]
        rows = active + [card(), card('VSTA-2', urgent=True),
                         card('VSTA-3', stage='checks', idle_red=True),
                         card('VSTA-4', labels=['Other'])]
        _, entered = b.edges(rows, {}, {'maintainer', 'other'}, 100)
        self.assertEqual(entered['maintainer']['todo'], ['VSTA-2'])
        self.assertEqual(entered['maintainer']['idle_red'], ['VSTA-3'])
        self.assertEqual(entered['other']['todo'], ['VSTA-4'])
        current, _ = b.edges(rows, {}, {'maintainer', 'other'}, 100)
        _, entered = b.edges(rows[3:], current, {'maintainer', 'other'}, 200)
        self.assertEqual(entered['maintainer']['todo'], ['VSTA-1'])

    def test_wip_cap_counts_the_same_chat_across_boards(self):
        calls = []

        def run(command, **kwargs):
            calls.append(command)
            board = command[command.index('--board') + 1]
            if board == '13556':
                rows = [card(), card('VSTA-2', stage='checks'), card('VSTA-3', stage='review')]
            else:
                rows = [card(f'SOFT-{n}', stage='in_progress') for n in range(1, 4)]
            Path(command[command.index('--snapshot') + 1]).write_text(json.dumps(rows))
            return subprocess.CompletedProcess(command, 0)
        with patch.object(b.subprocess, 'run', side_effect=run):
            self.assertEqual(b.main(['--apply', '--boards', '13556,2060']), 0)
        self.assertEqual(len(calls), 2)
        self.assertNotIn('WAKE maintainer', self.output.getvalue())

    def test_wait_cleared_or_operator_replied_wakes_only_once(self):
        waiting = card(waiting='6', wait_at=90, stage='protected')
        first, entered = b.edges([waiting], {}, {'maintainer'}, 100)
        self.assertFalse(entered)
        replied = {**waiting, 'reply_at': 110}
        answered, entered = b.edges([replied], first, {'maintainer'}, 120)
        self.assertEqual(entered['maintainer']['answered'], ['VSTA-1'])
        same, entered = b.edges([replied], answered, {'maintainer'}, 130)
        self.assertFalse(entered)
        cleared, entered = b.edges([{**replied, 'waiting': ''}], same, {'maintainer'}, 140)
        self.assertFalse(entered)
        again, _ = b.edges([{**waiting, 'wait_at': 150}], cleared, {'maintainer'}, 160)
        _, entered = b.edges([card(stage='protected')], again, {'maintainer'}, 170)
        self.assertEqual(entered['maintainer']['answered'], ['VSTA-1'])

    def test_dry_run_never_consumes_edges_and_apply_is_one_pass_per_board(self):
        calls, run = self.pass_rows([card()])
        with patch.object(b.subprocess, 'run', side_effect=run):
            self.assertEqual(b.main(['--boards', '13556,2060,13556']), 0)
            self.assertFalse(self.state.exists())
            self.assertEqual(len(calls), 2)
            self.assertTrue(all('--apply' not in command for command, _ in calls))
            self.assertIn('WOULD WAKE', self.output.getvalue())
            calls.clear()
            self.assertEqual(b.main(['--apply', '--boards', '13556,2060']), 0)
            self.assertEqual(len(calls), 3)  # two board passes, one batched chat wake
            for command, kwargs in calls[:2]:
                self.assertEqual(command[-3:], ['--apply', '--limit', '10'])
                self.assertEqual(kwargs['env']['HT_TOKEN'], agent_token())
            self.assertEqual(calls[-1][0][:3], ['mp-send', 'codex', 'sid'])
            self.assertEqual(calls[-1][1]['timeout'], 15)
            calls.clear()
            before = self.state.read_text()
            b.main(['--apply', '--boards', '13556,2060'])
            self.assertEqual(len(calls), 2)
            self.assertEqual(before, self.state.read_text())

    def test_failed_pass_keeps_edges_and_delivery_timeout_does_not_block_other_chat(self):
        calls, run = self.pass_rows([card(), card('VSTA-2', labels=['Other'])])
        with patch.object(b, 'targets', return_value={'maintainer': ('hax', 'one'),
                                                      'other': ('pi', 'two')}):
            def failing(command, **kwargs):
                result = run(command, **kwargs)
                if command[:3] == ['mp-send', 'hax', 'one']:
                    raise subprocess.TimeoutExpired(command, 15)
                return result
            with patch.object(b.subprocess, 'run', side_effect=failing):
                self.assertEqual(b.main(['--apply', '--boards', '13556']), 0)
            self.assertEqual([c[0][1] for c in calls if c[0][0] == 'mp-send'], ['hax', 'pi'])
            before = self.state.read_text()
            with patch.object(b.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1)):
                self.assertEqual(b.main(['--apply', '--boards', '13556']), 0)
            self.assertEqual(before, self.state.read_text())

    def test_target_providers_latest_tab_and_unsupported_targets(self):
        base = self.home / '.local/state/multiprompt'
        for provider in sorted(b.PROVIDERS):
            (base / 'agent-host/chat.config.json').write_text(json.dumps({
                'tmux': 'tab', 'sid': 'sid', 'provider': provider}))
            self.assertEqual(b.targets(self.home)['maintainer'], (provider, 'sid'))
        (base / 'agent-host/chat.config.json').write_text(json.dumps({
            'tmux': 'tab', 'sid': 'sid', 'provider': 'gemini'}))
        self.assertIsNone(b.targets(self.home)['maintainer'])
        (base / 'chat-names.json').write_text(json.dumps({
            'tab': {'name': 'Maintainer', 'sid': 'sid', 'at': 1},
            'new': {'name': 'Maintainer', 'sid': 'new', 'at': 2}}))
        self.assertIsNone(b.targets(self.home)['maintainer'])
        calls, run = self.pass_rows([card()])
        with patch.object(b.subprocess, 'run', side_effect=run):
            b.main(['--apply', '--boards', '13556'])
        self.assertEqual(len(calls), 1)
        self.assertIn('unsupported or missing', self.output.getvalue())

    def test_token_files_board_configuration_and_no_personal_login(self):
        reconcile = b.load_reconcile()
        token = self.home / 'agent-token'
        token.write_text(agent_token())
        with patch.dict(os.environ, {'HT_TOKEN': '', 'HT_BOARD_15_TOKEN_FILE': str(token)}):
            self.assertEqual(b.token_environment(15, None, reconcile)['HT_TOKEN'], agent_token())
            directory = self.home / '.config/hypertask-agents/credentials/sessions'
            directory.mkdir(parents=True)
            (directory / 'vstack-maintainer-agent-token').write_text(agent_token())
            self.assertEqual(b.token_environment(2060, None, reconcile)['HT_TOKEN'], agent_token())
        with patch.dict(os.environ, {'HT_TOKEN': 'personal-token'}):
            with self.assertRaisesRegex(ValueError, 'refusing personal login'):
                b.token_environment(13556, None, reconcile)
            self.assertEqual(b.token_environment(13556, token, reconcile)['HT_TOKEN'], agent_token())

    def test_write_units_no_enable_respects_xdg_and_quotes_paths(self):
        config = self.home / 'custom-config'
        with patch.dict(os.environ, {'XDG_CONFIG_HOME': str(config)}), patch('host_units.subprocess.run') as run:
            self.assertEqual(b.main(['--write-units', '--dir', '/tmp/a b%$c', '--no-enable']), 0)
        run.assert_not_called()
        service = (config / 'systemd/user/board-reconcile.service').read_text()
        timer = (config / 'systemd/user/board-reconcile.timer').read_text()
        for text in ('CPUQuota=50%', 'MemoryMax=512M', 'TimeoutStartSec=120',
                     '"/tmp/a b%%$$c/scripts/board-reconcile" --apply'):
            self.assertIn(text, service)
        for text in ('OnBootSec=1min', 'OnUnitActiveSec=3min', 'RandomizedDelaySec=15s', 'Persistent=false'):
            self.assertIn(text, timer)
        self.assertFalse(self.state.exists())

    def test_snapshot_uses_observed_columns_and_only_human_replies(self):
        r = b.load_reconcile()
        task = {'ticketNumber': 'VSTA-1', 'section': 'Todo', 'labels': [{'name': 'Maintainer'}],
                'waitingOnUserId': 6, 'waitingOnSetAt': 100}
        facts = r.Facts('Checks', 4000, pr_idle=True,
                        pulls=(r.Pull('url', 'OPEN', 'red', False, activity=1),))
        comments = [{'creatorId': 6, 'createdAt': 110},
                    {'creatorId': 6, 'createdAt': 120, 'agentId': 'bot'},
                    {'creatorId': 99, 'createdAt': 130}]
        with patch.object(r, 'board_cache_read', return_value={}), \
                patch.object(r, 'board_cache_update'), patch.object(r, 'ticket_comments', return_value=comments):
            path = self.home / 'snapshot.json'
            r.write_snapshot(path, [(task, facts)], r.BOARDS[13556])
        row = json.loads(path.read_text())[0]
        self.assertEqual(row['stage'], 'backlog')
        self.assertEqual(row['reply_at'], 110)
        self.assertTrue(row['idle_red'])

    def test_blocker_only_wait_can_be_answered_by_operator(self):
        r = b.load_reconcile()
        task = {'ticketNumber': 'VSTA-1', 'section': 'Doing', 'blockerCommentId': 10,
                'labels': [{'name': 'Maintainer'}]}
        comments = [{'id': 10, 'creatorId': 6, 'agentId': 'bot', 'createdAt': 100},
                    {'id': 11, 'creatorId': 6, 'createdAt': 110}]
        with patch.object(r, 'board_cache_read', return_value={}), \
                patch.object(r, 'ticket_comments', return_value=comments):
            path = self.home / 'snapshot.json'
            r.write_snapshot(path, [(task, r.Facts('Doing', 8000, blocked=True))], r.BOARDS[13556])
        rows = json.loads(path.read_text())
        self.assertEqual(rows[0]['wait_at'], 100)
        _, entered = b.edges(rows, {}, {'maintainer'}, 200)
        self.assertEqual(entered['maintainer']['answered'], ['VSTA-1'])

    def test_applied_snapshot_reports_the_real_column_not_a_deferred_target(self):
        r = b.load_reconcile()
        tasks = [{'ticketNumber': f'VSTA-{n}', 'projectId': 13556, 'section': 'Todo',
                  'updatedAt': 1, 'labels': [{'name': 'Maintainer'}]} for n in (1, 2)]
        facts = r.Facts('Todo', 8000, alive=True)
        plans = [(task, facts) for task in tasks]
        with patch.object(r, 'api', side_effect=lambda *args: {'tasks': [dict(tasks[0])]}), \
                patch.object(r, 'run'), patch.object(r, 'collect', return_value=facts), \
                patch.object(r, 'blocker_work', return_value={}), \
                patch.object(r, 'board_cache_read', return_value={}):
            self.assertEqual(r.apply_plan(plans, 1, {'VSTA-1': [], 'VSTA-2': []},
                                          board=r.BOARDS[13556]), 0)
            path = self.home / 'snapshot.json'
            r.write_snapshot(path, plans, r.BOARDS[13556])
        rows = json.loads(path.read_text())
        self.assertEqual([row['section'] for row in rows], ['Doing', 'Todo'])

    def test_snapshot_urgent_priority_and_idle_red_require_no_live_worker(self):
        r = b.load_reconcile()
        rows = []
        for n, (checks, alive) in enumerate([('missing', False), ('red', True), ('green', False)], 1):
            task = {'ticketNumber': f'VSTA-{n}', 'section': 'Checks',
                    'labels': [{'name': 'Maintainer'}],
                    'priority': {'priority_index': 1, 'Priority_Value': 'Urgent'}}
            facts = r.Facts('Checks', 8000, alive=alive, pr_idle=True,
                            pulls=(r.Pull('url', 'OPEN', checks, False, activity=1),))
            rows.append((task, facts))
        with patch.object(r, 'board_cache_read', return_value={}):
            path = self.home / 'snapshot.json'
            r.write_snapshot(path, rows, r.BOARDS[13556])
        rows = json.loads(path.read_text())
        self.assertTrue(all(row['urgent'] for row in rows))
        self.assertEqual([row['idle_red'] for row in rows], [True, False, False])


SESSIONS = (
    'BTOP\tterm-1\tShell\t/home\tworking\n'
    'Maintainer\tmb-1\tAntigravity\t/home/vstack\tidle\n'
    'Desktop Lead\tmb-2\tAntigravity\t/home/multibot\tworking\n'
    'Postbox\tmb-3\tCodex\t/home/postbox\tidle\n')


class MultibotTest(Scratch):
    def setUp(self):
        super().setUp()
        self.bin = str(self.home / 'multibotd')
        os.environ['MULTIBOT_BIN'] = self.bin
        self.sessions = SESSIONS
        self.rows = []
        self.calls = []

    def run_command(self, command, **kwargs):
        """One dispatcher for every external command; anything unexpected fails the test."""
        self.calls.append((command, kwargs))
        if command[:3] == [self.bin, 'sessions', 'list']:
            return subprocess.CompletedProcess(command, 0, self.sessions, '')
        if command[:3] == [self.bin, 'sessions', 'send']:
            return subprocess.CompletedProcess(command, 0, '', '')
        if '--snapshot' in command:
            Path(command[command.index('--snapshot') + 1]).write_text(json.dumps(self.rows))
            return subprocess.CompletedProcess(command, 0)
        if command[:1] == ['mp-send']:
            return subprocess.CompletedProcess(command, 0)
        raise AssertionError(f'unexpected command {command}')

    def main(self, *argv):
        with patch.object(b.subprocess, 'run', side_effect=self.run_command):
            return b.main(list(argv))

    def sent(self):
        return [command for command, _ in self.calls if command[:3] == [self.bin, 'sessions', 'send']]

    def test_multibot_sessions_parse_providers_and_skip_shell(self):
        with patch.object(b.subprocess, 'run', side_effect=self.run_command):
            sessions = b.multibot_sessions(self.home)
        self.assertEqual(sessions, {
            'mb-1': {'name': 'Maintainer', 'provider': 'Antigravity', 'status': 'idle'},
            'mb-2': {'name': 'Desktop Lead', 'provider': 'Antigravity', 'status': 'working'},
            'mb-3': {'name': 'Postbox', 'provider': 'Codex', 'status': 'idle'}})
        for result in (subprocess.CompletedProcess([], 1, 'x', 'boom'), OSError('missing')):
            with patch.object(b.subprocess, 'run', side_effect=[result]):
                self.assertEqual(b.multibot_sessions(self.home), {})
        os.environ['MULTIBOT_BIN'] = ''
        with patch.object(b.subprocess, 'run', side_effect=AssertionError('no binary, no call')):
            self.assertEqual(b.multibot_sessions(self.home), {})
        binary = self.home / '.multibot/multibotd'
        binary.parent.mkdir()
        binary.write_text('#!/bin/sh\n')
        binary.chmod(0o755)
        self.assertEqual(b.multibot_bin(self.home), str(binary))

    def test_targets_prefer_multibot_and_drop_ambiguous_names(self):
        with patch.object(b.subprocess, 'run', side_effect=self.run_command):
            found = b.targets(self.home)
        self.assertEqual(found['maintainer'], ('multibot', 'mb-1', 'idle'))
        self.assertEqual(found['desktop lead'], ('multibot', 'mb-2', 'working'))
        self.assertNotIn('btop', found)
        self.sessions += 'Postbox\tmb-4\tClaude\t/home/postbox\tidle\n'
        with patch.object(b.subprocess, 'run', side_effect=self.run_command):
            self.assertIsNone(b.targets(self.home)['postbox'])
        self.assertEqual(b.targets(self.home, {})['maintainer'], ('codex', 'sid'))

    def test_label_wake_goes_through_multibot_send(self):
        self.rows = [card()]
        self.assertEqual(self.main('--apply', '--boards', '13556'), 0)
        self.assertEqual(self.sent(), [[self.bin, 'sessions', 'send', 'mb-1',
                                        'Board update. board 13556 todo: VSTA-1']])
        self.assertFalse([c for c, _ in self.calls if c[0] == 'mp-send'])

    def test_working_session_is_not_interrupted_and_wakes_once_idle(self):
        self.sessions = SESSIONS.replace('Maintainer\tmb-1\tAntigravity\t/home/vstack\tidle',
                                         'Maintainer\tmb-1\tAntigravity\t/home/vstack\tworking')
        self.rows = [card()]
        self.main('--apply', '--boards', '13556')
        self.assertEqual(self.sent(), [])
        self.assertIn('SKIP wake maintainer: session is working', self.output.getvalue())
        self.sessions = SESSIONS
        self.main('--apply', '--boards', '13556')
        self.assertEqual(len(self.sent()), 1)
        self.calls.clear()
        self.main('--apply', '--boards', '13556')
        self.assertEqual(self.sent(), [])


if __name__ == '__main__':
    unittest.main()
