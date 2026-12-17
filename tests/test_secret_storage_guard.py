"""API keys and tokens belong in 1Password CLI, enforced by the hook and not by prose (VSTA-419).

Valentin, 2026-12-03: "agents must save tokens in 1password cli right?" A bullet in the skill did
not stop a chat from writing `CLOUDFLARE_API_TOKEN=...` into `.env`, so pacer-guard now blocks a
literal secret written to a plaintext secret file from an owner chat and from a
`PLAN_PICK_WORKER=1` worker alike. Only `yeo-key`, `yeo-key-set` and `ci-key-set` may access
1Password secrets. Placeholders, references, fixtures and Hypertask credentials stay allowed.
"""
import importlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'hooks'))
from secret_storage_guard import (JEV_ROUTER_MESSAGE, SECRET_STORAGE_MESSAGE,  # noqa: E402
                                  STALE_KEY_CACHE_MESSAGE, has_literal_secret, is_secret_target,
                                  item_scopes, repo_scopes, secret_storage_block,
                                  stale_key_cache_block, yeo_key_item)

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
REFRESH = ROOT / 'scripts/yeo-key-refresh'
KEY_SET = ROOT / 'scripts/yeo-key-set'
STOP_HOOK = ROOT / 'hooks/no-bare-ids.py'
VAULT = 'Yeo UX Agents'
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
    'yeo-key --env "Screencast2 Upload" -- sc2-upload shot.png',
    'yeo-key "Deepgram" credential',
    'yeo-key --list',
)
TRIAGE_KEYS = (
    'yeo-key "Jev for Triage Openrouter" credential',
    'yeo-key "Triage Hub Wazig" credential',
)
# VSTA-451: only a "for"/"only" title is app-exclusive, and Valentin naming an item is his call.
SERVICE_ACCOUNT = 'Service Account Auth Token: hypertask-agents-vps'
SERVICE_ACCOUNT_KEYS = (
    f'yeo-key "{SERVICE_ACCOUNT}" credential',
    f'yeo-key --env "{SERVICE_ACCOUNT}" -- node run.js',
)
COMPANY_KEY = 'yeo-key "Hypertask Billing only" credential'
# VSTA-453: OpenRouter slugs must be read live, and a Jev-only key has exactly one model.
CATALOG = 'https://openrouter.ai/api/v1/models'
JEV_ITEM = 'OpenRouter API Key - Pecunia Jev only'
GEMINI = 'google/gemini-2.5-flash'
OTHER_ITEM = 'OpenRouter API Key - Softwar Factory'


def shell_payloads(command):
    """The harness shapes for one shell command."""
    return [{'tool_name': 'Bash', 'tool_input': {'command': command}},
            {'toolName': 'run_command',
             'toolCall': {'name': 'run_command', 'args': {'CommandLine': command}}}]


def write_payloads(path, content):
    """The harness shapes for one file write."""
    data = {'path': path, 'content': content, 'cwd': '/tmp'}
    return [{'tool_name': 'write_file', 'tool_input': dict(data)},
            {'toolName': 'write_file', 'toolCall': {'name': 'write_file', 'args': dict(data)}},
            {'toolName': 'Write',
             'tool_input': {'Path': path, 'Content': content, 'cwd': '/tmp'}}]


class SecretStorageGuard(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def transcript(self, text, role='user'):
        """A transcript holding one real turn from Valentin."""
        path = Path(self.temp.name) / f'turn-{len(list(Path(self.temp.name).iterdir()))}.jsonl'
        entry = {'type': 'user', 'message': {'role': role, 'content': text}}
        path.write_text(json.dumps(entry) + '\n')
        return path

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

    def shell_named(self, command, cwd, transcript):
        """A shell call in a repo, with the chat transcript the harness hands the hook."""
        return [{**payload, 'transcript_path': str(transcript)}
                for payload in self.shell_in(command, cwd)]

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

    def test_cloudflare_cli_secret_uploads_pass_and_env_stays_blocked(self):
        for command in ('wrangler secret put CLOUDFLARE_API_TOKEN',
                        'cf workers secrets update --name worker',
                        'cf workers secrets bulk-edit --name worker --file /tmp/secrets.json',
                        'cloudflare workers secrets update --name worker',
                        'cloudflare workers secrets bulk-edit --name worker --file /tmp/secrets.json'):
            for payload in self.shell(command):
                self.assert_allowed(payload, command)
        for payload in self.write('/tmp/app/.env', f'CLOUDFLARE_API_TOKEN={CFAT}'):
            self.assert_denied(payload, 'CLOUDFLARE_API_TOKEN in .env')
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
        self.assertEqual(item_scopes(SERVICE_ACCOUNT), set())
        self.assertEqual(item_scopes('Hypertask Billing only'), {'hypertask'})
        self.assertEqual(item_scopes('Yeoux Site Share'), set())
        self.assertEqual(item_scopes('Screencast2 Upload'), set())
        self.assertEqual(item_scopes('Deepgram'), set())
        self.assertEqual(repo_scopes('/tmp/pecunia-wt-1'), {'pecunia'})
        self.assertEqual(repo_scopes('/home/valentin/projects/triage-hub'), {'triage'})
        self.assertEqual(repo_scopes('/home/valentin'), set())
        self.assertEqual(yeo_key_item('yeo-key', ['--env', 'Shared', '--', 'cmd']), 'Shared')
        self.assertIsNone(yeo_key_item('yeo-key', ['--list']))
        self.assertEqual(yeo_key_item('yeo-key-set', ['--vault', 'Yeo UX Agents', 'Item']), 'Item')

    def test_a_multi_purpose_service_account_key_is_allowed_in_pecunia(self):
        for command in SERVICE_ACCOUNT_KEYS:
            for payload in self.shell_in(command, PECUNIA):
                self.assert_allowed(payload, f'{command} in pecunia')

    def test_a_key_scoped_to_the_company_pecunia_bills_is_allowed(self):
        for payload in self.shell_in(COMPANY_KEY, PECUNIA):
            self.assert_allowed(payload, f'{COMPANY_KEY} in pecunia')

    def test_a_key_the_user_names_in_chat_is_allowed(self):
        command = 'yeo-key "Jev for Triage Openrouter" credential'
        named = self.transcript('its in yeo ux Service Account Auth Token: hypertask-agents-vps, '
                                'get it fomr htere and use "Jev for Triage Openrouter" too')
        for payload in self.shell_named(command, PECUNIA, named):
            self.assert_allowed(payload, f'{command} named by Valentin')
        for payload in self.shell_named(SERVICE_ACCOUNT_KEYS[0], PECUNIA, named):
            self.assert_allowed(payload, f'{SERVICE_ACCOUNT} named by Valentin')

    def test_unnamed_dedicated_keys_stay_denied_in_pecunia(self):
        other = self.transcript('its in yeo ux Service Account Auth Token: hypertask-agents-vps')
        for command in REUSED_KEYS:
            with self.subTest(command=command):
                self.assertIsNotNone(secret_storage_block({}, {}, command, PECUNIA))
            for payload in self.shell_named(command, PECUNIA, other):
                self.assert_denied(payload, f'{command} in pecunia, unnamed')
        owned = 'yeo-key "OpenRouter API Key - Pecunia Jev only" credential'
        for payload in self.shell_named(owned, TRIAGE, other):
            self.assert_denied(payload, f'{owned} in triage')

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

    def test_the_refresh_rule_is_documented_and_wired(self):
        self.assertIn('yeo-key-refresh', SKILL.read_text())
        self.assertIn('scripts/yeo-key-refresh', RULES.read_text())
        self.assertIn('yeo-key-refresh', (ROOT / 'install').read_text())
        self.assertIn('yeo-key-refresh', (ROOT / 'tests/install.sh').read_text())
        self.assertLessEqual(len(RULES.read_bytes()), 4096)


class JevRouterCatalog(unittest.TestCase):
    """VSTA-453: read OpenRouter slugs live, and never guess a slug on a Jev-only key."""

    def hook_check(self, payload, blocked, label):
        """Run the real pacer-guard subprocess across Claude, Codex, and Antigravity."""
        env = {key: value for key, value in os.environ.items()
               if key not in ('PLAN_PICK_WORKER', 'MULTIBOT_SESSION_ID')}
        for harness in ('claude', 'codex', 'agy'):
            result = subprocess.run(
                [sys.executable, str(PACER), '--harness', harness],
                input=json.dumps(payload), capture_output=True, text=True, timeout=20, env=env)
            output = result.stdout + result.stderr
            with self.subTest(label=label, harness=harness):
                if harness == 'agy':
                    decision = json.loads(result.stdout or '{}').get('decision')
                    self.assertEqual(decision, 'deny' if blocked else 'allow', output)
                else:
                    self.assertEqual(result.returncode, 2 if blocked else 0, output)

    def test_a_free_catalog_get_is_allowed_on_every_harness(self):
        paid_api_block = importlib.import_module('pacer-guard').paid_api_block
        for command in (f'curl -fsS {CATALOG}', f'curl {CATALOG}?limit=500',
                        f'curl -X GET {CATALOG}', f'curl -s {CATALOG} -H "Authorization: Bearer x"'):
            with self.subTest(command=command):
                self.assertIsNone(paid_api_block(command))
        self.hook_check(shell_payloads(f'curl -fsS {CATALOG}')[0], False, 'free catalog GET')

    def test_openrouter_posts_and_bodies_stay_blocked(self):
        paid_api_block = importlib.import_module('pacer-guard').paid_api_block
        for command in (f'curl -X POST {CATALOG}', f'curl -XPOST {CATALOG}',
                        f"curl -d '{{}}' {CATALOG}", f'curl --json "{{}}" {CATALOG}',
                        'curl -X POST https://openrouter.ai/api/v1/chat/completions',
                        'curl https://api.openai.com/v1/models'):
            with self.subTest(command=command):
                self.assertIsNotNone(paid_api_block(command))
        self.hook_check(shell_payloads(f'curl -X POST {CATALOG}')[0], True, 'catalog POST')

    def test_a_guessed_jev_slug_is_denied_and_the_real_one_passes(self):
        for content in ('const model = "jev-router";', "const model = 'jev-router';",
                        'const model = "openrouter/jev-router";'):
            for payload in write_payloads('/tmp/app/sorter.ts', content):
                data = payload.get('tool_input') or payload.get('toolCall', {}).get('args') or {}
                self.assertEqual(secret_storage_block(payload, data, ''), JEV_ROUTER_MESSAGE)
        self.assertIsNone(secret_storage_block(
            {'toolName': 'Write'},
            {'file_path': '/tmp/app/sorter.ts', 'content': 'const model = "typesafe/jev-router";'},
            ''))
        self.hook_check(write_payloads('/tmp/app/sorter.ts', 'const model = "jev-router";')[0],
                        True, 'guessed jev-router write')

    def test_docs_and_tests_may_name_a_slug_as_an_example(self):
        for path in ('tests/test_sorter.py', 'docs/notes.md', 'README.md',
                     '/tmp/app/sorter.spec.ts'):
            with self.subTest(path=path):
                self.assertIsNone(secret_storage_block(
                    {'toolName': 'Write'},
                    {'file_path': path, 'content': 'const model = "jev-router";'}, ''))

    def test_another_model_on_a_jev_only_key_is_denied(self):
        for command in (f'yeo-key --env "{JEV_ITEM}" -- app \'{{"model":"{GEMINI}"}}\'',
                        f'yeo-key --env "{JEV_ITEM}" -- app \'{{"model":"jev-router"}}\'',
                        'yeo-key --env "Jev for Triage Openrouter" -- node app.js '
                        f'\'{{"model":"{GEMINI}"}}\''):
            with self.subTest(command=command):
                self.assertEqual(secret_storage_block({}, {}, command), JEV_ROUTER_MESSAGE)
        for command in (f'yeo-key --env "{JEV_ITEM}" -- app \'{{"model":"typesafe/jev-router"}}\'',
                        f'yeo-key --env "{OTHER_ITEM}" -- app \'{{"model":"{GEMINI}"}}\''):
            with self.subTest(command=command):
                self.assertIsNone(secret_storage_block({}, {}, command))
        sample = f'yeo-key --env "{JEV_ITEM}" -- app \'{{"model":"{GEMINI}"}}\''
        self.hook_check(shell_payloads(sample)[0], True, 'Gemini Flash on Jev key')

    def test_the_guards_and_docs_anchor_the_router(self):
        guessed = secret_storage_block({'toolName': 'Write'},
                                       {'file_path': '/tmp/app/sorter.ts',
                                        'content': 'const model = "jev-router";'}, '')
        self.assertEqual(guessed, JEV_ROUTER_MESSAGE)
        self.assertIn('typesafe/jev-router', SKILL.read_text())
        self.assertIn(CATALOG, SKILL.read_text())
        self.assertIn('typesafe/jev-router', RULES.read_text())


class YeoKeyRefresh(unittest.TestCase):
    """A stale op-cache entry is why a saved key reads as missing (VSTA-450)."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for folder in ('bin', 'home', 'empty'):
            (self.root / folder).mkdir()
        self.log = self.root / 'log.jsonl'
        self.cache = self.stub(self.root / 'bin/op-cache', 'op-cache')
        self.peer = self.stub(self.root / 'bin/peer-cache', 'peer',
                              "sys.exit(int(os.environ.get('PEER_EXIT', '0')))")
        self.yeo = self.stub(self.root / 'bin/yeo-key', 'yeo-key', "print('Stub Item')")
        self.link = self.root / 'bin/yeo-key-link'
        self.link.symlink_to(self.yeo)

    def stub(self, path, label, tail=''):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'''#!{sys.executable}
import json, os, pathlib, sys
with pathlib.Path(os.environ['STUB_LOG']).open('a') as stream:
    stream.write(json.dumps(['{label}', *sys.argv[1:]]) + "\\n")
{tail}
sys.exit(int(os.environ.get('STUB_EXIT', '0')))
''')
        path.chmod(0o755)
        return path

    def run_refresh(self, *args, env=None, code=0):
        base = {key: value for key, value in os.environ.items()
                if key not in ('OP_CACHE_BIN', 'OP_CACHE_PEER_FILE', 'YEO_KEY_BIN')}
        base.update(HOME=str(self.root / 'home'), PATH=str(self.root / 'empty'),
                    STUB_LOG=str(self.log))
        result = subprocess.run([sys.executable, str(REFRESH), *args], capture_output=True,
                                text=True, timeout=60, env={**base, **(env or {})})
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result

    def calls(self):
        text = self.log.read_text() if self.log.exists() else ''
        entries = [json.loads(line) for line in text.splitlines() if line.strip()]
        self.log.write_text('')
        return entries

    def test_self_test(self):
        self.assertEqual(self.run_refresh('--self-test').stdout, 'yeo-key-refresh self-test ok\n')

    def test_flushes_the_vault_and_a_named_item(self):
        result = self.run_refresh(env={'OP_CACHE_BIN': str(self.cache)})
        self.assertEqual(result.stdout, f'yeo-key-refresh: flushed cache for {VAULT}\n')
        self.assertEqual(result.stderr, '')
        self.assertEqual(self.calls(), [['op-cache', 'flush', VAULT]])
        item = 'OpenRouter API Key - Pecunia Jev only'
        result = self.run_refresh(item, env={'OP_CACHE_BIN': str(self.cache)})
        self.assertEqual(result.stdout, f'yeo-key-refresh: flushed cache for {VAULT} ({item})\n')
        self.assertEqual(self.calls(), [['op-cache', 'flush', VAULT, item]])

    def test_finds_the_cache_beside_a_symlinked_yeo_key(self):
        result = self.run_refresh(env={'YEO_KEY_BIN': str(self.link)})
        self.assertEqual(result.stdout, f'yeo-key-refresh: flushed cache for {VAULT}\n', result.stderr)
        self.assertEqual(self.calls(), [['op-cache', 'flush', VAULT]])

    def test_list_flushes_before_listing(self):
        result = self.run_refresh('--list', env={'OP_CACHE_BIN': str(self.cache),
                                                 'YEO_KEY_BIN': str(self.yeo)})
        self.assertIn('Stub Item', result.stdout)
        self.assertEqual(self.calls(), [['op-cache', 'flush', VAULT], ['yeo-key', '--list']])

    def test_peer_cache_flush_warns_but_never_fails(self):
        peer_file = self.root / 'peer'
        peer_file.write_text(f'"{sys.executable}" "{self.peer}"\n')
        env = {'OP_CACHE_BIN': str(self.cache), 'OP_CACHE_PEER_FILE': str(peer_file)}
        result = self.run_refresh('Stub', env=dict(env))
        self.assertEqual(result.stderr, '')
        self.assertEqual(self.calls(), [['op-cache', 'flush', VAULT, 'Stub'],
                                        ['peer', 'flush', VAULT, 'Stub']])
        result = self.run_refresh(env={**env, 'PEER_EXIT': '1'})
        self.assertIn('peer flush failed', result.stderr)
        self.assertEqual(self.calls(), [['op-cache', 'flush', VAULT], ['peer', 'flush', VAULT]])

    def test_a_missing_cache_warns_without_failing(self):
        result = self.run_refresh()
        self.assertEqual(result.stdout, '')
        self.assertIn('op-cache not found', result.stderr)

    def test_rejects_unknown_arguments_without_touching_the_cache(self):
        for args in (['--bogus'], ['One', 'Two'], ['--list', 'One']):
            with self.subTest(args=args):
                self.run_refresh(*args, env={'OP_CACHE_BIN': str(self.cache)}, code=2)
        self.assertEqual(self.calls(), [])


class YeoKeySetRefreshes(unittest.TestCase):
    """Saving a key flushes its cache entry, so the next read is not a stale miss."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.refresh_log = root / 'refresh.json'
        self.op = root / 'op'
        self.op.write_text(f'''#!{sys.executable}
import os, sys
sys.exit(int(os.environ.get('STUB_FAIL', '0')))
''')
        self.op.chmod(0o755)
        self.refresh = root / 'yeo-key-refresh'
        self.refresh.write_text(f'''#!{sys.executable}
import json, os, pathlib, sys
path = pathlib.Path(os.environ['REFRESH_STATE'])
old = json.loads(path.read_text()) if path.exists() else []
path.write_text(json.dumps(old + [sys.argv[1:]]))
''')
        self.refresh.chmod(0o755)
        token = root / 'token.env'
        token.write_text("OP_SERVICE_ACCOUNT_TOKEN='stub-service-token'\n")
        self.env = dict(PATH=os.defpath, HOME=str(root), YEO_KEY_OP_BIN=str(self.op),
                        YEO_KEY_TOKEN_FILE=str(token), YEO_KEY_REFRESH_BIN=str(self.refresh),
                        REFRESH_STATE=str(self.refresh_log))

    def run_key_set(self, *args, value='', code=0):
        result = subprocess.run([sys.executable, str(KEY_SET), *args], input=value,
                                capture_output=True, text=True, env=self.env, timeout=20)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result

    def refreshes(self):
        found = (json.loads(self.refresh_log.read_text())
                 if self.refresh_log.exists() else [])
        self.refresh_log.unlink(missing_ok=True)
        return found

    def test_a_save_flushes_the_item_and_keeps_the_saved_line_clean(self):
        result = self.run_key_set('Stub', value='stub-value-1234')
        self.assertEqual(result.stdout, 'yeo-key-set: saved Stub/credential in vault '
                                       f'{VAULT} (value redacted)\n')
        self.assertEqual(result.stderr, '')
        self.assertEqual(self.refreshes(), [['Stub']])

    def test_a_failed_save_never_claims_a_refresh(self):
        self.env['STUB_FAIL'] = '1'
        self.run_key_set('Stub', value='stub-value-1234', code=1)
        self.assertEqual(self.refreshes(), [])

    def test_self_test(self):
        self.assertEqual(self.run_key_set('--self-test', code=0).stdout,
                         'yeo-key-set self-test ok\n')


class StopHookCacheGuard(unittest.TestCase):
    """The Stop hook blocks a "missing from 1Password" reply with no flush in that turn."""

    MISS = ('I checked 1Password and OpenRouter API Key - Pecunia Jev only is not in 1Password.')
    PROMPT = {'type': 'user', 'message': {'role': 'user', 'content': 'Add my key?'}}
    REFRESH = {'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'name': 'Bash',
        'input': {'command': 'yeo-key-refresh "OpenRouter API Key - Pecunia Jev only"'}}]}}
    FLUSH = {'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'name': 'Bash',
        'input': {'command': 'op-cache flush "Yeo UX Agents"'}}]}}
    RESULT = {'type': 'user', 'message': {'role': 'user', 'content': [
        {'type': 'tool_result', 'tool_use_id': 'toolu_1', 'content': 'flushed'}]}}
    SAY = {'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': MISS}]}}
    PLANNER = {'type': 'PLANNER_RESPONSE', 'source': 'MODEL', 'content': MISS}

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def stop(self, entries, harness='claude', extra=None):
        path = Path(self.temp.name) / f'{harness}-{len(list(Path(self.temp.name).iterdir()))}.jsonl'
        path.write_text(''.join(json.dumps(entry) + '\n' for entry in entries))
        payload = {'transcript_path': str(path), **(extra or {})}
        argv = [sys.executable, str(STOP_HOOK)]
        if harness != 'claude':
            argv += ['--harness', harness]
        result = subprocess.run(argv, input=json.dumps(payload), capture_output=True,
                                text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def assert_blocked(self, entries, harness='claude', extra=None):
        output = self.stop(entries, harness, extra)
        decision = json.loads(output or '{}').get('decision')
        self.assertEqual(decision, 'continue' if harness == 'agy' else 'block', output)
        self.assertIn(STALE_KEY_CACHE_MESSAGE, json.loads(output or '{}').get('reason', ''), output)

    def assert_allowed(self, entries, harness='claude', extra=None):
        output = self.stop(entries, harness, extra)
        self.assertNotIn(STALE_KEY_CACHE_MESSAGE, output, output)
        if harness == 'agy':
            self.assertEqual(output.strip(), '{}', output)
        else:
            self.assertEqual(output.strip(), '', output)

    def test_an_unrefreshed_miss_is_blocked_in_every_harness(self):
        self.assert_blocked([self.PROMPT, self.SAY])
        self.assert_blocked([{'role': 'user', 'content': 'Add my key?'}, self.SAY], 'codex',
                            {'last_assistant_message': self.MISS})
        self.assert_blocked([{'type': 'USER_INPUT', 'content': 'Add my key?'}, self.PLANNER], 'agy')

    def test_a_flush_only_in_an_earlier_turn_still_blocks(self):
        self.assert_blocked([self.REFRESH, self.PROMPT, self.RESULT, self.SAY])

    def test_a_refresh_in_this_turn_allows_the_miss(self):
        self.assert_allowed([self.PROMPT, self.REFRESH, self.RESULT, self.SAY])
        self.assert_allowed([{'role': 'user', 'content': 'Add my key?'}, self.FLUSH, self.SAY],
                            'codex', {'last_assistant_message': self.MISS})
        self.assert_allowed([{'type': 'USER_INPUT', 'content': 'Add my key?'},
                             {'type': 'PLANNER_RESPONSE', 'content': 'op-cache flush Yeo UX Agents'},
                             self.PLANNER], 'agy')

    def test_a_saved_key_reply_is_never_blocked(self):
        self.assertIsNone(stale_key_cache_block(
            'Saved the key in 1Password via yeo-key-set.', {}))
        self.assertEqual(stale_key_cache_block(self.MISS, {}), STALE_KEY_CACHE_MESSAGE)


if __name__ == '__main__':
    unittest.main()
