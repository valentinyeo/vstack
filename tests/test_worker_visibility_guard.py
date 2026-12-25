"""Detached workers keep Multi Bot's live subworker count visible, enforced by hook not by prose.

Valentin, 2026-12-03 (VSTA-415): the robot face and live subworker count in Multi Bot only appear when
a detached worker inherits MULTIBOT_SESSION_ID (and PLAN_PICK_WORKER=1). A chat that hand-rolls
`systemd-run --user --no-block plan-pick ...` hides its workers, so pacer-guard refuses that launch
inside a Multi Bot chat and leaves tagged launches, non-worker systemd-run calls, and shells outside
Multi Bot alone.
"""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'hooks'))
from worker_visibility_guard import VISIBILITY_MESSAGE, detached_worker_visibility_block  # noqa: E402

PACER = ROOT / 'hooks/pacer-guard.py'
GUARD = ROOT / 'hooks/worker_visibility_guard.py'
SESSION = 'test-session-1'
BLOCKED = (
    "systemd-run --user --no-block bash -lc 'plan-pick --run'",
    "systemd-run --user --no-block --unit=plan-pick-123 bash -lc '~/.local/bin/plan-pick --rung medium --run'",
    "systemd-run --user --no-block --setenv=MULTIBOT_SESSION_ID= bash -lc 'plan-pick --run'",
    'systemd-run --user --no-block --unit=mb-worker-1 /tmp/launch-worker.sh',
    'nohup ~/.local/bin/plan-pick --run --rung medium >/tmp/w.log 2>&1 &',
    'setsid /tmp/launch-worker.sh',
    "tmux new-session -d -s worker 'plan-pick --run'",
    "screen -dm bash -lc 'plan-pick --run'",
    '~/.local/bin/plan-pick --run --rung medium',
    'env -u MULTIBOT_SESSION_ID ~/.local/bin/plan-pick --detached --run',
    'MULTIBOT_SESSION_ID= ~/.local/bin/plan-pick --detached --run',
    'unset MULTIBOT_SESSION_ID && ~/.local/bin/plan-pick --detached --run',
)
ALLOWED = (
    'systemd-run --user --no-block --setenv="MULTIBOT_SESSION_ID=$MULTIBOT_SESSION_ID" '
    "bash -lc 'plan-pick --run'",
    "systemd-run --user --no-block --setenv MULTIBOT_SESSION_ID=abc bash -lc 'plan-pick --run'",
    "systemd-run --user --no-block -E MULTIBOT_SESSION_ID=abc bash -lc 'plan-pick --run'",
    '~/.local/bin/plan-pick --detached --run --rung medium',
    '~/.local/bin/plan-pick --plans',
    'scripts/launch-worker.sh --label mbru-1',
    'env -u MULTIBOT_SESSION_ID multibotd sessions send abc hi && ~/.local/bin/plan-pick --detached --run',
    'nohup git status >/tmp/g.log 2>&1 &',
    'tmux new-session -d -s shell',
    "systemd-run --user --no-block bash -lc 'env -u MULTIBOT_SESSION_ID multibotd sessions send hi'",
    'systemd-run --user --scope -- git status',
)


class WorkerVisibilityGuard(unittest.TestCase):
    def env(self, session=True, extra=None):
        clean = {key: value for key, value in os.environ.items()
                 if key not in ('PLAN_PICK_WORKER', 'MULTIBOT_SESSION_ID')}
        if session:
            clean['MULTIBOT_SESSION_ID'] = SESSION
        return {**clean, **(extra or {})}

    def run_pacer(self, command, harness='claude', env=None):
        return subprocess.run([sys.executable, str(PACER), '--harness', harness],
                              input=json.dumps({'tool_name': 'Bash',
                                                'tool_input': {'command': command}}),
                              capture_output=True, text=True, timeout=20, env=env or self.env())

    def run_codex(self, command, env=None):
        return subprocess.run([sys.executable, str(PACER)],
                              input=json.dumps({'toolName': 'run_command',
                                                'toolCall': {'name': 'run_command',
                                                             'args': {'CommandLine': command}}}),
                              capture_output=True, text=True, timeout=20, env=env or self.env())

    def test_owner_chat_blocks_untagged_detached_workers(self):
        for command in BLOCKED:
            with self.subTest(command=command):
                for harness in ('claude', 'codex'):
                    result = self.run_pacer(command, harness)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn('Worker visibility guard', result.stderr)
                response = self.run_pacer(command, 'agy')
                self.assertEqual(response.returncode, 0, response.stderr)
                self.assertEqual(json.loads(response.stdout)['decision'], 'deny')
                self.assertIn('Worker visibility guard', json.loads(response.stdout)['reason'])

    def test_codex_command_shape_blocks(self):
        for command in BLOCKED:
            with self.subTest(command=command):
                result = self.run_codex(command)
                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertIn('Worker visibility guard', result.stderr)

    def test_tagged_plan_pick_and_non_worker_launches_pass(self):
        for command in ALLOWED:
            with self.subTest(command=command):
                result = self.run_pacer(command)
                self.assertEqual(result.returncode, 0, result.stderr)
                response = self.run_pacer(command, 'agy')
                self.assertEqual(json.loads(response.stdout)['decision'], 'allow')

    def test_outside_multi_bot_and_inside_a_worker_are_untouched(self):
        for command in BLOCKED:
            with self.subTest(command=command):
                outside = self.run_pacer(command, env=self.env(session=False))
                self.assertEqual(outside.returncode, 0, outside.stderr)
                worker = self.run_pacer(command, env=self.env(extra={'PLAN_PICK_WORKER': '1'}))
                self.assertEqual(worker.returncode, 0, worker.stderr)

    def test_unit_level_checks(self):
        inside = {'MULTIBOT_SESSION_ID': SESSION}
        for command in BLOCKED:
            self.assertEqual(detached_worker_visibility_block(command, dict(inside)),
                             VISIBILITY_MESSAGE, command)
            self.assertIsNone(detached_worker_visibility_block(command, {}), command)
        for command in ALLOWED:
            self.assertIsNone(detached_worker_visibility_block(command, dict(inside)), command)
        self.assertIsNone(detached_worker_visibility_block(
            "systemd-run --user --no-block bash -lc 'plan-pick --run'",
            {**inside, 'PLAN_PICK_WORKER': '1'}))
        self.assertIsNone(detached_worker_visibility_block('echo plan-pick --run', dict(inside)))
        self.assertIsNone(detached_worker_visibility_block(
            "cat > brief.txt <<'EOF'\nsystemd-run --user plan-pick --run\nEOF", dict(inside)))

    def test_guard_self_test_passes(self):
        result = subprocess.run([sys.executable, str(GUARD), '--self-test'],
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('worker_visibility_guard self-test ok', result.stdout)

    def test_skill_and_rules_keep_the_subworker_count_mandatory(self):
        skill = (ROOT / 'skills/valentin-mode/SKILL.md').read_text()
        for phrase in ('On Antigravity chats',
                       'detached via `systemd-run --user --no-block` plus a wake-up ping back to the chat',
                       'Never leave built-in background tasks or timers open across turns',
                       'plan-pick --detached',
                       'robot face'):
            self.assertIn(phrase, skill)
        rules = (ROOT / 'CLAUDE.md').read_text()
        self.assertIn('hooks/worker_visibility_guard.py', rules)


if __name__ == '__main__':
    unittest.main()
