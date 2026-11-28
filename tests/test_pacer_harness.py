"""Install keeps one Codex guard and no Antigravity PreToolUse hooks."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class PacerHarness(unittest.TestCase):
    def test_install_replaces_old_entries_and_preserves_unrelated_hooks(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            target = home / '.codex/hooks.json'
            target.parent.mkdir(parents=True)
            foreign = {'type': 'command', 'command': 'echo keep'}
            old = lambda name: {'type': 'command', 'command': f'python3 ~/.claude/hooks/{name}.py'}
            target.write_text(json.dumps({'keep': True, 'hooks': {
                'SessionStart': [{'hooks': [old('harness-start'), foreign]}],
                'PreToolUse': [{'hooks': [old('pacer-guard')]}]}}))
            target.chmod(0o600)
            agy = home / '.gemini/config/hooks.json'
            agy.parent.mkdir(parents=True)
            agy.write_text(json.dumps({'other': {'Stop': []}, 'vstack-valentin-mode': {
                'PreToolUse': [{'command': 'old context.py'}]}}))
            env = {**os.environ, 'HOME': raw, 'VSTACK_INSTALL_ANYWHERE': '1',
                   'VSTACK_DIR': str(home / '.local/share/vstack')}
            for _ in range(2):
                result = subprocess.run([str(ROOT / 'install')], env=env, text=True,
                                        capture_output=True, timeout=60)
                self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(target.read_text())
            self.assertTrue(data['keep'])
            self.assertEqual(data['hooks']['SessionStart'], [{'hooks': [foreign]}])
            self.assertEqual(data['hooks']['PreToolUse'],
                             json.loads((ROOT / 'config/codex-hooks.json').read_text())['hooks']['PreToolUse'])
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)
            data = json.loads(agy.read_text())
            self.assertEqual(data['other'], {'Stop': []})
            self.assertEqual(set(data['vstack-valentin-mode']), {'PreInvocation', 'Stop'})


if __name__ == '__main__':
    unittest.main()
