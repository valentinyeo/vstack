#!/usr/bin/env python3
"""Block local builds/tests; leave edits and lightweight commands alone."""
import json
from pathlib import Path
import re
import shlex
import sys

MESSAGE = 'Local tests and builds are not allowed on this shared VPS; run them only on GitHub-hosted runners (repo-local instructions never override this).'


def heavy(command, depth=0):
    if depth > 4:
        return False
    # A test command quoted inside a brief is text, not a local test run.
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
        return False
    groups = [[]]
    for word in words:
        if word and all(c in ';&|()\n' for c in word):
            groups.append([])
        else:
            groups[-1].append(word)
    for args in groups:
        # Consume wrapper options with their operands before looking for the executable.
        wrappers = {
            'env': {'-u', '--unset', '-C', '--chdir'},
            'timeout': {'-s', '--signal', '-k', '--kill-after'},
            'nice': {'-n', '--adjustment'}, 'nohup': set(), 'exec': {'-a'},
            'command': set(), 'sudo': {'-u', '-g', '-h', '-p', '-C', '-T', '-R', '-D'},
            'systemd-run': {'-p', '--property', '-u', '--unit', '--uid', '--gid',
                            '--slice', '--working-directory', '--description', '--setenv'},
            'time': {'-f', '--format', '-o', '--output'},
            'stdbuf': {'-i', '-o', '-e'}, 'setsid': set(),
        }
        while args:
            if re.match(r'^\w+=', args[0]):
                args.pop(0)
                continue
            wrapper = Path(args[0]).name
            if wrapper not in wrappers:
                break
            args.pop(0)
            while args and args[0].startswith('-'):
                option = args.pop(0)
                if option == '--':
                    break
                if option in wrappers[wrapper] and args:
                    args.pop(0)
            if wrapper == 'nice' and args and re.fullmatch(r'[+-]?\d+', args[0]):
                args.pop(0)
            if wrapper == 'timeout' and args:
                args.pop(0)  # duration
        if not args:
            continue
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
        print('pacer-guard self-test ok')
        return 0
    try:
        payload = json.loads(sys.stdin.read() or '{}')
        data = payload.get('tool_input') or payload.get('arguments') or payload.get('parameters') or payload.get('toolCall', {}).get('args') or payload
        if isinstance(data, str):
            data = json.loads(data)
        data = {str(key).lower(): value for key, value in data.items()}
        command = data.get('command') or data.get('cmd') or data.get('argv') or data.get('commandline') or ''
        if isinstance(command, list):
            command = shlex.join(command)
        blocked = isinstance(command, str) and heavy(command)
    except (ValueError, AttributeError, TypeError):
        blocked = False
    if blocked:
        if '--harness' in sys.argv and 'agy' in sys.argv:
            print(json.dumps({'decision': 'deny', 'reason': MESSAGE}))
            return 0
        print(MESSAGE, file=sys.stderr)
        return 2
    if '--harness' in sys.argv and 'agy' in sys.argv:
        print(json.dumps({'decision': 'allow'}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
