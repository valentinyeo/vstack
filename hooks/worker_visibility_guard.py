#!/usr/bin/env python3
"""Detached workers must carry MULTIBOT_SESSION_ID so Multi Bot shows the live subworker count.

Valentin, 2026-12-03 (VSTA-415): the robot face and live subworker count in Multi Bot only appear
when a detached worker process inherits MULTIBOT_SESSION_ID (and PLAN_PICK_WORKER=1, which keeps
token-ladder's runner.rs from dropping it). Prose in the skill did not stop chats from hand-rolling
`systemd-run --user --no-block plan-pick ...`, so this guard blocks that launch inside a Multi Bot
chat. Shells outside Multi Bot, and processes already running as a worker, are untouched.

worker_visibility_guard.py --self-test
"""
import os
from pathlib import Path
import re
import shlex
import sys

VISIBILITY_MESSAGE = (
    'Worker visibility guard: detached workers must carry MULTIBOT_SESSION_ID so Multi Bot shows the '
    'live subworker count on this chat. Use `~/.local/bin/plan-pick --detached --run ...` (it sets '
    'MULTIBOT_SESSION_ID and PLAN_PICK_WORKER=1 automatically), or pass '
    '`--setenv="MULTIBOT_SESSION_ID=$MULTIBOT_SESSION_ID"` on `systemd-run`.'
)
HELP = {'--help', '-h'}
SHELLS = frozenset({'sh', 'bash', 'zsh'})
# Naming a tool to read, search or commit is not launching it.
QUIET = frozenset({'echo', 'printf', 'grep', 'egrep', 'fgrep', 'rg', 'cat', 'git', 'python3', 'python'})
WORKER_CLIS = frozenset({'plan-pick', 'token-ladder', 'launch-worker.sh', 'claude', 'codex',
                         'opencode', 'pi'})
WRAPPERS = {
    'env': {'-u', '--unset', '-C', '--chdir'},
    'timeout': {'-s', '--signal', '-k', '--kill-after'},
    'nice': {'-n', '--adjustment'}, 'nohup': set(), 'exec': {'-a'}, 'command': set(),
    'sudo': {'-u', '-g', '-h', '-p', '-C', '-T', '-R', '-D'}, 'setsid': set(),
}
# systemd-run options that take a separate value, so the value is not mistaken for the payload.
SYSTEMD_VALUES = frozenset({
    '-p', '--property', '--uid', '--gid', '--slice', '--working-directory', '--description',
    '--machine', '--service-type', '--nice', '--on-active', '--on-boot', '--timer-property',
    '--path-property', '--socket-property', '--unit-path',
})
VISIBILITY_KEY = 'MULTIBOT_SESSION_ID'
ASSIGNMENT = re.compile(r'^\w+=')


def groups(command):
    """Split a shell command into argument lists, minus heredoc bodies."""
    lines, delimiter = [], None
    for line in command.splitlines():
        if delimiter is not None:
            delimiter = None if line.strip() == delimiter else delimiter
            continue
        found = re.search(r"<<-?\s*['\"]?(\w+)['\"]?", line)
        if found:
            delimiter = found[1]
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
        split.append([]) if word and all(c in ';&|()\n' for c in word) else split[-1].append(word)
    return [args for args in split if args]


def command_index(args):
    """Index of the real command in a group, skipping VAR=value and wrapper prefixes."""
    index = 0
    while index < len(args):
        if ASSIGNMENT.match(args[index]):
            index += 1
            continue
        wrapper = Path(args[index]).name
        if wrapper not in WRAPPERS:
            break
        index += 1
        while index < len(args) and args[index].startswith('-'):
            option = args[index]
            index += 1
            if option == '--':
                break
            if option in WRAPPERS[wrapper] and index < len(args):
                index += 1
        if wrapper in ('timeout', 'nice', 'sudo') and index < len(args) and re.match(
                r'^[+-]?[\d.]+[smhd]?$', args[index]):
            index += 1
    return index


def shell_script(args):
    """The script a shell runs through -c, or None."""
    for position, arg in enumerate(args[:-1]):
        if arg.startswith('-') and not arg.startswith('--') and 'c' in arg:
            return args[position + 1]
    return None


def run_parts(args):
    """(setenv assignments, unit name, payload words) for the words after systemd-run."""
    assigned, unit, payload, index = [], '', [], 0
    while index < len(args):
        arg, index = args[index], index + 1
        if arg == '--':
            payload = args[index:]
            break
        if arg in ('--setenv', '-E'):
            assigned.append(args[index] if index < len(args) else '')
            index += 1
        elif arg.startswith('--setenv='):
            assigned.append(arg[len('--setenv='):])
        elif arg.startswith('-E') and len(arg) > 2:
            assigned.append(arg[2:])
        elif arg in ('--unit', '-u'):
            unit = args[index] if index < len(args) else ''
            index += 1
        elif arg.startswith('--unit='):
            unit = arg[len('--unit='):]
        elif arg in SYSTEMD_VALUES:
            index += 1
        elif not arg.startswith('-'):
            payload, index = args[index - 1:], len(args)
    return assigned, unit, payload


def tagged(assigned):
    """Whether a setenv flag carries a non-empty MULTIBOT_SESSION_ID."""
    pairs = [item.partition('=') for item in assigned]
    return any(found and key.strip() == VISIBILITY_KEY and value.strip()
               for key, found, value in pairs)


def mentions_worker(args, depth=0):
    """Whether these words invoke a worker CLI, looking inside shell -c snippets."""
    if depth > 4 or not args:
        return False
    index = command_index(args)
    if index >= len(args):
        return False
    name = Path(args[index]).name
    rest = args[index + 1:]
    if name in SHELLS:
        script = shell_script(rest)
        if not script:
            return False
        return any(mentions_worker(group, depth + 1) for group in groups(script))
    if name.lower() in QUIET or any(arg in HELP for arg in rest):
        return False
    return name in WORKER_CLIS


def worker_launch(payload, unit):
    """Whether a systemd-run call starts a worker, by payload or by unit name."""
    low = unit.lower()
    return low.startswith('plan-pick') or 'worker' in low or mentions_worker(payload)


def detached_worker_visibility_block(command, env=None, depth=0):
    """Block a systemd-run worker launch that would hide the Multi Bot subworker count."""
    if depth > 4 or not isinstance(command, str):
        return None
    env = os.environ if env is None else env
    if not str(env.get(VISIBILITY_KEY) or '').strip() or env.get('PLAN_PICK_WORKER') == '1':
        return None
    for args in groups(command):
        index = command_index(args)
        name = Path(args[index]).name if index < len(args) else ''
        if name.lower() in QUIET or any(arg in HELP for arg in args[index:]):
            continue
        position = next((i for i, arg in enumerate(args) if Path(arg).name == 'systemd-run'), None)
        if position is None:
            script = shell_script(args[index + 1:]) if name in SHELLS else None
            if script and detached_worker_visibility_block(script, env, depth + 1):
                return VISIBILITY_MESSAGE
            continue
        assigned, unit, payload = run_parts(args[position + 1:])
        if worker_launch(payload, unit) and not tagged(assigned):
            return VISIBILITY_MESSAGE
    return None


def self_test():
    inside = {VISIBILITY_KEY: 'session-1'}
    blocked = (
        "systemd-run --user --no-block bash -lc 'plan-pick --run'",
        "systemd-run --user --no-block --unit=plan-pick-1 bash -lc '/b/plan-pick --run'",
        "systemd-run --user --no-block --setenv=MULTIBOT_SESSION_ID= bash -lc 'plan-pick --run'",
        'systemd-run --user --no-block /tmp/launch-worker.sh',
        'systemd-run --user --no-block --unit=mb-worker-1 token-ladder --run',
        "cd /tmp/app && systemd-run --user --no-block bash -c 'codex exec hi'",
        'systemd-run --user --no-block env CI=1 claude -p hi',
        "bash -c 'systemd-run --user --no-block plan-pick --run'",
        "systemd-run --user --no-block bash -lc 'cd /tmp/w || exit 1\n~/.local/bin/plan-pick --run'",
        "systemd-run --user --no-block bash -lc 'cd /tmp/w && timeout 1200 ~/.local/bin/plan-pick --run'",
    )
    allowed = (
        '~/.local/bin/plan-pick --detached --run --rung medium',
        "systemd-run --user --no-block --unit=plan-pick-V1 --setenv=\"MULTIBOT_SESSION_ID=$MULTIBOT_SESSION_ID\" bash -lc 'plan-pick --run'",
        "systemd-run --user --no-block -E MULTIBOT_SESSION_ID=abc123 bash -lc '/b/plan-pick --run'",
        "systemd-run --user --no-block -EMULTIBOT_SESSION_ID=abc123 bash -lc 'plan-pick --run'",
        "systemd-run --user --no-block bash -lc 'env -u MULTIBOT_SESSION_ID multibotd sessions send hi'",
        'systemd-run --user --scope -- git status',
        'echo systemd-run --user --no-block plan-pick --run',
        'systemd-run --user --no-block --help',
        "cat > brief.txt <<'EOF'\nsystemd-run --user plan-pick --run\nEOF",
        'git log --oneline plan-pick',
    )
    bad = []
    for command in blocked:
        if detached_worker_visibility_block(command, dict(inside)) != VISIBILITY_MESSAGE:
            bad.append(f'passed: {command!r}')
        for outside in ({}, {**inside, 'PLAN_PICK_WORKER': '1'}):
            if detached_worker_visibility_block(command, outside):
                bad.append(f'blocked outside an owner chat: {command!r}')
    for command in allowed:
        for scope in (inside, {}):
            if detached_worker_visibility_block(command, dict(scope)):
                bad.append(f'blocked: {command!r}')
    print('worker_visibility_guard self-test ok' if not bad
          else f'worker_visibility_guard self-test FAILED {bad}')
    return 1 if bad else 0


def main():
    if '--self-test' in sys.argv:
        return self_test()
    return 0


if __name__ == '__main__':
    sys.exit(main())
