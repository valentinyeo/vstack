#!/usr/bin/env python3
"""Tokens and API keys belong in 1Password CLI, never in a plaintext file.

Valentin, 2026-12-03 (VSTA-419): "agents must save tokens in 1password cli right?" Prose in the
skill did not stop a chat from writing `CLOUDFLARE_API_TOKEN=...` into `.env`, so this guard blocks
that write. Only `yeo-key`, `yeo-key-set` and `ci-key-set` may access 1Password secrets.
`.env.example` placeholders, `op://` references, test fixtures and Hypertask credentials stay untouched.

secret_storage_guard.py --self-test
"""
from pathlib import Path
import json
import os
import re
import shlex
import sys
import tempfile

SECRET_STORAGE_MESSAGE = (
    'Secret storage guard: save tokens and API keys in 1Password vault "Yeo UX Agents" '
    'with `yeo-key-set "<Item>" <field>` (stdin or --from-env), read/inject with `yeo-key`, '
    'and push to GitHub Actions with `ci-key-set`. Never save raw secrets to plaintext files.'
)
TOKEN_READ_MESSAGE = (
    'Secret storage guard: never read op-service-account.env or print OP_SERVICE_ACCOUNT_TOKEN. '
    'Use yeo-key (read/inject) or yeo-key-set (save/rotate).'
)
SECRET_PRINT_MESSAGE = (
    'Secret storage guard: never print 1Password secrets to stdout or transcripts. '
    'Inject them with yeo-key --env "<Item>" -- <cmd> or export VAR="$(yeo-key "<Item>" FIELD)" '
    '(use yeo-key --list to discover item names).'
)
RAW_OP_MESSAGE = (
    'Secret storage guard: do not call raw op directly (it bypasses op-cache and '
    'service-account loading). Use yeo-key --list, yeo-key --env "<Item>" -- <cmd>, '
    'yeo-key-set "<Item>" <field>, or ci-key-set.'
)
DEDICATED_KEY_MESSAGE = (
    'Secret storage guard: 1Password item "{item}" is dedicated to {item_scope}, not this repo '
    '({repo_scope}). Never reuse a key marked for another app or purpose; create a dedicated key '
    'yourself if the provider allows it (and save it under its own item with yeo-key-set), or ask '
    'Valentin for a dedicated key.'
)
# Valentin, 2026-12-11 (VSTA-450): yeo-key reads through op-cache, which holds the vault list for
# 24h and a miss for 5m-24h. A chat read a stale miss and told him a key he had just saved was
# missing, so a miss claim now needs a flush in the same turn.
STALE_KEY_CACHE_MESSAGE = (
    '1Password cache guard: yeo-key reads are cached in op-cache for 24h (and misses for 5m-24h). '
    'Run `yeo-key-refresh` (or `yeo-key-refresh "<Item>"`) and re-check with `yeo-key` before '
    'reporting a key missing from 1Password.'
)
# VSTA-453: OpenRouter models launch after training cutoffs, so a slug guessed from memory is
# usually wrong, and Jev Router's only correct slug is `typesafe/jev-router`.
JEV_ROUTER_MESSAGE = (
    'Secret storage guard: Jev Router\'s exact OpenRouter model ID is "typesafe/jev-router" '
    '(verify live slugs at https://openrouter.ai/api/v1/models; never guess a Jev slug or '
    'substitute another model on a Jev-only key).'
)
# A guessed Jev slug: `typesafe/` is not in the optional prefix list, so the real ID never matches.
WRONG_JEV_SLUG = re.compile(
    r'(["\'])(?:(?:openrouter|jev|anthropic|google|openai|deepseek)/)?jev[-_]router\1', re.I)
MODEL_FIELD = re.compile(r'"model"\s*:\s*"([^"]+)"', re.I)
DOC_SUFFIXES = ('.md', '.txt', '.rst')
JEV_ROUTER_SLUG = 'typesafe/jev-router'
# Canonical project family -> the lowercase aliases that name it in a path or an item title.
PROJECT_SCOPES = {
    'pecunia': ('pecunia', 'pecunia oss'),
    'triage': ('triage', 'triage hub', 'triage web', 'triage lc'),
    'pi-durable': ('pi durable',),
    'screencast2': ('screencast2', 'screencast'),
    'chromescribe': ('chromescribe',),
    'multibot': ('multibot', 'multi bot', 'multiprompt'),
    'tiny-dictation': ('tiny dictation',),
    'endless-testing': ('endless testing',),
    'funeral-prints': ('funeral prints',),
    'vetsak': ('vetsak',),
    'baybella': ('baybella',),
    'clickshades': ('clickshades', 'click shades'),
    'clickblades': ('clickblades', 'click blades'),
    'postbox': ('postbox',),
    'hypertask': ('hypertask', 'hypertasks'),
    'software-factory': ('software factory', 'softwar factory', 'sf companion'),
    'wazig': ('wazig',),
}
# Items these markers name are shared by design, so they carry no single project scope.
SHARED_KEY_MARKERS = ('yeoux site', 'yeoux admin', 'hetzner wrangler', 'yeo ux', 'opencode',
                      'valentinyeo', 'screencast2 upload')
# VSTA-451: an item counts as exclusive to one app only when its title says "for <app>" or
# "<app> only". A bare service-account or VPS title ("Service Account Auth Token:
# hypertask-agents-vps") is multi-purpose, so it stays usable everywhere.
DEDICATED_MARKER = re.compile(r'\b(?:only\s+for|for|only)\b', re.I)
# A repo may legitimately read a key scoped to the company it acts for.
COMPATIBLE_SCOPES = {'pecunia': frozenset({'hypertask'})}
WRITE_TOOLS = frozenset({'write', 'edit', 'multiedit', 'write_file', 'edit_file',
                         'replace_file_content', 'multi_replace_file_content'})
PATH_KEYS = ('file_path', 'filepath', 'target_file', 'targetfile', 'path', 'file',
             'absolute_path', 'absolutepath')
CONTENT_KEYS = ('content', 'new_string', 'replacement', 'code_edit', 'new_content', 'text')
PLACEHOLDER_SUFFIXES = frozenset({'.env.example', '.env.sample', '.env.template',
                                  '.env.schema', '.env.dist'})
NEVER_TARGET = frozenset({'op-service-account.env'})
SKIP_PARTS = frozenset({'test', 'tests', 'fixture', 'fixtures', 'mock', 'mocks'})
AGENT_CREDENTIALS = '.config/hypertask-agents/credentials'
SECRET_BASENAME = re.compile(r'^(?:secrets\.|credentials\.)|\.(?:env|token|secret)$|^\.env\.|'
                             r'^\.dev\.vars$')
INDICATORS = ('API_KEY', 'API_TOKEN', 'ACCESS_TOKEN', 'AUTH_TOKEN', 'BOT_TOKEN', 'SECRET_KEY',
              'CLIENT_SECRET', 'PRIVATE_KEY', 'SIGNING_SECRET', 'WEBHOOK_SECRET',
              'BEARER_TOKEN', 'GH_TOKEN', 'GITHUB_TOKEN', 'SHARE_TOKEN', 'PASSWORD')
# `PAT` alone would match PATH and COMPATIBLE, so it counts only as its own word.
TIGHT_PAT = re.compile(r'(?:^|_)PAT(?:_|$)', re.I)
PLACEHOLDER_WORDS = ('example', 'placeholder', 'dummy', 'fake', 'test', 'sample', 'changeme',
                     'your_', 'your-', 'todo', 'xxxx', 'redacted', 'replace_me', '000000')
PREFIXES = ('github_pat_', 'ghp_', 'gho_', 'sk-ant-', 'sk-proj-', 'sk-or-v1-', 'sk_live_',
            'rk_live_', 'xoxb-', 'xoxp-', 'ops_', 'AIzaSy')
ENV_ASSIGN = re.compile(r'\b([A-Za-z_][A-Za-z0-9_]*)\s*=\s*'
                        r'("(?:[^"\\\n]|\\.)*"|\'(?:[^\'\\\n]|\\.)*\'|[^\s#;]+)')
JSON_ASSIGN = re.compile(r'"([A-Za-z_][A-Za-z0-9_]*)"\s*:\s*"((?:[^"\\\n]|\\.)*)"')
REDIRECT = re.compile(r'(?<![<>\d&])>>?\s*([^\s;|&<>]+)')
TEE = re.compile(r'(?:^|[\s;|&(])tee\s+(?:-\w+\s+)*([^\s;|&<>]+)')
SEGMENT = re.compile(r'[;|&\n]+')
# Naming a read-only or 1Password tool is not saving a secret to a file.
QUIET = frozenset({'op', 'yeo-key', 'yeo-key-set', 'ci-key-set', 'grep', 'egrep', 'fgrep',
                   'rg', 'ag', 'cat'})
PREFIX_WORDS = frozenset({'sudo', 'env', 'command', 'exec', 'nohup', 'time', 'nice', 'timeout'})


# Fake values used by the self-test. They are not real keys, so the key scanners ignore them.
FAKE_CFAT = 'cfat_1234567890abcdef'  # gitleaks:allow trufflehog:ignore
FAKE_LIVE = 'live_1234567890abcdef'  # gitleaks:allow trufflehog:ignore
FAKE_HEX = 'abcd1234efgh5678ijkl'  # gitleaks:allow trufflehog:ignore
FAKE_OPS = 'ops_1234567890ab'  # gitleaks:allow trufflehog:ignore
FAKE_GH = 'ghp_1234567890abcdef1234'  # gitleaks:allow trufflehog:ignore
FAKE_PROJ = 'sk-proj-realkey1234567890'  # gitleaks:allow trufflehog:ignore
FAKE_JWT = 'eyJhbGciOiJIUzI1NiJ9'  # gitleaks:allow trufflehog:ignore


def is_secret_target(path):
    """True when this path is a plaintext file people keep tokens in."""
    if not isinstance(path, str) or not path.strip():
        return False
    text = path.strip().strip('"\'').replace('\\', '/')
    name = text.rsplit('/', 1)[-1].lower()
    if not name or name in NEVER_TARGET or name in PLACEHOLDER_SUFFIXES:
        return False
    if AGENT_CREDENTIALS in text.lower():
        return False
    for part in (item for item in text.lower().split('/') if item):
        if (part in SKIP_PARTS or 'fixture' in part or 'mock' in part or '.test.' in part
                or '.spec.' in part or (part.startswith('test_') and part.endswith('.py'))):
            return False
    return bool(SECRET_BASENAME.search(name))


def is_test_or_doc_path(path):
    """True for a doc or a test, where a model slug may legitimately appear as an example."""
    if not isinstance(path, str) or not path.strip():
        return False
    text = path.strip().strip('"\'').replace('\\', '/').lower()
    if text.endswith(DOC_SUFFIXES):
        return True
    for part in (item for item in text.split('/') if item):
        if (part in SKIP_PARTS or 'fixture' in part or 'mock' in part or '.test.' in part
                or '.spec.' in part or part.startswith('test_')):
            return True
    return False


def literal_value(value):
    """True when this value is a real secret rather than a placeholder or a reference."""
    text = value.strip().strip('"\'')
    if len(re.sub(r'\s+', '', text)) < 12 or text.startswith(('$', 'op://', '<', '{{')):
        return False
    return not any(word in text.lower() for word in PLACEHOLDER_WORDS)


def has_literal_secret(text):
    """True when this text carries a real token, by assignment or by known token prefix."""
    if not isinstance(text, str) or not text:
        return False
    body = text.replace('\\n', '\n')
    for pattern in (ENV_ASSIGN, JSON_ASSIGN):
        for key, value in pattern.findall(body):
            if (any(word in key.upper() for word in INDICATORS) or TIGHT_PAT.search(key)) \
                    and literal_value(value):
                return True
    for prefix in PREFIXES:
        for found in re.finditer(re.escape(prefix) + r'[A-Za-z0-9_-]{8,}', body):
            if not any(word in found[0].lower()
                       for word in ('example', 'fake', 'dummy', 'test', 'xxxx')):
                return True
    return False


def tool_name(payload):
    """The tool a hook payload names, across Claude, Codex and Antigravity shapes."""
    payload = payload if isinstance(payload, dict) else {}
    call = payload.get('toolCall') if isinstance(payload.get('toolCall'), dict) else {}
    for value in (payload.get('tool_name'), payload.get('toolName'), call.get('name')):
        if isinstance(value, str) and value.strip():
            return value.strip().lower()
    return ''


def fields(data):
    """The tool arguments with lowered keys, so every harness shape reads the same."""
    if not isinstance(data, dict):
        return {}
    return {str(key).lower(): value for key, value in data.items()}


def written_text(values):
    """Every piece of file content a write or edit call carries, including an Edits list."""
    texts = [values[key] for key in CONTENT_KEYS if isinstance(values.get(key), str)]
    for item in values.get('edits') if isinstance(values.get('edits'), list) else ():
        if isinstance(item, str):
            texts.append(item)
        elif isinstance(item, dict):
            texts.extend(value for name, value in fields(item).items()
                         if name in CONTENT_KEYS and isinstance(value, str))
    return '\n'.join(texts)


def read_only(segment):
    """True when this shell segment only reads, inspects or talks to 1Password."""
    words = segment.strip().split()
    index = 0
    while index < len(words) and (re.match(r'^\w+=', words[index])
                                  or Path(words[index]).name in PREFIX_WORDS):
        index += 1
    if index >= len(words):
        return True
    rest = words[index + 1:]
    name = Path(words[index]).name
    if name in ('gh', 'wrangler'):
        return 'secret' in rest[:1] and bool({'set', 'put'} & set(rest[:2]))
    if name in ('cf', 'cloudflare'):
        return rest[:2] == ['workers', 'secrets'] and rest[2:3] in (['update'], ['bulk-edit'])
    if name == 'git':
        return rest[:1] == ['commit']
    if name == 'cat':
        return not (REDIRECT.search(segment) or TEE.search(segment))
    return name in QUIET


def written_targets(segment):
    """Every path this shell segment redirects into or tees into."""
    found = list(REDIRECT.findall(segment)) + TEE.findall(segment)
    found += [match[1] for match in re.finditer(r'\bdd\s+[^;|&]*\bof=([^\s;|&]+)', segment)]
    trimmed = [item.strip('"\'') for item in found]
    return [item for item in trimmed if item and not item.startswith('&')]


def normalized(text):
    """A name with separators folded to spaces, so path and item spellings compare."""
    return re.sub(r'[_-]+', ' ', str(text).lower())


def matched_scopes(text):
    """Every canonical project family this text names, on word boundaries."""
    normalized_text = normalized(text)
    found = set()
    for family, aliases in PROJECT_SCOPES.items():
        for alias in aliases:
            if re.search(r'(?<![a-z0-9])' + re.escape(alias) + r'(?![a-z0-9])', normalized_text):
                found.add(family)
                break
    return found


def item_scopes(item_name):
    """The project families a 1Password item title is dedicated to, empty when shared."""
    text = normalized(item_name)
    if any(marker in text for marker in SHARED_KEY_MARKERS):
        return set()
    if not DEDICATED_MARKER.search(text):
        return set()
    return matched_scopes(item_name)


VAULT_WORD = (r'(?:1password|1pass|the\s+(?:1password\s+|agent\s+|yeo\s+ux\s+agents\s+)?vault'
              r'|yeo-key)')
# Each pattern names a claim that a key is absent from 1Password or the vault.
MISSING_KEY_CLAIMS = tuple(re.compile(pattern, re.I) for pattern in (
    r'(?:not|isn\'t|is not|missing|absent|cannot find|can\'t find|could not find|couldn\'t find'
    r'|did not find|didn\'t find|not seeing|don\'t see|do not see'
    r'|no (?:entry|item|key|secret|token|match)[^\n.!?]{0,40})'
    r'\b[^\n.!?]{0,60}\b(?:in|from|inside)\s+' + VAULT_WORD,
    r'\b' + VAULT_WORD + r'\b[^\n.!?]{0,60}\b(?:does not have|doesn\'t have|has no|is missing'
    r'|still missing|doesn\'t contain|does not contain|isn\'t showing|not showing|isn\'t an item)\b',
))
# The cache rule itself is advice, not a claim that a key is absent.
REFRESH_ADVICE = re.compile(r'\byeo-key-refresh\b|\bop-cache\s+flush\b|\bbefore reporting\b',
                            re.I)
CACHE_FLUSH = re.compile(r'\b(?:yeo-key-refresh|op-cache\s+flush)\b')
TRANSCRIPT_TAIL = 512 * 1024
USER_LINE = re.compile(r'"type"\s*:\s*"(?:user|USER_INPUT)"|"role"\s*:\s*"user"')


def missing_key_claims(text):
    """Sentences claiming a key is absent from the vault, minus the cache advice itself."""
    found = []
    for sentence in re.split(r'(?<=[.!?])\s+|\n+', text if isinstance(text, str) else ''):
        sentence = ' '.join(sentence.split())
        if not sentence or REFRESH_ADVICE.search(sentence):
            continue
        if any(pattern.search(sentence) for pattern in MISSING_KEY_CLAIMS):
            found.append(sentence)
    return found


def user_turn(line):
    """True for a real prompt from Valentin, never a tool result or a sidechain line."""
    try:
        entry = json.loads(line)
    except ValueError:
        return False
    if not isinstance(entry, dict) or entry.get('isSidechain'):
        return False
    if entry.get('type') == 'USER_INPUT':
        return True
    message = entry.get('message') if isinstance(entry.get('message'), dict) else {}
    if (message.get('role') or entry.get('role')) != 'user':
        return False
    content = message.get('content', entry.get('content'))
    if isinstance(content, list):
        kinds = {block.get('type') for block in content if isinstance(block, dict)}
        return bool(kinds - {'tool_result'})
    return True


def turn_tail(payload):
    """Transcript text from the last real user message onward, empty when unreadable."""
    payload = payload if isinstance(payload, dict) else {}
    path = payload.get('transcript_path') or payload.get('transcriptPath')
    if not isinstance(path, str) or not path.strip():
        return ''
    try:
        with Path(path).open('rb') as stream:
            stream.seek(0, os.SEEK_END)
            stream.seek(max(0, stream.tell() - TRANSCRIPT_TAIL))
            chunk = stream.read().decode('utf-8', 'replace')
    except (OSError, ValueError):
        return ''
    start, offset = None, 0
    for line in chunk.splitlines(keepends=True):
        if USER_LINE.search(line) and user_turn(line):
            start = offset
        offset += len(line)
    return chunk[start:] if start is not None else chunk


def user_text(line):
    """The words inside one real user turn, empty when the line carries none."""
    try:
        entry = json.loads(line)
    except ValueError:
        return ''
    if not isinstance(entry, dict):
        return ''
    message = entry.get('message') if isinstance(entry.get('message'), dict) else {}
    content = message.get('content', entry.get('content'))
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return '\n'.join(block['text'] for block in content
                         if isinstance(block, dict) and isinstance(block.get('text'), str))
    return ''


def recent_user_text(payload, limit=3):
    """What Valentin himself typed in the last few turns, empty when unreadable."""
    payload = payload if isinstance(payload, dict) else {}
    path = payload.get('transcript_path') or payload.get('transcriptPath')
    if not isinstance(path, str) or not path.strip():
        return ''
    try:
        with Path(path).open('rb') as stream:
            stream.seek(0, os.SEEK_END)
            stream.seek(max(0, stream.tell() - TRANSCRIPT_TAIL))
            chunk = stream.read().decode('utf-8', 'replace')
    except (OSError, ValueError):
        return ''
    turns = [user_text(line) for line in chunk.splitlines()
             if USER_LINE.search(line) and user_turn(line)]
    return '\n'.join(text for text in turns[-limit:] if text.strip())


def user_named_item(payload, item_name):
    """True when Valentin's own recent words name this 1Password item."""
    name = normalized(item_name).strip().lower()
    if len(name) < 4:
        return False
    return name in normalized(recent_user_text(payload)).lower()


def cache_refreshed_this_turn(payload):
    """True when yeo-key-refresh or op-cache flush already ran since the last user message."""
    return bool(CACHE_FLUSH.search(turn_tail(payload)))


def stale_key_cache_block(text, payload=None):
    """Block a missing-key claim made without flushing the cache in the same turn."""
    if not missing_key_claims(text):
        return None
    return None if cache_refreshed_this_turn(payload) else STALE_KEY_CACHE_MESSAGE


def active_directory(cwd, command=''):
    """The directory the command runs in, following a leading `cd <dir>` first."""
    active = str(cwd) if isinstance(cwd, (str, Path)) and str(cwd).strip() else ''
    if isinstance(command, str) and command:
        match = re.search(r'(?:^|[;&|]\s*)cd\s+([^\s;&|]+)', command)
        yeo = re.search(r'\byeo-key(-set)?\b', command)
        if match and yeo and match.start() < yeo.start():
            target = match.group(1).strip('"\'')
            if target.startswith('/') or not active:
                active = target
            else:
                active = str(Path(active) / target)
    return active


def repo_scopes(cwd, command=''):
    """The project families this working directory belongs to, worktrees included."""
    active = active_directory(cwd, command)
    return matched_scopes(active) if active else set()


def yeo_key_item(name, rest):
    """The 1Password item name a yeo-key or yeo-key-set invocation reads or writes."""
    if name == 'yeo-key':
        if any(word in ('--list', '-l', '-h', '--help', '--version') for word in rest):
            return None
    elif name == 'yeo-key-set':
        if any(word in ('-h', '--help') for word in rest):
            return None
    else:
        return None
    valued = ('--from-env', '--vault', '--category')
    index = 0
    while index < len(rest):
        word = rest[index]
        if word == '--':
            if name == 'yeo-key-set':
                return None
            index += 1
            continue
        if word.startswith('-') or not word.strip():
            pair = word.split('=', 1)[0]
            index += 2 if pair in valued and '=' not in word else 1
            continue
        return word.strip('"\'')
    return None


def secret_storage_block(payload, data, command, cwd=None):
    """Keep secret access on sanctioned tools and block plaintext secret writes."""
    values = fields(data)
    active_cwd = cwd or values.get('cwd')
    if tool_name(payload) in ('read', 'read_file', 'read_file_content', 'view_file'):
        if any(isinstance(values.get(key), str)
               and Path(values[key]).name.lower() == 'op-service-account.env' for key in PATH_KEYS):
            return TOKEN_READ_MESSAGE
    if tool_name(payload) in WRITE_TOOLS:
        path = next((values[key] for key in PATH_KEYS if isinstance(values.get(key), str)), None)
        if path and is_secret_target(path) and has_literal_secret(written_text(values)):
            return SECRET_STORAGE_MESSAGE
        if (path and not is_test_or_doc_path(path)
                and WRONG_JEV_SLUG.search(written_text(values))):
            return JEV_ROUTER_MESSAGE
        return None
    if not isinstance(command, str) or not command.strip():
        return None
    lexer = shlex.shlex(command, posix=True, punctuation_chars=';|&()<>\n')
    lexer.whitespace_split = True
    lexer.whitespace = ' \t\r'
    lexer.commenters = ''
    try:
        words = list(lexer)
    except ValueError:
        words = command.split()
    names = [Path(word).name or word for word in words]
    readers = {'cat', 'head', 'tail', 'sed', 'awk', 'grep', 'rg', 'less', 'more', 'cp',
               'source', '.'}
    if ('op-service-account.env' in command and
            (any(name in readers or name.startswith('python') for name in names)
             or re.search(r'<\s*[^;|&\n]*op-service-account\.env', command))):
        return TOKEN_READ_MESSAGE
    if 'OP_SERVICE_ACCOUNT_TOKEN' in command and any(name in ('echo', 'printf') for name in names):
        return TOKEN_READ_MESSAGE
    for index, name in enumerate(names):
        rest = words[index + 1:]
        end = next((i for i, word in enumerate(rest) if re.fullmatch(r'[;|&()<>\n]+', word)), len(rest))
        rest = rest[:end]
        if name == 'cd' and rest and not rest[0].startswith('-'):
            target = rest[0].strip('"\'')
            if target.startswith('/') or not active_cwd:
                active_cwd = target
            else:
                active_cwd = str(Path(str(active_cwd)) / target)
        if name in ('bash', 'sh', 'zsh', 'dash'):
            nested = next((i + 1 for i, word in enumerate(rest)
                           if re.fullmatch(r'-[a-z]*c[a-z]*', word)), len(rest))
            if nested < len(rest):
                blocked = secret_storage_block(payload, {}, rest[nested], active_cwd)
                if blocked:
                    return blocked
        if name in ('yeo-key', 'yeo-key-set'):
            item = yeo_key_item(name, rest)
            if item:
                dedicated = item_scopes(item)
                current = repo_scopes(active_cwd)
                allowed = set(current)
                for scope in current:
                    allowed.update(COMPATIBLE_SCOPES.get(scope, ()))
                if (dedicated and allowed and not (dedicated & allowed)
                        and not user_named_item(payload, item)):
                    return DEDICATED_KEY_MESSAGE.format(
                        item=item, item_scope=', '.join(sorted(dedicated)),
                        repo_scope=', '.join(sorted(current)))
                # On a Jev-only key the only correct model is the live `typesafe/jev-router`.
                if re.search(r'\bjev\b', normalized(item)) and any(
                        model.strip() and model.strip().lower() != JEV_ROUTER_SLUG
                        for model in MODEL_FIELD.findall(command)):
                    return JEV_ROUTER_MESSAGE
        if name == 'yeo-key' and any(word.split('=')[0] == '--print' for word in rest):
            return SECRET_PRINT_MESSAGE
        if name == 'op':
            if (rest[:1] == ['read'] or rest[:2] in (['document', 'get'], ['item', 'get'])):
                return SECRET_PRINT_MESSAGE
            if any(word in {'item', 'read', 'document', 'vault', 'account', 'signin', 'run', 'inject'}
                   for word in rest):
                return RAW_OP_MESSAGE
    for segment in SEGMENT.split(command):
        if read_only(segment):
            continue
        for target in written_targets(segment):
            if is_secret_target(target) and has_literal_secret(command):
                return SECRET_STORAGE_MESSAGE
    return None


def self_test():
    """Real token writes stop; 1Password, placeholders, references and fixtures pass."""
    bad = []
    writes = (
        ('/tmp/app/.env', f'CLOUDFLARE_API_TOKEN={FAKE_CFAT}', True),
        ('/tmp/app/.dev.vars', f'API_TOKEN={FAKE_LIVE}', True),
        ('/tmp/app/.env.local', f'OPENAI_API_KEY={FAKE_PROJ}', True),
        ('/tmp/app/secrets.yaml', f'"api_key": "{FAKE_HEX}"', True),
        ('/tmp/app/.env.example', 'API_KEY=your_api_key_here', False),
        ('/tmp/app/.env.schema', 'API_KEY=op://Yeo UX Agents/Item/credential', False),
        ('/tmp/app/.env', 'API_KEY=$MY_KEY', False),
        ('/tmp/app/.env.local', 'API_KEY=${MY_KEY}', False),
        ('/tmp/app/op-service-account.env', f'OP_SERVICE_ACCOUNT_TOKEN={FAKE_OPS}', False),
        ('tests/test_auth.py', f'GH_TOKEN={FAKE_GH}', False),
        ('~/.config/hypertask-agents/credentials/sessions/foo-token', FAKE_JWT, False),
    )
    for path, content, blocked in writes:
        found = secret_storage_block({'toolName': 'Write'},
                                     {'file_path': path, 'content': content}, '')
        if bool(found) != blocked:
            bad.append(f'{path}: {content}')
    edits = {'TargetFile': '/tmp/app/secrets.yaml',
             'Edits': [{'Replacement': f'"api_key": "{FAKE_HEX}"'}]}
    if secret_storage_block({'toolName': 'multi_replace_file_content'}, edits, '') is None:
        bad.append('multi-file edit')
    shell = (
        (f'echo "CLOUDFLARE_API_TOKEN={FAKE_CFAT}" > .env', True),
        (f"cat > .dev.vars <<'EOF'\\nGITHUB_TOKEN={FAKE_GH}\\nEOF", True),
        ("printf 'SECRET_KEY=real_secret_value_12345\\\\n' | tee ~/.config/app/app.token", True),
        ('op item create --vault "Yeo UX Agents" --category "API Credential" --title "T"', True),
        ('yeo-key-set "My Token" credential < /dev/null', False),
        ('printf %s "$VAL" | yeo-key-set "My Token" credential', False),
        ('yeo-key --list', False),
        ('op --version', False),
        ('op --help', False),
        ('op --version\necho item', False),
        ('export VAR="$(yeo-key "Item" credential)"', False),
        ('yeo-key --env "Yeoux Site Share" -- cmd', False),
        ('yeo-key "Item" credential | ci-key-set valentinyeo/repo MY_SECRET', False),
        ('gh secret set MY_SECRET --body "$VALUE"', False),
        ('cat .env', False),
        (f'git commit -m "block API_TOKEN={FAKE_HEX} in .env"', False),
        ('echo "API_TOKEN=$API_TOKEN" > .env', False),
    )
    for command, blocked in shell:
        if bool(secret_storage_block({}, {}, command)) != blocked:
            bad.append(f'shell: {command}')
    for name, key in (('Read', 'file_path'), ('read_file', 'path'), ('view_file', 'AbsolutePath'),
                      ('read_file_content', 'TargetFile')):
        data = {key: '~/.config/yeo-ux-agents/op-service-account.env'}
        for payload in ({'tool_name': name}, {'toolName': name}, {'toolCall': {'name': name}}):
            if secret_storage_block(payload, data, '') != TOKEN_READ_MESSAGE:
                bad.append(f'token read: {name}')
    token_reads = [f'{reader} ~/.config/yeo-ux-agents/op-service-account.env'
                   for reader in ('cat', 'head', 'tail', 'sed', 'awk', 'grep', 'less', 'more',
                                  'cp', 'python', 'python3', '/usr/bin/python3', 'source', '.')]
    token_reads += ['echo "$OP_SERVICE_ACCOUNT_TOKEN"', 'printf %s "${OP_SERVICE_ACCOUNT_TOKEN}"',
                    'value=$(< ~/.config/yeo-ux-agents/op-service-account.env)']
    prints = ['yeo-key --print "Item" credential', 'yeo-key "Item" --print',
              'op read op://vault/item/credential', 'op document get "Item"',
              'op item get "Item"', 'op item get "Item" --reveal',
              'op item get "Item" --fields credential']
    raw = [f'op item {verb} "Item"' for verb in ('create', 'edit', 'delete', 'list')]
    raw += [f'op {verb}' for verb in ('vault', 'account', 'signin', 'run', 'inject', 'document')]
    raw += ['env X=1 /usr/bin/op item list', 'bash -c "op item list"',
            'bash -lc "op item list"', 'op --account foo item list']
    for commands, message in ((token_reads, TOKEN_READ_MESSAGE), (prints, SECRET_PRINT_MESSAGE),
                              (raw, RAW_OP_MESSAGE)):
        for command in commands:
            if secret_storage_block({}, {}, command) != message:
                bad.append(f'secret access: {command}')
    # VSTA-448: a key dedicated to one app must never cross into another repo.
    pecunia = '/home/valentin/projects/pecunia-oss'
    triage = '/home/valentin/projects/triage-hub'
    reuse = (
        (f'yeo-key "Jev for Triage Openrouter" credential', pecunia, True),
        (f'yeo-key --env "Jev for Triage Openrouter" -- node run.js', pecunia, True),
        (f'yeo-key "Deepseek Platform only for Pi Durable" credential', pecunia, True),
        (f'yeo-key-set "Jev for Triage Openrouter" credential', pecunia, True),
        (f'cd {pecunia} && yeo-key "Jev for Triage Openrouter" credential', None, True),
        ('yeo-key "OpenRouter API Key - Pecunia Jev only" credential', pecunia, False),
        ('yeo-key "Jev for Triage Openrouter" credential', triage, False),
        ('yeo-key "Triage Hub Wazig" credential', triage, False),
        ('yeo-key --env "Yeoux Site Share" -- cmd', pecunia, False),
        ('yeo-key "Deepgram" credential', pecunia, False),
        ('yeo-key --list', pecunia, False),
        ('yeo-key "Jev for Triage Openrouter" credential', '/home/valentin', False),
    )
    for command, directory, blocked in reuse:
        found = secret_storage_block({}, {}, command, directory)
        if bool(found) != blocked:
            bad.append(f'dedicated key: {command} in {directory}')
        elif blocked and 'Triage' in command and not all(
                word in found for word in ('Secret storage guard', 'triage', 'pecunia',
                                           'dedicated key')):
            bad.append(f'dedicated key message: {found}')
    # VSTA-451: only "for"/"only" titles are app-exclusive, and an item Valentin names himself
    # in chat is his call. Multi-purpose service accounts stay readable from every repo.
    for name, expected in (('Service Account Auth Token: hypertask-agents-vps', set()),
                           ('Hypertask Billing only', {'hypertask'}),
                           ('Jev for Triage Openrouter', {'triage'}),
                           ('Screencast2 Upload', set())):
        if item_scopes(name) != expected:
            bad.append(f'item scope: {name}')
    narrowed = (
        ('yeo-key "Service Account Auth Token: hypertask-agents-vps" credential', pecunia, False),
        ('yeo-key "Hypertask Billing only" credential', pecunia, False),
        ('yeo-key "Jev for Triage Openrouter" credential', pecunia, True),
        ('yeo-key "Deepseek Platform only for Pi Durable" credential', pecunia, True),
        ('yeo-key "OpenRouter API Key - Pecunia Jev only" credential', triage, True),
    )
    for command, directory, blocked in narrowed:
        found = secret_storage_block({}, {}, command, directory)
        if bool(found) != blocked:
            bad.append(f'narrowed key: {command} in {directory}')
    with tempfile.TemporaryDirectory() as naming:
        path = Path(naming) / 'named.jsonl'
        path.write_text(json.dumps({'type': 'user', 'message': {'role': 'user', 'content': (
            'its in yeo ux Service Account Auth Token: hypertask-agents-vps, get it fomr htere; '
            'use "Jev for Triage Openrouter" for the pecunia invoices')}}) + '\n')
        named = {'transcript_path': str(path)}
        for command in ('yeo-key "Jev for Triage Openrouter" credential',
                        'yeo-key "Service Account Auth Token: hypertask-agents-vps" credential'):
            if secret_storage_block(named, {}, command, pecunia) is not None:
                bad.append(f'user-named key blocked: {command}')
        for command, directory in (
                ('yeo-key "Deepseek Platform only for Pi Durable" credential', pecunia),
                ('yeo-key "OpenRouter API Key - Pecunia Jev only" credential', triage)):
            if secret_storage_block(named, {}, command, directory) is None:
                bad.append(f'unnamed key allowed: {command} in {directory}')
    # VSTA-450: a fresh miss needs a cache flush, and a flush in an earlier turn does not count.
    miss = 'I checked 1Password and OpenRouter API Key - Pecunia Jev only is not in 1Password.'
    prompt = {'type': 'user', 'message': {'role': 'user', 'content': 'Did you add my key?'}}
    refresh = {'type': 'assistant', 'message': {'content': [{'type': 'text',
        'text': 'yeo-key-refresh "OpenRouter API Key - Pecunia Jev only"'}]}}
    flushed = {'type': 'assistant', 'message': {'content': [{'type': 'text',
        'text': 'op-cache flush "Yeo UX Agents"'}]}}
    tool_result = {'type': 'user', 'message': {'role': 'user', 'content': [
        {'type': 'tool_result', 'tool_use_id': 'toolu_1', 'content': 'flushed'}]}}
    with tempfile.TemporaryDirectory() as raw:
        def transcript(name, *entries):
            path = Path(raw) / name
            path.write_text(''.join(json.dumps(entry) + '\n' for entry in entries))
            return {'transcript_path': str(path)}

        cases = (
            ('no refresh', transcript('miss.jsonl', prompt), STALE_KEY_CACHE_MESSAGE),
            ('refresh in this turn', transcript('fresh.jsonl', prompt, refresh, tool_result), None),
            ('op-cache flush in this turn', transcript('flush.jsonl', prompt, flushed), None),
            ('refresh only in the previous turn',
             transcript('stale.jsonl', refresh, prompt, tool_result), STALE_KEY_CACHE_MESSAGE),
            ('codex shape after a refresh', transcript(
                'codex.jsonl', {'role': 'user', 'content': 'Add the key'},
                {'role': 'assistant', 'content': 'yeo-key-refresh done'}), None),
            ('codex shape without a refresh', transcript(
                'codex-miss.jsonl', {'role': 'user', 'content': 'Add the key'},
                {'role': 'assistant', 'content': 'nothing'}), STALE_KEY_CACHE_MESSAGE),
            ('antigravity shape after a flush', transcript(
                'agy.jsonl', {'type': 'USER_INPUT', 'content': 'Add the key'},
                {'type': 'PLANNER_RESPONSE', 'content': 'op-cache flush Yeo UX Agents'}), None),
            ('missing transcript', {'transcript_path': str(Path(raw) / 'nope.jsonl')},
             STALE_KEY_CACHE_MESSAGE),
        )
        for label, payload, expected in cases:
            if stale_key_cache_block(miss, payload) != expected:
                bad.append(f'cache guard: {label}')
        for text in ('Saved the key in 1Password via yeo-key-set.',
                     'The token is in 1Password and works.',
                     STALE_KEY_CACHE_MESSAGE,
                     'yeo-key reads are cached in op-cache, so run yeo-key-refresh before '
                     'reporting a key missing from 1Password.'):
            if stale_key_cache_block(text, {}) is not None:
                bad.append(f'cache guard blocks normal 1Password prose: {text}')
    # VSTA-453: a guessed Jev slug, or another model on a Jev-only key, is denied.
    jev_writes = (
        ('/tmp/app/sorter.ts', 'const model = "jev-router";', JEV_ROUTER_MESSAGE),
        ('/tmp/app/sorter.ts', 'const model = "openrouter/jev-router";', JEV_ROUTER_MESSAGE),
        ('/tmp/app/sorter.ts', f'const model = "{JEV_ROUTER_SLUG}";', None),
        ('tests/test_sorter.py', 'const model = "jev-router";', None),
        ('docs/notes.md', 'const model = "jev-router";', None),
    )
    for path, content, expected in jev_writes:
        found = secret_storage_block({'toolName': 'Write'}, {'file_path': path, 'content': content},
                                     '')
        if found != expected:
            bad.append(f'jev write: {path} {content}')
    jev_keys = 'OpenRouter API Key - Pecunia Jev only'
    jev_commands = (
        (f'yeo-key --env "{jev_keys}" -- app \'{{"model":"google/gemini-2.5-flash"}}\'',
         JEV_ROUTER_MESSAGE),
        (f'yeo-key --env "{jev_keys}" -- app \'{{"model":"{JEV_ROUTER_SLUG}"}}\'', None),
        ('yeo-key --env "OpenRouter API Key - Softwar Factory" -- app '
         '\'{"model":"google/gemini-2.5-flash"}\'', None),
    )
    for command, expected in jev_commands:
        found = secret_storage_block({}, {}, command)
        if found != expected:
            bad.append(f'jev key: {command} -> {found}')
    print('secret_storage_guard self-test ok' if not bad
          else f'secret_storage_guard self-test FAILED {bad}')
    return 1 if bad else 0


def main():
    if '--self-test' in sys.argv:
        return self_test()
    return 0


if __name__ == '__main__':
    sys.exit(main())
