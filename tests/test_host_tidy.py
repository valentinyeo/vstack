import contextlib
import importlib.machinery
import importlib.util
import io
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader('host_tidy_test', str(ROOT / 'scripts/host-tidy'))
spec = importlib.util.spec_from_loader(loader.name, loader)
h = importlib.util.module_from_spec(spec)
loader.exec_module(h)


class HostTidyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.tmp = self.root / 'tmp'
        self.tmp.mkdir()
        self.old = time.time() - 4 * 86400
        self.output = io.StringIO()
        self.redirect = contextlib.redirect_stdout(self.output)
        self.redirect.__enter__()
        self.addCleanup(self.redirect.__exit__, None, None, None)

    def stale(self, name):
        path = self.tmp / name
        path.write_text('scratch')
        os.utime(path, (self.old, self.old))
        return path

    def test_default_dry_run_and_apply_only_remove_old_owned_entries(self):
        old = self.stale('old')
        recent = self.tmp / 'recent'
        recent.write_text('keep')
        self.assertEqual(h.tidy(self.tmp, 3), 0)
        self.assertTrue(old.exists())
        self.assertIn('WOULD REMOVE', self.output.getvalue())
        self.assertEqual(h.tidy(self.tmp, 3, apply=True), 0)
        self.assertFalse(old.exists())
        self.assertTrue(recent.exists())
        self.assertEqual(h.tidy(self.tmp, 3, apply=True), 0)

    def test_cutoff_is_strict_and_configurable(self):
        entry = self.stale('cutoff')
        with patch.object(h.time, 'time', return_value=self.old + 3 * 86400):
            h.tidy(self.tmp, 3, apply=True)
        self.assertTrue(entry.exists())
        with patch.object(h.time, 'time', return_value=self.old + 3 * 86400 + 1):
            h.tidy(self.tmp, 3, apply=True)
        self.assertFalse(entry.exists())

    def test_other_uid_links_sockets_and_safe_exclusions_survive(self):
        old = self.stale('another-user')
        with patch.object(h.os, 'getuid', return_value=os.getuid() + 1):
            h.tidy(self.tmp, 3, apply=True)
        self.assertTrue(old.exists())
        old.unlink()
        protected = [self.stale(name) for name in ('ssh-old', 'tmux-old', '.X11-unix', 'systemd-private-old')]
        target = self.root / 'outside'
        target.write_text('never touch')
        link = self.tmp / 'link'
        link.symlink_to(target)
        os.utime(link, (self.old, self.old), follow_symlinks=False)
        pipe = self.tmp / 'pipe'
        os.mkfifo(pipe)
        os.utime(pipe, (self.old, self.old))
        h.tidy(self.tmp, 3, apply=True)
        self.assertTrue(all(path.exists() for path in protected))
        self.assertTrue(link.is_symlink())
        self.assertEqual(target.read_text(), 'never touch')
        self.assertTrue(pipe.exists())

    def test_stale_parent_with_recent_or_foreign_child_is_kept(self):
        directory = self.tmp / 'parent'
        directory.mkdir()
        child = directory / 'recent'
        child.write_text('keep')
        os.utime(directory, (self.old, self.old))
        h.tidy(self.tmp, 3, apply=True)
        self.assertTrue(child.exists())
        os.utime(child, (self.old, self.old))
        with patch.object(h.os, 'getuid', return_value=os.getuid() + 1):
            h.tidy(self.tmp, 3, apply=True)
        self.assertTrue(child.exists())
        h.tidy(self.tmp, 3, apply=True)
        self.assertFalse(directory.exists())

    def test_git_worktree_nested_repo_and_live_scratch_are_never_removed(self):
        for name in ('repo', 'container/nested'):
            repo = self.tmp / name
            repo.mkdir(parents=True)
            (repo / '.git').write_text('gitdir: /some/main/.git/worktrees/branch')
        for path in sorted(self.tmp.rglob('*'), reverse=True):
            os.utime(path, (self.old, self.old))
        h.tidy(self.tmp, 3, apply=True)
        self.assertTrue((self.tmp / 'repo/.git').exists())
        self.assertTrue((self.tmp / 'container/nested/.git').exists())
        scratch = self.stale('open-file')
        with scratch.open():
            h.tidy(self.tmp, 3, apply=True)
        self.assertTrue(scratch.exists())

    def test_optional_docker_is_never_called_in_dry_run_or_without_flag(self):
        with patch.object(h.shutil, 'which', return_value='/bin/docker'), \
                patch.object(h.subprocess, 'run') as run:
            h.tidy(self.tmp, 3, apply=True)
            h.tidy(self.tmp, 3, docker=True)
            run.assert_not_called()
            h.tidy(self.tmp, 3, apply=True, docker=True)
            run.assert_called_once_with(['docker', 'system', 'prune', '-f', '--filter', 'until=72h'],
                                        timeout=240, check=True)
        with patch.object(h.shutil, 'which', return_value=None), patch.object(h.subprocess, 'run') as run:
            h.tidy(self.tmp, 3, apply=True, docker=True)
            run.assert_not_called()

    def test_write_units_no_enable_uses_scratch_home_and_xdg(self):
        config = self.root / 'config'
        with patch.dict(os.environ, {'HOME': str(self.root), 'XDG_CONFIG_HOME': str(config)}), \
                patch('host_units.subprocess.run') as run:
            self.assertEqual(h.main(['--write-units', '--no-enable', '--dir', '/tmp/repo']), 0)
        run.assert_not_called()
        service = (config / 'systemd/user/vps-tidy.service').read_text()
        timer = (config / 'systemd/user/vps-tidy.timer').read_text()
        for text in ('"/tmp/repo/scripts/host-tidy" --apply', 'CPUQuota=50%',
                     'MemoryMax=512M', 'TimeoutStartSec=300'):
            self.assertIn(text, service)
        self.assertIn('OnCalendar=*-*-* 03:00:00', timer)
        self.assertIn('RandomizedDelaySec=10min', timer)
        self.assertNotIn('--docker', service)

    def test_invalid_age_cannot_delete_anything(self):
        for value in ('0', '-1', 'nan', 'inf'):
            with self.subTest(value=value), self.assertRaises(SystemExit) as stopped:
                h.main(['--max-age-days', value])
            self.assertEqual(stopped.exception.code, 2)


if __name__ == '__main__':
    unittest.main()
