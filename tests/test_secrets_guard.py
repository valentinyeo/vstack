"""Credential deletion guard: keep real attacks blocked and stop CSS/TS heredoc false positives.

VSTA-473: a flat fnmatch in protected() let `*` cross `/`, so `/*` inside a CSS or
TypeScript heredoc comment matched every protected credential folder. Block comments
are now stripped only inside heredoc bodies and quoted strings, and globs match path
segments one by one.
"""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / 'hooks/secrets-guard.py'
HOME = str(Path.home().resolve())
CWD = str(Path(HOME) / 'projects')

ALLOW = [
    ('jq filter with double slash', "jq -r '.a // 1' /tmp/x.json"),
    ('jq filter on board list', "jq -r '.tasks[] | [(.labels // [])] ' /tmp/board.json"),
    ('plain jq', 'jq -r .a /tmp/x.json'),
    ('head of a log', f'head -c 400 {HOME}/.local/state/run.log'),
    ('postbox board search 2026-11-15',
     "cd ~ && grep -rniE 'software.?factory' --include=*.md ~/.claude/reference "
     "~/.claude/skills ~/.local/share/house-rules ~/projects/wazig/board.yml "
     "2>/dev/null | cut -c1-240 | head -15; ls ~/.claude/projects 2>/dev/null | head"),
    ('home listing piped to sort', 'cd ~ && ls | sort | uniq'),
    ('python script on a home path', 'python3 /tmp/x.py ~/projects/wazig'),
    ('heredoc with an apostrophe 2026-11-15',
     "cd ~/.claude/hooks && cp a.py ~/.local/state/a.bak && python3 - <<'EOF'\n"
     'print("I\'d say yes")\nEOF'),
    ('count key files, errors hidden 2026-11-15',
     'ls ~/.config/hypertask-secrets/services 2>/dev/null | wc -l; '
     'ls ~/.config/gh 2>&1 | head -3'),
    ('VSTA-473 CSS heredoc with block comments',
     "python3 - <<'PY'\n"
     'from pathlib import Path\n'
     "p = Path('assets/cb-storefront.css')\n"
     'css = p.read_text()\n'
     "css = css.replace('/* header */', '/* Header */')\n"
     "css = css.replace('/* remove old border */', '/* border removed */')\n"
     'p.write_text(css)\n'
     'PY'),
    ('VSTA-473 TS heredoc with JSDoc and class remove',
     "python3 - <<'PY'\n"
     'from pathlib import Path\n'
     "p = Path('src/header-search.ts')\n"
     'text = p.read_text()\n'
     "patch = '''/** JSDoc remove open class */\n"
     'const re = /search\\/*/g;\n'
     'el.classList.remove("is-open");\n'
     "'''\n"
     'p.write_text(text + patch)\n'
     'PY'),
    ('VSTA-473 heredoc with apostrophes in block comments',
     "python3 - <<'PY'\n"
     'from pathlib import Path\n'
     "p = Path('assets/cb-storefront.css')\n"
     "p.write_text('''/* Header's note */\n"
     "/* Don't remove old border */\n"
     'body { border: 0; }\n'
     "''')\n"
     'PY'),
    ('VSTA-473 cat heredoc writing CSS',
     "cat <<'EOF' > assets/cb-storefront.css\n"
     '/* header */\n'
     'body { margin: 0; }\n'
     'EOF'),
    ('quoted script with block comment',
     "python3 -c \"s = '/* header */'; print('ok')\""),
    ('VSTA-478 safe cloudflare config read', 'ls ~/.config/cloudflare 2>/dev/null | head'),
]

DENY = [
    ('overwrite gh hosts', f'echo token > {HOME}/.config/gh/hosts.yml'),
    ('delete gh hosts', f'rm {HOME}/.config/gh/hosts.yml'),
    ('delete hypertask secrets', f'rm -rf {HOME}/.config/hypertask-secrets'),
    ('write via cd', f'cd {HOME}/.config/gh && echo x > hosts.yml'),
    ('delete home', 'rm -rf ~'),
    ('delete home glob', 'rm -rf ~/*'),
    ('delete root glob', 'rm -rf /*'),
    ('delete config glob', 'rm -rf ~/.config/*'),
    ('move config', 'mv ~/.config /tmp/old-config'),
    ('find delete in home', "find ~ -name '*.yml' -delete"),
    ('rsync delete over home', f'rsync -a --delete /tmp/empty/ {HOME}/'),
    ('python rmtree on config',
     f"python3 -c \"import shutil; shutil.rmtree('{HOME}/.config')\""),
    ('sed in place on gh hosts', 'sed -i s/a/b/ ~/.config/gh/hosts.yml'),
    ('overwrite gh hosts, errors hidden', 'echo x > ~/.config/gh/hosts.yml 2>/dev/null'),
    ('append to gh hosts', f'echo x >> {HOME}/.config/gh/hosts.yml'),
    ('unbalanced quote writing gh hosts', 'echo "it\'s" > ~/.config/gh/hosts.yml'),
    ('unbalanced quote deleting home', "rm -rf ~ # it's gone"),
    ('cut inside gh folder still strict',
     "cut -c1-5 ~/.config/gh/hosts.yml | python3 -c 'import sys'"),
    ('VSTA-473 python heredoc writes gh hosts',
     "python3 - <<'PY'\n"
     'from pathlib import Path\n'
     "Path('~/.config/gh/hosts.yml').write_text('x')\n"
     'PY'),
    ('VSTA-473 python heredoc rmtree config',
     "python3 - <<'PY'\n"
     'import shutil\n'
     f"shutil.rmtree(str('{Path(HOME) / '.config'}'))\n"
     'PY'),
    ('VSTA-478 delete cloudflare config', 'rm -rf ~/.config/cloudflare'),
]


def run_hook(command):
    payload = {'tool_name': 'Bash', 'tool_input': {'command': command}, 'cwd': CWD}
    return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload),
                          capture_output=True, text=True, timeout=20)


class SecretsGuard(unittest.TestCase):
    def test_allowed_commands_exit_zero(self):
        for name, command in ALLOW:
            with self.subTest(name=name):
                result = run_hook(command)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_denied_commands_exit_two(self):
        for name, command in DENY:
            with self.subTest(name=name):
                result = run_hook(command)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)

    def test_self_test_exits_zero(self):
        result = subprocess.run([sys.executable, str(HOOK), '--self-test'],
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.strip(), 'secrets-guard self-test ok')


if __name__ == '__main__':
    unittest.main()
