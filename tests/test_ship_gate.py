"""Pushes and PRs wait for repo setup, except setup-only fixes."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / 'hooks/pacer-guard.py'
HARNESSES = ('codex', 'claude', 'agy')
REEK = 'Repo setup is red'


class ShipGate(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.home = self.base / 'home'
        self.home.mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def git(self, repo, *args):
        result = subprocess.run(['git', '-C', str(repo), '-c', 'user.email=t@example.com',
                                 '-c', 'user.name=t', *args],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def repo(self, files, upstream=False, name='repo'):
        """A repo with a base commit, then one commit of the given files."""
        repo = self.base / name
        repo.mkdir()
        (repo / 'app.py').write_text('base\n')
        self.git(repo, 'init', '-q', '-b', 'main')
        self.git(repo, 'add', '-A')
        self.git(repo, 'commit', '-qm', 'base')
        if upstream:
            remote = self.base / 'remote.git'
            subprocess.run(['git', 'init', '-q', '--bare', str(remote)], check=True, timeout=30)
            self.git(repo, 'remote', 'add', 'origin', str(remote))
            self.git(repo, 'push', '-q', '-u', 'origin', 'main')
        for name, content in files.items():
            path = repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        self.git(repo, 'add', '-A')
        self.git(repo, 'commit', '-qm', 'change')
        return repo

    def run_hook(self, command, harness, cwd=None):
        data = {'tool_input': {'command': command}}
        if cwd:
            data['cwd'] = str(cwd)
        env = {**os.environ, 'HOME': str(self.home)}
        for name in ('HYPERTASKS_JWT_TOKEN', 'MULTIBOT_SESSION_ID'):
            env.pop(name, None)
        return subprocess.run([sys.executable, str(HOOK), '--harness', harness],
                              input=json.dumps(data), env=env, capture_output=True,
                              text=True, timeout=60)

    def assert_blocked(self, command, cwd=None, ids=('lane', 'ci-release', 'verify')):
        for harness in HARNESSES:
            result = self.run_hook(command, harness, cwd)
            message = result.stdout + result.stderr
            if harness == 'agy':
                self.assertEqual(result.returncode, 0, message)
                verdict = json.loads(result.stdout)
                self.assertEqual(verdict['decision'], 'deny', message)
                message = verdict['reason']
            else:
                self.assertEqual(result.returncode, 2, message)
            self.assertIn(REEK, message)
            for name in ids:
                self.assertIn(name, message)

    def assert_allowed(self, command, cwd=None):
        for harness in HARNESSES:
            result = self.run_hook(command, harness, cwd)
            self.assertEqual(result.returncode, 0, result.stderr)
            if harness == 'agy':
                self.assertEqual(json.loads(result.stdout), {'decision': 'allow'}, result.stdout)
            else:
                self.assertEqual(result.stdout, '')

    def readiness(self, repo):
        done = subprocess.run([sys.executable, str(ROOT / 'skills/ship-ready/ship-ready-check'),
                               '--repo', str(repo), '--home', str(self.home), '--json'],
                              capture_output=True, text=True, timeout=60)
        return {row['id']: row['ok'] for row in json.loads(done.stdout)['checks']}

    def ready_repo(self, name='ready'):
        """A clone whose lane, ci-release and verify checks are green."""
        repo = self.repo({
            'app.py': 'feature\n',
            '.ship-lane': 'fast\n',
            '.github/workflows/release.yml':
                'on: push\njobs:\n  release:\n    runs-on: ubuntu-latest\n'
                '    timeout-minutes: 10\n    steps:\n      - run: smoke && release\n',
            '.claude/skills/verify/SKILL.md':
                '---\nname: verify\ndescription: Drive the app.\n---\n' + 'run the app\n' * 10,
        }, name=name)
        checks = self.readiness(repo)
        self.assertEqual([key for key in ('lane', 'ci-release', 'verify') if not checks[key]], [])
        return repo

    def test_cd_into_ready_clone_ships_from_an_unready_checkout(self):
        unready = self.repo({'app.py': 'feature\n'}, name='unready')
        ready = self.ready_repo()
        for command in (f'cd {ready} && git push',
                        f'cd {ready} && gh pr create --fill',
                        f"bash -lc 'cd {ready} && git push'",
                        f'cd {self.base} && git -C ready push'):
            with self.subTest(command=command):
                self.assert_allowed(command, cwd=unready)

    def test_cd_into_unready_clone_blocks_from_a_ready_checkout(self):
        ready = self.ready_repo()
        unready = self.repo({'app.py': 'feature\n'}, name='unready')
        for command in (f'cd {unready} && git push',
                        f'cd {unready} && gh pr create --fill',
                        f"bash -lc 'cd {unready} && git push'",
                        f'cd {self.base} && git -C unready push'):
            with self.subTest(command=command):
                self.assert_blocked(command, cwd=ready)

    def test_worktree_adding_setup_files_ships_from_an_unready_checkout(self):
        unready = self.repo({'app.py': 'feature\n'}, name='unready')
        worktree = self.base / 'setup-wt'
        self.git(unready, 'worktree', 'add', '-q', '-b', 'setup', str(worktree))
        (worktree / '.ship-lane').write_text('fast\n')
        self.git(worktree, 'add', '-A')
        self.git(worktree, 'commit', '-qm', 'lane')
        self.assert_allowed(f'cd {worktree} && git push', cwd=unready)
        self.assert_allowed(f'cd {self.base} && git -C setup-wt push', cwd=unready)
        (worktree / 'extra.py').write_text('work\n')
        self.git(worktree, 'add', '-A')
        self.git(worktree, 'commit', '-qm', 'real work')
        self.assert_blocked(f'cd {worktree} && git push', cwd=unready,
                            ids=('ci-release', 'verify'))

    def test_push_and_pr_blocked_while_setup_is_red(self):
        repo = self.repo({'app.py': 'feature\n'})
        self.assert_blocked('git push', cwd=repo)
        self.assert_blocked('gh pr create --fill', cwd=repo)
        self.assert_blocked(f'git -C {repo} push origin main')
        self.assert_blocked('env CI=1 timeout 60 git push', cwd=repo)

    def test_setup_only_commits_may_ship_while_red(self):
        self.assert_allowed('git push', cwd=self.repo({'.ship-lane': 'fast\n'}))
        self.temp.cleanup()
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.home = self.base / 'home'
        self.home.mkdir()
        self.assert_allowed('git push', cwd=self.repo(
            {'.claude/skills/verify/SKILL.md':
             '---\nname: verify\ndescription: Drive the app.\n---\n' + 'run the app\n' * 10}))

    def test_green_setup_ships_without_board_login(self):
        repo = self.repo({
            'app.py': 'feature\n',
            '.ship-lane': 'fast\n',
            '.github/workflows/release.yml':
                'on: push\njobs:\n  release:\n    runs-on: ubuntu-latest\n'
                '    timeout-minutes: 10\n    steps:\n      - run: smoke && release\n',
            '.claude/skills/verify/SKILL.md':
                '---\nname: verify\ndescription: Drive the app.\n---\n' + 'run the app\n' * 10,
        })
        checks = self.readiness(repo)
        self.assertEqual([name for name in ('lane', 'ci-release', 'verify') if not checks[name]], [])
        self.assertFalse(checks['board-login'])
        self.assert_allowed('git push', cwd=repo)
        self.assert_allowed('gh pr create --fill', cwd=repo)

    def test_branch_with_upstream_ships_its_whole_diff(self):
        repo = self.repo({'app.py': 'feature\n'}, upstream=True)
        self.assert_blocked('git push', cwd=repo)

    def test_non_shipping_commands_never_wait_on_setup(self):
        repo = self.repo({'app.py': 'feature\n'})
        for command in ('git status', 'git commit -m wip', 'git log --oneline', 'ls',
                        'cat app.py', 'gh api repos/o/r/pulls/123', 'echo git push',
                        "cat > notes.txt <<'EOF'\ngit push\nEOF"):
            with self.subTest(command=command):
                self.assert_allowed(command, cwd=repo)

    def test_non_repo_directory_fails_open(self):
        plain = self.base / 'plain'
        plain.mkdir()
        self.assert_allowed('git push', cwd=plain)
        self.assert_allowed('gh pr create --fill', cwd=plain)


if __name__ == '__main__':
    unittest.main()
