"""agent-loop check primitives: strict exit contract, driven by fake gh and board-check binaries."""
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
COMMAND = ROOT / 'scripts/agent-loop'
SHA = 'a' * 40

FAKE_GH = '''#!PYTHON
import json, os, sys
from pathlib import Path
root = Path(os.environ["FAKE_GH_DIR"])
args = sys.argv[1:]
with (root / "calls.log").open("a") as log:
    log.write(" ".join(args) + "\\n")
routes = json.loads((root / "routes.json").read_text())
route = routes.get(args[-1], {"code": 1, "stderr": "no route for " + args[-1]})
if "raw" in route:
    sys.stdout.write(route["raw"])
else:
    sys.stdout.write(json.dumps(route.get("body", {})))
sys.stderr.write(route.get("stderr", ""))
sys.exit(route.get("code", 0))
'''

FAKE_BOARD = '''#!/bin/sh
printf '%s\\n' "$*" >> "$FAKE_BOARD_DIR/calls.log"
[ -f "$FAKE_BOARD_DIR/stdout" ] && cat "$FAKE_BOARD_DIR/stdout"
[ -f "$FAKE_BOARD_DIR/stderr" ] && cat "$FAKE_BOARD_DIR/stderr" >&2
exit "$(cat "$FAKE_BOARD_DIR/code")"
'''

PR = {'number': 12, 'state': 'open', 'merged': False, 'mergeable_state': 'clean',
      'head': {'sha': SHA}}


class LoopChecks(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        bin_dir = self.home / 'bin'
        bin_dir.mkdir()
        self.gh_dir = self.home / 'gh'
        self.gh_dir.mkdir()
        self.board_dir = self.home / 'board'
        self.board_dir.mkdir()
        self.routes = {}
        (self.gh_dir / 'routes.json').write_text('{}')
        gh = bin_dir / 'gh'
        gh.write_text(FAKE_GH.replace('PYTHON', sys.executable))
        gh.chmod(0o755)
        self.board = self.home / 'board-check'
        self.board.write_text(FAKE_BOARD)
        self.board.chmod(0o755)
        self.board_result(1)
        self.env = {key: value for key, value in os.environ.items()
                    if key not in ('XDG_CONFIG_HOME', 'MULTIBOT_BIN', 'HYPERTASKS_JWT_TOKEN')}
        self.env.update(HOME=str(self.home), PATH=f'{bin_dir}:{os.defpath}',
                        FAKE_GH_DIR=str(self.gh_dir), FAKE_BOARD_DIR=str(self.board_dir),
                        BOARD_CHECK_BIN=str(self.board))

    def run_loop(self, *args):
        return subprocess.run([sys.executable, str(COMMAND), *args], env=self.env,
                              capture_output=True, text=True, timeout=60)

    def run_pulse(self, *args):
        return subprocess.run([sys.executable, str(ROOT / 'scripts/board-pulse'), *args],
                              env=self.env, capture_output=True, text=True, timeout=60)

    def write_pulse(self, directory, payload):
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f'board-{payload["board"]}.json').write_text(json.dumps(payload))

    def route(self, endpoint, body=None, raw=None, code=0, stderr=''):
        route = {'code': code, 'stderr': stderr}
        if raw is not None:
            route['raw'] = raw
        else:
            route['body'] = body if body is not None else {}
        self.routes[endpoint] = route
        (self.gh_dir / 'routes.json').write_text(json.dumps(self.routes))

    def pr_routes(self, runs=(), statuses=(), state='success', sha=SHA, pr=None):
        runs = [runs] if isinstance(runs, dict) else runs
        statuses = [statuses] if isinstance(statuses, dict) else statuses
        self.route(f'repos/o/r/pulls/12', body=pr or PR)
        self.route(f'repos/o/r/commits/{sha}/check-runs?per_page=30',
                   body={'check_runs': list(runs)})
        self.route(f'repos/o/r/commits/{sha}/status', body={'state': state,
                                                            'statuses': list(statuses)})

    def board_result(self, code, stdout='', stderr=''):
        (self.board_dir / 'code').write_text(f'{code}\n')
        (self.board_dir / 'stdout').write_text(stdout)
        (self.board_dir / 'stderr').write_text(stderr)

    def board_calls(self):
        path = self.board_dir / 'calls.log'
        return path.read_text().splitlines() if path.exists() else []

    def gh_calls(self):
        path = self.gh_dir / 'calls.log'
        return path.read_text().splitlines() if path.exists() else []

    def pr(self, *extra, mode=None):
        args = ['check', 'pr', '--repo', 'o/r', '--pr', '12', *extra]
        return self.run_loop(*(args + (['--mode', mode] if mode else [])))

    def deploy(self, *extra):
        return self.run_loop('check', 'deploy', '--repo', 'o/r', '--sha', SHA, *extra)

    def deploy_routes(self, runs):
        self.route(f'repos/o/r/actions/runs?head_sha={SHA}&per_page=20',
                   body={'workflow_runs': list(runs)})

    # pr

    def test_green_checks_wake_with_one_line(self):
        self.pr_routes([], [{'id': 2, 'name': 'unit tests', 'status': 'completed',
                             'conclusion': 'success'}])
        result = self.pr()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(),
                         f'PR #12 ({SHA[:7]}) all checks completed green')
        self.assertIn('--cache 60s', self.gh_calls()[0])
        self.assertNotIn('--paginate', ' '.join(self.gh_calls()))
        self.assertEqual(self.gh_calls()[0].split()[0], 'api')

    def test_failed_check_wakes_with_its_name(self):
        self.pr_routes({'id': 3, 'name': 'unit tests', 'status': 'completed',
                        'conclusion': 'failure'})
        result = self.pr()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('failed checks: unit tests', result.stdout)

    def test_failed_commit_status_wakes_with_its_context(self):
        self.pr_routes({'id': 3, 'name': 'unit tests', 'status': 'completed',
                        'conclusion': 'success'}, [{'context': 'verifier', 'state': 'error'}])
        result = self.pr()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('failed checks: verifier', result.stdout)

    def test_newest_run_per_name_decides(self):
        self.pr_routes({'id': 1, 'name': 'unit tests', 'status': 'completed',
                        'conclusion': 'failure'})
        self.route(f'repos/o/r/commits/{SHA}/check-runs?per_page=30',
                   body={'check_runs': [{'id': 1, 'name': 'unit tests', 'status': 'completed',
                                         'conclusion': 'failure'},
                                        {'id': 9, 'name': 'unit tests', 'status': 'completed',
                                         'conclusion': 'success'}]})
        result = self.pr()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('all checks completed green', result.stdout)

    def test_pending_check_stays_quiet(self):
        self.pr_routes({'id': 3, 'name': 'unit tests', 'status': 'in_progress',
                        'conclusion': None})
        result = self.pr()
        self.assertEqual((result.returncode, result.stdout), (1, ''))

    def test_no_checks_yet_stays_quiet(self):
        self.pr_routes()
        result = self.pr()
        self.assertEqual((result.returncode, result.stdout), (1, ''))

    def test_pending_commit_status_stays_quiet(self):
        self.pr_routes({'id': 3, 'name': 'unit tests', 'status': 'completed',
                        'conclusion': 'success'}, [{'context': 'verifier', 'state': 'pending'}])
        result = self.pr()
        self.assertEqual((result.returncode, result.stdout), (1, ''))

    def test_merged_mode_wakes_on_merged_and_on_closed(self):
        self.route('repos/o/r/pulls/12', body={**PR, 'merged': True})
        self.assertEqual(self.pr(mode='merged').stdout.strip(), 'PR #12 merged')
        self.route('repos/o/r/pulls/12', body={**PR, 'merged': False, 'state': 'closed'})
        result = self.pr(mode='merged')
        self.assertEqual((result.returncode, result.stdout.strip()), (0, 'PR #12 merged'))

    def test_merged_mode_stays_quiet_on_an_open_pr(self):
        self.route('repos/o/r/pulls/12', body=PR)
        result = self.pr(mode='merged')
        self.assertEqual((result.returncode, result.stdout), (1, ''))

    def test_ready_mode_wakes_on_conflicts(self):
        self.pr_routes({'id': 3, 'name': 'unit tests', 'status': 'completed',
                        'conclusion': 'success'}, pr={**PR, 'mergeable_state': 'dirty'})
        result = self.pr(mode='ready')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('PR #12 has merge conflicts', result.stdout)

    def test_ready_mode_stays_quiet_when_behind(self):
        self.pr_routes({'id': 3, 'name': 'unit tests', 'status': 'completed',
                        'conclusion': 'success'}, pr={**PR, 'mergeable_state': 'behind'})
        self.assertEqual(self.pr(mode='ready').returncode, 1)

    def test_ready_mode_wakes_on_a_clean_green_pr(self):
        self.pr_routes({'id': 3, 'name': 'unit tests', 'status': 'completed',
                        'conclusion': 'success'})
        result = self.pr(mode='ready')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('all checks completed green', result.stdout)

    def test_explicit_sha_replaces_the_pr_head(self):
        other = 'b' * 40
        self.route('repos/o/r/pulls/12', body=PR)
        self.route(f'repos/o/r/commits/{other}/check-runs?per_page=30',
                   body={'check_runs': [{'id': 3, 'name': 'unit tests', 'status': 'completed',
                                         'conclusion': 'success'}]})
        self.route(f'repos/o/r/commits/{other}/status', body={'statuses': []})
        result = self.pr('--sha', other)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f'({other[:7]})', result.stdout)

    def test_gh_api_error_is_broken(self):
        self.route('repos/o/r/pulls/12', code=1, stderr='HTTP 502: bad gateway')
        result = self.pr()
        self.assertEqual((result.returncode, result.stdout), (2, ''))
        self.assertIn('HTTP 502', result.stderr)
        self.assertIn('gh api repos/o/r/pulls/12 failed (exit 1)', result.stderr)

    def test_check_runs_api_error_is_broken(self):
        self.route('repos/o/r/pulls/12', body=PR)
        self.route(f'repos/o/r/commits/{SHA}/check-runs?per_page=30', code=1,
                   stderr='rate limited')
        result = self.pr()
        self.assertEqual(result.returncode, 2)
        self.assertIn('rate limited', result.stderr)

    def test_invalid_json_is_broken(self):
        self.route('repos/o/r/pulls/12', raw='<html>oops</html>')
        result = self.pr()
        self.assertEqual((result.returncode, result.stdout), (2, ''))
        self.assertIn('returned invalid JSON', result.stderr)

    def test_invalid_arguments_exit_two(self):
        self.assertEqual(self.run_loop('check', 'pr', '--repo', 'o/r', '--pr', '0').returncode, 2)
        self.assertEqual(self.run_loop('check', 'pr', '--repo', 'nope', '--pr', '1').returncode, 2)

    # board

    def test_board_actionable_cards_wake_with_stdout(self):
        self.board_result(0, 'Todo VSTA-1: unclaimed card\n')
        result = self.run_loop('check', 'board', '--board', '13556')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'Todo VSTA-1: unclaimed card')
        self.assertEqual(self.board_calls(), ['--board 13556 --write-pulse'])

    def test_board_clean_is_quiet(self):
        self.board_result(1)
        result = self.run_loop('check', 'board', '--board', '13556')
        self.assertEqual((result.returncode, result.stdout), (1, ''))

    def test_board_forwards_label_and_token_file(self):
        self.board_result(1)
        self.run_loop('check', 'board', '--board', '13556', '--label', 'Vstack Maintainer',
                      '--token-file', '/tmp/jwt')
        self.assertEqual(self.board_calls(),
                         ['--board 13556 --write-pulse --label Vstack Maintainer --token-file /tmp/jwt'])

    def test_board_forwards_owner_and_keeps_its_exit_code(self):
        self.board_result(1)
        result = self.run_loop('check', 'board', '--board', '13556',
                               '--owner', 'Vstack Maintainer')
        self.assertEqual((result.returncode, result.stdout), (1, ''))
        self.assertEqual(self.board_calls(), ['--board 13556 --write-pulse --owner Vstack Maintainer'])
        self.board_result(0, 'todo VSTA-1: card\n')
        result = self.run_loop('check', 'board', '--board', '13556',
                               '--owner', 'Vstack Maintainer')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'todo VSTA-1: card')

    def test_board_forwards_view_and_include_unassigned(self):
        self.board_result(1)
        result = self.run_loop('check', 'board', '--board', '13556',
                               '--owner', 'Vstack Maintainer', '--view', 'poteto-board',
                               '--include-unassigned')
        self.assertEqual((result.returncode, result.stdout), (1, ''), result.stderr)
        self.assertEqual(self.board_calls(),
                         ['--board 13556 --write-pulse --owner Vstack Maintainer '
                          '--view poteto-board --include-unassigned'])

    def test_board_error_is_broken(self):
        self.board_result(2, '', 'board-check: no board token\n')
        result = self.run_loop('check', 'board', '--board', '13556')
        self.assertEqual((result.returncode, result.stdout), (2, ''))
        self.assertIn('board-check: no board token', result.stderr)
        self.assertIn('exited 2', result.stderr)

    def test_missing_board_binary_is_broken(self):
        self.env['BOARD_CHECK_BIN'] = str(self.home / 'gone')
        result = self.run_loop('check', 'board', '--board', '13556')
        self.assertEqual(result.returncode, 2)
        self.assertIn('cannot run gone', result.stderr)

    # board-pulse (VSTA-455)

    def test_board_pulse_prints_one_line_from_cache(self):
        pulse = self.home / 'pulse'
        self.write_pulse(pulse, {'board': '13556', 'updated_at': time.time(), 'open': 4,
                                 'done': {'1h': 1, '3h': 2, '6h': 3, '12h': 3},
                                 'loop': {'armed': False, 'name': None, 'every': None}})
        result = self.run_pulse('--board', '13556', '--pulse-dir', str(pulse))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(
            result.stdout.strip(),
            r'^Open: 4 · Done: 1h 1 · 3h 2 · 6h 3 · 12h 3 · STOPPED \(Loop: OFF\)'
            r' · \d{2}:\d{2} \S+$')

    def test_board_pulse_shows_live_worker_count(self):
        pulse = self.home / 'pulse'
        for board, workers, label in (('1', 1, '1 worker'), ('2', 4, '4 workers')):
            with self.subTest(workers=workers):
                self.write_pulse(pulse, {'board': board, 'updated_at': time.time(),
                                         'open': 3, 'active_workers': workers,
                                         'done': {'1h': 2, '3h': 4, '6h': 5, '12h': 7},
                                         'loop': {'armed': False, 'name': None, 'every': None}})
                result = self.run_pulse('--board', board, '--pulse-dir', str(pulse))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertRegex(
                    result.stdout.strip(),
                    r'^Open: 3 · Done: 1h 2 · 3h 4 · 6h 5 · 12h 7 · ' + re.escape(label)
                    + r' · STOPPED \(Loop: OFF\) · \d{2}:\d{2} \S+$')

    def test_board_pulse_reads_loop_state_live_and_prints_json(self):
        pulse = self.home / 'pulse'
        self.write_pulse(pulse, {'board': '13556', 'updated_at': time.time(), 'open': 4,
                                 'done': {'1h': 1, '3h': 2, '12h': 3},
                                 'loop': {'armed': False, 'name': None, 'every': None}})
        state = self.home / 'state'
        state.mkdir()
        (state / 'board.json').write_text(json.dumps(
            {'name': 'board', 'once': False, 'every': '5m',
             'check': 'agent-loop check board --board 13556'}))
        self.env['AGENT_LOOP_STATE_DIR'] = str(state)
        result = self.run_pulse('--board', '13556', '--pulse-dir', str(pulse), '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload['open'], 4)
        self.assertEqual(payload['loop'], {'armed': True, 'name': 'board', 'every': '5m'})
        human = self.run_pulse('--board', '13556', '--pulse-dir', str(pulse))
        self.assertEqual(human.returncode, 0, human.stderr)
        self.assertIn('Loop: on (5m)', human.stdout)
        self.assertRegex(human.stdout.strip(), r' · \d{2}:\d{2} \S+$')

    def test_board_pulse_refreshes_when_the_cache_is_missing(self):
        pulse = self.home / 'pulse'
        self.board_result(2, '', 'board-check: no board token\n')
        result = self.run_pulse('--board', '13556', '--pulse-dir', str(pulse))
        self.assertEqual((result.returncode, result.stdout), (2, ''))
        self.assertIn('board-check: no board token', result.stderr)
        self.assertEqual(self.board_calls(),
                         [f'--board 13556 --write-pulse --pulse-dir {pulse}'])

    def test_board_pulse_reads_one_session_and_all_of_them(self):
        pulse = self.home / 'pulse'
        pulse.mkdir(parents=True)
        for session, count in (('mb-android', 3), ('mb-desktop', 2)):
            (pulse / f'session-{session}.json').write_text(json.dumps(
                {'board': '14063', 'session': session, 'updated_at': time.time(),
                 'open': count, 'done': {'1h': 0, '3h': 0, '6h': 0, '12h': 0},
                 'loop': {'armed': False, 'name': None, 'every': None}}))
        state = self.home / 'state'
        state.mkdir()
        (state / 'android.json').write_text(json.dumps(
            {'name': 'android', 'once': False, 'every': '5m', 'session': 'mb-android',
             'check': 'agent-loop check board --board 14063'}))
        self.env['AGENT_LOOP_STATE_DIR'] = str(state)
        result = self.run_pulse('--session', 'mb-android', '--pulse-dir', str(pulse))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout.strip(),
                         r'^Open: 3 · Done: 1h 0 · 3h 0 · 6h 0 · 12h 0'
                         r' · Loop: on \(5m\) · \d{2}:\d{2} \S+$')
        missing = self.run_pulse('--session', 'mb-ghost', '--pulse-dir', str(pulse))
        self.assertEqual((missing.returncode, missing.stdout), (1, ''))
        self.assertIn('no pulse yet for session mb-ghost', missing.stderr)
        result = self.run_pulse('--all', '--json', '--pulse-dir', str(pulse))
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(sorted(payload), ['mb-android', 'mb-desktop'])
        self.assertEqual(payload['mb-android']['open'], 3)
        self.assertEqual(payload['mb-desktop']['open'], 2)
        self.assertEqual(payload['mb-desktop']['loop'],
                         {'armed': False, 'name': None, 'every': None})

    def test_board_pulse_reads_live_workers_overriding_stale_cache(self):
        pulse = self.home / 'pulse'
        pulse.mkdir(parents=True)
        for session, open_count, stale_workers in (('live-zero', 3, 2),
                                                   ('live-two', 4, 0)):
            (pulse / f'session-{session}.json').write_text(json.dumps({
                'board': '14063', 'session': session, 'updated_at': time.time(),
                'open': open_count, 'active_workers': stale_workers,
                'done': {'1h': 0, '3h': 0, '6h': 0, '12h': 0},
                'loop': {'armed': False, 'name': None, 'every': None}}))
        self.env['BOARD_PULSE_WORKERS_JSON'] = '{}'
        result = self.run_pulse('--session', 'live-zero', '--pulse-dir', str(pulse),
                                '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['active_workers'], 0)
        human = self.run_pulse('--session', 'live-zero', '--pulse-dir', str(pulse))
        self.assertEqual(human.returncode, 0, human.stderr)
        self.assertNotIn('worker', human.stdout)
        self.env['BOARD_PULSE_WORKERS_JSON'] = json.dumps({'live-two': 2})
        result = self.run_pulse('--session', 'live-two', '--pulse-dir', str(pulse),
                                '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['active_workers'], 2)
        human = self.run_pulse('--session', 'live-two', '--pulse-dir', str(pulse))
        self.assertEqual(human.returncode, 0, human.stderr)
        self.assertIn('· 2 workers ·', human.stdout)
        self.env['BOARD_PULSE_WORKERS_JSON'] = 'null'
        result = self.run_pulse('--session', 'live-zero', '--pulse-dir', str(pulse),
                                '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['active_workers'], 2)
        self.env['BOARD_PULSE_WORKERS_JSON'] = json.dumps({
            'live-zero': 1, 'live-two': 3})
        result = self.run_pulse('--all', '--json', '--pulse-dir', str(pulse))
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload['live-zero']['active_workers'], 1)
        self.assertEqual(payload['live-two']['active_workers'], 3)

    def test_board_check_parses_live_session_workers(self):
        loader = importlib.machinery.SourceFileLoader(
            'board_check_test', str(ROOT / 'scripts/board-check'))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        sample = '\n'.join((
            'Environment=PLAN_PICK_WORKER=1 MULTIBOT_SESSION_ID=abc PATH=/usr/bin',
            'Environment=PLAN_PICK_WORKER=1 MULTIBOT_SESSION_ID=abc NOTE="hello world"',
            'Environment=PLAN_PICK_WORKER=1 MULTIBOT_SESSION_ID=def',
            'Environment=MULTIBOT_SESSION_ID=abc',
            'Environment=PLAN_PICK_WORKER=0 MULTIBOT_SESSION_ID=abc',
            'Environment=PLAN_PICK_WORKER=1 MULTIBOT_SESSION_ID=',
        ))
        self.assertEqual(module._parse_worker_environments(sample),
                         {'abc': 2, 'def': 1})
        self.assertEqual(module.session_workers(
            {'BOARD_PULSE_WORKERS_JSON': json.dumps({'abc': 3})}), {'abc': 3})
        self.assertIsNone(module.session_workers({'BOARD_PULSE_WORKERS_JSON': 'null'}))

    def test_board_pulse_forwards_view_and_include_unassigned(self):
        pulse = self.home / 'pulse'
        self.write_pulse(pulse, {'board': '13556', 'updated_at': time.time(), 'open': 1,
                                 'done': {'1h': 0, '3h': 0, '12h': 0},
                                 'loop': {'armed': False, 'name': None, 'every': None}})
        self.board_result(1)
        result = self.run_pulse('--board', '13556', '--pulse-dir', str(pulse), '--refresh',
                                '--owner', 'Vstack Maintainer', '--view', 'poteto-board',
                                '--include-unassigned')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.board_calls(),
                         [f'--board 13556 --write-pulse --pulse-dir {pulse} '
                          '--owner Vstack Maintainer --view poteto-board --include-unassigned'])

    def test_board_pulse_forwards_whole_board(self):
        pulse = self.home / 'pulse'
        self.write_pulse(pulse, {'board': '13556', 'updated_at': time.time(), 'open': 1,
                                 'done': {'1h': 0, '3h': 0, '6h': 0, '12h': 0},
                                 'loop': {'armed': False, 'name': None, 'every': None}})
        self.board_result(1)
        result = self.run_pulse('--board', '13556', '--pulse-dir', str(pulse), '--refresh',
                                '--whole-board')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.board_calls(),
                         [f'--board 13556 --write-pulse --pulse-dir {pulse} --whole-board'])

    def test_board_pulse_self_test_passes(self):
        result = subprocess.run([sys.executable, str(ROOT / 'scripts/board-pulse'), '--self-test'],
                                env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('self-test ok', result.stdout)

    # deploy

    def test_deploy_green_workflow_wakes_with_conclusion(self):
        self.deploy_routes([{'name': 'CI', 'status': 'completed', 'conclusion': 'success'}])
        result = self.deploy()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f'o/r {SHA[:7]} workflows completed: CI success', result.stdout)
        self.assertIn(f'head_sha={SHA}&per_page=20', self.gh_calls()[0])

    def test_deploy_failed_workflow_wakes_with_its_name(self):
        self.deploy_routes([{'name': 'Unit tests', 'status': 'completed',
                             'conclusion': 'failure'}])
        result = self.deploy()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('failed workflows: Unit tests', result.stdout)

    def test_deploy_running_workflow_stays_quiet(self):
        self.deploy_routes([{'name': 'CI', 'status': 'in_progress', 'conclusion': None}])
        result = self.deploy()
        self.assertEqual((result.returncode, result.stdout), (1, ''))

    def test_deploy_below_min_runs_stays_quiet(self):
        self.deploy_routes([{'name': 'CI', 'status': 'completed', 'conclusion': 'success'}])
        result = self.deploy('--min-runs', '2')
        self.assertEqual((result.returncode, result.stdout), (1, ''))

    def test_deploy_workflow_filter_keeps_only_matching_runs(self):
        self.deploy_routes([{'name': 'CI', 'status': 'completed', 'conclusion': 'success'},
                            {'name': 'Deploy', 'status': 'in_progress', 'conclusion': None}])
        self.assertEqual(self.deploy('--workflow', 'deploy').returncode, 1)
        self.deploy_routes([{'name': 'CI', 'status': 'in_progress', 'conclusion': None},
                            {'name': 'Deploy', 'status': 'completed', 'conclusion': 'success'}])
        result = self.deploy('--workflow', 'DEPLOY')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('workflows completed: Deploy success', result.stdout)

    def test_deploy_api_error_is_broken(self):
        self.route(f'repos/o/r/actions/runs?head_sha={SHA}&per_page=20', code=1,
                   stderr='HTTP 500')
        result = self.deploy()
        self.assertEqual((result.returncode, result.stdout), (2, ''))
        self.assertIn('HTTP 500', result.stderr)

    # start

    def start(self, every, check):
        return self.run_loop('start', '--name', 'ci', '--session', 'mb-1', '--every', every,
                             '--check', check, '--prompt', 'wake', '--no-enable')

    def test_start_rejects_fast_github_check_primitives(self):
        for check in ('agent-loop check pr --repo o/r --pr 1',
                      f'agent-loop check deploy --repo o/r --sha {SHA}'):
            for every in ('60s', '1m', '4m'):
                with self.subTest(check=check, every=every):
                    result = self.start(every, check)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn(f'GitHub checks must run at --every 5m or slower (got {every})',
                                  result.stderr)
        self.assertFalse((self.home / '.local/state/agent-loop').exists())

    def test_board_pulse_footer_anchored_in_rules(self):
        skill = (ROOT / 'skills/valentin-mode/SKILL.md').read_text()
        for needle in ('board-pulse --session',
                       'Open: N · Done: 1h A · 3h B · 6h C · 12h D · N workers'
                       ' · Loop: on (5m) · HH:MM TZ',
                       'STOPPED (Loop: OFF)',
                       'Stopped at HH:MM TZ: <why>', 'Blocked on you (HH:MM TZ): <why>',
                       'View: [<Title>](https://app.hypertask.ai/project?id=<board>&view=<slug>)',
                       'Board: [<Title>](https://app.hypertask.ai/project?id=<board>)',
                       'agent-loop check board', '--view <slug|title|id>', '--whole-board'):
            with self.subTest(needle=needle):
                self.assertIn(needle, skill)
        rules = (ROOT / 'CLAUDE.md').read_text()
        for path in ('scripts/board-pulse', 'scripts/board-check', 'scripts/agent-loop',
                     'scripts/loop_checks.py', 'hooks/pacer-guard.py'):
            self.assertIn(path, rules)

    def test_start_accepts_five_minutes_and_board_at_one_minute(self):
        for every, check in (('5m', 'agent-loop check pr --repo o/r --pr 1'),
                             ('5m', f'agent-loop check deploy --repo o/r --sha {SHA}'),
                             ('1m', 'agent-loop check board --board 13556 --whole-board')):
            with self.subTest(every=every, check=check):
                result = self.start(every, check)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_start_rejects_unscoped_board_loop(self):
        result = self.start('5m', "agent-loop check board --board 15 "
                                  "--owner 'Poteto CI Advisor'")
        self.assertEqual(result.returncode, 2)
        self.assertIn('hypertask view create --project 15', result.stderr)
        self.assertIn('--view <slug|title|id>', result.stderr)
        self.assertIn('--whole-board', result.stderr)
        self.assertFalse((self.home / '.local/state/agent-loop' / 'ci.json').exists())

    def test_start_rejects_whole_board_watched_by_another_session(self):
        state = self.home / '.local/state/agent-loop'
        state.mkdir(parents=True)
        (state / 'other.json').write_text(json.dumps({
            'name': 'other', 'once': False, 'every': '5m', 'session': 'mb-other',
            'check': 'agent-loop check board --board 15 --view other'}))
        result = self.start('5m', 'agent-loop check board --board 15 --whole-board')
        self.assertEqual(result.returncode, 2)
        self.assertIn('--whole-board is forbidden on shared board 15', result.stderr)
        self.assertIn('--view <slug|title|id>', result.stderr)
        self.assertFalse((state / 'ci.json').exists())

    def test_start_accepts_view_and_single_owner_whole_board(self):
        result = self.start('5m', 'agent-loop check board --board 15 --view poteto-ci-advisor')
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.start('5m', 'agent-loop check board --board 13556 --whole-board')
        self.assertEqual(result.returncode, 0, result.stderr)

    def run_pacer(self, command):
        payload = json.dumps({'tool_name': 'Bash', 'tool_input': {'command': command},
                              'cwd': str(self.home)})
        return subprocess.run([sys.executable, str(ROOT / 'hooks/pacer-guard.py')],
                              input=payload, env=self.env, capture_output=True, text=True,
                              timeout=60)

    def test_pacer_guard_blocks_unscoped_board_loop_and_allows_scoped(self):
        base = 'agent-loop start --name board --session mb-1 --every 5m --prompt wake '
        blocked = self.run_pacer(
            base + '--check "agent-loop check board --board 15 '
                   "--owner 'Poteto CI Advisor'\"")
        self.assertEqual(blocked.returncode, 2)
        self.assertIn('hypertask view create --project 15', blocked.stderr)
        self.assertIn('--view <slug|title|id>', blocked.stderr)
        for check in ('agent-loop check board --board 15 --view poteto-ci-advisor',
                      'agent-loop check board --board 15 --whole-board'):
            with self.subTest(check=check):
                allowed = self.run_pacer(base + f'--check "{check}"')
                self.assertEqual(allowed.returncode, 0, allowed.stderr)

    def test_pacer_guard_blocks_whole_board_on_shared_board(self):
        state = self.home / '.local/state/agent-loop'
        state.mkdir(parents=True)
        (state / 'other.json').write_text(json.dumps({
            'name': 'other', 'once': False, 'every': '5m', 'session': 'mb-other',
            'check': 'agent-loop check board --board 15 --view other'}))
        result = self.run_pacer(
            'agent-loop start --name board --session mb-1 --every 5m --prompt wake '
            '--check "agent-loop check board --board 15 --whole-board"')
        self.assertEqual(result.returncode, 2)
        self.assertIn('--whole-board is forbidden on shared board 15', result.stderr)


if __name__ == '__main__':
    unittest.main()
