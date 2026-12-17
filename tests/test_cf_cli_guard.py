"""Wrangler is phasing out: block new Wrangler projects, keep existing repos working (VSTA-478).

The guard denies new wrangler config files, `wrangler init`, and adding wrangler to a
project with no Wrangler config. Existing Wrangler repos may edit their config, deploy,
and install wrangler until migrated with `cf migrate`, while cf commands stay free.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / 'hooks/cf_cli_guard.py'
PACER = ROOT / 'hooks/pacer-guard.py'
RULES = ROOT / 'CLAUDE.md'
sys.path.insert(0, str(ROOT / 'hooks'))
from cf_cli_guard import (DEP_MESSAGE, INIT_MESSAGE, NEW_CONFIG_MESSAGE,  # noqa: E402
                          WRANGLER_CONFIGS, cf_cli_block, has_existing_wrangler_config)

INIT_COMMANDS = (
    'wrangler init', 'wrangler2 init', 'cf-wrangler init', 'npx wrangler init',
    'pnpm dlx wrangler init', 'npm exec wrangler init', "bash -lc 'wrangler init'",
)
INSTALL_COMMANDS = (
    'npm install wrangler', 'npm i -D wrangler', 'pnpm add -D wrangler',
    'bun add wrangler@4', 'yarn add wrangler@latest', 'npm install --save-dev wrangler@4',
)
ALLOWED_COMMANDS = (
    'npx wrangler tail my-worker', 'npx wrangler secret put KEY --name my-worker',
    'wrangler deploy', 'wrangler dev', 'cf init', 'cf deploy', 'cf migrate',
    'cf migrate --dry-run', 'cf cli search deploy', 'cloudflare deploy',
    'npm install --global cf', 'npm install --global wrangler', 'echo wrangler init',
    'echo "wrangler init"', 'grep wrangler hooks', 'git commit -m "phase out wrangler init"',
    "cat > brief.txt <<'EOF'\nwrangler init\nnpm install wrangler\nEOF",
)


def pacer_env(worker):
    env = {key: value for key, value in os.environ.items() if key != 'PLAN_PICK_WORKER'}
    if worker:
        env['PLAN_PICK_WORKER'] = '1'
    return env


def command_payload(command, harness):
    return ({'tool_name': 'Bash', 'tool_input': {'command': command}}
            if harness == 'claude' else
            {'toolName': 'run_command',
             'toolCall': {'name': 'run_command', 'args': {'CommandLine': command}}})


def run_pacer_command(command, harness='claude', cwd=None, worker=False):
    return subprocess.run(
        [sys.executable, str(PACER), '--harness', harness],
        input=json.dumps(command_payload(command, harness)), capture_output=True, text=True,
        env=pacer_env(worker), cwd=cwd, timeout=20)


class CfCliGuardUnit(unittest.TestCase):
    def test_new_wrangler_config_files_are_blocked(self):
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            for name in sorted(WRANGLER_CONFIGS):
                for payload, data in (
                        ({'tool_name': 'write_file'}, {'path': name}),
                        ({'toolName': 'Write'}, {'file_path': str(repo / name)}),
                        ({'tool_name': 'write_file'}, {'filepath': name})):
                    with self.subTest(name=name, payload=payload, data=data):
                        self.assertEqual(cf_cli_block(payload, data, '', repo), NEW_CONFIG_MESSAGE)
                for command in (f'echo x > {name}', f'echo x >> {name}',
                                f'echo x | tee {name}'):
                    with self.subTest(command=command):
                        self.assertEqual(cf_cli_block({}, {}, command, repo), NEW_CONFIG_MESSAGE)

    def test_existing_wrangler_configs_can_be_edited(self):
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            (repo / 'wrangler.toml').write_text('name = "old"\n')
            (repo / 'wrangler.jsonc').write_text('{}\n')
            for name in ('wrangler.toml', 'wrangler.jsonc'):
                for tool in ('write_file', 'edit_file'):
                    with self.subTest(name=name, tool=tool):
                        self.assertIsNone(cf_cli_block(
                            {'tool_name': tool}, {'path': name}, '', repo))
                self.assertIsNone(cf_cli_block({}, {}, f'echo x > {name}', repo))
            self.assertTrue(has_existing_wrangler_config(repo))

    def test_wrangler_init_is_blocked(self):
        for command in INIT_COMMANDS:
            with self.subTest(command=command):
                self.assertEqual(cf_cli_block({}, {}, command, '/tmp'), INIT_MESSAGE)

    def test_installing_wrangler_in_new_project_is_blocked(self):
        with tempfile.TemporaryDirectory() as raw:
            fresh = Path(raw)
            for command in INSTALL_COMMANDS:
                with self.subTest(command=command):
                    self.assertEqual(cf_cli_block({}, {}, command, fresh), DEP_MESSAGE)

    def test_installing_wrangler_in_existing_wrangler_repo_is_allowed(self):
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            (repo / 'wrangler.jsonc').write_text('{}\n')
            nested = repo / 'packages/web'
            nested.mkdir(parents=True)
            for directory in (repo, nested):
                with self.subTest(directory=directory):
                    self.assertIsNone(cf_cli_block(
                        {}, {}, 'npm install wrangler', directory))
                    self.assertTrue(has_existing_wrangler_config(directory))

    def test_cf_and_existing_wrangler_commands_pass(self):
        with tempfile.TemporaryDirectory() as raw:
            for command in ALLOWED_COMMANDS:
                with self.subTest(command=command):
                    self.assertIsNone(cf_cli_block({}, {}, command, raw))

    def test_self_test_cli(self):
        result = subprocess.run([sys.executable, str(HOOK), '--self-test'],
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.strip(), 'cf_cli_guard self-test ok')

    def test_rules_name_the_guard_and_stay_within_size_budget(self):
        rules = RULES.read_bytes()
        self.assertIn(b'hooks/cf_cli_guard.py', rules)
        self.assertLessEqual(len(rules), 4096)


class CfCliGuardPacer(unittest.TestCase):
    def test_pacer_blocks_new_wrangler_actions_on_both_harnesses(self):
        with tempfile.TemporaryDirectory() as raw:
            fresh = Path(raw)
            for command, message in (('wrangler init', INIT_MESSAGE),
                                     ('npx wrangler init', INIT_MESSAGE),
                                     ('npm install wrangler', DEP_MESSAGE),
                                     ('bun add wrangler@4', DEP_MESSAGE)):
                for worker in (False, True):
                    with self.subTest(command=command, worker=worker):
                        claude = run_pacer_command(command, 'claude', fresh, worker)
                        self.assertEqual(claude.returncode, 2, claude.stdout + claude.stderr)
                        self.assertIn(message, claude.stderr)
                        agy = run_pacer_command(command, 'agy', fresh, worker)
                        self.assertEqual(agy.returncode, 0, agy.stderr)
                        response = json.loads(agy.stdout)
                        self.assertEqual(response['decision'], 'deny')
                        self.assertEqual(response['reason'], message)

    def test_pacer_blocks_new_config_write_on_both_harnesses(self):
        with tempfile.TemporaryDirectory() as raw:
            fresh = Path(raw)
            payload = {'tool_name': 'write_file', 'tool_input': {'path': 'wrangler.toml'},
                       'cwd': str(fresh)}
            claude = subprocess.run(
                [sys.executable, str(PACER), '--harness', 'claude'],
                input=json.dumps(payload), capture_output=True, text=True,
                env=pacer_env(False), timeout=20)
            self.assertEqual(claude.returncode, 2, claude.stdout + claude.stderr)
            self.assertIn(NEW_CONFIG_MESSAGE, claude.stderr)
            agy_payload = {'toolName': 'write_file',
                           'toolCall': {'name': 'write_file',
                                        'args': {'Path': 'wrangler.toml'}},
                           'cwd': str(fresh)}
            agy = subprocess.run(
                [sys.executable, str(PACER), '--harness', 'agy'],
                input=json.dumps(agy_payload), capture_output=True, text=True,
                env=pacer_env(False), timeout=20)
            self.assertEqual(agy.returncode, 0, agy.stderr)
            response = json.loads(agy.stdout)
            self.assertEqual(response['decision'], 'deny')
            self.assertIn(NEW_CONFIG_MESSAGE, response['reason'])

    def test_pacer_allows_existing_repo_and_cf_commands_on_both_harnesses(self):
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            (repo / 'wrangler.jsonc').write_text('{}\n')
            for command in ('npm install wrangler', 'wrangler deploy',
                            'npx wrangler tail my-worker',
                            'npx wrangler secret put KEY --name my-worker',
                            'cf init', 'cf deploy', 'cf migrate',
                            'npm install --global cf', 'echo wrangler init'):
                for worker in (False, True):
                    with self.subTest(command=command, worker=worker):
                        claude = run_pacer_command(command, 'claude', repo, worker)
                        self.assertEqual(claude.returncode, 0, claude.stdout + claude.stderr)
                        agy = run_pacer_command(command, 'agy', repo, worker)
                        self.assertEqual(agy.returncode, 0, agy.stderr)
                        self.assertEqual(json.loads(agy.stdout)['decision'], 'allow')


if __name__ == '__main__':
    unittest.main()
