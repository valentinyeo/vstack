"""Where to build is settled: free, on GitHub-hosted CI runners or Cloudflare, never on a VPS.

Valentin, 2026-12-09 (VSTA-412): chats kept asking him where to build, or pitching Contabo or Hetzner
builds, self-hosted runners, and Vercel builds. A rule in markdown did not stop it, so the two hooks
block it: pacer-guard refuses the commands an owner chat or a worker would run, and no-bare-ids refuses
the reply that asks the question or pitches the plan. Refusals and the free path still pass.
"""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACER = ROOT / 'hooks/pacer-guard.py'
BARE = ROOT / 'hooks/no-bare-ids.py'
VERCEL = 'Cost guard: Vercel builds and deploys are banned to save cost.'
RUNNER = 'Shared server guard: self-hosted runners on Contabo-UK or Hetzner are forbidden.'
SKILL = 'never ask Valentin where to build'

BLOCKED_COMMANDS = (
    'vercel', 'vercel build', 'vercel deploy', 'vercel --prod', 'npx vercel --prod',
    'npx vercel deploy', 'pnpm dlx vercel build', 'pnpm exec vercel --prod',
    'bunx vercel deploy', "bash -lc 'vercel build'",
    './actions-runner/config.sh --url https://github.com/o/r', './svc.sh install',
    './runsvc.sh', 'systemctl --user start actions-runner',
)
ALLOWED_COMMANDS = (
    'wrangler deploy', 'npx wrangler deploy', 'cf deploy', 'cloudflare deploy',
    'vercel --help', 'vercel --version',
    'vercel whoami', 'vercel env ls', 'vercel projects ls', 'vercel remove my-app',
    'rm -rf actions-runner', 'systemctl --user stop actions-runner',
    'systemctl --user disable actions-runner', 'echo vercel deploy', 'pnpm install vercel',
)
BLOCKED_REPLIES = (
    'Where should we build the binary?',
    'Should we build on Contabo or Hetzner?',
    'Can we run a self-hosted runner on Contabo?',
    "Let's compile on Hetzner for now.",
    'We can use Vercel builds for the web app.',
    'Should we deploy to Vercel?',
)
ALLOWED_REPLIES = (
    'Removed all builds from Contabo and moved off Vercel to free GitHub public repos and Cloudflare.',
    'Never build on Contabo or Hetzner, and never deploy on Vercel.',
    'Building on GitHub-hosted runners and deploying to Cloudflare Workers.',
    '> Where should we build?',
    'The `vercel deploy` command is blocked now.',
)


class BuildLocationGuard(unittest.TestCase):
    def run_pacer(self, command, harness='claude', env=None):
        return subprocess.run([sys.executable, str(PACER), '--harness', harness],
                              input=json.dumps({'tool_name': 'Bash',
                                                'tool_input': {'command': command}}),
                              capture_output=True, text=True, timeout=20,
                              env=env if env is not None else self.owner_env())

    def owner_env(self):
        return {key: value for key, value in os.environ.items() if key != 'PLAN_PICK_WORKER'}

    def worker_env(self):
        return {**self.owner_env(), 'PLAN_PICK_WORKER': '1'}

    def agy(self, command, env=None):
        result = self.run_pacer(command, 'agy', env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_owner_chat_blocks_vercel_and_self_hosted_runners(self):
        for command in BLOCKED_COMMANDS:
            with self.subTest(command=command):
                result = self.run_pacer(command)
                self.assertEqual(result.returncode, 2, command)
                self.assertIn(VERCEL if 'vercel' in command else RUNNER, result.stderr)
                self.assertEqual(self.agy(command)['decision'], 'deny')

    def test_codex_and_antigravity_shapes_both_block(self):
        result = subprocess.run(
            [sys.executable, str(PACER)],
            input=json.dumps({'toolName': 'run_command',
                              'toolCall': {'name': 'run_command', 'args': {'CommandLine': 'vercel --prod'}}}),
            capture_output=True, text=True, timeout=20, env=self.owner_env())
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn(VERCEL, result.stderr)
        response = self.agy('vercel --prod')
        self.assertEqual(response['decision'], 'deny')
        self.assertIn(VERCEL, response['reason'])

    def test_workers_get_no_exemption(self):
        for command in BLOCKED_COMMANDS:
            with self.subTest(command=command):
                result = self.run_pacer(command, env=self.worker_env())
                self.assertEqual(result.returncode, 2, command)
                self.assertEqual(self.agy(command, self.worker_env())['decision'], 'deny')

    def test_free_build_places_and_read_only_vercel_commands_pass(self):
        for command in ALLOWED_COMMANDS:
            with self.subTest(command=command):
                result = self.run_pacer(command)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.agy(command)['decision'], 'allow')

    def test_reply_asks_are_blocked(self):
        for reply in BLOCKED_REPLIES:
            with self.subTest(reply=reply):
                result = subprocess.run(
                    [sys.executable, str(BARE)],
                    input=json.dumps({'last_assistant_message': reply}),
                    capture_output=True, text=True, timeout=20)
                self.assertEqual(result.returncode, 0, result.stderr)
                response = json.loads(result.stdout)
                self.assertEqual(response['decision'], 'block', reply)
                self.assertIn(SKILL, response['reason'])

    def test_free_path_and_refusals_pass(self):
        for reply in ALLOWED_REPLIES:
            with self.subTest(reply=reply):
                result = subprocess.run(
                    [sys.executable, str(BARE)],
                    input=json.dumps({'last_assistant_message': reply}),
                    capture_output=True, text=True, timeout=20)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), '', reply)

    def test_skill_and_rules_name_the_free_build_places(self):
        skill = (ROOT / 'skills/valentin-mode/SKILL.md').read_text()
        self.assertIn('local testing and builds are not allowed on this shared VPS', skill)
        self.assertIn('Cloudflare', skill)
        self.assertIn('no Vercel builds', skill)
        rules = (ROOT / 'CLAUDE.md').read_text()
        self.assertIn('tests/test_build_location_guard.py', rules)


if __name__ == '__main__':
    unittest.main()
