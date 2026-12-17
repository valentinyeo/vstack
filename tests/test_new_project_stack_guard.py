"""New projects default to Rust or Rat Stack, settled by hook, not by markdown.

Valentin, 2026-12-09: "make also sure agents know its either rust or ratstack.sh for new projects."
A rule in markdown did not stop chats from scaffolding Next.js apps, so pacer-guard refuses the
scaffold command a chat or a worker would run, and no-bare-ids refuses the reply that pitches
another stack for a new project. Small Python and Zig tools still pass, and so does work on an
existing repo or a sentence that says why Rust and Rat Stack do not fit.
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
STACK = 'Stack guard: new projects must use Rust or Rat Stack'
SKILL = 'default every new project to Rust or Rat Stack'

BLOCKED_COMMANDS = (
    'npx create-next-app my-app', 'npm create vite@latest my-app', 'pnpm create astro',
    'bun create svelte app', 'npx create-t3-app', 'npx sv create', 'npx nuxi init',
    'nest new api', 'rails new blog', 'django-admin startproject site', 'laravel new shop',
    'mix phx.new chat', 'flutter create app', 'dotnet new webapi', 'go mod init example.com/foo',
    "bash -lc 'npx create-next-app foo'",
)
ALLOWED_COMMANDS = (
    'cargo init', 'cargo new foo', 'gh repo clone joelhooks/rat-stack /tmp/app',
    'gh repo create o/r --template joelhooks/rat-stack', 'zig init', 'python3 script.py',
    'pnpm install', 'pnpm add next', 'wrangler deploy', 'cf deploy',
    'cf migrate --dry-run', 'echo npx create-next-app',
    'git commit -m "block create-next-app"',
)
BLOCKED_REPLIES = (
    "Let's scaffold a new Next.js app.",
    'We should start a new project in Go.',
    "Let's build a new FastAPI service.",
    "For the new web app, let's use Astro.",
    "Let's create a new Electron app.",
)
ALLOWED_REPLIES = (
    "Let's start the new web app on ratstack.sh.",
    'Building the new CLI in Rust.',
    'Wrote a small Python script to parse the logs.',
    'Building a small Windows tool in Zig.',
    'Fixed the Next.js sidebar in Hypertask.',
    'Updated the Vite config in the app.',
    'Never start a new app in Next.js; use Rat Stack.',
    '> Should we build a new Next.js app?',
    'Run this:\n\n```\nnpx create-next-app foo\n```\n\nThen check it.',
    'Rust and Rat Stack do not fit this iOS share extension, so Swift is the right pick.',
)


class NewProjectStackGuard(unittest.TestCase):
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

    def run_bare(self, reply):
        return subprocess.run([sys.executable, str(BARE)],
                              input=json.dumps({'last_assistant_message': reply}),
                              capture_output=True, text=True, timeout=20)

    def test_owner_chat_blocks_off_stack_scaffolds(self):
        for command in BLOCKED_COMMANDS:
            with self.subTest(command=command):
                result = self.run_pacer(command)
                self.assertEqual(result.returncode, 2, command)
                self.assertIn(STACK, result.stderr)
                response = self.run_pacer(command, 'agy')
                self.assertEqual(response.returncode, 0, response.stderr)
                self.assertEqual(json.loads(response.stdout)['decision'], 'deny')

    def test_workers_get_no_exemption(self):
        for command in BLOCKED_COMMANDS:
            with self.subTest(command=command):
                result = self.run_pacer(command, env=self.worker_env())
                self.assertEqual(result.returncode, 2, command)
                self.assertIn(STACK, result.stderr)
                response = self.run_pacer(command, 'agy', self.worker_env())
                self.assertEqual(json.loads(response.stdout)['decision'], 'deny')

    def test_codex_shape_blocks(self):
        result = subprocess.run(
            [sys.executable, str(PACER)],
            input=json.dumps({'toolName': 'run_command',
                              'toolCall': {'name': 'run_command',
                                           'args': {'CommandLine': 'npx create-next-app my-app'}}}),
            capture_output=True, text=True, timeout=20, env=self.owner_env())
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn(STACK, result.stderr)

    def test_rust_rat_stack_and_small_tools_pass(self):
        for command in ALLOWED_COMMANDS:
            with self.subTest(command=command):
                result = self.run_pacer(command)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.run_pacer(command, env=self.worker_env()).returncode, 0)
                response = self.run_pacer(command, 'agy')
                self.assertEqual(json.loads(response.stdout)['decision'], 'allow')

    def test_reply_pitches_are_blocked(self):
        for reply in BLOCKED_REPLIES:
            with self.subTest(reply=reply):
                result = self.run_bare(reply)
                self.assertEqual(result.returncode, 0, result.stderr)
                response = json.loads(result.stdout)
                self.assertEqual(response['decision'], 'block', reply)
                self.assertIn(SKILL, response['reason'])

    def test_default_stack_exceptions_and_existing_repo_pass(self):
        for reply in ALLOWED_REPLIES:
            with self.subTest(reply=reply):
                result = self.run_bare(reply)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), '', reply)

    def test_skill_and_rules_name_the_default_stack(self):
        skill = (ROOT / 'skills/valentin-mode/SKILL.md').read_text()
        for phrase in ('ratstack.sh', 'Rust', 'Python', 'Zig'):
            self.assertIn(phrase, skill)
        rules = (ROOT / 'CLAUDE.md').read_text()
        self.assertIn('hooks/stack_guard.py', rules)


if __name__ == '__main__':
    unittest.main()
