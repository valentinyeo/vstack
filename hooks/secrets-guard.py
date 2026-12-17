#!/usr/bin/env python3
"""Accidental credential deletion guard; not a sandbox or an audit of opaque scripts."""
import fnmatch
import json
import os
from pathlib import Path
import re
import shlex
import stat
import sys
import time

HOME = Path.home().resolve()
DIRECTORIES = [HOME / p for p in ('.config/hypertask-secrets', '.config/gh', '.local/share/com.vercel.cli', '.wrangler', '.config/cloudflare')]
OVERRIDE = HOME / '.claude/secrets-guard.override.json'
ANCESTOR = 'ancestor'
# A folder that only contains credential folders (home, ~/.config) is at risk from recursive deletes and moves, not from reads or filters.
ANCESTOR_DESTRUCTIVE = re.compile(r'\b(?:rm|rmdir|mv|shred|rsync|chmod|chown|unlink|truncate|dd|rmtree|remove|removedirs)\b|\bfind\b.*-(?:delete|exec)|\bgit\s+clean\b')
HEREDOC_OPENER = re.compile(r'<<(-?)\s*[\'"]?([A-Za-z_]\w*)[\'"]?')
DENIAL ='Credential guard: protected credential mutation blocked. See ~/.claude/SECRETS-POLICY.md for the temporary explicit override.'


def override_allowed():
    try:
        info = OVERRIDE.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
            return False
        value = json.loads(OVERRIDE.read_text())
        expiry = value.get('expires_at', 0)
        return isinstance(expiry, (int, float)) and time.time() < expiry <= time.time() + 900 and bool(value.get('reason', '').strip())
    except (OSError, ValueError, TypeError, AttributeError):
        return False


def _glob_match_parts(target_parts, pattern_parts):
    """Match a path pattern one segment at a time, so `*` never crosses `/`."""
    if len(target_parts) != len(pattern_parts):
        return False
    return all(fnmatch.fnmatchcase(str(part), str(pattern))
               for part, pattern in zip(target_parts, pattern_parts))


def protected(value, cwd, variables):
    value = value.strip('"\'`(),;<>')
    value = re.sub(r'\$\{(\w+)\}|\$(\w+)', lambda m: variables.get(m[1] or m[2], m[0]), value)
    if value.startswith('~/') or value == '~':
        value = str(HOME) + value[1:]
    if not value or value.startswith('-') or re.match(r'^\w+=', value):
        return False
    if '\n' in value or '\x00' in value:
        return False
    candidate = Path(os.path.abspath(os.path.join(str(cwd), value))).resolve()
    if candidate.parent == candidate:
        return False
    has_glob = any(c in value for c in '*?[')
    ancestor = False
    for folder in DIRECTORIES:
        resolved = folder.resolve()
        if candidate == resolved or resolved in candidate.parents:
            return True
        ancestor |= candidate in resolved.parents
        if has_glob:
            if (_glob_match_parts(resolved.parts, candidate.parts)
                    or _glob_match_parts((resolved / 'credential').parts, candidate.parts)):
                return True
            if (len(candidate.parts) < len(resolved.parts)
                    and _glob_match_parts(resolved.parts[:len(candidate.parts)], candidate.parts)):
                ancestor = True
    config = (HOME / '.config').resolve()
    if config in candidate.parents:
        relative = candidate.relative_to(config).parts
        if len(relative) >= 2 and relative[1] == 'credentials.env':
            return True
        if len(relative) == 1 and (candidate / 'credentials.env').exists():
            return True
    if has_glob and _glob_match_parts((config / 'service/credentials.env').parts, candidate.parts):
        return True
    return ANCESTOR if ancestor else False


def _heredoc_body_lines(lines):
    """Flag the line indexes that belong to heredoc bodies, not shell syntax."""
    flags = [False] * len(lines)
    index = 0
    while index < len(lines):
        openers = list(HEREDOC_OPENER.finditer(lines[index]))
        index += 1
        for opener in openers:
            strip_tabs = bool(opener.group(1))
            delimiter = opener.group(2)
            while index < len(lines):
                current = lines[index]
                check = current.lstrip('\t') if strip_tabs else current
                if check.rstrip('\r\n') == delimiter:
                    index += 1
                    break
                flags[index] = True
                index += 1
    return flags


def strip_heredoc_block_comments(command):
    """Drop paired C-style comments only inside heredoc bodies."""
    lines = command.splitlines(keepends=True)
    body_lines = _heredoc_body_lines(lines)
    result = []
    index = 0
    while index < len(lines):
        if not body_lines[index]:
            result.append(lines[index])
            index += 1
            continue
        start = index
        while index < len(lines) and body_lines[index]:
            index += 1
        body = ''.join(lines[start:index])
        result.append(re.sub(r'/\*.*?\*/', ' ', body, flags=re.S))
    return ''.join(result)


def strip_quoted_block_comments(command):
    """Drop paired C-style comments inside quoted string literals only."""
    lines = command.splitlines(keepends=True)
    body_lines = _heredoc_body_lines(lines)
    result = []
    quote = None
    for index, line in enumerate(lines):
        if body_lines[index]:
            result.append(line)
            continue
        out = []
        cursor = 0
        while cursor < len(line):
            char = line[cursor]
            if quote is None:
                if char in ('"', "'", '`'):
                    quote = char
                out.append(char)
                cursor += 1
                continue
            if char == '\\' and quote == '"' and cursor + 1 < len(line):
                out.append(line[cursor:cursor + 2])
                cursor += 2
                continue
            if char == quote:
                quote = None
                out.append(char)
                cursor += 1
                continue
            if line.startswith('/*', cursor):
                end = line.find('*/', cursor + 2)
                if end != -1:
                    out.append(' ')
                    cursor = end + 2
                    continue
            out.append(char)
            cursor += 1
        result.append(''.join(out))
    return ''.join(result)


def shell_mutation(command, cwd):
    command = strip_heredoc_block_comments(command)
    command = strip_quoted_block_comments(command)
    # Keep shell separators to distinguish read commands from redirection/pipelines.
    lexer = shlex.shlex(command, posix=True, punctuation_chars=';&|<>()')
    lexer.whitespace_split = True
    lexer.commenters = '#'
    try:
        tokens = list(lexer)
    except ValueError:
        # Unbalanced quotes (an apostrophe in a heredoc) defeat the tokenizer; judge the raw text instead.
        raw = command.replace('$HOME', str(HOME)).replace('${HOME}', str(HOME))
        raw = re.sub(r'(?<![\w/])~(?=/|\s|$)', str(HOME), raw)
        if any(str(d) in raw or str(d.resolve()) in raw for d in DIRECTORIES) or re.search(r'\.config/[^/\s]+/credentials\.env', raw):
            return True
        mentions_ancestor = re.search(re.escape(str(HOME)) + r'(?:/\.config|/\.local/share|/\.local)?/?(?=[\s\'"*;)|&]|$)', raw)
        return bool(mentions_ancestor and ANCESTOR_DESTRUCTIVE.search(command))
    variables = dict(os.environ, HOME=str(HOME), PWD=str(cwd))
    for token in tokens:
        match = re.fullmatch(r'(\w+)=(.*)', token, re.S)
        if match and match[1] not in ('HOME', 'PWD'):
            # Command-local HOME prefixes do not change the parent shell's HOME.
            variables[match[1]] = re.sub(r'\$\{HOME\}|\$HOME|^~(?=/)', str(HOME), match[2])
    paths = []
    for token in tokens:
        paths.append(token)
        # Paths embedded in Python, node, eval, find predicates or quoted scripts.
        paths.extend(re.findall(r'(?:~|\$HOME|\$\{HOME\}|/)[\w./*?\[\]${}-]+', token))
    hits = [protected(p, cwd, variables) for p in paths]
    # `cd .config/gh; rm hosts.yml` must resolve the second command in its new cwd.
    for index, token in enumerate(tokens[:-1]):
        if token == 'cd':
            new = os.path.expandvars(tokens[index + 1].replace('~', str(HOME), 1))
            new_cwd = Path(os.path.abspath(os.path.join(str(cwd), new))).resolve()
            hits += [protected(p, new_cwd, variables) for p in paths]
    if not any(hits):
        return False
    if all(h in (False, ANCESTOR) for h in hits):
        return bool(ANCESTOR_DESTRUCTIVE.search(command))
    for index, token in enumerate(tokens):
        # A redirect writes its target; `2>/dev/null` and `2>&1` write nothing on disk.
        target = tokens[index + 1] if index + 1 < len(tokens) else ''
        if '>' in token and not (target == '/dev/null' or target.startswith('&') or (token.endswith('&') and target.isdigit())):
            return True
    reads = {'cat', 'ls', 'stat', 'test', '[', 'head', 'tail', 'wc', 'du', 'file', 'readlink', 'realpath', 'pwd', 'echo', 'printf', 'rg', 'grep', 'fd', 'git'}
    for index, token in enumerate(tokens):
        if index and tokens[index - 1] not in (';', '&&', '||', '|', '(', '&'):
            continue
        if re.match(r'^\w+=', token):
            continue
        binary = Path(token).name
        if binary not in reads:
            return True
        # git and search tools have write modes; permit only known read operations.
        if binary == 'git' and any(t in tokens for t in ('clean', 'reset', 'checkout', 'restore', 'mv', 'rm')):
            return True
        if binary in ('rg', 'grep', 'fd') and any(t.startswith(('--pre', '--exec', '-exec')) or t in ('-x', '-X') for t in tokens):
            return True
    # Detect mutators after environment assignments and in nested shell snippets.
    return bool(re.search(r'\b(?:rm|mv|shred|truncate|tee|dd|cp|install|touch|unlink|rmdir|rsync|sed|perl|python3?|node|bash|sh|eval|find)\b', command))


def blocked(payload):
    if override_allowed():
        return False
    name = payload.get('tool_name', '')
    data = payload.get('tool_input', {})
    cwd = Path(payload.get('cwd') or os.getcwd()).resolve()
    if name in ('Write', 'Edit', 'MultiEdit', 'NotebookEdit', 'write', 'edit', 'functions.write', 'functions.edit'):
        filename = data.get('file_path') or data.get('path') or data.get('notebook_path')
        return bool(filename and protected(filename, cwd, dict(os.environ, HOME=str(HOME))))
    if name in ('Bash', 'bash', 'functions.bash'):
        return shell_mutation(data.get('command', ''), cwd)
    return False


def self_test():
    cwd = HOME / 'projects'
    allow = [
        "jq -r '.a // 1' /tmp/x.json",
        "jq -r '.tasks[] | [(.labels // [])] ' /tmp/board.json",
        'jq -r .a /tmp/x.json',
        f'head -c 400 {HOME}/.local/state/run.log',
        "cd ~ && grep -rniE 'software.?factory' --include=*.md ~/.claude/reference ~/.claude/skills ~/.local/share/house-rules ~/projects/wazig/board.yml 2>/dev/null | cut -c1-240 | head -15; ls ~/.claude/projects 2>/dev/null | head",
        'cd ~ && ls | sort | uniq',
        'python3 /tmp/x.py ~/projects/wazig',
        'cd ~/.claude/hooks && cp a.py ~/.local/state/a.bak && python3 - <<\'EOF\'\nprint("I\'d say yes")\nEOF',
        'ls ~/.config/hypertask-secrets/services 2>/dev/null | wc -l; ls ~/.config/gh 2>&1 | head -3',
        'ls ~/.config/cloudflare 2>/dev/null | head',
        "python3 - <<'PY'\nfrom pathlib import Path\np = Path('assets/cb-storefront.css')\np.write_text('/* header */\n/* remove old border */\nbody { border: 0; }')\nPY",
        "python3 - <<'PY'\nfrom pathlib import Path\np = Path('src/header-search.ts')\np.write_text('/** JSDoc */\nconst re = /search\\/*/g;\nel.classList.remove(\"is-open\");')\nPY",
        "cat <<'EOF' > assets/cb-storefront.css\n/* header */\nbody { margin: 0; }\nEOF",
    ]
    deny = [
        f'echo token > {HOME}/.config/gh/hosts.yml',
        f'rm {HOME}/.config/gh/hosts.yml',
        f'rm -rf {HOME}/.config/hypertask-secrets',
        f'rm -rf {HOME}/.config/cloudflare',
        f'cd {HOME}/.config/gh && echo x > hosts.yml',
        'rm -rf ~',
        'rm -rf ~/*',
        'rm -rf /*',
        'rm -rf ~/.config/*',
        'mv ~/.config /tmp/old-config',
        "find ~ -name '*.yml' -delete",
        f'rsync -a --delete /tmp/empty/ {HOME}/',
        f"python3 -c \"import shutil; shutil.rmtree('{HOME}/.config')\"",
        'sed -i s/a/b/ ~/.config/gh/hosts.yml',
        'echo x > ~/.config/gh/hosts.yml 2>/dev/null',
        f'echo x >> {HOME}/.config/gh/hosts.yml',
        'echo "it\'s" > ~/.config/gh/hosts.yml',
        "rm -rf ~ # it's gone",
        "cut -c1-5 ~/.config/gh/hosts.yml | python3 -c 'import sys'",
        f"python3 - <<'PY'\nfrom pathlib import Path\nPath('{HOME}/.config/gh/hosts.yml').write_text('x')\nPY",
        f"python3 - <<'PY'\nimport shutil\nshutil.rmtree('{HOME}/.config')\nPY",
    ]
    failures = [command for command in allow if shell_mutation(command, cwd)]
    failures += [command for command in deny if not shell_mutation(command, cwd)]
    if failures:
        print(f'secrets-guard self-test FAILED {failures[0]!r}', file=sys.stderr)
        return 1
    print('secrets-guard self-test ok')
    return 0


def main():
    if len(sys.argv) > 1 and sys.argv[1] == '--self-test':
        return self_test()
    try:
        payload = json.load(sys.stdin)
        deny = blocked(payload)
    except Exception:
        print('Credential guard: invalid hook input; refusing unclassified mutation.', file=sys.stderr)
        return 2
    if deny:
        print(DENIAL, file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
