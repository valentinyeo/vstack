#!/usr/bin/env python3
"""Stop guard: a goal-owning session cannot stop idle below 100% without a persistent mission loop.

Valentin, 2026-12-03 (VSTA-420, /correct twice in the Poteto CI Advisor chat): goal-owning sessions
shipped one ticket, reported a scorecard under 100%, and went idle. They had armed only a `--once`
per-PR timer, so nothing woke them to finish the remaining waves. The rule was already in
valentin-mode and it still happened, because a rule in markdown is not a rule.

The check reads the state file `scripts/agent-loop` writes for every armed loop,
`~/.local/state/agent-loop/<name>.json`, and wants one entry carrying this session's id with
`once: false`. A `--once` timer, a loop owned by another session, and a missing or empty state
directory all fail. A reply explicitly waiting on Valentin passes, because a real decision is a real
stop. Declared in skills/valentin-mode/SKILL.md's Stop hook, reached through hooks/no-bare-ids.py,
and fails open on unreadable loop state, so a broken state file never traps a session.

mission_loop_guard.py --self-test
"""
import json
import os
import re
from pathlib import Path

MISSION_LOOP_MESSAGE = (
    'BLOCKED by no-bare-ids: your reply reports open gaps or a <100% scorecard ({phrases}), but this '
    'session has no persistent recurring (once=false) agent-loop armed (a --once per-PR timer is not '
    'enough — the session will stall idle below 100%).\n'
    'Arm a persistent mission loop (`~/.local/bin/agent-loop start --name <mission> --session '
    '"$MULTIBOT_SESSION_ID" --every 5m --check <script> --prompt "..."` without `--once`), or mark the '
    'reply explicitly `Blocked:` on Valentin if a real decision blocks progress.'
)
# A sub-100% scorecard: a goal noun near the number, or a number that labels itself as progress.
# `(?<!\d)` keeps 100%, 165% and the `00%` of `100%` out of the first branch.
SUB_HUNDRED = re.compile(
    r"\b(?:scorecard|progress|coverage|completion|parity|goal|target|readiness)\b[^.\n]{0,35}"
    r"(?<!\d)(?:[0-9]|[1-9]\d)%"
    r"|(?<!\d)(?:[0-9]|[1-9]\d)%\s*"
    r"(?:complete|done|ready|coverage|shipped|passing|of (?:goal|target))", re.I)
# A counting ratio that falls short of its own total.
RATIO = re.compile(
    r"\b(\d+)\s*(?:of|/)\s*(\d+)\s+"
    r"(?:gaps?|items?|tickets?|waves?|prs?|tasks?|goals?|milestones?|checks?|criteria|lanes?)\s+"
    r"(?:done|complete|shipped|closed|fixed|passing|green)\b", re.I)
# Work still open, either counted or labelled with a list after it.
OPEN_LEFT = re.compile(
    r"\b[1-9]\d*\s+(?:open\s+)?(?:gaps?|waves?|tickets?|items?|tasks?|milestones?|criteria)\s+"
    r"(?:remaining|left|open|pending|unstarted|to go|to ship)\b", re.I)
OPEN_LABELLED = re.compile(
    r"\b(?:open\s+gaps?|remaining\s+gaps?|remaining\s+waves?|gaps?\s+left)\s*:\s*"
    r"(?!\s*(?:0|none|zero)\b)\S+", re.I)
BELOW = re.compile(r"\bbelow\s+100%\b", re.I)
# A sentence that says the goal is met, so the number in it is not a gap.
CLEARED = re.compile(
    r"\b(?:0|zero|no)\s+(?:open\s+)?(?:gaps?|remaining|items?\s+left|tickets?\s+left)\b"
    r"|\b100%\s*(?:complete|done|green|shipped|live)\b", re.I)
# A sentence about the rule itself, or a refusal, is not a report of unfinished work.
RULE_TALK = re.compile(r"\b(?:never|not|no|block|blocks|blocking|banned|forbid|forbids)\b", re.I)
# A reply that names the decision it waits on is a legitimate stop.
BLOCKED_ESCALATION = re.compile(
    r"^\s*\*{0,2}blocked\s*:"
    r"|\bblocked on (?:valentin|you)\b"
    r"|\bwaiting on (?:valentin|you)\b"
    r"|\bneeds your (?:decision|approval|go-ahead|pick|input)\b"
    r"|\breply (?:with your pick|to approve|to proceed)\b", re.I | re.M)


def state_dir(env=None):
    """Where agent-loop keeps one JSON file per armed loop."""
    env = os.environ if env is None else env
    override = (env.get('AGENT_LOOP_STATE_DIR') or '').strip()
    if override:
        return Path(override)
    return Path(env.get('HOME') or Path.home()) / '.local/state/agent-loop'


def has_recurring_loop(session_id, env=None):
    """True only when this session owns a loop that keeps firing, not a one-shot timer."""
    if not session_id:
        return False
    try:
        paths = sorted(state_dir(env).glob('*.json'))
    except OSError:
        return False
    for path in paths:
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get('session') == session_id and data.get('once') is False:
            return True
    return False


def explicitly_blocked(visible_text):
    """True when the reply hands a real decision back to Valentin."""
    return bool(BLOCKED_ESCALATION.search(visible_text or ''))


def incomplete_goal_signals(visible_text):
    """Every sentence that reports unfinished goal progress, in appearance order, without repeats."""
    found = []
    for sentence in re.split(r'(?<=[.!?])\s+|\n+', visible_text or ''):
        sentence = ' '.join(sentence.split())
        if not sentence or sentence in found or CLEARED.search(sentence) or RULE_TALK.search(sentence):
            continue
        ratio = RATIO.search(sentence)
        if ratio and int(ratio.group(2)) > 0 and int(ratio.group(1)) < int(ratio.group(2)):
            found.append(sentence)
            continue
        if (SUB_HUNDRED.search(sentence) or OPEN_LEFT.search(sentence)
                or OPEN_LABELLED.search(sentence) or BELOW.search(sentence)):
            found.append(sentence)
    return found


def mission_loop_violation(visible_text, env=None):
    """The unfinished sentences a goal-owning session cannot stop on, or [] when it may stop."""
    env = os.environ if env is None else env
    session = (env.get('MULTIBOT_SESSION_ID') or '').strip()
    if not session or env.get('PLAN_PICK_WORKER') == '1':
        return []
    if has_recurring_loop(session, env):
        return []
    if explicitly_blocked(visible_text or ''):
        return []
    return incomplete_goal_signals(visible_text)


def self_test():
    import tempfile

    bad = []
    messages = MISSION_LOOP_MESSAGE.format(phrases='"x"')
    for habit in ('--once', 'once=false', 'Blocked:'):
        if habit not in messages:
            bad.append(f'the message does not name {habit}')
    empty = {'MULTIBOT_SESSION_ID': 'test-sess', 'AGENT_LOOP_STATE_DIR': ''}
    if mission_loop_violation('Scorecard is at 65% with 3 open gaps remaining.', empty) != [
            'Scorecard is at 65% with 3 open gaps remaining.']:
        bad.append('a sub-100% reply passes with no armed loop')
    cases = [
        ('Scorecard is at 65% after shipping the first PR.', 1, 'a scorecard under 100%'),
        ('We are 4 of 10 gaps done so far.', 1, 'a ratio that falls short'),
        ('3 open gaps remaining in the migration.', 1, 'counted open gaps'),
        ('Wave 2: 2 tickets left to ship.', 1, 'tickets left'),
        ('Progress: 80% complete.', 1, 'a completion percentage'),
        ('Two waves to go, so the goal is not below 100%.', 0, 'the rule itself'),
        ('Scorecard is at 100% complete with 0 open gaps remaining.', 0, 'a finished goal'),
        ('10 of 10 gaps done.', 0, 'a complete ratio'),
        ('Remaining waves: none.', 0, 'an empty labelled list'),
        ('Fixed the login bug and closed the ticket Done.', 0, 'a plain shipped report'),
    ]
    for text, want, why in cases:
        got = incomplete_goal_signals(text)
        if len(got) != want:
            bad.append(f'{why}: {text!r} -> {got}')
    for text in ('Blocked: waiting on Valentin to approve rotating the key.',
                 'Waiting on Valentin for the pricing decision.',
                 'Needs your decision on the pricing page.'):
        if not explicitly_blocked(text):
            bad.append(f'an explicit blocker is not read: {text!r}')
    with tempfile.TemporaryDirectory() as raw:
        env = {'MULTIBOT_SESSION_ID': 'test-sess', 'AGENT_LOOP_STATE_DIR': raw}
        goal = 'Scorecard is at 65% with 3 open gaps remaining.'
        steps = (
            ({}, True, 'a loopless session stops on unfinished work'),
            ({'per-pr.json': {'session': 'test-sess', 'once': True}}, True, 'a --once timer is enough'),
            ({'other.json': {'session': 'sess-2', 'once': False}}, True,
             "another session's recurring loop is enough"),
            ({'broken.json': '{not json'}, True, 'an unreadable state file traps the session'),
            ({'mission.json': {'session': 'test-sess', 'once': False}}, False,
             'an armed recurring mission loop still blocks'),
        )
        for files, blocked, why in steps:
            for name, data in files.items():
                Path(raw, name).write_text(data if isinstance(data, str) else json.dumps(data))
            if bool(mission_loop_violation(goal, env)) != blocked:
                bad.append(why)
        worker = {**env, 'PLAN_PICK_WORKER': '1'}
        if mission_loop_violation(goal, worker) or mission_loop_violation(
                goal, {'AGENT_LOOP_STATE_DIR': raw}):
            bad.append('a plan-pick worker or a session without an id is held to the rule')
    print('mission_loop_guard self-test ok' if not bad else f'mission_loop_guard self-test FAILED {bad}')
    return 1 if bad else 0


def main():
    if os.sys.argv[1:] == ['--self-test']:
        return self_test()
    # Only --self-test: the guard runs through hooks/no-bare-ids.py, which owns the hook contract.
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
