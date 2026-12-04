#!/usr/bin/env python3
"""Bounded exhaustive checks of real loop transitions and shell guard decisions."""
import contextlib
import importlib.machinery
import importlib.util
import io
import itertools
import json
from pathlib import Path
import shlex
import subprocess
import sys
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]


def load(name, relative):
    loader = importlib.machinery.SourceFileLoader(name, str(ROOT / relative))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(module)
    return module


def loop_states():
    loop = load('formal_loop', 'scripts/agent-loop')
    files = {}

    class MemoryPath:
        def __init__(self, name=''):
            self.name = name

        def __truediv__(self, name):
            return MemoryPath(name)

        def read_text(self):
            return files[self.name]

        def unlink(self, missing_ok=False):
            files.pop(self.name, None)

    loop.state_dir = MemoryPath
    loop.unit_paths = lambda name: (MemoryPath('timer'), MemoryPath('service'))
    loop.write_atomic = lambda path, text: files.__setitem__(path.name, text)
    loop.multibot_bin = lambda: 'fake-multibotd'
    args = SimpleNamespace(name='loop', dry_run=False)
    count = 0
    for cooldown, once in itertools.product(range(3), (False, True)):
        # Age is saturated at cooldown; larger ages have identical transitions.
        pending = [(True, cooldown, False), (True, 0, True)]
        seen = set()
        while pending:
            active, age, recorded = state = pending.pop()
            if state in seen:
                continue
            seen.add(state)
            for delta, idle, code, send_fail, dry in itertools.product(
                    range(3), (False, True), (0, 1, 2), (False, True), (False, True)):
                if not active:
                    continue  # Removed timers have no future tick.
                last = 10 - age if recorded else 0
                now = 10 + delta
                files.clear()
                files.update({'loop.json': json.dumps(dict(
                    session='chat', check='check', prompt='wake', systemd=False,
                    cooldown=cooldown, once=once, last_wake_at=last)),
                    'timer': '', 'service': ''})
                sends = []

                def run(argv, **kwargs):
                    if argv[0] == '/bin/bash':
                        return SimpleNamespace(returncode=code, stdout='')
                    sends.append(argv)
                    if send_fail:
                        raise subprocess.SubprocessError('bounded send failure')
                    return SimpleNamespace(returncode=0)

                loop.subprocess = SimpleNamespace(run=run, SubprocessError=subprocess.SubprocessError)
                loop.time = SimpleNamespace(time=lambda: now)
                loop.session_status = lambda *unused: 'idle' if idle else 'busy'
                args.dry_run = dry
                with contextlib.redirect_stdout(io.StringIO()):
                    assert loop.tick(args) == 0
                recovered = once and recorded
                wake = not recovered and idle and code == 0 and now - last >= cooldown and not dry
                assert len(sends) == int(wake), (cooldown, once, state, delta, idle, code, dry)
                removed = recovered or (once and wake)
                assert ('loop.json' not in files) == removed
                assert ('timer' not in files and 'service' not in files) == removed
                if removed:
                    successor = (False, 0, False)
                else:
                    saved = json.loads(files['loop.json'])['last_wake_at']
                    assert saved == (now if wake else last)
                    successor = (True, min(cooldown, now - saved), recorded or wake)
                pending.append(successor)
                count += 1
    return count


def guard_states():
    guard = load('formal_guard', 'hooks/pacer-guard.py')
    wrappers = (lambda cmd: 'env CI=1 ' + cmd,
                lambda cmd: 'timeout -s TERM 2 ' + cmd,
                lambda cmd: 'nice -n 10 ' + cmd,
                lambda cmd: 'sudo -u nobody ' + cmd,
                lambda cmd: 'bash -c ' + shlex.quote(cmd))
    count = 0
    saved_argv, saved_stdin = sys.argv, sys.stdin
    try:
        # Every ordered wrapper sequence of length 0..2, including repetitions.
        for depth in range(3):
            for chain in itertools.product(wrappers, repeat=depth):
                for banned in ('pytest', 'cargo test', 'vercel build', 'python3 -c "import unittest"'):
                    command = banned
                    for wrap in chain:
                        command = wrap(command)
                    for harness in ('claude', 'codex', 'agy'):
                        payload = ({'tool_name': 'Bash', 'tool_input': {'command': command}}
                                   if harness == 'claude' else
                                   {'tool_name': 'exec_command', 'arguments': {'cmd': command}}
                                   if harness == 'codex' else
                                   {'toolCall': {'name': 'run_command', 'args': {'CommandLine': command}}})
                        sys.argv = ['pacer-guard.py', '--harness', harness]
                        sys.stdin = io.StringIO(json.dumps(payload))
                        out, err = io.StringIO(), io.StringIO()
                        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                            status = guard.main()
                        if harness == 'agy':
                            assert status == 0 and json.loads(out.getvalue())['decision'] == 'deny', command
                            reason = json.loads(out.getvalue())['reason']
                        else:
                            assert status == 2, (harness, command, out.getvalue(), err.getvalue())
                            reason = err.getvalue()
                        assert (guard.VERCEL_MESSAGE if banned == 'vercel build' else guard.MESSAGE) in reason
                        count += 1
    finally:
        sys.argv, sys.stdin = saved_argv, saved_stdin
    return count


if __name__ == '__main__':
    print(f'PASS: {loop_states()} loop transitions; {guard_states()} cross-harness guard states')
