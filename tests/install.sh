#!/usr/bin/env bash
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd -P)
TEST_HOME=$(mktemp -d "$ROOT/.install-test.XXXXXX")
trap 'rm -rf "$TEST_HOME"' EXIT

dests=(.claude/skills .codex/skills .cursor/skills .pi/agent/skills .agents/skills
  .gemini/antigravity-cli/skills .gemini/config/skills .local/state/vstack/skills)
retired_skills=(ticket hypertask-checkup board-drain vps-tidy pstack-diff
  fleet-report pr-housekeeping test-timeout deep-work deeper)
retired_hooks=(claude-helper-gate.py gh-watch-guard.py launch-gate.py plan-pick-only.py
  pstack-reply.py reconcile-auto.py repo-tidy-stop agent-identity-guard.py agent-lane-guard.py
  ask-first-guard.py billing-quiet.py board-drain-guard.py book-check.py heavy-local-guard.py
  out-of-bounds.py pr-cap-guard.py pstack-new-gates.py pstack-source.py said-started.py
  skill-update.py subagent_call.py test-timeout-guard.py ticket-way.py token-ladder-prompt.py
  valentin_mode_loaded.py vps-state-hook context.py reply-check.py idle-stop.py long-chat.py)
mkdir -p "$TEST_HOME/.claude/hooks" "$TEST_HOME/.local/bin"
ln -s "$TEST_HOME/.claude/skills/create-agent/scripts/agent-events" "$TEST_HOME/.local/bin/agent-events"
# A scratch install must never reach the host's user systemd, even if available.
mkdir -p "$TEST_HOME/fake-bin"
printf '#!/bin/sh\necho unexpected-systemctl >> "%s/systemctl-called"\nexit 1\n' "$TEST_HOME" > "$TEST_HOME/fake-bin/systemctl"
chmod +x "$TEST_HOME/fake-bin/systemctl"
export PATH="$TEST_HOME/fake-bin:$PATH"
for name in "${retired_hooks[@]}" vps-tidy worker-shims failed-handover; do
  ln -s "$ROOT/gone/$name" "$TEST_HOME/.local/bin/$name"
done
for name in "${retired_hooks[@]}"; do
  ln -s "$ROOT/hooks/$name" "$TEST_HOME/.claude/hooks/$name"
done
for dest in "${dests[@]}"; do
  mkdir -p "$TEST_HOME/$dest"
  for name in "${retired_skills[@]}"; do
    ln -s "$ROOT/skills/$name" "$TEST_HOME/$dest/$name"
  done
done
# Seed the old daemon, including enabled and dangling links.
mkdir -p "$TEST_HOME/.config/systemd/user/timers.target.wants"
printf 'legacy timer\n' > "$TEST_HOME/.config/systemd/user/board-reconcile.timer"
printf 'legacy service\n' > "$TEST_HOME/.config/systemd/user/board-reconcile.service"
ln -s ../board-reconcile.timer "$TEST_HOME/.config/systemd/user/timers.target.wants/board-reconcile.timer"
ln -s "$ROOT/gone/board-reconcile" "$TEST_HOME/.local/bin/board-reconcile"
printf 'user hook\n' > "$TEST_HOME/.claude/hooks/user-hook.py"
python3 - "$TEST_HOME/.claude/settings.json" "${retired_hooks[@]}" <<'PY'
import json
from pathlib import Path
import sys
path = Path(sys.argv[1])
retired = [{'type': 'command', 'command': 'python3 ~/.claude/hooks/' + name}
           for name in sys.argv[2:]]
# Skill-local paths also need unregistering, not just /hooks/ paths.
retired += [{'type': 'command', 'command': 'python3 ~/.claude/skills/responsive-mode/reply-check.py'},
            {'type': 'command', 'command': 'python3 ~/.claude/skills/valentin-mode/context.py'}]
long_chat = [
    {'type': 'command', 'command': 'python3 ~/.claude/hooks/long-chat.py'},
    {'type': 'command', 'command':
     '"$HOME/.local/share/vstack/hooks/run-hook" "$HOME/.claude/hooks/long-chat.py"'},
]
kept = {'type': 'command', 'command': 'echo unrelated', 'timeout': 7}
# A retired house-rules entry that sat next to live hooks (VSTA-384).
retired_rules = {'type': 'command', 'command':
                 '"$HOME/.local/share/vstack/hooks/run-hook" "$HOME/.local/share/house-rules/bin/rules-changed-hook"'}
path.write_text(json.dumps({'env': {'KEEP': 'yes'}, 'hooks': {
    'UserPromptSubmit': [{'hooks': retired + long_chat + [retired_rules, kept]}],
    'PreToolUse': [{'matcher': '*', 'hooks': [retired[0], kept]}],
    'Stop': [{'hooks': long_chat + [kept]}],
    'PreCompact': [{'matcher': 'auto', 'hooks': long_chat + [kept]}]
}}))
path.chmod(0o600)
PY

# An older install wrote a pacer-rule block into harness instruction files. Seed one
# here with lines around it, so a run proves the block goes and the rest stays (VSTA-378).
for file in .gemini/GEMINI.md .claude/CLAUDE.md .codex/AGENTS.md; do
  mkdir -p "$(dirname "$TEST_HOME/$file")"
  cat > "$TEST_HOME/$file" <<'MD'
line kept above
<!-- vstack:pacer-rule:begin (written by vstack install from skills/valentin-mode/references/pacer-rule.md; never edit here) -->
# The pacer rule

Retired text that must not survive an install.
<!-- vstack:pacer-rule:end -->
line kept below
MD
done

for run in 1 2; do
  env HOME="$TEST_HOME" VSTACK_INSTALL_ANYWHERE=1 VSTACK_DIR="$TEST_HOME/.local/share/vstack" "$ROOT/install"
  for dest in "${dests[@]}"; do
    skill="$TEST_HOME/$dest/valentin-mode"
    [ -d "$skill" ]
    [ "$(readlink -f "$skill/no-bare-ids.py")" = "$ROOT/hooks/no-bare-ids.py" ]
    [ ! -e "$skill/context.py" ]
    grep -q 'hooks/run-hook' "$skill/SKILL.md"
    for name in "${retired_skills[@]}"; do
      [ ! -e "$TEST_HOME/$dest/$name" ] && [ ! -L "$TEST_HOME/$dest/$name" ]
    done
  done
  for hook in "$ROOT"/hooks/*; do
    [ -f "$hook" ] || continue
    [ "$(readlink -f "$TEST_HOME/.claude/hooks/$(basename "$hook")")" = "$hook" ]
  done
  for name in "${retired_hooks[@]}"; do
    [ ! -L "$TEST_HOME/.claude/hooks/$name" ]
    [ ! -L "$TEST_HOME/.local/bin/$name" ]
  done
  for name in vps-tidy worker-shims failed-handover; do
    [ ! -L "$TEST_HOME/.local/bin/$name" ]
  done
  [ "$(cat "$TEST_HOME/.claude/hooks/user-hook.py")" = 'user hook' ]
  for name in ci-key-set yeo-key-set yeo-key-refresh sc2-upload repo-tidy vps-state ship-ready-check vstack-feedback excalidraw-share host-tidy agent-loop board-check board-pulse agent-events context-audit; do
    [ -x "$TEST_HOME/.local/bin/$name" ]
  done
  [ "$(readlink -f "$TEST_HOME/.local/bin/agent-events")" = "$ROOT/scripts/agent-events" ]
  [ ! -e "$TEST_HOME/systemctl-called" ]
  [ -x "$TEST_HOME/.claude/skills/hypertask-work/lease" ]
  # The two paths /usr/bin/gh prints in a budget warning must resolve after an install (VSTA-382).
  [ -s "$TEST_HOME/.local/share/vstack/tools/gh-wrapper/USING-GITHUB.md" ]
  [ -x "$TEST_HOME/.local/share/vstack/tools/gh-wrapper/wait-checks" ]
  for path in .local/bin/board-reconcile .claude/skills/hypertask-work/reconcile \
    .config/systemd/user/board-reconcile.timer .config/systemd/user/board-reconcile.service \
    .config/systemd/user/timers.target.wants/board-reconcile.timer; do
    [ ! -e "$TEST_HOME/$path" ] && [ ! -L "$TEST_HOME/$path" ]
  done
  [ "$(readlink -f "$TEST_HOME/.agents/playbooks/fast-shipping.md")" = "$ROOT/playbooks/fast-shipping.md" ]
  [ -e "$TEST_HOME/.claude/skills/hypertask-work/labels.py" ]
  [ -e "$TEST_HOME/.config/systemd/user/vstack-update.timer" ]
  for unit in vps-tidy; do
    [ -e "$TEST_HOME/.config/systemd/user/$unit.service" ]
    [ -e "$TEST_HOME/.config/systemd/user/$unit.timer" ]
    [ ! -e "$TEST_HOME/.config/systemd/user/timers.target.wants/$unit.timer" ]
  done
  grep -q 'OnCalendar=\*-\*-\* 03:00:00' "$TEST_HOME/.config/systemd/user/vps-tidy.timer"
  python3 - "$TEST_HOME" <<'PY'
import json
from pathlib import Path
import sys
home = Path(sys.argv[1])
settings = home / '.claude/settings.json'
kept = {'type': 'command', 'command': 'echo unrelated', 'timeout': 7}
assert json.loads(settings.read_text()) == {'env': {'KEEP': 'yes'}, 'hooks': {
    'UserPromptSubmit': [{'hooks': [kept]}, {'hooks': [{
        'type': 'command',
        'command': '"$HOME/.local/share/vstack/hooks/run-hook" '
                   '"$HOME/.claude/hooks/harness-start.py" --harness claude --event prompt',
        'timeout': 5}]}],
    'PreToolUse': [{'matcher': '*', 'hooks': [kept]}],
    'Stop': [{'hooks': [kept]}],
    'PreCompact': [{'matcher': 'auto', 'hooks': [kept]}]
}}
assert settings.stat().st_mode & 0o777 == 0o600
agy = json.loads((home / '.gemini/config/hooks.json').read_text())['vstack-valentin-mode']
assert set(agy) == {'PreInvocation', 'PreToolUse', 'Stop'}
for event in ('PreInvocation', 'Stop'):
    assert agy[event]
    assert all('command' in handler and 'hooks' not in handler for handler in agy[event])
assert agy['PreToolUse']
for group in agy['PreToolUse']:
    assert group['matcher'] == ('run_command|edit_file|write_file|invoke_subagent|read_file')
    assert group['hooks']
    assert all('command' in handler for handler in group['hooks'])
assert 'pacer-guard.py" --harness agy' in agy['PreToolUse'][0]['hooks'][0]['command']
installed = (home / '.claude/skills/valentin-mode/SKILL.md').read_text()
assert "command: '\"$HOME/" in installed
try:
    import yaml
except ImportError:
    pass
else:
    front = yaml.safe_load(installed.split('---', 2)[1])
    assert front['hooks']['Stop'][0]['hooks'][0]['command'] == (
        '"$HOME/.local/share/vstack/hooks/run-hook" "$CLAUDE_PLUGIN_ROOT/no-bare-ids.py"')
assert 'no-bare-ids.py' in json.dumps(agy['Stop'])


def commands(groups):
    return [hook.get('command', '') for group in groups for hook in group.get('hooks', [])]


codex = json.loads((home / '.codex/hooks.json').read_text())
assert set(codex['hooks']) == {'PreToolUse', 'Stop', 'UserPromptSubmit'}
assert json.dumps(codex).count('pacer-guard.py') == 1
assert any('no-bare-ids.py" --harness codex' in command
           for command in commands(codex['hooks']['Stop']))
# All three runtimes carry the version-aware startup/update hook (VSTA-384).
assert any('harness-start.py" --harness codex --event prompt' in command
           for command in commands(codex['hooks']['UserPromptSubmit']))
assert any('harness-start.py" --harness agy --event start' in handler['command']
           for handler in agy['PreInvocation'])
claude_commands = commands(json.loads(settings.read_text())['hooks']['UserPromptSubmit'])
assert any('harness-start.py" --harness claude --event prompt' in command
           for command in claude_commands)
assert not any('rules-changed-hook' in command for command in claude_commands)
# The retired pacer-rule block is gone from every instruction file, and the lines
# that surrounded it are untouched (VSTA-378).
for name in ('.gemini/GEMINI.md', '.claude/CLAUDE.md', '.codex/AGENTS.md'):
    text = (home / name).read_text()
    assert 'pacer-rule' not in text, name
    assert 'must not survive an install' not in text, name
    assert text == 'line kept above\nline kept below\n', (name, text)
PY
  printf 'PASS install run %s: links, retirement, settings and timer\n' "$run"
done

# Keep real local copies; replace broken skill links safely.
rm "$TEST_HOME/.claude/skills/valentin-mode"
mkdir "$TEST_HOME/.claude/skills/valentin-mode"
printf 'keep this copy\n' > "$TEST_HOME/.claude/skills/valentin-mode/SKILL.md"
rm "$TEST_HOME/.pi/agent/skills/valentin-mode"
ln -s "$TEST_HOME/missing" "$TEST_HOME/.pi/agent/skills/valentin-mode"
env HOME="$TEST_HOME" VSTACK_INSTALL_ANYWHERE=1 VSTACK_DIR="$TEST_HOME/.local/share/vstack" "$ROOT/install"
copies=("$TEST_HOME"/.local/state/skill-dupes-*/.claude/skills/valentin-mode/SKILL.md)
[ "${#copies[@]}" -eq 1 ]
[ "$(cat "${copies[0]}")" = 'keep this copy' ]
[ -f "$TEST_HOME/.pi/agent/skills/valentin-mode/SKILL.md" ]
[ ! -e "$TEST_HOME/systemctl-called" ]
printf 'PASS local copy preserved and stale skill link replaced\n'
