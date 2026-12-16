#!/usr/bin/env python3
"""Attack-the-Premise push retry guard shared across worktrees of a repo."""
from importlib import import_module
import fcntl
import json
import os
from pathlib import Path
import re
import shlex
import sys
import tempfile
import time

DEFAULT_BRANCHES = ('main', 'master', 'production')
SESSION_WILDCARD = '*'
READ_ONLY = ('cat', 'head', 'tail', 'less', 'more')
# A red CI or verifier line, escaped or not, means the last push is not proven yet.
FAILURE_SIGNAL = re.compile(
    r'\\?"conclusion\\?"\s*:\s*\\?"failure\\?"'
    r'|\\?"state\\?"\s*:\s*\\?"(?:failure|error)\\?"'
    r'|pstack-verifier[^\n]{0,200}?fail|VERDICT[^\n]{0,80}?FAIL', re.I)
EVIDENCE_CMD = re.compile(r'/actions/(?:artifacts|jobs/\d+/logs)', re.I)
EVIDENCE_DIR = re.compile(r'/(?:tmp|\.audit)/', re.I)
EVIDENCE_WORD = re.compile(r'verifier|evidence|plan|ci-log', re.I)
RETRY_KEY = '_push_retry'
BLIND_RETRY = ('Blind retry blocked (Attack the Premise): CI or verifier failed since your last '
               'push. Inspect failed run logs or download verifier artifacts '
               '(gh run view --log-failed or gh run download) before pushing another retry.')
CIRCUIT_BREAKER = ('Two-failure circuit breaker (Attack the Premise): two CI or verifier runs failed on this branch. '
                   'Stop retrying blindly — write a premise diagnosis under .audit/premise-<branch>.md '
                   'or file/route the setup defect ticket before pushing a third attempt.')


def _pacer():
    hooks = str(Path(__file__).resolve().parent)
    if hooks not in sys.path:
        sys.path.insert(0, hooks)
    return import_module('pacer-guard')


def _dep(deps, name):
    return deps[name] if isinstance(deps, dict) else getattr(deps, name)


def evidence_command(command):
    """True when the command inspects failed CI logs or downloads verifier artifacts."""
    if not command:
        return False
    try:
        found = _pacer().groups(command)
    except (ImportError, ValueError):
        return False
    for args in found:
        name, rest = Path(args[0]).name, args[1:]
        if name in READ_ONLY and any(EVIDENCE_DIR.search('/' + arg.lstrip('/')) and
                                     EVIDENCE_WORD.search(arg) for arg in rest):
            return True
        if name != 'gh':
            continue
        index = 0
        while index < len(rest):
            token = rest[index]
            if token in ('-R', '--repo', '--hostname'):
                index += 2
            elif token.startswith('-'):
                index += 1
            else:
                break
        sub = rest[index:]
        if len(sub) < 2:
            continue
        if sub[0] == 'run' and (sub[1] == 'download' or
                                (sub[1] == 'view' and any(a.startswith('--log') for a in sub[2:]))):
            return True
        if sub[0] == 'api' and any(EVIDENCE_CMD.search(a) for a in sub[1:]):
            return True
    return False


def evidence_read(data):
    """True when a read targets a verifier, evidence or CI-log file under /tmp or .audit."""
    low = {str(key).lower(): value for key, value in (data or {}).items()}
    raw = next((low[key] for key in ('file_path', 'path', 'filepath', 'targetfile', 'target_file',
                                     'file', 'absolute_path') if isinstance(low.get(key), str)), '')
    path = str(raw).replace('\\', '/').lower()
    return bool(path) and bool(EVIDENCE_DIR.search(path)) and bool(EVIDENCE_WORD.search(path))


def is_git_push(command):
    if not command:
        return False
    try:
        found = _pacer().groups(command)
    except (ImportError, ValueError):
        return False
    return any(args and Path(args[0]).name == 'git' and 'push' in args[1:] for args in found)


def failure_marker(payload):
    """Identify the last failure, unchanged when non-failure transcript lines are appended."""
    path = payload.get('transcript_path') or payload.get('transcriptPath') or ''
    if not path:
        return False
    try:
        with Path(str(path)).open('rb') as stream:
            stream.seek(0, os.SEEK_END)
            stream.seek(max(0, stream.tell() - 2_000_000))
            offset = stream.tell()
            tail = stream.read()
    except (OSError, ValueError):
        return ''
    matches = list(re.finditer(FAILURE_SIGNAL.pattern.encode(), tail, re.I))
    return str(offset + matches[-1].end()) if matches else ''


def transcript_failure(payload):
    return bool(failure_marker(payload))


def premise_action(name, data, command):
    raw = next((str(data[k]) for k in ('file_path', 'path', 'filepath', 'targetfile', 'target_file')
                if data.get(k)), '')
    if (name in ('write', 'edit', 'write_file', 'edit_file', 'functions.write', 'functions.edit')
            and re.search(r'(^|/)\.audit/(?:[^/]+/)*[^/]*premise[^/]*$', raw, re.I)):
        return True
    for args in _pacer().groups(command or ''):
        tool = Path(args[0]).name
        if ((tool == 'hypertask' and args[1:3] in (['task', 'create'], ['comment', 'add'])) or
                (tool == 'multibotd' and args[1:3] == ['sessions', 'send'])):
            return True
        if (tool not in READ_ONLY + ('grep', 'rg', 'ls', 'echo', 'printf') and
                re.search(r'(^|/)\.audit/(?:[^/]+/)*[^/\s]*premise[^/\s]*', shlex.join(args), re.I)):
            return True
        if tool in ('echo', 'printf', 'cat') and re.search(
                r">+\s*['\"]?[^\s]*\.audit/[^\s]*premise", ' '.join(args), re.I):
            return True
    return False


def track_retry_state(payload, repo, command, data, deps):
    """Record pushes and CI evidence for the branch and for the whole repo session."""
    branch = _dep(deps, 'current_branch')(repo)
    pushed = is_git_push(command)
    inspected = evidence_command(command) or evidence_read(data)
    name = str(payload.get('tool_name') or payload.get('toolName') or
               (payload.get('toolCall') or {}).get('name') or '').lower()
    premise = premise_action(name, data, command)
    if not inspected and not premise and not (pushed and branch):
        return
    path = _dep(deps, 'ledger_path')(repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    sid = _dep(deps, 'session')(payload)
    with path.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        ledger = _dep(deps, 'load_ledger')(path)
        retry = ledger.setdefault(RETRY_KEY, {})
        now = time.time()
        session_state = retry.setdefault(sid + '|' + SESSION_WILDCARD, {})
        if inspected:
            session_state['evidence_read_at'] = now
        if premise:
            session_state['premise_cleared_at'] = now
        if branch:
            state = retry.setdefault(sid + '|' + branch, {})
            if inspected:
                state['evidence_read_at'] = now
            if premise:
                state['premise_cleared_at'] = now
            if (pushed and branch not in DEFAULT_BRANCHES and state.get('push_count', 0) >= 1
                    and transcript_failure(payload)
                    and failure_marker(payload) != state.get('failure_at_push')
                    and state.get('last_push_at') not in state.get('failed_pushes', [])):
                state['failed_cycles'] = int(state.get('failed_cycles', 0)) + 1
                state.setdefault('failed_pushes', []).append(state.get('last_push_at'))
        _dep(deps, 'write_ledger')(path, ledger)


def blind_retry_block(payload, repo, deps):
    """Block a repeat push when CI failed and no failure logs were read since the last push."""
    branch = _dep(deps, 'current_branch')(repo)
    if not branch or branch in DEFAULT_BRANCHES:
        return None
    retry = _dep(deps, 'load_ledger')(_dep(deps, 'ledger_path')(repo)).get(RETRY_KEY, {})
    sid = _dep(deps, 'session')(payload)
    state = retry.get(sid + '|' + branch, {})
    if int(state.get('push_count', 0)) < 1:
        return None
    previous = float(state.get('last_push_at') or 0)
    keys = (branch, SESSION_WILDCARD, *DEFAULT_BRANCHES)
    evidence_at = max(float(retry.get(f'{sid}|{key}', {}).get('evidence_read_at') or 0)
                      for key in keys)
    premise_at = max(float(retry.get(f'{sid}|{key}', {}).get('premise_cleared_at') or 0)
                     for key in keys)
    if int(state.get('failed_cycles', 0)) >= 2 and premise_at < previous:
        return CIRCUIT_BREAKER
    if evidence_at >= previous:
        return None
    return BLIND_RETRY if (transcript_failure(payload) and
                          failure_marker(payload) != state.get('failure_at_push')) else None


def record_push(payload, repo, deps):
    branch = _dep(deps, 'current_branch')(repo)
    if not branch:
        return
    path = _dep(deps, 'ledger_path')(repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    sid = _dep(deps, 'session')(payload)
    with path.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        ledger = _dep(deps, 'load_ledger')(path)
        state = ledger.setdefault(RETRY_KEY, {}).setdefault(sid + '|' + branch, {})
        state['previous_push_at'] = state.get('last_push_at', 0)
        state['last_push_at'] = time.time()
        state['push_count'] = int(state.get('push_count', 0)) + 1
        state['failure_at_push'] = failure_marker(payload)
        _dep(deps, 'write_ledger')(path, ledger)


def self_test():
    for command in (
            'gh run download 42', 'gh run view 42 --log-failed',
            'gh -R org/repo run view 42 --log-failed',
            'gh --repo=org/repo run download 42',
            'rtk gh run view 42 --log-failed', 'rtk proxy gh run download 42',
            'rtk bypass gh run view 42 --log-failed',
            'gh api repos/o/r/actions/jobs/1/logs', 'cat /tmp/ci-log.txt',
            'cat .audit/verifier-plan.json'):
        assert evidence_command(command), command
    for command in ('gh pr view 42', 'gh run view 42', 'cat README.md', 'git push'):
        assert not evidence_command(command), command
    for command in ('git push', 'git -C /tmp/wt push', 'rtk git push'):
        assert is_git_push(command), command
    for command in ('git status', 'echo git push', 'git commit -m push-fix'):
        assert not is_git_push(command), command
    with tempfile.TemporaryDirectory() as temp:
        ledger = Path(temp) / 'ledger.json'

        def load_ledger(path):
            try:
                value = json.loads(path.read_text())
                return value if isinstance(value, dict) else {}
            except (OSError, ValueError):
                return {}

        def write_ledger(path, value):
            path.write_text(json.dumps(value))

        branches = {'main': 'production', 'wt': 'feat/pr-1', 'detached': ''}
        deps = {
            'ledger_path': lambda repo: ledger,
            'load_ledger': load_ledger,
            'write_ledger': write_ledger,
            'current_branch': lambda repo: branches[repo],
            'session': lambda payload: 'test-session',
        }
        transcript = Path(temp) / 'transcript.jsonl'
        transcript.write_text('')
        payload = {'transcript_path': str(transcript)}
        track_retry_state(payload, 'wt', 'git push', {}, deps)
        record_push(payload, 'wt', deps)
        transcript.write_text('{"conclusion": "failure"}\n')
        assert blind_retry_block(payload, 'wt', deps) == BLIND_RETRY
        track_retry_state(payload, 'main', 'rtk proxy gh run view 42 --log-failed', {}, deps)
        assert blind_retry_block(payload, 'wt', deps) is None
        track_retry_state(payload, 'detached', 'gh -R org/repo run download 42', {}, deps)
        assert blind_retry_block(payload, 'wt', deps) is None
    print('retry_guard self-test ok')
    return 0


if __name__ == '__main__' and '--self-test' in sys.argv:
    sys.exit(self_test())
