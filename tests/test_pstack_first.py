"""Each owner checks its own board; central board daemons must not return (VSTA-380)."""
import os
from pathlib import Path
import re
import shutil
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
REGISTRY_MARKERS = ('watches.json', '--watch', 'watch_wakes', 'edit_watches')
SKILL_MARKERS = ('poteto-mode', 'autonomous-run.md', 'agent-loop')
RETIRED = ('scripts/board-reconcile', 'skills/hypertask-work/reconcile')
RETIRED_UNITS = ('board-reconcile.timer', 'board-reconcile.service')


def read(path):
    try:
        return path.read_text()
    except (OSError, UnicodeError):
        return ''


def check_repo(root):
    """Report a central daemon, registry or installer that revives one."""
    root = Path(root)
    violations = []
    for relative in RETIRED:
        path = root / relative
        if path.exists() or path.is_symlink():
            violations.append(f'{relative} is retired; use per-owner board-check + agent-loop')
    for name in RETIRED_UNITS:
        for path in root.rglob(name):
            violations.append(f'{path.relative_to(root)} is a retired central board unit')
    sources = [root / 'install', *(root / 'scripts').glob('*')]
    for path in sources:
        if not path.is_file():
            continue
        relative = path.relative_to(root)
        text = read(path)
        for marker in REGISTRY_MARKERS:
            if marker in text:
                violations.append(f'{relative} contains a centralized watch registry ({marker!r}); '
                                  'each session arms its own loop with scripts/agent-loop instead')
    install = read(root / 'install')
    # Cleanup references are required, but linking, running or enabling it is not.
    for pattern in (r'link_one\s+[\"\']?board-reconcile',
                    r'(?:\$ROOT/)?(?:scripts/board-reconcile|hypertask-work/reconcile)',
                    r'\benable(?:\s+--[\w-]+)*\s+[\"\']?board-reconcile',
                    r'\bstart\s+[\"\']?board-reconcile'):
        if re.search(pattern, install):
            violations.append('install revives a central board daemon; only retirement is allowed')
    skill = read(root / 'skills/valentin-mode/SKILL.md')
    for marker in SKILL_MARKERS:
        if marker not in skill:
            violations.append(f'skills/valentin-mode/SKILL.md no longer names {marker!r}; '
                              'delegate autonomous loops to pstack poteto-mode/playbooks/autonomous-run.md '
                              'and arm Antigravity wakes with ~/.local/bin/agent-loop')
    loop = root / 'scripts/agent-loop'
    if not (loop.is_file() and os.access(loop, os.X_OK)):
        violations.append('scripts/agent-loop is missing or not executable; it is the self-wake primitive')
    return violations


class PstackFirst(unittest.TestCase):
    def scratch_repo(self, temporary):
        repo = Path(temporary)
        (repo / 'scripts').mkdir()
        (repo / 'skills/valentin-mode').mkdir(parents=True)
        shutil.copy(ROOT / 'skills/valentin-mode/SKILL.md', repo / 'skills/valentin-mode/SKILL.md')
        shutil.copy(ROOT / 'install', repo / 'install')
        loop = repo / 'scripts/agent-loop'
        loop.write_text('#!/bin/sh\n')
        loop.chmod(0o755)
        self.assertEqual(check_repo(repo), [])
        return repo

    def test_real_repo_is_pstack_first(self):
        self.assertEqual(check_repo(ROOT), [])

    def test_retired_daemons_and_units_are_caught(self):
        for relative in (*RETIRED, *RETIRED_UNITS):
            with self.subTest(path=relative), tempfile.TemporaryDirectory() as temporary:
                repo = self.scratch_repo(temporary)
                path = repo / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('# central board daemon\n')
                self.assertTrue(any(relative in line for line in check_repo(repo)))

    def test_install_cannot_link_run_or_enable_a_central_daemon(self):
        for line in ('link_one board-reconcile "$ROOT/scripts/board-reconcile" "$HOME/.local/bin"',
                     'python3 "$ROOT/skills/hypertask-work/reconcile" --apply',
                     'systemctl --user enable --now board-reconcile.timer',
                     'systemctl --user start board-reconcile.service'):
            with self.subTest(line=line), tempfile.TemporaryDirectory() as temporary:
                repo = self.scratch_repo(temporary)
                with (repo / 'install').open('a') as out:
                    out.write('\n' + line + '\n')
                self.assertTrue(any('install revives' in item for item in check_repo(repo)))

    def test_vsta_371_watch_registry_is_caught_even_under_a_new_name(self):
        with tempfile.TemporaryDirectory() as temporary:
            repo = self.scratch_repo(temporary)
            (repo / 'scripts/board-watch').write_text(
                "def edit_watches(args, state_dir):\n"
                "    path = state_dir / 'watches.json'\n"
                "parser.add_argument('--watch', action='store_true')\n")
            violations = check_repo(repo)
            self.assertTrue(any("'watches.json'" in v for v in violations))
            self.assertTrue(any("'--watch'" in v for v in violations))

    def test_skill_drift_and_missing_primitive_are_caught(self):
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            (repo / 'skills/valentin-mode').mkdir(parents=True)
            (repo / 'skills/valentin-mode/SKILL.md').write_text('Board loop: register in the host watchdog.\n')
            violations = check_repo(repo)
            self.assertEqual(len(violations), len(SKILL_MARKERS) + 1)
            self.assertIn('scripts/agent-loop is missing', violations[-1])


if __name__ == '__main__':
    unittest.main()
