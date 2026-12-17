#!/usr/bin/env python3
"""Stack guard: a new project starts on Rust or Rat Stack, in commands and in replies.

Valentin, 2026-12-09: "make also sure agents know its either rust or ratstack.sh for new projects."
A rule in markdown did not stop chats from scaffolding Next.js apps, so pacer-guard refuses the
scaffold command a chat or a worker would run, and no-bare-ids refuses the reply that pitches another
stack for a new project. Small Python scripts and small Zig Windows tools stay allowed, a sentence
that says why Rust and Rat Stack do not fit passes with it, and work on an existing repo is not a new
project.

stack_guard.py --self-test
"""
from pathlib import Path
import re
import shlex
import sys

STACK_COMMAND_MESSAGE = (
    'Stack guard: new projects must use Rust or Rat Stack (ratstack.sh / '
    'https://github.com/joelhooks/rat-stack) for strict rules and better AI coding. '
    'Small Python scripts and small Zig Windows tools are narrow exceptions; any other stack needs a '
    'clear reason why neither fits and Valentin approval.'
)
STACK_REPLY_MESSAGE = (
    'BLOCKED by no-bare-ids: default every new project to Rust or Rat Stack (ratstack.sh / '
    'https://github.com/joelhooks/rat-stack): {phrases}.\n'
    'Use Rust or Rat Stack by default for strict rules and stronger AI coding. Small Python scripts and '
    'small Zig Windows tools are fine; only propose another stack if you state why Rust and Rat Stack do '
    'not fit.'
)
HELP = {'--help', '-h', '--version', '-V'}
# Naming a tool to read, search, remove or commit is not running it.
QUIET = frozenset({'echo', 'printf', 'grep', 'egrep', 'fgrep', 'rg', 'ag', 'ack', 'cat', 'less', 'more',
                   'head', 'tail', 'man', 'which', 'whereis', 'type', 'hash', 'ls', 'find', 'locate',
                   'rm', 'rmdir', 'mv', 'cp', 'git', 'diff', 'sed', 'awk', 'python3', 'python'})
WRAPPERS = {
    'env': {'-u', '--unset', '-C', '--chdir'},
    'timeout': {'-s', '--signal', '-k', '--kill-after'},
    'nice': {'-n', '--adjustment'}, 'nohup': set(), 'exec': {'-a'}, 'command': set(),
    'sudo': {'-u', '-g', '-h', '-p', '-C', '-T', '-R', '-D'}, 'setsid': set(),
    'time': {'-f', '--format', '-o', '--output'},
}
RUNNERS = frozenset({'npx', 'pnpx', 'bunx', 'pnpm', 'npm', 'yarn', 'bun', 'corepack'})
CREATE_WORDS = frozenset({'create', 'init'})
EXEC_WORDS = frozenset({'dlx', 'exec', 'x'})
# Known third-party project scaffold packages: any invocation scaffolds an off-stack app.
FIXED_SCAFFOLDS = frozenset({
    'create-next-app', 'next-app', 'create-react-app', 'react-app', 'create-vite',
    'create-t3-app', 't3-app', 'create-astro', 'create-svelte', 'create-nuxt', 'create-remix',
    'create-expo-app', 'expo-app', 'create-vue', 'create-solid', 'create-qwik', 'create-hono',
    'create-cloudflare', 'create-turborepo', 'create-turbo', 'create-angular', 'create-gatsby',
    'express-generator',
})
# A framework whose own binary scaffolds only when invoked via create/init or a create subcommand.
FRAMEWORKS = frozenset({'vite', 'astro', 'svelte', 'nuxt', 'remix', 'vue', 'solid', 'qwik', 'hono',
                        'cloudflare', 'turbo', 'expo'})
# Command + subcommand prefixes for other-language or CLI project generators.
SEQUENCES = (
    ('rails', 'new'), ('django-admin', 'startproject'), ('laravel', 'new'),
    ('mix', 'phx.new'), ('flutter', 'create'), ('dotnet', 'new'), ('go', 'mod', 'init'),
    ('sv', 'create'), ('nuxi', 'init'), ('nest', 'new'), ('@nestjs/cli', 'new'),
    ('turbo', 'create'), ('turbo', 'new'), ('turbo', 'init'),
)
CREATE_NEW = ('create', 'new', 'init')
RAT_TEMPLATE = re.compile(r'--template[= ]\S*rat[- ]?stack', re.I)
# A sentence that proposes a new project, not a fix to one that exists.
NEW_PROJECT = re.compile(
    r'\bnew (?:project|app|web app|webapp|website|site|service|repo|repository|tool|cli|backend|api|'
    r'frontend|dashboard|package)\b'
    r'|\b(?:scaffold|bootstrap|start|create|build|spin up|init(?:ialize)?)\s+(?:a |the |this )?new\b'
    r'|\bfor (?:a |the |this )?new (?:project|app|web app|site|service|repo|tool|backend|cli|api)\b',
    re.I)
OFF_STACK = re.compile(
    r'\bnext\.?js\b|\bnextjs\b|\bvite\b|\bastro\b|\bsvelte(?:kit)?\b|\bnuxt\b|\bremix\b|\bexpress\b|'
    r'\bnestjs?\b|\bdjango\b|\bfastapi\b|\bflask\b|\brails\b|\bruby on rails\b|\blaravel\b|'
    r'\bphoenix\b|\bflutter\b|\belectron\b|\bexpo\b|\breact native\b|\bgolang\b|\bdotnet\b|'
    r'(?<!\w)c#(?!\w)|\bspring boot\b|\bphp\b|\bruby\b|\bin go\b|\bwith go\b|\busing go\b|'
    r'\bgo (?:service|backend|cli|project|app)\b|(?<![A-Za-z0-9-])\.net\b', re.I)
DEFAULT_STACK = re.compile(r'rat[- ]?stack|ratstack|\brust\b', re.I)
REFUSAL = re.compile(
    r"\b(?:never|not|no|banned|forbidden|blocked|avoid|instead of|moved off|switched off|migrated off|"
    r"migrate off|rewrite|rewriting|replaced|dropped|ban|banning)\b|n't\b", re.I)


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
            if wrapper in ('timeout', 'nice', 'sudo') and args and re.match(r'^[+-]?[\d.]+[smhd]?$', args[0]):
                args.pop(0)
        if args:
            found.append(args)
    return found


def base_name(name):
    """A package name without its @version, keeping a scope like @nestjs/cli."""
    match = re.match(r'^(@[^/@]+/[^@]+|[^@]+)', name)
    return (match[1] if match else name).lower()


def package(args):
    """The package a runner would run, whether a create/init word named it, and the words after it."""
    created = False
    for index, arg in enumerate(args):
        if arg.startswith('-'):
            continue
        low = arg.lower()
        if low in CREATE_WORDS:
            created = True
            continue
        if low in EXEC_WORDS:
            continue
        return arg, created, args[index + 1:]
    return '', created, []


def off_stack_scaffold(name, rest, created=False, args=()):
    """Whether this one command scaffolds a new project off Rust or Rat Stack."""
    base = base_name(name)
    if RAT_TEMPLATE.search(' '.join(args or rest)) and base in FRAMEWORKS | {'create-cloudflare'}:
        return False
    if base in FIXED_SCAFFOLDS:
        return True
    if base in FRAMEWORKS:
        return created or (bool(rest) and rest[0].lower() in CREATE_NEW)
    words = [base] + [arg.lower() for arg in rest if not arg.startswith('-')]
    return any(tuple(words[:len(seq)]) == seq for seq in SEQUENCES)


def new_project_scaffold_block(command, depth=0):
    """A command that scaffolds a new project off Rust or Rat Stack, owner chats and workers alike."""
    if depth > 4 or not isinstance(command, str):
        return None
    for args in groups(command):
        name, rest = Path(args[0]).name, args[1:]
        if name in ('sh', 'bash', 'zsh'):
            for i, arg in enumerate(rest[:-1]):
                if arg.startswith('-') and not arg.startswith('--') and 'c' in arg:
                    found = new_project_scaffold_block(rest[i + 1], depth + 1)
                    if found:
                        return found
            continue
        if name.lower() in QUIET or any(arg in HELP for arg in rest):
            continue
        if name in ('corepack',) and rest:
            args = rest
            name, rest = Path(args[0]).name, args[1:]
        if name in RUNNERS:
            found, created, tail = package(rest)
            if found and off_stack_scaffold(found, tail, created, rest):
                return STACK_COMMAND_MESSAGE
            continue
        if off_stack_scaffold(name, rest, False, rest):
            return STACK_COMMAND_MESSAGE
    return None


def off_stack_new_project_pitches(visible_text):
    """Sentences that propose a new project off Rust or Rat Stack, in the order they appear."""
    found = []
    for sentence in re.split(r'(?<=[.!?])\s+|\n+', visible_text or ''):
        sentence = ' '.join(sentence.split())
        if not sentence or sentence in found:
            continue
        if REFUSAL.search(sentence) or DEFAULT_STACK.search(sentence):
            continue
        if NEW_PROJECT.search(sentence) and OFF_STACK.search(sentence):
            found.append(sentence)
    return found


def self_test():
    bad = []
    for command in ('npx create-next-app my-app', 'npx create-next-app@latest my-app',
                    'create-next-app my-app', 'npm create vite@latest my-app', 'pnpm create astro',
                    'bun create svelte app', 'npx create-t3-app', 'yarn dlx create-remix app',
                    'pnpm dlx create-vue', 'npx sv create app', 'npx nuxi init app', 'nest new api',
                    'npx @nestjs/cli new api', 'rails new blog', 'django-admin startproject site',
                    'laravel new shop', 'mix phx.new chat', 'flutter create app', 'dotnet new webapi',
                    'go mod init example.com/foo', "bash -lc 'npx create-next-app foo'",
                    'cd web && npx create-react-app app', 'timeout 60 npx create-astro app',
                    'corepack pnpm create vite app'):
        if new_project_scaffold_block(command) != STACK_COMMAND_MESSAGE:
            bad.append(f'an off-stack scaffold passed: {command!r}')
    for command in ('cargo init', 'cargo new foo', 'zig init', 'uv init', 'python3 script.py',
                    'cf deploy', 'cf migrate --dry-run',
                    'gh repo clone joelhooks/rat-stack /tmp/app',
                    'gh repo create valentinyeo/app --template joelhooks/rat-stack',
                    'npx create-cloudflare app --template rat-stack',
                    'pnpm install', 'pnpm add next', 'npm install', 'npx tsc', 'wrangler deploy',
                    'echo npx create-next-app', 'git commit -m "block create-next-app"',
                    'npx create-next-app --help', 'npx vite build', 'cargo build --release',
                    'go mod tidy', 'go mod download', 'pnpm exec astro check',
                    'pnpm exec turbo run lint', './scripts/create-release.sh',
                    "cat > brief.txt <<'EOF'\nnpx create-next-app foo\nEOF"):
        if new_project_scaffold_block(command):
            bad.append(f'an allowed command was blocked: {command!r}')
    for text in ("Let's scaffold a new Next.js app.", 'We should start a new project in Go.',
                 "Let's build a new FastAPI service.", "For the new web app, let's use Astro.",
                 "Let's create a new Electron app."):
        if len(off_stack_new_project_pitches(text)) != 1:
            bad.append(f'a pitch passed: {text!r}')
    for text in ("Let's start the new web app on ratstack.sh.", 'Building the new CLI in Rust.',
                 'I wrote a small Python script for the cron job.',
                 'Building a small Windows tool in Zig.',
                 'Fixed the Next.js sidebar in Hypertask.', 'Updated Vite config.',
                 'The FastAPI endpoint returns 200.',
                 'Publish reports for a new repo to yeoux.net.',
                 'Never start a new app in Next.js; use Rat Stack.',
                 'Rust and Rat Stack do not fit this iOS share extension, so Swift is the right pick.'):
        if off_stack_new_project_pitches(text):
            bad.append(f'an allowed sentence was blocked: {text!r}')
    print('stack_guard self-test ok' if not bad else f'stack_guard self-test FAILED {bad}')
    return 1 if bad else 0


def main():
    if '--self-test' in sys.argv:
        return self_test()
    return 0


if __name__ == '__main__':
    sys.exit(main())
