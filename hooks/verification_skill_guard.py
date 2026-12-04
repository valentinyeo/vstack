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


def activity(payload, data, command, repo, cwd):
    """Return {skill: executed}, never count edits, prose or shell search results."""
    call = payload.get('toolCall') or {}
    name = str(payload.get('tool_name') or payload.get('toolName') or call.get('name')
               or payload.get('name') or '').lower()
    skills = verify_skills(repo) + formal_skills(repo)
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
        for args in guard.groups(command):
            tool = Path(args[0]).name
            if tool in ('cd', 'pushd') and len(args) > 1:
                current = guard.resolved(args[1], current)
                continue
            if tool in ('sh', 'bash', 'zsh') and any(
                    a.startswith('-') and not a.startswith('--') and 'c' in a for a in args[1:-1]):
                found.update(activity({'tool_name': 'Bash'}, {}, args[-1], repo, current))
                continue
            reading = tool in ('cat', 'head', 'tail', 'less', 'more')
            if tool in guard.INFRA_QUIET and not reading:
                continue
            checker = any(re.fullmatch(r'(?:check-invariants(?:\.py)?|tlc|tla|quint|kani|alloy|z3)',
                                      Path(arg).name, re.I) for arg in args[:2])
            if checker and not reading:
                found.update({p: True for p in formal_skills(repo)})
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
    if not re.search(r'verify|formal|check-invariants|\b(?:tlc|tla|quint|kani|alloy|z3)\b',
                     str(data) + str(command), re.I):
        return
    raw = next((data[k] for k in ('file_path', 'path', 'filepath', 'targetfile', 'target_file')
                if isinstance(data.get(k), str)), '')
    start = Path(cwd or os.getcwd()) / raw if raw else cwd
    repo = repo_root(start)
    if repo is None:
        return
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
        fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=path.name)
        try:
            with os.fdopen(fd, 'w') as output:
                json.dump(ledger, output)
            os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)


def transcript_used_skills(payload, repo):
    found = set()
    required_groups = [grp for grp in (verify_skills(repo), formal_skills(repo)) if grp]
    if not required_groups:
        return found
    skills = [p for grp in required_groups for p in grp]
    skill_rels = [(p, p.parent.resolve(), p.parent.relative_to(repo)) for p in skills]
    common = common_git_dir(repo)
    quick = re.compile(r'verify|formal|check-invariants|\b(?:tlc|tla|quint|kani|alloy|z3)\b', re.I)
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
                found.add(skill)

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
                                found.add(skill)
                    else:
                        cmd = str(low.get('command') or low.get('cmd') or low.get('commandline') or '').strip().strip('"\'')
                        if cmd and quick.search(cmd):
                            found.update(activity(node, low, cmd, repo, node.get('cwd') or repo))
            for key, value in node.items():
                if key not in ('thinking', 'content') and isinstance(value, (list, dict)):
                    visit(value)
                elif key == 'content' and isinstance(value, list):
                    visit(value)

    try:
        with Path(payload.get('transcript_path') or payload.get('transcriptPath') or '').open(errors='replace') as stream:
            for line in reversed(stream.read().splitlines()):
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
    if not all(any(p in used for p in group) for group in
               (verify_skills(repo), formal_skills(repo)) if group):
        used |= transcript_used_skills(payload, repo)
    trees = set(git(repo, 'rev-parse', 'HEAD^{tree}', 'HEAD').splitlines())
    runs = {repo / key for key, entry in entries.items()
            if entry.get('run') and entry.get('tree') in trees}
    missing = [p for group in (verify_skills(repo), formal_skills(repo))
               if group and not any(p in used for p in group) for p in group]
    return missing, runs


def verification_usage_block(payload, data, command, cwd):
    guard = import_module('pacer-guard')
    current = str(cwd or os.getcwd())
    for args in guard.groups(command):
        if Path(args[0]).name in ('cd', 'pushd') and len(args) > 1:
            current = guard.resolved(args[1], current) or str(cwd or os.getcwd())
            continue
        if Path(args[0]).name in ('sh', 'bash', 'zsh') and any(
                a.startswith('-') and not a.startswith('--') and 'c' in a for a in args[1:-1]):
            nested = verification_usage_block(payload, data, args[-1], current)
            if nested:
                return nested
            continue
        target = guard.ship_target(shlex.join(args), current)
        done = (Path(args[0]).name == 'hypertask' and args[1:3] in
                (['task', 'move'], ['task', 'update']) and
                any(a.lower() == '--section=done' or (a == '--section' and
                    args[i + 1:i + 2] == ['Done']) for i, a in enumerate(args)))
        if target is False and not done:
            continue
        repo = repo_root(current if done else target or current)
        if repo is None or not (verify_skills(repo) or formal_skills(repo)):
            continue
        changed, texts = code_changes(repo)
        if not changed:
            continue
        missing, runs = usage(payload, repo)
        if missing:
            return ('Verification skills skipped: ' + ', '.join(str(p.relative_to(repo)) for p in missing)
                    + '. Read/run them before shipping or closing Done; use /maintain-verification-skill '
                    'or /maintain-formal-verification-skill when verified code changes. No refactor exemption.')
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
            relevant = formal_skills(repo) if skill in formal_skills(repo) else verify_skills(repo)
            if touched and str(skill.relative_to(repo)) not in changed and not (set(relevant) & runs):
                maintain = '/maintain-formal-verification-skill' if skill in formal_skills(repo) else '/maintain-verification-skill'
                return f'Verified-code drift: {", ".join(touched)}. Run {maintain} for {skill.relative_to(repo)} or rerun its verification on the current HEAD tree.'
    return None


def verification_reply_block(reply, payload):
    claims = r'\b(?:shipped|merged|refactored|optimized|verified(?: green)?|closed Done|moved to Done|PR opened)\b'
    for sentence in re.split(r'(?<=[.!?])\s+|\n', reply):
        if not re.search(claims, sentence, re.I) or re.search(
                r'\b(?:not|never|pending|waiting|will|before|if|once|status|reported)\b|n.t\b|\?', sentence, re.I):
            continue
        repo = repo_root(payload['cwd']) if payload.get('cwd') else None
        if repo and (verify_skills(repo) or formal_skills(repo)) and code_changes(repo)[0]:
            missing, _ = usage(payload, repo)
            if missing:
                return 'Code completion claim skipped verification: read/run ' + ', '.join(str(p.relative_to(repo)) for p in missing) + '.'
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
        assert verification_reply_block('Shipped.', {'cwd': str(repo)}) is None
        # VSTA-431: Antigravity transcript tool_calls use name+args with quoted Path, and worktrees share the main repo's ledger.
        ag_tx = Path(raw) / 'ag-transcript.jsonl'
        ag_tx.write_text(json.dumps({'tool_calls': [
            {'name': 'read_file', 'args': {'Path': json.dumps(str(verify_skills(repo)[0]))}},
            {'name': 'read_file', 'args': {'Path': json.dumps(str(formal_skills(repo)[0]))}},
        ]}) + '\n')
        assert set(verify_skills(repo) + formal_skills(repo)).issubset(
            transcript_used_skills({'transcriptPath': str(ag_tx)}, repo)), 'Antigravity transcript read_file'
        wt = Path(raw) / 'wt-431'
        git(repo, 'worktree', 'add', '-q', '-b', 'wt-431', str(wt))
        assert ledger_path(wt) == ledger_path(repo), 'worktree shares ledger with main repo'
        assert set(verify_skills(wt) + formal_skills(wt)).issubset(
            transcript_used_skills({'transcriptPath': str(ag_tx)}, wt)), 'main-repo read counts in worktree'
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
    if saved is not None:
        os.environ['HOME'] = saved
    else:
        os.environ.pop('HOME', None)
    print('verification-skill-guard self-test ok')
    return 0


if __name__ == '__main__' and '--self-test' in sys.argv:
    sys.exit(self_test())
