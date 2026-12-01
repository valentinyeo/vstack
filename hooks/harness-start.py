#!/usr/bin/env python3
"""Inject valentin-mode's version and load instruction once at harness startup."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def start_text(home, harness):
    bases = {'codex': '.codex/skills', 'agy': '.gemini/config/skills'}
    skill = home / bases[harness] / 'valentin-mode/SKILL.md'
    if not skill.is_file():
        skill = home / '.claude/skills/valentin-mode/SKILL.md'
    version = ''
    for script in (home / '.local/state/vstack/skills/valentin-mode/version.sh',
                   home / '.local/share/vstack/skills/valentin-mode/version.sh',
                   ROOT / 'skills/valentin-mode/version.sh'):
        if script.is_file():
            try:
                result = subprocess.run(['sh', str(script)], capture_output=True,
                                        text=True, timeout=2)
                version = result.stdout.strip().splitlines()[0] if result.stdout.strip() else ''
            except (OSError, subprocess.SubprocessError):
                pass
            break
    path = '~/' + str(skill.relative_to(home))
    return (version + '\n\n' if version else '') + (
        'This session runs /valentin-mode, which is built on pstack poteto-mode. '
        'Follow poteto-mode first: read its SKILL.md, playbooks, principles, '
        'unslop and verification steps before doing the work. '
        f'Then read {path} in full before your first reply. '
        'Name the valentin-mode version in that reply.')


def answer(payload, home, harness):
    session = payload.get('session_id') or payload.get('conversationId')
    # Without a session id, injecting is safer than suppressing every future chat.
    if isinstance(session, str) and session.strip():
        key = hashlib.sha256(session.encode()).hexdigest()[:32]
        mark = home / '.local/state/vstack/harness-start' / key
        mark.parent.mkdir(parents=True, exist_ok=True)
        try:
            mark.touch(exist_ok=False)
        except FileExistsError:
            return {}
    text = start_text(home, harness)
    if harness == 'agy':
        return {'injectSteps': [{'systemMessage': {'systemMessage': text}}],
                'terminationBehavior': ''}
    return {'hookSpecificOutput': {'hookEventName': 'SessionStart', 'additionalContext': text}}


def self_test():
    with tempfile.TemporaryDirectory() as raw:
        home = Path(raw)
        script = home / '.local/state/vstack/skills/valentin-mode/version.sh'
        script.parent.mkdir(parents=True)
        script.write_text('echo "valentin-mode v999 (latest)"\n')
        for harness in ('codex', 'agy'):
            payload = {'session_id': harness}
            result = answer(payload, home, harness)
            text = json.dumps(result)
            assert 'valentin-mode v999 (latest)' in text
            assert 'valentin-mode/SKILL.md' in text
            assert 'poteto-mode' in text, 'startup text must mandate poteto-mode first'
            assert 'before your first reply' in text
            assert answer(payload, home, harness) == {}
    print('harness-start self-test ok')
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--harness', choices=('codex', 'agy'), default='codex')
    parser.add_argument('--event', choices=('start',), default='start')
    parser.add_argument('--self-test', action='store_true')
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    try:
        payload = json.loads(sys.stdin.read() or '{}')
        result = answer(payload if isinstance(payload, dict) else {}, Path.home(), args.harness)
    except (OSError, ValueError, TypeError):
        result = {}
    print(json.dumps(result))
    return 0


if __name__ == '__main__':
    sys.exit(main())
