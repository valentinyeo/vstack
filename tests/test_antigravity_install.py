"""install links valentin-mode for Antigravity and merges global hooks."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class AntigravityInstallTest(unittest.TestCase):
    def test_install_links_gemini_skill_paths_and_merges_hooks(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            share = home / '.local' / 'share' / 'vstack'
            os.makedirs(home / '.claude' / 'hooks', exist_ok=True)
            env = {
                **os.environ,
                'HOME': str(home),
                'VSTACK_INSTALL_ANYWHERE': '1',
                'VSTACK_DIR': str(share),
            }
            subprocess.run([str(ROOT / 'install')], check=True, env=env, cwd=ROOT)
            for tail in (
                '.gemini/antigravity-cli/skills/valentin-mode',
                '.gemini/config/skills/valentin-mode',
                '.agents/skills/valentin-mode',
            ):
                link = home / tail
                self.assertTrue(link.is_symlink(), tail)
                installed = (link / 'SKILL.md').read_text()
                source = (ROOT / 'skills/valentin-mode/SKILL.md').read_text()
                self.assertEqual(installed.split('\n---', 1)[1], source.split('\n---', 1)[1])
                self.assertIn('hooks/run-hook', installed)
                self.assertIn("command: '\"$HOME/", installed)
                try:
                    import yaml
                except ImportError:
                    pass
                else:
                    front = yaml.safe_load(installed.split('---', 2)[1])
                    command = front['hooks']['Stop'][0]['hooks'][0]['command']
                    self.assertEqual(command, '"$HOME/.local/share/vstack/hooks/run-hook" '
                                             '"$CLAUDE_PLUGIN_ROOT/no-bare-ids.py"')
                self.assertTrue((link / 'no-bare-ids.py').samefile(ROOT / 'skills/valentin-mode/no-bare-ids.py'))
            hooks = json.loads((home / '.gemini/config/hooks.json').read_text())
            block = hooks.get('vstack-valentin-mode', {})
            self.assertEqual(set(block), {'PreInvocation', 'PreToolUse', 'Stop'})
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
            self.assertIn('Stop', block)
            joined = json.dumps(block)
            self.assertIn('no-bare-ids.py', joined)
            self.assertIn('harness-start.py', joined)

    def test_context_self_test_passes(self):
        result = subprocess.run(
            ['python3', str(ROOT / 'skills/valentin-mode/no-bare-ids.py'), '--self-test'],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn('self-test ok', result.stdout)

    def test_merge_script_self_test(self):
        result = subprocess.run(
            ['python3', str(ROOT / 'scripts/merge-antigravity-hooks.py'), '--self-test'],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()