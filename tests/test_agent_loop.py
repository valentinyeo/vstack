"""agent-loop: one session's own self-wake loop, driven through its CLI in a scratch HOME."""
import argparse
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock

ROOT = Path(__file__).resolve().parents[1]
COMMAND = ROOT / 'scripts/agent-loop'


def load_loop_module():
    loader = importlib.machinery.SourceFileLoader('agent_loop_under_test', str(COMMAND))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


MULTIBOTD = '''#!/bin/sh
if [ "$1 $2" = "sessions list" ]; then
  printf 'BTOP\\tterm-1\\tShell\\t/home\\tworking\\n'
  printf 'Owner\\tmb-1\\tAntigravity\\t/home/vstack\\t%s\\n' "$(cat "$HOME/status")"
  exit 0
fi
if [ "$1 $2" = "sessions send" ]; then
  printf '%s\\n%s\\n---\\n' "$3" "$4" >> "$HOME/sent.log"
  printf '%s\\n' "${MULTIBOT_SESSION_ID-unset}" >> "$HOME/send-env.log"
  if [ -e "$HOME/send-fail" ]; then exit 1; fi
  exit 0
fi
exit 1
'''


class AgentLoop(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        bin_dir = self.home / 'bin'
        bin_dir.mkdir()
        multibotd = bin_dir / 'multibotd'
        multibotd.write_text(MULTIBOTD)
        multibotd.chmod(0o755)
        # Any systemctl call would land in this log; --no-enable loops must never make one.
        systemctl = bin_dir / 'systemctl'
        systemctl.write_text('#!/bin/sh\necho "$@" >> "$HOME/systemctl.log"\n')
        systemctl.chmod(0o755)
        (self.home / 'status').write_text('idle')
        self.env = {key: value for key, value in os.environ.items()
                    if key not in ('XDG_CONFIG_HOME', 'MULTIBOT_BIN')}
        self.env.update(HOME=str(self.home), MULTIBOT_BIN=str(multibotd),
                        PATH=f'{bin_dir}:{os.defpath}')
        self.state = self.home / '.local/state/agent-loop'
        self.units = self.home / '.config/systemd/user'

    def run_loop(self, *args):
        return subprocess.run([sys.executable, str(COMMAND), *args], env=self.env,
                              capture_output=True, text=True, timeout=30)

    def start(self, name='pr-watch', check='echo PR 12 merged', *extra):
        result = self.run_loop('start', '--name', name, '--session', 'mb-1', '--every', '5m',
                               '--check', check, '--prompt', 'Wake: PR changed.', '--no-enable', *extra)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def state_of(self, name='pr-watch'):
        return json.loads((self.state / f'{name}.json').read_text())

    def patch_state(self, name='pr-watch', **changes):
        """Rewrite the armed loop's state, with None removing a key."""
        path = self.state / f'{name}.json'
        config = json.loads(path.read_text())
        for key, value in changes.items():
            if value is None:
                config.pop(key, None)
            else:
                config[key] = value
        path.write_text(json.dumps(config, sort_keys=True) + '\n')
        return config

    def sent(self):
        path = self.home / 'sent.log'
        return path.read_text().split('---\n')[:-1] if path.exists() else []

    def files(self, name):
        return [self.state / f'{name}.json', self.units / f'agent-loop-{name}.service',
                self.units / f'agent-loop-{name}.timer']

    def assert_no_systemctl(self):
        self.assertFalse((self.home / 'systemctl.log').exists())

    def test_start_writes_isolated_state_and_units(self):
        self.start()
        self.start(name='ci-heartbeat')
        state, service, timer = self.files('pr-watch')
        config = json.loads(state.read_text())
        self.assertEqual((config['session'], config['every'], config['once'], config['systemd']),
                         ('mb-1', '5m', False, False))
        self.assertEqual(json.loads(self.files('ci-heartbeat')[0].read_text())['name'], 'ci-heartbeat')
        self.assertIn(f'ExecStart="{COMMAND}" tick --name pr-watch', service.read_text())
        for line in ('OnBootSec=1m', 'OnUnitActiveSec=5m', 'RandomizedDelaySec=10s', 'Persistent=false'):
            self.assertIn(line, timer.read_text())
        self.assertEqual(sorted(p.name for p in self.state.iterdir()), ['ci-heartbeat.json', 'pr-watch.json'])
        self.assert_no_systemctl()

    def test_start_rejects_unscoped_board_loop_and_accepts_view(self):
        base = ('start', '--name', 'board', '--session', 'mb-1', '--every', '5m',
                '--prompt', 'p', '--no-enable')
        blocked = self.run_loop(
            *base, '--check', "agent-loop check board --board 15 --owner 'Poteto CI Advisor'")
        self.assertEqual(blocked.returncode, 2)
        self.assertIn('hypertask view create --project 15', blocked.stderr)
        self.assertIn('--view <slug|title|id>', blocked.stderr)
        self.assertFalse((self.state / 'board.json').exists())
        allowed = self.run_loop(
            *base, '--check', 'agent-loop check board --board 15 --view poteto-ci-advisor')
        self.assertEqual(allowed.returncode, 0, allowed.stderr)

    def test_start_rejects_bad_names_intervals_and_sessions(self):
        base = ['start', '--check', 'true', '--prompt', 'p', '--no-enable']
        for name, every, session in (('../etc', '5m', 'mb-1'), ('Upper', '5m', 'mb-1'),
                                     ('a' * 42, '5m', 'mb-1'), ('ok', '5 minutes', 'mb-1'),
                                     ('ok', '0m', 'mb-1'), ('ok', '5m;rm', 'mb-1'), ('ok', '5m', '')):
            with self.subTest(name=name, every=every, session=session):
                result = self.run_loop(*base, '--name', name, '--every', every, '--session=' + session)
                self.assertEqual(result.returncode, 2)
        self.assertFalse(self.state.exists())
        self.assertFalse(self.units.exists())

    def test_github_checks_reject_fast_intervals_without_writing_any_files(self):
        before = sorted(self.home.rglob('*'))
        for every in ('60s', '120s', '4m', '4min'):
            with self.subTest(every=every):
                result = self.run_loop('start', '--name', 'github', '--session', 'mb-1',
                                       '--every', every, '--check', 'gh api repos/o/r/pulls/12',
                                       '--prompt', 'p')
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(f'GitHub checks must run at --every 5m or slower (got {every})',
                              result.stderr)
                self.assertIn('wait-checks', result.stderr)
                self.assertEqual(sorted(self.home.rglob('*')), before)

    def test_forbidden_github_checks_reject_even_at_five_minutes(self):
        before = sorted(self.home.rglob('*'))
        for check in ('gh pr view 4086 --json state,mergeStateStatus,statusCheckRollup',
                      "bash -lc 'gh pr view 4086'", 'gh api graphql',
                      'GH_WRAPPER_TTL=0 gh api repos/o/r/pulls/12',
                      'while true; do gh run list; sleep 10; done'):
            with self.subTest(check=check):
                result = self.run_loop('start', '--name', 'graphql', '--session', 'mb-1',
                                       '--every', '5m', '--check', check, '--prompt', 'p')
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn('GitHub API conduct', result.stderr)
                self.assertEqual(sorted(self.home.rglob('*')), before)

    def test_cached_rest_at_five_minutes_and_fast_local_checks_are_accepted(self):
        for every, check in (('5m', 'gh api repos/o/r/pulls/12 --jq .state'),
                             ('300s', 'gh run list'), ('5min', 'gh release list'),
                             ('1h', 'gh api repos/o/r/pulls/12'),
                             ('30s', 'test -f /tmp/done')):
            with self.subTest(every=every, check=check):
                result = self.run_loop('start', '--name', 'allowed', '--session', 'mb-1',
                                       '--every', every, '--check', check, '--prompt', 'p',
                                       '--no-enable')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(all(path.exists() for path in self.files('allowed')))
                self.assertEqual(json.loads(self.files('allowed')[0].read_text())['every'], every)
        self.assert_no_systemctl()

    def test_span_seconds(self):
        module = load_loop_module()
        for span, seconds in (('30s', 30), ('5m', 300), ('5min', 300), ('2h', 7200)):
            self.assertEqual(module.span_seconds(span), seconds)

    def test_tick_attributes_checks_to_its_own_budget_bucket(self):
        self.env.pop('HT_SESSION_NAME', None)
        self.start(check='printf "%s" "$HT_SESSION_NAME"')
        self.assertEqual(self.run_loop('tick', '--name', 'pr-watch').returncode, 0)
        self.assertIn('loop-pr-watch', self.sent()[0])

    def test_tick_preserves_explicit_budget_bucket(self):
        self.env['HT_SESSION_NAME'] = 'owner-checks'
        self.start(check='printf "%s" "$HT_SESSION_NAME"')
        self.run_loop('tick', '--name', 'pr-watch')
        self.assertIn('owner-checks', self.sent()[0])

    def test_tick_truncates_default_bucket_to_32_characters(self):
        self.env.pop('HT_SESSION_NAME', None)
        name = 'a' * 41
        self.start(name=name, check='printf "%s" "$HT_SESSION_NAME"')
        self.run_loop('tick', '--name', name)
        self.assertEqual(self.sent(), ['mb-1\nWake: PR changed.\n\nloop-' + 'a' * 27 + '\n'])

    def test_tick_exports_its_session_and_loop_name_to_the_check(self):
        self.start(check='printf "%s/%s" "$AGENT_LOOP_SESSION" "$AGENT_LOOP_NAME"')
        self.assertEqual(self.run_loop('tick', '--name', 'pr-watch').returncode, 0)
        self.assertEqual(self.sent(), ['mb-1\nWake: PR changed.\n\nmb-1/pr-watch\n'])

    def test_failing_check_never_wakes(self):
        self.start(check='echo nothing yet; exit 1')
        result = self.run_loop('tick', '--name', 'pr-watch')
        self.assertEqual((result.returncode, result.stdout), (0, ''))
        self.assertEqual(self.sent(), [])

    def test_working_session_is_never_interrupted(self):
        marker = self.home / 'checked'
        self.start(check=f'touch {marker}')
        (self.home / 'status').write_text('working')
        self.assertEqual(self.run_loop('tick', '--name', 'pr-watch').returncode, 0)
        self.assertEqual(self.sent(), [])
        self.assertFalse(marker.exists(), 'check must not run while the chat is working')

    def test_passing_check_wakes_idle_session_with_output(self):
        self.start()
        self.assertEqual(self.run_loop('tick', '--name', 'pr-watch', '--dry-run').returncode, 0)
        self.assertEqual(self.sent(), [])
        self.assertEqual(self.run_loop('tick', '--name', 'pr-watch').returncode, 0)
        self.assertEqual(self.sent(), ['mb-1\nWake: PR changed.\n\nPR 12 merged\n'])
        self.assertTrue(all(path.exists() for path in self.files('pr-watch')))

    def test_cooldown_holds_repeat_wakes(self):
        self.start('pr-watch', 'echo PR 12 merged', '--cooldown', '3600')
        self.run_loop('tick', '--name', 'pr-watch')
        self.run_loop('tick', '--name', 'pr-watch')
        self.assertEqual(len(self.sent()), 1)

    def test_identical_output_wakes_a_recurring_loop_once(self):
        cards = [f'todo HT-{number}: card' for number in range(1, 9)]
        self.start(check="printf '%s\\n' " + ' '.join(f'"{row}"' for row in cards))
        for _ in range(4):
            self.assertEqual(self.run_loop('tick', '--name', 'pr-watch').returncode, 0)
        self.assertEqual(len(self.sent()), 1)
        self.assertEqual(self.state_of()['last_wake_output'], '\n'.join(cards))
        self.assertFalse(self.state_of()['repeat'])

    def test_changed_output_wakes_a_recurring_loop_immediately(self):
        out = self.home / 'out'
        out.write_text('one\n')
        self.start(check=f'cat "{out}"')
        self.run_loop('tick', '--name', 'pr-watch')
        self.run_loop('tick', '--name', 'pr-watch')
        self.assertEqual(len(self.sent()), 1)
        out.write_text('two\n')
        self.run_loop('tick', '--name', 'pr-watch')
        self.assertEqual(len(self.sent()), 2)
        self.assertIn('\n\ntwo', self.sent()[1])

    def test_exit_one_clears_last_wake_output_so_same_output_wakes_again(self):
        self.start(check='echo same')
        self.run_loop('tick', '--name', 'pr-watch')
        self.assertEqual(len(self.sent()), 1)
        self.patch_state(check='exit 1')
        self.run_loop('tick', '--name', 'pr-watch')
        self.assertNotIn('last_wake_output', self.state_of())
        self.patch_state(check='echo same')
        self.run_loop('tick', '--name', 'pr-watch')
        self.assertEqual(len(self.sent()), 2)

    def test_repeat_opts_out_of_wake_dedupe(self):
        self.start('pr-watch', 'echo same', '--repeat')
        self.assertTrue(self.state_of()['repeat'])
        for _ in range(3):
            self.run_loop('tick', '--name', 'pr-watch')
        self.assertEqual(len(self.sent()), 3)

    def test_empty_output_deduplicates_until_exit_one(self):
        self.start(check='true')
        self.run_loop('tick', '--name', 'pr-watch')
        self.assertEqual(self.state_of()['last_wake_output'], '')
        self.run_loop('tick', '--name', 'pr-watch')
        self.assertEqual(len(self.sent()), 1)
        self.patch_state(check='exit 1')
        self.run_loop('tick', '--name', 'pr-watch')
        self.patch_state(check='true')
        self.run_loop('tick', '--name', 'pr-watch')
        self.assertEqual(len(self.sent()), 2)

    def test_dry_run_on_a_suppressed_duplicate_prints_nothing_and_keeps_state(self):
        self.start(check='echo same')
        self.run_loop('tick', '--name', 'pr-watch')
        state = self.state / 'pr-watch.json'
        before = state.read_bytes()
        result = self.run_loop('tick', '--name', 'pr-watch', '--dry-run')
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, '', ''))
        self.assertEqual(len(self.sent()), 1)
        self.assertEqual(state.read_bytes(), before)

    def test_identical_output_wakes_again_once_max_silent_elapses(self):
        self.start('pr-watch', 'echo same', '--max-silent', '1m')
        self.run_loop('tick', '--name', 'pr-watch')
        self.run_loop('tick', '--name', 'pr-watch')
        self.assertEqual(len(self.sent()), 1)
        past = time.time() - 120
        self.patch_state(armed_at=past, last_wake_at=past)
        state = self.state / 'pr-watch.json'
        before = state.read_bytes()
        dry = self.run_loop('tick', '--name', 'pr-watch', '--dry-run')
        self.assertEqual(dry.returncode, 0)
        self.assertIn('WOULD WAKE mb-1: Wake: PR changed.\n\nsame', dry.stdout)
        self.assertEqual(len(self.sent()), 1)
        self.assertEqual(state.read_bytes(), before)
        self.assertEqual(self.run_loop('tick', '--name', 'pr-watch').returncode, 0)
        self.assertEqual(len(self.sent()), 2)
        self.assertIn('\n\nsame', self.sent()[1])
        self.assertGreater(self.state_of()['last_wake_at'], past)
        self.assertEqual(self.state_of()['last_wake_output'], 'same')
        self.run_loop('tick', '--name', 'pr-watch')
        self.assertEqual(len(self.sent()), 2)

    def test_identical_output_stays_suppressed_when_max_silent_is_disabled(self):
        self.start('pr-watch', 'echo same', '--max-silent', '0')
        self.run_loop('tick', '--name', 'pr-watch')
        past = time.time() - 100000
        self.patch_state(armed_at=past, last_wake_at=past)
        self.run_loop('tick', '--name', 'pr-watch')
        self.assertEqual(len(self.sent()), 1)

    def test_identical_output_respects_recent_alert_and_cooldown_after_max_silent(self):
        self.start('pr-watch', 'echo same', '--max-silent', '1m')
        self.run_loop('tick', '--name', 'pr-watch')
        past = time.time() - 120
        self.patch_state(armed_at=past, last_wake_at=past, last_alert_at=time.time() - 10)
        self.run_loop('tick', '--name', 'pr-watch')
        self.assertEqual(len(self.sent()), 1)
        self.start('cooled', 'echo same', '--max-silent', '1m', '--cooldown', '3600')
        self.run_loop('tick', '--name', 'cooled')
        self.patch_state(name='cooled', armed_at=past, last_wake_at=past)
        self.run_loop('tick', '--name', 'cooled')
        self.assertEqual(len(self.sent()), 2)

    def test_cooldown_holds_repeat_wakes_even_when_output_changes(self):
        for name, extra in (('pr-watch', ()), ('repeat-watch', ('--repeat',))):
            with self.subTest(name=name):
                out = self.home / f'{name}.out'
                out.write_text('one\n')
                self.start(name, f'cat "{out}"', '--cooldown', '3600', *extra)
                before = len(self.sent())
                self.run_loop('tick', '--name', name)
                out.write_text('two\n')
                self.run_loop('tick', '--name', name)
                self.assertEqual(len(self.sent()) - before, 1)

    def test_once_removes_its_own_loop_after_waking(self):
        self.start('pr-watch', 'echo done', '--once')
        self.run_loop('tick', '--name', 'pr-watch', '--dry-run')
        self.assertTrue(all(path.exists() for path in self.files('pr-watch')))
        self.assertEqual(self.run_loop('tick', '--name', 'pr-watch').returncode, 0)
        self.assertEqual(len(self.sent()), 1)
        self.assertFalse(any(path.exists() for path in self.files('pr-watch')))
        self.assert_no_systemctl()

    def test_once_removes_its_own_loop_even_when_send_fails(self):
        self.start('pr-watch', 'echo done', '--once')
        (self.home / 'send-fail').touch()
        result = self.run_loop('tick', '--name', 'pr-watch')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(any(path.exists() for path in self.files('pr-watch')))
        self.assert_no_systemctl()

    def test_once_removes_its_own_loop_even_when_send_times_out(self):
        self.start('pr-watch', 'echo done', '--once')
        module = load_loop_module()
        real_run = subprocess.run

        def fake_run(command, *args, **kwargs):
            if list(command[1:3]) == ['sessions', 'send']:
                raise subprocess.TimeoutExpired(command, kwargs.get('timeout', 30))
            return real_run(command, *args, **kwargs)

        with unittest.mock.patch.dict(os.environ, self.env, clear=True), \
                unittest.mock.patch.object(module.subprocess, 'run', side_effect=fake_run):
            self.assertEqual(module.tick(argparse.Namespace(name='pr-watch', dry_run=False)), 0)
        self.assertFalse(any(path.exists() for path in self.files('pr-watch')))
        self.assert_no_systemctl()

    def test_once_never_fires_a_second_time_after_a_seeded_wake(self):
        self.start('pr-watch', 'echo done', '--once')
        state = self.state / 'pr-watch.json'
        config = json.loads(state.read_text())
        config['last_wake_at'] = 1.0
        state.write_text(json.dumps(config, sort_keys=True) + '\n')
        self.assertEqual(self.run_loop('tick', '--name', 'pr-watch').returncode, 0)
        self.assertEqual(self.sent(), [])
        self.assertFalse(any(path.exists() for path in self.files('pr-watch')))

    def test_send_never_inherits_our_own_session_id(self):
        self.env['MULTIBOT_SESSION_ID'] = 'mb-1'
        self.start()
        self.run_loop('tick', '--name', 'pr-watch')
        self.assertEqual(len(self.sent()), 1)
        self.assertEqual((self.home / 'send-env.log').read_text().splitlines(), ['unset'])

    def test_recurring_loop_survives_a_failed_send(self):
        self.start('pr-watch', 'echo done', '--cooldown', '3600')
        (self.home / 'send-fail').touch()
        self.assertEqual(self.run_loop('tick', '--name', 'pr-watch').returncode, 0)
        self.assertTrue(all(path.exists() for path in self.files('pr-watch')))

    def test_stop_is_idempotent_and_list_shows_loops(self):
        self.start()
        self.start(name='other')
        listed = [json.loads(line)['name'] for line in self.run_loop('list').stdout.splitlines()]
        self.assertEqual(listed, ['other', 'pr-watch'])
        for _ in range(2):
            self.assertEqual(self.run_loop('stop', '--name', 'pr-watch', '--no-systemctl').returncode, 0)
        self.assertFalse(any(path.exists() for path in self.files('pr-watch')))
        self.assertTrue(all(path.exists() for path in self.files('other')))
        self.assert_no_systemctl()
        self.assertEqual(self.run_loop('tick', '--name', 'pr-watch').returncode, 0)

    def test_start_and_stop_drive_systemctl_when_enabled(self):
        result = self.run_loop('start', '--name', 'live', '--session', 'mb-1', '--every', '1h',
                               '--check', 'true', '--prompt', 'p')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.run_loop('stop', '--name', 'live')
        self.assertEqual((self.home / 'systemctl.log').read_text().splitlines(), [
            '--user daemon-reload', '--user enable --now agent-loop-live.timer',
            '--user disable --now agent-loop-live.timer', '--user daemon-reload'])

    def test_start_records_the_watchdog_defaults(self):
        self.start()
        config = self.state_of()
        self.assertEqual((config['error_threshold'], config['max_silent']),
                         (2, 21600))
        self.assertEqual(config['consecutive_errors'], 0)
        self.assertGreater(config['armed_at'], 0)
        self.assertEqual(config['last_alert_at'], 0)
        self.start('once-loop', 'echo done', '--once')
        self.assertEqual(self.state_of('once-loop')['max_silent'], 0)

    def test_start_takes_watchdog_flags(self):
        self.start('pr-watch', 'echo PR 12 merged', '--error-threshold', '0', '--max-silent', '30m')
        config = self.state_of()
        self.assertEqual((config['error_threshold'], config['max_silent']), (0, 1800))
        self.start('off', 'echo done', '--max-silent', '0')
        self.assertEqual(self.state_of('off')['max_silent'], 0)

    def test_start_rejects_bad_watchdog_flags(self):
        base = ['start', '--check', 'true', '--prompt', 'p', '--name', 'ok', '--session', 'mb-1',
                '--every', '5m']
        for flag, value in (('--max-silent', '-5m'), ('--max-silent', 'soon'),
                            ('--max-silent', '0m'), ('--error-threshold', '-1'),
                            ('--error-threshold', 'two')):
            with self.subTest(flag=flag, value=value):
                result = self.run_loop(*base, flag, value)
                self.assertEqual(result.returncode, 2)
        self.assertFalse(self.state.exists())

    def test_a_single_check_crash_records_a_strike_without_waking(self):
        self.start(check='echo boom >&2; exit 2')
        self.assertEqual(self.run_loop('tick', '--name', 'pr-watch').returncode, 0)
        self.assertEqual(self.sent(), [])
        config = self.state_of()
        self.assertEqual(config['consecutive_errors'], 1)
        self.assertIn('exit 2', config['last_error'])
        self.assertIn('boom', config['last_error'])
        self.assertEqual(config['last_alert_at'], 0)

    def test_two_check_crashes_in_a_row_wake_with_the_error(self):
        self.start(check='echo boom >&2; exit 2')
        self.run_loop('tick', '--name', 'pr-watch')
        self.run_loop('tick', '--name', 'pr-watch')
        self.assertEqual(len(self.sent()), 1)
        message = self.sent()[0]
        self.assertIn('[agent-loop error]', message)
        self.assertIn('check failed 2 times in a row', message)
        self.assertIn('exit 2', message)
        self.assertIn('boom', message)
        config = self.state_of()
        self.assertEqual(config['consecutive_errors'], 0)
        self.assertGreater(config['last_alert_at'], 0)
        self.assertEqual(config['last_wake_at'], 0, 'an alert must not count as a wake')

    def test_three_slow_crashes_do_not_spam_inside_the_cooldown(self):
        self.start('pr-watch', 'exit 2', '--cooldown', '3600')
        for _ in range(5):
            self.run_loop('tick', '--name', 'pr-watch')
        self.assertEqual(len(self.sent()), 1)

    def test_an_exit_one_between_crashes_resets_the_strike_count(self):
        self.start(check='exit 2')
        self.run_loop('tick', '--name', 'pr-watch')
        self.assertEqual(self.state_of()['consecutive_errors'], 1)
        self.patch_state(check='echo nothing yet; exit 1')
        self.run_loop('tick', '--name', 'pr-watch')
        self.assertEqual(self.state_of()['consecutive_errors'], 0)
        self.patch_state(check='exit 2')
        self.run_loop('tick', '--name', 'pr-watch')
        self.assertEqual(self.sent(), [])
        self.assertEqual(self.state_of()['consecutive_errors'], 1)

    def test_error_threshold_zero_never_alerts(self):
        self.start('pr-watch', 'exit 2', '--error-threshold', '0')
        for _ in range(4):
            self.run_loop('tick', '--name', 'pr-watch')
        self.assertEqual(self.sent(), [])
        self.assertEqual(self.state_of()['consecutive_errors'], 4)

    def test_check_timeouts_count_as_crashes_and_wake_with_the_detail(self):
        self.start(check='true')
        module = load_loop_module()
        real_run = subprocess.run
        args = argparse.Namespace(name='pr-watch', dry_run=False)

        def fake_run(command, *others, **kwargs):
            if command[0] == '/bin/bash':
                raise subprocess.TimeoutExpired(command, 60, stderr='still running')
            return real_run(command, *others, **kwargs)

        with unittest.mock.patch.dict(os.environ, self.env, clear=True), \
                unittest.mock.patch.object(module.subprocess, 'run', side_effect=fake_run):
            self.assertEqual(module.tick(args), 0)
            self.assertEqual(self.sent(), [])
            self.assertEqual(self.state_of()['consecutive_errors'], 1)
            self.assertIn('timeout after 60s', self.state_of()['last_error'])
            self.assertEqual(module.tick(args), 0)
        self.assertEqual(len(self.sent()), 1)
        self.assertIn('[agent-loop error]', self.sent()[0])
        self.assertIn('timeout after 60s', self.sent()[0])
        self.assertIn('still running', self.sent()[0])
        self.assertEqual(self.state_of()['consecutive_errors'], 0)

    def test_a_stalled_recurring_loop_wakes_once_per_window(self):
        self.start('pr-watch', 'echo nothing yet; exit 1', '--max-silent', '1m')
        self.patch_state(armed_at=time.time() - 7200)
        self.run_loop('tick', '--name', 'pr-watch')
        self.assertEqual(len(self.sent()), 1)
        self.assertIn('[agent-loop stale]', self.sent()[0])
        self.assertIn('has been silent for 2.0h', self.sent()[0])
        self.assertGreater(self.state_of()['last_alert_at'], 0)
        self.run_loop('tick', '--name', 'pr-watch')
        self.assertEqual(len(self.sent()), 1, 'a fresh alert restarts the silent window')
        self.patch_state(last_alert_at=time.time() - 7200)
        self.run_loop('tick', '--name', 'pr-watch')
        self.assertEqual(len(self.sent()), 2)

    def test_staleness_respects_the_cooldown(self):
        self.start('pr-watch', 'exit 1', '--max-silent', '1m', '--cooldown', '86400')
        self.patch_state(armed_at=time.time() - 7200, last_wake_at=time.time() - 7200)
        self.run_loop('tick', '--name', 'pr-watch')
        self.assertEqual(self.sent(), [])
        self.assertEqual(self.state_of()['last_alert_at'], 0)

    def test_legacy_state_with_an_old_wake_wakes_immediately(self):
        self.start('pr-watch', 'echo nothing yet; exit 1')
        self.patch_state(last_wake_at=time.time() - 4 * 86400, armed_at=None,
                         last_alert_at=None, consecutive_errors=None,
                         error_threshold=None, max_silent=None)
        self.run_loop('tick', '--name', 'pr-watch')
        self.assertEqual(len(self.sent()), 1)
        self.assertIn('[agent-loop stale]', self.sent()[0])
        self.assertIn('has been silent for 96.0h', self.sent()[0])

    def test_legacy_state_without_timestamps_gets_a_fresh_window(self):
        self.start('pr-watch', 'echo nothing yet; exit 1')
        self.patch_state(last_wake_at=0, armed_at=None, last_alert_at=None, max_silent=None)
        self.run_loop('tick', '--name', 'pr-watch')
        self.assertEqual(self.sent(), [])
        self.assertAlmostEqual(self.state_of()['armed_at'], time.time(), delta=60)

    def test_once_loop_survives_a_crash_alert_then_disarms_on_success(self):
        self.start('pr-watch', 'exit 2', '--once')
        self.run_loop('tick', '--name', 'pr-watch')
        self.run_loop('tick', '--name', 'pr-watch')
        self.assertEqual(len(self.sent()), 1)
        self.assertIn('[agent-loop error]', self.sent()[0])
        self.assertTrue(all(path.exists() for path in self.files('pr-watch')))
        self.patch_state(check='echo done')
        self.run_loop('tick', '--name', 'pr-watch')
        self.assertEqual(len(self.sent()), 2)
        self.assertIn('Wake: PR changed.\n\ndone', self.sent()[1])
        self.assertFalse(any(path.exists() for path in self.files('pr-watch')))

    def test_once_loop_never_runs_the_staleness_watchdog(self):
        self.start('pr-watch', 'exit 1', '--once')
        self.patch_state(armed_at=time.time() - 4 * 86400)
        self.run_loop('tick', '--name', 'pr-watch')
        self.assertEqual(self.sent(), [])

    def test_dry_run_never_writes_state_and_never_wakes(self):
        self.start('pr-watch', 'exit 2')
        self.patch_state(consecutive_errors=1)
        before = (self.state / 'pr-watch.json').read_text()
        result = self.run_loop('tick', '--name', 'pr-watch', '--dry-run')
        self.assertIn('WOULD WAKE', result.stdout)
        self.assertIn('[agent-loop error]', result.stdout)
        self.assertEqual(self.sent(), [])
        self.assertEqual((self.state / 'pr-watch.json').read_text(), before)
        self.patch_state(armed_at=time.time() - 4 * 86400, check='echo nothing yet; exit 1')
        before = (self.state / 'pr-watch.json').read_text()
        result = self.run_loop('tick', '--name', 'pr-watch', '--dry-run')
        self.assertIn('[agent-loop stale]', result.stdout)
        self.assertEqual(self.sent(), [])
        self.assertEqual((self.state / 'pr-watch.json').read_text(), before)


if __name__ == '__main__':
    unittest.main()
