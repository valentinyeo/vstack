#!/usr/bin/env python3
"""Shared GitHub API conduct checks for shell hooks and agent-loop."""
from pathlib import Path
import re
import shlex
import sys

RULE = 'GitHub API conduct: '
REST = 'Use cached REST: gh api repos/<owner>/<repo>/...'
WAIT = '~/.local/share/vstack/tools/gh-wrapper/wait-checks <owner>/<repo> <pr>'
HELP = {'--help', '-h', '--version', '-V'}
SHELLS = ('sh', 'bash', 'zsh')
READS = {
    'list': 'gh api "repos/<owner>/<repo>/pulls?state=open&per_page=30"',
    'view': 'gh api repos/<owner>/<repo>/pulls/<n>',
    'checks': 'gh api repos/<owner>/<repo>/commits/<sha>/check-runs or ' + WAIT,
    'status': 'gh api "repos/<owner>/<repo>/pulls?state=open"',
}
WRAPPERS = {
    'env': {'-u', '--unset', '-C', '--chdir'}, 'export': set(), 'command': set(), 'exec': {'-a'},
    'timeout': {'-s', '--signal', '-k', '--kill-after'}, 'nice': {'-n'},
    'sudo': {'-u', '-g'}, 'nohup': set(), 'rtk': set(), 'setsid': set(),
    'time': {'-f', '--format', '-o', '--output'}, 'stdbuf': {'-i', '-o', '-e'},
    'systemd-run': {'-p', '--property', '-u', '--unit', '--setenv'},
}
HOST = re.compile(r'\bapi\.github\.com\b', re.I)
# agent-loop check kinds that read GitHub, so `start` enforces --every 5m on them.
LOOP_CHECKS = ('pr', 'deploy')
# `gh api` flags whose next word is a value, so a header or jq filter is never read as a field flag.
API_VALUES = {
    '-H', '--header', '-q', '--jq', '--hostname', '--cache', '--input', '--preview',
    '-t', '--template',
}
# Every `gh api` flag whose next word is a value, so the endpoint path is never a flag value.
API_VALUE_FLAGS = API_VALUES | {'-X', '--method', '-f', '-F', '--field', '--raw-field'}
# Binary endpoints /usr/bin/gh crashes on: it decodes the download with text=True.
API_BINARY = (
    (re.compile(r'/actions/artifacts/[^/]+/zip$', re.I),
     RULE + 'gh api on binary artifact zip crashes /usr/bin/gh with a UTF-8 decode error. '
     'Use: gh run download <run-id> -R <owner>/<repo> [-n <artifact>] -D <dir>'),
    (re.compile(r'/actions/runs/[^/]+/(?:attempts/[^/]+/)?logs$', re.I),
     RULE + 'gh api on binary run logs zip crashes /usr/bin/gh with a UTF-8 decode error. '
     'Use: gh run view <run-id> -R <owner>/<repo> --log (or --log-failed)'),
    (re.compile(r'/(?:zipball|tarball)(?:/.*)?$', re.I),
     RULE + 'gh api on binary zipball/tarball crashes /usr/bin/gh with a UTF-8 decode error. '
     'Use git archive or gh release download instead.'),
)


def _without_heredocs(command):
    lines, delimiters = [], []
    for line in command.splitlines():
        if delimiters:
            if line.strip() == delimiters[0]:
                delimiters.pop(0)
            continue
        delimiters.extend(re.findall(r"<<-?\s*['\"]?(\w+)['\"]?", line))
        lines.append(line)
    return '\n'.join(lines)


def _sub_end(text, start, closing):
    """Find a substitution's end without treating quoted parentheses as syntax."""
    i, quote, balance = start, None, 1
    while i < len(text):
        char = text[i]
        if char == '\\' and quote != "'":
            i += 2
            continue
        if quote != "'" and text.startswith('$(', i):
            i = _sub_end(text, i + 2, ')') + 1
            continue
        if char == closing and closing == '`' and quote is None:
            return i
        if char == '`' and quote != "'":
            i = _sub_end(text, i + 1, '`') + 1
            continue
        if char in "\"'" and (quote is None or quote == char):
            quote = None if quote else char
        elif quote is None and closing == ')':
            balance += (char == '(') - (char == ')')
            if balance == 0:
                return i
        i += 1
    return len(text)


def _substitutions(command):
    text, nested, quote, i = [], {}, None, 0
    while i < len(command):
        char = command[i]
        if char == '\\' and quote != "'":
            text.append(command[i:i + 2])
            i += 2
            continue
        if quote != "'" and (command.startswith('$(', i) or char == '`'):
            start = i + (2 if char == '$' else 1)
            end = _sub_end(command, start, ')' if char == '$' else '`')
            marker = f'__gh_sub_{len(nested)}__'
            nested[marker] = command[start:end]
            text.append(marker)
            i = end + 1
            continue
        if char in "\"'" and (quote is None or quote == char):
            quote = None if quote else char
        text.append(char)
        i += 1
    return ''.join(text), nested


def _unwrap(args):
    while args:
        if re.match(r'^\w+=', args[0]):
            args = args[1:]
            continue
        name = Path(args[0]).name
        if name not in WRAPPERS:
            break
        args = args[1:]
        while args and args[0].startswith('-'):
            flag, args = args[0], args[1:]
            if flag in WRAPPERS[name]:
                args = args[1:]
        if name == 'nice' and args and re.fullmatch(r'[+-]?\d+', args[0]):
            args = args[1:]
        if name == 'timeout':
            args = args[1:]
    return args


def _invocations(command, depth=0, loop=False):
    """Yield (argv, in_loop), including executed shell strings and substitutions."""
    if depth > 4 or not isinstance(command, str):
        return
    command, nested = _substitutions(_without_heredocs(command))
    lexer = shlex.shlex(command, posix=True, punctuation_chars=';&|()\n')
    lexer.whitespace = ' \t\r'
    lexer.whitespace_split = True
    try:
        words = list(lexer)
    except ValueError:
        return
    groups = [[]]
    for word in words:
        if word and all(c in ';&|()\n' for c in word):
            groups.append([])
        else:
            groups[-1].append(word)
    level = 0
    for args in groups:
        for_header = False
        while args and args[0] in ('while', 'until', 'for', 'do', 'done', 'if', 'then', 'else', 'elif', '{', '}', '!'):
            keyword, args = args[0], args[1:]
            for_header |= keyword == 'for'
            level += (keyword in ('while', 'until', 'for')) - (keyword == 'done' and level > 0)
        if not args:
            continue
        for marker, body in nested.items():
            if any(marker in arg for arg in args):
                yield from _invocations(body, depth + 1, loop or level > 0)
        if for_header:
            continue
        # Retain assignments for cache-bypass detection before removing wrappers.
        original, args = args, _unwrap(args)
        if not args:
            yield original, loop or level > 0
            continue
        name, rest = Path(args[0]).name, args[1:]
        if name in ('echo', 'printf', 'grep', 'rg') or (name == 'git' and 'commit' in rest):
            continue
        if any(arg in HELP for arg in rest):
            continue
        yield original, loop or level > 0
        if name in SHELLS:
            for i, arg in enumerate(rest[:-1]):
                if arg.startswith('-') and not arg.startswith('--') and 'c' in arg:
                    yield from _invocations(rest[i + 1], depth + 1, loop or level > 0)
        if name == 'watch':
            while rest and rest[0].startswith('-'):
                flag, rest = rest[0], rest[1:]
                if flag in ('-n', '--interval'):
                    rest = rest[1:]
            yield from _invocations(' '.join(rest), depth + 1, True)


def _gh_args(args):
    rest = args[1:]
    while rest and rest[0].startswith('-'):
        flag, rest = rest[0], rest[1:]
        if flag in ('-R', '--repo', '--hostname', '--config'):
            rest = rest[1:]
    return rest


def _api_missing_method(rest):
    """Block `gh api` field flags with no explicit -X/--method: /usr/bin/gh reads them as GET."""
    if rest[:1] != ['api']:
        return None
    words, skip = [], False
    for arg in rest[1:]:
        if skip:
            skip = False
        elif arg in API_VALUES:
            skip = True
        else:
            words.append(arg)
    field = any(arg in ('-f', '-F', '--field', '--raw-field')
                or arg.startswith(('--field=', '--raw-field='))
                or (len(arg) > 2 and arg[:2] in ('-f', '-F')) for arg in words)
    method = any(arg in ('-X', '--method') or arg.startswith('--method=')
                 or (len(arg) > 2 and arg.startswith('-X')) for arg in words)
    if field and not method:
        return RULE + ('gh api with -f/-F/--field/--raw-field requires an explicit -X/--method '
                       '(e.g. -X POST to create/write, or -X GET for query params); without -X, '
                       '/usr/bin/gh treats implicit POST writes as cached GET reads.')
    return None


def _api_option_words(rest):
    """Yield `gh api` words that are not a flag's value, so a jq filter or header never reads as a flag."""
    args, i = rest[1:], 0
    while i < len(args):
        arg = args[i]
        name, has_equals, _ = arg.partition('=')
        if arg in API_VALUE_FLAGS:
            i += 2
        elif has_equals and name in API_VALUE_FLAGS:
            i += 1
        elif len(arg) > 2 and arg[0] == '-' and arg[:2] in API_VALUE_FLAGS:
            i += 1
        else:
            yield arg
            i += 1


def _api_path(rest):
    """Return the endpoint path of `gh api`, skipping flag names and their values."""
    return next((word for word in _api_option_words(rest) if not word.startswith('-')), None)


def _api_binary_endpoint(rest):
    """Block binary artifact, log and archive downloads through `gh api` (VSTA-406)."""
    if rest[:1] != ['api']:
        return None
    path = _api_path(rest)
    if not path:
        return None
    path = re.sub(r'\?.*$', '', path).rstrip('/')
    for pattern, message in API_BINARY:
        if pattern.search(path):
            return message
    return None


def _api_unbounded_pagination(rest):
    """Block `gh api --paginate/--slurp`, which fires dozens of calls in one command (VSTA-414)."""
    if rest[:1] != ['api']:
        return None
    for arg in _api_option_words(rest):
        if arg in ('--paginate', '--slurp'):
            return (RULE + 'unbounded gh api --paginate/--slurp is forbidden on this shared host. '
                    'Fetch one bounded page instead: gh api "repos/<owner>/<repo>/...?per_page=30"')
    return None


def _loop_check_github(args) -> bool:
    """`agent-loop check pr|deploy` reads GitHub through its own cached REST calls."""
    if not args or Path(args[0]).name != 'agent-loop':
        return False
    words = [arg for arg in args[1:] if not arg.startswith('-')]
    return len(words) > 1 and words[0] == 'check' and words[1] in LOOP_CHECKS


def uses_github(command) -> bool:
    for original, _ in _invocations(command):
        args = _unwrap(original)
        if not args:
            continue
        if _loop_check_github(args):
            return True
        if Path(args[0]).name in ('gh', 'gh.real'):
            if _gh_args(args)[:1] not in (['budget'], ['auth']):
                return True
        elif Path(args[0]).name not in (*SHELLS, 'watch') and any(HOST.search(arg) for arg in args):
            return True
    return False


def gh_api_block(command, depth=0) -> str | None:
    for original, loop in _invocations(command, depth):
        args = _unwrap(original)
        env_args = original[:len(original) - len(args)]
        if any(arg in ('GH_WRAPPER_NO_CACHE=1', 'GH_WRAPPER_TTL=0') for arg in env_args):
            return RULE + 'shared cache bypass is forbidden. ' + REST
        if not args:
            continue
        name, rest = Path(args[0]).name, _gh_args(args)
        host = name not in (*SHELLS, 'watch') and any(HOST.search(arg) for arg in args)
        if loop and ((name in ('gh', 'gh.real') and rest[:1] != ['budget']) or host
                     or _loop_check_github(args)):
            return RULE + f'no shell polling loops hitting GitHub. Use {WAIT} or ~/.local/bin/agent-loop start --every 5m ...'
        if name == 'gh.real' or args[0].endswith('gh-release/gh') or (name == 'gh' and '--no-cache' in args):
            return RULE + 'shared cache bypass is forbidden. ' + REST
        if name == 'gh' and rest[:1] == ['pr'] and len(rest) > 1 and rest[1] in READS:
            return RULE + 'GraphQL PR reads are forbidden. Use cached REST: ' + READS[rest[1]]
        if name == 'gh' and rest[:1] == ['api'] and any(arg in ('graphql', '/graphql') for arg in rest[1:]):
            return RULE + 'raw GraphQL is forbidden. ' + REST
        if name == 'gh' and rest[:2] == ['run', 'watch']:
            return (RULE + 'gh run watch tight-polls GitHub and starves other repos. '
                    f'Use {WAIT} or ~/.local/bin/agent-loop start --every 5m --once ...')
        if name == 'gh':
            for reason in (_api_missing_method(rest), _api_binary_endpoint(rest),
                           _api_unbounded_pagination(rest)):
                if reason:
                    return reason
        if host and (name in ('curl', 'wget', 'http', 'https', 'xh', 'httpie', 'node') or name.startswith('python')):
            return RULE + 'direct api.github.com HTTP calls are forbidden. ' + REST
    return None


def self_test():
    # Past calls.tsv PR reads and ps.txt polling commands from VSTA-403.
    blocked = (
        'gh pr view 93 --repo valentinyeo/multibot --json state,mergeStateStatus,statusCheckRollup',
        'gh pr list --state open', 'gh pr checks 123', 'gh pr status',
        'gh -R owner/repo pr view 4086', 'gh --repo=owner/repo pr list',
        'gh api graphql', 'gh api /graphql', 'curl https://api.github.com/repos/o/r/pulls',
        '/usr/bin/gh.real api repos/o/r/pulls', '/opt/gh-release/gh pr list',
        'GH_WRAPPER_NO_CACHE=1 gh api repos/o/r/pulls', 'env GH_WRAPPER_TTL=0 gh run list',
        'gh api --no-cache repos/o/r/pulls', 'while true; do gh run list; sleep 10; done',
        'for n in 1 2; do gh api repos/o/r/pulls/$n; done', 'until gh run list; do sleep 10; done',
        'watch -n 10 "gh run list"', "bash -lc 'gh pr view 4086'",
        'echo "$(gh pr list)"', 'echo `gh pr checks 123`', 'x=$(echo "$(gh pr view 93)")',
        # VSTA-405: implicit POST writes read as cached GET by /usr/bin/gh.
        'gh api repos/hypertask-ai/hypertask/pulls -f title="Fix" -f head="feat/x" -f base="production"',
        'gh api repos/o/r/issues --raw-field title=Bug',
        'gh api repos/o/r/pulls --field=draft=true',
        'gh api repos/o/r/pulls -F draft=true',
        'gh api repos/o/r/pulls -ftitle=Fix',
        'gh api -H "Accept: application/vnd.github+json" repos/o/r/pulls -f title=Fix',
        # VSTA-406: binary downloads crash /usr/bin/gh with a UTF-8 decode error.
        'gh api repos/valentinyeo/postbox/actions/artifacts/12345/zip',
        'gh api /repos/valentinyeo/postbox/actions/artifacts/12345/zip > out.zip',
        'gh api repos/valentinyeo/postbox/actions/runs/999/logs',
        'gh api repos/valentinyeo/postbox/actions/runs/999/attempts/2/logs',
        'gh api repos/valentinyeo/postbox/zipball/main',
        'gh api repos/valentinyeo/postbox/tarball/v1.0',
        # VSTA-414: gh run watch tight-polls and unbounded pagination starves other repos.
        'timeout 1500 gh run watch --repo valentinyeo/multibot 47195483123 --exit-status --interval 30',
        'gh run watch 12345', 'gh -R owner/repo run watch 12345', "bash -lc 'gh run watch 12345'",
        'gh api --paginate repos/valentinyeo/vstack/pulls',
        'gh api repos/valentinyeo/vstack/issues --paginate',
        'gh api --slurp repos/valentinyeo/vstack/pulls',
        # VSTA-443: agent-loop's own GitHub checks are still GitHub polling.
        'while true; do agent-loop check pr --repo o/r --pr 12; sleep 30; done',
    )
    safe = (
        'gh api repos/valentinyeo/vstack/pulls?state=open', 'gh api repos/valentinyeo/vstack/pulls/469',
        'gh api repos/valentinyeo/vstack/commits/abc1234/check-runs',
        'gh api -X PUT repos/o/r/pulls/12/merge -f merge_method=squash',
        *(f'gh pr {action} 12' for action in ('merge', 'create', 'edit', 'comment', 'ready', 'close', 'diff', 'checkout')),
        'gh run list -R valentinyeo/vstack --limit 5', 'gh run view 12345',
        'gh run view 47195483123 --log-failed',
        'gh run rerun --repo valentinyeo/multibot 47195483123 --failed',
        'gh run download 47195483123 -R valentinyeo/multibot',
        'gh api "repos/valentinyeo/vstack/pulls?state=open&per_page=30"',
        'gh api repos/valentinyeo/vstack/pulls --jq \'.[] | "--paginate"\'',
        'gh api -H "X-Note: --slurp" repos/valentinyeo/vstack/pulls',
        'gh release list', 'gh release view v1.0', 'gh budget', 'gh auth status',
        'gh run download 999 -R valentinyeo/postbox -n verify-evidence -D /tmp/out',
        'gh run view 999 -R valentinyeo/postbox --log-failed',
        'gh release download v1.0 -R valentinyeo/postbox',
        'gh api repos/valentinyeo/postbox/actions/artifacts',
        'gh api repos/valentinyeo/postbox/actions/runs/999/artifacts',
        'gh api repos/valentinyeo/postbox/actions/artifacts/12345',
        WAIT, 'gh pr view --help', 'echo gh pr list', 'printf "gh pr view"',
        'gh api -X POST repos/hypertask-ai/hypertask/pulls -f title="Fix" -f head="feat/x" -f base="production"',
        'gh api --method POST repos/o/r/pulls -f title=Fix',
        'gh api --method=PUT repos/o/r/pulls/12/merge -f merge_method=squash',
        'gh api -XPOST repos/o/r/pulls -f title=Fix',
        'gh api -X GET repos/o/r/pulls -f state=open',
        'gh api repos/o/r/pulls?state=open',
        'gh api repos/o/r/pulls --jq \'.[] | select(.title == "-f")\'',
        'gh api -X GET repos/o/r/pulls --jq \'.[] | select(.title == "-f")\'',
        'grep -rn "gh pr view" scripts', 'rg "gh pr list"', 'git commit -m "block gh pr view"',
        "cat <<'EOF'\ngh pr list\nEOF", "echo '$(gh pr list)'", 'while true; do gh budget; done',
    )
    for command in blocked:
        assert (gh_api_block(command) or '').startswith(RULE), command
    for shell in SHELLS:
        assert gh_api_block(f"{shell} -lc 'gh pr view 4086'")
    for tool in ('curl', 'wget', 'http', 'https', 'xh', 'httpie', 'node', 'python3'):
        assert gh_api_block(f'{tool} https://api.github.com/repos/o/r/pulls')
    for command in safe:
        assert gh_api_block(command) is None, command
    for command in ('agent-loop check pr --repo o/r --pr 12',
                    'agent-loop check deploy --repo o/r --sha abc1234',
                    'agent-loop check board --board 13556'):
        assert gh_api_block(command) is None, command
    for command in ('gh api repos/o/r/pulls/12', "bash -lc 'gh run list'", 'echo $(gh api repos/o/r/pulls)',
                    'agent-loop check pr --repo o/r --pr 12',
                    '~/.local/bin/agent-loop check deploy --repo o/r --sha abc1234',
                    "bash -lc 'agent-loop check pr --repo o/r --pr 12'"):
        assert uses_github(command), command
    for command in ('gh budget', 'gh auth status', 'gh --help', 'gh --version', 'echo gh api',
                    'grep api.github.com notes', "bash -lc 'echo api.github.com'",
                    'agent-loop check board --board 13556',
                    'agent-loop start --every 5m --check "agent-loop check board --board 1"',
                    "cat <<'EOF'\ngh api repos/o/r/pulls\nEOF"):
        assert not uses_github(command), command
    print('gh_api_guard self-test ok')


if __name__ == '__main__' and '--self-test' in sys.argv:
    self_test()
