"""Context inventory and opt-in readiness gate; run the suite on hosted CI."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
AUDIT = ROOT / 'scripts/context-audit'
READY = ROOT / 'skills/ship-ready/ship-ready-check'
CHECK_IDS = ['lane', 'ci-release', 'verify', 'formal-verify', 'board-login', 'valentin-mode-workers']


class ContextAudit(unittest.TestCase):
    def cli(self, tool, *args, **kwargs):
        return subprocess.run([sys.executable, str(tool), *map(str, args)],
                              capture_output=True, text=True, timeout=2, **kwargs)

    def test_self_test(self):
        result = self.cli(AUDIT, '--self-test')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'context-audit self-test ok')
        self.assertTrue(os.access(AUDIT, os.X_OK))

    def test_vstack_is_lean_and_has_no_dead_paths(self):
        result = self.cli(AUDIT, '--repo', ROOT, '--strict', '--json')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        data = json.loads(result.stdout)
        self.assertTrue(data['ok'])
        self.assertEqual(data['findings'], [])
        self.assertEqual(data['repo'], str(ROOT))
        self.assertEqual(data['max_root_bytes'], 4096)
        self.assertEqual(data['total_files'], len(data['files']))
        self.assertEqual(data['total_bytes'], sum(row['bytes'] for row in data['files']))
        root = next(row for row in data['root_files'] if row['path'] == 'CLAUDE.md')
        self.assertLessEqual(root['bytes'], 4096)
        self.assertEqual(root['lines'], len((ROOT / 'CLAUDE.md').read_text().splitlines()))

    def test_strict_findings_and_inventory_exit_status(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp)
            for text, kind in [('x' * 4097, 'root-bloat'),
                               ('`scripts/does-not-exist`\n', 'dead-path')]:
                with self.subTest(kind=kind):
                    (repo / 'CLAUDE.md').write_text(text)
                    result = self.cli(AUDIT, '--repo', repo, '--strict', '--json')
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertFalse(json.loads(result.stdout)['ok'])
                    self.assertEqual([row['kind'] for row in json.loads(result.stdout)['findings']], [kind])
                    inventory = self.cli(AUDIT, '--repo', repo)
                    self.assertEqual(inventory.returncode, 0, inventory.stderr)
                    self.assertIn(kind, inventory.stdout)
                    self.assertNotIn('Traceback', result.stderr)

    def test_discovery_exclusions_fences_and_budget(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp)
            names = ['CLAUDE.md', 'AGENTS.md', 'README.md', '.cursor/rules/style.mdc',
                     '.github/review/guide.md', 'docs/a.md', 'playbooks/a.md',
                     'skills/a/SKILL.md', '.claude/skills/a/SKILL.md', '.agents/skills/a/SKILL.md']
            excluded = ['tests/fixtures/CLAUDE.md', 'docs/node_modules/a.md',
                        'docs/target/a.md', 'docs/dist/a.md', '.venv/README.md', '.git/README.md']
            for name in names + excluded:
                path = repo / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('# lean\n' if name in names else '`scripts/missing`\n')
            (repo / 'README.md').write_text('```md\n`scripts/missing`\n```\n'
                                           '~~~\n`hooks/missing`\n~~~\n'
                                           '`skills/<name>` `scripts/$NAME` `docs/...`\n')
            result = self.cli(AUDIT, '--repo', repo, '--strict', '--json')
            data = json.loads(result.stdout)
            self.assertEqual(result.returncode, 0, data)
            self.assertEqual({row['path'] for row in data['files']}, set(names))
            sizes = [row['bytes'] for row in data['files']]
            self.assertEqual(sizes, sorted(sizes, reverse=True))
            result = self.cli(AUDIT, '--repo', repo, '--strict', '--max-root-bytes', 2, '--json')
            self.assertEqual(result.returncode, 1)
            self.assertEqual({row['file'] for row in json.loads(result.stdout)['findings']},
                             {'CLAUDE.md', 'AGENTS.md'})

    def test_git_toplevel_from_nested_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp)
            env = {key: value for key, value in os.environ.items()
                   if key not in ('GIT_DIR', 'GIT_WORK_TREE')}
            subprocess.run(['git', 'init', '-q', str(repo)], check=True, env=env)
            (repo / 'docs').mkdir()
            result = self.cli(AUDIT, '--json', cwd=repo / 'docs', env=env)
            self.assertEqual(json.loads(result.stdout)['repo'], str(repo))

    def test_readiness_opt_in_preserves_five_checks(self):
        with tempfile.TemporaryDirectory() as temp:
            repo, home = Path(temp) / 'repo', Path(temp) / 'home'
            fixtures = {
                repo / '.ship-lane': 'fast\n',
                repo / '.verify-exempt': 'pure docs: no app\n',
                repo / '.formal-verify-exempt': 'pure docs: no stateful invariant\n',
                repo / '.github/workflows/release.yml': 'on: push\njobs:\n  release:\n'
                '    runs-on: ubuntu-latest\n    steps:\n      - run: release\n',
                home / '.local/state/vstack/skills/valentin-mode/VERSION': 'count=1\nlatest=1\n',
            }
            for path, text in fixtures.items():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
            for name in ('plan-pick', 'vps-state', 'agent-loop', 'board-check', 'agent-events'):
                path = home / '.local/bin' / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('#!/bin/sh\nexit 0\n')
                path.chmod(0o755)
            env = dict(os.environ, HOME=str(home), PATH=os.defpath, PLAN_PICK_WORKER='1')
            for bloated in (False, True):
                (repo / 'CLAUDE.md').write_text('x' * (4097 if bloated else 20))
                args = ('--repo', repo, '--home', home)
                for output in ((), ('--json',)):
                    result = self.cli(READY, *args, '--audit-context', *output, env=env)
                    self.assertEqual(result.returncode, int(bloated), result.stdout + result.stderr)
                    if output:
                        data = json.loads(result.stdout)
                        self.assertEqual([row['id'] for row in data['checks']], CHECK_IDS)
                        self.assertEqual(data['context_audit']['ok'], not bloated)
                default = self.cli(READY, *args, '--json', env=env)
                self.assertEqual(default.returncode, 0, default.stdout + default.stderr)
                self.assertNotIn('context_audit', json.loads(default.stdout))

    def test_workflow_wiring(self):
        for name in ('skills/valentin-mode/SKILL.md', 'skills/ship-ready/SKILL.md'):
            text = (ROOT / name).read_text()
            for phrase in ('~/.local/bin/context-audit', 'pre-registered blinded 3-condition ablation',
                           'full vs domain-only vs minimal root', 'transcript leak audit', 'separate judge'):
                self.assertIn(phrase, text)
        valentin = (ROOT / 'skills/valentin-mode/SKILL.md').read_text()
        self.assertIn('3 isolated replicates', valentin)
        self.assertIn('turn recurring failures into tests or lints, never new prose', valentin)
        self.assertIn('Context pruning and ablation', valentin.split('## Changing the rules')[1].split('## Skill index')[0])
        self.assertIn('ship-ready-check --audit-context', (ROOT / 'skills/ship-ready/SKILL.md').read_text())
        self.assertIn('link_one context-audit "$ROOT/scripts/context-audit" "$HOME/.local/bin"',
                      (ROOT / 'install').read_text())
        self.assertIn('`scripts/context-audit`, `tests/test_context_audit.py`', (ROOT / 'CLAUDE.md').read_text())


if __name__ == '__main__':
    unittest.main()
