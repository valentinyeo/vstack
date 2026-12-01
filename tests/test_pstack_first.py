"""pstack owns loops and workflows; vstack ships thin primitives, never a central watch registry.

VSTA-371 put a shared board watch registry into board-reconcile. Valentin corrected it:
each session owns its exit condition and self-wake loop (pstack autonomous-run.md),
armed through scripts/agent-loop. This gate keeps that mistake from coming back.
"""
import os
from pathlib import Path
import shutil
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
REGISTRY_MARKERS = ('watches.json', '--watch', 'watch_wakes', 'edit_watches')
SKILL_MARKERS = ('poteto-mode', 'autonomous-run.md', 'agent-loop')


def read(path):
    try:
        return path.read_text()
    except (OSError, UnicodeError):
        return ''


def check_repo(root):
    """Violations of the pstack-first loop rule, each naming the file and the fix."""
    root = Path(root)
    violations = []
    for relative in ('scripts/board-reconcile', 'install'):
        text = read(root / relative)
        for marker in REGISTRY_MARKERS:
            if marker in text:
                violations.append(f'{relative} contains a centralized watch registry ({marker!r}); '
                                  'each session arms its own loop with scripts/agent-loop instead')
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
    def test_real_repo_is_pstack_first(self):
        self.assertEqual(check_repo(ROOT), [])

    def test_vsta_371_watch_registry_is_caught(self):
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            (repo / 'scripts').mkdir()
            (repo / 'skills/valentin-mode').mkdir(parents=True)
            shutil.copy(ROOT / 'skills/valentin-mode/SKILL.md', repo / 'skills/valentin-mode/SKILL.md')
            shutil.copy(ROOT / 'install', repo / 'install')
            loop = repo / 'scripts/agent-loop'
            loop.write_text('#!/bin/sh\n')
            loop.chmod(0o755)
            board = repo / 'scripts/board-reconcile'
            board.write_text(read(ROOT / 'scripts/board-reconcile'))
            self.assertEqual(check_repo(repo), [])
            # The shape VSTA-371 shipped: a shared watches.json written by --watch.
            board.write_text(board.read_text() + (
                "\n\ndef edit_watches(args, state_dir):\n"
                "    path = state_dir / 'watches.json'\n\n\n"
                "parser.add_argument('--watch', action='store_true')\n"))
            violations = check_repo(repo)
            self.assertTrue(violations)
            self.assertTrue(all(v.startswith('scripts/board-reconcile') for v in violations), violations)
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
