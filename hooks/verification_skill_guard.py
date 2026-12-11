#!/usr/bin/env python3
"""Observe project verification use and block skipped verification or unmapped code."""
import fcntl
import hashlib
from importlib import import_module
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import time


# A passive SKILL.md read is not a run, so merge and Done need proof of execution.
READ_ONLY = ('cat', 'head', 'tail', 'less', 'more')
# Documented verify commands: explicit paths, filenames and CLI invocations in backticks.
DOC_SPAN = re.compile(r'`([^`\n]{1,200})`')
DOC_PATH = re.compile(r'(?:\./|(?:scripts|hooks|skills|tools|bin)/)[\w./@+-]+')
DOC_EXEC = re.compile(r'[\w./@+-]+\.(?:py|sh|bash|mjs|cjs|js|ts|rb|exe)')
DOC_CLI = re.compile(r'^\s*([a-z][a-z0-9]*(?:-[a-z0-9]+)+)\s+\S')
# Tool calls worth a repo walk: verify work, hosted CI reads and pushes.
CI_BUILD_VERIFY = re.compile(r'\b(?:pnpm\s+(?:install|build|test|--filter\b[^\n]*\bbuild)|npm\s+(?:ci|install|run\s+build)|cargo\s+(?:build|test))\b', re.I)
QUICK = re.compile(r'verif(?:y|ier)|evidence|ci-log|premise|formal|check-invariants|tlc2\.tlc|\b(?:tlc|tla|quint|kani|alloy|z3)\b'
                   r'|hypertask|multibotd|\.audit|ship-ready-check|skill-validate|--self-test|\bgh\s+run\b|\bgh\s+api\b'
                   r'|\bgit\s+push\b|(?:scripts|hooks|skills|tools)/[\w./@+-]+', re.I)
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
TEST_FILE = re.compile(r'(^|/)(?:tests?|__tests__|spec)/|\.(?:test|spec)\.|_test\.py$|/test_[^/]+\.py$|^test_[^/]+\.py$')
BUGFIX_TEST = ('Bugfix PR missing regression test: add a regression test for the fixed behavior before '
               'opening a [BUGFIX] PR (or update an existing test covering the bug).')
RUN_ONLY = ('Verification skills read but not run: {skills}. Run each one, or a command its '
            'SKILL.md documents, before merging or closing Done; a passive SKILL.md read is not a run.')
CLAIM_RUN = ('Code completion claim skipped the verification run: {skills}. Run each skill, or a '
             'command its SKILL.md documents, before claiming Shipped, Merged, Verified green or '
             'Closed Done.')


def verify_skills(repo):
    return sorted(p for root in ('.claude', '.agents')
                  for p in (Path(repo) / root / 'skills').glob('verify*/SKILL.md')
                  if 'formal' not in p.parent.name.lower())


def formal_skills(repo):
    return sorted(p for root in ('.claude', '.agents')
                  for p in (Path(repo) / root / 'skills').glob('*formal*/SKILL.md'))


def feature_map_files(repo):
    patterns = (
        'verify*/features/**/*.md',
        'verify*/feature-map/**/*.md',
        'verify*/reference/feature-map/**/*.md',
        'verify*/references/feature-map/**/*.md',
        'verify*/reference/ops-map/**/*.md',
        'verify*/references/ops-map/**/*.md',
    )
    return sorted({
        p for root in ('.claude', '.agents')
        for pattern in patterns
        for p in (Path(repo) / root / 'skills').glob(pattern)
        if p.is_file()
    })


def repo_root(cwd):
    try:
        path = Path(cwd or os.getcwd()).expanduser().resolve()
        for parent in (path, *path.parents):
            if (parent / '.git').exists():
                return parent
    except (OSError, ValueError):
        return None
    return None


def git(repo, *args):
    try:
        result = subprocess.run(['git', '-C', str(repo), *args], stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, text=True, timeout=.15)
        return result.stdout.strip() if result.returncode == 0 else ''
    except (OSError, subprocess.SubprocessError):
        return ''


def head_revision(repo):
    """Loose HEAD/ref reads keep observation instant; packed refs fall back to git."""
    try:
        meta = repo / '.git'
        if meta.is_file():
            meta = repo / meta.read_text().split(':', 1)[1].strip()
        head = (meta / 'HEAD').read_text().strip()
        if head.startswith('ref: '):
            common = meta / (meta / 'commondir').read_text().strip() if (meta / 'commondir').exists() else meta
            head = (common / head[5:]).read_text().strip()
        return head if re.fullmatch(r'[0-9a-f]{40,64}', head) else git(repo, 'rev-parse', 'HEAD')
    except (OSError, ValueError, IndexError):
        return git(repo, 'rev-parse', 'HEAD')


def session(payload):
    return str(os.environ.get('MULTIBOT_SESSION_ID') or payload.get('session_id') or 'default')


def common_git_dir(repo):
    try:
        meta = Path(repo) / '.git'
        if meta.is_file():
            meta = (Path(repo) / meta.read_text().split(':', 1)[1].strip()).resolve()
        if (meta / 'commondir').is_file():
            return (meta / (meta / 'commondir').read_text().strip()).resolve()
        return meta.resolve()
    except (OSError, ValueError, IndexError):
        return Path(repo).resolve()


def ledger_path(repo):
    key = hashlib.sha256(str(common_git_dir(repo)).encode()).hexdigest()
    return Path.home() / '.local/state/vstack/verify-usage' / (key + '.json')


def load_ledger(path):
    try:
        value = json.loads(path.read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def write_ledger(path, ledger):
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=path.name)
    try:
        with os.fdopen(fd, 'w') as output:
            json.dump(ledger, output)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def documented_commands(skill):
    """Executable names a verify skill documents, so running one counts as a run."""
    try:
        text = skill.read_text(errors='replace')
    except OSError:
        return set()
    spans, in_fence = [], False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith('```'):
            in_fence = not in_fence
            continue
        if in_fence:
            cmd = stripped.split('#', 1)[0].strip()
            if cmd:
                spans.append(cmd)
        else:
            spans.extend(DOC_SPAN.findall(line))
    names = set()
    for span in spans:
        invocation = DOC_CLI.match(span)
        if invocation:
            names.add(invocation.group(1))
        for token in re.split(r'[\s;,()\[\]"\'`]+', span):
            if not token:
                continue
            found = DOC_PATH.findall(token) or (
                [token] if DOC_EXEC.fullmatch(token) else [])
            names.update(Path(item).name for item in found)
    return names


def current_branch(repo):
    branch = git(repo, 'rev-parse', '--abbrev-ref', 'HEAD')
    return '' if branch in ('', 'HEAD') else branch


def pr_branch_push(repo, name, args):
    """A push to a non-default branch, where hosted CI runs the build."""
    if name != 'git' or 'push' not in args[1:] or current_branch(repo) in ('', 'main', 'master'):
        return False
    tail = args[args.index('push', 1) + 1:]
    return not any(a in ('main', 'master') or a.endswith((':main', ':master'))
                   for a in tail if not a.startswith('-'))


def evidence_command(command):
    """True when the command inspects failed CI logs or downloads verifier artifacts."""
    if not command:
        return False
    try:
        found = import_module('pacer-guard').groups(command)
    except (ImportError, ValueError):
        return False
    for args in found:
        name, rest = Path(args[0]).name, args[1:]
        if name in READ_ONLY and any(EVIDENCE_DIR.search('/' + arg.lstrip('/')) and
                                     EVIDENCE_WORD.search(arg) for arg in rest):
            return True
        if name != 'gh' or len(rest) < 2:
            continue
        if rest[0] == 'run' and (rest[1] == 'download' or
                                 (rest[1] == 'view' and any(a.startswith('--log') for a in rest[2:]))):
            return True
        if rest[0] == 'api' and any(EVIDENCE_CMD.search(a) for a in rest[1:]):
            return True
    return False


def evidence_read(data):
    """True when a read targets a verifier, evidence or CI-log file under /tmp or .audit."""
    low = {str(key).lower(): value for key, value in (data or {}).items()}
    raw = next((low[key] for key in ('file_path', 'path', 'filepath', 'targetfile', 'target_file',
                                     'file', 'absolute_path') if isinstance(low.get(key), str)), '')
    path = str(raw).replace('\\', '/').lower()
    return bool(path) and bool(EVIDENCE_DIR.search(path)) and bool(EVIDENCE_WORD.search(path))


def track_retry_state(payload, repo, command, data):
    """Record pushes and CI evidence per (session, branch) so a blind retry cannot pass."""
    branch = current_branch(repo)
    if not branch:
        return
    pushed = bool(re.search(r'\bgit\s+push\b', command or ''))
    inspected = evidence_command(command) or evidence_read(data)
    name = str(payload.get('tool_name') or payload.get('toolName') or
               (payload.get('toolCall') or {}).get('name') or '').lower()
    premise = premise_action(name, data, command)
    if not pushed and not inspected and not premise:
        return
    path = ledger_path(repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    key = session(payload) + '|' + branch
    with path.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        ledger = load_ledger(path)
        state = ledger.setdefault(RETRY_KEY, {}).setdefault(key, {})
        now = time.time()
        if inspected:
            state['evidence_read_at'] = now
        if premise:
            state['premise_cleared_at'] = now
        if (pushed and branch not in ('main', 'master') and state.get('push_count', 0) >= 1
                and transcript_failure(payload)
                and failure_marker(payload) != state.get('failure_at_push')
                and state.get('last_push_at') not in state.get('failed_pushes', [])):
            state['failed_cycles'] = int(state.get('failed_cycles', 0)) + 1
            state.setdefault('failed_pushes', []).append(state.get('last_push_at'))
        write_ledger(path, ledger)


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


def blind_retry_block(payload, repo):
    """Block a repeat push when CI failed and no failure logs were read since the last push."""
    branch = current_branch(repo)
    if not branch or branch in ('main', 'master'):
        return None
    state = load_ledger(ledger_path(repo)).get(RETRY_KEY, {}).get(
        session(payload) + '|' + branch, {})
    if int(state.get('push_count', 0)) < 1:
        return None
    previous = float(state.get('last_push_at') or 0)
    if (int(state.get('failed_cycles', 0)) >= 2 and
            float(state.get('premise_cleared_at') or 0) < previous):
        return CIRCUIT_BREAKER
    if float(state.get('evidence_read_at') or 0) >= previous:
        return None
    return BLIND_RETRY if (transcript_failure(payload) and
                          failure_marker(payload) != state.get('failure_at_push')) else None


def premise_action(name, data, command):
    raw = next((str(data[k]) for k in ('file_path', 'path', 'filepath', 'targetfile', 'target_file')
                if data.get(k)), '')
    if (name in ('write', 'edit', 'write_file', 'edit_file', 'functions.write', 'functions.edit')
            and re.search(r'(^|/)\.audit/(?:[^/]+/)*[^/]*premise[^/]*$', raw, re.I)):
        return True
    for args in import_module('pacer-guard').groups(command or ''):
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


def record_push(payload, repo):
    path = ledger_path(repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        ledger = load_ledger(path)
        state = ledger.setdefault(RETRY_KEY, {}).setdefault(session(payload) + '|' + current_branch(repo), {})
        state['previous_push_at'] = state.get('last_push_at', 0)
        state['last_push_at'] = time.time()
        state['push_count'] = int(state.get('push_count', 0)) + 1
        state['failure_at_push'] = failure_marker(payload)
        write_ledger(path, ledger)


def activity(payload, data, command, repo, cwd, skills=None, documented=None):
    """Return {skill: executed}, never count edits, prose or shell search results."""
    call = payload.get('toolCall') or {}
    name = str(payload.get('tool_name') or payload.get('toolName') or call.get('name')
               or payload.get('name') or '').lower()
    skills = skills if skills is not None else verify_skills(repo) + formal_skills(repo)
    found = {}
    if name in ('skill', 'invoke_skill'):
        invoked = str(data.get('skill') or data.get('name') or '').lstrip('/').split(':')[-1]
        return {p: False for p in skills if p.parent.name == invoked}
    paths = []
    if name in ('read', 'read_file', 'functions.read'):
        paths = [(str(data.get(k) or ''), False) for k in
                 ('file_path', 'path', 'filepath', 'target_file', 'targetfile', 'file', 'absolute_path')]
    elif command:
        guard = import_module('pacer-guard')
        current = str(cwd or repo)
        documented = documented if documented is not None else {p: documented_commands(p) for p in skills}
        for args in guard.groups(command):
            tool = Path(args[0]).name
            if tool in ('cd', 'pushd') and len(args) > 1:
                current = guard.resolved(args[1], current)
                continue
            if tool in ('sh', 'bash', 'zsh') and any(
                    a.startswith('-') and not a.startswith('--') and 'c' in a for a in args[1:-1]):
                found.update(activity({'tool_name': 'Bash'}, {}, args[-1], repo, current, skills, documented))
                continue
            reading = tool in READ_ONLY
            if tool in guard.INFRA_QUIET and not reading:
                continue
            checker = (any(re.fullmatch(r'(?:check-invariants(?:\.py)?|tlc|tla|quint|kani|alloy|z3)',
                                        Path(arg).name, re.I) for arg in args[:2]) or
                       any(re.fullmatch(r'tlc2\.tlc', arg, re.I) for arg in args))
            if checker and not reading:
                found.update({p: True for p in formal_skills(repo)})
            if not reading:
                executed = {tool} | {Path(a).name for a in args[1:] if a and not a.startswith('-')}
                for skill, names in documented.items():
                    if names & executed:
                        found[skill] = True
            paths.extend((str(Path(current) / arg), not reading) for arg in args if current)
    common = common_git_dir(repo)
    for raw, ran in paths:
        cleaned = str(raw or '').strip().strip('"\'')
        if not cleaned or len(cleaned) > 512 or '\n' in cleaned or '\0' in cleaned:
            continue
        try:
            path = Path(cleaned).expanduser()
            path = (Path(cwd or repo) / path).resolve() if not path.is_absolute() else path.resolve()
        except (OSError, ValueError):
            continue
        path_repo = repo_root(path)
        same_repo = path_repo is not None and common_git_dir(path_repo) == common
        rel = path.relative_to(path_repo) if same_repo else None
        for skill in skills:
            skill_rel = skill.parent.relative_to(repo)
            if (path == skill.parent.resolve() or skill.parent.resolve() in path.parents or
                    (rel is not None and (rel == skill_rel or skill_rel in rel.parents))):
                found[skill] = found.get(skill, False) or ran
    return found


def record_verification_activity(payload, data, command, cwd):
    # Normal tool calls do not even walk the repo or invoke git.
    if not QUICK.search(str(data) + str(command)):
        return
    if command:
        guard = import_module('pacer-guard')
        current = str(cwd or os.getcwd())
        for args in guard.groups(command):
            tool = Path(args[0]).name
            if tool in ('cd', 'pushd') and len(args) > 1:
                current = guard.resolved(args[1], current)
            elif tool in ('sh', 'bash', 'zsh') and any(
                    a.startswith('-') and not a.startswith('--') and 'c' in a for a in args[1:-1]):
                record_verification_activity(payload, {}, args[-1], current)
            else:
                record_activity_at(payload, data, shlex.join(args), current)
        return
    record_activity_at(payload, data, command, cwd)


def record_activity_at(payload, data, command, cwd):
    raw = next((data[k] for k in ('file_path', 'path', 'filepath', 'targetfile', 'target_file')
                if isinstance(data.get(k), str)), '')
    start = Path(cwd or os.getcwd()) / raw if raw else cwd
    repo = repo_root(start) or repo_root(cwd or os.getcwd())
    if repo is None:
        return
    track_retry_state(payload, repo, command, data)
    observed = activity(payload, data, command, repo, cwd)
    if not observed:
        return
    tree = head_revision(repo)
    path = ledger_path(repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        ledger = load_ledger(path)
        entries = ledger.setdefault(session(payload), {})
        for skill, ran in observed.items():
            key = str(skill.relative_to(repo))
            old = entries.get(key, {})
            entries[key] = {'tree': tree, 'timestamp': time.time(), 'session': session(payload),
                            'run': ran or (old.get('run', False) and old.get('tree') == tree)}
        write_ledger(path, ledger)


def transcript_skills(payload, repo):
    """{skill: ran} from transcript tool calls; ran is True only for a real execution."""
    found = {}
    required_groups = [grp for grp in (verify_skills(repo), formal_skills(repo)) if grp]
    if not required_groups:
        return found
    skills = [p for grp in required_groups for p in grp]
    documented = {p: documented_commands(p) for p in skills}
    skill_rels = [(p, p.parent.resolve(), p.parent.relative_to(repo)) for p in skills]
    common = common_git_dir(repo)
    terms = [r'verify', r'formal', r'check-invariants', r'tlc2\.tlc', r'\b(?:tlc|tla|quint|kani|alloy|z3)\b']
    terms.extend(re.escape(n) for names in documented.values() for n in names if len(n) >= 4)
    quick = re.compile('|'.join(sorted(set(terms))), re.I)
    tool_hint = re.compile(r'"(?:tool_calls|tool_use|function_call|tool_name|toolName|toolCall)"')

    def match_path(raw):
        cleaned = str(raw or '').strip().strip('"\'')
        if not cleaned or len(cleaned) > 512 or '\n' in cleaned or '\0' in cleaned:
            return
        try:
            path = Path(cleaned).expanduser()
            path = (repo / path).resolve() if not path.is_absolute() else path.resolve()
        except (OSError, ValueError):
            return
        path_repo = repo_root(path)
        same_repo = path_repo is not None and common_git_dir(path_repo) == common
        rel = path.relative_to(path_repo) if same_repo else None
        for skill, sparent, srel in skill_rels:
            if (path == sparent or sparent in path.parents or
                    (rel is not None and (rel == srel or srel in rel.parents))):
                found.setdefault(skill, False)

    def visit(node):
        if isinstance(node, list):
            for item in node:
                visit(item)
        elif isinstance(node, dict):
            if (node.get('type') in ('tool_use', 'function_call') or
                    any(k in node for k in ('tool_name', 'toolName', 'toolCall')) or
                    ('name' in node and 'args' in node)):
                name = str(node.get('tool_name') or node.get('toolName') or
                           (node.get('toolCall') or {}).get('name') or node.get('name') or '').lower()
                data = (node.get('input') or node.get('tool_input') or node.get('arguments')
                        or node.get('parameters') or node.get('args')
                        or (node.get('toolCall') or {}).get('args') or {})
                if isinstance(data, str):
                    try:
                        data = json.loads(data)
                    except ValueError:
                        data = {}
                if isinstance(data, dict):
                    low = {str(k).lower(): v for k, v in data.items()}
                    if name in ('read', 'read_file', 'functions.read'):
                        for k in ('file_path', 'path', 'filepath', 'target_file', 'targetfile', 'file', 'absolute_path'):
                            if low.get(k):
                                match_path(low[k])
                    elif name in ('skill', 'invoke_skill'):
                        invoked = str(low.get('skill') or low.get('name') or '').lstrip('/').split(':')[-1]
                        for skill in skills:
                            if skill.parent.name == invoked:
                                found.setdefault(skill, False)
                    else:
                        cmd = str(low.get('command') or low.get('cmd') or low.get('commandline') or '').strip().strip('"\'')
                        if cmd and quick.search(cmd):
                            for skill, ran in activity(node, low, cmd, repo,
                                                       node.get('cwd') or repo, skills, documented).items():
                                found[skill] = found.get(skill, False) or ran
            for key, value in node.items():
                if key not in ('thinking', 'content') and isinstance(value, (list, dict)):
                    visit(value)
                elif key == 'content' and isinstance(value, list):
                    visit(value)

    started = time.monotonic()
    try:
        with Path(payload.get('transcript_path') or payload.get('transcriptPath') or '').open('rb') as stream:
            stream.seek(0, os.SEEK_END)
            offset = max(0, stream.tell() - 4_000_000)
            stream.seek(offset)
            chunk = stream.read().decode('utf-8', 'replace')
        lines = chunk.splitlines()
        if offset > 0 and lines:
            lines = lines[1:]
        for line in reversed(lines):
            if time.monotonic() - started > 0.5:
                break
            if not tool_hint.search(line) or not quick.search(line):
                continue
            try:
                visit(json.loads(line))
            except (ValueError, TypeError, OSError):
                continue
            if all(any(p in found for p in grp) for grp in required_groups):
                break
    except OSError:
        pass
    return found


def base_ref(repo):
    default = git(repo, 'symbolic-ref', '--quiet', 'refs/remotes/origin/HEAD')
    candidates = ([default] if default else []) + ['origin/production', 'origin/main', 'origin/master', '@{u}']
    for ref in candidates:
        if git(repo, 'rev-parse', '--verify', ref):
            return ref
    return ''


def changed_files(repo):
    dirty = set(filter(None,
        (git(repo, 'diff', '--name-only', '--no-renames', 'HEAD') + '\n' +
         git(repo, 'ls-files', '--others', '--exclude-standard')).splitlines()))
    base = base_ref(repo)
    if base:
        return set(filter(None, git(repo, 'diff', '--name-only', base + '...HEAD').splitlines())) | dirty
    return set(import_module('pacer-guard').changed_files(repo)) | dirty


def referenced(path, text):
    return bool(re.search(r'(?<![\w./-])' + re.escape(path) + r'(?![\w./-])', text, re.I))


def code_changes(repo):
    changed = changed_files(repo)
    maps = feature_map_files(repo)
    formal = formal_skills(repo)
    texts = {p: p.read_text(errors='replace') for p in maps + formal}
    docs = all(Path(p).suffix.lower() in ('.md', '.txt') and
               not p.startswith(('src/', 'app/', 'hooks/', 'scripts/', 'skills/')) and
               not any(referenced(p, t) for t in texts.values()) for p in changed)
    if not changed or import_module('pacer-guard').setup_only(changed) or docs:
        return set(), texts
    return changed, texts


def usage(payload, repo):
    entries = load_ledger(ledger_path(repo)).get(session(payload), {})
    used = {repo / key for key in entries}
    transcript = {}
    if not all(any(p in used for p in group) for group in
               (verify_skills(repo), formal_skills(repo)) if group):
        transcript = transcript_skills(payload, repo)
        used |= set(transcript)
    trees = set(git(repo, 'rev-parse', 'HEAD^{tree}', 'HEAD').splitlines())
    runs = {repo / key for key, entry in entries.items()
            if entry.get('run') and entry.get('tree') in trees}
    missing = [p for group in (verify_skills(repo), formal_skills(repo))
               if group and not any(p in used for p in group) for p in group]
    return missing, runs


def executed_skills(payload, repo):
    """Skills actually run this session, from the ledger or transcript executions."""
    entries = load_ledger(ledger_path(repo)).get(session(payload), {})
    executed = {repo / key for key, entry in entries.items() if entry.get('run')}
    if not all(any(p in executed for p in group) for group in
               (verify_skills(repo), formal_skills(repo)) if group):
        executed |= {p for p, ran in transcript_skills(payload, repo).items() if ran}
    return executed


def formal_covered_paths(repo, skill, text):
    """Repo files outside formal skill/model folders named in a formal skill."""
    skill_dir = str(skill.parent.relative_to(repo)) + '/'
    candidates = set(re.findall(
        r'(?<![\w./-])([\w./-]+\.(?:py|ts|tsx|js|jsx|mjs|cjs|rs|go|rb|java|kt|swift|c|cpp|h|zig))(?![\w./-])',
        text))
    for span in DOC_SPAN.findall(text):
        for token in re.split(r'[\s;,()\[\]"\'`]+', span):
            if '/' in token:
                candidates.add(token)
    covered = set()
    for raw in candidates:
        path = raw.lstrip('./')
        if not path or path.startswith(skill_dir) or '/formal' in path.lower() or path.lower().startswith('formal'):
            continue
        try:
            if (repo / path).is_file():
                covered.add(path)
        except OSError:
            continue
    return covered


def formal_relevant(repo, changed, texts):
    """True when formal verification models any changed file (or lists no specific files)."""
    for skill in formal_skills(repo):
        text = texts.get(skill, '')
        skill_dir = str(skill.parent.relative_to(repo)) + '/'
        if any(p.startswith(skill_dir) for p in changed):
            return True
        covered = formal_covered_paths(repo, skill, text)
        if not covered or (covered & changed):
            return True
    return False


def unrun_skills(payload, repo, changed=None, texts=None):
    executed = executed_skills(payload, repo)
    groups = [verify_skills(repo)]
    if formal_skills(repo) and (changed is None or texts is None or formal_relevant(repo, changed, texts)):
        groups.append(formal_skills(repo))
    return [p for group in groups if group and not any(p in executed for p in group) for p in group]


def bugfix_test_block(repo, args):
    title = ' '.join(a.split('=', 1)[1] if a.startswith('--title=') else args[i + 1]
                     for i, a in enumerate(args) if a.startswith('--title=') or
                     (a in ('--title', '-t') and i + 1 < len(args)))
    if not (re.search(r'\[BUGFIX\]|\bfix[:(]', title, re.I) or
            re.match(r'^(?:fix|bugfix|hotfix)/', current_branch(repo))):
        return None
    if not any((repo / directory).is_dir() for directory in ('tests', '__tests__', 'test', 'spec')):
        return None
    changed = changed_files(repo)
    if any(TEST_FILE.search(p) for p in changed):
        return None
    code = [p for p in changed if Path(p).suffix.lower() not in
            ('.md', '.txt', '.rst', '.adoc') and not p.startswith(('docs/', 'doc/'))]
    return BUGFIX_TEST if code else None


def verification_usage_block(payload, data, command, cwd):
    guard = import_module('pacer-guard')
    current = str(cwd or os.getcwd())
    pushes = []
    for args in guard.groups(command):
        name = Path(args[0]).name
        if name in ('cd', 'pushd') and len(args) > 1:
            current = guard.resolved(args[1], current) or str(cwd or os.getcwd())
            continue
        if name in ('sh', 'bash', 'zsh') and any(
                a.startswith('-') and not a.startswith('--') and 'c' in a for a in args[1:-1]):
            nested = verification_usage_block(payload, data, args[-1], current)
            if nested:
                return nested
            continue
        target = guard.ship_target(shlex.join(args), current)
        done = (name == 'hypertask' and args[1:3] in
                (['task', 'move'], ['task', 'update']) and
                any(a.lower() == '--section=done' or (a == '--section' and
                    args[i + 1:i + 2] == ['Done']) for i, a in enumerate(args)))
        if target is False and not done:
            continue
        repo = repo_root(current if done else target or current)
        if repo is None:
            continue
        if name == 'git' and 'push' in args[1:]:
            blind = blind_retry_block(payload, repo)
            if blind:
                return blind
            pushes.append(repo)
        if name == 'gh' and args[1:3] == ['pr', 'create']:
            regression = bugfix_test_block(repo, args)
            if regression:
                return regression
        if not (verify_skills(repo) or formal_skills(repo)):
            continue
        changed, texts = code_changes(repo)
        if not changed:
            continue
        missing, runs = usage(payload, repo)
        if missing:
            return ('Verification skills skipped: ' + ', '.join(str(p.relative_to(repo)) for p in missing)
                    + '. Read/run them before shipping or closing Done; use /maintain-verification-skill '
                    'or /maintain-formal-verification-skill when verified code changes. No refactor exemption.')
        if done or (name == 'gh' and args[1:3] == ['pr', 'merge']):
            unrun = unrun_skills(payload, repo, changed, texts)
            if unrun:
                return RUN_ONLY.format(skills=', '.join(str(p.relative_to(repo)) for p in unrun))
        maps = feature_map_files(repo)
        if maps and not any(str(p.relative_to(repo)) in changed for p in maps):
            mapped = '\n'.join(texts[p] for p in maps).casefold()
            unmapped = sorted(p for p in changed if Path(p).suffix.lower() in
                ('.tsx', '.jsx', '.vue', '.svelte', '.css', '.scss') and
                not re.search(r'(^|/)(?:tests|__tests__)/|\.(?:test|spec|stories)\.', p) and
                (repo / p).is_file() and not any(n.casefold() in mapped for n in (Path(p).name, Path(p).stem)))
            if unmapped:
                return ('Unmapped UI files: ' + ', '.join(unmapped) +
                        '. Add/update their feature map rows via /maintain-verification-skill in this PR.')
        for skill, text in texts.items():
            touched = sorted(p for p in changed if p != str(skill.relative_to(repo)) and referenced(p, text))
            is_formal = skill in formal_skills(repo)
            relevant = formal_skills(repo) if is_formal else verify_skills(repo)
            owner_dir = next((str(v.parent.relative_to(repo)) + '/' for v in verify_skills(repo) if skill == v or v.parent in skill.parents), None)
            maintained = str(skill.relative_to(repo)) in changed or (owner_dir is not None and any(p.startswith(owner_dir) for p in changed))
            ci_push = not is_formal and pr_branch_push(repo, name, args) and any(
                CI_BUILD_VERIFY.search(texts.get(v) or v.read_text(errors='replace')) for v in relevant)
            if touched and not maintained and not ci_push and not (set(relevant) & runs):
                return f'Verified-code drift: {", ".join(touched)}. Run /maintain-{"formal-" if is_formal else ""}verification-skill for {skill.relative_to(repo)} or rerun its verification on the current HEAD tree.'
    for repo in pushes:
        record_push(payload, repo)
    return None


def verification_reply_block(reply, payload):
    claims = r'\b(?:shipped|merged|refactored|optimized|verified(?: green)?|closed Done|moved to Done|PR opened)\b'
    for sentence in re.split(r'(?<=[.!?])\s+|\n', reply):
        if not re.search(claims, sentence, re.I) or re.search(
                r'\b(?:not|never|pending|waiting|will|before|if|once|status|reported)\b|n.t\b|\?', sentence, re.I):
            continue
        repo = repo_root(payload['cwd']) if payload.get('cwd') else None
        changed, texts = code_changes(repo) if repo else (set(), {})
        if repo and (verify_skills(repo) or formal_skills(repo)) and changed:
            missing, _ = usage(payload, repo)
            if missing:
                return 'Code completion claim skipped verification: read/run ' + ', '.join(str(p.relative_to(repo)) for p in missing) + '.'
            unrun = unrun_skills(payload, repo, changed, texts)
            if unrun:
                return CLAIM_RUN.format(skills=', '.join(str(p.relative_to(repo)) for p in unrun))
    return None


def self_test():
    saved = os.environ.get('HOME')
    with tempfile.TemporaryDirectory() as raw:
        os.environ['HOME'] = raw
        repo = Path(raw) / 'repo'
        repo.mkdir()
        def commit():
            git(repo, 'add', '-A')
            assert git(repo, '-c', 'user.name=guard', '-c', 'user.email=guard@example.com',
                       'commit', '-qm', 'fixture') == ''
        git(repo, 'init', '-q', '-b', 'main')
        for relative, text in {'.claude/skills/verify/SKILL.md': 'Drive the app.',
                               '.agents/skills/verify-formal/SKILL.md': '`core.py`',
                               '.claude/skills/verify/features/editor.md': 'Editor.tsx',
                               'core.py': 'base'}.items():
            path = repo / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        commit()
        # Diverged origin/main commits with unrelated UI files must never leak into this branch's diff.
        git(repo, 'update-ref', 'refs/remotes/origin/main', git(repo, 'rev-parse', 'HEAD'))
        git(repo, 'symbolic-ref', 'refs/remotes/origin/HEAD', 'refs/remotes/origin/main')
        git(repo, 'checkout', '-qb', 'refactor')
        (repo / 'core.py').write_text('refactored')
        commit()
        git(repo, 'checkout', '-q', 'main')
        (repo / 'OtherTeamModal.tsx').write_text('unrelated')
        commit()
        git(repo, 'update-ref', 'refs/remotes/origin/main', git(repo, 'rev-parse', 'HEAD'))
        git(repo, 'checkout', '-q', 'refactor')
        assert changed_files(repo) == {'core.py'}, changed_files(repo)
        block = lambda cmd='git push': verification_usage_block({}, {}, cmd, repo)
        for cmd in ('git push', 'gh pr create', 'gh pr merge 1',
                    'hypertask task move VSTA-1 --section Done', 'hypertask task update VSTA-1 --section Done'):
            assert 'skills skipped' in block(cmd), cmd
        assert verification_reply_block('Shipped and refactored.', {'cwd': str(repo)})
        for skill in verify_skills(repo) + formal_skills(repo):
            record_verification_activity({'tool_name': 'Read'}, {'file_path': str(skill)}, '', repo)
        # VSTA-433: a passive SKILL.md read is never a run, so merge, Done and claims wait for one.
        assert 'read but not run' in block('gh pr merge 1'), block('gh pr merge 1')
        assert 'read but not run' in block('hypertask task move VSTA-1 --section Done')
        assert 'read but not run' in block('hypertask task update VSTA-1 --section Done')
        assert 'skipped the verification run' in (verification_reply_block('Shipped.', {'cwd': str(repo)}) or '')
        assert '/maintain-formal-verification-skill' in block()
        record_verification_activity({'tool_name': 'Bash'}, {}, 'python3 .agents/skills/verify-formal/check-invariants.py', repo)
        assert block() is None
        (repo / 'MentionList.tsx').write_text('UI')
        assert 'MentionList.tsx' in block()
        feature_map_files(repo)[0].write_text('Editor.tsx\nMentionList.tsx')
        record_verification_activity({'tool_name': 'Bash'}, {}, 'tlc model.tla', repo)
        assert block() is None
        (repo / 'core.py').write_text('drift after run')
        commit()
        assert '/maintain-formal-verification-skill' in block()
        formal_skills(repo)[0].write_text('Maintained `core.py` invariant.')
        assert block() is None
        record_verification_activity({'tool_name': 'Bash'}, {}, 'python3 .claude/skills/verify/drive.py', repo)
        assert verification_reply_block('Shipped.', {'cwd': str(repo)}) is None
        # VSTA-431: Antigravity transcript tool_calls use name+args with quoted Path, and worktrees share the main repo's ledger.
        ag_tx = Path(raw) / 'ag-transcript.jsonl'
        ag_tx.write_text(json.dumps({'tool_calls': [
            {'name': 'read_file', 'args': {'Path': json.dumps(str(verify_skills(repo)[0]))}},
            {'name': 'read_file', 'args': {'Path': json.dumps(str(formal_skills(repo)[0]))}},
        ]}) + '\n')
        assert set(verify_skills(repo) + formal_skills(repo)).issubset(
            transcript_skills({'transcriptPath': str(ag_tx)}, repo)), 'Antigravity transcript read_file'
        wt = Path(raw) / 'wt-431'
        git(repo, 'worktree', 'add', '-q', '-b', 'wt-431', str(wt))
        assert ledger_path(wt) == ledger_path(repo), 'worktree shares ledger with main repo'
        assert set(verify_skills(wt) + formal_skills(wt)).issubset(
            transcript_skills({'transcriptPath': str(ag_tx)}, wt)), 'main-repo read counts in worktree'
        (wt / 'core.py').write_text('worktree-only change')
        git(wt, 'add', 'core.py')
        git(wt, '-c', 'user.name=guard', '-c', 'user.email=guard@example.com', 'commit', '-qm', 'worktree')
        assert head_revision(wt) != head_revision(repo)
        for cd in ('cd', 'pushd'):
            record_verification_activity({'tool_name': 'Bash'}, {},
                                         f'{cd} {shlex.quote(str(wt))} && python3 .claude/skills/verify-formal/check-invariants.py', repo)
            entry = load_ledger(ledger_path(wt))[session({})][str(formal_skills(wt)[0].relative_to(wt))]
            assert entry['tree'] == head_revision(wt) and entry['run'], entry
        # Long single-component shell args (>255 bytes) must never raise ENAMETOOLONG in repo_root().
        record_verification_activity({'tool_name': 'Bash'}, {}, 'echo ' + ('verify_' * 60), repo)
        # VSTA-432: Nested features/rows/*.md and customer reference/feature-map/*.md count as feature maps.
        for rel, body in {
            '.claude/skills/verify/features/rows/nav.md': 'NestedRowWidget.tsx\n',
            '.claude/skills/verify-qa/reference/feature-map/boards-and-views.md': 'AppShellRail.tsx\n',
        }.items():
            target = repo / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(body)
        commit()
        git(repo, 'update-ref', 'refs/remotes/origin/main', git(repo, 'rev-parse', 'HEAD'))
        (repo / 'NestedRowWidget.tsx').write_text('export default 1;\n')
        (repo / 'AppShellRail.tsx').write_text('export default 2;\n')
        commit()
        record_verification_activity({'tool_name': 'Bash'}, {}, 'python3 .claude/skills/verify/drive.py', repo)
        assert block() is None, block()
        (repo / 'StillUnmapped.tsx').write_text('export default 3;\n')
        assert 'StillUnmapped.tsx' in (block() or ''), block()
        (repo / '.claude/skills/verify-qa/reference/feature-map/boards-and-views.md').write_text(
            'AppShellRail.tsx\nStillUnmapped.tsx\n')
        assert block() is None, block()
        # VSTA-433: a passive read unblocks push and create, never merge, Done or a shipped claim.
        gate = Path(raw) / 'gate'
        gate.mkdir()

        def gate_commit():
            git(gate, 'add', '-A')
            assert git(gate, '-c', 'user.name=guard', '-c', 'user.email=guard@example.com',
                       'commit', '-qm', 'fixture') == ''

        for relative, text in {
            '.claude/skills/verify-gate/SKILL.md': 'Drive it.\nRun `scripts/gate-drive --live`.\n',
            '.claude/skills/verify-design/SKILL.md': 'Review the design.\n',
            '.agents/skills/gate-formal/SKILL.md':
                'Prove it.\nRun `python3 .agents/skills/gate-formal/check-invariants.py`.\n',
            'app.py': 'base\n',
        }.items():
            path = gate / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        git(gate, 'init', '-q', '-b', 'main')
        gate_commit()
        git(gate, 'update-ref', 'refs/remotes/origin/main', git(gate, 'rev-parse', 'HEAD'))
        git(gate, 'symbolic-ref', 'refs/remotes/origin/HEAD', 'refs/remotes/origin/main')
        git(gate, 'checkout', '-qb', 'feature')
        (gate / 'app.py').write_text('feature\n')
        gate_commit()
        gate_block = lambda cmd: verification_usage_block({}, {}, cmd, gate)
        for skill in verify_skills(gate) + formal_skills(gate):
            record_verification_activity({'tool_name': 'Read'}, {'file_path': str(skill)}, '', gate)
        assert gate_block('git push') is None, gate_block('git push')
        assert gate_block('gh pr create --fill') is None, gate_block('gh pr create --fill')
        for cmd in ('gh pr merge 1 --squash', 'hypertask task move VSTA-1 --section Done',
                    'hypertask task update VSTA-1 --section=Done'):
            assert 'read but not run' in (gate_block(cmd) or ''), (cmd, gate_block(cmd))
        assert 'skipped the verification run' in (
            verification_reply_block('Shipped.', {'cwd': str(gate)}) or '')
        # A command a verify SKILL.md documents counts as a real run.
        record_verification_activity({'tool_name': 'Bash'}, {}, 'scripts/gate-drive --live', gate)
        record_verification_activity({'tool_name': 'Bash'}, {},
                                     'python3 .agents/skills/gate-formal/check-invariants.py', gate)
        for cmd in ('gh pr merge 1 --squash', 'hypertask task move VSTA-1 --section Done'):
            assert gate_block(cmd) is None, (cmd, gate_block(cmd))
        assert verification_reply_block('Shipped.', {'cwd': str(gate)}) is None
        assert len(verify_skills(gate)) == 2 and not unrun_skills({}, gate)
        documented = Path(raw) / 'commands.md'
        documented.write_text('`read-only` `dry-run` `use read-only` `agent-loop list` '
                              '`ship-ready-check --repo .` `bin/probe` `./custom/probe-live` '
                              '`probe.py`')
        assert documented_commands(documented) == {
            'agent-loop', 'ship-ready-check', 'probe', 'probe-live', 'probe.py'}
        (gate / 'tests').mkdir()
        for title in ('[bUgFiX] behavior', 'fix: behavior', 'fix(core): behavior'):
            assert 'missing regression test' in gate_block(f'gh pr create --title {shlex.quote(title)}')
        (gate / 'tests/test_app.py').write_text('regression')
        assert gate_block('gh pr create --title "[BUGFIX] behavior"') is None
        ci_tx = Path(raw) / 'ci-transcript.jsonl'
        ci_tx.write_text('')
        ci = {'transcript_path': str(ci_tx), 'cwd': str(gate), 'session_id': 'ci-tripwire'}
        # MULTIBOT_SESSION_ID takes precedence over payload sessions.
        load_ledger_path = ledger_path(gate)
        ledger = load_ledger(load_ledger_path)
        ledger.pop(RETRY_KEY, None)
        write_ledger(load_ledger_path, ledger)
        for skill in verify_skills(gate) + formal_skills(gate):
            record_verification_activity({**ci, 'tool_name': 'Read'}, {'file_path': str(skill)}, '', gate)

        def ci_push():
            record_verification_activity(ci, {}, 'git push', gate)
            return verification_usage_block(ci, {}, 'git push', gate)

        assert ci_push() is None
        ci_tx.write_text('{"conclusion": "failure"}\n')
        assert 'Blind retry blocked' in (ci_push() or '')
        assert 'Blind retry blocked' in (ci_push() or '')
        state = load_ledger(ledger_path(gate))[RETRY_KEY][session(ci) + '|feature']
        assert state['push_count'] == 1 and state['failed_cycles'] == 1
        assert evidence_command('cat .audit/verifier-plan.json')
        assert evidence_command('cat /tmp/ci-log.txt')
        record_verification_activity(ci, {}, 'gh run view 42 --log-failed', gate)
        assert ci_push() is None
        ci_tx.write_text(ci_tx.read_text() + '{"conclusion": "failure"}\n')
        for artifact in ('/tmp/verifier-plan.json', '/tmp/evidence.json', '/tmp/ci-log.txt',
                         str(gate / '.audit/verifier-plan.json')):
            record_verification_activity(ci, {'file_path': artifact}, '', gate)
            assert 'Two-failure circuit breaker' in (ci_push() or '')
        assert not premise_action('Read', {'file_path': '.audit/premise-branch.md'}, '')
        assert premise_action('write_file', {'path': '.audit/premise-branch.md'}, '')
        assert premise_action('Bash', {}, 'printf diagnosis > .audit/premise-branch.md')
        assert premise_action('Bash', {}, 'hypertask comment add VSTA-1 --body defect')
        assert premise_action('Bash', {}, 'multibotd sessions send owner defect')
        record_verification_activity(ci, {}, 'hypertask task create --name "Verifier setup defect"', gate)
        assert ci_push() is None
        ci_tx.write_text(ci_tx.read_text() + '{"conclusion": "failure"}\n')
        assert 'Two-failure circuit breaker' in (ci_push() or '')
        record_verification_activity({**ci, 'tool_name': 'write_file'},
                                     {'path': '.audit/premise-branch.md'}, '', gate)
        record_verification_activity(ci, {}, 'gh run download 42', gate)
        assert ci_push() is None
        ci_tx.write_text(ci_tx.read_text() + '{"conclusion": "failure"}\n')
        assert 'Two-failure circuit breaker' in (ci_push() or '')
        record_verification_activity(ci, {}, 'printf diagnosis > .audit/premise-branch.md', gate)
        record_verification_activity(ci, {}, 'cat /tmp/ci-log.txt', gate)
        assert ci_push() is None
        assert all(QUICK.search(word) for word in ('hypertask', 'multibotd', 'premise', '.audit'))
        # Documented fenced code block commands (e.g. Hypertask formal-verification SKILL.md) also count.
        fenced_formal = repo / '.agents/skills/app-fenced-formal/SKILL.md'
        fenced_formal.parent.mkdir(parents=True, exist_ok=True)
        fenced_formal.write_text('```sh\nnode scripts/formal-verification/run.mjs seat-billing # one check\nformal/check.sh\n```\n')
        assert {'run.mjs', 'check.sh'}.issubset(documented_commands(fenced_formal))
        assert activity({'tool_name': 'Bash'}, {}, 'java -cp /tmp/tla2tools.jar tlc2.TLC model.tla', repo, repo).get(formal_skills(repo)[0]) is True
        fenced_formal.unlink()
        # Formal verification runs are only demanded when changed files overlap covered files.
        assert formal_relevant(repo, {'core.py'}, {formal_skills(repo)[0]: formal_skills(repo)[0].read_text()})
        assert not formal_relevant(repo, {'unrelated.py'}, {formal_skills(repo)[0]: formal_skills(repo)[0].read_text()})
        # VSTA-437: Large transcripts stay bounded well under the 10s hook timeout.
        huge = Path(raw) / 'huge.jsonl'
        filler = json.dumps({'type': 'assistant', 'message': {'content': [
            {'type': 'tool_use', 'name': 'Bash', 'input': {'command': 'git push && echo scripts/foo'}}]}}) + '\n'
        huge.write_text(filler * 60000)
        t0 = time.monotonic()
        assert transcript_skills({'transcript_path': str(huge)}, repo) == {}
        assert time.monotonic() - t0 < 1.0, 'transcript_skills must finish well under 1s on large logs'
    if saved is not None:
        os.environ['HOME'] = saved
    else:
        os.environ.pop('HOME', None)
    print('verification-skill-guard self-test ok')
    return 0


if __name__ == '__main__' and '--self-test' in sys.argv:
    sys.exit(self_test())
