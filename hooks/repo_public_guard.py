#!/usr/bin/env python3
"""Block private or internal new repos unless PRIVATE_REASON gives a real reason (VSTA-476).

New repos default to public for unlimited free GitHub-hosted Actions minutes.
repo_public_guard.py --self-test
"""
import importlib.util
import json
from pathlib import Path
import re
import shlex
import sys

HOOKS = Path(__file__).resolve().parent
if str(HOOKS) not in sys.path:
    sys.path.insert(0, str(HOOKS))
REPO_PUBLIC_MESSAGE = (
    'Repo visibility guard: all new repos (themes, websites, apps, tools, scaffolding) default to '
    'public for unlimited free GitHub Actions minutes (keep secrets in 1Password and GitHub '
    'Secrets). Use `new-public-repo <name>` or `gh repo create <name> --public`. Only create a '
    'private repo when Valentin explicitly approves it for sensitive/proprietary IP (customer '
    'data or proprietary product code), prefixed with PRIVATE_REASON="<why>" (at least 5 '
    'non-whitespace characters).'
)
_PACER_GROUPS = None
GH_GLOBAL_VALUE = {'-R', '--repo', '--hostname', '--config'}
CREATE_VALUE_FLAGS = {'-d', '--description', '--homepage', '--team', '--template', '--gitignore',
                      '--license', '-s', '--source', '--remote', '--branch', '-b'}
API_VALUE_FLAGS = {'-X', '--method', '-H', '--header', '--input', '--jq', '-q', '--template',
                   '-t', '--cache', '--hostname', '--preview'}
FIELD_FLAGS = {'-f', '-F', '--field', '--raw-field'}
PRIVATE_FIELD = re.compile(r'^private\s*=\s*true\s*$', re.I)
PRIVATE_ATTACHED = re.compile(r'^(?:-[fF]=?|--(?:field|raw-field)=?)private\s*=\s*true\s*$', re.I)
PRIVATE_JSON = re.compile(r'"private"\s*:\s*true\b', re.I)
REPO_ENDPOINT = re.compile(r'^(?:user/repos|orgs/[A-Za-z0-9_.-]+/repos)$')

def _groups(command):
    """Load pacer-guard's groups() lazily so importing this guard stays side-effect free."""
    global _PACER_GROUPS
    if _PACER_GROUPS is None:
        spec = importlib.util.spec_from_file_location(
            '_repo_public_pacer_groups', HOOKS / 'pacer-guard.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _PACER_GROUPS = module.groups
    try:
        return _PACER_GROUPS(command)
    except (ValueError, TypeError):
        return []

def _segments(command):
    """Split a shell command into token segments, dropping heredoc bodies like groups()."""
    lines, delimiter = [], None
    for line in command.splitlines():
        if delimiter is not None:
            delimiter = None if line.strip() == delimiter else delimiter
            continue
        match = re.search(r"<<-?\s*['\"]?(\w+)['\"]?", line)
        if match:
            delimiter = match.group(1)
        lines.append(line)
    lexer = shlex.shlex('\n'.join(lines), posix=True, punctuation_chars=';&|()\n')
    lexer.whitespace = ' \t\r'
    lexer.whitespace_split = True
    try:
        words = list(lexer)
    except ValueError:
        return []
    found = [[]]
    for word in words:
        if word and all(char in ';&|()\n' for char in word):
            found.append([])
        else:
            found[-1].append(word)
    return [segment for segment in found if segment]

def _reason_state(tokens):
    """None when absent, else whether the last PRIVATE_REASON has 5 non-whitespace chars."""
    state = None
    for token in tokens:
        match = re.match(r'^PRIVATE_REASON=(.*)$', token, re.S)
        if match:
            state = len(re.sub(r'\s+', '', match.group(1))) >= 5
    return state

def _gh_command(args):
    """Arguments after `gh`, skipping optional global options before the subcommand."""
    rest, index = args[1:], 0
    while index < len(rest) and rest[index].startswith('-') and rest[index] != '-':
        if rest[index] in ('-h', '--help', '--version'):
            return []
        index += 2 if rest[index] in GH_GLOBAL_VALUE else 1
    return rest[index:]

def _create_private(tail):
    """Whether `gh repo create` asks for a private or internal repo."""
    index = 0
    while index < len(tail):
        low = tail[index].lower()
        if low in ('--private', '--internal'):
            return True
        if (low.startswith('--visibility=') and low.split('=', 1)[1] in ('private', 'internal')) or (
                low == '--visibility' and index + 1 < len(tail)
                and tail[index + 1].lower() in ('private', 'internal')):
            return True
        index += 2 if tail[index] in CREATE_VALUE_FLAGS else 1
    return False

def _repo_endpoint(token):
    value = re.sub(r'^(?:https?://)?api\.github\.com', '', token, flags=re.I)
    return bool(REPO_ENDPOINT.match(value.split('?', 1)[0].split('#', 1)[0].strip('/')))

def _api_private(tail, segment_text):
    """Whether `gh api` targets a user or org repos endpoint with private=true."""
    endpoint = private = False
    index = 0
    while index < len(tail):
        arg, low = tail[index], tail[index].lower()
        if arg in FIELD_FLAGS:
            if index + 1 < len(tail) and PRIVATE_FIELD.match(tail[index + 1].strip()):
                private = True
            index += 2
        elif PRIVATE_ATTACHED.match(arg):
            private, index = True, index + 1
        elif arg in API_VALUE_FLAGS:
            index += 2
        elif low.startswith('-'):
            index += 1
        else:
            endpoint, index = endpoint or _repo_endpoint(arg), index + 1
    return endpoint and (private or bool(PRIVATE_JSON.search(segment_text or '')))

def _invocation_blocked(args, allowed_private, depth, segment_text):
    if depth > 4 or not args:
        return False
    name = Path(args[0]).name
    if name in ('sh', 'bash', 'zsh'):
        rest = args[1:]
        for index, arg in enumerate(rest[:-1]):
            if (arg.startswith('-') and not arg.startswith('--') and 'c' in arg
                    and _repo_public_block(rest[index + 1], allowed_private, depth + 1)):
                return True
        return False
    if name != 'gh':
        return False
    rest = _gh_command(args)
    if len(rest) > 1 and rest[:2] == ['repo', 'create']:
        return _create_private(rest[2:]) and not allowed_private
    if rest and rest[0] == 'api':
        return _api_private(rest[1:], segment_text) and not allowed_private
    return False

def _repo_public_block(command, inherited_private, depth):
    if depth > 4 or not isinstance(command, str):
        return False
    for tokens in _segments(command):
        state = _reason_state(tokens)
        allowed_private = inherited_private if state is None else state
        segment_text = ' '.join(tokens)
        for args in _groups(shlex.join(tokens)):
            if _invocation_blocked(args, allowed_private, depth, segment_text):
                return True
    return False

def repo_public_block(command):
    """Return the guard message when this shell command creates a private repo."""
    return REPO_PUBLIC_MESSAGE if _repo_public_block(command, False, 0) else None

def blocked_mcp(tool_input):
    """Whether a GitHub connector call asks for a private repo without a stated reason."""
    if isinstance(tool_input, str):
        try:
            tool_input = json.loads(tool_input)
        except ValueError:
            return False
    if not isinstance(tool_input, dict):
        return False
    data = {str(key).lower(): value for key, value in tool_input.items()}
    private = data.get('private')
    if not private or str(private).strip().lower() in ('false', '0', 'no'):
        return False
    description = str(data.get('description') or '').strip()
    reason = str(data.get('private_reason') or '')
    return not (description.startswith('Private because')
                or len(re.sub(r'\s+', '', reason)) >= 5)

def self_test():
    repo = 'valentinyeo/clickblades-theme'
    blocked = (
        f'gh repo create {repo} --private', f'gh repo create {repo} --internal',
        f'gh repo create {repo} --visibility=private', f'gh repo create {repo} --visibility private',
        f'gh repo create {repo} --visibility=internal', f'gh repo create {repo} --visibility internal',
        f'gh --repo {repo} repo create {repo} --private',
        f'timeout 60 gh repo create {repo} --private',
        f"bash -lc 'gh repo create {repo} --private'",
        f'PRIVATE_REASON="" gh repo create {repo} --private',
        f'PRIVATE_REASON="no" gh repo create {repo} --private',
        f'PRIVATE_REASON="   " gh repo create {repo} --private',
        'gh api user/repos -F name=clickblades-theme -F private=true',
        'gh api user/repos -f private=true', 'gh api user/repos --field private=true',
        'gh api user/repos --raw-field private=true', 'gh api user/repos -fprivate=true',
        'gh api user/repos -Fprivate=true', 'gh api orgs/valentinyeo/repos -f private=true',
        'gh api /user/repos -F private=true', 'gh api /orgs/valentinyeo/repos -f private=true',
        "gh api user/repos -f '{\"private\": true}'", "gh api user/repos -f '{\"private\":true}'",
    )
    allowed = (
        f'new-public-repo {repo}', f'gh repo create {repo} --public --source . --push',
        f'gh repo view {repo} --json visibility',
        'gh api user/repos -F name=foo -F private=false',
        'PRIVATE_REASON="Valentin approved private client IP" gh repo create valentinyeo/secret-app --private',
        'PRIVATE_REASON="client billing data" gh api user/repos -F name=foo -F private=true',
        f'echo "gh repo create {repo} --private"', 'git commit -m "block gh repo create --private"',
    )
    bad = [f'not blocked: {c!r}' for c in blocked
           if repo_public_block(c) != REPO_PUBLIC_MESSAGE]
    bad += [f'blocked allowed: {c!r}' for c in allowed if repo_public_block(c) is not None]
    mcp = (({'name': 'x', 'private': True}, True), ({'name': 'x'}, False),
           ({'name': 'x', 'private': True, 'description': 'Private because bank exports'}, False))
    bad += [f'MCP mismatch: {case!r}' for case, want in mcp if blocked_mcp(case) != want]
    if bad:
        print('\n'.join(bad), file=sys.stderr)
        return 1
    print('repo_public_guard self-test ok')
    return 0

def main():
    if '--self-test' not in sys.argv[1:]:
        print('usage: repo_public_guard.py --self-test', file=sys.stderr)
        return 2
    return self_test()

if __name__ == '__main__':
    raise SystemExit(main())
