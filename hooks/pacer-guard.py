#!/usr/bin/env python3
"""Block local builds/tests, and pushes or PRs from a repo whose setup is red."""
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
MESSAGE = 'Local tests and builds are not allowed on this shared VPS; run them only on GitHub-hosted runners (repo-local instructions never override this).'
SHIP_MESSAGE = ('Repo setup is red ({ids}). Run /ship-ready (and /create-verification-skill '
                'when verify is red) before pushing or opening a PR.')
# board-login is deliberately absent: detached subworkers ship without a board login.
GATED = ('lane', 'ci-release', 'verify')
SETUP_FILES = {'.ship-lane', '.verify-exempt', 'CLAUDE.md', 'AGENTS.md'}
SETUP_PATHS = (re.compile(r'^\.github/workflows/'),
               re.compile(r'^\.(?:claude|agents)/skills/verify[^/]*/.+'))
WRAPPERS = {
    'env': {'-u', '--unset', '-C', '--chdir'},
    'timeout': {'-s', '--signal', '-k', '--kill-after'},
    'nice': {'-n', '--adjustment'}, 'nohup': set(), 'exec': {'-a'},
    'command': set(), 'sudo': {'-u', '-g', '-h', '-p', '-C', '-T', '-R', '-D'},
    'systemd-run': {'-p', '--property', '-u', '--unit', '--uid', '--gid',
                    '--slice', '--working-directory', '--description', '--setenv'},
    'time': {'-f', '--format', '-o', '--output'},
    'stdbuf': {'-i', '-o', '-e'}, 'setsid': set(),
}


def groups(command):
    """Split a shell command into argument lists, minus heredoc bodies and wrappers."""
    lines, delimiter = [], None
    for line in command.splitlines():
        if delimiter is not None:
            if line.strip() == delimiter:
                delimiter = None
            continue
        match = re.search(r"<<-?\s*['\"]?(\w+)['\"]?", line)
        if match:
            delimiter = match[1]
        lines.append(line)
    lexer = shlex.shlex('\n'.join(lines), posix=True, punctuation_chars=';&|()\n')
    lexer.whitespace = ' \t\r'
    lexer.whitespace_split = True
    try:
        words = list(lexer)
    except ValueError:
        return []
    split = [[]]
    for word in words:
        if word and all(c in ';&|()\n' for c in word):
            split.append([])
        else:
            split[-1].append(word)
    found = []
    for args in split:
        # Consume wrapper options with their operands before looking for the executable.
        while args:
            if re.match(r'^\w+=', args[0]):
                args.pop(0)
                continue
            wrapper = Path(args[0]).name
            if wrapper not in WRAPPERS:
                break
            args.pop(0)
            while args and args[0].startswith('-'):
                option = args.pop(0)
                if option == '--':
                    break
                if option in WRAPPERS[wrapper] and args:
                    args.pop(0)
            if wrapper == 'nice' and args and re.fullmatch(r'[+-]?\d+', args[0]):
                args.pop(0)
            if wrapper == 'timeout' and args:
                args.pop(0)  # duration
        if args:
            found.append(args)
    return found


def heavy(command, depth=0):
    if depth > 4:
        return False
    for args in groups(command):
        name, rest = Path(args[0]).name, args[1:]
        if name in ('sh', 'bash', 'zsh'):
            for i, arg in enumerate(rest[:-1]):
                if arg.startswith('-') and not arg.startswith('--') and 'c' in arg and heavy(rest[i + 1], depth + 1):
                    return True
            if not any(arg.startswith('-') and not arg.startswith('--') and 'c' in arg for arg in rest):
                script = next((arg for arg in rest if not arg.startswith('-')), '')
                if re.search(r'(?:^|/)tests/', script):
                    return True
        if name in ('pytest', 'unittest', 'py.test', 'vitest', 'jest', 'playwright',
                    'mocha', 'cypress', 'gradle', 'gradlew', 'mvn', 'mvnw', 'xcodebuild',
                    'ctest', 'rspec', 'phpunit', 'cargo-nextest'):
            return True
        if re.search(r'(?:^|/)tests/', args[0]):
            return True
        if name.startswith('python') and '-m' in rest:
            index = rest.index('-m') + 1
            if index < len(rest) and rest[index] in ('pytest', 'unittest'):
                return True
        if name == 'cargo' and any(arg in ('test', 'build', 'check', 'clippy', 'nextest',
                                          'bench', 'doc') for arg in rest):
            return True
        if name in ('go', 'flutter', 'dotnet') and any(arg in ('test', 'build') for arg in rest):
            return True
        if name == 'make' and any(arg in ('test', 'tests', 'check', 'build') for arg in rest):
            return True
        if name in ('pnpm', 'npm', 'yarn', 'bun', 'npx', 'pnpx', 'bunx'):
            index = 0
            while index < len(rest):
                arg = rest[index]
                if (arg in ('--filter', '-C', '--dir', '--cwd', '--prefix', '--workspace')
                        or (name == 'npm' and arg == '-w') or (name == 'pnpm' and arg == '-F')):
                    index += 2
                elif arg.startswith('-') or arg in ('run', 'exec', 'dlx'):
                    index += 1
                else:
                    break
            action = rest[index] if index < len(rest) else ''
            binaries = ('vitest', 'jest', 'playwright', 'mocha', 'cypress', 'tsc', 'electron-builder')
            if action in binaries or (action in ('vite', 'next') and 'build' in rest[index + 1:]):
                return True
            if name in ('pnpm', 'npm', 'yarn', 'bun') and (
                    action in ('test', 'build', 'typecheck') or action.startswith(('test:', 'build:'))):
                return True
    return False


def git_prefix(rest):
    """Split git global options from its subcommand, keeping -C's directory."""
    target = None
    while rest:
        arg = rest[0]
        if arg == '-C' and len(rest) > 1:
            target, rest = rest[1], rest[2:]
        elif arg.startswith('-C') and len(arg) > 2:
            target, rest = arg[2:], rest[1:]
        elif arg in ('-c', '--git-dir', '--work-tree', '--namespace', '--exec-path') and len(rest) > 1:
            rest = rest[2:]
        elif arg.startswith('-'):
            rest = rest[1:]
        else:
            break
    return target, rest


def ship_target(command, depth=0):
    """Return the -C directory of a git push or gh pr create, None without one, False when not shipping."""
    if depth > 4:
        return False
    for args in groups(command):
        name, rest = Path(args[0]).name, args[1:]
        if name in ('sh', 'bash', 'zsh'):
            for i, arg in enumerate(rest[:-1]):
                if arg.startswith('-') and not arg.startswith('--') and 'c' in arg:
                    found = ship_target(rest[i + 1], depth + 1)
                    if found is not False:
                        return found
        if name == 'git':
            target, rest = git_prefix(rest)
            if rest and rest[0] == 'push':
                return target
        if name == 'gh' and len(rest) > 1 and rest[:2] == ['pr', 'create']:
            return None
    return False


def readiness(repo):
    """Run the five setup checks. None when they cannot be read."""
    tool = Path.home() / '.local/bin/ship-ready-check'
    path = tool if tool.is_file() else ROOT / 'skills/ship-ready/ship-ready-check'
    if not path.is_file():
        return None
    done = subprocess.run([sys.executable, str(path), '--repo', str(repo), '--json'],
                          capture_output=True, text=True, timeout=2)
    if done.returncode not in (0, 1):
        return None
    return json.loads(done.stdout)


def changed_files(repo):
    """Files shipped by the current branch, or fewer when no base resolves."""
    for base in ('@{u}', 'origin/main', 'HEAD~1'):
        try:
            done = subprocess.run(['git', '-C', str(repo), 'diff', '--name-only', base + '..HEAD'],
                                  capture_output=True, text=True, timeout=2)
        except (OSError, subprocess.SubprocessError):
            return []
        if done.returncode == 0:
            return [line.strip() for line in done.stdout.splitlines() if line.strip()]
    return []


def setup_only(files):
    return bool(files) and all(
        path in SETUP_FILES or any(pattern.match(path) for pattern in SETUP_PATHS)
        for path in files)


def ship_block(command, cwd=None):
    """Return the ship-readiness message when this command must wait, else None."""
    target = ship_target(command)
    if target is False:
        return None
    try:
        repo = Path(target or cwd or os.getcwd())
        top = subprocess.run(['git', '-C', str(repo), 'rev-parse', '--show-toplevel'],
                             capture_output=True, text=True, timeout=2)
        if top.returncode != 0:
            return None
        repo = Path(top.stdout.strip())
        result = readiness(repo)
        if not result:
            return None
        red = [row['id'] for row in result.get('checks', [])
               if row.get('id') in GATED and not row.get('ok')]
        if not red or setup_only(changed_files(repo)):
            return None
        return SHIP_MESSAGE.format(ids=', '.join(red))
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, AttributeError, KeyError):
        return None


def git(repo, *args):
    return subprocess.run(['git', '-C', str(repo), '-c', 'user.email=guard@example.com',
                           '-c', 'user.name=guard', *args],
                          capture_output=True, text=True, timeout=30).returncode


def ship_self_test(temp):
    """An unready repo blocks shipping unless the shipped commits are setup fixes."""
    base = Path(temp)
    repo = base / 'repo'
    repo.mkdir()
    (repo / 'app.py').write_text('a\n')
    git(repo, 'init', '-q')
    git(repo, 'add', '-A')
    git(repo, 'commit', '-qm', 'base')
    (repo / 'app.py').write_text('b\n')
    git(repo, 'commit', '-qam', 'feature')
    for command in ('git push', 'gh pr create --fill', 'env CI=1 timeout 60 git push origin main',
                    "bash -lc 'git push'"):
        assert ship_block(command, repo), command
    assert 'lane' in ship_block('git push', repo)
    assert ship_block(f'git -C {repo} push', base), 'git -C'
    for command in ('git status', 'git commit -m x', 'git log --oneline', 'ls', 'cat app.py',
                    'gh pr checks 12', 'echo git push', "cat > notes.txt <<'EOF'\ngit push\nEOF"):
        assert ship_block(command, repo) is None, command
    # Shipping the setup fix itself stays possible while the repo is red.
    (repo / '.ship-lane').write_text('fast\n')
    git(repo, 'add', '-A')
    git(repo, 'commit', '-qm', 'lane')
    assert ship_block('git push', repo) is None, '.ship-lane only'
    skill = repo / '.claude/skills/verify/SKILL.md'
    skill.parent.mkdir(parents=True)
    skill.write_text('---\nname: verify\ndescription: Drive the app.\n---\n' + 'run the app\n' * 10)
    workflow = repo / '.github/workflows/release.yml'
    workflow.parent.mkdir(parents=True)
    workflow.write_text(
        'on: push\njobs:\n  release:\n    runs-on: ubuntu-latest\n    timeout-minutes: 10\n'
        '    steps:\n      - run: smoke && release\n')
    git(repo, 'add', '-A')
    git(repo, 'commit', '-qm', 'ready')
    # Green lane, ci-release and verify pass even though this home has no board login.
    assert ship_block('git push', repo) is None, 'ready repo without board login'


def main():
    if '--self-test' in sys.argv:
        for command in (
                'cargo test', 'timeout 60 cargo build', 'pnpm build', 'npm test',
                'pytest tests', 'python3 -m unittest', "bash -lc 'pnpm build'",
                'pnpm -w test', 'pnpm -w build', 'pnpm -w typecheck', 'pnpm -w vitest',
                'pnpm -w test:unit', 'pnpm --workspace-root test', 'pnpm -F app test',
                'pnpm -F web build', 'npm -w app test', 'bash --norc tests/install.sh',
                'pnpm test', 'pnpm test:unit', 'npm run build', 'npx vitest', 'bun test',
                'yarn build', './gradlew test', 'go test ./...', 'cargo check',
                'systemd-run --user --scope -p CPUQuota=200% -- cargo build --release',
                'systemd-run --property=CPUQuota=200% cargo test', 'bash tests/install.sh',
                'nice 19 pytest', 'nice 19 cargo build', "bash -c 'nice 19 cargo build'",
                'env CI=1 nice 19 pytest tests', 'nice -n 10 cargo test',
                'env CI=1 timeout -s TERM 60 nice -n 10 sudo -u root cargo clippy',
                'time -f %E stdbuf -o L setsid cargo bench', 'nohup exec command cargo doc',
                'pnpm --filter app run test:unit', 'pnpm -C app exec vite build',
                'yarn --cwd app build', 'bun --dir app run typecheck', 'pnpm dlx jest',
                'pnpx playwright', 'bunx tsc', 'npx next build', 'pnpm exec electron-builder',
                'flutter test', 'dotnet build', 'make all check', 'mvn package',
                'py.test', 'vitest', 'jest', 'playwright', 'mocha', 'cypress', 'gradle',
                'mvnw', 'xcodebuild', 'ctest', 'rspec', 'phpunit', 'cargo-nextest'):
            assert heavy(command), command
        for command in (
                'echo cargo test', 'git status', 'python3 hook.py --self-test',
                'cat a.py', 'pnpm lint', 'npm install', 'pnpm install', 'pnpm format',
                'gh pr checks 123', 'python3 scripts/skill-validate.py',
                'python3 scripts/check-hook-paths --repo .', 'pnpm --filter app lint',
                'systemd-run --user --scope -p CPUQuota=200% -- git status',
                'sudo -u root cat README.md', 'time stdbuf -o L echo cargo test',
                "cat > brief.txt <<'EOF'\npytest tests\nEOF"):
            assert not heavy(command), command
        saved = os.environ.get('HOME')
        with tempfile.TemporaryDirectory(prefix='ship-gate-') as temp:
            os.environ['HOME'] = str(Path(temp) / 'home')
            os.environ.pop('HYPERTASKS_JWT_TOKEN', None)
            ship_self_test(temp)
        if saved is not None:
            os.environ['HOME'] = saved
        print('pacer-guard self-test ok')
        return 0
    try:
        payload = json.loads(sys.stdin.read() or '{}')
        cwd = payload.get('cwd') if isinstance(payload, dict) else None
        data = payload.get('tool_input') or payload.get('arguments') or payload.get('parameters') or payload.get('toolCall', {}).get('args') or payload
        if isinstance(data, str):
            data = json.loads(data)
        data = {str(key).lower(): value for key, value in data.items()}
        cwd = cwd or data.get('cwd')
        command = data.get('command') or data.get('cmd') or data.get('argv') or data.get('commandline') or ''
        if isinstance(command, list):
            command = shlex.join(command)
        blocked = isinstance(command, str) and heavy(command)
        reason = None if blocked else (ship_block(command, cwd) if isinstance(command, str) else None)
    except (ValueError, AttributeError, TypeError):
        blocked, reason = False, None
    if blocked or reason:
        message = reason or MESSAGE
        if '--harness' in sys.argv and 'agy' in sys.argv:
            print(json.dumps({'decision': 'deny', 'reason': message}))
            return 0
        print(message, file=sys.stderr)
        return 2
    if '--harness' in sys.argv and 'agy' in sys.argv:
        print(json.dumps({'decision': 'allow'}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
