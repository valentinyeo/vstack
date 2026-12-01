"""Standalone local leases keep ownership, heartbeats and worktree safety intact."""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader('fleet_lease_test', str(ROOT / 'skills/hypertask-work/lease'))
spec = importlib.util.spec_from_loader(loader.name, loader)
lease = importlib.util.module_from_spec(spec)
loader.exec_module(lease)
NOW = 1800000000


class LeaseTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        self.path = self.directory / 'SOFT-1.json'
        for signum in (signal.SIGTERM, signal.SIGINT):
            self.addCleanup(signal.signal, signum, signal.getsignal(signum))
        for patcher in (patch.object(lease, 'LEASES', self.directory),
                        patch.object(lease, 'shared_refusal', return_value=None)):
            patcher.start()
            self.addCleanup(patcher.stop)

    @staticmethod
    def write_start_fails_child_gone():
        """Model child dead before the first lease write; end still clears."""
        def fake(key, action, pid, directory=None, now=None):
            if action == 'start':
                raise ValueError('worker PID does not exist')
        return fake

    @staticmethod
    def write_child_gone_before_beat():
        """Start and end succeed; every beat sees a dead worker (race-safe under load)."""
        def fake(key, action, pid, directory=None, now=None):
            if action == 'start':
                return
            if action == 'beat':
                raise ValueError('worker PID does not exist')
            if action == 'end':
                return
            raise AssertionError(f'unexpected lease write {action!r}')
        return fake

    def seed(self, **overrides):
        value = dict(pid=os.getpid(), host=socket.gethostname(), started=NOW - 100, last_beat=NOW)
        self.path.write_text(json.dumps({**value, **overrides}))

    def test_start_beat_end_atomic_and_idempotent(self):
        pid = os.getpid()
        lease.write('SOFT-1', 'start', pid, self.directory, NOW)
        lease.write('SOFT-1', 'start', pid, self.directory, NOW + 1)
        lease.write('SOFT-1', 'beat', pid, self.directory, NOW + 2)
        record = json.loads(self.path.read_text())
        self.assertEqual(record['started'], NOW)
        self.assertEqual(record['last_beat'], NOW + 2)
        lease.write('SOFT-1', 'end', pid + 1, self.directory, NOW + 3)
        self.assertTrue(self.path.exists())
        lease.write('SOFT-1', 'end', pid, self.directory, NOW + 3)
        lease.write('SOFT-1', 'end', pid, self.directory, NOW + 3)
        self.assertFalse(self.path.exists())
        self.assertEqual(list(self.directory.glob('SOFT-1.*')), [self.directory / 'SOFT-1.lock'])

    def test_other_worker_cannot_overwrite_live_lease(self):
        self.seed(host='other-host')
        with self.assertRaisesRegex(ValueError, 'another live worker'):
            lease.write('SOFT-1', 'start', os.getpid(), self.directory, NOW)
        self.assertEqual(json.loads(self.path.read_text())['host'], 'other-host')
        # A beat that lands while this write runs is later than `now`, and that owner
        # is still live (VSTA-257).
        live = os.getppid()
        self.seed(pid=live, last_beat=NOW + 30)
        with self.assertRaisesRegex(ValueError, 'another live worker'):
            lease.write('SOFT-1', 'start', os.getpid(), self.directory, NOW)
        self.seed(pid=live, last_beat=NOW + 900)
        lease.write('SOFT-1', 'start', os.getpid(), self.directory, NOW)
        self.assertEqual(json.loads(self.path.read_text())['pid'], os.getpid())
        self.seed(pid=999999999)
        lease.write('SOFT-1', 'start', os.getpid(), self.directory, NOW)
        self.assertEqual(json.loads(self.path.read_text())['pid'], os.getpid())

    def test_beat_requires_a_matching_owner_and_a_live_pid(self):
        with self.assertRaisesRegex(ValueError, 'no matching lease'):
            lease.write('SOFT-1', 'beat', os.getpid(), self.directory, NOW)
        self.seed(pid=999999999)
        with self.assertRaisesRegex(ValueError, 'no matching lease'):
            lease.write('SOFT-1', 'beat', os.getpid(), self.directory, NOW)
        with self.assertRaisesRegex(ValueError, 'worker PID does not exist'):
            lease.write('SOFT-1', 'beat', 999999999, self.directory, NOW)

    def test_stale_foreign_lease_can_be_replaced(self):
        self.seed(host='other-host', last_beat=NOW - 900)
        lease.write('SOFT-1', 'start', os.getpid(), self.directory, NOW)
        self.assertEqual(json.loads(self.path.read_text())['host'], socket.gethostname())

    def test_freshness_window_includes_future_beats_but_not_its_boundary(self):
        for offset, fresh in ((-900, False), (-899, True), (0, True),
                              (60, True), (899, True), (900, False)):
            with self.subTest(offset=offset):
                self.assertEqual(lease.lease_fresh(NOW, {'last_beat': NOW + offset}), fresh)
        self.assertTrue(lease.lease_fresh(NOW, {'last_beat': '2027-01-15T08:00:00Z'}))

    def test_failed_atomic_replace_keeps_old_record_and_cleans_temporary_file(self):
        self.seed()
        before = self.path.read_bytes()
        with patch.object(lease.os, 'replace', side_effect=OSError('write failed')):
            with self.assertRaisesRegex(OSError, 'write failed'):
                lease.write('SOFT-1', 'beat', os.getpid(), self.directory, NOW + 1)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(sorted(p.name for p in self.directory.iterdir()),
                         ['SOFT-1.json', 'SOFT-1.lock'])

    def test_manual_lifecycle_never_starts_a_board_command(self):
        with patch.object(lease.subprocess, 'Popen') as spawn, \
                patch.object(lease.subprocess, 'run') as run:
            for action in ('start', 'beat', 'end'):
                self.assertEqual(self.lease_main(['SOFT-1', action, '--pid', str(os.getpid())]), 0)
            spawn.assert_not_called()
            run.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_watch_beats_every_minute_and_cleans_up_on_exit(self):
        with patch.object(lease, 'pid_alive', side_effect=[True, True, True, False]), \
                patch.object(lease.time, 'sleep') as pause:
            self.assertEqual(self.lease_main(['SOFT-1', 'watch', '--pid', str(os.getpid())]), 0)
        pause.assert_called_once_with(60)
        self.assertFalse(self.path.exists())

    def test_interrupted_watch_cleans_up(self):
        with patch.object(lease.time, 'sleep', side_effect=KeyboardInterrupt):
            self.assertEqual(self.lease_main(['SOFT-1', 'watch', '--pid', str(os.getpid())]), 0)
        self.assertFalse(self.path.exists())

    def test_invalid_arguments_never_write_a_lease(self):
        for args in (['../escape', 'start'], ['SOFT-1', 'start', '--pid', '0'],
                     ['SOFT-1', 'run'], ['SOFT-1', 'beat', '--unknown']):
            with self.subTest(args=args), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as caught:
                    self.lease_main(args)
                self.assertEqual(caught.exception.code, 2)
        self.assertFalse(self.path.exists())

    def test_copied_script_works_alone_in_the_default_home_location(self):
        standalone = self.directory / 'standalone-lease'
        shutil.copy2(ROOT / 'skills/hypertask-work/lease', standalone)
        env = {k: v for k, v in os.environ.items()
               if k not in ('FLEET_LEASE_DIR', 'FLEET_PROC_DIR', 'PYTHONPATH')}
        env['HOME'] = str(self.directory / 'home')
        path = Path(env['HOME']) / '.local/state/fleet/leases/SOFT-1.json'
        for action in ('start', 'beat', 'end'):
            result = subprocess.run([sys.executable, str(standalone), 'SOFT-1', action,
                                     '--pid', str(os.getpid())], env=env,
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            if action != 'end':
                record = json.loads(path.read_text())
                self.assertEqual(set(record), {'pid', 'host', 'started', 'last_beat'})
                self.assertEqual(record['pid'], os.getpid())
        self.assertFalse(path.exists())

    def launch_dir(self):
        """A launch directory the lease accepts: outside git, holding its brief."""
        where = self.directory / 'launch'
        where.mkdir(exist_ok=True)
        (where / 'brief.txt').write_text('fix it\n')
        return where

    def test_wrapper_fast_command_and_exit_status(self):
        env = {**os.environ, 'MULTIPROMPT_TAB': '', 'FLEET_LEASE_DIR': str(self.directory),
               'PATH': os.environ.get('PATH', '')}
        for code in (0, 7):
            result = subprocess.run([str(ROOT / 'skills/hypertask-work/lease'), 'SOFT-1', 'run', '--', sys.executable, '-c', f'raise SystemExit({code})'], env=env, cwd=self.launch_dir(), capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, code, result.stderr)
            self.assertFalse(self.path.exists())

    def test_child_exits_between_spawn_and_first_lease(self):
        child = Mock(pid=999999999, returncode=0)
        child.poll.return_value = 0
        with patch.object(sys, 'argv', ['lease', 'SOFT-1', 'run', '--', 'true']), \
                patch.object(lease.subprocess, 'Popen', return_value=child), \
                patch.object(lease, 'write', side_effect=self.write_start_fails_child_gone()):
            self.assertEqual(lease.main(), 0)
        child.terminate.assert_not_called()

    def test_child_exits_between_poll_and_beat(self):
        child = Mock(pid=999999999, returncode=0)
        child.poll.side_effect = [None, 0]
        with patch.object(sys, 'argv', ['lease', 'SOFT-1', 'run', '--', 'true']), \
                patch.object(lease.subprocess, 'Popen', return_value=child), \
                patch.object(lease, 'write', side_effect=self.write_child_gone_before_beat()):
            self.assertEqual(lease.main(), 0)
        child.terminate.assert_not_called()

    def lease_main(self, argv):
        """Run one lease action in this process, without board access."""
        with patch.object(sys, 'argv', ['lease', *argv]):
            return lease.main()

    def test_a_worker_that_ran_nothing_says_so(self):
        """VSTA-182: every lane used up, plan-pick exits 75, and the launch command's
        `| tail` handed bash tail's 0, so the run read as started. The lease now says it."""
        said = io.StringIO()
        no_lane = 'plan-pick: no lane left, nothing ran. every lane is used up or limited\n'
        with contextlib.redirect_stderr(said):
            code = self.lease_main(['VSTA-182', 'run', '--', sys.executable, '-c',
                                    f'import sys; sys.stderr.write({no_lane!r}); sys.exit(75)'])
        self.assertEqual(code, 75, 'the exit code still reaches the caller')
        self.assertIn('lease: VSTA-182 worker exited 75: nothing ran, waiting for a lane',
                      said.getvalue())

    def test_a_worker_that_worked_reports_a_plain_exit(self):
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            code = self.lease_main(['SOFT-1', 'run', '--', sys.executable, '-c', 'pass'])
        self.assertEqual(code, 0)
        self.assertIn('lease: SOFT-1 worker exited 0', said.getvalue())
        self.assertNotIn('nothing ran', said.getvalue())

    def test_wrapper_registers_running_child(self):
        env = {**os.environ, 'MULTIPROMPT_TAB': '', 'FLEET_LEASE_DIR': str(self.directory)}
        code = "import json,os,pathlib; p=pathlib.Path(os.environ['FLEET_LEASE_DIR'])/'SOFT-1.json'; import time; time.sleep(.2); d=json.loads(p.read_text()); assert d['pid']==os.getpid()"
        result = subprocess.run([str(ROOT / 'skills/hypertask-work/lease'), 'SOFT-1', 'run', '--', sys.executable, '-c', code], env=env, cwd=self.launch_dir(), capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.path.exists())


class PidTest(unittest.TestCase):
    def test_live_dead_invalid_and_inaccessible_processes(self):
        self.assertTrue(lease.pid_alive(os.getpid()))
        for pid in (0, -1, None, '123', 999999999):
            with self.subTest(pid=pid):
                self.assertFalse(lease.pid_alive(pid))
        with patch.object(lease.os, 'kill', side_effect=PermissionError):
            self.assertTrue(lease.pid_alive(123))
        with patch.object(lease.os, 'kill', side_effect=ProcessLookupError):
            self.assertFalse(lease.pid_alive(123))

    def test_zombies_are_not_live_and_a_gone_stat_does_not_crash(self):
        with tempfile.TemporaryDirectory() as temporary:
            proc = Path(temporary)
            entry = proc / str(os.getpid())
            entry.mkdir()
            stat = entry / 'stat'
            with patch.object(lease, 'PROC', proc):
                stat.write_text(f'{os.getpid()} (worker name) Z 1 0 0')
                self.assertFalse(lease.pid_alive(os.getpid()))
                stat.write_text(f'{os.getpid()} (worker name) S 1 0 0')
                self.assertTrue(lease.pid_alive(os.getpid()))
                stat.unlink()
                self.assertTrue(lease.pid_alive(os.getpid()))


class SharedCheckoutTest(unittest.TestCase):
    """The lease refuses a worker in a shared checkout (VSTA-259).

    A `cd <worktree>` whose directory is gone leaves bash in the shared checkout, and
    other chats read that checkout live. A worker starts in a linked worktree on a
    branch, never in the main worktree or on the default branch.
    """

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(os.path.realpath(self.temp.name))
        self.home = self.dir / 'home'
        self.home.mkdir()
        self.leases = self.dir / 'leases'
        self.marker = self.dir / 'started'
        self.bin = self.dir / 'bin'
        self.bin.mkdir()
        stub = self.bin / 'hypertask'
        stub.write_text('#!/bin/sh\nexit 3\n')
        stub.chmod(0o755)
        self.repo = self.dir / 'repo'
        self.new_repo(self.repo)
        self.feature = self.dir / 'wt-feature'
        self.git('-C', str(self.repo), 'worktree', 'add', '-q', '-b', 'vsta-259', str(self.feature))

    def git(self, *args):
        env = {**os.environ, 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_SYSTEM': os.devnull,
               'GIT_AUTHOR_NAME': 'Test', 'GIT_AUTHOR_EMAIL': 'test@example.com',
               'GIT_COMMITTER_NAME': 'Test', 'GIT_COMMITTER_EMAIL': 'test@example.com'}
        return subprocess.run(['git', *args], env=env, check=True, capture_output=True,
                              text=True, timeout=30)

    def new_repo(self, path, branch='main'):
        """A repo whose main worktree sits on `branch`."""
        self.git('init', '-q', str(path))
        self.git('-C', str(path), 'commit', '-q', '--allow-empty', '-m', 'init')
        self.git('-C', str(path), 'branch', '-M', branch)

    def run_lease(self, cwd):
        """One real `lease run` in `cwd`; its child leaves a marker when it starts."""
        child = [sys.executable, '-c',
                 f'import pathlib; pathlib.Path({str(self.marker)!r}).write_text("started")']
        env = {**os.environ, 'HOME': str(self.home), 'MULTIPROMPT_TAB': '',
               'FLEET_LEASE_DIR': str(self.leases),
               'PATH': f'{self.bin}{os.pathsep}{os.environ.get("PATH", "")}'}
        return subprocess.run([str(ROOT / 'skills/hypertask-work/lease'), 'VSTA-259', 'run', '--',
                               *child], cwd=cwd, env=env, capture_output=True, text=True,
                              timeout=60)

    def assert_started_nothing(self, done):
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertFalse(self.marker.exists(), 'no worker process started')
        self.assertFalse((self.leases / 'VSTA-259.json').exists(), 'no lease taken')

    def test_main_worktree_is_refused(self):
        done = self.run_lease(self.repo)
        self.assert_started_nothing(done)
        self.assertEqual(done.stderr.strip(),
                         f'lease: refusing to run a worker in a shared checkout ({self.repo} on main); '
                         'make a git worktree on a branch first')

    def test_default_branch_checkout_is_refused(self):
        other = self.dir / 'repo-default-branch'
        self.new_repo(other)
        self.git('-C', str(other), 'checkout', '-q', '-b', 'elsewhere')
        checkout = self.dir / 'wt-main'
        self.git('-C', str(other), 'worktree', 'add', '-q', str(checkout), 'main')
        done = self.run_lease(checkout)
        self.assert_started_nothing(done)
        self.assertIn(f'({checkout} on main)', done.stderr)

    def test_linked_worktree_on_a_branch_starts(self):
        done = self.run_lease(self.feature)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(self.marker.exists(), 'the worker ran')
        self.assertFalse((self.leases / 'VSTA-259.json').exists(), 'the lease ended with it')

    def test_a_directory_outside_git_starts_only_with_a_brief(self):
        plain = self.dir / 'plain'
        plain.mkdir()
        refused = self.run_lease(plain)
        self.assert_started_nothing(refused)
        self.assertIn('holds no brief.txt', refused.stderr)
        (plain / 'brief.txt').write_text('fix it\n')
        allowed = self.run_lease(plain)
        self.assertEqual(allowed.returncode, 0, allowed.stderr)
        self.assertTrue(self.marker.exists(), 'the worker ran')


if __name__ == "__main__":
    unittest.main()
