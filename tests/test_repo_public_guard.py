"""New repos default to public; a private repo needs PRIVATE_REASON approval (VSTA-476).

The skill only asked for public scaffolding and nothing in vstack blocked
`gh repo create --private`, so a theme with no secrets was created private and
halted CI on paid minutes. This suite proves the guard, its wiring into pacer-guard
for owner chats and plan-pick workers, both harness payload shapes, and the updated rule.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / 'hooks/repo_public_guard.py'
PACER = ROOT / 'hooks/pacer-guard.py'
SKILL = ROOT / 'skills/valentin-mode/SKILL.md'
RULES = ROOT / 'CLAUDE.md'
sys.path.insert(0, str(ROOT / 'hooks'))
from repo_public_guard import (REPO_PUBLIC_MESSAGE, blocked_mcp,  # noqa: E402
                               repo_public_block)

BLOCKED_CREATE = (
    'gh repo create valentinyeo/clickblades-theme --private',
    'gh repo create valentinyeo/clickblades-theme --internal',
    'gh repo create valentinyeo/clickblades-theme --visibility=private',
    'gh repo create valentinyeo/clickblades-theme --visibility private',
    'gh repo create valentinyeo/clickblades-theme --visibility=internal',
    'gh repo create valentinyeo/clickblades-theme --visibility internal',
    'gh --repo valentinyeo/clickblades-theme repo create valentinyeo/clickblades-theme --private',
    'timeout 60 gh repo create valentinyeo/clickblades-theme --private',
    "bash -lc 'gh repo create valentinyeo/clickblades-theme --private'",
)
BLOCKED_API = (
    'gh api user/repos -F name=clickblades-theme -F private=true',
    'gh api orgs/valentinyeo/repos -f name=clickblades-theme -f private=true',
    'gh api /user/repos -F private=true',
    'gh api /orgs/valentinyeo/repos -f private=true',
    'gh api user/repos -f private=true',
    "gh api user/repos -f '{\"private\": true}'",
    "gh api user/repos -f '{\"private\":true}'",
    'gh api user/repos --field private=true',
    'gh api user/repos -Fprivate=true',
)
BLOCKED_REASON = (
    'PRIVATE_REASON="" gh repo create valentinyeo/clickblades-theme --private',
    'PRIVATE_REASON="no" gh repo create valentinyeo/clickblades-theme --private',
    'PRIVATE_REASON="   " gh repo create valentinyeo/clickblades-theme --private',
    'PRIVATE_REASON="abcd" gh repo create valentinyeo/clickblades-theme --private',
)
PACER_BLOCKED_API = (
    'gh api -X POST user/repos -F name=clickblades-theme -F private=true',
    'gh api -X POST orgs/valentinyeo/repos -f name=clickblades-theme -f private=true',
    "gh api -X POST user/repos -f '{\"private\": true}'",
    'PRIVATE_REASON="no" gh api -X POST user/repos -F private=true',
)
ALLOWED = (
    'new-public-repo valentinyeo/clickblades-theme',
    'gh repo create valentinyeo/clickblades-theme --public --source . --push',
    'gh repo view valentinyeo/clickblades-theme --json visibility',
    'gh api user/repos -F name=foo -F private=false',
    'PRIVATE_REASON="Valentin approved private client IP" gh repo create valentinyeo/secret-app --private',
    'PRIVATE_REASON="client billing data" gh api user/repos -F name=foo -F private=true',
    'PRIVATE_REASON="abcde" gh repo create valentinyeo/secret-app --private',
    'echo "gh repo create valentinyeo/clickblades-theme --private"',
    'git commit -m "block gh repo create --private"',
)
PACER_ALLOWED = (
    'new-public-repo valentinyeo/clickblades-theme',
    'gh repo create valentinyeo/clickblades-theme --public --source . --push',
    'gh repo view valentinyeo/clickblades-theme --json visibility',
    'gh api -X POST user/repos -F name=foo -F private=false',
    'PRIVATE_REASON="Valentin approved private client IP" gh repo create valentinyeo/secret-app --private',
    'PRIVATE_REASON="client billing data" gh api -X POST user/repos -F name=foo -F private=true',
    'echo "gh repo create valentinyeo/clickblades-theme --private"',
    'git commit -m "block gh repo create --private"',
)


def pacer_env(worker):
    env = {key: value for key, value in os.environ.items() if key != 'PLAN_PICK_WORKER'}
    if worker:
        env['PLAN_PICK_WORKER'] = '1'
    return env


def payload(command, harness):
    return ({'tool_name': 'Bash', 'tool_input': {'command': command}}
            if harness == 'claude' else
            {'toolName': 'run_command',
             'toolCall': {'name': 'run_command', 'args': {'CommandLine': command}}})


def run_pacer(command, harness, worker=False):
    return subprocess.run(
        [sys.executable, str(PACER), '--harness', harness],
        input=json.dumps(payload(command, harness)), capture_output=True, text=True,
        env=pacer_env(worker), timeout=20)


class RepoPublicGuardUnit(unittest.TestCase):
    def test_private_repo_commands_are_blocked_with_public_guidance(self):
        for command in BLOCKED_CREATE + BLOCKED_API + BLOCKED_REASON:
            with self.subTest(command=command):
                self.assertEqual(repo_public_block(command), REPO_PUBLIC_MESSAGE)
                self.assertIn('new-public-repo', repo_public_block(command))
                self.assertIn('--public', repo_public_block(command))
                self.assertIn('PRIVATE_REASON', repo_public_block(command))
                self.assertIn('unlimited free GitHub Actions minutes', REPO_PUBLIC_MESSAGE)
                self.assertIn('1Password', REPO_PUBLIC_MESSAGE)
                self.assertIn('GitHub Secrets', REPO_PUBLIC_MESSAGE)

    def test_public_and_explained_private_commands_pass(self):
        for command in ALLOWED:
            with self.subTest(command=command):
                self.assertIsNone(repo_public_block(command))

    def test_blocked_mcp_export(self):
        self.assertTrue(blocked_mcp({'name': 'x', 'private': True}))
        self.assertFalse(blocked_mcp({
            'name': 'x', 'private': True,
            'description': 'Private because bank exports'}))
        self.assertFalse(blocked_mcp({'name': 'x'}))

    def test_self_test_cli(self):
        result = subprocess.run([sys.executable, str(HOOK), '--self-test'],
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.strip(), 'repo_public_guard self-test ok')


class RepoPublicGuardWiring(unittest.TestCase):
    def test_pacer_blocks_on_claude_code_and_antigravity_for_chats_and_workers(self):
        for worker in (False, True):
            for command in BLOCKED_CREATE + BLOCKED_REASON + PACER_BLOCKED_API:
                with self.subTest(worker=worker, command=command):
                    claude = run_pacer(command, 'claude', worker)
                    self.assertEqual(claude.returncode, 2, claude.stdout + claude.stderr)
                    self.assertIn(REPO_PUBLIC_MESSAGE, claude.stderr)
                    agy = run_pacer(command, 'agy', worker)
                    self.assertEqual(agy.returncode, 0, agy.stderr)
                    response = json.loads(agy.stdout)
                    self.assertEqual(response['decision'], 'deny')
                    self.assertIn('new-public-repo', response['reason'])
                    self.assertIn('--public', response['reason'])
            for command in BLOCKED_API:
                with self.subTest(worker=worker, command=command):
                    claude = run_pacer(command, 'claude', worker)
                    self.assertEqual(claude.returncode, 2, claude.stdout + claude.stderr)
                    agy = run_pacer(command, 'agy', worker)
                    self.assertEqual(agy.returncode, 0, agy.stderr)
                    self.assertEqual(json.loads(agy.stdout)['decision'], 'deny')

    def test_pacer_allows_public_and_explained_private_on_both_harnesses(self):
        for worker in (False, True):
            for command in PACER_ALLOWED:
                with self.subTest(worker=worker, command=command):
                    claude = run_pacer(command, 'claude', worker)
                    self.assertEqual(claude.returncode, 0, claude.stdout + claude.stderr)
                    agy = run_pacer(command, 'agy', worker)
                    self.assertEqual(agy.returncode, 0, agy.stderr)
                    self.assertEqual(json.loads(agy.stdout)['decision'], 'allow')

    def test_skill_and_rules_document_public_default(self):
        skill = SKILL.read_text()
        for phrase in ('themes', 'websites', 'apps', 'tools', 'scaffolding',
                       'unlimited free GitHub Actions minutes', '1Password', 'GitHub Secrets',
                       'PRIVATE_REASON', 'new-public-repo', '--public',
                       'Valentin explicitly approves'):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, skill)
        rules = RULES.read_text()
        self.assertIn('hooks/repo_public_guard.py', rules)
        self.assertIn('tests/test_repo_public_guard.py', rules)


if __name__ == '__main__':
    unittest.main()
