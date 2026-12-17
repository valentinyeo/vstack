"""board-check reads one board and reports the cards nobody started (VSTA-383).

Every case here is a mock or a temp dir: no board call, no live host state.
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'scripts/board-check'


def load():
    loader = importlib.machinery.SourceFileLoader('board_check', str(SOURCE))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


m = load()


def card(key, section, **fields):
    row = {'ticketNumber': key, 'title': f'{key} title', 'section': section,
           'status': 'Normal', 'sectionIsDone': False, 'waitingOnUserId': None,
           'blockingTasks': [], 'labels': []}
    row.update(fields)
    return row


def fetcher(cards):
    """A stand-in for the hypertask CLI: one JSON page per offset."""
    calls = []

    def run(argv):
        limit = int(argv[argv.index('--limit') + 1])
        offset = int(argv[argv.index('--offset') + 1])
        calls.append((limit, offset))
        return json.dumps({'success': True, 'tasks': cards[offset:offset + limit]})

    run.calls = calls
    return run


def cli_runner(cards, views=(), details=None):
    """A stand-in CLI that answers task list plus view list and view get."""
    details = details or {}
    calls = []

    def run(argv):
        calls.append(list(argv))
        if 'view' in argv:
            action = argv[argv.index('view') + 1]
            if action == 'list':
                all_views = list(views)
                limit = int(argv[argv.index('--limit') + 1]) if '--limit' in argv else len(all_views)
                offset = int(argv[argv.index('--offset') + 1]) if '--offset' in argv else 0
                return json.dumps({'success': True,
                                   'views': all_views[offset:offset + limit],
                                   'total': len(all_views)})
            view_id = argv[argv.index('view') + 2]
            found = details.get(str(view_id))
            if found is None:
                return json.dumps({'success': False})
            return json.dumps({'success': True, 'view': found})
        limit = int(argv[argv.index('--limit') + 1])
        offset = int(argv[argv.index('--offset') + 1])
        return json.dumps({'success': True, 'tasks': list(cards)[offset:offset + limit]})

    run.calls = calls
    return run


class BoardCheckTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.home = Path(scratch.name)
        self.leases = self.home / 'leases'
        self.procs = self.home / 'proc'
        self.leases.mkdir()
        self.procs.mkdir()
        self.token = self.home / 'agent-token'
        self.token.write_text('agent-token\n')
        self.now = 1_000_000.0

    def found(self, cards, **kwargs):
        kwargs.setdefault('run', fetcher(cards))
        kwargs.setdefault('now', self.now)
        kwargs.setdefault('leases', self.leases)
        kwargs.setdefault('procs', self.procs)
        # No host systemd in a test: units are seeded, never listed.
        kwargs.setdefault('units', set())
        return m.check(1, 'agent-token', **kwargs)

    def lease(self, key, beat, pid=None):
        (self.leases / f'{key}.json').write_text(json.dumps(
            {'last_beat': beat, 'started': beat, 'pid': os.getpid() if pid is None else pid}))

    def proc(self, pid, argv):
        entry = self.procs / str(pid)
        entry.mkdir()
        (entry / 'cmdline').write_bytes(b'\0'.join(part.encode() for part in argv) + b'\0')

    def run_main(self, argv, cards=()):
        built = [row if isinstance(row, dict) else card(row[0], row[1], **(row[2] if len(row) > 2 else {}))
                 for row in cards]
        with mock.patch.object(m, 'fetch', lambda board, token, run=None: built), \
                mock.patch.object(m, 'running_units', set):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = m.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_reads_the_board_in_pages_of_fifty(self):
        cards = [card(f'VSTA-{n}', 'Todo') for n in range(60)]
        runner = fetcher(cards)
        found = self.found(cards, run=runner)
        self.assertEqual(len(found['todo']), 60)
        self.assertEqual(runner.calls, [(50, 0), (50, 50)])

    def test_label_include_and_exclude(self):
        cards = [card('VSTA-1', 'Todo', labels=[{'name': 'Area:UI'}]),
                 card('VSTA-2', 'Todo', labels=[{'name': 'backend'}]),
                 card('VSTA-3', 'Todo')]
        kept = self.found(cards, include=['ui'])
        self.assertEqual([row['key'] for row in kept['todo']], ['VSTA-1'])
        dropped = self.found(cards, exclude=['BACKEND'])
        self.assertEqual([row['key'] for row in dropped['todo']], ['VSTA-1', 'VSTA-3'])

    def test_skips_done_waiting_and_blocked_cards(self):
        cards = [card('VSTA-1', 'Doing', sectionIsDone=True),
                 card('VSTA-2', 'Doing', status='Question'),
                 card('VSTA-3', 'Doing', waitingOnUserId=7),
                 card('VSTA-4', 'Doing', blockingTasks=[{'ticketNumber': 'VSTA-9',
                                                         'sectionIsDone': False, 'status': 'Normal'}]),
                 card('VSTA-5', 'Doing', blockingTasks=[{'ticketNumber': 'VSTA-8',
                                                         'sectionIsDone': True, 'status': 'Normal'}]),
                 card('VSTA-6', 'Doing')]
        found = self.found(cards)
        self.assertEqual([row['key'] for row in found['stale_doing']], ['VSTA-5', 'VSTA-6'])

    def test_blocker_comment_skips_backlog_task_but_stays_open(self):
        # HTPR-7979: a Backlog card with an active blocker comment is not actionable.
        blocked = card('HTPR-7979', 'Backlog', status='Normal', waitingOnUserId=None,
                       blockerCommentId=441125, blockingTasks=[])
        self.assertTrue(m.skip(blocked))
        pulse = {}
        found = self.found([blocked], pulse_out=pulse)
        self.assertEqual(found['todo'], [])
        self.assertEqual(found['stale_doing'], [])
        self.assertEqual(pulse['actionable'], 0)
        self.assertEqual(pulse['open'], 1)

    def test_stale_doing_needs_a_live_worker(self):
        cards = [card('VSTA-1', 'Doing'), card('VSTA-2', 'Building')]
        self.assertEqual(len(self.found(cards)['stale_doing']), 2)
        self.lease('VSTA-1', self.now - 60)
        self.proc(4242, ['/usr/bin/codex', 'fix VSTA-2 now'])
        self.assertEqual(self.found(cards)['stale_doing'], [])
        self.lease('VSTA-1', self.now - 1000)
        self.assertEqual([row['key'] for row in self.found(cards)['stale_doing']], ['VSTA-1'])

    def test_process_scan_ignores_itself_and_greps(self):
        cards = [card('VSTA-1', 'Doing')]
        self.proc(999999, ['/usr/bin/grep', '-r', 'VSTA-1', '.'])
        self.proc(999998, ['/usr/bin/claude', 'board-check VSTA-1'])
        self.assertEqual(len(self.found(cards)['stale_doing']), 1)
        self.proc(999997, ['/usr/bin/pi', 'work on VSTA-1'])
        self.assertEqual(self.found(cards)['stale_doing'], [])

    def test_a_running_detached_unit_keeps_a_doing_card_live(self):
        # VSTA-389: a systemd-run worker beats no lease and runs no agent argv of
        # its own, so only its unit name says the card has somebody on it.
        cards = [card('VSTA-380', 'Doing'), card('VSTA-381', 'Doing')]
        units = {'plan-pick-VSTA-380-1796130515.service', 'unrelated.service'}
        found = self.found(cards, units=units)
        self.assertEqual([row['key'] for row in found['stale_doing']], ['VSTA-381'])
        self.assertEqual(self.found(cards)['stale_doing'][0]['key'], 'VSTA-380')

    def test_unit_names_need_the_key_at_a_token_boundary(self):
        cases = [('vstack-vsta-380-123.service', True),
                 ('plan-pick-vsta-380.service', True),
                 ('plan-pick-VSTA-3800-1.service', False),
                 ('plan-pick-VSTA-38-1.service', False),
                 ('vsta-380-old.service', True)]
        for name, live in cases:
            with self.subTest(name=name):
                self.assertEqual(m.unit_live('VSTA-380', {name}), live)

    def test_systemd_unavailable_fails_open(self):
        for error in (OSError('no systemctl'),
                      subprocess.SubprocessError('timed out')):
            with self.subTest(error=type(error).__name__):
                with mock.patch.object(m.subprocess, 'run', side_effect=error):
                    self.assertEqual(m.running_units(), set())
        with mock.patch.object(m.subprocess, 'run',
                               return_value=mock.Mock(returncode=1, stdout='')):
            self.assertEqual(m.running_units(), set())
        listed = mock.Mock(returncode=0, stdout='plan-pick-VSTA-380-1.service loaded running\n')
        with mock.patch.object(m.subprocess, 'run', return_value=listed):
            self.assertEqual(m.running_units(), {'plan-pick-VSTA-380-1.service'})
            self.assertTrue(m.unit_live('VSTA-380'))

    def test_needs_review_and_todo(self):
        cards = [card('VSTA-1', 'AI Review'), card('VSTA-2', 'qa'),
                 card('VSTA-3', 'Backlog'), card('VSTA-4', 'Valentin Review')]
        found = self.found(cards)
        self.assertEqual([row['key'] for row in found['needs_review']], ['VSTA-1', 'VSTA-2'])
        self.assertEqual([row['key'] for row in found['todo']], ['VSTA-3'])
        self.assertEqual(found['stale_doing'], [])

    def test_assignee_names_reads_strings_and_nested_objects(self):
        self.assertEqual(m.assignee_names(None), set())
        self.assertEqual(m.assignee_names([' Vstack Maintainer ', '', '  ']),
                         {'vstack maintainer'})
        self.assertEqual(m.assignee_names([{'displayName': 'Vstack Maintainer'},
                                           {'name': 'yeoux.net'},
                                           {'agentDisplayName': 'Bot'},
                                           {'agent': {'displayName': 'Nested'}}]),
                         {'vstack maintainer', 'yeoux.net', 'bot', 'nested'})
        self.assertEqual(m.assignee_names([{'agent': 'not-a-dict'}, {'displayName': ''}]), set())

    def test_without_owner_every_assignee_is_kept(self):
        # Backwards compatible: no --owner means other agents' cards still wake.
        cards = [card('VSTA-1', 'Todo', assignees=[{'displayName': 'yeoux.net'}]),
                 card('VSTA-2', 'Todo', assignees=[{'displayName': 'Vstack Maintainer'}]),
                 card('VSTA-3', 'Todo')]
        found = self.found(cards)
        self.assertEqual([row['key'] for row in found['todo']], ['VSTA-1', 'VSTA-2', 'VSTA-3'])

    def test_owner_is_strict_by_default_and_include_unassigned_is_opt_in(self):
        cards = [card('VSTA-1', 'Todo'),
                 card('VSTA-2', 'Todo', assignees=[{'displayName': 'Vstack Maintainer'}]),
                 card('VSTA-3', 'Todo', assignees=[{'displayName': 'vstack maintainer'}]),
                 card('VSTA-4', 'Todo', assignees=[{'agent': {'displayName': 'Vstack Maintainer'}}]),
                 card('VSTA-5', 'Todo', assignees=[{'displayName': 'yeoux.net'},
                                                   {'displayName': 'Vstack Maintainer'}]),
                 card('VSTA-6', 'Todo', assignees=[{'displayName': 'yeoux.net'}]),
                 card('VSTA-7', 'Todo', assignees=[{'displayName': 'VSTACK MAINTAINER'}])]
        strict = self.found(cards, owners=['Vstack Maintainer'])
        self.assertEqual([row['key'] for row in strict['todo']],
                         ['VSTA-2', 'VSTA-3', 'VSTA-4', 'VSTA-5', 'VSTA-7'])
        whole = self.found(cards, owners=['Vstack Maintainer'], include_unassigned=True)
        self.assertEqual([row['key'] for row in whole['todo']],
                         ['VSTA-1', 'VSTA-2', 'VSTA-3', 'VSTA-4', 'VSTA-5', 'VSTA-7'])

    def test_owner_filter_also_applies_to_doing_and_review(self):
        cards = [card('VSTA-1', 'Doing', assignees=[{'name': 'Vstack Maintainer'}]),
                 card('VSTA-2', 'Doing', assignees=[{'displayName': 'yeoux.net'}]),
                 card('VSTA-3', 'AI Review', assignees=[{'displayName': 'yeoux.net'}])]
        found = self.found(cards, owners=['vstack maintainer'])
        self.assertEqual([row['key'] for row in found['stale_doing']], ['VSTA-1'])
        self.assertEqual(found['needs_review'], [])

    def test_owner_flag_skips_unassigned_unless_opted_in(self):
        cards = [('VSTA-1', 'Todo', {'assignees': [{'displayName': 'yeoux.net'}]}),
                 ('VSTA-2', 'Todo', {'assignees': [{'displayName': 'Vstack Maintainer'}]}),
                 ('VSTA-3', 'Todo')]
        code, out, _ = self.run_main(
            ['--board', '1', '--token-file', str(self.token), '--owner', 'Vstack Maintainer'],
            cards=cards)
        self.assertEqual(code, 0)
        self.assertIn('todo VSTA-2', out)
        self.assertNotIn('VSTA-1', out)
        self.assertNotIn('VSTA-3', out)
        code, out, _ = self.run_main(
            ['--board', '1', '--token-file', str(self.token),
             '--owner', 'Vstack Maintainer', '--include-unassigned'], cards=cards)
        self.assertEqual(code, 0)
        self.assertIn('todo VSTA-2', out)
        self.assertIn('todo VSTA-3', out)
        self.assertNotIn('VSTA-1', out)

    def test_shared_board_owner_never_counts_unassigned_cards(self):
        # VSTA-459: Board 15 had 29 unassigned cards and one owner with none.
        pulse = self.home / 'pulse'
        cards = [('VSTA-%d' % number, 'Todo') for number in range(1, 30)]
        view = {'id': 7, 'slug': 'poteto-ci-advisor', 'title': 'Poteto CI Advisor'}
        with mock.patch.dict(os.environ, {'BOARD_PULSE_DIR': str(pulse),
                                          'AGENT_LOOP_STATE_DIR': str(self.home / 'none')}), \
                mock.patch.object(m, 'resolve_view', lambda board, ref, run: view):
            code, out, err = self.run_main(
                ['--board', '15', '--token-file', str(self.token),
                 '--view', 'poteto-ci-advisor',
                 '--owner', 'Poteto CI Advisor', '--write-pulse'], cards=cards)
        self.assertEqual((code, out), (1, ''), err)
        payload = json.loads((pulse / 'board-15.json').read_text())
        self.assertEqual(payload['open'], 0)
        self.assertEqual(payload['filters']['include_unassigned'], False)
        self.assertEqual(payload['filters']['scope'], 'view')

    def test_whole_board_owner_opts_into_unassigned_cards_only(self):
        code, out, _ = self.run_main(
            ['--board', '15', '--token-file', str(self.token),
             '--owner', 'Vstack Maintainer', '--include-unassigned'],
            cards=[('VSTA-1', 'Todo'),
                   ('VSTA-2', 'Todo', {'assignees': [{'displayName': 'Vstack Maintainer'}]}),
                   ('VSTA-3', 'Todo', {'assignees': [{'displayName': 'Other Agent'}]})])
        self.assertEqual(code, 0)
        self.assertIn('todo VSTA-1', out)
        self.assertIn('todo VSTA-2', out)
        self.assertNotIn('VSTA-3', out)

    def test_owner_flag_is_repeatable(self):
        code, out, _ = self.run_main(
            ['--board', '1', '--token-file', str(self.token),
             '--owner', 'Vstack Maintainer', '--owner', 'yeoux.net'],
            cards=[('VSTA-1', 'Todo', {'assignees': [{'displayName': 'yeoux.net'}]}),
                   ('VSTA-2', 'Todo', {'assignees': [{'displayName': 'Other Bot'}]})])
        self.assertEqual(code, 0)
        self.assertIn('todo VSTA-1', out)
        self.assertNotIn('VSTA-2', out)

    def test_clean_board_exits_one_and_says_nothing(self):
        code, out, err = self.run_main(['--board', '1', '--token-file', str(self.token)],
                                       cards=[('VSTA-1', 'Done')])
        self.assertEqual((code, out, err), (1, '', ''))

    def test_actionable_board_exits_zero(self):
        code, out, _ = self.run_main(['--board', '1', '--token-file', str(self.token)],
                                     cards=[('VSTA-1', 'Todo')])
        self.assertEqual(code, 0)
        self.assertIn('todo VSTA-1: VSTA-1 title', out)

    def test_missing_token_exits_two(self):
        with mock.patch.dict(os.environ, {'HYPERTASKS_JWT_TOKEN': ''}):
            code, out, err = self.run_main(['--board', '1'], cards=[('VSTA-1', 'Todo')])
        self.assertEqual((code, out), (2, ''))
        self.assertIn('no board token', err)

    def test_cli_error_exits_two(self):
        with mock.patch.object(m, 'fetch', side_effect=m.CheckError('Hypertask sent no JSON')):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = m.main(['--board', '1', '--token-file', str(self.token)])
        self.assertEqual(code, 2)
        self.assertEqual(out.getvalue(), '')
        self.assertIn('Hypertask sent no JSON', err.getvalue())
        with self.assertRaises(m.CheckError):
            m.fetch(1, 'agent-token', lambda argv: 'not json')

    def test_json_output(self):
        code, out, _ = self.run_main(['--board', '1', '--json',
                                      '--token-file', str(self.token)],
                                     cards=[('VSTA-1', 'Todo'), ('VSTA-2', 'Doing')])
        payload = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(payload['board'], '1')
        self.assertEqual(payload['count'], 2)
        self.assertEqual([row['key'] for row in payload['items']['todo']], ['VSTA-1'])
        self.assertEqual([row['key'] for row in payload['items']['stale_doing']], ['VSTA-2'])

    def test_unreadable_token_file_exits_two(self):
        code, _, err = self.run_main(['--board', '1', '--token-file', str(self.home / 'missing')])
        self.assertEqual(code, 2)
        self.assertIn('cannot read token file', err)

    # pulse (VSTA-455)

    def loop_state(self, name, data):
        state = self.home / 'loop'
        state.mkdir(exist_ok=True)
        (state / f'{name}.json').write_text(json.dumps(data))
        return str(state)

    def test_loop_status_finds_the_recurring_board_tick(self):
        for name, check in (('space', 'agent-loop check board --board 13556 --owner X'),
                            ('equals', 'agent-loop check board --board=13556')):
            with self.subTest(check=check):
                state = self.loop_state(name, {'name': 'board', 'once': False,
                                               'every': '5m', 'check': check})
                self.assertEqual(m.loop_status(13556, {'AGENT_LOOP_STATE_DIR': state}),
                                 {'armed': True, 'name': 'board', 'every': '5m'})

    def test_loop_status_ignores_once_other_boards_and_prefixes(self):
        state = self.loop_state('once', {'once': True,
                                         'check': 'agent-loop check board --board 13556'})
        self.loop_state('other', {'once': False, 'check': 'agent-loop check board --board 999'})
        self.loop_state('prefix', {'once': False,
                                   'check': 'agent-loop check board --board 135560'})
        self.assertEqual(m.loop_status(13556, {'AGENT_LOOP_STATE_DIR': state}),
                         {'armed': False, 'name': None, 'every': None})

    def test_compute_pulse_counts_open_by_column(self):
        cards = [card('V1', 'Todo'), card('V2', 'Backlog'), card('V3', 'Doing'),
                 card('V4', 'AI Review'), card('V5', 'Valentin Review'),
                 card('V6', 'Done', sectionIsDone=True)]
        pulse = m.compute_pulse(1, cards, now=self.now,
                                env={'AGENT_LOOP_STATE_DIR': str(self.home / 'none')})
        self.assertEqual(pulse['open'], 5)
        self.assertEqual(pulse['breakdown'], {'todo': 2, 'doing': 1, 'review': 1, 'other': 1})
        self.assertEqual(pulse['done'], {'1h': 0, '3h': 0, '6h': 0, '12h': 0})

    def test_compute_pulse_counts_rolling_done_windows(self):
        def done(key, ago):
            return card(key, 'Done', sectionIsDone=True,
                        staleness={'sectionChangedAt': self.now - ago})
        cards = [done('V1', 1800), done('V2', 7200), done('V3', 18000), done('V4', 46800)]
        pulse = m.compute_pulse(1, cards, now=self.now,
                                env={'AGENT_LOOP_STATE_DIR': str(self.home / 'none')})
        self.assertEqual(pulse['open'], 0)
        self.assertEqual(pulse['done'], {'1h': 1, '3h': 2, '6h': 3, '12h': 3})

    def test_done_timestamp_falls_back_to_completed_and_updated(self):
        self.assertEqual(m.done_timestamp({'completedAt': self.now}), self.now)
        self.assertEqual(m.done_timestamp({'updatedAt': self.now}), self.now)
        self.assertIsNone(m.done_timestamp({}))
        self.assertIsNone(m.done_timestamp({'updatedAt': 'not a stamp'}))

    def test_compute_pulse_applies_label_and_owner_filters(self):
        cards = [card('V1', 'Todo', labels=[{'name': 'Area:UI'}],
                      assignees=[{'displayName': 'Vstack Maintainer'}]),
                 card('V2', 'Todo', labels=[{'name': 'ui'}],
                      assignees=[{'displayName': 'yeoux.net'}]),
                 card('V3', 'Doing', labels=[{'name': 'ui'}]),
                 card('V4', 'Todo', labels=[{'name': 'backend'}],
                      assignees=[{'displayName': 'Vstack Maintainer'}]),
                 card('V5', 'Done', sectionIsDone=True, labels=[{'name': 'UI'}],
                      assignees=[{'displayName': 'Vstack Maintainer'}],
                      staleness={'sectionChangedAt': self.now - 60})]
        pulse = m.compute_pulse(1, cards, include=['ui'], owners=['vstack maintainer'],
                                now=self.now,
                                env={'AGENT_LOOP_STATE_DIR': str(self.home / 'none')})
        self.assertEqual(pulse['open'], 1)
        self.assertEqual(pulse['done']['1h'], 1)
        self.assertEqual(pulse['filters'], {'labels': ['ui'], 'exclude_labels': [],
                                            'owners': ['vstack maintainer'],
                                            'include_unassigned': False,
                                            'scope': None})
        whole = m.compute_pulse(1, cards, include=['ui'], owners=['vstack maintainer'],
                                include_unassigned=True, now=self.now,
                                env={'AGENT_LOOP_STATE_DIR': str(self.home / 'none')})
        self.assertEqual(whole['open'], 2)

    def test_check_fills_pulse_from_the_same_fetch(self):
        cards = [card('V1', 'Todo')]
        runner = fetcher(cards)
        pulse = {}
        self.found(cards, run=runner, pulse_out=pulse)
        self.assertEqual(runner.calls, [(50, 0)])
        self.assertEqual(pulse['open'], 1)

    def test_check_fills_actionable_and_active_workers_in_pulse(self):
        cards = [card('V1', 'Todo'),
                 card('V2', 'Doing'),
                 card('V3', 'Todo', blockingTasks=[{'ticketNumber': 'V9',
                                                    'sectionIsDone': False,
                                                    'status': 'Normal'}])]
        self.lease('V2', self.now - 60)
        pulse = {}
        found = self.found(cards, pulse_out=pulse)
        self.assertEqual(pulse['open'], 3)
        self.assertEqual(pulse['actionable'], 1)
        self.assertEqual(pulse['active_workers'], 1)
        self.assertEqual([row['key'] for row in found['todo']], ['V1'])
        self.assertEqual(found['stale_doing'], [])
        direct = m.compute_pulse(1, cards, now=self.now,
                                 env={'AGENT_LOOP_STATE_DIR': str(self.home / 'none')})
        self.assertNotIn('actionable', direct)
        self.assertNotIn('active_workers', direct)

    def test_write_pulse_is_opt_in_and_replaces_atomically(self):
        pulse = self.home / 'pulse'
        with mock.patch.dict(os.environ, {'BOARD_PULSE_DIR': str(pulse),
                                          'AGENT_LOOP_STATE_DIR': str(self.home / 'none')}):
            code, _, _ = self.run_main(['--board', '1', '--token-file', str(self.token)],
                                       cards=[('V1', 'Todo')])
            self.assertEqual(code, 0)
            self.assertFalse((pulse / 'board-1.json').exists())
            code, _, _ = self.run_main(
                ['--board', '1', '--token-file', str(self.token),
                 '--whole-board', '--write-pulse'],
                cards=[('V1', 'Todo'),
                       ('V2', 'Done', {'sectionIsDone': True,
                                       'staleness': {'sectionChangedAt': time.time() - 60}})])
        self.assertEqual(code, 0)
        payload = json.loads((pulse / 'board-1.json').read_text())
        self.assertEqual(payload['open'], 1)
        self.assertEqual(payload['done'], {'1h': 1, '3h': 1, '6h': 1, '12h': 1})
        self.assertEqual(payload['filters']['scope'], 'whole-board')
        self.assertEqual([path.name for path in pulse.iterdir()], ['board-1.json'])

    def test_write_pulse_honours_pulse_dir_override(self):
        pulse = self.home / 'override'
        with mock.patch.dict(os.environ, {'BOARD_PULSE_DIR': str(self.home / 'ignored'),
                                          'AGENT_LOOP_STATE_DIR': str(self.home / 'none')}):
            code, _, _ = self.run_main(
                ['--board', '7', '--token-file', str(self.token), '--whole-board',
                 '--write-pulse', '--pulse-dir', str(pulse)], cards=[('V1', 'Todo')])
        self.assertEqual(code, 0)
        self.assertTrue((pulse / 'board-7.json').is_file())
        self.assertFalse((self.home / 'ignored' / 'board-7.json').exists())

    # per-session pulse (VSTA-456)

    def test_loop_status_prefers_the_named_session_on_a_shared_board(self):
        state = self.home / 'loop'
        state.mkdir()
        for name, session in (('android', 'mb-android'), ('desktop', 'mb-desktop')):
            (state / f'{name}.json').write_text(json.dumps(
                {'name': name, 'once': False, 'every': '5m', 'session': session,
                 'check': 'agent-loop check board --board 14063'}))
        env = {'AGENT_LOOP_STATE_DIR': str(state), 'AGENT_LOOP_NAME': 'desktop'}
        self.assertEqual(m.loop_status(14063, env, session='mb-desktop'),
                         {'armed': True, 'name': 'desktop', 'every': '5m'})
        self.assertEqual(m.loop_status(14063, env, session='mb-android'),
                         {'armed': True, 'name': 'android', 'every': '5m'})
        self.assertEqual(m.loop_status(14063, env, session='mb-ghost'),
                         {'armed': False, 'name': None, 'every': None})
        self.assertEqual(m.loop_status(14063, env),
                         {'armed': True, 'name': 'android', 'every': '5m'})

    def test_agent_loop_session_writes_board_and_session_files(self):
        pulse = self.home / 'pulse'
        with mock.patch.dict(os.environ, {'BOARD_PULSE_DIR': str(pulse),
                                          'AGENT_LOOP_STATE_DIR': str(self.home / 'none'),
                                          'AGENT_LOOP_SESSION': 'mb-android'}):
            code, _, err = self.run_main(['--board', '14063', '--token-file', str(self.token),
                                          '--whole-board'], cards=[('V1', 'Todo')])
        self.assertEqual(code, 0, err)
        self.assertEqual(sorted(path.name for path in pulse.iterdir()),
                         ['board-14063.json', 'session-mb-android.json'])
        payload = json.loads((pulse / 'session-mb-android.json').read_text())
        self.assertEqual((payload['board'], payload['session'], payload['open']),
                         ('14063', 'mb-android', 1))

    def test_no_pulse_suppresses_the_write_even_under_agent_loop(self):
        pulse = self.home / 'pulse'
        with mock.patch.dict(os.environ, {'BOARD_PULSE_DIR': str(pulse),
                                          'AGENT_LOOP_STATE_DIR': str(self.home / 'none'),
                                          'AGENT_LOOP_SESSION': 'mb-android'}):
            code, _, err = self.run_main(['--board', '14063', '--no-pulse',
                                          '--token-file', str(self.token)],
                                         cards=[('V1', 'Todo')])
        self.assertEqual(code, 0, err)
        self.assertFalse(pulse.exists())

    def test_sharing_one_board_keeps_two_sessions_apart(self):
        pulse = self.home / 'pulse'
        android = {'displayName': 'Multi Bot Android'}
        desktop = {'displayName': 'Multi Bot Desktop'}
        cards = [card('V1', 'Todo'),
                 card('V2', 'Todo', assignees=[android]),
                 card('V3', 'Todo', assignees=[android]),
                 card('V4', 'Todo', assignees=[desktop])]
        view = {'id': 3, 'slug': 'shared-view', 'title': 'Shared View'}
        with mock.patch.dict(os.environ, {'BOARD_PULSE_DIR': str(pulse),
                                          'AGENT_LOOP_STATE_DIR': str(self.home / 'none')}), \
                mock.patch.object(m, 'resolve_view', lambda board, ref, run: view):
            for session, owner in (('mb-android', 'Multi Bot Android'),
                                   ('mb-desktop', 'Multi Bot Desktop')):
                code, _, err = self.run_main(
                    ['--board', '14063', '--session', session, '--owner', owner,
                     '--view', 'shared-view', '--token-file', str(self.token)], cards=cards)
                self.assertEqual(code, 0, err)
        self.assertEqual(sorted(path.name for path in pulse.iterdir()),
                         ['board-14063.json', 'session-mb-android.json',
                          'session-mb-desktop.json'])
        android_pulse = json.loads((pulse / 'session-mb-android.json').read_text())
        desktop_pulse = json.loads((pulse / 'session-mb-desktop.json').read_text())
        self.assertEqual((android_pulse['session'], android_pulse['open']),
                         ('mb-android', 2))
        self.assertEqual((desktop_pulse['session'], desktop_pulse['open']),
                         ('mb-desktop', 1))
        self.assertEqual(desktop_pulse['filters']['owners'], ['multi bot desktop'])

    # saved-view scoping (VSTA-459)

    def view_fixture(self, added=(), mode='ALL', columns=()):
        return {'id': 77, 'slug': 'poteto-board', 'title': 'Poteto CI Advisor',
                'board_filters': {'matchFilters': mode, 'addedFilters': list(added)},
                'board_columns_view': list(columns)}

    def test_resolve_view_by_slug_title_or_id_fetches_details(self):
        views = [{'id': 77, 'slug': 'poteto-board', 'title': 'Poteto CI Advisor'}]
        detail = {'id': 77, 'slug': 'poteto-board', 'title': 'Poteto CI Advisor',
                  'board_filters': {'matchFilters': 'ALL',
                                    'addedFilters': [{'type': 'Labels',
                                                      'searchPayload': [{'id': 'lbl-1'}]}]},
                  'board_columns_view': [{'id': 5, 'title': 'Archive', 'visibility': False}]}
        for ref in ('poteto-board', 'Poteto CI Advisor', 'POTETO-BOARD', '77', 77):
            with self.subTest(ref=ref):
                runner = cli_runner([], views=views, details={'77': detail})
                resolved = m.resolve_view(15, ref, runner)
                self.assertEqual(resolved['id'], 77)
                self.assertEqual(resolved['board_filters'], detail['board_filters'])
                self.assertEqual(resolved['board_columns_view'], detail['board_columns_view'])
                self.assertEqual(runner.calls, [
                    ['--json', 'view', 'list', '--project', '15',
                     '--limit', '100', '--offset', '0'],
                    ['--json', 'view', 'get', '77']])

    def test_resolve_view_paginates_beyond_first_page(self):
        views = [{'id': 100 + n, 'slug': f'view-{n}', 'title': f'View {n}'}
                 for n in range(23)]
        views[18] = {'id': 999, 'slug': 'ht-product-lead',
                     'title': 'HT Product Lead'}
        detail = dict(views[18], board_filters={'matchFilters': 'ALL',
                                                'addedFilters': []},
                      board_columns_view=[])
        calls = []

        def runner(argv):
            calls.append(list(argv))
            if 'view' in argv and argv[argv.index('view') + 1] == 'list':
                offset = int(argv[argv.index('--offset') + 1])
                page_size = 10
                return json.dumps({'success': True,
                                   'views': views[offset:offset + page_size],
                                   'total': len(views)})
            view_id = argv[argv.index('view') + 2]
            if str(view_id) != '999':
                return json.dumps({'success': False})
            return json.dumps({'success': True, 'view': detail})

        resolved = m.resolve_view(15, 'ht-product-lead', runner)
        self.assertEqual(resolved['id'], 999)
        self.assertEqual(resolved['slug'], 'ht-product-lead')
        self.assertEqual(calls, [
            ['--json', 'view', 'list', '--project', '15',
             '--limit', '100', '--offset', '0'],
            ['--json', 'view', 'list', '--project', '15',
             '--limit', '100', '--offset', '10'],
            ['--json', 'view', 'list', '--project', '15',
             '--limit', '100', '--offset', '20'],
            ['--json', 'view', 'get', '999']])

    def test_resolve_view_rejects_missing_invalid_and_failed_list(self):
        views = [{'id': 77, 'slug': 'poteto-board', 'title': 'Poteto CI Advisor'}]
        runners = (cli_runner([], views=views),
                   lambda argv: 'not json',
                   lambda argv: json.dumps({'success': False, 'views': views}))
        for runner in runners:
            with self.subTest(runner=runner):
                with self.assertRaises(m.CheckError) as caught:
                    m.resolve_view(15, 'ghost', runner)
                self.assertIn("view 'ghost' not found on board 15", str(caught.exception))
        with self.assertRaises(m.CheckError) as caught:
            m.resolve_view(15, 'poteto-board', cli_runner([], views=views, details={}))
        self.assertIn("view 'poteto-board' not found on board 15", str(caught.exception))

    def test_missing_view_exits_two_with_clear_error(self):
        with mock.patch.object(m, 'run_cli',
                               lambda argv, token: json.dumps({'success': True, 'views': []})), \
                mock.patch.object(m, 'running_units', set):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = m.main(['--board', '15', '--token-file', str(self.token),
                               '--view', 'ghost'])
        self.assertEqual((code, out.getvalue()), (2, ''))
        self.assertIn("board-check: view 'ghost' not found on board 15", err.getvalue())

    def test_view_filters_by_label_uuid(self):
        cards = [card('VSTA-1', 'Todo', labels=[{'id': 'AB-12', 'name': 'Poteto CI Advisor'}]),
                 card('VSTA-2', 'Todo', labels=[{'id': 'CD-34', 'name': 'Other'}])]
        view = self.view_fixture([{'type': 'Labels', 'searchPayload': [{'id': 'ab-12'}]}])
        found = self.found(cards, view=view)
        self.assertEqual([row['key'] for row in found['todo']], ['VSTA-1'])

    def test_view_assignees_keep_agent_uuid_and_human_user_id_apart(self):
        agent = {'id': 6, 'type': 'agent', 'agentId': 'agent-uuid-1',
                 'displayName': 'Poteto CI Advisor'}
        human = {'id': 6, 'type': 'user', 'displayName': 'Valentin'}
        cards = [card('VSTA-1', 'Todo', assignees=[agent]),
                 card('VSTA-2', 'Todo', assignees=[human]),
                 card('VSTA-3', 'Todo')]
        by_agent = self.found(cards, view=self.view_fixture(
            [{'type': 'Assignees',
              'searchPayload': [{'id': 'agent-uuid-1', 'type': 'agent'}]}]))
        self.assertEqual([row['key'] for row in by_agent['todo']], ['VSTA-1'])
        by_human = self.found(cards, view=self.view_fixture(
            [{'type': 'Assignees', 'searchPayload': [{'id': 6, 'type': 'user'}]}]))
        self.assertEqual([row['key'] for row in by_human['todo']], ['VSTA-2'])
        unassigned = self.found(cards, view=self.view_fixture(
            [{'type': 'Assignees', 'searchPayload': [{'id': 'unassigned'}]}]))
        self.assertEqual([row['key'] for row in unassigned['todo']], ['VSTA-3'])

    def test_view_match_filters_all_vs_any(self):
        cards = [card('VSTA-1', 'Todo', labels=[{'name': 'mine'}], priority='Low'),
                 card('VSTA-2', 'Todo', labels=[{'name': 'other'}], priority='High'),
                 card('VSTA-3', 'Todo', labels=[{'name': 'mine'}], priority='High'),
                 card('VSTA-4', 'Todo', labels=[{'name': 'other'}], priority='Low')]
        added = [{'type': 'Labels', 'searchPayload': [{'name': 'Mine'}]},
                 {'type': 'Priority', 'searchPayload': [{'name': 'high'}]}]
        all_found = self.found(cards, view=self.view_fixture(added, 'ALL'))
        self.assertEqual([row['key'] for row in all_found['todo']], ['VSTA-3'])
        any_found = self.found(cards, view=self.view_fixture(added, 'ANY'))
        self.assertEqual([row['key'] for row in any_found['todo']],
                         ['VSTA-1', 'VSTA-2', 'VSTA-3'])

    def test_view_section_and_status_filters(self):
        cards = [card('VSTA-1', 'Todo', sectionId=98),
                 card('VSTA-2', 'Doing', sectionId=99),
                 card('VSTA-3', 'Todo', sectionId=99, status='Blocked')]
        sectioned = self.found(cards, view=self.view_fixture(
            [{'type': 'Sections', 'searchPayload': [{'id': 99}]}]))
        self.assertEqual([row['key'] for row in sectioned['stale_doing']], ['VSTA-2'])
        self.assertEqual(sectioned['todo'], [])
        status_view = self.view_fixture(
            [{'type': 'Status', 'searchPayload': [{'name': 'Blocked'}]}])
        self.assertTrue(m.matches_view(card('VSTA-4', 'Todo', status='Blocked'), status_view))
        self.assertFalse(m.matches_view(card('VSTA-5', 'Todo', status='Normal'), status_view))

    def test_view_hidden_column_hides_open_but_keeps_rolling_done(self):
        cards = [card('VSTA-1', 'Archive', sectionId=99),
                 card('VSTA-2', 'Todo', sectionId=98),
                 card('VSTA-3', 'Archive', sectionId=99, sectionIsDone=True,
                      staleness={'sectionChangedAt': self.now - 60})]
        view = self.view_fixture(
            columns=[{'id': 99, 'title': 'Archive', 'visibility': False}])
        pulse = {}
        found = self.found(cards, view=view, pulse_out=pulse)
        self.assertEqual([row['key'] for row in found['todo']], ['VSTA-2'])
        self.assertEqual(pulse['open'], 1)
        self.assertEqual(pulse['done'], {'1h': 1, '3h': 1, '6h': 1, '12h': 1})

    def test_view_resolves_once_and_records_filters_view_in_pulse(self):
        cards = [card('VSTA-1', 'Todo', labels=[{'id': 'lbl-1'}]),
                 card('VSTA-2', 'Todo')]
        views = [{'id': 77, 'slug': 'poteto-board', 'title': 'Poteto CI Advisor'}]
        detail = self.view_fixture(
            [{'type': 'Labels', 'searchPayload': [{'id': 'lbl-1'}]}])
        runner = cli_runner(cards, views=views, details={'77': detail})
        pulse = {}
        found = self.found(cards, run=runner, view='Poteto CI Advisor', pulse_out=pulse)
        self.assertEqual([row['key'] for row in found['todo']], ['VSTA-1'])
        self.assertEqual(pulse['open'], 1)
        self.assertEqual(pulse['filters']['view'],
                         {'id': 77, 'slug': 'poteto-board', 'title': 'Poteto CI Advisor',
                          'url': 'https://app.hypertask.ai/project?id=1&view=poteto-board'})
        self.assertEqual(pulse['filters']['include_unassigned'], False)
        self.assertEqual(pulse['filters']['scope'], 'view')
        self.assertEqual(len([argv for argv in runner.calls if 'view' in argv]), 2)

    def test_view_cli_writes_pulse_with_view_filter(self):
        pulse = self.home / 'pulse'
        views = [{'id': 77, 'slug': 'poteto-board', 'title': 'Poteto CI Advisor'}]
        detail = {'id': 77, 'slug': 'poteto-board', 'title': 'Poteto CI Advisor',
                  'board_filters': {'matchFilters': 'ALL',
                                    'addedFilters': [{'type': 'Labels',
                                                      'searchPayload': [{'id': 'lbl-1'}]}]},
                  'board_columns_view': []}
        runner = cli_runner([card('VSTA-1', 'Todo', labels=[{'id': 'lbl-1'}]),
                             card('VSTA-2', 'Todo')], views=views, details={'77': detail})
        with mock.patch.object(m, 'run_cli', lambda argv, token: runner(argv)), \
                mock.patch.object(m, 'running_units', set), \
                mock.patch.dict(os.environ, {'BOARD_PULSE_DIR': str(pulse),
                                             'AGENT_LOOP_STATE_DIR': str(self.home / 'none')}):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = m.main(['--board', '15', '--token-file', str(self.token),
                               '--view', 'poteto-board', '--write-pulse'])
        self.assertEqual(code, 0, err.getvalue())
        self.assertIn('todo VSTA-1', out.getvalue())
        payload = json.loads((pulse / 'board-15.json').read_text())
        self.assertEqual(payload['filters']['view'],
                         {'id': 77, 'slug': 'poteto-board', 'title': 'Poteto CI Advisor',
                          'url': 'https://app.hypertask.ai/project?id=15&view=poteto-board'})
        self.assertEqual(payload['filters']['scope'], 'view')

    def test_view_unknown_filter_type_raises_clear_error(self):
        cards = [card('VSTA-1', 'Todo')]
        view = self.view_fixture([{'type': 'Due Date', 'searchPayload': [{'id': 1}]}])
        with self.assertRaises(m.CheckError) as caught:
            self.found(cards, view=view)
        self.assertIn('unsupported view filter type: due date', str(caught.exception))

    # required board scope (VSTA-460)

    def test_unscoped_write_under_agent_loop_session_exits_two(self):
        pulse = self.home / 'pulse'
        with mock.patch.dict(os.environ, {'AGENT_LOOP_SESSION': 'mb-advisor',
                                          'BOARD_PULSE_DIR': str(pulse),
                                          'AGENT_LOOP_STATE_DIR': str(self.home / 'none')}):
            code, out, err = self.run_main(
                ['--board', '15', '--owner', 'Poteto CI Advisor',
                 '--token-file', str(self.token)], cards=[('V1', 'Todo')])
        self.assertEqual((code, out), (2, ''))
        self.assertIn('board-check: pass --view <slug|title|id>', err)
        self.assertIn('hypertask view create --project 15 --title "<Your Name>" '
                      '--label "<Your Name>"', err)
        self.assertIn('--whole-board', err)
        self.assertFalse(pulse.exists())

    def test_view_and_whole_board_together_exit_two(self):
        code, out, err = self.run_main(
            ['--board', '15', '--view', 'poteto-ci-advisor', '--whole-board',
             '--token-file', str(self.token), '--write-pulse'], cards=[('V1', 'Todo')])
        self.assertEqual((code, out), (2, ''))
        self.assertIn('pass either --view or --whole-board, not both', err)

    def test_view_pulse_footer_keeps_clickable_view_link_and_6h_done(self):
        pulse, state = self.home / 'pulse', self.home / 'loop'
        state.mkdir()
        (state / 'vision.json').write_text(json.dumps({
            'name': 'vision', 'once': False, 'every': '5m', 'session': 'mb-view',
            'check': 'agent-loop check board --board 15 --view poteto-ci-advisor'}))
        views = [{'id': 77, 'slug': 'poteto-ci-advisor', 'title': 'Poteto CI Advisor'}]
        detail = {'id': 77, 'slug': 'poteto-ci-advisor', 'title': 'Poteto CI Advisor',
                  'board_filters': {'matchFilters': 'ALL', 'addedFilters': []},
                  'board_columns_view': []}
        cards = [card('VSTA-1', 'Todo'),
                 card('VSTA-2', 'Done', sectionIsDone=True,
                      staleness={'sectionChangedAt': time.time() - 60})]
        runner = cli_runner(cards, views=views, details={'77': detail})
        env = {'BOARD_PULSE_DIR': str(pulse), 'AGENT_LOOP_STATE_DIR': str(state),
               'HOME': str(self.home), 'AGENT_LOOP_SESSION': 'mb-view'}
        with mock.patch.object(m, 'run_cli', lambda argv, token: runner(argv)), \
                mock.patch.object(m, 'running_units', set), \
                mock.patch.dict(os.environ, env):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = m.main(['--board', '15', '--token-file', str(self.token),
                               '--view', 'poteto-ci-advisor', '--write-pulse'])
        self.assertEqual(code, 0, err.getvalue())
        payload = json.loads((pulse / 'board-15.json').read_text())
        self.assertEqual(payload['done']['6h'], 1)
        self.assertEqual(payload['filters']['scope'], 'view')
        self.assertEqual(payload['filters']['view']['url'],
                         'https://app.hypertask.ai/project?id=15&view=poteto-ci-advisor')
        result = subprocess.run(
            [sys.executable, str(ROOT / 'scripts/board-pulse'), '--session', 'mb-view'],
            env={**os.environ, **env}, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(
            result.stdout.strip(),
            re.escape('View: [Poteto CI Advisor]'
                      '(https://app.hypertask.ai/project?id=15&view=poteto-ci-advisor) '
                      'Open: 1 · Done: 1h 1 · 3h 1 · 6h 1 · 12h 1')
            + r'(?: · \d+ workers?)? · Loop: on \(5m\) · \d{2}:\d{2} \S+$')

    def test_whole_board_pulse_footer_links_board_and_counts_6h(self):
        pulse, state = self.home / 'pulse', self.home / 'loop'
        state.mkdir()
        (state / 'board.json').write_text(json.dumps({
            'name': 'board', 'once': False, 'every': '5m', 'session': 'mb-owner',
            'check': 'agent-loop check board --board 13556 --whole-board'}))
        owner = {'displayName': 'Vstack Maintainer'}
        other = {'displayName': 'Other Agent'}
        cards = [card('VSTA-1', 'Todo', boardTitle='Vstack', assignees=[owner]),
                 card('VSTA-2', 'Todo', boardTitle='Vstack', assignees=[other]),
                 card('VSTA-3', 'Todo', boardTitle='Vstack'),
                 card('VSTA-4', 'Done', boardTitle='Vstack', sectionIsDone=True,
                      assignees=[owner], staleness={'sectionChangedAt': time.time() - 60})]
        env = {'BOARD_PULSE_DIR': str(pulse), 'AGENT_LOOP_STATE_DIR': str(state),
               'HOME': str(self.home)}
        with mock.patch.dict(os.environ, env):
            code, out, err = self.run_main(
                ['--board', '13556', '--whole-board', '--owner', 'Vstack Maintainer',
                 '--session', 'mb-owner', '--token-file', str(self.token)], cards=cards)
        self.assertEqual(code, 0, err)
        payload = json.loads((pulse / 'board-13556.json').read_text())
        self.assertEqual(payload['filters']['scope'], 'whole-board')
        self.assertEqual(payload['board_title'], 'Vstack')
        self.assertEqual(payload['board_url'], 'https://app.hypertask.ai/project?id=13556')
        self.assertEqual(payload['done']['6h'], 1)
        result = subprocess.run(
            [sys.executable, str(ROOT / 'scripts/board-pulse'), '--session', 'mb-owner'],
            env={**os.environ, **env}, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(
            result.stdout.strip(),
            re.escape('Board: [Vstack](https://app.hypertask.ai/project?id=13556) '
                      'Open: 2 · Done: 1h 1 · 3h 1 · 6h 1 · 12h 1')
            + r'(?: · \d+ workers?)? · Loop: on \(5m\) · \d{2}:\d{2} \S+$')

    def test_raw_board_check_writes_nothing_without_a_session(self):
        pulse = self.home / 'pulse'
        with mock.patch.dict(os.environ, {'BOARD_PULSE_DIR': str(pulse),
                                          'AGENT_LOOP_STATE_DIR': str(self.home / 'none')}):
            os.environ.pop('AGENT_LOOP_SESSION', None)
            code, _, err = self.run_main(['--board', '14063', '--token-file', str(self.token)],
                                         cards=[('V1', 'Todo')])
        self.assertEqual(code, 0, err)
        self.assertFalse(pulse.exists())


if __name__ == '__main__':
    unittest.main()
