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
import importlib.machinery
import importlib.util
import json
import os
import re
import time
from pathlib import Path

_BOARD_CHECK = None

MISSION_LOOP_MESSAGE = (
    'BLOCKED by no-bare-ids: your reply reports open gaps or a <100% scorecard ({phrases}), but this '
    'session has no persistent recurring (once=false) agent-loop armed (a --once per-PR timer is not '
    'enough — the session will stall idle below 100%).\n'
    'Arm a persistent mission loop (`~/.local/bin/agent-loop start --name <mission> --session '
    '"$MULTIBOT_SESSION_ID" --every 5m --check <script> --prompt "..."` without `--once`), or mark the '
    'reply explicitly `Blocked:` on Valentin if a real decision blocks progress.'
)
DRAIN_LOOP_OFF_MESSAGE = (
    'BLOCKED by no-bare-ids: this session has actionable tickets on its fresh view pulse, but its '
    'Loop is OFF (no persistent recurring once=false agent-loop armed for this session), so nobody '
    'will wake it to drain the view.\n'
    'Arm continuous view draining (`~/.local/bin/agent-loop start --name <mission> --session '
    '"$MULTIBOT_SESSION_ID" --every 5m --view <slug>`; use `--whole-board` only on a dedicated '
    'single-session board), or mark the reply explicitly `Blocked:` on Valentin if a real decision '
    'blocks progress.'
)
DRAIN_IDLE_MESSAGE = (
    'BLOCKED by no-bare-ids: this view pulse still reports actionable tickets with zero active '
    'workers, and this turn neither launched a detached worker nor closed a ticket, so the view is '
    'being left idle instead of drained.\n'
    'Dispatch the next unblocked ticket now with `~/.local/bin/plan-pick --detached --run ...`, or '
    'mark the reply explicitly `Blocked:` on Valentin if a real decision blocks progress, before '
    'ending the turn.'
)
STOP_TIMESTAMP_MESSAGE = (
    'BLOCKED by no-bare-ids: your reply says the session is stopping, paused or blocked, but it '
    'gives no local HH:MM time, so Valentin cannot tell when work stopped.\n'
    'Put the exact local time on line 1 (`Stopped at HH:MM TZ: <why>` or '
    '`Blocked on you (HH:MM TZ): <why>`) or end with a timestamped `board-pulse` footer '
    '(`... · HH:MM TZ`), then send the reply again.'
)
PULSE_FOOTER_MISSING_MESSAGE = (
    'BLOCKED by no-bare-ids: this board/view session has a fresh pulse file, so every turn must end '
    'with the verified View: or Board: footer line.\n'
    'Run `~/.local/bin/board-pulse --session "$MULTIBOT_SESSION_ID"` and paste its exact one-line '
    'output at the bottom of your reply.'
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
NEXT_UP = re.compile(
    r"\b(?:next\s+up\s+in\s+(?:the\s+)?queue|ready\s+to\s+kick\s+off|coming\s+next\s*:)\b", re.I)
# A sentence that says the goal is met, so the number in it is not a gap.
CLEARED = re.compile(
    r"\b(?:0|zero|no)\s+(?:open\s+)?(?:gaps?|remaining|items?\s+left|tickets?\s+left)\b"
    r"|\b100%\s*(?:complete|done|green|shipped|live)\b", re.I)
# VSTA-454: a board-owning session can say the board itself is clear rather than a scorecard.
BOARD_CLEARED = re.compile(
    r'\b(?:board\s+is\s+(?:now\s+)?clear'
    r'|(?:0|zero|no)\s+open\s+(?:cards?|tickets?|work|items?|tasks?)'
    r'|all\s+(?:non-blocked\s+)?(?:cards?|tickets?|tasks?)\s+(?:are\s+)?(?:done|closed))\b', re.I)
# A `--once` timer is not a mission loop, and a transcript that armed one is the trap.
ONCE_START = re.compile(r'\bagent-loop\s+start\b[^\n]{0,200}\s--once\b')
# VSTA-461: continuous view draining telemetry from scripts/board-check.
CLI_LOOP_WAKE = re.compile(r'\[Message from CLI\]|\bagent-loop\b', re.I)
DETACHED_LAUNCH = re.compile(r'\bplan-pick\b[^\n]{0,200}--detached\b|\bsystemd-run\b', re.I)
TICKET_CLOSED = re.compile(
    r'\bhypertask\s+task\s+move\b[^\n]{0,200}\bDone\b|\bgh\s+pr\s+merge\b', re.I)
PULSE_FOOTER = re.compile(
    r'^\s*(?:(?:View|Board)\s*:\s*\[[^\]\n]+\]\([^)\n]+\)\s*)?Open\s*:\s*\d+\s*·\s*Done\s*:.*$',
    re.I | re.M)
SCOPED_PULSE_FOOTER = re.compile(
    r'(?:View|Board)\s*:\s*\[[^\]\n]+\]\([^)\n]+\)\s+Open\s*:\s*\d+\s*·\s*Done\s*:',
    re.I)
OPEN_REPORT = re.compile(r'\bOpen\s*:\s*[1-9]\d*', re.I)
# VSTA-468/469: an armed PR/CI/deploy watcher or a reply waiting on open PR checks is progress.
PROGRESS_WATCHER_CHECK = re.compile(
    r'\b(?:agent-loop\s+check\s+(?:pr|ci|deploy)|wait-checks)\b', re.I)
PR_LINK = re.compile(r'https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pull/\d+')
CI_WAITING = re.compile(
    r'\b(?:ci|checks?|workflow|actions?|running|queued|pending|in\s+progress|building'
    r'|deploy(?:ing|ment)?|mergeable|waiting\s+on\s+(?:ci|checks?|pr|review|deploy))\b', re.I)
# Work that ships or updates a board, so a loopless owner can go idle with tickets open.
ACTIVE_WORK = re.compile(
    r'\b(?:hypertask\s+(?:task\s+(?:create|move|update)|comment\s+add)'
    r'|plan-pick\b[^\n]{0,120}--detached|gh\s+pr\s+merge\b'
    r'|git\s+(?:-C\s+\S+\s+)?push\b)', re.I)
BOARD_CONTEXT = re.compile(
    r'app\.hypertask\.ai/detail/project-|\bhypertask\s+(?:task|comment)\b|\bboard-check\b', re.I)
TRANSCRIPT_TAIL = 512 * 1024
SHELL_TOOLS = frozenset({
    'bash', 'run_command', 'shell', 'exec_command', 'shell_command', 'terminal', 'sh'})
USER_LINE = re.compile(r'"type"\s*:\s*"(?:user|USER_INPUT)"|"role"\s*:\s*"user"')
# A sentence about the rule itself, or a refusal, is not a report of unfinished work.
RULE_TALK = re.compile(r"\b(?:never|not|no|block|blocks|blocking|banned|forbid|forbids)\b", re.I)
# A reply that names the decision it waits on is a legitimate stop.
BLOCKED_ESCALATION = re.compile(
    r"^\s*\*{0,2}blocked\s*:"
    r"|\bblocked on (?:valentin|you)\b"
    r"|\bwaiting on (?:valentin|you)\b"
    r"|\bneeds your (?:decision|approval|go-ahead|pick|input)\b"
    r"|\breply (?:with your pick|to approve|to proceed)\b", re.I | re.M)
STOP_LINE = re.compile(r'^\s*\*{0,2}(?:stopped|paused)\b', re.I)
CLOCK_TIME = re.compile(r'(?<!\d)(?:[01]?\d|2[0-3]):[0-5]\d(?!\d)')


def state_dir(env=None):
    """Where agent-loop keeps one JSON file per armed loop."""
    env = os.environ if env is None else env
    override = (env.get('AGENT_LOOP_STATE_DIR') or '').strip()
    if override:
        return Path(override)
    return Path(env.get('HOME') or Path.home()) / '.local/state/agent-loop'


def pulse_dir(env=None):
    """Where board-pulse session telemetry lives."""
    env = os.environ if env is None else env
    override = str(env.get('BOARD_PULSE_DIR') or '').strip()
    if override:
        return Path(override)
    return Path(env.get('HOME') or Path.home()) / '.local/state/board-pulse'


def read_session_pulse(session_id, env=None, max_age=1800, now=None):
    """This session's fresh pulse dict, or None when missing, unreadable, or stale."""
    session_id = str(session_id or '').strip()
    if not session_id:
        return None
    path = pulse_dir(env) / f'session-{session_id}.json'
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    try:
        updated = float(data.get('updated_at'))
    except (TypeError, ValueError):
        return None
    now = time.time() if now is None else now
    if now - updated > max_age:
        return None
    return data


def loop_state_dir(env=None):
    """Alias for the agent-loop state directory."""
    return state_dir(env)


def has_active_progress_watcher(session_id, env=None):
    """True when this session owns an armed one-shot completion watcher or PR/CI/deploy loop."""
    if not session_id:
        return False
    try:
        paths = sorted(loop_state_dir(env).glob('*.json'))
    except OSError:
        return False
    for path in paths:
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or data.get('session') != session_id:
            continue
        if data.get('once') is True or PROGRESS_WATCHER_CHECK.search(str(data.get('check') or '')):
            return True
    return False


def waiting_on_open_pr_ci(pulse, visible_text):
    """True when a view with only Doing/Review work reports open PR checks still running."""
    breakdown = pulse.get('breakdown') if isinstance(pulse, dict) else None
    if not isinstance(breakdown, dict):
        return False
    try:
        todo = int(breakdown.get('todo') or 0)
        doing = int(breakdown.get('doing') or 0)
        review = int(breakdown.get('review') or 0)
    except (TypeError, ValueError):
        return False
    text = str(visible_text or '')
    return (todo == 0 and (doing + review) > 0
            and bool(PR_LINK.search(text)) and bool(CI_WAITING.search(text)))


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


def once_only_loops(session_id, env=None):
    """The loop names this session armed with `once: true`, sorted, empty when none."""
    if not session_id:
        return []
    try:
        paths = sorted(state_dir(env).glob('*.json'))
    except OSError:
        return []
    found = []
    for path in paths:
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get('session') == session_id and data.get('once') is True:
            found.append(data.get('name') or path.stem)
    return sorted(found)


def has_repo_board_login(cwd, env=None):
    """True when the repo around `cwd` has a Hypertask agent login for this host."""
    if not isinstance(cwd, (str, Path)) or not str(cwd).strip():
        return False
    env = os.environ if env is None else env
    try:
        start = Path(cwd).expanduser().resolve()
    except (OSError, ValueError):
        return False
    path = start
    while not (path / '.git').exists() and path.parent != path:
        path = path.parent
    root = path if (path / '.git').exists() else start
    slug = root.name.lower().strip()
    if not slug:
        return False
    sessions = Path(env.get('HOME') or Path.home()) / '.config/hypertask-agents/credentials/sessions'
    try:
        entries = list(sessions.iterdir())
    except OSError:
        return False
    for entry in entries:
        if not entry.name.lower().startswith(slug):
            continue
        try:
            if entry.is_dir() or entry.stat().st_size > 0:
                return True
        except OSError:
            continue
    return False


def _extract_cmd(obj):
    """Pull a shell command string out of a tool call args payload."""
    if isinstance(obj, str):
        try:
            parsed = json.loads(obj)
        except (TypeError, ValueError):
            parsed = None
        if isinstance(parsed, dict):
            obj = parsed
    if isinstance(obj, dict):
        for key in ('CommandLine', 'command', 'cmd'):
            value = obj.get(key)
            if not isinstance(value, str) or not value.strip():
                continue
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
                if value[0] == '"':
                    try:
                        value = str(json.loads(value))
                    except ValueError:
                        value = value[1:-1]
                else:
                    value = value[1:-1]
            return value
    return ''


def turn_shell_commands(tail):
    """Only executed shell command strings from a transcript tail, never read-only content."""
    commands = []
    for line in str(tail or '').splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        # Antigravity PLANNER_RESPONSE tool calls.
        if entry.get('type') == 'PLANNER_RESPONSE':
            for tool_call in entry.get('tool_calls') or ():
                if not isinstance(tool_call, dict):
                    continue
                if str(tool_call.get('name') or '').lower() not in SHELL_TOOLS:
                    continue
                args = (tool_call.get('args') if tool_call.get('args') is not None
                        else tool_call.get('arguments'))
                command = _extract_cmd(args)
                if command:
                    commands.append(command)
        # Claude Code / message content blocks.
        message = entry.get('message') if isinstance(entry.get('message'), dict) else None
        content = message.get('content') if message is not None else entry.get('content')
        if isinstance(content, list):
            for block in content:
                if not isinstance(block, dict) or block.get('type') != 'tool_use':
                    continue
                if str(block.get('name') or '').lower() not in SHELL_TOOLS:
                    continue
                command = _extract_cmd(block.get('input'))
                if command:
                    commands.append(command)
        # Codex / generic tool call records.
        if entry.get('type') in ('function_call', 'tool_call'):
            if str(entry.get('name') or '').lower() in SHELL_TOOLS:
                command = _extract_cmd(
                    entry.get('arguments') or entry.get('args') or entry.get('input'))
                if command:
                    commands.append(command)
        # Synthetic test shorthand: top-level tool_use without a non-shell tool name.
        if entry.get('type') == 'tool_use':
            name = str(entry.get('name') or '').lower()
            if not name or name in SHELL_TOOLS:
                command = _extract_cmd(entry.get('input') or entry.get('args'))
                if not command and isinstance(entry.get('content'), str):
                    command = entry['content']
                if command:
                    commands.append(command)
    return '\n'.join(commands)


def user_turn(line):
    """True for a real prompt, never a tool result or a sidechain line."""
    try:
        entry = json.loads(line)
    except ValueError:
        return False
    if not isinstance(entry, dict) or entry.get('isSidechain'):
        return False
    if entry.get('type') == 'USER_INPUT':
        return True
    message = entry.get('message') if isinstance(entry.get('message'), dict) else {}
    if (message.get('role') or entry.get('role')) != 'user':
        return False
    content = message.get('content', entry.get('content'))
    if isinstance(content, list):
        kinds = {block.get('type') for block in content if isinstance(block, dict)}
        return bool(kinds - {'tool_result'})
    return True


def recent_transcript_tail(payload):
    """The last 512 KB of transcript, and the slice from the last real user message onward."""
    payload = payload if isinstance(payload, dict) else {}
    path = payload.get('transcript_path') or payload.get('transcriptPath')
    if not isinstance(path, str) or not path.strip():
        return '', ''
    try:
        with Path(path).open('rb') as stream:
            stream.seek(0, os.SEEK_END)
            stream.seek(max(0, stream.tell() - TRANSCRIPT_TAIL))
            chunk = stream.read().decode('utf-8', 'replace')
    except (OSError, ValueError):
        return '', ''
    start, offset = None, 0
    for line in chunk.splitlines(keepends=True):
        if USER_LINE.search(line) and user_turn(line):
            start = offset
        offset += len(line)
    return (chunk[start:] if start is not None else chunk), chunk


def explicitly_blocked(visible_text):
    """True when the reply hands a real decision back to Valentin."""
    return bool(BLOCKED_ESCALATION.search(visible_text or ''))


def stop_timestamp_missing(visible_text):
    """True when a stop/blocked reply carries no local HH:MM on line 1 or its pulse footer."""
    text = visible_text or ''
    lines = [line for line in text.splitlines() if line.strip()]
    first = lines[0] if lines else ''
    if not (explicitly_blocked(text) or STOP_LINE.match(first)):
        return False
    if CLOCK_TIME.search(first):
        return False
    return not any(CLOCK_TIME.search(footer) for footer in PULSE_FOOTER.findall(text))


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
                or OPEN_LABELLED.search(sentence) or BELOW.search(sentence)
                or NEXT_UP.search(sentence)):
            found.append(sentence)
    return found


def latest_user_message(payload):
    """Text of the latest real user prompt in the transcript tail, empty when unknown."""
    turn_tail, _full_tail = recent_transcript_tail(payload)
    if not turn_tail:
        return ''
    first = turn_tail.splitlines()[0] if turn_tail.splitlines() else ''
    try:
        entry = json.loads(first)
    except ValueError:
        return first
    if not isinstance(entry, dict):
        return ''
    message = entry.get('message') if isinstance(entry.get('message'), dict) else {}
    content = message.get('content', entry.get('content'))
    if isinstance(content, list):
        content = ' '.join(str(block.get('text') or '') for block in content
                           if isinstance(block, dict))
    return str(content or '')


def _board_check_module():
    """Load scripts/board-check once so live worker counts share one source of truth."""
    global _BOARD_CHECK
    if _BOARD_CHECK is not None:
        return _BOARD_CHECK
    path = Path(__file__).resolve().parent.parent / 'scripts/board-check'
    try:
        loader = importlib.machinery.SourceFileLoader('board_check', str(path))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        if spec is None:
            return None
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
    except Exception:
        return None
    _BOARD_CHECK = module
    return module


def live_session_worker_count(session_id, env=None):
    """Live running PLAN_PICK_WORKER=1 units for this session, or 0 when unavailable."""
    if not session_id:
        return 0
    module = _board_check_module()
    if module is None:
        return 0
    try:
        counts = module.session_workers(env)
    except Exception:
        return 0
    if not isinstance(counts, dict):
        return 0
    try:
        return int(counts.get(session_id) or 0)
    except (TypeError, ValueError):
        return 0


def drain_violation(visible_text, env=None, payload=None):
    """Loop-off or idle-turn block from fresh session pulse telemetry, or None."""
    env = os.environ if env is None else env
    session = (env.get('MULTIBOT_SESSION_ID') or '').strip()
    if not session or env.get('PLAN_PICK_WORKER') == '1':
        return None
    text = visible_text or ''
    if (BLOCKED_ESCALATION.search(text) or BOARD_CLEARED.search(text)
            or CLEARED.search(text)):
        return None
    pulse = read_session_pulse(session, env)
    if pulse is None:
        return None
    try:
        actionable = int(pulse.get('actionable') or 0)
        active_workers = int(pulse.get('active_workers') or 0)
    except (TypeError, ValueError):
        return None
    if actionable <= 0:
        return None
    turn_tail, _full_tail = recent_transcript_tail(payload)
    turn_commands = turn_shell_commands(turn_tail)
    user_msg = latest_user_message(payload)
    human_question = bool(user_msg and '?' in user_msg and not CLI_LOOP_WAKE.search(user_msg))
    prose = PULSE_FOOTER.sub('', text)
    active = bool(ACTIVE_WORK.search(turn_commands))
    reported = bool(OPEN_REPORT.search(prose) or incomplete_goal_signals(prose))
    if human_question and not active and not reported:
        return None
    if not has_recurring_loop(session, env):
        return DRAIN_LOOP_OFF_MESSAGE
    if active_workers > 0:
        return None
    if has_active_progress_watcher(session, env):
        return None
    if waiting_on_open_pr_ci(pulse, text):
        return None
    if (DETACHED_LAUNCH.search(turn_commands) or TICKET_CLOSED.search(turn_commands)
            or ONCE_START.search(turn_commands)):
        return None
    wake = bool(CLI_LOOP_WAKE.search(user_msg))
    if not (wake or active or reported):
        return None
    if live_session_worker_count(session, env) > 0:
        return None
    return DRAIN_IDLE_MESSAGE


def pulse_footer_missing(visible_text, env=None):
    """True when a fresh board/view pulse file exists but the reply lacks its verified footer."""
    env = os.environ if env is None else env
    session = (env.get('MULTIBOT_SESSION_ID') or '').strip()
    if not session or env.get('PLAN_PICK_WORKER') == '1':
        return False
    pulse = read_session_pulse(session, env)
    if pulse is None:
        return False
    text = visible_text or ''
    scope = (pulse.get('filters') or {}).get('scope')
    if scope in ('view', 'whole-board'):
        return not SCOPED_PULSE_FOOTER.search(text)
    return not PULSE_FOOTER.search(text)


def mission_loop_violation(visible_text, env=None, payload=None):
    """The unfinished sentences a goal-owning session cannot stop on, or [] when it may stop."""
    env = os.environ if env is None else env
    session = (env.get('MULTIBOT_SESSION_ID') or '').strip()
    if not session or env.get('PLAN_PICK_WORKER') == '1':
        return []
    if stop_timestamp_missing(visible_text):
        return [STOP_TIMESTAMP_MESSAGE]
    drain = drain_violation(visible_text, env, payload)
    if drain:
        return [drain]
    if pulse_footer_missing(visible_text, env):
        return [PULSE_FOOTER_MISSING_MESSAGE]
    if has_recurring_loop(session, env):
        return []
    if explicitly_blocked(visible_text or ''):
        return []
    prose = incomplete_goal_signals(visible_text)
    if prose:
        return prose
    if CLEARED.search(visible_text or '') or BOARD_CLEARED.search(visible_text or ''):
        return []
    once_loops = once_only_loops(session, env)
    turn_tail, full_tail = recent_transcript_tail(payload)
    turn_commands = turn_shell_commands(turn_tail)
    if once_loops:
        return [f'only --once loop(s) armed ({", ".join(once_loops)}) with no recurring loop']
    if ONCE_START.search(turn_commands):
        return ['armed a --once agent-loop with no recurring (once=false) mission/board loop']
    cwd = (payload.get('cwd') if isinstance(payload, dict) else None) or ''
    owns_board = (bool(cwd) and has_repo_board_login(cwd, env)) or bool(
        BOARD_CONTEXT.search(turn_shell_commands(full_tail))) or bool(
        BOARD_CONTEXT.search(visible_text or ''))
    if owns_board and ACTIVE_WORK.search(turn_commands):
        return ['shipped or updated board work with no recurring (once=false) mission/board loop armed']
    return []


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
        ('Next up in the queue: ready to kick off invoice split.', 1, 'next up in the queue'),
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
    # VSTA-454: a --once-only timer, and loopless board shipping, are both traps.
    with tempfile.TemporaryDirectory() as raw:
        home = Path(raw, 'home')
        state = Path(raw, 'state')
        state.mkdir()
        transcript = Path(raw, 'turn.jsonl')
        env = {'MULTIBOT_SESSION_ID': 'board-sess', 'AGENT_LOOP_STATE_DIR': str(state),
               'HOME': str(home)}
        clean = 'Vendors overview is live and verified.'
        (state / 'once.json').write_text(json.dumps(
            {'name': 'pecunia-vendors-deploy', 'session': 'board-sess', 'once': True}))
        if not mission_loop_violation(clean, env):
            bad.append('a --once loop alone does not hold a clean shipped reply')
        (state / 'once.json').unlink()
        login = home / '.config/hypertask-agents/credentials/sessions'
        login.mkdir(parents=True)
        (login / 'pecunia-oss-agent-token').write_text('token\n')
        repo = home / 'pecunia-oss'
        (repo / '.git').mkdir(parents=True)
        transcript.write_text(
            json.dumps({'type': 'USER_INPUT', 'content': 'ship the vendors page'}) + '\n'
            + json.dumps({'type': 'tool_use', 'content':
                          'hypertask task move PECU-16 --section Done && git push origin main'})
            + '\n')
        payload = {'cwd': str(repo), 'transcript_path': str(transcript)}
        if not mission_loop_violation(clean, env, payload):
            bad.append('shipped board work passes with no recurring loop')
        for cleared in ('Closed Done; board is clear with 0 open tickets.',
                        'All non-blocked tickets are done.'):
            if mission_loop_violation(cleared, env, payload):
                bad.append(f'a cleared board reply is held: {cleared!r}')
        if mission_loop_violation('No, UK residential rent does not need a monthly invoice.',
                                  env, {'cwd': str(home / 'scratch')}):
            bad.append('a pure Q&A turn is held')
        (state / 'mission.json').write_text(json.dumps(
            {'name': 'pecunia-board', 'session': 'board-sess', 'once': False}))
        if mission_loop_violation(clean, env, payload):
            bad.append('an armed recurring loop still blocks shipped board work')
    # VSTA-461: fresh session pulse telemetry enforces continuous view draining.
    with tempfile.TemporaryDirectory() as raw:
        home = Path(raw, 'home')
        pulses = Path(raw, 'pulse')
        state = Path(raw, 'state')
        pulses.mkdir()
        state.mkdir()
        env = {'MULTIBOT_SESSION_ID': 'drain-sess', 'AGENT_LOOP_STATE_DIR': str(state),
               'BOARD_PULSE_DIR': str(pulses), 'HOME': str(home),
               'BOARD_PULSE_WORKERS_JSON': '{}'}
        wake = Path(raw, 'wake.jsonl')
        wake.write_text(json.dumps({
            'type': 'USER_INPUT', 'content': '[Message from CLI] drain the view'}) + '\n')
        detached = Path(raw, 'detached.jsonl')
        detached.write_text(
            json.dumps({'type': 'USER_INPUT', 'content': '[Message from CLI] drain the view'})
            + '\n' + json.dumps({'type': 'tool_use', 'content':
                                  'plan-pick --detached --run VSTA-1'}) + '\n')
        clean = ('Checked the board.\n\nOpen: 5 · Done: 1h 0 · 3h 0 · 6h 0 · 12h 0 · Loop: on (5m) · 20:05 CET')

        def pulse(**fields):
            (pulses / 'session-drain-sess.json').write_text(json.dumps(
                {'updated_at': time.time(), **fields}))

        pulse(open=5, actionable=5, active_workers=0)
        if mission_loop_violation(clean, env) != [DRAIN_LOOP_OFF_MESSAGE]:
            bad.append('actionable pulse with Loop: OFF is not blocked')
        # VSTA-482: a pure human question with Loop: OFF and actionable tickets passes.
        question = Path(raw, 'monzo-question.jsonl')
        question.write_text(json.dumps({
            'type': 'USER_INPUT',
            'content': 'Did you ever reply to me when I asked how we can remove Monzo?'}) + '\n')
        answer = '**No, I never replied to the Monzo question.**\n\n' + clean
        if mission_loop_violation(answer, env, {'transcript_path': str(question)}):
            bad.append('VSTA-482: pure human question with Loop: OFF is held')
        (state / 'view.json').write_text(json.dumps(
            {'name': 'view', 'session': 'drain-sess', 'once': False}))
        if mission_loop_violation(clean, env, {'transcript_path': str(wake)}) != [
                DRAIN_IDLE_MESSAGE]:
            bad.append('idle loop-wake turn with actionable tickets is not blocked')
        # VSTA-470: live systemd workers override a stale cached active_workers: 0.
        live = {**env, 'BOARD_PULSE_WORKERS_JSON': json.dumps({'drain-sess': 2})}
        if mission_loop_violation(clean, live, {'transcript_path': str(wake)}):
            bad.append('VSTA-470: live detached workers still blocked a drain turn')
        for raw in ('{}', 'null'):
            idle = {**env, 'BOARD_PULSE_WORKERS_JSON': raw}
            if mission_loop_violation(clean, idle, {'transcript_path': str(wake)}) != [
                    DRAIN_IDLE_MESSAGE]:
                bad.append(f'VSTA-470: BOARD_PULSE_WORKERS_JSON={raw} is allowed')
        if mission_loop_violation(clean, env, {'transcript_path': str(detached)}):
            bad.append('a turn that launched plan-pick --detached is held')
        pulse(open=20, actionable=20, active_workers=4)
        if mission_loop_violation(clean, env, {'transcript_path': str(wake)}):
            bad.append('a view with active workers is held')
        pulse(open=5, actionable=0, active_workers=0)
        if mission_loop_violation(clean, env, {'transcript_path': str(wake)}):
            bad.append('a gated queue with zero actionable tickets is held')
        pulse(open=5, actionable=5, active_workers=0)
        blocked = (
            'Blocked on you (20:05 CET): waiting on Valentin for the design pick.\n\n'
            'Open: 5 · Done: 1h 0 · 3h 0 · 6h 0 · 12h 0 · Loop: on (5m) · 20:05 CET'
        )
        if mission_loop_violation(blocked, env, {'transcript_path': str(wake)}):
            bad.append('an explicit Blocked: escalation is held')
        pulse(updated_at=time.time() - 3600, open=5, actionable=5, active_workers=0)
        if mission_loop_violation(clean, env, {'transcript_path': str(wake)}):
            bad.append('a stale pulse does not fail open')
    # VSTA-462: every stop or blocked announcement carries the real local time.
    with tempfile.TemporaryDirectory() as raw:
        env = {'MULTIBOT_SESSION_ID': 'stop-sess', 'AGENT_LOOP_STATE_DIR': raw,
               'HOME': raw}
        untimed = 'Blocked: waiting on Valentin for the design pick.'
        if mission_loop_violation(untimed, env) != [STOP_TIMESTAMP_MESSAGE]:
            bad.append('an untimed blocked reply is not blocked')
        for text in (
                'Blocked on you (20:05 CET): waiting on Valentin for the design pick.',
                'Stopped at 20:05 CET: board is clear.',
                'Paused at 19:58: waiting on CI.',
                'Blocked: waiting on Valentin.\n\nBoard: [Vstack]'
                '(https://app.hypertask.ai/project?id=13556) Open: 1 · Done: 1h 0'
                ' · 3h 0 · 6h 0 · 12h 0 · Loop: on (5m) · 20:05 CET'):
            if mission_loop_violation(text, env):
                bad.append(f'a timestamped stop is held: {text!r}')
        for text in (
                'Stopped: board is clear.',
                'Paused: waiting on CI.',
                'Blocked: waiting on Valentin.\n\nBoard: [Vstack]'
                '(https://app.hypertask.ai/project?id=13556) Open: 1 · Done: 1h 0'
                ' · 3h 0 · 6h 0 · 12h 0 · Loop: on (5m)'):
            if mission_loop_violation(text, env) != [STOP_TIMESTAMP_MESSAGE]:
                bad.append(f'an untimed stop is not blocked: {text!r}')
        if mission_loop_violation('Checked the board and shipped the fix.', env):
            bad.append('a normal active reply is held by the stop timestamp check')
    # VSTA-468/469: active PR/CI/deploy progress is not an idle view drain.
    with tempfile.TemporaryDirectory() as raw:
        home = Path(raw, 'home')
        pulses = Path(raw, 'pulse')
        state = Path(raw, 'state')
        pulses.mkdir()
        state.mkdir()
        env = {'MULTIBOT_SESSION_ID': 'progress-sess', 'AGENT_LOOP_STATE_DIR': str(state),
               'BOARD_PULSE_DIR': str(pulses), 'HOME': str(home),
               'BOARD_PULSE_WORKERS_JSON': '{}'}
        wake = Path(raw, 'wake.jsonl')
        wake.write_text(json.dumps({
            'type': 'USER_INPUT', 'content': '[Message from CLI] drain the view'}) + '\n')
        footer = ('Open: 1 · Done: 1h 0 · 3h 0 · 6h 0 · 12h 0 · Loop: on (5m) · 20:05 CET')
        clean = f'Checked the board.\n\n{footer}'
        pr_reply = (
            'Waiting on CI for https://github.com/o/r/pull/42 running workflow actions.\n\n'
            + footer)

        def pulse(**fields):
            (pulses / 'session-progress-sess.json').write_text(json.dumps(
                {'updated_at': time.time(), **fields}))

        pulse(actionable=1, active_workers=0)
        (state / 'board.json').write_text(json.dumps(
            {'name': 'board', 'session': 'progress-sess', 'once': False}))
        (state / 'pr-watch.json').write_text(json.dumps({
            'name': 'pr-watch', 'session': 'progress-sess', 'once': True,
            'check': 'agent-loop check pr --repo o/r --pr 42 --mode ready'}))
        if mission_loop_violation(clean, env, {'transcript_path': str(wake)}):
            bad.append('VSTA-468: armed agent-loop check pr watcher still blocks')
        (state / 'pr-watch.json').unlink()
        (state / 'deploy-watch.json').write_text(json.dumps({
            'name': 'deploy-watch', 'session': 'other-sess', 'once': True,
            'check': 'agent-loop check deploy --repo o/r'}))
        if mission_loop_violation(clean, env, {'transcript_path': str(wake)}) != [
                DRAIN_IDLE_MESSAGE]:
            bad.append('VSTA-468: another session deploy watcher unblocks this session')
        (state / 'deploy-watch.json').unlink()
        (state / 'board.json').unlink()
        (state / 'pr-only.json').write_text(json.dumps({
            'name': 'pr-only', 'session': 'progress-sess', 'once': True,
            'check': 'agent-loop check pr --repo o/r --pr 42'}))
        if mission_loop_violation(clean, env, {'transcript_path': str(wake)}) != [
                DRAIN_LOOP_OFF_MESSAGE]:
            bad.append('VSTA-468: PR watcher without a recurring loop bypasses Loop: OFF')
        (state / 'pr-only.json').unlink()
        (state / 'board.json').write_text(json.dumps(
            {'name': 'board', 'session': 'progress-sess', 'once': False}))
        pulse(actionable=2, active_workers=0, breakdown={'todo': 0, 'doing': 2, 'review': 0})
        if mission_loop_violation(pr_reply, env, {'transcript_path': str(wake)}):
            bad.append('VSTA-469: reply reporting open PR CI is blocked')
        pulse(actionable=3, active_workers=0, breakdown={'todo': 1, 'doing': 2, 'review': 0})
        if mission_loop_violation(pr_reply, env, {'transcript_path': str(wake)}) != [
                DRAIN_IDLE_MESSAGE]:
            bad.append('VSTA-469: todo card with a PR CI reply is allowed')
        pulse(actionable=2, active_workers=0, breakdown={'todo': 0, 'doing': 2, 'review': 0})
        if mission_loop_violation(clean, env, {'transcript_path': str(wake)}) != [
                DRAIN_IDLE_MESSAGE]:
            bad.append('VSTA-469: abandoned Doing cards with no PR link are allowed')
    # VSTA-472: read-only file contents never trip shell-command detectors.
    with tempfile.TemporaryDirectory() as raw:
        home = Path(raw, 'home')
        state = Path(raw, 'state')
        state.mkdir()
        login = home / '.config/hypertask-agents/credentials/sessions'
        login.mkdir(parents=True)
        (login / 'vstack-agent-token').write_text('token\n')
        repo = home / 'vstack'
        (repo / '.git').mkdir(parents=True)
        env = {'MULTIBOT_SESSION_ID': 'vsta-472-sess',
               'AGENT_LOOP_STATE_DIR': str(state), 'HOME': str(home),
               'BOARD_PULSE_DIR': str(Path(raw, 'pulse')),
               'BOARD_PULSE_WORKERS_JSON': '{}'}
        antigravity = Path(raw, 'antigravity.jsonl')
        antigravity.write_text('\n'.join([
            json.dumps({'type': 'USER_INPUT', 'content': 'review the skill'}),
            json.dumps({'type': 'PLANNER_RESPONSE', 'tool_calls': [
                {'name': 'read_file', 'args': {'Path': 'skills/valentin-mode/SKILL.md'}},
                {'name': 'run_command', 'args': {
                    'CommandLine': 'gh api repos/o/r/pulls?per_page=30'}},
                {'name': 'run_command', 'args': {'CommandLine': 'curl -s https://example.com'}},
            ]}),
            json.dumps({'type': 'GENERIC', 'content': (
                'skills/valentin-mode/SKILL.md plan-pick --detached --run ... '
                'agent-loop start --name x --once hypertask task create board-check')}),
        ]) + '\n')
        commands = turn_shell_commands(antigravity.read_text())
        if commands != 'gh api repos/o/r/pulls?per_page=30\ncurl -s https://example.com':
            bad.append(f'VSTA-472: shell commands extracted wrong: {commands!r}')
        clean = 'Checked the skill and the open PRs.'
        if mission_loop_violation(clean, env, {
                'cwd': str(repo), 'transcript_path': str(antigravity)}):
            bad.append('VSTA-472: read-only Antigravity turn is blocked')
        claude = Path(raw, 'claude.jsonl')
        claude.write_text('\n'.join([
            json.dumps({'type': 'user', 'message': {'role': 'user', 'content': [
                {'type': 'text', 'text': 'review the skill'}]}}),
            json.dumps({'type': 'assistant', 'message': {'role': 'assistant', 'content': [
                {'type': 'tool_use', 'id': 't1', 'name': 'Read',
                 'input': {'file_path': 'skills/valentin-mode/SKILL.md'}}]}}),
            json.dumps({'type': 'user', 'message': {'role': 'user', 'content': [
                {'type': 'tool_result', 'tool_use_id': 't1', 'content': (
                    'plan-pick --detached --run ... agent-loop start --once board-check')}]}}),
            json.dumps({'type': 'assistant', 'message': {'role': 'assistant', 'content': [
                {'type': 'tool_use', 'id': 't2', 'name': 'Bash',
                 'input': {'command': 'curl -s https://example.com'}}]}}),
        ]) + '\n')
        if mission_loop_violation(clean, env, {
                'cwd': str(repo), 'transcript_path': str(claude)}):
            bad.append('VSTA-472: read-only Claude Code turn is blocked')
        real_ag = Path(raw, 'real-ag.jsonl')
        real_ag.write_text('\n'.join([
            json.dumps({'type': 'USER_INPUT', 'content': 'ship it'}),
            json.dumps({'type': 'PLANNER_RESPONSE', 'tool_calls': [
                {'name': 'run_command', 'args': {'CommandLine': (
                    'hypertask task update VSTA-1 --section Done && git push origin main')}}]}),
        ]) + '\n')
        if not mission_loop_violation(clean, env, {
                'cwd': str(repo), 'transcript_path': str(real_ag)}):
            bad.append('VSTA-472: real Antigravity shell work is not blocked')
        real_claude = Path(raw, 'real-claude.jsonl')
        real_claude.write_text('\n'.join([
            json.dumps({'type': 'user', 'message': {'role': 'user', 'content': 'ship it'}}),
            json.dumps({'type': 'assistant', 'message': {'role': 'assistant', 'content': [
                {'type': 'tool_use', 'name': 'Bash', 'input': {
                    'command': 'agent-loop start --name x --once'}}]}}),
        ]) + '\n')
        if not mission_loop_violation(clean, env, {
                'cwd': str(repo), 'transcript_path': str(real_claude)}):
            bad.append('VSTA-472: real Claude Bash tool call is not blocked')
    print('mission_loop_guard self-test ok' if not bad else f'mission_loop_guard self-test FAILED {bad}')
    return 1 if bad else 0


def main():
    if os.sys.argv[1:] == ['--self-test']:
        return self_test()
    # Only --self-test: the guard runs through hooks/no-bare-ids.py, which owns the hook contract.
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
