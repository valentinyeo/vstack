#!/usr/bin/env python3
"""Give a chat the valentin-mode version once, and one line when it changes."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mission_loop_guard import has_recurring_loop, has_repo_board_login
from verification_skill_guard import formal_skills, repo_root, verify_skills

ROOT = Path(__file__).resolve().parents[1]
SKILLS = {'agy': '.gemini/config/skills/valentin-mode/SKILL.md',
          'codex': '.codex/skills/valentin-mode/SKILL.md',
          'claude': '.claude/skills/valentin-mode/SKILL.md'}
EVENTS = {'start': 'SessionStart', 'prompt': 'UserPromptSubmit'}
FALLBACK = '.claude/skills/valentin-mode/SKILL.md'


def version_line(home):
    for script in (home / '.local/state/vstack/skills/valentin-mode/version.sh',
                   home / '.local/share/vstack/skills/valentin-mode/version.sh',
                   ROOT / 'skills/valentin-mode/version.sh'):
        if not script.is_file():
            continue
        try:
            result = subprocess.run(['sh', str(script)], capture_output=True,
                                    text=True, timeout=5)
        except (OSError, subprocess.SubprocessError):
            return ''
        return result.stdout.strip().splitlines()[0] if result.stdout.strip() else ''
    return ''


def version_token(line):
    """v130 for a standard line; the whole line when the version is unusual."""
    match = re.search(r'v\d+', line)
    return match.group(0) if match else line.strip()


def skill_path(home, harness):
    skill = home / SKILLS[harness]
    if not skill.is_file():
        skill = home / FALLBACK
    return '~/' + str(skill.relative_to(home))


def start_text(line, path):
    return (line + '\n\n' if line else '') + (
        'This session runs /valentin-mode, which is built on pstack poteto-mode. '
        'Follow poteto-mode first: read its SKILL.md, playbooks, principles, unslop '
        'and verification steps before doing the work. '
        f'Read {path} in full before your first reply. '
        'Name the valentin-mode version in that reply.')


READINESS_GATE = (
    'You may answer pure questions immediately, but before editing code, committing, '
    'pushing, opening or merging a PR, run /ship-ready and fix every failing item '
    '(run /create-verification-skill when verify is red; /create-formal-verification-skill '
    'when formal-verify is red). When skills drift, run /maintain-verification-skill '
    'or /maintain-formal-verification-skill to repair their repo paths.')


def in_git_repo(start):
    """A plain parent walk, so a chat outside git costs no subprocess at all."""
    path = start
    while True:
        if (path / '.git').exists():
            return True
        if path.parent == path:
            return False
        path = path.parent


def readiness_text(cwd, home):
    """Turn-one readiness audit: a red line when red, nothing when green or unknown."""
    try:
        start = Path(cwd if isinstance(cwd, str) and cwd.strip() else os.getcwd()).expanduser()
        start = start.resolve()
        if not start.is_dir() or not in_git_repo(start):
            return ''
        for command in (home / '.local/bin/ship-ready-check',
                        ROOT / 'skills/ship-ready/ship-ready-check'):
            if not command.is_file():
                continue
            result = subprocess.run([sys.executable, str(command), '--repo', str(start),
                                     '--quiet-ok'], capture_output=True, text=True,
                                    timeout=2, env={**os.environ, 'HOME': str(home)})
            line = result.stdout.strip()
            if result.returncode != 0 and line:
                return '\n\n' + line + '\n' + READINESS_GATE
            return ''
    except (OSError, subprocess.SubprocessError, ValueError):
        return ''
    return ''


def git_root(path_str):
    """The repo root above a directory, by parent walk. No subprocess at all."""
    try:
        start = Path(path_str).expanduser().resolve()
    except (OSError, ValueError):
        return None
    path = start
    while True:
        if (path / '.git').exists():
            return path
        if path.parent == path:
            break
        path = path.parent
    return start if start.is_dir() else None


DUPLICATE_TAIL = '. Stop, do not edit shared files, and alert Valentin immediately.'

# VSTA-454: a board-owning repo whose session armed only a --once timer goes idle overnight.
MISSION_LOOP_TAIL = (
    '\n\nMission loop missing: this repo has a Hypertask board login, and this session has no '
    'recurring (once=false) agent-loop armed. Arm a recurring board loop '
    '(`~/.local/bin/agent-loop start --name <repo>-board --session "$MULTIBOT_SESSION_ID" '
    '--every 5m --max-silent 0 --check "~/.local/bin/agent-loop check board ..." '
    '--prompt "..."`) on turn 1 so open tickets never stall overnight.')


def mission_loop_text(cwd, home, env=None):
    """Warn on turn one when a board-owning repo has no recurring loop armed."""
    env = env if env is not None else os.environ
    session = (env.get('MULTIBOT_SESSION_ID') or '').strip()
    if not session or env.get('PLAN_PICK_WORKER') == '1':
        return ''
    if not isinstance(cwd, str) or not cwd.strip():
        return ''
    try:
        start = Path(cwd).expanduser()
    except (OSError, ValueError):
        return ''
    if not start.is_dir() or not in_git_repo(start):
        return ''
    scoped = {**env, 'HOME': str(home)}
    if not has_repo_board_login(start, scoped):
        return ''
    if has_recurring_loop(session, scoped):
        return ''
    return MISSION_LOOP_TAIL


def duplicate_session_text(cwd, home, env=None):
    """Warn when another live session shares this title or this git repo."""
    env = env if env is not None else os.environ
    my_id = env.get('MULTIBOT_SESSION_ID', '').strip()
    if not my_id:
        return ''
    multibotd = Path(env.get('MULTIBOT_BIN') or home / '.multibot/multibotd')
    if not multibotd.is_file():
        return ''
    try:
        result = subprocess.run([str(multibotd), 'sessions', 'list', '--json'],
                                capture_output=True, text=True, timeout=2)
        sessions = json.loads(result.stdout or '[]')
    except (OSError, subprocess.SubprocessError, ValueError):
        return ''
    if not isinstance(sessions, list):
        return ''
    me = next((item for item in sessions
               if isinstance(item, dict) and item.get('id') == my_id), None)
    my_title = (me.get('title') or '').strip().lower() if me else ''
    my_cwd = ((me.get('cwd') if me else None)
              or (cwd if isinstance(cwd, str) and cwd.strip() else ''))
    my_root = git_root(my_cwd) if my_cwd else None
    conflicts = []
    for other in sessions:
        if not isinstance(other, dict) or other.get('id') == my_id:
            continue
        if other.get('archived') or other.get('working') is not True:
            continue
        if other.get('agent') == 'shell' or str(other.get('id', '')).startswith('term-'):
            continue
        similar = bool(my_title) and (other.get('title') or '').strip().lower() == my_title
        if not similar and my_root is not None and other.get('cwd'):
            similar = git_root(other.get('cwd')) == my_root
        if similar:
            conflicts.append(other)
    if not conflicts:
        return ''
    listed = '; '.join(
        f'"{(item.get("title") or "").strip()}" ({item.get("id")}, '
        f'{item.get("agent") or "?"} in {item.get("cwd") or "?"})' for item in conflicts)
    return '\n\nWARNING: Duplicate live session detected: ' + listed + DUPLICATE_TAIL


def update_text(seen, current, path):
    if seen:
        return f'Valentin mode updated from {seen} to {current}. Re-read {path} before continuing.'
    return f'Valentin mode updated to {current}. Re-read {path} before continuing.'


def write_marker(mark, token):
    mark.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=str(mark.parent), prefix=mark.name + '.')
    try:
        with os.fdopen(handle, 'w') as output:
            output.write(token + '\n')
        os.replace(temporary, mark)
    except OSError:
        Path(temporary).unlink(missing_ok=True)


def answer(payload, home, harness, event='start'):
    line = version_line(home)
    current = version_token(line)
    path = skill_path(home, harness)
    text = start_text(line, path)
    repo = repo_root(payload.get('cwd'))
    skills = verify_skills(repo) + formal_skills(repo) if repo else []
    mandatory = ('\nMandatory: read/run ' + ', '.join(str(p.relative_to(repo)) for p in skills) +
                 '; pacer-guard blocks pushing, PR creation/merge and closing Done until used; maintain '
                 'changed verified code via /maintain-verification-skill / /maintain-formal-verification-skill.') if skills else ''
    text += mandatory
    session = payload.get('session_id') or payload.get('conversationId')
    # Without a session id, injecting is safer than suppressing every future chat.
    if isinstance(session, str) and session.strip():
        key = hashlib.sha256(session.encode()).hexdigest()[:32]
        mark = home / '.local/state/vstack/harness-start' / key
        try:
            seen = mark.read_text().strip()
        except OSError:
            seen = None  # No marker (or an unreadable one): treat as a fresh chat.
        if seen is not None and (not current or seen == current):
            return {}
        if seen is not None:
            text = update_text(seen, current, path)
        else:
            # Turn one only: the audit never runs again once the marker exists.
            text += readiness_text(payload.get('cwd'), home)
            text += duplicate_session_text(payload.get('cwd'), home)
            text += mission_loop_text(payload.get('cwd'), home)
        write_marker(mark, current)
    if harness == 'agy':
        return {'injectSteps': [{'systemMessage': {'systemMessage': text}}],
                'terminationBehavior': ''}
    return {'hookSpecificOutput': {'hookEventName': EVENTS[event], 'additionalContext': text}}


def self_test():
    with tempfile.TemporaryDirectory() as raw:
        home = Path(raw)
        script = home / '.local/state/vstack/skills/valentin-mode/version.sh'
        script.parent.mkdir(parents=True)
        script.write_text('echo "valentin-mode v999 (latest)"\n')
        for harness in ('agy', 'claude', 'codex'):
            for event in ('start', 'prompt'):
                payload = {'session_id': f'{harness}-{event}'}
                text = json.dumps(answer(payload, home, harness, event))
                assert 'valentin-mode v999 (latest)' in text, harness
                assert 'valentin-mode/SKILL.md' in text, harness
                assert 'poteto-mode' in text, 'startup text must mandate poteto-mode first'
                assert 'before your first reply' in text
                assert answer(payload, home, harness, event) == {}
        session = {'session_id': 'bump'}
        answer(session, home, 'claude', 'prompt')
        script.write_text('echo "valentin-mode v1000 (latest)"\n')
        bumped = json.dumps(answer(session, home, 'claude', 'prompt'))
        assert 'updated from v999 to v1000' in bumped, bumped
        assert answer(session, home, 'claude', 'prompt') == {}
        legacy = {'session_id': 'legacy'}
        key = hashlib.sha256(b'legacy').hexdigest()[:32]
        mark = home / '.local/state/vstack/harness-start' / key
        mark.parent.mkdir(parents=True, exist_ok=True)
        mark.write_text('')
        first = json.dumps(answer(legacy, home, 'codex', 'prompt'))
        assert 'Valentin mode updated to v1000.' in first, first
        assert mark.read_text().strip() == 'v1000'
        assert answer(legacy, home, 'codex', 'prompt') == {}
        # Turn-one readiness audit: red inside an unready repo, silent when green.
        repo = home / 'repo'
        (repo / '.git').mkdir(parents=True)
        check = home / '.local/bin/ship-ready-check'
        check.parent.mkdir(parents=True, exist_ok=True)
        check.write_text('import sys\nsys.exit(0)\n')
        assert readiness_text(str(repo), home) == ''
        check.write_text('print("Ship readiness: verify; run /ship-ready")\nraise SystemExit(1)\n')
        red = readiness_text(str(repo), home)
        assert 'Ship readiness: verify' in red and 'before editing code' in red, red
        assert readiness_text(str(home), home) == '', 'a directory outside git costs nothing'
        assert readiness_text(str(home / 'missing'), home) == ''
        audited = json.dumps(answer({'session_id': 'audit', 'cwd': str(repo)}, home, 'codex'))
        assert 'Ship readiness: verify' in audited, audited
        repeat = json.dumps(answer({'session_id': 'audit', 'cwd': str(repo)}, home, 'codex'))
        assert repeat == '{}', 'the audit runs on turn one only'
        skill = repo / '.agents/skills/verify-local/SKILL.md'
        skill.parent.mkdir(parents=True)
        skill.write_text('Drive verification.\n')
        mandatory = json.dumps(answer({'session_id': 'skills', 'cwd': str(repo)}, home, 'claude'))
        assert '.agents/skills/verify-local/SKILL.md' in mandatory and 'pacer-guard blocks' in mandatory
        assert '/maintain-formal-verification-skill' in mandatory
        assert answer({'session_id': 'skills', 'cwd': str(repo)}, home, 'claude') == {}
        # Duplicate live session: a fake daemon, never the real one.
        other = home / 'other'
        (repo / 'sub').mkdir()
        (other / '.git').mkdir(parents=True)
        daemon = home / 'fake-multibotd'
        sessions = [
            {'id': 'me', 'title': 'Fix the widget', 'cwd': str(repo), 'working': True},
            {'id': 'twin', 'title': 'fix the WIDGET', 'cwd': str(home / 'elsewhere'),
             'agent': 'claude', 'working': True},
            {'id': 'sibling', 'title': 'Something else', 'cwd': str(repo / 'sub'),
             'agent': 'codex', 'working': True},
            {'id': 'archived', 'title': 'Fix the widget', 'cwd': str(home), 'archived': True,
             'agent': 'claude', 'working': True},
            {'id': 'idle', 'title': 'Fix the widget', 'cwd': str(home), 'agent': 'claude',
             'working': False},
            {'id': 'shell', 'title': 'Fix the widget', 'cwd': str(home), 'agent': 'shell',
             'working': True},
            {'id': 'term-7', 'title': 'Fix the widget', 'cwd': str(home), 'agent': 'claude',
             'working': True},
            {'id': 'me', 'title': 'Fix the widget', 'cwd': str(repo), 'working': True},
            {'id': 'far', 'title': 'Unrelated', 'cwd': str(other), 'agent': 'claude',
             'working': True},
        ]
        daemon.write_text('#!/bin/sh\ncat <<\'EOF\'\n' + json.dumps(sessions) + '\nEOF\n')
        daemon.chmod(0o755)
        dup_env = {'MULTIBOT_SESSION_ID': 'me', 'MULTIBOT_BIN': str(daemon)}
        warned = duplicate_session_text(str(repo), home, dup_env)
        assert warned.startswith('\n\nWARNING: Duplicate live session detected: '), warned
        assert '"fix the WIDGET" (twin, claude in ' in warned, warned
        assert '(sibling, codex in ' in warned, warned
        assert warned.endswith(DUPLICATE_TAIL), warned
        assert 'archived' not in warned and 'idle' not in warned, warned
        assert 'shell' not in warned and 'term-7' not in warned, warned
        assert 'far' not in warned and 'Unrelated' not in warned, warned
        # A title alone or a repo alone each flag; no session id means no check.
        assert duplicate_session_text(str(repo), home, {}) == '', 'unset id stays silent'
        assert duplicate_session_text(str(repo), home, {'MULTIBOT_SESSION_ID': ''}) == ''
        assert duplicate_session_text(str(repo), home, {'MULTIBOT_SESSION_ID': 'me',
                                                        'MULTIBOT_BIN': str(home / 'gone')}) == ''
        daemon.write_text('#!/bin/sh\nexit 3\n')
        assert duplicate_session_text(str(repo), home, dup_env) == '', 'a failing daemon is silent'
        daemon.write_text('#!/bin/sh\necho not-json\n')
        assert duplicate_session_text(str(repo), home, dup_env) == '', 'bad JSON is silent'
        daemon.write_text('#!/bin/sh\necho "{}"\n')
        assert duplicate_session_text(str(repo), home, dup_env) == '', 'non-list JSON is silent'
        daemon.write_text('#!/bin/sh\ncat <<\'EOF\'\n' + json.dumps(sessions) + '\nEOF\n')
        os.environ.update(dup_env)
        try:
            once = json.dumps(answer({'session_id': 'dup', 'cwd': str(repo)}, home, 'codex'))
            assert 'Duplicate live session detected' in once, once
            assert answer({'session_id': 'dup', 'cwd': str(repo)}, home, 'codex') == {}, 'turn one only'
        finally:
            for key in dup_env:
                del os.environ[key]
        # VSTA-454: a board-owning repo without a recurring loop gets one line on turn one.
        login = home / '.config/hypertask-agents/credentials/sessions'
        login.mkdir(parents=True)
        (login / 'boardrepo-agent-token').write_text('token\n')
        board = home / 'boardrepo'
        (board / '.git').mkdir(parents=True)
        loop_env = {**os.environ, 'MULTIBOT_SESSION_ID': 'loop-sess',
                    'AGENT_LOOP_STATE_DIR': str(home / 'loops')}
        loop_env.pop('PLAN_PICK_WORKER', None)
        (home / 'loops').mkdir()
        saved = {key: os.environ.get(key) for key in ('MULTIBOT_SESSION_ID',
                                                       'AGENT_LOOP_STATE_DIR', 'PLAN_PICK_WORKER')}
        os.environ.update(loop_env)
        os.environ.pop('PLAN_PICK_WORKER', None)
        try:
            missing = json.dumps(answer({'session_id': 'loop-missing', 'cwd': str(board)},
                                        home, 'codex'))
            assert 'Mission loop missing:' in missing, missing
            Path(home / 'loops/board.json').write_text(json.dumps(
                {'name': 'boardrepo-board', 'session': 'loop-sess', 'once': False}))
            armed = json.dumps(answer({'session_id': 'loop-armed', 'cwd': str(board)}, home, 'codex'))
            assert 'Mission loop missing:' not in armed, armed
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
    print('harness-start self-test ok')
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--harness', choices=tuple(SKILLS), default='codex')
    parser.add_argument('--event', choices=tuple(EVENTS), default='start')
    parser.add_argument('--self-test', action='store_true')
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    try:
        payload = json.loads(sys.stdin.read() or '{}')
        result = answer(payload if isinstance(payload, dict) else {},
                        Path.home(), args.harness, args.event)
    except (OSError, ValueError, TypeError):
        result = {}
    print(json.dumps(result))
    return 0


if __name__ == '__main__':
    sys.exit(main())
