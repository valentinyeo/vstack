"""Local readiness contracts; the complete suite runs on GitHub-hosted CI."""
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
COMMAND = ROOT / 'skills/ship-ready/ship-ready-check'
LOADER = importlib.machinery.SourceFileLoader('ship_ready', str(COMMAND))
SPEC = importlib.util.spec_from_loader(LOADER.name, LOADER)
READY = importlib.util.module_from_spec(SPEC)
LOADER.exec_module(READY)

WORKFLOW = '''on:
  push:
    branches: [main]
jobs:
  release:
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - name: Smoke test and release
        run: ./scripts/smoke && ./scripts/release
'''

REAL_SKILL = ('---\nname: verify\ndescription: Drive the shipped app.\n---\n'
              + '\n'.join(f'{step}. Drive step {step}.' for step in range(1, 12)) + '\n')


class ShipReady(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.repo = self.base / 'repo'
        self.home = self.base / 'home'
        self.repo.mkdir()
        self.home.mkdir()
        # Do not inherit a developer's real board identity or worker tools.
        self.env = {key: value for key, value in os.environ.items()
                    if key not in ('HYPERTASKS_JWT_TOKEN', 'HYPERTASK_AGENT_TOKEN_FILE',
                                   'SHIP_SESSION_NAME', 'MULTIPROMPT_TAB', 'MULTIBOT_SESSION_ID', 'GIT_DIR',
                                   'GIT_WORK_TREE')}
        self.env.update(HOME=str(self.home), PATH='')

    def put(self, relative, text, home=False):
        path = (self.home if home else self.repo) / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def result(self, id):
        return next(row for row in READY.check(self.repo, self.home, self.env)['checks'] if row['id'] == id)

    def configured(self):
        self.put('.ship-lane', 'fast\n')
        self.put('.github/workflows/release.yml', WORKFLOW)
        self.put('.local/state/vstack/skills/valentin-mode/VERSION', 'count=2\nlatest=2\n', home=True)
        for name in ('plan-pick', 'vps-state', 'agent-loop', 'board-check', 'agent-events'):
            self.put('.local/bin/' + name, '#!/bin/sh\nexit 0\n', home=True).chmod(0o755)
        self.put('.verify-exempt', 'pure tooling repo: no user-driving UI\n')
        self.put('.formal-verify-exempt', 'Static docs only: no stateful or unsafe invariant applies.\n')
        self.env['HYPERTASKS_JWT_TOKEN'] = 'agent-token'

    def cli(self, *args, cwd=None):
        return subprocess.run([os.sys.executable, str(COMMAND), '--repo', str(self.repo),
                               '--home', str(self.home), *args], env=self.env,
                              cwd=cwd, text=True, capture_output=True, timeout=2)

    def test_empty_fails_all_six(self):
        result = READY.check(self.repo, self.home, self.env)
        self.assertFalse(result['ok'])
        self.assertIsNone(result['lane'])
        self.assertEqual([row['id'] for row in result['checks']],
                         ['lane', 'ci-release', 'verify', 'formal-verify', 'board-login', 'valentin-mode-workers'])
        self.assertTrue(all(not row['ok'] and row['fix'] for row in result['checks']))

    def test_lane_first_nonempty_line_and_precedence(self):
        self.put('CLAUDE.md', 'Ship lane: protected\n')
        self.put('.ship-lane', '\n  fast  \nignored\n')
        self.assertEqual(READY.check(self.repo, self.home, self.env)['lane'], 'fast')
        self.put('.ship-lane', 'invalid\nfast\n')
        self.assertFalse(self.result('lane')['ok'])
        self.put('.ship-lane', '')
        self.assertFalse(self.result('lane')['ok'])

    def test_lane_fallbacks(self):
        self.put('AGENTS.md', 'SHIP LANE: Protected\n')
        self.assertEqual(READY.check(self.repo, self.home, self.env)['lane'], 'protected')
        self.put('CLAUDE.md', 'Ship lane: FAST\n')
        self.assertEqual(READY.check(self.repo, self.home, self.env)['lane'], 'fast')
        self.put('CLAUDE.md', 'Ship lane: fast-pr\n')
        self.assertEqual(READY.check(self.repo, self.home, self.env)['lane'], 'fast-pr')
        self.put('CLAUDE.md', 'Ship lane: FAST-PR\n')
        self.assertEqual(READY.check(self.repo, self.home, self.env)['lane'], 'fast-pr')
        # `fast` must not swallow a file that says `fastpr`.
        (self.repo / 'AGENTS.md').unlink()
        self.put('CLAUDE.md', 'Ship lane: fastpr\n')
        self.assertFalse(self.result('lane')['ok'])

    def test_fast_pr_lane_status(self):
        self.put('.ship-lane', 'fast-pr\n')
        self.assertEqual(READY.check(self.repo, self.home, self.env)['lane'], 'fast-pr')
        self.put('.ship-lane', 'fast-pr\nfast\n')
        self.assertEqual(READY.check(self.repo, self.home, self.env)['lane'], 'fast-pr')

    def test_workflow_push_variants(self):
        for trigger in ('on: push', 'on: [push, workflow_dispatch]',
                        '"on":\n  push:', "on:\n  push:\n    branches:\n      - master",
                        'on: release', 'on:\n  release:\n    types: [published]',
                        'on: {push: {branches: [main]}}', 'on:\n  push: {}',
                        'on:\n  push:\n    branches:\n    - main'):
            with self.subTest(trigger=trigger):
                self.put('.github/workflows/release.yaml', trigger + '\n' + WORKFLOW[WORKFLOW.index('jobs:'):])
                self.assertTrue(self.result('ci-release')['ok'])

    def test_workflow_non_release_triggers_fail(self):
        for trigger in ('on: pull_request', 'on:\n  push:\n    branches: [develop]',
                        'on:\n  push:\n    branches: [feature/main]',
                        'on:\n  push:\n    branches-ignore: [main]',
                        'on: {push: {branches: [develop]}}',
                        'on:\n  push: {branches: [feature/main]}',
                        'on:\n  push:\n    tags: [v*]'):
            with self.subTest(trigger=trigger):
                self.put('.github/workflows/release.yml', trigger + '\n' + WORKFLOW[WORKFLOW.index('jobs:'):])
                self.assertFalse(self.result('ci-release')['ok'])

    def test_hosted_runner_sequences(self):
        for runner in ('[ubuntu-latest]', '\n      - ubuntu-latest'):
            self.put('.github/workflows/release.yml', WORKFLOW.replace('ubuntu-latest', runner))
            self.assertTrue(self.result('ci-release')['ok'])

    def test_self_hosted_rejected(self):
        for runner in ('self-hosted', '[self-hosted, linux]', '\n      - self-hosted\n      - linux'):
            self.put('.github/workflows/release.yml', WORKFLOW.replace('ubuntu-latest', runner))
            self.assertFalse(self.result('ci-release')['ok'])
        self.put('.github/workflows/other.yml', WORKFLOW)
        self.assertFalse(self.result('ci-release')['ok'])

    def test_a_self_hosted_workflow_fails_ci_release_by_name(self):
        self.put('.github/workflows/release.yml', WORKFLOW)
        self.assertTrue(self.result('ci-release')['ok'])
        self.put('.github/workflows/go-test.yml', '''on: push
jobs:
  go:
    runs-on: [self-hosted, triage]
    timeout-minutes: 10
    steps:
      - run: go test ./...
''')
        row = self.result('ci-release')
        self.assertFalse(row['ok'])
        self.assertIn('go-test.yml', row['detail'])
        self.assertIn('GitHub-hosted runners only', row['detail'])
        self.assertNotIn('No proven fast GitHub-hosted', row['detail'])
        # A commented runner line names nothing.
        (self.repo / '.github/workflows/go-test.yml').unlink()
        self.put('.github/workflows/release.yml', WORKFLOW + '# runs-on: self-hosted\n')
        self.assertTrue(self.result('ci-release')['ok'])

    def test_comments_scripts_and_env_do_not_fake_ci(self):
        self.put('.github/workflows/release.yml', '''# on: push
on: pull_request
env:
  name: push release test
jobs:
  checks:
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - run: |
          on: push
          runs-on: self-hosted
''')
        self.assertFalse(self.result('ci-release')['ok'])
        self.assertFalse(self.result('verify')['ok'])
        self.put('.github/workflows/release.yml', WORKFLOW + '\n# runs-on: self-hosted\n')
        self.assertTrue(self.result('ci-release')['ok'])

    def test_long_release_needs_separate_fast_path(self):
        self.put('.github/workflows/release.yml', WORKFLOW.replace('10', '30'))
        self.assertFalse(self.result('ci-release')['ok'])
        slow = '''  nightly:
    runs-on: ubuntu-latest
    timeout-minutes: 60
    steps:
      - run: expensive-suite
'''
        self.put('.github/workflows/release.yml', WORKFLOW + slow)
        self.assertTrue(self.result('ci-release')['ok'])
        self.put('.github/workflows/release.yml', WORKFLOW.replace('  release:\n', '  release:\n    needs: nightly\n') + slow)
        self.assertFalse(self.result('ci-release')['ok'])
        self.put('.github/workflows/release.yml', WORKFLOW.replace('    timeout-minutes: 10\n', ''))
        self.assertTrue(self.result('ci-release')['ok'])

    def test_verify_file_variants(self):
        for relative in ('.claude/skills/verify-app/SKILL.md', '.agents/skills/verify/SKILL.md'):
            with self.subTest(relative=relative):
                path = self.put(relative, REAL_SKILL)
                self.assertTrue(self.result('verify')['ok'])
                path.unlink()
        # A script or a folder named verify is not a user-driving skill.
        for relative in ('scripts/app-verify', 'scripts/smoke.sh', 'tools/verify.py', 'tools/smoke'):
            with self.subTest(relative=relative):
                path = self.put(relative, 'real verification')
                self.assertFalse(self.result('verify')['ok'])
                path.unlink()
        (self.repo / 'scripts/verify-directory').mkdir()
        self.assertFalse(self.result('verify')['ok'])

    def test_pytest_in_ci_does_not_pass_verify(self):
        # The past fake green (VSTA-386): a pytest step in a workflow passed
        # verify while nothing drove the shipped feature.
        for keyword in ('pytest -q', 'python -m unittest discover', 'npm test',
                        'verify', 'smoke', 'launch'):
            with self.subTest(keyword=keyword):
                self.put('.github/workflows/ci.yml',
                         'on: push\njobs:\n  test:\n    runs-on: ubuntu-latest\n'
                         '    timeout-minutes: 10\n    steps:\n      - run: ' + keyword + '\n')
                self.assertFalse(self.result('verify')['ok'])

    def test_a_stub_verification_skill_does_not_pass(self):
        stub = '---\nname: verify\ndescription: verify the app\n---\nrun the app\n'
        path = self.put('.claude/skills/verify/SKILL.md', stub)
        self.assertFalse(self.result('verify')['ok'])
        for broken in ('run the app\n' * 10, '---\nname: verify\n---\n' + 'run the app\n' * 10,
                       '---\ndescription: verify\n---\n' + 'run the app\n' * 10):
            with self.subTest(broken=broken[:24]):
                path.write_text(broken)
                self.assertFalse(self.result('verify')['ok'])
        path.write_text(REAL_SKILL)
        self.assertTrue(self.result('verify')['ok'])

    def test_frontmatter_must_be_nonempty_and_model_invocable(self):
        path = self.put('.claude/skills/verify/SKILL.md', REAL_SKILL)
        for key in ('name', 'description'):
            for empty in ('', '""', "''", 'null', '~', '# comment', '>-', '|'):
                lines = REAL_SKILL.splitlines()
                lines = [key + ': ' + empty if line.startswith(key + ':') else line for line in lines]
                path.write_text('\n'.join(lines))
                self.assertFalse(self.result('verify')['ok'], (key, empty))
        for flag in ('true', 'TRUE', 'true # cannot invoke'):
            path.write_text(REAL_SKILL.replace('name: verify',
                            'disable-model-invocation: ' + flag + '\nname: verify'))
            self.assertFalse(self.result('verify')['ok'])
        path.write_text(REAL_SKILL.replace('description: Drive the shipped app.',
                        'description: >-\n  Drive the shipped app.'))
        self.assertTrue(self.result('verify')['ok'])
        path.write_text(REAL_SKILL.replace('name: verify', 'disable-model-invocation: false\nname: verify'))
        self.assertTrue(self.result('verify')['ok'])

    def test_formal_skill_or_reasoned_exemption_is_required(self):
        self.assertFalse(self.result('formal-verify')['ok'])
        self.assertIn('/create-formal-verification-skill', self.result('formal-verify')['fix'])
        for folder in ('.claude/skills/verify-formal', '.agents/skills/model-formal'):
            path = self.put(folder + '/SKILL.md', REAL_SKILL.replace('name: verify', 'name: verify-formal'))
            self.assertTrue(self.result('formal-verify')['ok'])
            self.assertFalse(self.result('verify')['ok'], 'formal proof is not user-driving proof')
            path.write_text(REAL_SKILL.replace('name: verify', 'disable-model-invocation: true\nname: verify-formal'))
            self.assertFalse(self.result('formal-verify')['ok'])
            path.unlink()
        exempt = self.put('.formal-verify-exempt', '')
        for reason in ('', '   ', 'none', '123456789'):
            exempt.write_text(reason)
            self.assertFalse(self.result('formal-verify')['ok'])
        exempt.write_text('Static documentation: no stateful or unsafe invariant applies.\n')
        self.assertTrue(self.result('formal-verify')['ok'])

    def test_stale_paths_block_both_verification_checks_even_with_exemptions(self):
        for name, check, maintain in (('verify', 'verify', '/maintain-verification-skill'),
                                      ('verify-formal', 'formal-verify', '/maintain-formal-verification-skill')):
            for location in ('SKILL.md', 'features/state.md'):
                with self.subTest(name=name, location=location):
                    folder = '.claude/skills/' + name
                    skill = self.put(folder + '/SKILL.md', REAL_SKILL)
                    code = self.put('src/state.py', 'state = 0\n')
                    doc = self.put(folder + '/' + location,
                                   (REAL_SKILL if location == 'SKILL.md' else '') + '`src/state.py`\n')
                    self.assertTrue(self.result(check)['ok'])
                    code.unlink()
                    self.put('.verify-exempt' if check == 'verify' else '.formal-verify-exempt',
                             'Static docs only: no stateful invariant applies.\n')
                    row = self.result(check)
                    self.assertFalse(row['ok'])
                    self.assertIn('src/state.py', row['detail'])
                    self.assertIn(maintain, row['fix'])
                    doc.unlink()
                    if skill.exists():
                        skill.unlink()

    def test_drift_scanner_skips_fences_placeholders_wildcards_and_external_paths(self):
        folder = self.repo / '.claude/skills/verify'
        self.put('scripts/alive', '')
        self.put('.claude/skills/verify/SKILL.md', REAL_SKILL + '''
`scripts/alive` and `scripts/alive:12:2` and `scripts/alive#anchor`
`src/<name>` `app/{name}` `lib/$NAME` `packages/*/file` `services/.../file`
`tools/foo?` `hooks/[ab].py` `web/…/file` `/tmp/missing` `https://example.com/api/no`
````markdown
`src/fenced`
```
`src/still-fenced`
````
~~~sh
`lib/fenced`
~~~
`scripts/missing` and `scripts/missing`
''')
        self.put('.claude/skills/verify/features/paths.md', '`internal/missing`\n')
        self.assertEqual(READY.stale_skill_paths(folder, self.repo), ['internal/missing', 'scripts/missing'])
        self.put('.claude/skills/verify/features/nested/ignored.md', '`cmd/not-scanned`\n')
        self.assertEqual(READY.stale_skill_paths(folder, self.repo), ['internal/missing', 'scripts/missing'])

    def test_drift_scanner_ignores_mcp_json_rpc_method_tokens(self):
        folder = self.repo / '.claude/skills/verify-mcp-api'
        self.put('.claude/skills/verify-mcp-api/SKILL.md',
                 REAL_SKILL + 'Call `tools/list` then `tools/call`, watch `tools/list_changed`.\n')
        self.put('.claude/skills/verify-mcp-api/features/mcp-tools.md',
                 'Methods: `tools/list`, `tools/call`, `tools/list_changed`.\n')
        self.assertEqual(READY.stale_skill_paths(folder, self.repo), [])
        self.assertTrue(self.result('verify')['ok'])
        self.put('.claude/skills/verify-mcp-api/features/mcp-tools.md',
                 'Methods: `tools/list`, `tools/call`, `tools/list_changed`, `tools/deleted-helper`.\n')
        self.assertEqual(READY.stale_skill_paths(folder, self.repo), ['tools/deleted-helper'])
        self.assertFalse(self.result('verify')['ok'])

    def test_a_reasoned_exemption_passes_and_an_empty_one_does_not(self):
        exempt = self.put('.verify-exempt', '\n\n')
        self.assertFalse(self.result('verify')['ok'])
        exempt.write_text('pure docs repo: nothing to drive\n')
        result = self.result('verify')
        self.assertTrue(result['ok'])
        self.assertIn('pure docs repo', result['detail'])

    def test_protected_lane_needs_cross_model_verifier_tooling(self):
        self.configured()
        self.put('.ship-lane', 'protected\n')
        self.assertTrue(self.result('verify')['ok'], 'vstack ships the tooling itself')
        original = READY.ROOT
        READY.ROOT = self.base / 'vstack'
        self.addCleanup(setattr, READY, 'ROOT', original)
        missing = self.result('verify')
        self.assertFalse(missing['ok'])
        self.assertIn('pick-verifier-model', missing['detail'])
        self.assertIn('run-verifier', missing['detail'])
        self.put('scripts/pick-verifier-model', '#!/usr/bin/env python3\n')
        self.assertTrue(self.result('verify')['ok'])
        (self.repo / 'scripts/pick-verifier-model').unlink()
        self.put('.local/share/vstack/scripts/run-verifier', '#!/usr/bin/env python3\n', home=True)
        self.assertTrue(self.result('verify')['ok'])

    def test_fast_pr_lane_passes_without_cross_model_verifier_tooling(self):
        # VSTA-390: the middle lane keeps fast's proof bar and drops protected's
        # second-AI tooling requirement, because workers ship their own PRs.
        self.configured()
        self.put('.ship-lane', 'fast-pr\n')
        self.put('.claude/skills/verify/SKILL.md', REAL_SKILL)
        self.assertTrue(READY.check(self.repo, self.home, self.env)['ok'])
        original = READY.ROOT
        READY.ROOT = self.base / 'vstack'
        self.addCleanup(setattr, READY, 'ROOT', original)
        result = self.result('verify')
        self.assertTrue(result['ok'], 'fast-pr needs no verifier tooling')
        self.assertIn('no cross-model verifier tooling', result['detail'])
        self.assertFalse((self.base / 'vstack/scripts').exists())
        self.assertTrue(READY.check(self.repo, self.home, self.env)['ok'])

    def test_fast_pr_lane_still_needs_every_other_item(self):
        self.configured()
        self.put('.ship-lane', 'fast-pr\n')
        self.put('.claude/skills/verify/SKILL.md', REAL_SKILL)
        self.assertTrue(READY.check(self.repo, self.home, self.env)['ok'])
        (self.repo / '.claude/skills/verify/SKILL.md').unlink()
        (self.repo / '.verify-exempt').unlink()
        missing = self.result('verify')
        self.assertFalse(missing['ok'], 'fast-pr still needs a verify skill')
        self.put('.claude/skills/verify/SKILL.md', REAL_SKILL)
        self.put('.github/workflows/release.yml', WORKFLOW.replace('ubuntu-latest', 'self-hosted'))
        self.assertFalse(self.result('ci-release')['ok'])
        self.put('.github/workflows/release.yml', WORKFLOW.replace('10', '30'))
        self.assertFalse(self.result('ci-release')['ok'])
        self.put('.github/workflows/release.yml', WORKFLOW)
        self.assertTrue(READY.check(self.repo, self.home, self.env)['ok'])

    def test_fast_pr_workflow_on_pull_request_and_push_passes(self):
        self.put('.ship-lane', 'fast-pr\n')
        for trigger in ('on: [pull_request, push]', 'on:\n  push:\n    branches: [main]\n  pull_request:',
                        'on:\n  pull_request:\n  release:\n    types: [published]'):
            with self.subTest(trigger=trigger):
                self.put('.github/workflows/release.yml',
                         trigger + '\n' + WORKFLOW[WORKFLOW.index('jobs:'):])
                self.assertTrue(self.result('ci-release')['ok'], trigger)
        self.put('.github/workflows/release.yml',
                 'on: pull_request\n' + WORKFLOW[WORKFLOW.index('jobs:'):])
        self.assertFalse(self.result('ci-release')['ok'],
                         'a pull_request-only workflow never releases')

    def test_invalid_lanes_still_fail(self):
        for lane in ('fastpr', 'fast pr', 'protected-pr', 'middle', 'FAST-PR2'):
            with self.subTest(lane=lane):
                self.put('.ship-lane', lane + '\n')
                self.assertFalse(self.result('lane')['ok'])
                self.assertIsNone(READY.check(self.repo, self.home, self.env)['lane'])

    def test_board_check_is_required_beside_the_other_worker_tools(self):
        self.configured()
        self.assertTrue(self.result('valentin-mode-workers')['ok'])
        (self.home / '.local/bin/board-check').unlink()
        result = self.result('valentin-mode-workers')
        self.assertFalse(result['ok'])
        self.assertIn('missing executable board-check', result['detail'])
        self.assertIn('board-check', result['fix'])

    def test_agent_events_is_required_and_never_contacts_the_public_tunnel(self):
        self.configured()
        with patch('urllib.request.urlopen', side_effect=AssertionError('readiness must stay offline')):
            self.assertTrue(self.result('valentin-mode-workers')['ok'])
            tool = self.home / '.local/bin/agent-events'
            tool.unlink()
            result = self.result('valentin-mode-workers')
            self.assertFalse(result['ok'])
            self.assertIn('missing executable agent-events', result['detail'])
            self.assertIn('agent-events', result['fix'])
            tool.write_text('#!/bin/sh\n')
            tool.chmod(0o644)
            self.assertFalse(self.result('valentin-mode-workers')['ok'])
            tool.chmod(0o755)
            self.assertTrue(self.result('valentin-mode-workers')['ok'])

    def test_board_environment_token_and_file(self):
        self.env['HYPERTASKS_JWT_TOKEN'] = ' '
        self.assertFalse(self.result('board-login')['ok'])
        self.env['HYPERTASKS_JWT_TOKEN'] = 'agent-token'
        self.assertTrue(self.result('board-login')['ok'])
        del self.env['HYPERTASKS_JWT_TOKEN']
        path = self.put('worker-agent-token', '', home=True)
        self.env['HYPERTASK_AGENT_TOKEN_FILE'] = str(path)
        self.assertFalse(self.result('board-login')['ok'])
        path.write_text('agent-token')
        self.assertTrue(self.result('board-login')['ok'])
        path.unlink()
        self.assertFalse(self.result('board-login')['ok'])

    def test_plan_pick_subworker_passes_board_login_without_a_token(self):
        # VSTA-393: plan-pick subworkers have no Hypertask board identity by
        # design, so the readiness audit must not block them. An owner chat with
        # no token still fails, because it owns a board identity.
        self.configured()
        del self.env['HYPERTASKS_JWT_TOKEN']
        owner = self.result('board-login')
        self.assertFalse(owner['ok'], 'an owner chat still needs its own login')
        self.assertTrue(owner['fix'])
        self.env['PLAN_PICK_WORKER'] = '1'
        worker = self.result('board-login')
        self.assertTrue(worker['ok'])
        self.assertEqual(worker['detail'], 'Subworker (no board identity by design)')
        self.assertTrue(READY.check(self.repo, self.home, self.env)['ok'])
        self.env['PLAN_PICK_WORKER'] = '0'
        self.assertFalse(self.result('board-login')['ok'], 'only the exact worker flag counts')
        del self.env['PLAN_PICK_WORKER']
        self.assertFalse(self.result('board-login')['ok'])

    def test_board_tab_lookup_uses_selected_home(self):
        self.env['MULTIPROMPT_TAB'] = 'tab-123'
        names = self.put('.local/state/multiprompt/chat-names.json',
                         json.dumps({'tab-123': {'name': 'Readiness Agent'}}), home=True)
        token = self.put('.config/hypertask-agents/credentials/sessions/readiness-agent-agent-token', '', home=True)
        self.assertFalse(self.result('board-login')['ok'])
        token.write_text('agent-token')
        self.assertTrue(self.result('board-login')['ok'])
        names.write_text(json.dumps({'tab-123': {'name': 'Valentin Yeo'}}))
        self.put('.config/hypertask-agents/credentials/sessions/valentin-yeo-agent-token', 'owner-token', home=True)
        self.assertFalse(self.result('board-login')['ok'])

    def test_board_login_from_a_multibot_session_id(self):
        # VSTA-389: a plain Antigravity shell sets no token and no name, only its
        # Multibot session id; the store beside it names the chat's own login.
        self.put('.multibot/metadata.json',
                 json.dumps({'sessions': {'sess-1': {'title': 'Vstack Maintainer'}}}), home=True)
        token = self.put('.config/hypertask-agents/credentials/sessions/'
                         'vstack-maintainer-agent-token', '', home=True)
        self.env['MULTIBOT_SESSION_ID'] = 'sess-1'
        self.assertFalse(self.result('board-login')['ok'])
        token.write_text('agent-token')
        self.assertTrue(self.result('board-login')['ok'])
        self.put('.multibot/metadata.json', 'not json', home=True)
        self.assertFalse(self.result('board-login')['ok'])
        self.put('.multibot/metadata.json',
                 json.dumps({'sessions': {'sess-1': {'title': 'Valentin Yeo'}}}), home=True)
        self.put('.config/hypertask-agents/credentials/sessions/valentin-yeo-agent-token',
                 'owner-token', home=True)
        self.assertFalse(self.result('board-login')['ok'])

    def test_workers_version_and_permissions(self):
        self.configured()
        self.assertTrue(self.result('valentin-mode-workers')['ok'])
        for version in ('', 'count=0\nlatest=0\n', 'count=1\nlatest=2\n', 'count=oops\nlatest=2\n'):
            self.put('.local/state/vstack/skills/valentin-mode/VERSION', version, home=True)
            self.assertFalse(self.result('valentin-mode-workers')['ok'])
        self.put('.local/state/vstack/skills/valentin-mode/VERSION', 'count=3\nlatest=2\n', home=True)
        self.assertTrue(self.result('valentin-mode-workers')['ok'])
        (self.home / '.local/bin/plan-pick').chmod(0o644)
        self.assertFalse(self.result('valentin-mode-workers')['ok'])
        tool = self.put('alternate/plan-pick', '#!/bin/sh\n', home=True)
        tool.chmod(0o755)
        self.env['PATH'] = str(tool.parent)
        self.assertTrue(self.result('valentin-mode-workers')['ok'])
        (self.home / '.local/bin/agent-loop').unlink()
        result = self.result('valentin-mode-workers')
        self.assertFalse(result['ok'])
        self.assertIn('missing executable agent-loop', result['detail'])

    def test_workers_flag_pstack_session_hook_off_on_antigravity(self):
        self.configured()
        self.assertTrue(self.result('valentin-mode-workers')['ok'])
        sheet = self.put('.gemini/config/pstack-models.md', '# models\nsession hook: on\n', home=True)
        self.assertTrue(self.result('valentin-mode-workers')['ok'])
        sheet.write_text('# `session hook: off` disables routing\n  Session Hook: OFF  \n')
        result = self.result('valentin-mode-workers')
        self.assertFalse(result['ok'])
        self.assertIn('session hook: off', result['detail'])
        self.assertIn('session hook: on', result['fix'])

    def test_quiet_ok_success_and_failure(self):
        result = self.cli('--quiet-ok')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(len(result.stdout.splitlines()), 1)
        self.assertIn('/ship-ready', result.stdout)
        self.assertIn('board-login', result.stdout)
        self.configured()
        result = self.cli('--quiet-ok')
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, '', ''))

    def test_json_shape_and_status(self):
        for configured in (False, True):
            if configured:
                self.configured()
            result = self.cli('--json')
            data = json.loads(result.stdout)
            self.assertEqual(result.returncode, 0 if configured else 1)
            self.assertEqual(set(data), {'ok', 'lane', 'checks'})
            self.assertEqual(data['ok'], configured)
            self.assertEqual(data['lane'], 'fast' if configured else None)
            self.assertEqual(len(data['checks']), 6)
            for row in data['checks']:
                self.assertEqual(set(row), {'id', 'ok', 'detail', 'fix'})
                self.assertIsInstance(row['ok'], bool)
                for key in ('id', 'detail', 'fix'):
                    self.assertIsInstance(row[key], str)

    def test_default_repo_resolves_git_toplevel(self):
        self.configured()
        env = dict(self.env, PATH=os.defpath)
        subprocess.run(['git', 'init', '-q', str(self.repo)], env=env, check=True)
        nested = self.repo / 'nested'
        nested.mkdir()
        result = subprocess.run([os.sys.executable, str(COMMAND), '--json', '--home', str(self.home)],
                                env=env, cwd=nested, capture_output=True, text=True, timeout=2)
        self.assertTrue(json.loads(result.stdout)['ok'], result.stdout + result.stderr)

    def test_self_test_is_isolated(self):
        result = self.cli('--self-test')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('all 6 fail empty; all 6 pass configured', result.stdout)
        self.assertIn('fast-pr passes without cross-model verifier tooling', result.stdout)
        self.assertIn('invalid lanes fail', result.stdout)
        self.assertIn('fail verify', result.stdout)
        self.assertEqual(list(self.repo.iterdir()), [])
        self.assertEqual(list(self.home.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
