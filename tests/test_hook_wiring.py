"""A deleted live hook must fail the shipped-reference check."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class HookWiring(unittest.TestCase):
    def test_deleting_a_registered_hook_fails(self):
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            for directory in ('.claude', 'hooks', 'config', 'scripts', 'skills'):
                shutil.copytree(ROOT / directory, repo / directory, symlinks=True,
                                ignore=shutil.ignore_patterns('__pycache__'))
            shutil.copy2(ROOT / 'install', repo / 'install')
            command = ['python3', str(ROOT / 'scripts/check-hook-paths'), '--repo', str(repo)]
            before = subprocess.run(command, capture_output=True, text=True, timeout=30)
            self.assertEqual(before.returncode, 0, before.stderr)
            (repo / 'hooks/pacer-guard.py').unlink()
            after = subprocess.run(command, capture_output=True, text=True, timeout=30)
            self.assertEqual(after.returncode, 1, after.stdout + after.stderr)
            self.assertIn('hooks/pacer-guard.py', after.stderr)
            self.assertIn('config/codex-hooks.json', after.stderr)
            self.assertIn('reinstall vstack', after.stderr)


if __name__ == '__main__':
    unittest.main()
