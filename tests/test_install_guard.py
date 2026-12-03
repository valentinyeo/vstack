#!/usr/bin/env python3
"""install links every chat onto one checkout, so only the shared one may run it.

A git worktree that ran install relinked every chat onto an unmerged branch
(VSTA-47). The guard compares the script's own resolved directory with
$HOME/.local/share/vstack and refuses anywhere else.

VSTA-135: VSTACK_INSTALL_ANYWHERE=1 must use a throwaway HOME so a worker test
install never rewires every chat's skills and bin links.
"""
import os
import pwd
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class InstallGuard(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        (self.home / 'bin').mkdir()
        systemctl = self.home / 'bin/systemctl'
        systemctl.write_text('#!/bin/sh\nprintf \'%s\\n\' "$*" >> "$HOME/systemctl.log"\nexit 0\n')
        systemctl.chmod(0o755)

    def run_install(self, script, **extra):
        env = {k: v for k, v in os.environ.items()
               if k not in ('VSTACK_DIR', 'VSTACK_INSTALL_ANYWHERE')}
        env['HOME'] = str(self.home)
        env['XDG_CONFIG_HOME'] = str(self.home / '.config')
        env['PATH'] = str(self.home / 'bin') + os.pathsep + env.get('PATH', '')
        env.update(extra)
        return subprocess.run(['bash', str(script)], env=env, text=True, capture_output=True)

    def shared_checkout(self):
        """A fake shared checkout with install, unit writers and one skill."""
        share = self.home / '.local' / 'share' / 'vstack'
        skill = share / 'skills' / 'valentin-mode'
        skill.mkdir(parents=True)
        (skill / 'SKILL.md').write_text('name: valentin-mode\n')
        shutil.copy2(ROOT / 'install', share / 'install')
        (share / 'scripts').mkdir()
        for name in ('register-user-hook.py', 'host-tidy', 'host_units.py'):
            shutil.copy2(ROOT / 'scripts' / name, share / 'scripts')
        return share

    def test_refuses_a_checkout_that_is_not_the_shared_one(self):
        result = self.run_install(ROOT / 'install')
        self.assertEqual(result.returncode, 2, result.stderr)
        lines = result.stderr.strip().splitlines()
        self.assertEqual(len(lines), 1, result.stderr)
        self.assertIn('~/.local/share/vstack', lines[0])
        self.assertIn('throwaway HOME', lines[0])
        self.assertFalse((self.home / '.claude').exists())
        self.assertFalse((self.home / '.local' / 'share' / 'vstack').exists())

    def test_links_from_the_shared_checkout(self):
        share = self.shared_checkout()
        result = self.run_install(share / 'install')
        self.assertEqual(result.returncode, 0, result.stderr)
        link = self.home / '.claude' / 'skills' / 'valentin-mode'
        self.assertTrue(link.is_symlink(), result.stdout)
        self.assertEqual(link.resolve(), (share / 'skills' / 'valentin-mode').resolve())

    def test_escape_links_from_any_checkout(self):
        result = self.run_install(ROOT / 'install', VSTACK_INSTALL_ANYWHERE='1')
        self.assertEqual(result.returncode, 0, result.stderr)
        link = self.home / '.claude' / 'skills' / 'valentin-mode'
        self.assertEqual(link.resolve(), self.home / '.local/state/vstack/skills/valentin-mode')
        self.assertTrue((link / 'no-bare-ids.py').samefile(ROOT / 'skills/valentin-mode/no-bare-ids.py'))

    def seed_legacy_daemon(self):
        units = self.home / '.config/systemd/user'
        wants = units / 'timers.target.wants'
        wants.mkdir(parents=True)
        for suffix in ('timer', 'service'):
            (units / f'board-reconcile.{suffix}').write_text('legacy unit\n')
        (wants / 'board-reconcile.timer').symlink_to('../board-reconcile.timer')
        command = self.home / '.local/bin/board-reconcile'
        command.parent.mkdir(parents=True)
        command.symlink_to('/retired/board-reconcile')

    def assert_legacy_removed(self):
        for name in ('.local/bin/board-reconcile',
                     '.config/systemd/user/board-reconcile.timer',
                     '.config/systemd/user/board-reconcile.service',
                     '.config/systemd/user/timers.target.wants/board-reconcile.timer'):
            path = self.home / name
            self.assertFalse(path.exists() or path.is_symlink(), name)

    def test_shared_install_stops_and_disables_both_legacy_units(self):
        share = self.shared_checkout()
        self.seed_legacy_daemon()
        result = self.run_install(share / 'install')
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = (self.home / 'systemctl.log').read_text().splitlines()
        for unit in ('board-reconcile.timer', 'board-reconcile.service'):
            self.assertIn(f'--user stop {unit}', calls)
            self.assertIn(f'--user disable {unit}', calls)
            self.assertNotIn(f'--user enable --now {unit}', calls)
        self.assertIn('--user daemon-reload', calls)
        self.assert_legacy_removed()

    def test_scratch_install_retires_files_without_calling_systemd(self):
        self.seed_legacy_daemon()
        result = self.run_install(ROOT / 'install', VSTACK_INSTALL_ANYWHERE='1')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.home / 'systemctl.log').exists())
        self.assert_legacy_removed()

    def test_install_without_a_user_systemd_session_still_retires_files(self):
        share = self.shared_checkout()
        (self.home / 'bin/systemctl').write_text('#!/bin/sh\nexit 1\n')
        self.seed_legacy_daemon()
        result = self.run_install(share / 'install')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_legacy_removed()

    def test_agent_events_service_is_repaired_and_active_service_restarted(self):
        share = self.shared_checkout()
        units = self.home / '.config/systemd/user'
        dropin = units / 'agent-events.service.d/port.conf'
        dropin.parent.mkdir(parents=True)
        dropin.write_text('[Service]\nEnvironment=AGENT_EVENTS_PORT=8795\n')
        (units / 'agent-events.service').write_text('ExecStart=/retired/agent-events serve\n')
        result = self.run_install(share / 'install')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f'ExecStart="{self.home}/.local/bin/agent-events" serve',
                      (units / 'agent-events.service').read_text())
        self.assertEqual(dropin.read_text(), '[Service]\nEnvironment=AGENT_EVENTS_PORT=8795\n')
        calls = (self.home / 'systemctl.log').read_text().splitlines()
        self.assertIn('--user daemon-reload', calls)
        self.assertIn('--user restart agent-events.service', calls)

    def test_agent_events_service_is_enabled_when_inactive(self):
        share = self.shared_checkout()
        (self.home / 'bin/systemctl').write_text(
            '#!/bin/sh\nprintf \'%s\\n\' "$*" >> "$HOME/systemctl.log"\n'
            'if [ "$2" = is-active ]; then exit 3; fi\nexit 0\n')
        result = self.run_install(share / 'install')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('--user enable --now agent-events.service',
                      (self.home / 'systemctl.log').read_text().splitlines())

    def test_escape_refuses_the_real_home(self):
        """A worker ran install with VSTACK_INSTALL_ANYWHERE=1 and rewired every chat."""
        real_home = Path(pwd.getpwuid(os.getuid()).pw_dir)
        # The canonical share still points at the main checkout, not this worktree.
        share = self.home / '.local' / 'share' / 'vstack'
        share.mkdir(parents=True)
        env = {k: v for k, v in os.environ.items()
               if k not in ('VSTACK_DIR', 'VSTACK_INSTALL_ANYWHERE', 'HOME')}
        env['HOME'] = str(real_home)
        env['VSTACK_DIR'] = str(share)
        env['VSTACK_INSTALL_ANYWHERE'] = '1'
        result = subprocess.run(
            ['bash', str(ROOT / 'install')], env=env, text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn('throwaway HOME', result.stderr)


if __name__ == '__main__':
    unittest.main()
