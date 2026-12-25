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

NOW = 1_000_000
SESSION = 'chat'
PROMPT = 'wake'
OUTPUT = 'check says go'
STDERR = 'check exploded'
TIMEOUT_STDERR = 'check hung'
DETAIL = {2: f'exit 2: {STDERR}', 'timeout': f'timeout after 60s: {TIMEOUT_STDERR}'}
FILES = {}


def load(name, relative):
    loader = importlib.machinery.SourceFileLoader(name, str(ROOT / relative))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(module)
    return module


class MemoryPath:
    """The state file and the unit pair, held in one dict instead of on disk."""

    def __init__(self, name=''):
        self.name = name

    def __truediv__(self, name):
        return MemoryPath(name)

    def read_text(self):
        return FILES[self.name]

    def unlink(self, missing_ok=False):
        FILES.pop(self.name, None)


class CheckTimeout(subprocess.SubprocessError):
    """What subprocess.TimeoutExpired looks like to run_check."""

    timeout = 60
    stderr = TIMEOUT_STDERR


def load_loop():
    loop = load('formal_loop', 'scripts/agent-loop')
    loop.state_dir = MemoryPath
    loop.unit_paths = lambda name: (MemoryPath('timer'), MemoryPath('service'))
    loop.write_atomic = lambda path, text: FILES.__setitem__(path.name, text)
    loop.multibot_bin = lambda: 'fake-multibotd'
    loop.time = SimpleNamespace(time=lambda: NOW)
    return loop


def run_tick(loop, config, code, idle, send_fail, dry_run):
    """Drive the real tick once and report what it did to files, chat and stdout."""
    FILES.clear()
    before = json.dumps(config, sort_keys=True) + '\n'
    FILES.update({'loop.json': before, 'timer': '', 'service': ''})
    sends = []

    def run(argv, **kwargs):
        if argv[0] == '/bin/bash':
            if code == 'timeout':
                raise CheckTimeout()
            return SimpleNamespace(returncode=code, stdout=OUTPUT if code == 0 else '',
                                   stderr=STDERR if code == 2 else '')
        sends.append((argv[3], argv[4]))
        if send_fail:
            raise subprocess.SubprocessError('bounded send failure')
        return SimpleNamespace(returncode=0)

    loop.subprocess = SimpleNamespace(run=run, SubprocessError=subprocess.SubprocessError)
    loop.session_status = lambda *unused: 'idle' if idle else 'busy'
    printed = io.StringIO()
    with contextlib.redirect_stdout(printed):
        assert loop.tick(SimpleNamespace(name='loop', dry_run=dry_run)) == 0
    removed = 'loop.json' not in FILES
    assert ('timer' not in FILES and 'service' not in FILES) == removed, 'units must follow state'
    if dry_run and not removed:
        assert FILES['loop.json'] == before, 'a dry tick must not write state'
    return {
        'removed': removed,
        'state': None if removed else json.loads(FILES['loop.json']),
        'sends': [message for _session, message in sends],
        'printed': '\n'.join(line for line in printed.getvalue().splitlines()
                              if not line.startswith('agent-loop loop: skipped')),
    }


def expected(config, code, idle, dry_run, detail):
    """Independent model of one tick. Any divergence from the real code is a counterexample."""
    want = model(config, code, idle, dry_run, detail)
    if dry_run and not want['removed']:
        # A dry tick never writes, so the file keeps whatever it held before.
        want['state'] = dict(config)
    return want


def model(config, code, idle, dry_run, detail):
    once = config['once']
    cooldown = config.get('cooldown', 0)
    threshold = int(config.get('error_threshold', 2))
    max_silent = int(config.get('max_silent', 0 if once else 21600))
    errors = int(config.get('consecutive_errors', 0))
    armed = config.get('armed_at', 0)
    wake = config.get('last_wake_at', 0)
    alert = config.get('last_alert_at', 0)
    after = dict(config)
    would_wake = lambda message: f'WOULD WAKE {SESSION}: {message}'
    recent = max(wake, alert)
    if once and wake > 0:
        return {'removed': True, 'state': None, 'sends': [], 'printed': ''}
    if not idle:
        return {'removed': False, 'state': after, 'sends': [], 'printed': ''}
    if code == 0:
        had_error = bool(errors) or 'last_error' in config
        after['consecutive_errors'] = 0
        after.pop('last_error', None)
        if NOW - wake < cooldown:
            return {'removed': False, 'state': after, 'sends': [], 'printed': ''}
        last_activity = max(armed, wake, alert)
        silent_due = max_silent > 0 and last_activity > 0 and NOW - last_activity >= max_silent
        if (not once and not config.get('repeat')
                and config.get('last_wake_output') == OUTPUT
                and not silent_due):
            return {'removed': False, 'state': after if had_error else dict(config),
                    'sends': [], 'printed': ''}
        message = PROMPT + (f'\n\n{OUTPUT}' if OUTPUT else '')
        if dry_run:
            return {'removed': False, 'state': after, 'sends': [], 'printed': would_wake(message)}
        after['last_wake_at'] = NOW
        if not once:
            after['last_wake_output'] = OUTPUT
        return {'removed': once, 'state': None if once else after, 'sends': [message],
                'printed': ''}
    if code in DETAIL:
        hits = errors + 1
        after['consecutive_errors'] = hits
        after['last_error'] = detail
        message = (f'[agent-loop error] loop check failed {hits} times in a row ({detail}). '
                   'Fix or stop this loop before it stalls.')
        if threshold <= 0 or hits < threshold or NOW - recent < cooldown:
            return {'removed': False, 'state': after, 'sends': [], 'printed': ''}
        if dry_run:
            return {'removed': False, 'state': after, 'sends': [], 'printed': would_wake(message)}
        after['last_alert_at'] = NOW
        after['consecutive_errors'] = 0
        return {'removed': False, 'state': after, 'sends': [message], 'printed': ''}
    unchanged = dict(config)
    had_output = 'last_wake_output' in config
    changed = bool(errors) or had_output
    after['consecutive_errors'] = 0
    after.pop('last_wake_output', None)
    last_activity = max(armed, wake, alert)
    if last_activity == 0:
        after['armed_at'] = NOW
        return {'removed': False, 'state': after, 'sends': [], 'printed': ''}
    silent = NOW - last_activity
    if not (max_silent > 0 and silent >= max_silent and NOW - recent >= cooldown):
        # A reset strike count or cleared output is only worth a write when state changed.
        return {'removed': False, 'state': after if changed else unchanged, 'sends': [],
                'printed': ''}
    message = (f'[agent-loop stale] loop has been silent for {silent / 3600:.1f}h '
               '(check keeps returning exit 1). Inspect your loop state or check script to make '
               'sure you are not stalled.')
    if dry_run:
        return {'removed': False, 'state': after, 'sends': [], 'printed': would_wake(message)}
    after['last_alert_at'] = NOW
    return {'removed': False, 'state': after, 'sends': [message], 'printed': ''}


def assert_invariants(config, code, idle, dry, got):
    """The named properties this model exists to prove, read off the real tick's output."""
    where = (config, code, idle, dry)
    once = config['once']
    repeat = bool(config.get('repeat'))
    cooldown = config.get('cooldown', 0)
    threshold = int(config.get('error_threshold', 2))
    errors = int(config.get('consecutive_errors', 0))
    max_silent = int(config.get('max_silent', 0 if once else 21600))
    wake = config.get('last_wake_at', 0)
    state = got['state'] or {}
    recovered = once and wake > 0
    last_activity = max(config.get('armed_at', 0), wake, config.get('last_alert_at', 0))
    silent_due = max_silent > 0 and last_activity > 0 and NOW - last_activity >= max_silent
    suppressed = (not once and not repeat
                  and config.get('last_wake_output') == OUTPUT
                  and not silent_due)
    if dry:
        assert not got['sends'], ('a dry tick never sends', where)
        assert got['removed'] or got['state'] == config, ('a dry tick never writes', where)
    if code == 0 and suppressed:
        assert not got['sends'], ('identical stdout never wakes a recurring loop', where)
    if dry and code == 0 and suppressed:
        assert got['printed'] == '', ('a dry suppressed duplicate prints nothing', where)
    if not idle:
        assert not got['sends'], ('a busy chat is never woken', where)
        assert got['removed'] == recovered, ('a busy chat stays armed unless recovering', where)
    for message in got['sends']:
        if code == 0:
            assert message.startswith(PROMPT), ('a normal wake carries the prompt', where)
        elif code == 1:
            assert message.startswith('[agent-loop stale]'), where
            assert max_silent > 0, ('exit 1 wakes only inside a silent window', where)
            assert state.get('last_alert_at') == NOW, where
        else:
            assert message.startswith('[agent-loop error]'), where
            assert not got['removed'], ('an alert never disarms --once', where)
            assert state.get('last_alert_at') == NOW, where
            assert state.get('last_wake_at', 0) == wake, ('an alert is not a wake', where)
            assert state.get('consecutive_errors', 0) == 0, ('an alert resets the strikes', where)
    if code == 0 and got['sends']:
        assert got['removed'] == once, ('a normal wake disarms --once', where)
        if not once:
            assert state.get('last_wake_output') == OUTPUT, ('a recurring wake records its output', where)
    if code == 1 and idle and not dry:
        assert 'last_wake_output' not in state, ('exit 1 clears last_wake_output', where)
    if code == 1 and idle and not dry and not got['sends']:
        assert state.get('consecutive_errors', 0) == 0, ('exit 1 clears the strikes', where)
    if (code == 0 and idle and not dry and not once and repeat
            and NOW - wake >= cooldown):
        assert len(got['sends']) == 1, ('repeat opts out of wake dedupe', where)
    if (code == 0 and idle and not dry and not once
            and config.get('last_wake_output') == OUTPUT
            and silent_due and NOW - wake >= cooldown):
        assert len(got['sends']) == 1, ('max_silent wakes even on identical stdout', where)
    if code in DETAIL and idle and not dry and not got['sends'] and not recovered:
        recent = max(wake, config.get('last_alert_at', 0))
        quiet = (threshold <= 0 or errors + 1 < threshold
                 or NOW - recent < config.get('cooldown', 0))
        assert quiet, ('a crash stays quiet only below the threshold or inside cooldown', where)


def explore(loop, config):
    """Every check outcome, chat state, send outcome and dry-run flag against one state."""
    count = 0
    for code, idle, send_fail, dry in itertools.product(
            (0, 1, 2, 'timeout'), (False, True), (False, True), (False, True)):
        got = run_tick(loop, config, code, idle, send_fail, dry)
        assert_invariants(config, code, idle, dry, got)
        want = expected(config, code, idle, dry, DETAIL.get(code))
        where = (config, code, idle, send_fail, dry)
        assert got['removed'] == want['removed'], where
        if not got['removed']:
            assert got['state'] == want['state'], (where, got['state'], want['state'])
        assert got['sends'] == want['sends'], (where, got['sends'], want['sends'])
        assert got['printed'] == want['printed'], where
        count += 1
    return count


def loop_states():
    loop = load_loop()
    silence_options = {0: (None, 0), 6: (None, 5, 6, 8)}
    count = 0
    # Cooldown 0 and 12 cover passed, at and blocked; 12 > 6 lets cooldown outlast the window.
    for once, cooldown, threshold, max_silent, errors in itertools.product(
            (False, True), (0, 12), (0, 1, 2), (0, 6), (0, 1, 2)):
        for silence in silence_options[max_silent]:
            for source in (None, 'wake', 'alert'):
                for recent in (None, 0, 12, 14):
                    if (source is None) != (recent is None):
                        continue
                    if silence is None and recent is not None:
                        continue
                    if silence is not None and recent is not None and recent < silence:
                        continue
                    config = {'name': 'loop', 'session': SESSION, 'every': '5m',
                              'check': 'check', 'prompt': PROMPT, 'once': once,
                              'cooldown': cooldown, 'systemd': False, 'armed_at': 0,
                              'consecutive_errors': errors, 'error_threshold': threshold,
                              'max_silent': max_silent, 'last_wake_at': 0, 'last_alert_at': 0}
                    if silence is not None:
                        config['armed_at'] = NOW - silence
                    if source:
                        config[f'last_{source}_at'] = NOW - recent
                    count += explore(loop, config)
    # Wake dedupe and --repeat: saved output and repeat across key loop shapes.
    activity_options = (
        {'last_wake_at': 0, 'armed_at': NOW},
        {'last_wake_at': NOW - 1, 'armed_at': NOW},
        {'last_wake_at': NOW - 21599, 'armed_at': NOW - 30000, 'max_silent': 21600},
        {'last_wake_at': NOW - 21600, 'armed_at': NOW - 30000, 'max_silent': 21600},
        {'last_wake_at': NOW - 21600, 'armed_at': NOW - 30000, 'last_alert_at': NOW - 100,
         'max_silent': 21600},
        {'last_wake_at': NOW - 100000, 'armed_at': NOW - 100000, 'max_silent': 0},
        {'last_wake_at': 0, 'armed_at': NOW - 100000, 'max_silent': 21600},
    )
    error_states = ({}, {'consecutive_errors': 1}, {'last_error': 'old crash'})
    for once, cooldown, repeat, saved, errors, activity in itertools.product(
            (False, True), (0, 12), (False, True), (None, OUTPUT, 'other', 'absent'),
            error_states, activity_options):
        config = {'name': 'loop', 'session': SESSION, 'every': '5m',
                  'check': 'check', 'prompt': PROMPT, 'once': once,
                  'cooldown': cooldown, 'repeat': repeat, 'systemd': False,
                  'error_threshold': 2,
                  'max_silent': activity.get('max_silent', 0 if once else 21600),
                  'last_wake_at': activity['last_wake_at'],
                  'last_alert_at': activity.get('last_alert_at', 0),
                  'armed_at': activity['armed_at']}
        config.update(errors)
        if saved != 'absent':
            config['last_wake_output'] = saved
        count += explore(loop, config)
    # State files armed before the watchdog shipped: only last_wake_at exists.
    for once, cooldown, age in itertools.product(
            (False, True), (0, 12), (0, 10000, 21600, 100000)):
        config = {'name': 'loop', 'session': SESSION, 'every': '5m', 'check': 'check',
                  'prompt': PROMPT, 'once': once, 'cooldown': cooldown, 'systemd': False,
                  'last_wake_at': NOW - age if age else 0}
        count += explore(loop, config)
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
