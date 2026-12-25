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
    '`--setenv="MULTIBOT_SESSION_ID=$MULTIBOT_SESSION_ID"` on `systemd-run`. Never launch workers '
    'through `nohup`, `setsid`, `tmux`, `screen`, non-detached `plan-pick --run`, or with '
    'MULTIBOT_SESSION_ID unset.'
)
HELP = {'--help', '-h'}
SHELLS = frozenset({'sh', 'bash', 'zsh'})
# Naming a tool to read, search or commit is not launching it.
QUIET = frozenset({'echo', 'printf', 'grep', 'egrep', 'fgrep', 'rg', 'cat', 'git', 'python3', 'python'})
WORKER_CLIS = frozenset({'plan-pick', 'token-ladder', 'launch-worker.sh', 'claude', 'codex',
                         'opencode', 'pi', 'cursor-agent'})
RUN_LAUNCHERS = frozenset({'plan-pick', 'token-ladder'})
DETACH_WRAPPERS = frozenset({'nohup', 'setsid'})
MULTIPLEXERS = frozenset({'tmux', 'screen'})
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


def prefix_session_state(args, index):
    """Return 'cleared', 'set', or 'unchanged' for MULTIBOT_SESSION_ID in args[:index]."""
    state = 'unchanged'
    pos = 0
    while pos < index:
        token = args[pos]
        if ASSIGNMENT.match(token):
            key, _, value = token.partition('=')
            if key == VISIBILITY_KEY:
                state = 'set' if value.strip() else 'cleared'
            pos += 1
            continue
        wrapper = Path(token).name
        pos += 1
        if wrapper != 'env':
            while pos < index and args[pos].startswith('-'):
                option = args[pos]
                pos += 1
                if option == '--':
                    break
                if option in WRAPPERS.get(wrapper, set()) and pos < index:
                    pos += 1
            if wrapper in ('timeout', 'nice', 'sudo') and pos < index and re.match(
                    r'^[+-]?[\d.]+[smhd]?$', args[pos]):
                pos += 1
            continue
        while pos < index:
            option = args[pos]
            if option == '--':
                pos += 1
                break
            if option in ('-i', '--ignore-environment', '-'):
                state = 'cleared'
                pos += 1
            elif option in ('-u', '--unset') and pos + 1 < index:
                if args[pos + 1] == VISIBILITY_KEY:
                    state = 'cleared'
                pos += 2
            elif option.startswith('--unset='):
                if option[len('--unset='):] == VISIBILITY_KEY:
                    state = 'cleared'
                pos += 1
            elif option.startswith('-u') and len(option) > 2:
                if option[2:] == VISIBILITY_KEY:
                    state = 'cleared'
                pos += 1
            elif option in WRAPPERS['env'] and pos + 1 < index:
                pos += 2
            elif option.startswith('-'):
                pos += 1
            else:
                break
    return state


def uses_detach_wrapper(args, index):
    """Whether any wrapper prefix before index is nohup or setsid."""
    return any(not ASSIGNMENT.match(arg) and Path(arg).name in DETACH_WRAPPERS
               for arg in args[:index])


def multiplexer_launches_worker(rest):
    """Whether tmux/screen arguments launch a worker CLI directly or via a quoted snippet."""
    for pos, arg in enumerate(rest):
        if arg.startswith('-'):
            continue
        if mentions_worker(rest[pos:]):
            return True
        if any(mentions_worker(group) for group in groups(arg)):
            return True
    return False


def non_detached_run(name, rest):
    """Whether plan-pick or token-ladder invokes --run without --detached."""
    return name in RUN_LAUNCHERS and '--run' in rest and '--detached' not in rest


def detached_worker_visibility_block(command, env=None, depth=0, session_unset=False):
    """Block worker launches inside a Multi Bot chat that hide the live subworker count."""
    if depth > 4 or not isinstance(command, str):
        return None
    env = os.environ if env is None else env
    if not str(env.get(VISIBILITY_KEY) or '').strip() or env.get('PLAN_PICK_WORKER') == '1':
        return None
    for args in groups(command):
        index = command_index(args)
        if index >= len(args):
            state = prefix_session_state(args, len(args))
            if state == 'cleared':
                session_unset = True
            elif state == 'set':
                session_unset = False
            continue
        name = Path(args[index]).name
        rest = args[index + 1:]
        if name == 'unset':
            if VISIBILITY_KEY in rest:
                session_unset = True
            continue
        if name == 'export':
            for item in rest:
                key, found, value = item.partition('=')
                if found and key == VISIBILITY_KEY:
                    session_unset = not value.strip()
            continue
        if name.lower() in QUIET or any(arg in HELP for arg in args[index:]):
            continue
        position = next((i for i, arg in enumerate(args) if Path(arg).name == 'systemd-run'), None)
        if position is not None:
            assigned, unit, payload = run_parts(args[position + 1:])
            if worker_launch(payload, unit) and not tagged(assigned):
                return VISIBILITY_MESSAGE
            continue
        state = prefix_session_state(args, index)
        missing_session = state == 'cleared' or (session_unset and state != 'set')
        if name in SHELLS:
            if uses_detach_wrapper(args, index) and mentions_worker(args):
                return VISIBILITY_MESSAGE
            script = shell_script(rest)
            if script and detached_worker_visibility_block(
                    script, env, depth + 1, session_unset=missing_session):
                return VISIBILITY_MESSAGE
            continue
        if name in MULTIPLEXERS:
            if multiplexer_launches_worker(rest):
                return VISIBILITY_MESSAGE
            continue
        if mentions_worker(args):
            if uses_detach_wrapper(args, index) or missing_session or non_detached_run(name, rest):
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
        'nohup ~/.local/bin/plan-pick --run --rung medium >/tmp/w.log 2>&1 &',
        'nohup ~/.local/bin/plan-pick --detached --run --rung medium &',
        'setsid /tmp/launch-worker.sh',
        "setsid -f bash -lc 'plan-pick --run'",
        "tmux new-session -d -s worker 'plan-pick --run'",
        "screen -dm bash -lc 'plan-pick --run'",
        '~/.local/bin/plan-pick --run --rung medium',
        '~/.local/bin/plan-pick --run --rung hard &',
        "bash -lc '~/.local/bin/plan-pick --run'",
        'env -u MULTIBOT_SESSION_ID ~/.local/bin/plan-pick --detached --run',
        'env --unset=MULTIBOT_SESSION_ID ~/.local/bin/plan-pick --detached --run',
        'env -i ~/.local/bin/plan-pick --detached --run',
        'MULTIBOT_SESSION_ID= ~/.local/bin/plan-pick --detached --run',
        'MULTIBOT_SESSION_ID= scripts/launch-worker.sh --label mbru-1',
        'unset MULTIBOT_SESSION_ID && ~/.local/bin/plan-pick --detached --run',
        "unset MULTIBOT_SESSION_ID; bash -lc 'plan-pick --detached --run'",
    )
    allowed = (
        '~/.local/bin/plan-pick --detached --run --rung medium',
        '~/.local/bin/plan-pick --plans',
        '~/.local/bin/plan-pick --rung hard',
        'scripts/launch-worker.sh --label mbru-1',
        'MULTIBOT_SESSION_ID=abc ~/.local/bin/plan-pick --detached --run',
        'env -i MULTIBOT_SESSION_ID=abc ~/.local/bin/plan-pick --detached --run',
        'env -u MULTIBOT_SESSION_ID multibotd sessions send abc hi && ~/.local/bin/plan-pick --detached --run',
        "systemd-run --user --no-block --unit=plan-pick-V1 --setenv=\"MULTIBOT_SESSION_ID=$MULTIBOT_SESSION_ID\" bash -lc 'plan-pick --run'",
        "systemd-run --user --no-block -E MULTIBOT_SESSION_ID=abc123 bash -lc '/b/plan-pick --run'",
        "systemd-run --user --no-block -EMULTIBOT_SESSION_ID=abc123 bash -lc 'plan-pick --run'",
        "systemd-run --user --no-block bash -lc 'env -u MULTIBOT_SESSION_ID multibotd sessions send hi'",
        'systemd-run --user --scope -- git status',
        'nohup git status >/tmp/g.log 2>&1 &',
        'tmux new-session -d -s shell',
        'echo systemd-run --user --no-block plan-pick --run',
        'echo plan-pick --run',
        'systemd-run --user --no-block --help',
        '~/.local/bin/plan-pick --run --help',
        "cat > brief.txt <<'EOF'\nsystemd-run --user plan-pick --run\nplan-pick --run\nEOF",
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
