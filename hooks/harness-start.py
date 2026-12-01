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
    'pushing, or opening a PR, run /ship-ready and fix every failing item '
    '(run /create-verification-skill when verify is red).')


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
