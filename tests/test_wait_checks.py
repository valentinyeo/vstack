"""Persist the green-tests wait alarm across separate wait-checks invocations."""
import io
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / 'tools/gh-wrapper/wait-checks'
GREEN_PENDING = 'unit tests\tpass\t10s\turl\npstack-verifier\tpending\t0\turl\n'


class WaitChecks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.module = types.ModuleType('wait_checks')
        exec(compile(HELPER.read_text(), str(HELPER), 'exec'), self.module.__dict__)
        self.now = 100_000
        self.output = io.StringIO()

    def sleep(self, seconds):
        self.now += seconds

    def wait(self, text=GREEN_PENDING, code=8, **kwargs):
        return self.module.wait('owner/repo', '42', runner=lambda *_: (code, text, ''),
                                sleeper=self.sleep, clock=lambda: self.now,
                                state_dir=self.directory, out=self.output, **kwargs)

    def test_alarm_at_thirty_minutes(self):
        self.assertEqual(self.wait(max_minutes=60), 3)
        self.assertEqual(self.now, 101_800)
        self.assertIn('VERIFIER_BOTTLENECK owner/repo#42 unit tests passed 30 minute(s) ago',
                      self.output.getvalue())
        self.assertIn('pstack-verifier is still pending', self.output.getvalue())
        self.assertIn('Attack the Premise', self.output.getvalue())

    def test_restart_keeps_first_green_timestamp(self):
        self.assertEqual(self.wait(max_minutes=10), 2)
        state = next(self.directory.glob('*.json'))
        original = state.read_text()
        self.now += 19 * 60
        self.assertEqual(self.wait(max_minutes=10), 3)
        self.assertEqual(self.now, 101_800)
        self.assertEqual(state.read_text(), original)

    def test_fast_pass_clears_state(self):
        self.assertEqual(self.wait(max_minutes=0), 2)
        self.assertTrue(list(self.directory.glob('*.json')))
        self.assertEqual(self.wait('unit tests\tpass\t10s\turl\n', code=0), 0)
        self.assertFalse(list(self.directory.iterdir()))

    def test_failure_clears_state(self):
        self.assertEqual(self.wait(max_minutes=0), 2)
        self.assertEqual(self.wait('unit tests\tpass\nverifier\tfail\n', code=1), 1)
        self.assertFalse(list(self.directory.iterdir()))

    def test_pending_tests_do_not_raise_bottleneck(self):
        self.assertEqual(self.wait('unit tests\tpending\nverifier\tpending\n', max_minutes=40), 2)
        self.assertNotIn('VERIFIER_BOTTLENECK', self.output.getvalue())
        self.assertFalse(list(self.directory.iterdir()))

    def test_state_is_scoped_to_repo_and_pr(self):
        self.assertEqual(self.wait(max_minutes=0), 2)
        self.now += 1800
        for repo, pr in (('other/repo', '42'), ('owner/repo', '43')):
            with self.subTest(repo=repo, pr=pr):
                result = self.module.wait(repo, pr, runner=lambda *_: (8, GREEN_PENDING, ''),
                                          clock=lambda: self.now, state_dir=self.directory,
                                          max_minutes=0, out=self.output)
                self.assertEqual(result, 2)

    def test_check_names_are_case_insensitive_and_threshold_is_configurable(self):
        for name in ('Unit', 'CI-TESTS', 'Checks', 'Lint'):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as state:
                self.assertEqual(self.module.wait(
                    'o/r', '1', runner=lambda *_: (8, f'{name}\tpass\nverifier\tpending\n', ''),
                    clock=lambda: self.now, sleeper=self.sleep, out=self.output,
                    state_dir=state, bottleneck_minutes=1), 3)

    def test_cli_forwards_new_optional_arguments(self):
        with patch.object(self.module, 'wait', return_value=3) as wait:
            self.assertEqual(self.module.main(['o/r', '1', '--bottleneck-minutes', '12',
                                               '--state-dir', str(self.directory)]), 3)
        self.assertEqual(wait.call_args.kwargs['bottleneck_minutes'], 12)
        self.assertEqual(wait.call_args.kwargs['state_dir'], str(self.directory))


if __name__ == '__main__':
    unittest.main()
