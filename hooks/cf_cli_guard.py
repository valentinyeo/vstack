#!/usr/bin/env python3
"""Block new Wrangler projects while keeping existing Wrangler repos working (VSTA-478).

New wrangler.toml/json/jsonc files, `wrangler init`, and adding wrangler to a project
without a Wrangler config are denied. Existing repos keep deploying and editing their
config until migrated with `cf migrate`.
"""
import os
from pathlib import Path
import re, shlex, sys, tempfile
WRANGLER_CONFIGS = frozenset({'wrangler.toml', 'wrangler.json', 'wrangler.jsonc'})
NEW_CONFIG_MESSAGE = ("Cloudflare CLI guard: Wrangler is being phased out. Do not create a new wrangler.toml/wrangler.json/wrangler.jsonc; use the global 'cf' CLI and typed 'cloudflare.config.ts' instead (discover commands with 'cf cli search', or migrate existing Wrangler repos with 'cf migrate').")
INIT_MESSAGE = ("Cloudflare CLI guard: Wrangler is being phased out. Do not run 'wrangler init'; use the global 'cf' CLI ('cf init' / 'cloudflare.config.ts', or Rat Stack for web apps) instead.")
DEP_MESSAGE = ("Cloudflare CLI guard: Wrangler is being phased out. Do not add 'wrangler' to a new project; use the global 'cf' CLI instead (only existing Wrangler repos may keep Wrangler until migrated with 'cf migrate').")
HELP_FLAGS = ('--help', '-h', '--version', '-V')
QUIET = frozenset({'echo', 'printf', 'grep', 'rg', 'cat', 'git', 'ls', 'rm', 'mv', 'cp',
                   'head', 'tail', 'sed', 'awk'})
WRAPPERS = {'env': {'-u', '--unset', '-C', '--chdir'}, 'timeout': {'-s', '--signal', '-k', '--kill-after'},
            'nice': {'-n', '--adjustment'}, 'nohup': set(), 'exec': {'-a'}, 'command': set(),
            'sudo': {'-u', '-g', '-h', '-p', '-C', '-T', '-R', '-D'}, 'rtk': set()}
WRANGLER_BINS = frozenset({'wrangler', 'wrangler2', 'cf-wrangler'})
INSTALL_ACTIONS = {'npm': frozenset({'install', 'i', 'add'}), 'pnpm': frozenset({'add'}),
                   'bun': frozenset({'add'}), 'yarn': frozenset({'add'})}
EXEC_ACTIONS = {'npm': frozenset({'exec', 'x'}), 'pnpm': frozenset({'dlx', 'exec'}),
                'yarn': frozenset({'dlx'}), 'bun': frozenset({'x'})}
VALUE_FLAGS = ('--prefix', '--cwd', '--dir', '--workspace', '--filter', '-C', '-w', '-F')
WRANGLER_PKG = re.compile(r'^wrangler(?:@[^\s]+)?$', re.I)
def has_existing_wrangler_config(directory):
    """True when directory or an ancestor up to the git root has a Wrangler config."""
    try: current = Path(directory).expanduser().resolve()
    except (OSError, RuntimeError, ValueError): current = Path(directory)
    if current.is_file(): current = current.parent
    for _ in range(7):
        if any((current / name).is_file() for name in WRANGLER_CONFIGS): return True
        if (current / '.git').exists() or current.parent == current: return False
        current = current.parent
    return False
def _words(command):
    lines, delimiter = [], None
    for line in command.splitlines():
        if delimiter is not None:
            delimiter = None if line.strip() == delimiter else delimiter
            continue
        match = re.search(r"<<-?\s*['\"]?(\w+)['\"]?", line)
        delimiter = match.group(1) if match else delimiter
        lines.append(line)
    lexer = shlex.shlex('\n'.join(lines), posix=True, punctuation_chars=';&|()<>\n')
    lexer.whitespace = ' \t\r'
    lexer.whitespace_split = True
    try: return list(lexer)
    except ValueError: return []
def _parse(command):
    segments, redirects, current, words = [], [], [], _words(command)
    index = 0
    while index < len(words):
        word = words[index]
        nxt = words[index + 1] if index + 1 < len(words) else ''
        if word and all(c in ';&|()\n' for c in word):
            if current: segments.append(current); current = []
            index += 1
        elif word and all(c in '<>&|' for c in word) and ('<' in word or '>' in word):
            has = bool(nxt) and not all(c in ';&|()<>\n' for c in nxt)
            if '>' in word and not word.startswith('<'):
                if has: redirects.append(nxt); index += 2
                else: index += 1
            else: index += 2 if has else 1
        else: current.append(word); index += 1
    if current: segments.append(current)
    return segments, redirects
def _unwrap(args):
    args = list(args)
    while args:
        if re.match(r'^\w+=', args[0]): args.pop(0); continue
        wrapper = Path(args[0]).name
        if wrapper == 'corepack' and len(args) > 1: args.pop(0); continue
        if wrapper not in WRAPPERS: break
        args.pop(0)
        while args and args[0].startswith('-'):
            option = args.pop(0)
            if option == '--': break
            if option in WRAPPERS[wrapper] and args: args.pop(0)
        if wrapper == 'nice' and args and re.fullmatch(r'[+-]?\d+', args[0]): args.pop(0)
        if wrapper == 'timeout' and args: args.pop(0)
        if wrapper == 'rtk' and args and args[0] in ('proxy', 'bypass'): args.pop(0)
    return args
def _runner_args(args):
    name, rest = Path(args[0]).name.lower(), args[1:]
    if name in ('npx', 'pnpx', 'bunx'):
        i = 0
        while i < len(rest) and rest[i].startswith('-'):
            i += 2 if rest[i] in ('-p', '--package', '--prefix') and i + 1 < len(rest) else 1
        return rest[i:] if i < len(rest) else None
    if name not in EXEC_ACTIONS: return None
    i = 0
    while i < len(rest) and rest[i].startswith('-'):
        i += 2 if rest[i] in VALUE_FLAGS and i + 1 < len(rest) else 1
    if i >= len(rest) or rest[i] not in EXEC_ACTIONS[name]: return None
    tail = rest[i + 1:]; i = 0
    while i < len(tail):
        if tail[i] == '--': i += 1; break
        if not tail[i].startswith('-'): break
        i += 2 if tail[i] in VALUE_FLAGS and i + 1 < len(tail) else 1
    return tail[i:] if i < len(tail) else None
def _is_wrangler(name):
    return Path(name).name.lower().split('@', 1)[0] in WRANGLER_BINS
def _is_global(args):
    return any(a in ('-g', '--global') or (a.startswith('-') and not a.startswith('--') and 'g' in a[1:])
               for a in args)
def _installs_wrangler(name, args):
    clean = name.lower()
    if clean not in INSTALL_ACTIONS or _is_global(args[1:]): return False
    rest = args[1:]; i = 0
    while i < len(rest) and rest[i].startswith('-'):
        i += 2 if rest[i] in VALUE_FLAGS and i + 1 < len(rest) else 1
    if i >= len(rest) or rest[i].lower() not in INSTALL_ACTIONS[clean]: return False
    return any(not a.startswith('-') and WRANGLER_PKG.match(a.strip('"\'')) for a in rest[i + 1:])
def _block_segment(args, current, depth):
    if depth > 5: return None
    args = _unwrap(args)
    if not args: return None
    name, rest = Path(args[0]).name, args[1:]
    low = name.lower()
    if low in ('sh', 'bash', 'zsh'):
        for index, arg in enumerate(rest[:-1]):
            if arg.startswith('-') and not arg.startswith('--') and 'c' in arg:
                inner = rest[index + 1]
                if isinstance(inner, str):
                    found = _block_segments(_parse(inner)[0], current, depth + 1)
                    if found: return found
        return None
    if low in QUIET or any(arg in HELP_FLAGS for arg in rest): return None
    runner = _runner_args(args)
    if runner:
        found = _block_segment(runner, current, depth + 1)
        if found: return found
    if _is_wrangler(name):
        sub = next((arg.lower() for arg in rest if not arg.startswith('-')), '')
        if sub == 'init': return INIT_MESSAGE
    if _installs_wrangler(name, args) and not has_existing_wrangler_config(current): return DEP_MESSAGE
    return None
def _block_segments(segments, current, depth):
    for args in segments:
        plain = _unwrap(args)
        if plain and Path(plain[0]).name in ('cd', 'pushd'):
            words = [w for w in plain[1:] if w not in ('-L', '-P', '--')]
            if words and words[0] not in ('-', '') and '$' not in words[0] and '`' not in words[0]:
                path = Path(words[0]).expanduser()
                if not path.is_absolute(): path = current / path
                try: current = path.resolve()
                except (OSError, RuntimeError, ValueError): pass
            continue
        found = _block_segment(args, current, depth)
        if found: return found
    return None
def _writes_path(payload):
    if not isinstance(payload, dict): return True
    call = payload.get('toolCall') if isinstance(payload.get('toolCall'), dict) else {}
    name = next((v.strip().lower() for v in (payload.get('tool_name'), payload.get('toolName'), call.get('name'))
                 if isinstance(v, str) and v.strip()), '')
    return not name or any(word in name for word in ('write', 'edit', 'create', 'patch'))
def _data_paths(data):
    if not isinstance(data, dict): return []
    lowered = {str(key).lower(): value for key, value in data.items()}
    found = []
    for key in ('path', 'file_path', 'filepath', 'target_file', 'targetfile'):
        value = lowered.get(key)
        for item in (value if isinstance(value, (list, tuple)) else [value]):
            if isinstance(item, str) and item.strip(): found.append(item.strip())
    return list(dict.fromkeys(found))
def _base_dir(cwd, data):
    value = cwd if isinstance(cwd, (str, os.PathLike)) and str(cwd).strip() else None
    if value is None and isinstance(data, dict):
        value = {str(key).lower(): item for key, item in data.items()}.get('cwd')
    try: return Path(value).expanduser().resolve() if value else Path.cwd().resolve()
    except (OSError, RuntimeError, ValueError): return Path.cwd()
def _missing_config(raw, base):
    if not isinstance(raw, str): return False
    text = raw.strip().strip('"\'')
    if not text: return False
    path = Path(text).expanduser()
    if not path.is_absolute(): path = base / path
    try: path = path.resolve()
    except (OSError, RuntimeError, ValueError): return False
    return path.name.lower() in WRANGLER_CONFIGS and not path.exists()
def cf_cli_block(payload, data, command, cwd=None):
    """Return the guard message for a new Wrangler project action, else None."""
    base = _base_dir(cwd, data)
    segments, redirects = _parse(command) if isinstance(command, str) and command.strip() else ([], [])
    for args in segments:
        plain = _unwrap(args)
        if plain and Path(plain[0]).name == 'tee':
            redirects.extend(arg for arg in plain[1:] if not arg.startswith('-'))
    if _writes_path(payload):
        for raw in _data_paths(data):
            if _missing_config(raw, base): return NEW_CONFIG_MESSAGE
    for raw in redirects:
        if _missing_config(raw, base): return NEW_CONFIG_MESSAGE
    if isinstance(command, str): return _block_segments(segments, base, 0)
    return None
def self_test():
    with tempfile.TemporaryDirectory(prefix='cf-guard-') as raw:
        base = Path(raw); fresh = base / 'fresh'; fresh.mkdir()
        existing = base / 'existing'; existing.mkdir()
        (existing / 'wrangler.toml').write_text('name = "x"\n')
        (existing / 'wrangler.json').write_text('{}\n')
        (existing / 'wrangler.jsonc').write_text('{}\n')
        nested = existing / 'packages/web'; nested.mkdir(parents=True)
        for name in sorted(WRANGLER_CONFIGS):
            for payload, data in (({'tool_name': 'write_file'}, {'path': name}),
                                  ({'toolName': 'Write'}, {'file_path': str(fresh / name)})):
                assert cf_cli_block(payload, data, '', fresh) == NEW_CONFIG_MESSAGE, (payload, data)
            for command in (f'echo x > {name}', f'echo x >> {name}', f'echo x | tee {name}'):
                assert cf_cli_block({}, {}, command, fresh) == NEW_CONFIG_MESSAGE, command
        assert cf_cli_block({'tool_name': 'write_file'}, {'path': 'wrangler.toml'}, '', existing) is None
        assert cf_cli_block({'tool_name': 'edit_file'}, {'path': 'wrangler.jsonc'}, '', existing) is None
        assert cf_cli_block({}, {}, 'echo x > wrangler.json', existing) is None
        assert cf_cli_block({}, {}, "cat > wrangler.toml <<'EOF'\nhi\nEOF", fresh) == NEW_CONFIG_MESSAGE
        for command in ('wrangler init', 'wrangler2 init', 'cf-wrangler init', 'npx wrangler init',
                        'pnpm dlx wrangler init', 'npm exec wrangler init', "bash -lc 'wrangler init'",
                        'timeout 60 wrangler init', 'sudo env CI=1 wrangler init'):
            assert cf_cli_block({}, {}, command, fresh) == INIT_MESSAGE, command
        for command in ('npm install wrangler', 'npm i -D wrangler', 'pnpm add -D wrangler',
                        'bun add wrangler@4', 'yarn add wrangler@latest', 'npm install --save-dev wrangler@4'):
            assert cf_cli_block({}, {}, command, fresh) == DEP_MESSAGE, command
        for command, cwd in (('npm install wrangler', existing), ('npm install wrangler', nested),
                             ('cd existing && npm install wrangler', base),
                             ('npm install --global wrangler', fresh)):
            assert cf_cli_block({}, {}, command, cwd) is None, command
        assert cf_cli_block({}, {}, 'cd fresh && npm install wrangler', base) == DEP_MESSAGE
        for command in ('cf deploy', 'cf init', 'cf migrate', 'cf migrate --dry-run',
                        'cf cli search deploy', 'cloudflare deploy', 'wrangler deploy', 'wrangler dev',
                        'npx wrangler tail my-worker', 'npx wrangler secret put KEY --name my-worker',
                        'npm install --global cf', 'echo wrangler init', 'echo "wrangler init"',
                        'grep wrangler hooks', 'git commit -m "phase out wrangler init"',
                        "cat > brief.txt <<'EOF'\nwrangler init\nnpm install wrangler\nEOF"):
            assert cf_cli_block({}, {}, command, fresh) is None, command
    print('cf_cli_guard self-test ok')
    return 0
def main():
    if '--self-test' not in sys.argv[1:]:
        print('usage: cf_cli_guard.py --self-test', file=sys.stderr); return 2
    return self_test()
if __name__ == '__main__': raise SystemExit(main())
