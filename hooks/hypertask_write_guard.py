#!/usr/bin/env python3
"""Block unauthenticated or unformatted Hypertask writes (VSTA-463).

Inside a Multi Bot chat every Hypertask write must use the agent login
(HYPERTASKS_JWT_TOKEN or --token); otherwise the CLI silently falls back to
Valentin's human login in ~/.hypertask/config.json. Task and comment writes must
also carry --markdown with structure or real HTML blocks, and long descriptions
need headings or bullets.

hypertask_write_guard.py --self-test
"""
import importlib.util
import os
from pathlib import Path
import re
import sys

HOOKS = Path(__file__).resolve().parent
if str(HOOKS) not in sys.path:
    sys.path.insert(0, str(HOOKS))

IDENTITY_BOGUS = (
    'Hypertask identity guard: hypertask ignores HYPERTASK_API_TOKEN/HYPERTASK_TOKEN and '
    "silently falls back to Valentin's human login (~/.hypertask/config.json). Export "
    'HYPERTASKS_JWT_TOKEN="$(cat ~/.config/hypertask-agents/credentials/sessions/'
    '<slug>-agent-token)" (with the S) before every hypertask write.'
)
IDENTITY_MISSING = (
    "Hypertask identity guard: never write to Hypertask using Valentin's saved human login. "
    'Export HYPERTASKS_JWT_TOKEN="$(cat ~/.config/hypertask-agents/credentials/sessions/'
    '<slug>-agent-token)" (or pass --token) before running hypertask writes.'
)
FORMAT_MESSAGE = (
    'Hypertask formatting guard: never pass raw bare text to hypertask task/comment writes '
    '(it jams lists into broken paragraphs and strips <angle> text). Pass --markdown with '
    'structured Markdown (## Problem, - bullets, via --description-file / single-quoted '
    'heredoc to avoid bash backtick expansion) or polish with Hypertask\'s built-in AI Task '
    'Writer: hypertask ai write "<prompt>" --project <id> --task <key> '
    '--mode task-writer --apply.'
)
HELP_FLAGS = ('--help', '-h', '--version', '-V')
TASK_WRITES = frozenset({'create', 'update', 'move', 'assign', 'unassign', 'waiting-on',
                         'blocker-comment', 'move-to-inbox', 'move-board', 'link', 'unlink'})
COMMENT_WRITES = frozenset({'add', 'update', 'delete'})
VIEW_WRITES = frozenset({'create', 'update', 'delete'})
DRAFT_WRITES = frozenset({'create', 'update', 'publish', 'delete'})
INLINE_FLAGS = ('--description', '--text', '--body')
FILE_FLAGS = ('--description-file', '--file')
HTML_BLOCK = re.compile(r'<(?:p|h[1-6]|ul|ol|li|blockquote)\b', re.I)
HEADING = re.compile(r'(?m)^#{1,4}\s|<h[1-6]\b', re.I)
LIST_ITEM = re.compile(r'(?m)^\s*(?:[-*+]|\d+[.)])\s|<li\b', re.I)
JWT_ASSIGN = re.compile(r'\bHYPERTASKS_JWT_TOKEN\s*=')
BOGUS_ASSIGN = re.compile(r'\b(?:HYPERTASK_API_TOKEN|HYPERTASK_TOKEN)\s*=')
_PACER_GROUPS = None


def _groups(command):
    global _PACER_GROUPS
    if _PACER_GROUPS is None:
        spec = importlib.util.spec_from_file_location('_pacer_groups', HOOKS / 'pacer-guard.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _PACER_GROUPS = module.groups
    try:
        return _PACER_GROUPS(command)
    except (ValueError, TypeError):
        return []


def _commands(command, depth=0):
    for args in _groups(command):
        if not args:
            continue
        yield args
        if depth < 3 and Path(args[0]).name in ('sh', 'bash', 'zsh'):
            rest = args[1:]
            for index, arg in enumerate(rest[:-1]):
                if arg.startswith('-') and not arg.startswith('--') and 'c' in arg:
                    yield from _commands(rest[index + 1], depth + 1)


def _kind(args):
    if not args or Path(args[0]).name != 'hypertask':
        return None
    rest = args[1:]
    if not rest or any(arg in HELP_FLAGS for arg in rest):
        return None
    top = rest[0]
    action = rest[1] if len(rest) > 1 else ''
    if top == 'feedback':
        return None
    if top == 'activity' and action == 'add':
        return 'activity'
    if top == 'task' and action in TASK_WRITES:
        return 'task-write'
    if top == 'comment' and action in COMMENT_WRITES:
        return 'comment-write'
    if top == 'ai' and action == 'write' and '--apply' in rest:
        return 'ai-write'
    if top == 'view' and action in VIEW_WRITES:
        return 'view-write'
    if top == 'draft' and action in DRAFT_WRITES:
        return 'draft-write'
    if top == 'agent' and action == 'take':
        return 'agent-write'
    return None


def _values(args, flags):
    found = []
    index = 1
    while index < len(args):
        arg = args[index]
        for flag in flags:
            if arg == flag:
                if index + 1 < len(args):
                    found.append(args[index + 1])
                    index += 1
                break
            if arg.startswith(flag + '='):
                found.append(arg.split('=', 1)[1])
                break
        index += 1
    return found


def _heredoc_body(command, value, cwd):
    pattern = re.compile(
        r"(?ms)^([^\n]*<<-?\s*['\"]?(\w+)['\"]?[^\n]*)\n(.*?)^\t*\2[ \t]*$")
    target = Path(value)
    resolved = target if target.is_absolute() else Path(cwd or os.getcwd()) / target
    for match in pattern.finditer(command):
        header, body = match.group(1), match.group(3)
        redirect = re.search(r'>>?\s*([^\s;&|]+)', header)
        if not redirect:
            continue
        name = redirect.group(1).strip('"\'')
        candidate = Path(name)
        if not candidate.is_absolute():
            candidate = Path(cwd or os.getcwd()) / candidate
        try:
            same = candidate.resolve() == resolved.resolve()
        except OSError:
            same = str(candidate) == str(resolved)
        if same:
            return body
    return None


def _format_block(command, args, kind, cwd):
    top, action = args[1], args[2] if len(args) > 2 else ''
    if (kind == 'task-write' and action not in ('create', 'update')) and kind != 'comment-write':
        return None
    if kind == 'comment-write' and action not in ('add', 'update'):
        return None
    markdown = any(arg == '--markdown' or arg.startswith('--markdown=') for arg in args)
    texts = list(_values(args, INLINE_FLAGS))
    for value in _values(args, FILE_FLAGS):
        path = Path(value)
        resolved = path if path.is_absolute() else Path(cwd or os.getcwd()) / path
        if resolved.is_file():
            try:
                texts.append(resolved.read_text(encoding='utf-8', errors='replace'))
            except OSError:
                body = _heredoc_body(command, value, cwd)
                if body is not None:
                    texts.append(body)
                elif not markdown:
                    texts.append('')
        else:
            body = _heredoc_body(command, value, cwd)
            if body is not None:
                texts.append(body)
            elif not markdown:
                texts.append('')
    for text in texts:
        if not markdown and not HTML_BLOCK.search(text):
            return FORMAT_MESSAGE
        if kind == 'task-write' and len(text) > 200:
            if not (HEADING.search(text) or LIST_ITEM.search(text)):
                return FORMAT_MESSAGE
    return None


def hypertask_write_block(command, cwd=None, env=None):
    """Return a block reason for a Hypertask write command, or None to allow it."""
    if not isinstance(command, str) or not command.strip():
        return None
    environment = os.environ if env is None else env
    commands = list(_commands(command))
    for args in commands:
        kind = _kind(args)
        if kind is None:
            continue
        has_token_flag = any(arg == '--token' or arg.startswith('--token=') for arg in args)
        if environment.get('MULTIBOT_SESSION_ID'):
            has_jwt = bool(JWT_ASSIGN.search(command)) or bool(
                environment.get('HYPERTASKS_JWT_TOKEN'))
            if not has_jwt and not has_token_flag:
                if BOGUS_ASSIGN.search(command):
                    return IDENTITY_BOGUS
                return IDENTITY_MISSING
        if kind in ('task-write', 'comment-write'):
            reason = _format_block(command, args, kind, cwd)
            if reason:
                return reason
    return None


def _self_test():
    session = {'MULTIBOT_SESSION_ID': 'session-1'}
    assert hypertask_write_block(
        'HYPERTASK_API_TOKEN=x hypertask task create --project 13556 --title x '
        '--description "wall"', env=session) == IDENTITY_BOGUS
    assert hypertask_write_block(
        'hypertask comment add VSTA-460 --body Done', env=session) == IDENTITY_MISSING
    assert hypertask_write_block(
        'HYPERTASKS_JWT_TOKEN=tok hypertask task create --project 13556 --title x '
        '--description "Problem: raw\\n1. step"', env=session) == FORMAT_MESSAGE
    assert hypertask_write_block(
        'HYPERTASKS_JWT_TOKEN=tok hypertask task create --project 13556 --title x '
        '--markdown --description "' + 'word ' * 50 + '"', env=session) == FORMAT_MESSAGE
    assert hypertask_write_block(
        'HYPERTASKS_JWT_TOKEN=tok hypertask task create --project 13556 --title x '
        '--markdown --description "## Problem\\n\\n- Short bullet."', env=session) is None
    assert hypertask_write_block(
        'HYPERTASKS_JWT_TOKEN=tok hypertask task create --project 13556 --title x '
        '--description-file /tmp/d.md --markdown', env=session) is None
    assert hypertask_write_block(
        'HYPERTASKS_JWT_TOKEN=tok hypertask ai write "Polish" --project 13556 '
        '--task VSTA-460 --mode task-writer --apply', env=session) is None
    assert hypertask_write_block(
        'HYPERTASKS_JWT_TOKEN=tok hypertask comment add VSTA-460 --kind done '
        '--markdown --body "**Done.**\\n\\n- Proof link."', env=session) is None
    assert hypertask_write_block(
        'hypertask task list --project 13556', env=session) is None
    assert hypertask_write_block('hypertask status', env=session) is None
    print('hypertask_write_guard self-test ok')
    return 0


if __name__ == '__main__':
    if '--self-test' in sys.argv:
        sys.exit(_self_test())
    sys.exit(_self_test())
