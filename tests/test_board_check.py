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
import subprocess
import tempfile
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

    def test_owner_keeps_unassigned_cards_and_skips_other_owners(self):
        cards = [card('VSTA-1', 'Todo'),
                 card('VSTA-2', 'Todo', assignees=[{'displayName': 'Vstack Maintainer'}]),
                 card('VSTA-3', 'Todo', assignees=[{'displayName': 'vstack maintainer'}]),
                 card('VSTA-4', 'Todo', assignees=[{'agent': {'displayName': 'Vstack Maintainer'}}]),
                 card('VSTA-5', 'Todo', assignees=[{'displayName': 'yeoux.net'},
                                                   {'displayName': 'Vstack Maintainer'}]),
                 card('VSTA-6', 'Todo', assignees=[{'displayName': 'yeoux.net'}]),
                 card('VSTA-7', 'Todo', assignees=[{'displayName': 'VSTACK MAINTAINER'}])]
        found = self.found(cards, owners=['Vstack Maintainer'])
        self.assertEqual([row['key'] for row in found['todo']],
                         ['VSTA-1', 'VSTA-2', 'VSTA-3', 'VSTA-4', 'VSTA-5', 'VSTA-7'])

    def test_owner_filter_also_applies_to_doing_and_review(self):
        cards = [card('VSTA-1', 'Doing', assignees=[{'name': 'Vstack Maintainer'}]),
                 card('VSTA-2', 'Doing', assignees=[{'displayName': 'yeoux.net'}]),
                 card('VSTA-3', 'AI Review', assignees=[{'displayName': 'yeoux.net'}])]
        found = self.found(cards, owners=['vstack maintainer'])
        self.assertEqual([row['key'] for row in found['stale_doing']], ['VSTA-1'])
        self.assertEqual(found['needs_review'], [])

    def test_owner_flag_keeps_and_skips_cards(self):
        code, out, _ = self.run_main(
            ['--board', '1', '--token-file', str(self.token), '--owner', 'Vstack Maintainer'],
            cards=[('VSTA-1', 'Todo', {'assignees': [{'displayName': 'yeoux.net'}]}),
                   ('VSTA-2', 'Todo', {'assignees': [{'displayName': 'Vstack Maintainer'}]}),
                   ('VSTA-3', 'Todo')])
        self.assertEqual(code, 0)
        self.assertIn('todo VSTA-2', out)
        self.assertIn('todo VSTA-3', out)
        self.assertNotIn('VSTA-1', out)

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


if __name__ == '__main__':
    unittest.main()
