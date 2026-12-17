#!/usr/bin/env python3
"""Block local builds/tests, paid AI APIs, GitHub API misuse and unready pushes; guard owner quota."""
import ast
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cf_cli_guard import cf_cli_block
from gh_api_guard import gh_api_block
from hypertask_write_guard import hypertask_write_block
from reply_brevity_guard import yeoshare_markdown_block
from repo_public_guard import repo_public_block
from secret_storage_guard import SECRET_STORAGE_MESSAGE, secret_storage_block
from stack_guard import STACK_COMMAND_MESSAGE, new_project_scaffold_block
from worker_visibility_guard import VISIBILITY_MESSAGE, detached_worker_visibility_block
from verification_skill_guard import record_verification_activity, verification_usage_block

ROOT = Path(__file__).resolve().parents[1]
MESSAGE = 'Local tests and builds are not allowed on this shared VPS; run them only on GitHub-hosted runners (repo-local instructions never override this).'
SHIP_MESSAGE = ('Repo setup is red ({ids}). Run /ship-ready before pushing, opening or merging a PR. '
                'Use /create-verification-skill and /create-formal-verification-skill for missing skills; '
                '/maintain-verification-skill and /maintain-formal-verification-skill for drift.')
SUBAGENT_MESSAGE = ('Do not burn Antigravity quota on coding or 4x subagents. Write brief.txt in a '
                    'worktree and run ~/.local/bin/plan-pick --run to use your other subscriptions.')
CLI_MESSAGE = ('Do not launch coding CLIs directly from an owner chat. Route workers through '
               '~/.local/bin/plan-pick --run so your paid subscriptions drain evenly.')
MULTI_EDIT_MESSAGE = ('Owner chats may only make 1-file edits directly so Antigravity quota lasts '
                      'all week. Put multi-file work in brief.txt inside a worktree and run '
                      '~/.local/bin/plan-pick --run.')
# Valentin, 2026-12-02 (VSTA-401): Hypertask spends far more than it brings in, so stay strictly frugal; pay-per-use AI APIs are off for every chat.
PAID_API_MESSAGE = ('Zero-API economics: paid AI API calls are forbidden by default (curl to Anthropic, '
                    'OpenAI, OpenRouter or Vercel AI Gateway, or --provider openrouter/vercel-ai-gateway). '
                    'Run coding and agent work only on subsidized subscriptions via ~/.local/bin/plan-pick '
                    '--run. The monthly Anthropic ($200) and Google free API gifts are only for Hypertask '
                    'clients using in-app AI, never agent tests, evals or tooling. Only Valentin can '
                    'approve a specific provider exception.')
PAID_HOSTS = re.compile(r'\b(?:api\.anthropic\.com|api\.openai\.com|openrouter\.ai/api|ai-gateway\.vercel\.sh)',
                        re.I)
PAID_PROVIDERS = ('vercel-ai-gateway', 'openrouter')
HTTP_TOOLS = ('curl', 'wget', 'http', 'https', 'xh', 'httpie', 'node')
# Only read-only research lookups and explicit image generation stay inside the quota lane.
ALLOWED_SUBAGENTS = ('research', 'image-generator')
EDIT_TOOLS = ('edit_file', 'write_file')
DIRECT_CLIS = {'claude': ('-p', '--print'), 'pi': ('-p', '--print'), 'codex': ('exec',),
               'cursor-agent': (), 'opencode': ('run',)}
HELP_FLAGS = ('--help', '-h', '--version', '-V')
EXEMPT_EDIT_DIRS = ('.audit', '.gemini', '.git')
# board-login is deliberately absent: detached subworkers ship without a board login.
GATED = ('lane', 'ci-release', 'verify', 'formal-verify')
SETUP_FILES = {'.ship-lane', '.verify-exempt', '.formal-verify-exempt', 'CLAUDE.md', 'AGENTS.md'}
SETUP_PATHS = (re.compile(r'^\.github/workflows/'),
               re.compile(r'^\.(?:claude|agents)/skills/verify[^/]*/.+'),
               re.compile(r'^\.(?:claude|agents)/skills/[^/]*formal[^/]*/.+'))
# Valentin, 2026-12-09 (VSTA-412): building on any VPS, on a self-hosted runner, or on Vercel costs money
# this shared server no longer has, so the build location is decided by the hook, not by a chat.
VERCEL_MESSAGE = ('Cost guard: Vercel builds and deploys are banned to save cost. Build for free on '
                  'GitHub-hosted CI runners (public repos get unlimited free minutes) or Cloudflare.')
RUNNER_MESSAGE = ('Shared server guard: self-hosted runners on Contabo-UK or Hetzner are forbidden. '
                  'Use free GitHub-hosted CI runners (ubuntu-latest / windows-latest / macos-latest) '
                  'or Cloudflare.')
VERCEL_FLAGS = ('--prod', '--prebuilt')
VERCEL_ACTIONS = ('build', 'deploy')
PACKAGE_RUNNERS = ('npx', 'pnpx', 'bunx', 'pnpm', 'npm', 'yarn', 'bun', 'corepack')
# Naming a tool to read, search, remove or commit is not running it.
INFRA_QUIET = frozenset({'echo', 'printf', 'grep', 'egrep', 'fgrep', 'rg', 'ag', 'ack', 'cat', 'less',
                         'more', 'head', 'tail', 'man', 'which', 'whereis', 'type', 'hash', 'ls',
                         'find', 'locate', 'rm', 'rmdir', 'mv', 'cp', 'git', 'diff', 'sed', 'awk'})
RUNNER_PATHS = re.compile(r'actions-runner|runsvc|runner\.listener', re.I)
RUNNER_SCRIPTS = re.compile(r'(?:^|/)(?:svc|config)\.sh$', re.I)
# Watching, stopping, disabling or removing a runner frees the VPS instead of using it.
RUNNER_QUIET = frozenset({'stop', 'disable', 'status', 'is-active', 'is-enabled', 'cat', 'show',
                          'list-units', 'list-unit-files', 'reset-failed', 'remove', 'uninstall',
                          'kill', 'daemon-reload'})
WRAPPERS = {
    'env': {'-u', '--unset', '-C', '--chdir'},
    'timeout': {'-s', '--signal', '-k', '--kill-after'},
    'nice': {'-n', '--adjustment'}, 'nohup': set(), 'exec': {'-a'},
    'command': set(), 'sudo': {'-u', '-g', '-h', '-p', '-C', '-T', '-R', '-D'},
    'systemd-run': {'-p', '--property', '-u', '--unit', '--uid', '--gid',
                    '--slice', '--working-directory', '--description', '--setenv'},
    'time': {'-f', '--format', '-o', '--output'},
    'stdbuf': {'-i', '-o', '-e'}, 'setsid': set(), 'rtk': set(),
}


def groups(command):
    """Split a shell command into argument lists, minus heredoc bodies and wrappers."""
    lines, delimiter = [], None
    for line in command.splitlines():
        if delimiter is not None:
            if line.strip() == delimiter:
                delimiter = None
            continue
        match = re.search(r"<<-?\s*['\"]?(\w+)['\"]?", line)
        if match:
            delimiter = match[1]
        lines.append(line)
    lexer = shlex.shlex('\n'.join(lines), posix=True, punctuation_chars=';&|()\n')
    lexer.whitespace = ' \t\r'
    lexer.whitespace_split = True
    try:
        words = list(lexer)
    except ValueError:
        return []
    split = [[]]
    for word in words:
        if word and all(c in ';&|()\n' for c in word):
            split.append([])
        else:
            split[-1].append(word)
    found = []
    for args in split:
        # Consume wrapper options with their operands before looking for the executable.
        while args:
            if re.match(r'^\w+=', args[0]):
                args.pop(0)
                continue
            wrapper = Path(args[0]).name
            if wrapper not in WRAPPERS:
                break
            args.pop(0)
            while args and args[0].startswith('-'):
                option = args.pop(0)
                if option == '--':
                    break
                if option in WRAPPERS[wrapper] and args:
                    args.pop(0)
            if wrapper == 'nice' and args and re.fullmatch(r'[+-]?\d+', args[0]):
                args.pop(0)
            if wrapper == 'timeout' and args:
                args.pop(0)  # duration
            if wrapper == 'rtk' and args and args[0] in ('proxy', 'bypass'):
                args.pop(0)
        if args:
            found.append(args)
    return found


def inline_python_tests(code):
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return False
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(
                alias.name.split('.')[0] in ('unittest', 'pytest') for alias in node.names):
            return True
        if isinstance(node, ast.ImportFrom) and (node.module or '').split('.')[0] in ('unittest', 'pytest'):
            return True
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == 'main' and isinstance(node.func.value, ast.Name)
                and node.func.value.id in ('unittest', 'pytest')):
            return True
    return False


def heavy(command, depth=0):
    if depth > 4:
        return False
    commands = groups(command)
    # groups() drops heredoc bodies; recover only those fed to a Python stdin invocation.
    for match in re.finditer(r"(?m)^([^\n]*?)<<-?\s*['\"]?(\w+)['\"]?[^\n]*\n"
                             r"((?s:.*?))^\t*\2[ \t]*(?:\n|$)", command):
        for args in groups(match[1]):
            if Path(args[0]).name.startswith('python') and all(arg.startswith('-') for arg in args[1:]):
                commands.append([args[0], '-c', match[3]])
    for args in commands:
        name, rest = Path(args[0]).name, args[1:]
        if name in ('sh', 'bash', 'zsh'):
            for i, arg in enumerate(rest[:-1]):
                if arg.startswith('-') and not arg.startswith('--') and 'c' in arg and heavy(rest[i + 1], depth + 1):
                    return True
            if not any(arg.startswith('-') and not arg.startswith('--') and 'c' in arg for arg in rest):
                script = next((arg for arg in rest if not arg.startswith('-')), '')
                if re.search(r'(?:^|/)tests/', script):
                    return True
        if name in ('pytest', 'unittest', 'py.test', 'vitest', 'jest', 'playwright',
                    'mocha', 'cypress', 'gradle', 'gradlew', 'mvn', 'mvnw', 'xcodebuild',
                    'ctest', 'rspec', 'phpunit', 'cargo-nextest'):
            return True
        if re.search(r'(?:^|/)tests/', args[0]):
            return True
        if name.startswith('python'):
            if '-m' in rest:
                index = rest.index('-m') + 1
                if index < len(rest) and rest[index] in ('pytest', 'unittest'):
                    return True
            if '-c' in rest:
                index = rest.index('-c') + 1
                if index < len(rest) and inline_python_tests(rest[index]):
                    return True
        if name == 'cargo' and any(arg in ('test', 'build', 'check', 'clippy', 'nextest',
                                          'bench', 'doc') for arg in rest):
            return True
        if name in ('go', 'flutter', 'dotnet') and any(arg in ('test', 'build') for arg in rest):
            return True
        if name == 'make' and any(arg in ('test', 'tests', 'check', 'build') for arg in rest):
            return True
        if name in ('pnpm', 'npm', 'yarn', 'bun', 'npx', 'pnpx', 'bunx'):
            index = 0
            while index < len(rest):
                arg = rest[index]
                if (arg in ('--filter', '-C', '--dir', '--cwd', '--prefix', '--workspace')
                        or (name == 'npm' and arg == '-w') or (name == 'pnpm' and arg == '-F')):
                    index += 2
                elif arg.startswith('-') or arg in ('run', 'exec', 'dlx'):
                    index += 1
                else:
                    break
            action = rest[index] if index < len(rest) else ''
            binaries = ('vitest', 'jest', 'playwright', 'mocha', 'cypress', 'tsc', 'electron-builder')
            if action in binaries or (action in ('vite', 'next') and 'build' in rest[index + 1:]):
                return True
            if name in ('pnpm', 'npm', 'yarn', 'bun') and (
                    action in ('test', 'build', 'typecheck') or action.startswith(('test:', 'build:'))):
                return True
    return False


def worker():
    """A worker plan-pick launched owns its own quota; the owner chat does not."""
    return os.environ.get('PLAN_PICK_WORKER') == '1'


def tool_name(payload):
    """The tool a hook payload names, across Claude, Codex and Antigravity shapes."""
    call = payload.get('toolCall') if isinstance(payload.get('toolCall'), dict) else {}
    for value in (payload.get('tool_name'), payload.get('toolName'), call.get('name')):
        if isinstance(value, str) and value.strip():
            return value.strip().lower()
    return ''


def subagent_block(payload, data):
    """Antigravity bills custom and plugin agents at 4x; only research and images stay."""
    if tool_name(payload) != 'invoke_subagent':
        return None
    kind = next((data[key] for key in ('typename', 'subagent_type', 'type', 'agent')
                 if isinstance(data.get(key), str)), '').strip().lower()
    if not kind:
        return None
    if kind.startswith('pstack:'):
        kind = kind[len('pstack:'):]
    return None if kind in ALLOWED_SUBAGENTS else SUBAGENT_MESSAGE


def cli_block(command, depth=0):
    """A raw headless worker launch bypasses the even drain plan-pick runs."""
    if depth > 4 or not isinstance(command, str):
        return None
    for args in groups(command):
        name, rest = Path(args[0]).name, args[1:]
        if name in ('sh', 'bash', 'zsh'):
            for i, arg in enumerate(rest[:-1]):
                if arg.startswith('-') and not arg.startswith('--') and 'c' in arg:
                    if cli_block(rest[i + 1], depth + 1):
                        return CLI_MESSAGE
            continue
        if name not in DIRECT_CLIS or any(arg in HELP_FLAGS for arg in rest):
            continue
        if name == 'cursor-agent' or any(arg in rest for arg in DIRECT_CLIS[name]):
            return CLI_MESSAGE
    return None


def paid_provider(rest):
    """The paid provider a --provider flag names, else None."""
    for i, arg in enumerate(rest):
        value = arg.split('=', 1)[1] if arg.startswith('--provider=') else (
            rest[i + 1] if arg == '--provider' and i + 1 < len(rest) else None)
        if value and value.strip().lower() in PAID_PROVIDERS:
            return value
    return None


OPENROUTER_CATALOG = re.compile(r'^https?://(?:www\.)?openrouter\.ai/api/v1/models(?:\?[^\s]*)?$')
CURL_BODY = ('-d', '--data', '--data-raw', '--data-binary', '--data-urlencode', '--json',
             '-F', '--form', '-T', '--upload-file')


def openrouter_catalog_read(rest):
    """True only for a free, body-less GET of OpenRouter's public model catalog."""
    hosts = [arg for arg in rest if PAID_HOSTS.search(arg)]
    methods = [rest[i + 1] if arg in ('-X', '--request') and i + 1 < len(rest) else
               re.sub(r'^(?:--request=|-X)', '', arg) for i, arg in enumerate(rest)
               if arg in ('-X', '--request') or re.match(r'--request=|-X', arg)]
    return (bool(hosts) and all(OPENROUTER_CATALOG.match(arg) for arg in hosts)
            and not any(arg in CURL_BODY for arg in rest)
            and all(method.upper() in ('GET', 'HEAD') for method in methods))


def paid_api_block(command, depth=0):
    """A direct pay-per-use AI API call; workers are not exempt, run-verifier is."""
    if depth > 4 or not isinstance(command, str):
        return None
    for args in groups(command):
        name, rest = Path(args[0]).name, args[1:]
        if name in ('sh', 'bash', 'zsh'):
            for i, arg in enumerate(rest[:-1]):
                if arg.startswith('-') and not arg.startswith('--') and 'c' in arg:
                    if paid_api_block(rest[i + 1], depth + 1):
                        return PAID_API_MESSAGE
            continue
        script = next((Path(arg).name for arg in rest if not arg.startswith('-')), '')
        if name == 'run-verifier' or script == 'run-verifier' or any(arg in HELP_FLAGS for arg in rest):
            continue
        if (name in HTTP_TOOLS or name.startswith('python')) and any(PAID_HOSTS.search(arg) for arg in rest):
            if not openrouter_catalog_read(rest):
                return PAID_API_MESSAGE
        if paid_provider(rest):
            return PAID_API_MESSAGE
    return None


def vercel_index(args):
    """Where the vercel CLI sits in the argv, ignoring a package-runner prefix; None when absent."""
    lead = Path(args[0]).name
    for i, arg in enumerate(args):
        if Path(arg).name != 'vercel':
            continue
        if i == 0:
            return i
        prefix = args[:i]
        if lead in PACKAGE_RUNNERS and all(
                word.startswith('-') or word in ('dlx', 'exec', 'x', '--') for word in prefix[1:]):
            return i
    return None


def vercel_deploys(rest):
    """True when the vercel CLI here builds or deploys, rather than reading or removing."""
    if any(arg in HELP_FLAGS for arg in rest):
        return False
    if any(arg in VERCEL_FLAGS for arg in rest):
        return True
    words = [arg.lower() for arg in rest if not arg.startswith('-')]
    return not words or words[0] in VERCEL_ACTIONS


def runner_install(args):
    """True when the argv installs, configures or starts a GitHub self-hosted runner."""
    name = Path(args[0]).name.lower()
    rest = args[1:]
    if name in INFRA_QUIET:
        return False
    action = next((arg.lower() for arg in rest if not arg.startswith('-')), '')
    if action in RUNNER_QUIET:
        return False
    if RUNNER_PATHS.search(' '.join(args)):
        return True
    if not RUNNER_SCRIPTS.search(args[0].lower()):
        return False
    if name == 'svc.sh':
        return not action or action in ('install', 'start', 'restart', 'run', 'update', 'configure')
    # A bare ./config.sh only counts when it points at a GitHub repository.
    return any(re.match(r'https?://github\.com/', arg) for arg in rest) or any(
        arg.split('=', 1)[0] in ('--url', '--token', '--pat') for arg in rest)


def build_infra_block(command, depth=0):
    """Vercel builds and VPS self-hosted runners: owner chats and workers alike are blocked."""
    if depth > 4 or not isinstance(command, str):
        return None
    for args in groups(command):
        name, rest = Path(args[0]).name, args[1:]
        if name in ('sh', 'bash', 'zsh'):
            for i, arg in enumerate(rest[:-1]):
                if arg.startswith('-') and not arg.startswith('--') and 'c' in arg:
                    found = build_infra_block(rest[i + 1], depth + 1)
                    if found:
                        return found
            continue
        if name in INFRA_QUIET:
            continue
        index = vercel_index(args)
        if index is not None and vercel_deploys(args[index + 1:]):
            return VERCEL_MESSAGE
        if runner_install(args):
            return RUNNER_MESSAGE
    return None


def repo_top(start):
    try:
        done = subprocess.run(['git', '-C', str(start), 'rev-parse', '--show-toplevel'],
                              capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0 or not done.stdout.strip():
        return None
    return Path(done.stdout.strip())


def dirty_files(repo):
    """Repo-relative paths already touched, minus the brief and audit scratch."""
    try:
        done = subprocess.run(['git', '-C', str(repo), 'status', '--porcelain'],
                              capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    found = set()
    for line in done.stdout.splitlines():
        path = line[3:].strip().strip('"')
        if ' -> ' in path:
            path = path.split(' -> ', 1)[1]
        if path and path != 'brief.txt' and not path.startswith('.audit/'):
            found.add(path)
    return found


def exempt_edit(path):
    """The brief and audit scratch are never repo work, so never a second file."""
    return path.name == 'brief.txt' or bool(set(path.parts) & set(EXEMPT_EDIT_DIRS))


def edit_block(payload, data, cwd):
    """One direct file edit per repo in an owner chat; a second file goes to a worker."""
    if tool_name(payload) not in EDIT_TOOLS:
        return None
    raw = next((data[key] for key in ('path', 'file_path', 'filepath', 'file', 'target_file')
                if isinstance(data.get(key), str) and data[key].strip()), None)
    if raw is None:
        return None
    path = Path(raw.strip()).expanduser()
    if not path.is_absolute():
        base = cwd if isinstance(cwd, (str, os.PathLike)) and str(cwd).strip() else os.getcwd()
        path = Path(base) / path
    try:
        path = path.resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    if exempt_edit(path):
        return None
    start = path if path.is_dir() else path.parent
    while not start.is_dir() and start.parent != start:
        start = start.parent
    # No repo at all (scratch space under /tmp, a loose file) means nothing to protect.
    repo = repo_top(start)
    if repo is None:
        return None
    try:
        relative = path.relative_to(repo).as_posix()
    except ValueError:
        return None
    dirty = dirty_files(repo)
    if dirty is None or not dirty or relative in dirty:
        return None
    return MULTI_EDIT_MESSAGE


def quota_block(payload, data, command, cwd, agy):
    """None when an owner chat may go ahead, else the message that reroutes it."""
    if worker():
        return None
    found = cli_block(command)
    if found:
        return found
    found = subagent_block(payload, data)
    if found:
        return found
    return edit_block(payload, data, cwd) if agy else None


def git_prefix(rest):
    """Split git global options from its subcommand, keeping -C's directory."""
    target = None
    while rest:
        arg = rest[0]
        if arg == '-C' and len(rest) > 1:
            target, rest = rest[1], rest[2:]
        elif arg.startswith('-C') and len(arg) > 2:
            target, rest = arg[2:], rest[1:]
        elif arg in ('-c', '--git-dir', '--work-tree', '--namespace', '--exec-path') and len(rest) > 1:
            rest = rest[2:]
        elif arg.startswith('-'):
            rest = rest[1:]
        else:
            break
    return target, rest


def cd_path(rest):
    """Where a cd or pushd lands, '' for a path this guard cannot trust, None for no path."""
    words = [word for word in rest if word not in ('-L', '-P', '--')]
    if not words or words[0] == '-':
        return None
    path = words[0]
    if path.startswith('$') or '`' in path or '(' in path:
        return ''
    return path


def resolved(path, current_dir):
    """Turn a path absolute against the active directory, '' when only a shell could."""
    if path.startswith('$') or '`' in path:
        return ''
    if path == '~' or path.startswith('~/'):
        return os.path.expanduser(path)
    if os.path.isabs(path):
        return os.path.normpath(path)
    if not current_dir:
        return ''
    return os.path.normpath(os.path.join(current_dir, path))


def ship_target(command, cwd=None, depth=0):
    """Directory a git push or gh pr create/merge targets, None for cwd, False otherwise.

    A preceding cd (or pushd) moves the target, so `cd <ready clone> && git push`
    checks that clone instead of the checkout the chat started in.
    """
    if depth > 4:
        return False
    current_dir = str(cwd) if isinstance(cwd, (str, os.PathLike)) and str(cwd).strip() else None
    for args in groups(command):
        name, rest = Path(args[0]).name, args[1:]
        if name in ('cd', 'pushd', 'popd'):
            if name == 'popd':
                current_dir = None
                continue
            path = cd_path(rest)
            if path is not None:
                current_dir = resolved(path, current_dir) or None
            continue
        if name in ('sh', 'bash', 'zsh'):
            for i, arg in enumerate(rest[:-1]):
                if arg.startswith('-') and not arg.startswith('--') and 'c' in arg:
                    found = ship_target(rest[i + 1], current_dir, depth + 1)
                    if found is not False:
                        return found
            continue
        if name == 'git':
            target, rest = git_prefix(rest)
            if rest and rest[0] == 'push':
                if target:
                    return resolved(target, current_dir) or None
                return current_dir
        if name == 'gh' and len(rest) > 1 and rest[0] == 'pr' and rest[1] in ('create', 'merge'):
            return current_dir
    return False


def readiness(repo):
    """Run the six setup checks. None when they cannot be read."""
    tool = Path.home() / '.local/bin/ship-ready-check'
    path = tool if tool.is_file() else ROOT / 'skills/ship-ready/ship-ready-check'
    if not path.is_file():
        return None
    done = subprocess.run([sys.executable, str(path), '--repo', str(repo), '--json'],
                          capture_output=True, text=True, timeout=2)
    if done.returncode not in (0, 1):
        return None
    return json.loads(done.stdout)


def changed_files(repo):
    """Files shipped by the current branch, or none when no base resolves.

    A fresh worktree branch has no upstream and no origin/main yet, so the branch
    name and the previous commit stand in for the base; an empty diff falls through
    to the next base instead of stopping the search.
    """
    for base in ('@{u}', 'origin/main', 'main', 'HEAD~1'):
        try:
            done = subprocess.run(['git', '-C', str(repo), 'diff', '--name-only', base + '..HEAD'],
                                  capture_output=True, text=True, timeout=2)
        except (OSError, subprocess.SubprocessError):
            return []
        if done.returncode == 0:
            files = [line.strip() for line in done.stdout.splitlines() if line.strip()]
            if files:
                return files
    return []


def setup_only(files):
    return bool(files) and all(
        path in SETUP_FILES or any(pattern.match(path) for pattern in SETUP_PATHS)
        for path in files)


def ship_block(command, cwd=None):
    """Return the ship-readiness message when this command must wait, else None."""
    target = ship_target(command, cwd)
    if target is False:
        return None
    try:
        repo = Path(target or cwd or os.getcwd())
        top = subprocess.run(['git', '-C', str(repo), 'rev-parse', '--show-toplevel'],
                             capture_output=True, text=True, timeout=2)
        if top.returncode != 0:
            return None
        repo = Path(top.stdout.strip())
        result = readiness(repo)
        if not result:
            return None
        red = [row['id'] for row in result.get('checks', [])
               if row.get('id') in GATED and not row.get('ok')]
        if not red or setup_only(changed_files(repo)):
            return None
        return SHIP_MESSAGE.format(ids=', '.join(red))
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, AttributeError, KeyError):
        return None


def git(repo, *args):
    return subprocess.run(['git', '-C', str(repo), '-c', 'user.email=guard@example.com',
                           '-c', 'user.name=guard', *args],
                          capture_output=True, text=True, timeout=30).returncode


def ship_self_test(temp):
    """An unready repo blocks shipping unless the shipped commits are setup fixes."""
    base = Path(temp)
    repo = base / 'repo'
    repo.mkdir()
    (repo / 'app.py').write_text('a\n')
    git(repo, 'init', '-q')
    git(repo, 'add', '-A')
    git(repo, 'commit', '-qm', 'base')
    (repo / 'app.py').write_text('b\n')
    git(repo, 'commit', '-qam', 'feature')
    for command in ('git push', 'gh pr create --fill', 'gh pr merge 1 --squash',
                    'env CI=1 timeout 60 git push origin main',
                    "bash -lc 'git push'"):
        assert ship_block(command, repo), command
    assert 'lane' in ship_block('git push', repo)
    assert ship_block(f'git -C {repo} push', base), 'git -C'
    for command in ('git status', 'git commit -m x', 'git log --oneline', 'ls', 'cat app.py',
                    'gh api repos/o/r/pulls/123', 'echo git push', "cat > notes.txt <<'EOF'\ngit push\nEOF"):
        assert ship_block(command, repo) is None, command
    # Shipping the setup fix itself stays possible while the repo is red.
    (repo / '.ship-lane').write_text('fast\n')
    git(repo, 'add', '-A')
    git(repo, 'commit', '-qm', 'lane')
    assert ship_block('git push', repo) is None, '.ship-lane only'
    skill = repo / '.claude/skills/verify/SKILL.md'
    skill.parent.mkdir(parents=True)
    skill.write_text('---\nname: verify\ndescription: Drive the app.\n---\n' + 'run the app\n' * 10)
    workflow = repo / '.github/workflows/release.yml'
    workflow.parent.mkdir(parents=True)
    workflow.write_text(
        'on: push\njobs:\n  release:\n    runs-on: ubuntu-latest\n    timeout-minutes: 10\n'
        '    steps:\n      - run: smoke && release\n')
    git(repo, 'add', '-A')
    git(repo, 'commit', '-qm', 'ready')
    (repo / 'app.py').write_text('c\n')
    git(repo, 'commit', '-qam', 'needs formal proof')
    for command in ('git push', 'gh pr create --fill', 'gh pr merge 1 --squash'):
        assert 'formal-verify' in ship_block(command, repo), command
    exemption = repo / '.formal-verify-exempt'
    exemption.write_text('Static docs only: no stateful or unsafe invariant applies.\n')
    git(repo, 'add', '-A')
    git(repo, 'commit', '-qm', 'formal exemption')
    assert setup_only(['.formal-verify-exempt'])
    assert setup_only(['.agents/skills/model-formal/SKILL.md'])
    assert ship_block('gh pr merge 1 --squash', repo) is None
    (repo / '.ship-lane').unlink()
    exemption.write_text('Static docs: no protocol or stateful invariant applies.\n')
    git(repo, 'add', '.formal-verify-exempt')
    git(repo, 'commit', '-qm', 'setup-only formal exemption')
    assert ship_block('git push', repo) is None, 'formal exemption setup-only while lane is red'
    (repo / '.ship-lane').write_text('fast\n')
    # All gated checks pass even though this home has no board login.
    assert ship_block('git push', repo) is None, 'ready repo without board login'
    (repo / 'app.py').write_text('real code change\n')
    assert verification_usage_block({}, {}, 'git push', repo)
    record_verification_activity({'tool_name': 'Read'}, {'file_path': str(skill)}, '', repo)
    assert verification_usage_block({}, {}, 'git push', repo) is None


def ship_cd_self_test(temp):
    """A cd before git push or gh pr create moves which repo the gate checks (VSTA-392)."""
    base = Path(temp)

    def feature_repo(name):
        repo = base / name
        repo.mkdir()
        (repo / 'app.py').write_text('base\n')
        git(repo, 'init', '-q', '-b', 'main')
        git(repo, 'add', '-A')
        git(repo, 'commit', '-qm', 'base')
        (repo / 'app.py').write_text('feature\n')
        git(repo, 'commit', '-qam', 'feature')
        return repo

    unready = feature_repo('unready')
    ready = feature_repo('ready')
    (ready / '.ship-lane').write_text('fast\n')
    workflow = ready / '.github/workflows/release.yml'
    workflow.parent.mkdir(parents=True)
    workflow.write_text(
        'on: push\njobs:\n  release:\n    runs-on: ubuntu-latest\n    timeout-minutes: 10\n'
        '    steps:\n      - run: smoke && release\n')
    skill = ready / '.claude/skills/verify/SKILL.md'
    skill.parent.mkdir(parents=True)
    skill.write_text('---\nname: verify\ndescription: Drive the app.\n---\n' + 'run the app\n' * 10)
    (ready / '.formal-verify-exempt').write_text('Static docs only: no stateful invariant applies.\n')
    git(ready, 'add', '-A')
    git(ready, 'commit', '-qm', 'ready')
    checks = {row['id']: row['ok'] for row in readiness(ready)['checks']}
    assert all(checks[row] for row in GATED), 'the ready clone is green, not setup-only'
    assert ship_block('git push', unready), 'the unready clone still blocks on its own'
    for command in (f'cd {ready} && git push', f'cd {ready} && pushd . && git push',
                    f'cd {ready} && gh pr create --fill',
                    f"bash -lc 'cd {ready} && git push'",
                    f'cd {base} && git -C ready push',
                    f'cd {base} && git -C ./ready push',
                    f'cd {unready} && cd ../ready && git push',
                    f'cd {ready}'):
        assert ship_block(command, unready) is None, command
    for command in (f'cd {unready} && git push', f'cd {unready} && gh pr create --fill',
                    f"bash -lc 'cd {unready} && git push'",
                    f'cd {base} && git -C unready push'):
        found = ship_block(command, ready)
        assert found and 'lane' in found, command
    # A cd into an unexpanded variable is unknown, so the gate falls back to cwd.
    for command in ('cd $WT && git push', 'cd - && git push', 'pushd "$WT" && git push'):
        found = ship_block(command, unready)
        assert found and 'lane' in found, command
    # A fresh worktree whose own commit is the setup fix may ship from an unready
    # checkout, and a worktree commit with real work in it still waits.
    worktree = base / 'setup-wt'
    git(unready, 'worktree', 'add', '-q', '-b', 'setup', str(worktree))
    (worktree / '.ship-lane').write_text('fast\n')
    git(worktree, 'add', '-A')
    git(worktree, 'commit', '-qm', 'lane')
    for command in (f'cd {worktree} && git push', f"bash -lc 'cd {worktree} && git push'",
                    f'cd {base} && git -C setup-wt push'):
        assert ship_block(command, unready) is None, command
    (worktree / 'extra.py').write_text('work\n')
    git(worktree, 'add', '-A')
    git(worktree, 'commit', '-qm', 'real work')
    assert ship_block(f'cd {worktree} && git push', unready), 'worktree with real work waits'


def quota_self_test(temp):
    """The three quota guards, and the plan-pick worker escape hatch."""
    saved = os.environ.pop('PLAN_PICK_WORKER', None)
    def subagent(kind):
        return quota_block({'toolName': 'invoke_subagent', 'tool_input': {'TypeName': kind}},
                           {'typename': kind}, '', None, True)

    assert subagent('research') is None and subagent('image-generator') is None
    assert subagent('') is None, 'a payload with no TypeName fails open'
    for kind in ('self', 'poteto-agent', 'comment-sicko', 'pstack:thermo-nuclear-review-subagent',
                 'general-purpose'):
        assert subagent(kind) == SUBAGENT_MESSAGE, kind
    for command in ('claude -p "fix"', 'codex exec "fix"', 'pi -p fix', 'pi --print fix',
                    'cursor-agent -p x', 'opencode run fix', "bash -c 'claude -p fix'",
                    'rtk claude -p fix', 'env CI=1 timeout 60 claude --print fix'):
        assert cli_block(command) == CLI_MESSAGE, command
    for command in ('plan-pick --run', '~/.local/bin/plan-pick --run --rung hard',
                    'claude --version', 'codex --help', 'git log --grep "claude -p"',
                    "cat > brief.txt <<'EOF'\nclaude -p fix\nEOF", 'rtk git push'):
        assert cli_block(command) is None, command
    base = Path(temp)
    repo = base / 'quota'
    repo.mkdir()
    (repo / 'app.py').write_text('a\n')
    git(repo, 'init', '-q')
    git(repo, 'add', '-A')
    git(repo, 'commit', '-qm', 'base')

    def edit(path):
        return edit_block({'toolName': 'edit_file'}, {'path': path}, repo)

    assert edit('app.py') is None, 'the first file edit is allowed'
    (repo / 'app.py').write_text('b\n')
    assert edit('app.py') is None, 're-editing the same file is allowed'
    assert edit('brief.txt') is None and edit('../outside.py') is None
    assert edit('/tmp/quota-second.py') is None and edit('.audit/x.md') is None
    assert edit('second.py') == MULTI_EDIT_MESSAGE, 'a second distinct file is blocked'
    assert edit(str(base / 'loose.py')) is None, 'outside any git repo'
    os.environ['PLAN_PICK_WORKER'] = '1'
    try:
        assert quota_block({'toolName': 'invoke_subagent', 'tool_input': {'TypeName': 'self'}},
                           {'typename': 'self'}, '', None, True) is None, 'worker subagent'
        assert quota_block({}, {'command': 'claude -p fix'}, 'claude -p fix', repo, True) is None
        assert quota_block({'toolName': 'write_file'}, {'path': 'second.py'}, '', repo, True) is None
    finally:
        os.environ.pop('PLAN_PICK_WORKER', None)
        if saved is not None:
            os.environ['PLAN_PICK_WORKER'] = saved


def paid_api_self_test():
    """The real 2026-12-02 paid API calls block; subscription work and run-verifier pass."""
    for command in ('curl https://openrouter.ai/api/v1/chat/completions -H "Authorization: Bearer $K" -d @q.json',
                    'pi --provider vercel-ai-gateway --model deepseek/deepseek-v4.1-flash -p "run evals"',
                    'curl -sS -X POST https://api.anthropic.com/v1/messages -d @body.json',
                    'wget -qO- https://api.openai.com/v1/models', 'http POST https://ai-gateway.vercel.sh/v1/chat',
                    "python3 -c 'import requests; requests.post(\"https://api.openai.com/v1/responses\")'",
                    'opencode run --provider=openrouter fix', "bash -lc 'curl https://openrouter.ai/api/v1/chat'",
                    'env PLAN_PICK_WORKER=1 timeout 60 pi --provider openrouter -p evals'):
        assert paid_api_block(command) == PAID_API_MESSAGE, command
    for command in ('~/.local/bin/plan-pick --run', 'plan-pick --run --rung hard --not-vendor openai',
                    'python3 scripts/run-verifier --provider vercel-ai-gateway --model x',
                    'scripts/run-verifier --provider openrouter', 'pi --provider openrouter --help',
                    'curl https://app.hypertask.ai/api/health', 'grep -rn openrouter.ai/api scripts',
                    'echo curl https://api.anthropic.com/v1/messages', 'pi --provider anthropic -p hi',
                    'git commit -m "block curl https://openrouter.ai/api"',
                    "cat > brief.txt <<'EOF'\ncurl https://api.openai.com/v1/models\nEOF"):
        assert paid_api_block(command) is None, command


def build_infra_self_test():
    """The build-off-GitHub-CI commands a chat has tried, and the free ones that must still pass."""
    for command in ('vercel build', 'vercel deploy', 'vercel --prod', 'vercel',
                    'npx vercel --prod', 'npx vercel deploy', 'pnpm dlx vercel build',
                    'pnpm exec vercel --prod', 'bunx vercel deploy', 'yarn dlx vercel build',
                    "bash -lc 'vercel build'", 'cd web && vercel --prod',
                    './actions-runner/config.sh --url https://github.com/o/r',
                    './config.sh --url https://github.com/o/r --token x',
                    './svc.sh install', './runsvc.sh', './actions-runner/run.sh',
                    'ops/actions-runner/bin/Runner.Listener run',
                    'systemctl --user start actions-runner',
                    'systemd-run --user --no-block ./runsvc.sh',
                    "bash -c './svc.sh install'"):
        assert build_infra_block(command), command
    assert build_infra_block('vercel --prod') == VERCEL_MESSAGE
    assert build_infra_block('./svc.sh install') == RUNNER_MESSAGE
    for command in ('wrangler deploy', 'npx wrangler deploy', 'cf deploy', 'cloudflare deploy', 'vercel --help', 'vercel --version',
                    'vercel whoami', 'vercel env ls', 'vercel projects ls', 'vercel remove my-app',
                    'rm -rf actions-runner', 'systemctl --user stop actions-runner',
                    'systemctl --user disable actions-runner', './config.sh remove',
                    'echo vercel deploy', 'grep -rn vercel hooks', 'echo ./runsvc.sh',
                    'git commit -m "block vercel deploy"', 'pnpm install vercel',
                    'gh run view 42 --log | grep actions-runner',
                    "cat > brief.txt <<'EOF'\nvercel build\nEOF",
                    'pnpm --filter web build', 'cargo build --release'):
        assert build_infra_block(command) is None, command


def board_scope_block(command):
    """Reject unscoped agent-loop board loops through the shared validator."""
    for args in groups(command):
        if Path(args[0]).name != 'agent-loop' or args[1:2] != ['start']: continue
        def opt(flag):
            found = [args[i + 1] for i, a in enumerate(args[:-1]) if a == flag]
            equals = [a.split('=', 1)[1] for a in args if a.startswith(flag + '=')]
            return (found or equals or [None])[0]
        try:
            sys.path.insert(0, str(ROOT / 'scripts'))
            import loop_checks
            reason = loop_checks.board_scope_error(opt('--check') or '', session=opt('--session'))
        except (ImportError, OSError, ValueError): return None
        if reason: return reason
    return None


def main():
    if '--self-test' in sys.argv:
        assert yeoshare_markdown_block('yeoshare --report notes.md')
        assert yeoshare_markdown_block('yeoshare --report page.html') is None
        assert yeoshare_markdown_block('yeoshare --delete https://yeoux.net/reports/old.md') is None
        paid_api_self_test()
        for command in ('rtk gh run download 42', 'rtk proxy gh run download 42',
                        'rtk bypass gh run view 42 --log-failed'):
            assert groups(command)[0][0] == 'gh', command
        # VSTA-453: the free public catalog GET reads; a POST or a body stays blocked.
        assert paid_api_block('curl -fsS https://openrouter.ai/api/v1/models') is None
        assert paid_api_block('curl -X POST https://openrouter.ai/api/v1/models') == PAID_API_MESSAGE
        assert paid_api_block('curl -d "{}" https://openrouter.ai/api/v1/models') == PAID_API_MESSAGE
        build_infra_self_test()
        assert new_project_scaffold_block('npx create-next-app my-app') == STACK_COMMAND_MESSAGE
        assert new_project_scaffold_block('cargo init') is None
        assert new_project_scaffold_block(
            'gh repo create o/r --template joelhooks/rat-stack') is None
        assert detached_worker_visibility_block(
            "systemd-run --user --no-block bash -lc 'plan-pick --run'",
            {'MULTIBOT_SESSION_ID': 'session-1'}) == VISIBILITY_MESSAGE
        assert detached_worker_visibility_block(
            'systemd-run --user --no-block --setenv=MULTIBOT_SESSION_ID=$MULTIBOT_SESSION_ID '
            "bash -lc 'plan-pick --run'", {'MULTIBOT_SESSION_ID': 'session-1'}) is None
        assert secret_storage_block(
            {}, {}, 'echo "CLOUDFLARE_API_TOKEN=cfat_real1234567890abcd" > .env'
        ) == SECRET_STORAGE_MESSAGE
        assert secret_storage_block({}, {}, 'yeo-key --env "Item" -- cmd') is None
        for command in (
                'cargo test', 'timeout 60 cargo build', 'pnpm build', 'npm test',
                'pytest tests', 'python3 -m unittest', "bash -lc 'pnpm build'",
                'python3 -c "import unittest; unittest.main()"',
                'python3 -c "from unittest import TestCase"',
                'python3 -c "import pytest; pytest.main([])"',
                'python3 -c "unittest.main()"', 'python3 -c "pytest.main([])"',
                "python3 - <<'EOF'\nimport unittest\nunittest.main()\nEOF",
                'python3 - <<"PY"\nfrom unittest import TestCase\nPY',
                'python3 <<EOF\npytest.main([])\nEOF',
                'env CI=1 timeout 2 python3 -u - <<EOF\nimport pytest\nEOF',
                "bash -c 'python3 -c \"import unittest\"'",
                'pnpm -w test', 'pnpm -w build', 'pnpm -w typecheck', 'pnpm -w vitest',
                'pnpm -w test:unit', 'pnpm --workspace-root test', 'pnpm -F app test',
                'pnpm -F web build', 'npm -w app test', 'bash --norc tests/install.sh',
                'pnpm test', 'pnpm test:unit', 'npm run build', 'npx vitest', 'bun test',
                'yarn build', './gradlew test', 'go test ./...', 'cargo check',
                'systemd-run --user --scope -p CPUQuota=200% -- cargo build --release',
                'systemd-run --property=CPUQuota=200% cargo test', 'bash tests/install.sh',
                'nice 19 pytest', 'nice 19 cargo build', "bash -c 'nice 19 cargo build'",
                'env CI=1 nice 19 pytest tests', 'nice -n 10 cargo test',
                'env CI=1 timeout -s TERM 60 nice -n 10 sudo -u root cargo clippy',
                'time -f %E stdbuf -o L setsid cargo bench', 'nohup exec command cargo doc',
                'pnpm --filter app run test:unit', 'pnpm -C app exec vite build',
                'yarn --cwd app build', 'bun --dir app run typecheck', 'pnpm dlx jest',
                'pnpx playwright', 'bunx tsc', 'npx next build', 'pnpm exec electron-builder',
                'flutter test', 'dotnet build', 'make all check', 'mvn package',
                'py.test', 'vitest', 'jest', 'playwright', 'mocha', 'cypress', 'gradle',
                'mvnw', 'xcodebuild', 'ctest', 'rspec', 'phpunit', 'cargo-nextest'):
            assert heavy(command), command
        for command in (
                'echo cargo test', 'git status', 'python3 hook.py --self-test',
                'python3 -m py_compile hooks/pacer-guard.py',
                'python3 hooks/pacer-guard.py --self-test', 'git grep unittest',
                'python3 -c "import json; print(1)"', 'python3 -c "print(\'not unittest\')"',
                'python3 -c "print(\'import unittest; pytest.main()\')"',
                'python3 -c "# import unittest; pytest.main()\nprint(1)"',
                "python3 - <<'EOF'\nimport json\nprint('not unittest')\nEOF",
                "cat <<'EOF'\nimport unittest\nEOF",
                'cat a.py', 'pnpm lint', 'npm install', 'pnpm install', 'pnpm format',
                'gh api repos/o/r/pulls/123', 'python3 scripts/skill-validate.py',
                'python3 scripts/check-hook-paths --repo .', 'pnpm --filter app lint',
                'systemd-run --user --scope -p CPUQuota=200% -- git status',
                'sudo -u root cat README.md', 'time stdbuf -o L echo cargo test',
                "cat > brief.txt <<'EOF'\npytest tests\nEOF"):
            assert not heavy(command), command
        saved = os.environ.get('HOME')
        with tempfile.TemporaryDirectory(prefix='ship-gate-') as temp:
            os.environ['HOME'] = str(Path(temp) / 'home')
            os.environ.pop('HYPERTASKS_JWT_TOKEN', None)
            ship_self_test(temp)
            with tempfile.TemporaryDirectory(dir=temp, prefix='ship-cd-') as cd_temp:
                ship_cd_self_test(cd_temp)
        if saved is not None:
            os.environ['HOME'] = saved
        with tempfile.TemporaryDirectory(prefix='quota-guard-') as temp:
            quota_self_test(temp)
        print('pacer-guard self-test ok')
        return 0
    try:
        payload = json.loads(sys.stdin.read() or '{}')
        cwd = payload.get('cwd') if isinstance(payload, dict) else None
        data = payload.get('tool_input') or payload.get('arguments') or payload.get('parameters') or payload.get('toolCall', {}).get('args') or payload
        if isinstance(data, str):
            data = json.loads(data)
        data = {str(key).lower(): value for key, value in data.items()}
        cwd = cwd or data.get('cwd')
        command = data.get('command') or data.get('cmd') or data.get('argv') or data.get('commandline') or ''
        if isinstance(command, list):
            command = shlex.join(command)
        agy = '--harness' in sys.argv and 'agy' in sys.argv
        record_verification_activity(payload, data, command, cwd)
        if tool_name(payload) in ('read', 'read_file') and not secret_storage_block(payload, data, command, cwd):
            if agy:
                print(json.dumps({'decision': 'allow'}))
            return 0
        blocked = isinstance(command, str) and heavy(command)
        # build_infra_block sits outside quota_block, so PLAN_PICK_WORKER=1 workers get no exemption.
        reason = None if blocked else (yeoshare_markdown_block(command, cwd)
                                       or paid_api_block(command) or gh_api_block(command)
                                       or build_infra_block(command)
                                       or new_project_scaffold_block(command)
                                       or detached_worker_visibility_block(command)
                                       or secret_storage_block(payload, data, command, cwd)
                                       or hypertask_write_block(command, cwd)
                                       or board_scope_block(command)
                                       or repo_public_block(command)
                                       or cf_cli_block(payload, data, command, cwd)
                                       or quota_block(payload, data, command, cwd, agy))
        if not blocked and not reason and isinstance(command, str):
            reason = ship_block(command, cwd) or verification_usage_block(payload, data, command, cwd)
    except (ValueError, AttributeError, TypeError):
        blocked, reason = False, None
    if blocked or reason:
        message = reason or MESSAGE
        if '--harness' in sys.argv and 'agy' in sys.argv:
            print(json.dumps({'decision': 'deny', 'reason': message}))
            return 0
        print(message, file=sys.stderr)
        return 2
    if '--harness' in sys.argv and 'agy' in sys.argv:
        print(json.dumps({'decision': 'allow'}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
