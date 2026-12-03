#!/usr/bin/env python3
"""Tokens and API keys belong in 1Password CLI, never in a plaintext file.

Valentin, 2026-12-03 (VSTA-419): "agents must save tokens in 1password cli right?" Prose in the
skill did not stop a chat from writing `CLOUDFLARE_API_TOKEN=...` into `.env`, so this guard blocks
that write. The 1Password CLI itself, `yeo-key`, `ci-key-set`, `.env.example` placeholders,
`op://` references, test fixtures and the Hypertask agent credentials directory stay untouched.

secret_storage_guard.py --self-test
"""
from pathlib import Path
import re
import sys

SECRET_STORAGE_MESSAGE = (
    'Secret storage guard: save tokens and API keys in 1Password CLI (vault "Yeo UX Agents" via '
    '`op item create`/`op item edit` using `~/.config/yeo-ux-agents/op-service-account.env`), '
    'read them at runtime with `yeo-key`, and push to GitHub Actions with `ci-key-set`. '
    'Never save raw tokens or secrets to plaintext files.'
)
WRITE_TOOLS = frozenset({'write', 'edit', 'multiedit', 'write_file', 'edit_file',
                         'replace_file_content', 'multi_replace_file_content'})
PATH_KEYS = ('file_path', 'filepath', 'target_file', 'targetfile', 'path', 'file')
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
QUIET = frozenset({'op', 'yeo-key', 'ci-key-set', 'grep', 'egrep', 'fgrep', 'rg', 'ag', 'cat'})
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


def secret_storage_block(payload, data, command):
    """Block a write that would park a real secret in a plaintext file."""
    values = fields(data)
    if tool_name(payload) in WRITE_TOOLS:
        path = next((values[key] for key in PATH_KEYS if isinstance(values.get(key), str)), None)
        if path and is_secret_target(path) and has_literal_secret(written_text(values)):
            return SECRET_STORAGE_MESSAGE
        return None
    if not isinstance(command, str) or not command.strip():
        return None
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
        ('op item create --vault "Yeo UX Agents" --category "API Credential" --title "T"', False),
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
    print('secret_storage_guard self-test ok' if not bad
          else f'secret_storage_guard self-test FAILED {bad}')
    return 1 if bad else 0


def main():
    if '--self-test' in sys.argv:
        return self_test()
    return 0


if __name__ == '__main__':
    sys.exit(main())
