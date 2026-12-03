# vstack

Valentin's personal delta on top of [pstack](https://github.com/cursor/plugins/tree/main/pstack).
Pstack owns the work loop, reviews and shipping. Vstack adds personal voice,
Hypertask integration and shared-server tools.

## Contents

- **Writing and presentation:** unjargon, pospeak, report-page, web-writing,
  zinsser-english-style, schneider-deutsch-stil, ptacek-copyedit and excalidraw.
- **Setup:** design-lead-setup, ratstack-transition and join-slack.
- **Personal rules:** valentin-mode, with one Stop hook for clear ticket links.
- **Hypertask:** own login, tickets, plain comments, boards, views and ticket-lint.
  `hypertask-work` keeps standalone leases, session login and label helpers.
- **Tools and hooks:** cloud-agent, repo-tidy, vps-state and vstack-feedback, plus
  hooks guarding links, build place, secrets and worker visibility.

## Install

From the shared checkout at `~/.local/share/vstack`:

```sh
./install
```

It links skills for Claude Code, Codex, Cursor, Pi, shared agents and Antigravity.
Never install a worktree into a real HOME; a scratch install needs
`VSTACK_INSTALL_ANYWHERE=1`.

## Board ownership

Each owner runs `board-check` from its own `agent-loop`, with its board, label and
agent token. No central board daemon.

```sh
board-check --board <board-id> --label '<owner-label>' --token-file <agent-token-file>
agent-loop start --name my-board --session <multibot-session-id> --every 5m \
  --check "board-check --board <board-id> --label '<owner-label>' --token-file <agent-token-file>" \
  --prompt 'Check my board and continue the work.'
```

`board-check` is read-only: exit 0 wakes the owner, 1 finds no work, 2 cannot read
the board. The owner moves its own cards. Pstack owns loops, and vstack ships only
the thin `agent-loop` primitive. A PR check reads cached REST, never GraphQL:

```sh
gh api repos/<owner>/<repo>/pulls/412 --jq .state | grep -qx closed
```

## Checks

```sh
timeout 60 python3 scripts/check-hook-paths --repo .
timeout 60 python3 scripts/skill-validate.py
for h in hooks/*.py; do echo "== $h"; timeout 60 python3 "$h" --self-test; done
timeout 300 python3 -m unittest discover -s tests
timeout 180 bash tests/install.sh
```

CI runs these on GitHub-hosted runners only, never on this VPS. Scratch install
journeys live in `.claude/skills/verify-vstack/`; the user-driving check is
`.agents/skills/verify/SKILL.md`, and server facts live in `docs/servers.md`.
