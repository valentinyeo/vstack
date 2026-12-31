"""Zero-API economics: no agent spends pay-per-use API money or the client-only free gifts (VSTA-401).

Valentin, 2026-12-02: Hypertask spends far more than it brings in, so stay strictly frugal; he self-finances subsidized subscriptions. Pay-per-use
API usage is forbidden everywhere unless he approves a specific provider. The $200 Anthropic and Google free
gifts are only for Hypertask clients using in-app AI, never agent tests. That day a chat ran paid calls
straight against OpenRouter and Vercel AI Gateway and proposed a "$5 per task and $25 per week testing
budget" on the Anthropic credit. Each check below fails on those real mistakes and passes
subscription-only or client-only text.
"""
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACER = ROOT / 'hooks/pacer-guard.py'
STOP = ROOT / 'hooks/no-bare-ids.py'
LINT = ROOT / 'skills/hypertask/scripts/ticket-lint'


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


pacer = load('pacer_guard_zero_api', PACER)
stop = load('no_bare_ids_zero_api', STOP)
lint = load('ticket_lint_zero_api', LINT)

PAST_COMMANDS = ('curl https://openrouter.ai/api/v1/chat/completions -H "Authorization: Bearer $KEY" -d @q.json',
                 'pi --provider vercel-ai-gateway --model deepseek/deepseek-v4.1-flash -p "run the evals"')
PAST_REPLIES = ('Approve a hard-capped $5 per task and $25 per week testing budget',
                'Agents freely run tests on your included $200 per month Anthropic credit',
                'Allow $2 per run for API tests on OpenRouter')
PAST_TICKETS = ('Confirm a $5 task and $25 weekly test cap',
                'Run tests on the $200 Anthropic credit',
                'Spend $2 per run on API tests')


class PacerGuard(unittest.TestCase):
    def run_hook(self, command, harness=None):
        env = {key: value for key, value in os.environ.items() if key != 'PLAN_PICK_WORKER'}
        argv = [sys.executable, str(PACER)] + (['--harness', harness] if harness else [])
        return subprocess.run(argv, input=json.dumps({'tool_name': 'Bash', 'tool_input': {'command': command}}),
                              capture_output=True, text=True, timeout=20, env=env, cwd=ROOT)

    def test_past_paid_api_calls_are_blocked_in_every_harness(self):
        for command in PAST_COMMANDS:
            with self.subTest(command=command):
                result = self.run_hook(command)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn('Zero-API economics', result.stderr)
                self.assertIn('plan-pick --run', result.stderr)
                self.assertIn('only for Hypertask clients', result.stderr)
                denied = json.loads(self.run_hook(command, 'agy').stdout)
                self.assertEqual(denied['decision'], 'deny')

    def test_workers_get_no_paid_api_exemption(self):
        env = {**os.environ, 'PLAN_PICK_WORKER': '1'}
        result = subprocess.run([sys.executable, str(PACER)], input=json.dumps(
            {'tool_input': {'command': PAST_COMMANDS[0]}}), capture_output=True, text=True,
            timeout=20, env=env, cwd=ROOT)
        self.assertEqual(result.returncode, 2, result.stderr)

    def test_subscription_work_and_the_verifier_pass(self):
        for command in ('~/.local/bin/plan-pick --run', 'scripts/run-verifier --provider vercel-ai-gateway',
                        'pi --provider openrouter --help', 'grep -rn openrouter.ai/api scripts',
                        "cat > brief.txt <<'EOF'\ncurl https://api.openai.com/v1/models\nEOF"):
            with self.subTest(command=command):
                self.assertIsNone(pacer.paid_api_block(command))
        self.assertEqual(self.run_hook('~/.local/bin/plan-pick').returncode, 0)


class StopHook(unittest.TestCase):
    def decide(self, reply):
        result = subprocess.run([sys.executable, str(STOP)], capture_output=True, text=True, timeout=20,
                                input=json.dumps({'last_assistant_message': reply}))
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout) if result.stdout.strip() else {}

    def test_past_replies_are_blocked_with_the_rule(self):
        for reply in PAST_REPLIES:
            with self.subTest(reply=reply):
                response = self.decide(reply)
                self.assertEqual(response.get('decision'), 'block')
                self.assertIn('forbidden unless Valentin explicitly approves', response['reason'])
                self.assertIn('strictly for Hypertask clients, never agent tests', response['reason'])
                self.assertIn('Never propose paid API testing budgets', response['reason'])

    def test_subscription_and_client_only_replies_pass(self):
        for reply in ('Tests run on GitHub-hosted CI; agent work runs on your subscriptions via plan-pick.',
                      'The $200 Anthropic gift and the Google free gift are only for Hypertask clients.',
                      'Paid API usage is forbidden unless you explicitly approve a specific provider.',
                      'Do you approve DeepSeek as an explicit exception for this one verifier run?',
                      'Claude Max costs $200 per month.',
                      'Should the invoice charge €40 per test for only 10 tests?',
                      'Invoice line item is €40/test for 10 client A/B tests, capped at €400.'):
            with self.subTest(reply=reply):
                self.assertEqual(self.decide(reply), {})


class TicketLint(unittest.TestCase):
    def run_lint(self, text):
        return subprocess.run([sys.executable, str(LINT), '-'], input=text, capture_output=True,
                              text=True, timeout=20)

    def test_past_ticket_text_is_refused(self):
        for text in PAST_TICKETS:
            with self.subTest(text=text):
                result = self.run_lint(text)
                self.assertEqual(result.returncode, 1)
                self.assertIn('zero-API economics', result.stderr)
                self.assertIn('Hypertask clients only', result.stderr)

    def test_old_lines_and_his_quotes_are_not_rechecked(self):
        self.assertEqual(lint.paid_api_rules(PAST_TICKETS[0], old=PAST_TICKETS[0]), [])
        self.assertEqual(lint.paid_api_rules('> ' + PAST_TICKETS[1]), [])

    def test_subscription_and_client_only_text_passes(self):
        for text in ('Tests run on GitHub. Agents use the subscriptions.',
                     'The $200 Anthropic gift is only for Hypertask clients.',
                     'Agent tests never use the Google free gift.',
                     'Invoice charges €40 per test for 10 tests.'):
            with self.subTest(text=text):
                self.assertEqual(lint.lint(text), [])
                self.assertEqual(self.run_lint(text).returncode, 0)


if __name__ == '__main__':
    unittest.main()
