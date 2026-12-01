import contextlib
import importlib.machinery
import importlib.util
import io
import os
from pathlib import Path
import re
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader('prune_zombies_test', str(ROOT / 'scripts/prune-zombies'))
spec = importlib.util.spec_from_loader(loader.name, loader)
prune = importlib.util.module_from_spec(spec)
loader.exec_module(prune)

RETIRED = {'board-drain', 'pr-housekeeping', 'pstack-diff', 'ticket', 'hypertask-checkup',
           'vps-tidy', 'fleet-report', 'test-timeout', 'deep-work', 'deeper'}
# Folders that hold live scripts but no SKILL.md, with the scripts they must keep.
SCRIPT_ONLY = {'hypertask-work': {'lease', 'reconcile'}, 'vstack-feedback': {'vstack-feedback'}}


def install_retired_names():
    text = (ROOT / 'install').read_text()
    match = re.search(r'^for name in ((?:ticket|hypertask-checkup)[^;]*); do$', text, re.M)
    if match is None:
        raise AssertionError('install no longer lists retired skills in one for loop')
    return set(match.group(1).split())


class RepoSkillFoldersTest(unittest.TestCase):
    def test_every_skill_folder_has_a_skill_or_live_scripts(self):
        for folder in sorted(p for p in (ROOT / 'skills').iterdir() if p.is_dir()):
            with self.subTest(folder=folder.name):
                if (folder / 'SKILL.md').is_file():
                    continue
                self.assertIn(folder.name, SCRIPT_ONLY, f'{folder} has no SKILL.md; delete it or add one')
                for script in SCRIPT_ONLY[folder.name]:
                    path = folder / script
                    self.assertTrue(path.is_file() and os.access(path, os.X_OK), f'{path} is not a live script')

    def test_install_still_links_script_only_folders(self):
        text = (ROOT / 'install').read_text()
        self.assertIn('"$name" != hypertask-work', text)
        self.assertIn('"$ROOT/skills/vstack-feedback/vstack-feedback"', text)

    def test_no_retired_skill_folder_exists(self):
        for name in sorted(RETIRED):
            with self.subTest(name=name):
                self.assertFalse((ROOT / 'skills' / name).exists(), f'skills/{name} is retired')

    def test_retired_list_matches_install(self):
        self.assertEqual(install_retired_names(), RETIRED)

    def test_install_runs_the_prune_helper(self):
        self.assertIn('"$ROOT/scripts/prune-zombies" "$ROOT"', (ROOT / 'install').read_text())


class PruneZombiesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        quiet = contextlib.redirect_stderr(io.StringIO())
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)

    def touch(self, relative, text='x'):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def test_removes_bytecode_only_folders_and_keeps_real_ones(self):
        self.touch('skills/board-drain/__pycache__/drain.cpython-312.pyc')
        (self.root / 'skills/board-drain/empty/deeper').mkdir(parents=True)
        self.touch('tools/gh-wrapper/__pycache__/gh.cpython-312.pyc')
        keep = self.touch('skills/keep/notes.txt')
        self.touch('skills/keep/__pycache__/old.cpython-312.pyc')
        nested = self.touch('skills/nested/sub/real.md')
        (self.root / 'skills/linked').mkdir()
        (self.root / 'skills/linked/target').symlink_to(keep)
        tool = self.touch('tools/ci-key-set', '#!/bin/sh\n')

        prune.main([str(self.root)])

        self.assertFalse((self.root / 'skills/board-drain').exists())
        self.assertFalse((self.root / 'tools/gh-wrapper').exists())
        self.assertTrue(keep.is_file())
        self.assertTrue(nested.is_file())
        self.assertTrue((self.root / 'skills/linked/target').is_symlink())
        self.assertTrue(tool.is_file())

    def test_removes_bytecode_without_source_and_keeps_bytecode_with_source(self):
        self.touch('hooks/live.py')
        self.touch('scripts/tool')
        gone = self.touch('hooks/__pycache__/board-drain-guard.cpython-312.pyc')
        gone_script = self.touch('scripts/__pycache__/wording-only.cpython-311.pyc')
        live = self.touch('hooks/__pycache__/live.cpython-312.pyc')
        optimized = self.touch('hooks/__pycache__/live.cpython-312.opt-1.pyc')
        extensionless = self.touch('scripts/__pycache__/tool.cpython-312.pyc')

        prune.main([str(self.root)])

        self.assertFalse(gone.exists())
        self.assertFalse(gone_script.exists())
        self.assertTrue(live.exists())
        self.assertTrue(optimized.exists())
        self.assertTrue(extensionless.exists())

    def test_removes_empty_cache_folder(self):
        self.touch('hooks/__pycache__/heavy-local-guard.cpython-312.pyc')
        prune.main([str(self.root)])
        self.assertFalse((self.root / 'hooks/__pycache__').exists())

    def test_second_run_changes_nothing(self):
        self.touch('skills/pstack-diff/__pycache__/diff.cpython-312.pyc')
        keep = self.touch('skills/keep/SKILL.md')
        prune.main([str(self.root)])
        prune.main([str(self.root)])
        self.assertTrue(keep.is_file())
        self.assertEqual(sorted(p.name for p in (self.root / 'skills').iterdir()), ['keep'])


if __name__ == '__main__':
    unittest.main()
