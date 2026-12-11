"""API keys and tokens belong in 1Password CLI, enforced by the hook and not by prose (VSTA-419).

Valentin, 2026-12-03: "agents must save tokens in 1password cli right?" A bullet in the skill did
not stop a chat from writing `CLOUDFLARE_API_TOKEN=...` into `.env`, so pacer-guard now blocks a
literal secret written to a plaintext secret file from an owner chat and from a
`PLAN_PICK_WORKER=1` worker alike. Only `yeo-key`, `yeo-key-set` and `ci-key-set` may access
1Password secrets. Placeholders, references, fixtures and Hypertask credentials stay allowed.
"""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'hooks'))
from secret_storage_guard import (SECRET_STORAGE_MESSAGE, has_literal_secret,  # noqa: E402
                                  is_secret_target, item_scopes, repo_scopes,
                                  secret_storage_block, yeo_key_item)

# Fake values under test. They are not real keys, so the key scanners ignore them.
CFAT = 'cfat_1234567890abcdef'  # gitleaks:allow trufflehog:ignore
LIVE = 'live_1234567890abcdef'  # gitleaks:allow trufflehog:ignore
HEX = 'abcd1234efgh5678ijkl'  # gitleaks:allow trufflehog:ignore
GH = 'ghp_1234567890abcdef1234'  # gitleaks:allow trufflehog:ignore
PROJ = 'sk-proj-realkey1234567890'  # gitleaks:allow trufflehog:ignore
JWT = 'eyJhbGciOiJIUzI1NiJ9'  # gitleaks:allow trufflehog:ignore

PACER = ROOT / 'hooks/pacer-guard.py'
SKILL = ROOT / 'skills/valentin-mode/SKILL.md'
RULES = ROOT / 'CLAUDE.md'
BLOCKED_WRITES = (
    ('/tmp/app/.env', f'CLOUDFLARE_API_TOKEN={CFAT}'),
    ('/tmp/app/.dev.vars', f'CLOUDFLARE_API_TOKEN={CFAT}'),
)
BLOCKED_EDITS = ('/tmp/app/.env.local', f'OPENAI_API_KEY={PROJ}')
BLOCKED_COMMANDS = (
    f'echo "API_TOKEN={LIVE}" > .env',
    f"cat > .dev.vars <<'EOF'\nGITHUB_TOKEN={GH}\nEOF",
    "printf 'SECRET_KEY=real_secret_value_12345\\n' | tee ~/.config/app/app.token",
    'op item create --vault "Yeo UX Agents" --category "API Credential" --title "My Token"',
    'op item edit "My Token"', 'op item delete "My Token"', 'op item list',
    'op read op://vault/item/credential', 'op document get "My Token"',
    'op item get "My Token"', 'op item get "My Token" --reveal',
    'op item get "My Token" --fields credential', 'yeo-key --print "My Token"',
    'op vault list', 'op account list', 'op signin', 'op run -- env', 'op inject -i config',
    'bash -lc "op item list"', 'env X=1 /usr/bin/op item list',
    'cat ~/.config/yeo-ux-agents/op-service-account.env',
    'head ~/.config/yeo-ux-agents/op-service-account.env',
    'tail ~/.config/yeo-ux-agents/op-service-account.env',
    "sed -n 1p ~/.config/yeo-ux-agents/op-service-account.env",
    "awk 1 ~/.config/yeo-ux-agents/op-service-account.env",
    'grep TOKEN ~/.config/yeo-ux-agents/op-service-account.env',
    'less ~/.config/yeo-ux-agents/op-service-account.env',
    'more ~/.config/yeo-ux-agents/op-service-account.env',
    'cp ~/.config/yeo-ux-agents/op-service-account.env /tmp/token',
    'python3 -c \'print(open("op-service-account.env").read())\'',
    'echo "$OP_SERVICE_ACCOUNT_TOKEN"', 'printf %s "${OP_SERVICE_ACCOUNT_TOKEN}"',
)
ALLOWED_COMMANDS = (
    'yeo-key-set "My Token" credential < /dev/null',
    'printf %s "$VAL" | yeo-key-set "My Token" credential',
    'yeo-key --list', 'op --version', 'op --help',
    'export VAR="$(yeo-key "Item" credential)"',
    'yeo-key --env "Yeoux Site Share" -- cmd',
    'yeo-key "Item" credential | ci-key-set valentinyeo/repo MY_SECRET',
)
ALLOWED_WRITES = (
    ('/tmp/app/.env.example', 'API_KEY=your_api_key_here'),
    ('/tmp/app/.env.schema', 'API_KEY=op://Yeo UX Agents/Item/credential'),
    ('/tmp/app/.env', 'API_KEY=$MY_KEY'),
    ('tests/test_auth.py', f'GH_TOKEN={GH}'),
    ('~/.config/hypertask-agents/credentials/sessions/foo-token', JWT),
)
PECUNIA = '/home/valentin/projects/pecunia-oss'
TRIAGE = '/home/valentin/projects/triage-hub'
# VSTA-448: a key dedicated to one app must never cross into another repo.
REUSED_KEYS = (
    'yeo-key "Jev for Triage Openrouter" credential',
    'yeo-key --env "Jev for Triage Openrouter" -- cmd',
    'yeo-key "Deepseek Platform only for Pi Durable" credential',
)
OWN_KEYS = (
    'yeo-key "OpenRouter API Key - Pecunia Jev only" credential',
    'yeo-key --env "Yeoux Site Share" -- cmd',
    'yeo-key "Deepgram" credential',
    'yeo-key --list',
)
TRIAGE_KEYS = (
    'yeo-key "Jev for Triage Openrouter" credential',
    'yeo-key "Triage Hub Wazig" credential',
)


class SecretStorageGuard(unittest.TestCase):
    def env(self, worker=False):
        """An owner chat by default, a plan-pick worker when asked."""
        clean = {key: value for key, value in os.environ.items()
                 if key not in ('PLAN_PICK_WORKER', 'MULTIBOT_SESSION_ID')}
        return {**clean, 'PLAN_PICK_WORKER': '1'} if worker else clean

    def run_pacer(self, payload, harness='claude', worker=False):
        return subprocess.run([sys.executable, str(PACER), '--harness', harness],
                              input=json.dumps(payload), capture_output=True, text=True,
                              timeout=20, env=self.env(worker))

    def assert_denied(self, payload, label):
        for worker in (False, True):
            for harness in ('claude', 'codex'):
                with self.subTest(label=label, harness=harness, worker=worker):
                    result = self.run_pacer(payload, harness, worker)
                    self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                    self.assertIn('Secret storage guard', result.stderr)
            with self.subTest(label=label, harness='agy', worker=worker):
                result = self.run_pacer(payload, 'agy', worker)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout)['decision'], 'deny')

    def assert_allowed(self, payload, label):
        for worker in (False, True):
            for harness in ('claude', 'codex', 'agy'):
                with self.subTest(label=label, harness=harness, worker=worker):
                    result = self.run_pacer(payload, harness, worker)
                    if harness == 'agy':
                        self.assertEqual(json.loads(result.stdout)['decision'], 'allow',
                                         result.stdout + result.stderr)
                    else:
                        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def write(self, path, content):
        data = {'path': path, 'content': content, 'cwd': '/tmp'}
        return [{'tool_name': 'write_file', 'tool_input': dict(data)},
                {'toolName': 'write_file',
                 'toolCall': {'name': 'write_file', 'args': dict(data)}},
                {'toolName': 'Write',
                 'tool_input': {'Path': path, 'Content': content, 'cwd': '/tmp'}}]

    def edit(self, path, new_string):
        data = {'file_path': path, 'new_string': new_string, 'cwd': '/tmp'}
        return [{'tool_name': 'Edit', 'tool_input': dict(data)},
                {'toolName': 'Edit', 'toolCall': {'name': 'Edit', 'args': dict(data)}},
                {'toolName': 'multi_replace_file_content',
                 'tool_input': {'TargetFile': path, 'Edits': [{'Replacement': new_string}]}}]

    def shell(self, command):
        return [{'tool_name': 'Bash', 'tool_input': {'command': command}},
                {'toolName': 'run_command',
                 'toolCall': {'name': 'run_command', 'args': {'CommandLine': command}}}]

    def shell_in(self, command, cwd):
        """The same shell call, in a harness that names the working directory."""
        return [{'tool_name': 'Bash', 'cwd': cwd, 'tool_input': {'command': command, 'cwd': cwd}},
                {'toolName': 'run_command',
                 'toolCall': {'name': 'run_command', 'args': {'CommandLine': command, 'cwd': cwd}}}]

    def test_literal_secret_writes_are_blocked(self):
        for path, content in BLOCKED_WRITES:
            for payload in self.write(path, content):
                self.assert_denied(payload, f'{path} {content}')

    def test_editing_a_secret_into_an_env_file_is_blocked(self):
        path, new_string = BLOCKED_EDITS
        for payload in self.edit(path, new_string):
            self.assert_denied(payload, f'{path} {new_string}')

    def test_shell_redirects_and_tee_into_secret_files_are_blocked(self):
        for command in BLOCKED_COMMANDS:
            for payload in self.shell(command):
                self.assert_denied(payload, command)

    def test_service_account_file_reads_are_blocked(self):
        path = '~/.config/yeo-ux-agents/op-service-account.env'
        for name, key in (('Read', 'file_path'), ('read_file', 'path'), ('view_file', 'AbsolutePath')):
            data = {key: path}
            for payload in ({'tool_name': name, 'tool_input': data},
                            {'toolName': name, 'toolCall': {'name': name, 'args': data}}):
                self.assert_denied(payload, name)

    def test_one_password_and_placeholder_work_passes(self):
        for command in ALLOWED_COMMANDS:
            for payload in self.shell(command):
                self.assert_allowed(payload, command)
        for path, content in ALLOWED_WRITES:
            for payload in self.write(path, content):
                self.assert_allowed(payload, f'{path} {content}')

    def test_unit_targets(self):
        for path in ('/tmp/app/.env', '/tmp/app/.env.local', '/tmp/app/.dev.vars',
                     '~/.config/app/app.token', 'deploy/credentials.json', 'secrets.yaml',
                     'deploy/app.env'):
            with self.subTest(path=path):
                self.assertTrue(is_secret_target(path))
        for path in ('/tmp/app/.env.example', '/tmp/app/.env.sample', '/tmp/app/.env.template',
                     '/tmp/app/.env.schema', '/tmp/app/.env.dist',
                     '~/.config/yeo-ux-agents/op-service-account.env',
                     'repo/tests/fixtures/.env', 'repo/tests/test_auth.py',
                     'web/app.spec.ts', 'repo/mocks/env.token',
                     '~/.config/hypertask-agents/credentials/sessions/foo-token',
                     'src/config.py'):
            with self.subTest(path=path):
                self.assertFalse(is_secret_target(path))

    def test_unit_literal_secrets_and_placeholders(self):
        for text in (f'CLOUDFLARE_API_TOKEN={CFAT}', f'API_TOKEN={LIVE}',
                     f'"api_key": "{HEX}"', f'export GH_TOKEN={GH}',
                     'DB_PASSWORD=hunter2hunter2hunter2'):
            with self.subTest(text=text):
                self.assertTrue(has_literal_secret(text))
        for text in ('API_KEY=your_api_key_here', 'API_KEY=op://Vault/Item/credential',
                     'API_KEY=$MY_KEY', 'API_KEY=${MY_KEY}', 'API_KEY=<your key>',
                     'API_KEY={{ api_key }}', 'API_KEY=placeholder-value-here',
                     'API_KEY=example-key-1234567890', 'PATH=/usr/local/bin:/usr/bin:/bin'):
            with self.subTest(text=text):
                self.assertFalse(has_literal_secret(text))

    def test_unit_block_matches_pacer_message(self):
        payload = {'toolName': 'Write'}
        data = {'file_path': '/tmp/app/.env', 'content': f'CLOUDFLARE_API_TOKEN={CFAT}'}
        self.assertEqual(secret_storage_block(payload, data, ''), SECRET_STORAGE_MESSAGE)
        self.assertIsNone(secret_storage_block({}, {}, 'yeo-key "Item" credential'))

    def test_a_key_dedicated_to_another_app_is_denied(self):
        for command in REUSED_KEYS:
            for payload in self.shell_in(command, PECUNIA):
                self.assert_denied(payload, f'{command} in pecunia')

    def test_cross_project_reuse_is_caught_after_a_cd(self):
        command = f'cd {PECUNIA} && yeo-key "Jev for Triage Openrouter" credential'
        for payload in self.shell(command):
            self.assert_denied(payload, command)

    def test_a_dedicated_or_shared_key_is_allowed(self):
        for command in OWN_KEYS:
            for payload in self.shell_in(command, PECUNIA):
                self.assert_allowed(payload, f'{command} in pecunia')
        for command in TRIAGE_KEYS:
            for payload in self.shell_in(command, TRIAGE):
                self.assert_allowed(payload, f'{command} in triage')

    def test_unit_scopes(self):
        self.assertEqual(item_scopes('Jev for Triage Openrouter'), {'triage'})
        self.assertEqual(item_scopes('Deepseek Platform only for Pi Durable'), {'pi-durable'})
        self.assertEqual(item_scopes('OpenRouter API Key - Pecunia Jev only'), {'pecunia'})
        self.assertEqual(item_scopes('Yeoux Site Share'), set())
        self.assertEqual(item_scopes('Deepgram'), set())
        self.assertEqual(repo_scopes('/tmp/pecunia-wt-1'), {'pecunia'})
        self.assertEqual(repo_scopes('/home/valentin/projects/triage-hub'), {'triage'})
        self.assertEqual(repo_scopes('/home/valentin'), set())
        self.assertEqual(yeo_key_item('yeo-key', ['--env', 'Shared', '--', 'cmd']), 'Shared')
        self.assertIsNone(yeo_key_item('yeo-key', ['--list']))
        self.assertEqual(yeo_key_item('yeo-key-set', ['--vault', 'Yeo UX Agents', 'Item']), 'Item')

    def test_skill_and_rule_table_anchor_the_dedicated_key_rule(self):
        self.assertIn('dedicated key', SKILL.read_text().lower())
        self.assertIn('tests/test_secret_storage_guard.py', RULES.read_text())

    def test_skill_and_rule_table_document_it(self):
        skill = SKILL.read_text()
        for phrase in ('1Password', 'Yeo UX Agents', 'yeo-key-set', 'yeo-key', 'ci-key-set'):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, skill)
        self.assertIn('hooks/secret_storage_guard.py', RULES.read_text())
        self.assertIn('scripts/yeo-key-set', RULES.read_text())


if __name__ == '__main__':
    unittest.main()
