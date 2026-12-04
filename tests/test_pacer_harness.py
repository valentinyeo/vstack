"""Install keeps one Codex guard and wires Antigravity event-specific handlers."""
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
                'PreToolUse': [{'hooks': [old('pacer-guard')]}],
                'Stop': [{'hooks': [old('no-bare-ids'), foreign]}]}}))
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
            # The version check now runs on each prompt, not at session start.
            self.assertEqual(data['hooks']['UserPromptSubmit'], json.loads(
                (ROOT / 'config/codex-hooks.json').read_text())['hooks']['UserPromptSubmit'])
            self.assertEqual(data['hooks']['Stop'], [{'hooks': [foreign]}] + json.loads(
                (ROOT / 'config/codex-hooks.json').read_text())['hooks']['Stop'])
            self.assertIn('no-bare-ids.py" --harness codex',
                          data['hooks']['Stop'][1]['hooks'][0]['command'])
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)
            data = json.loads(agy.read_text())
            self.assertEqual(data['other'], {'Stop': []})
            self.assertEqual(set(data['vstack-valentin-mode']), {'PreInvocation', 'PreToolUse', 'Stop'})
            block = data['vstack-valentin-mode']
            for event in ('PreInvocation', 'Stop'):
                self.assertTrue(block[event])
                for handler in block[event]:
                    self.assertIn('command', handler)
                    self.assertNotIn('hooks', handler)
            self.assertTrue(block['PreToolUse'])
            for group in block['PreToolUse']:
                self.assertEqual(group['matcher'],
                                 'run_command|edit_file|write_file|invoke_subagent|read_file')
                self.assertTrue(group['hooks'])
                for handler in group['hooks']:
                    self.assertIn('command', handler)
            self.assertIn('pacer-guard.py" --harness agy',
                          block['PreToolUse'][0]['hooks'][0]['command'])
            self.assertIn('no-bare-ids.py" --harness agy', block['Stop'][0]['command'])


if __name__ == '__main__':
    unittest.main()
