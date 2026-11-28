#!/usr/bin/env python3
"""Block heavy local builds/tests; leave edits and lightweight commands alone."""
import json
from pathlib import Path
import re
import shlex
import sys

MESSAGE = 'Heavy builds/tests run on GitHub-hosted runners, not the shared VPS.'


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
        # Wrappers and environment assignments do not change which program runs.
        while args and (re.match(r'^\w+=', args[0]) or Path(args[0]).name in
                        ('env', 'timeout', 'nice', 'nohup', 'exec', 'command', 'sudo')
                        or args[0].startswith('-') or re.fullmatch(r'\d+[smh]?', args[0])):
            args.pop(0)
        if not args:
            continue
        name, rest = Path(args[0]).name, args[1:]
        if name in ('sh', 'bash', 'zsh'):
            for i, arg in enumerate(rest[:-1]):
                if arg.startswith('-') and 'c' in arg and heavy(rest[i + 1], depth + 1):
                    return True
        if name in ('pytest', 'unittest', 'py.test'):
            return True
        if name.startswith('python') and '-m' in rest:
            index = rest.index('-m') + 1
            if index < len(rest) and rest[index] in ('pytest', 'unittest'):
                return True
        if name == 'cargo' and any(arg in ('test', 'build') for arg in rest):
            return True
        if name in ('pnpm', 'npm'):
            action = next((arg for arg in rest if not arg.startswith('-') and arg != 'run'), '')
            if (name, action) in (('pnpm', 'build'), ('npm', 'test')):
                return True
    return False


def main():
    if '--self-test' in sys.argv:
        for command in ('cargo test', 'timeout 60 cargo build', 'pnpm build', 'npm test',
                        'pytest tests', 'python3 -m unittest', "bash -lc 'pnpm build'"):
            assert heavy(command), command
        for command in ('echo cargo test', 'git status', 'python3 hook.py --self-test',
                        'cat a.py', 'pnpm lint', 'npm install'):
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
    return 0


if __name__ == '__main__':
    sys.exit(main())
