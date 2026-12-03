#!/usr/bin/env python3
"""Stop guard: a chat cannot re-ask Valentin a policy question his repo already settled.

Valentin, 2026-12-03 (HT Product Lead /correct): agents kept re-asking him decisions he had
already made and shipped, the AI auto-release option (HTPR-9914 / PR #4106) and the flag-deletion
exemption from the 400-line cap (HTPR-9952 / PR #4153). A rule in markdown is not a rule, so the
answer lives in the repo where every chat reads it, at `<repo>/.claude/reference/settled-decisions.json`:

    {"version": 1, "decisions": [{"id": "...", "decidedDate": "...", "decision": "...",
                                  "liveEvidence": "...", "reaskPatterns": ["..."]}]}

A reply matching one of a decision's `reaskPatterns` is blocked, and the decision, its date and its
live evidence are quoted back so the chat proceeds on it. A sentence that already states the decision
is settled, shipped, live or blocked passes. A Hypertask repo with no registry yet falls back to the
two shipped decisions below. Declared in skills/valentin-mode/SKILL.md's Stop hook, reached through
hooks/no-bare-ids.py, and fails open on a missing or malformed registry.

settled_decisions_guard.py --self-test
"""
import json
import os
import re
import sys
from pathlib import Path

REGISTRY = Path('.claude/reference/settled-decisions.json')

SETTLED_DECISION_MESSAGE = (
    'BLOCKED by no-bare-ids: you are re-asking Valentin a policy decision that is already settled '
    '({details}).\nCheck `.claude/reference/settled-decisions.json` (and live repo state) and '
    'proceed using the settled decision without re-asking Valentin.'
)

# A sentence that already says the decision is settled, or talks about this rule, is not a re-ask.
SETTLED_REPORT = re.compile(
    r"\b(?:already settled|already decided|already shipped|already live|already merged"
    r"|do not re-?ask|don't re-?ask|never re-?ask|blocked|banned)\b", re.I)

HYPERTASK_FALLBACK_DECISIONS = [
    {
        'id': 'ai-auto-release-option',
        'decidedDate': '2026-12-02',
        'decision': 'AI auto-release policy is already settled (Option 1).',
        'liveEvidence': 'Shipped in HTPR-9914 / PR #4106.',
        'reaskPatterns': [
            r'\boption\s*1\b[^.\n]{0,30}\b(?:vs\.?|or|/)\s*option\s*2\b[^.\n]{0,40}\bauto[- ]?release\b',
            r'\bauto[- ]?release\b[^.\n]{0,40}\boption\s*1\b[^.\n]{0,20}\b(?:vs\.?|or|/)\s*option\s*2\b',
        ],
    },
    {
        'id': 'flag-deletion-400-line-cap',
        'decidedDate': '2026-12-03',
        'decision': 'Flag deletion PRs are already exempt from the 400-line cap.',
        'liveEvidence': 'Shipped in HTPR-9952 / PR #4153.',
        'reaskPatterns': [
            r'\bexempt\b[^.\n]{0,35}\bflag\s+deletions?\b[^.\n]{0,35}\b400[- ]?line\b',
            r'\b(?:should|can|would you like)\b[^.\n]{0,35}\bflag\s+deletions?\b[^.\n]{0,35}'
            r'\b400[- ]?line\b',
        ],
    },
]


def start_dir(cwd):
    """The directory to walk up from: the given one when usable, else the process directory."""
    if cwd:
        try:
            if Path(cwd).is_dir():
                return Path(cwd).resolve()
        except OSError:
            pass
    return Path.cwd()


def walk(cwd):
    """The start directory and its parents, in order."""
    directory = start_dir(cwd)
    return directory, *directory.parents


def find_registry(cwd):
    """The repo's settled-decisions file, walking up and stopping at the repo root."""
    for candidate in walk(cwd):
        path = candidate / REGISTRY
        if path.is_file():
            return path
        # Never escape the repo into an unrelated parent folder.
        if (candidate / '.git').exists():
            break
    return None


def repo_root(cwd):
    """The first directory at or above cwd holding `.git`, else the deepest existing one."""
    candidates = walk(cwd)
    for candidate in candidates:
        if (candidate / '.git').exists():
            return candidate
    return candidates[0]


def git_config_text(root):
    """The repo's git config text, following a worktree `.git` file to its gitdir."""
    git = root / '.git'
    configs = [git / 'config'] if git.is_dir() else []
    if git.is_file():
        try:
            pointer = git.read_text(errors='ignore')
        except OSError:
            pointer = ''
        match = re.search(r'^gitdir:\s*(.+)$', pointer, re.M)
        if match:
            gitdir = Path(match.group(1).strip())
            gitdir = gitdir if gitdir.is_absolute() else root / gitdir
            try:
                common = (gitdir / 'commondir').read_text(errors='ignore').strip()
            except OSError:
                common = ''
            common_dir = gitdir / common if common else gitdir
            configs += [gitdir / 'config', common_dir / 'config']
    for path in configs:
        try:
            return path.read_text(errors='ignore')
        except OSError:
            continue
    return ''


def is_hypertask_repo(cwd):
    """True for a Hypertask checkout, by folder name or by its origin in the git config."""
    root = repo_root(cwd)
    name = root.name
    if name == 'hypertask' or (name.startswith('hypertask-') and name != 'hypertask-docs'):
        return True
    return 'hypertask-ai/hypertask' in git_config_text(root)


def load_decisions(cwd, env=None):
    """The settled decisions for this repo, or [] when there are none to read."""
    env = os.environ if env is None else env
    override = env.get('SETTLED_DECISIONS_PATH')
    path = Path(override) if override and Path(override).is_file() else find_registry(cwd)
    if path is not None:
        try:
            data = json.loads(Path(path).read_text(errors='ignore'))
        except (OSError, ValueError):
            return []
        decisions = data.get('decisions') if isinstance(data, dict) else None
        if not isinstance(decisions, list):
            return []
        return [entry for entry in decisions if isinstance(entry, dict)]
    return HYPERTASK_FALLBACK_DECISIONS if is_hypertask_repo(cwd) else []


def settled_decision_reasks(visible_text, cwd=None, env=None):
    """One summary per settled decision this reply re-asks, in registry order."""
    decisions = load_decisions(cwd, env)
    if not decisions:
        return []
    sentences = [" ".join(sentence.split())
                 for sentence in re.split(r'(?<=[.!?])\s+|\n+', visible_text or '')]
    sentences = [s for s in sentences if s and not SETTLED_REPORT.search(s)]
    found, seen = [], set()
    for entry in decisions:
        entry_id = str(entry.get('id') or 'settled-decision')
        patterns = entry.get('reaskPatterns')
        if entry_id in seen or not isinstance(patterns, list):
            continue
        compiled = []
        for raw in patterns:
            try:
                compiled.append(re.compile(raw, re.I))
            except (re.error, TypeError):
                continue
        for sentence in sentences:
            if any(pattern.search(sentence) for pattern in compiled):
                seen.add(entry_id)
                found.append(f'{entry_id} ({entry.get("decidedDate", "unknown date")}): '
                             f'{entry.get("decision", "")} ({entry.get("liveEvidence", "")}) '
                             f'matched "{sentence}"')
                break
    return found


def self_test():
    import tempfile

    bad = []
    reask = 'Should we go with Option 1 vs Option 2 for auto-release?'
    with tempfile.TemporaryDirectory() as raw:
        repo = Path(raw)
        (repo / '.git').mkdir()
        (repo / '.claude/reference').mkdir(parents=True)
        (repo / 'src/deep').mkdir(parents=True)
        registry = repo / REGISTRY
        registry.write_text(json.dumps({'version': 1, 'decisions': [{
            'id': 'ai-auto-release-option', 'decidedDate': '2026-12-02',
            'decision': 'Option 1 (auto-release on green CI) is settled.',
            'liveEvidence': 'HPR-1 / PR #1 merged and live.',
            'reaskPatterns': [r'option\s*1\s*(?:vs\.?|or)\s*option\s*2.*auto[- ]?release'],
        }]}))
        for case in (str(repo), str(repo / 'src/deep')):
            if find_registry(case) != registry:
                bad.append(f'the repo registry is found from {case}')
        matched = settled_decision_reasks(reask, cwd=str(repo))
        if len(matched) != 1 or 'HPR-1' not in matched[0]:
            bad.append(f'a re-ask is caught with its live evidence: {matched}')
        if settled_decision_reasks('Already settled: option 1 or option 2 auto-release.',
                                   cwd=str(repo)):
            bad.append('a settled statement passes')
        for broken in ('{not json', json.dumps({'decisions': 'nope'}),
                       json.dumps({'decisions': [{'id': 'b', 'reaskPatterns': ['(bad']}]})):
            registry.write_text(broken)
            if settled_decision_reasks(reask, cwd=str(repo)):
                bad.append(f'a broken registry fails open: {broken!r}')

    with tempfile.TemporaryDirectory() as raw:
        unrelated = Path(raw) / 'other-repo'
        (unrelated / '.git').mkdir(parents=True)
        if is_hypertask_repo(str(unrelated)):
            bad.append('an unrelated repo is not a Hypertask repo')
        if settled_decision_reasks(reask, cwd=str(unrelated)):
            bad.append('an unrelated repo with no registry stays quiet')

    with tempfile.TemporaryDirectory() as raw:
        hyper = Path(raw) / 'hypertask'
        (hyper / '.git').mkdir(parents=True)
        if not is_hypertask_repo(str(hyper)):
            bad.append('a hypertask folder is a Hypertask repo')
        if load_decisions(str(hyper)) != HYPERTASK_FALLBACK_DECISIONS:
            bad.append('a Hypertask repo with no registry uses the shipped decisions')
        for text, decision in (
                ('Should we go with Option 1 vs Option 2 for AI auto-release?',
                 'ai-auto-release-option'),
                ('Should flag deletions be exempt from the 400-line cap?',
                 'flag-deletion-400-line-cap')):
            matched = settled_decision_reasks(text, cwd=str(hyper))
            if len(matched) != 1 or decision not in matched[0]:
                bad.append(f'the fallback is caught: {matched}')
        if settled_decision_reasks('Flag deletions are exempt from the 400-line cap.',
                                   cwd=str(hyper)):
            bad.append('the settled 400-line decision passes')
    print("settled_decisions_guard self-test ok" if not bad
          else f"settled_decisions_guard self-test FAILED {bad}")
    return 1 if bad else 0


def main():
    return self_test() if '--self-test' in sys.argv[1:] else 0


if __name__ == "__main__":
    sys.exit(main())
