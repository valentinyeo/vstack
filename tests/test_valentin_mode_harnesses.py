"""Installed valentin-mode frontmatter and hook contracts for all three harnesses."""
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('skill_validate', ROOT / 'scripts/skill-validate.py')
VALIDATOR = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(VALIDATOR)


class ValentinModeHarnesses(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.home = Path(temp.name)
        cls.env = {
            **os.environ,
            'HOME': str(cls.home),
            'VSTACK_INSTALL_ANYWHERE': '1',
            'VSTACK_DIR': str(cls.home / '.local/share/vstack'),
            'CLAUDE_PLUGIN_ROOT': str(cls.home / '.claude/skills/valentin-mode'),
        }
        result = subprocess.run([str(ROOT / 'install')], env=cls.env, cwd=ROOT,
                                capture_output=True, text=True, timeout=60)
        if result.returncode:
            raise AssertionError(result.stdout + result.stderr)

    def run_command(self, command, payload, code=0):
        result = subprocess.run(['sh', '-c', command], env=self.env, cwd=self.home,
                                input=json.dumps(payload), capture_output=True,
                                text=True, timeout=15)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result

    def stop_command(self, skill):
        text = (skill / 'SKILL.md').read_text()
        frontmatter = text.split('---', 2)[1]
        commands = [line.split('command:', 1)[1].strip()
                    for line in frontmatter.splitlines()
                    if line.strip().startswith('command:')]
        self.assertEqual(len(commands), 1)
        scalar = commands[0]
        self.assertTrue(scalar.startswith("'") and scalar.endswith("'"), scalar)
        return scalar[1:-1].replace("''", "'")

    def test_installed_frontmatter_for_every_harness(self):
        for tail in (
            '.claude/skills/valentin-mode',
            '.codex/skills/valentin-mode',
            '.gemini/config/skills/valentin-mode',
            '.gemini/antigravity-cli/skills/valentin-mode',
        ):
            with self.subTest(skill=tail):
                skill = self.home / tail
                text = (skill / 'SKILL.md').read_text()
                meta, body, _ = VALIDATOR.parse_frontmatter(text)
                self.assertEqual(meta['name'], 'valentin-mode')
                self.assertTrue(meta['description'].strip())
                self.assertIn('Reply in /pospeak style by default', body)
                self.assertIn('local testing and builds are not allowed on this shared VPS', body)
                for rule in (
                    '.ship-lane',
                    'ship-ready-check --quiet-ok',
                    '/ship-ready',
                    'one small single-ticket slice (`<=10m` edit scope), never mega-batches',
                    '`~/.local/bin/vps-state --can-launch worker` for live capacity',
                    'up to about 10 lightweight parallel workers',
                    'no fleet roster cap',
                    'Claude (`plan-pick --rung hard --not-vendor openai`)',
                    'Codex (`plan-pick --rung hard`)',
                    'On Antigravity chats',
                    'detached via `systemd-run --user --no-block` plus a wake-up ping back to the chat',
                    '`orchestrator_lane`, default `antigravity`',
                    'run code workers on other providers via `plan-pick`',
                    'Never leave built-in background tasks or timers open across turns',
                    'Only the owner chat has a Hypertask board identity',
                    'subworkers have no board identity',
                    'poteto-mode/playbooks/autonomous-run.md',
                    '~/.local/bin/agent-loop',
                    'never a centralized host daemon',
                ):
                    self.assertIn(rule, body)
                frontmatter = text.split('---', 2)[1]
                for line in frontmatter.splitlines():
                    quoted = re.match(r'^\s*(?:-\s+)?[\w-]+:\s*("(?:[^"\\]|\\.)*")(.*)$', line)
                    if quoted:
                        trailing = quoted[2].strip()
                        self.assertTrue(not trailing or trailing.startswith('#'), line)
                command = self.stop_command(skill)
                self.assertIn('hooks/run-hook', command)
                self.assertIn('no-bare-ids.py', command)
                try:
                    import yaml
                except ImportError:
                    pass
                else:
                    data = yaml.safe_load(frontmatter)
                    self.assertEqual(data['name'], 'valentin-mode')
                    self.assertTrue(data['description'].strip())
                    self.assertEqual(data['hooks']['Stop'][0]['hooks'][0]['command'], command)

    def test_responsive_mode_is_lean_and_hook_free(self):
        skill = ROOT / 'skills/responsive-mode/SKILL.md'
        self.assertTrue(skill.is_file())
        text = skill.read_text()
        meta, body, _ = VALIDATOR.parse_frontmatter(text)
        self.assertEqual(meta['name'], 'responsive-mode')
        self.assertTrue(meta['description'].strip())
        self.assertEqual(meta['disable-model-invocation'], 'true')
        self.assertNotIn('hooks', meta)
        self.assertNotRegex(text, r'(?m)^\s*hooks:')
        self.assertLess(len(body.splitlines()), 35)

    def test_pstack_seams_are_wired(self):
        """VSTA-381: the three seams stay in place."""
        body = (ROOT / 'skills/valentin-mode/SKILL.md').read_text()
        self.assertIn('quick read-only lookups and reviews use pstack native subagents', body)
        self.assertIn('code-writing workers and long jobs go through `plan-pick`', body)
        playbook = (ROOT / 'playbooks/fast-shipping.md').read_text()
        self.assertRegex(playbook, r'(?m)^extends: shipping$')
        self.assertRegex(playbook, r'(?m)^when: \S')
        ship_ready = (ROOT / 'skills/ship-ready/SKILL.md').read_text()
        self.assertIn('/create-verification-skill', ship_ready)

    def test_claude_stop_and_command_guard(self):
        command = self.stop_command(self.home / '.claude/skills/valentin-mode')
        result = self.run_command(command, {'last_assistant_message': 'See https://example.com'})
        output = json.loads(result.stdout)
        self.assertEqual(output['decision'], 'block')
        self.assertTrue(output['reason'])
        result = self.run_command(
            '"$HOME/.local/share/vstack/hooks/run-hook" "$HOME/.claude/hooks/pacer-guard.py"',
            {'tool_input': {'command': 'pnpm test'}}, code=2)
        self.assertIn('GitHub-hosted runners', result.stderr)

    def test_codex_guard_and_startup(self):
        config = json.loads((self.home / '.codex/hooks.json').read_text())
        groups = config['hooks']['PreToolUse']
        self.assertIsInstance(groups, list)
        self.assertTrue(groups)
        for group in groups:
            self.assertIsInstance(group, dict)
            self.assertIsInstance(group.get('hooks'), list)
            self.assertTrue(group['hooks'])
            for handler in group['hooks']:
                command = handler['command']
                self.assertIn('hooks/run-hook', command)
                self.assertIn('pacer-guard.py" --harness codex', command)
                result = self.run_command(command, {'arguments': json.dumps({'argv': ['pnpm', 'test']})},
                                          code=2)
                self.assertIn('GitHub-hosted runners', result.stderr)
        result = self.run_command(
            '"$HOME/.local/share/vstack/hooks/run-hook" "$HOME/.claude/hooks/harness-start.py" '
            '--harness codex --event start', {'session_id': 'codex-test-1'})
        context = json.loads(result.stdout)['hookSpecificOutput']['additionalContext']
        self.assertIn('valentin-mode/SKILL.md', context)
        # Codex re-checks the version on every prompt, not only at session start.
        prompts = [hook['command'] for group in config['hooks']['UserPromptSubmit']
                   for hook in group['hooks']]
        self.assertTrue(any('harness-start.py" --harness codex --event prompt' in command
                            for command in prompts), prompts)
        prompt = {'session_id': 'codex-test-2'}
        command = config['hooks']['UserPromptSubmit'][0]['hooks'][0]['command']
        first = json.loads(self.run_command(command, prompt).stdout)['hookSpecificOutput']
        self.assertEqual(first['hookEventName'], 'UserPromptSubmit')
        self.assertIn('valentin-mode/SKILL.md', first['additionalContext'])
        self.assertEqual(json.loads(self.run_command(command, prompt).stdout), {})

    def test_claude_prompt_hook_is_wired_beside_unrelated_hooks(self):
        settings = json.loads((self.home / '.claude/settings.json').read_text())
        commands = [hook['command'] for group in settings['hooks']['UserPromptSubmit']
                    for hook in group['hooks']]
        wired = [command for command in commands
                 if 'harness-start.py" --harness claude --event prompt' in command]
        self.assertEqual(len(wired), 1)
        self.assertNotIn('rules-changed-hook', json.dumps(settings))
        first = json.loads(self.run_command(wired[0], {'session_id': 'claude-2'}).stdout)
        output = first['hookSpecificOutput']
        self.assertEqual(output['hookEventName'], 'UserPromptSubmit')
        self.assertIn('~/.claude/skills/valentin-mode/SKILL.md', output['additionalContext'])
        self.assertEqual(json.loads(self.run_command(wired[0], {'session_id': 'claude-2'}).stdout), {})

    def test_antigravity_startup_guard_and_stop(self):
        config = json.loads((self.home / '.gemini/config/hooks.json').read_text())
        block = config['vstack-valentin-mode']
        self.assertEqual(set(block), {'PreInvocation', 'PreToolUse', 'Stop'})
        for event in ('PreInvocation', 'Stop'):
            self.assertIsInstance(block[event], list)
            self.assertTrue(block[event])
            for handler in block[event]:
                self.assertIsInstance(handler, dict)
                self.assertIn('command', handler)
                self.assertNotIn('hooks', handler)
        self.assertIsInstance(block['PreToolUse'], list)
        self.assertTrue(block['PreToolUse'])
        for group in block['PreToolUse']:
            self.assertIsInstance(group, dict)
            self.assertIn('matcher', group)
            self.assertIsInstance(group.get('hooks'), list)
            self.assertTrue(group['hooks'])
            for handler in group['hooks']:
                self.assertIsInstance(handler, dict)
                self.assertIn('command', handler)
                result = self.run_command(handler['command'], {
                    'hookEventName': 'PreToolUse',
                    'toolCall': {'name': 'run_command', 'args': {'CommandLine': 'pnpm test'}},
                })
                output = json.loads(result.stdout)
                self.assertEqual(output['decision'], 'deny')
                self.assertIn('GitHub-hosted runners', output['reason'])
                result = self.run_command(handler['command'], {
                    'hookEventName': 'PreToolUse',
                    'toolCall': {'name': 'run_command', 'args': {'CommandLine': 'git status'}},
                })
                self.assertEqual(json.loads(result.stdout), {'decision': 'allow'})
                result = self.run_command(handler['command'], {'tool_input': 42})
                self.assertEqual(json.loads(result.stdout), {'decision': 'allow'})
        for index, handler in enumerate(block['PreInvocation']):
            result = self.run_command(handler['command'], {
                'conversationId': f'agy-test-{index + 1}', 'hookEventName': 'PreInvocation',
            })
            context = json.loads(result.stdout)['injectSteps'][0]['systemMessage']['systemMessage']
            self.assertIn('valentin-mode/SKILL.md', context)
        transcript = self.home / 'agy-transcript.jsonl'
        transcript.write_text(json.dumps({
            'type': 'PLANNER_RESPONSE', 'source': 'MODEL', 'content': 'See https://example.com',
        }) + '\n')
        for handler in block['Stop']:
            payload = {'hookEventName': 'Stop', 'transcriptPath': str(transcript),
                       'continuationActive': False}
            result = self.run_command(handler['command'], payload)
            output = json.loads(result.stdout)
            self.assertEqual(output['decision'], 'continue')
            self.assertTrue(output['reason'])
            payload['continuationActive'] = True
            result = self.run_command(handler['command'], payload)
            self.assertEqual(json.loads(result.stdout), {})
            result = self.run_command(handler['command'], {
                'hookEventName': 'Stop', 'last_assistant_message': 'The cleanup is ready.',
            })
            self.assertEqual(json.loads(result.stdout), {})


if __name__ == '__main__':
    unittest.main()
