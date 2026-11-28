# vstack

Valentin's personal delta on top of [pstack](https://github.com/cursor/plugins/tree/main/pstack).
Pstack owns the work loop, planning, reviews, shipping and verification. Vstack
adds personal voice, Hypertask integration and a few shared-server tools.

## What remains

- **Writing and presentation:** unjargon, pospeak, report-page, web-writing,
  zinsser-english-style, schneider-deutsch-stil, ptacek-copyedit and excalidraw.
- **Design and setup:** design-lead-setup, ratstack-transition and join-slack.
- **Personal rules:** valentin-mode, with one Stop hook for clear ticket links.
  Owner chats may edit one file directly; multi-file work uses `plan-pick --run`.
- **Hypertask:** own login, tickets, plain comments, boards, views and ticket-lint.
  `hypertask-work` retains reconcile, worker leases, session login and aliases
  until the next migration. Its helpers no longer import retired skills.
- **Tools:** cloud-agent, long-chat, repo-tidy, vps-state and vstack-feedback.
- **Hooks:** run-hook, no-bare-ids, harness-start, long-chat and pacer-guard.
  The guard blocks heavy local builds/tests, not source edits or lightweight tools.

Antigravity gets only startup context and the ticket-link Stop check, with no
PreToolUse hooks. Codex gets only the heavy-build guard. Pi keeps its mode startup
extension. Long-chat retains its handover checks without another mode detector.

## Install

The shared checkout is `~/.local/share/vstack`. From that checkout:

```sh
./install
```

Installation links skills for Claude Code, Codex, Cursor, Pi, shared agents and
Antigravity. Hook commands use `run-hook`, which warns and fails open if a script
is missing. Existing real skill folders are preserved in
`~/.local/state/skill-dupes-<epoch>/`.

Re-running install removes retired skill and hook links and unregisters their old
Claude hooks, preserving unrelated settings. It replaces the owned Antigravity
fragment and merges the Codex guard without duplicating it. The
`vstack-update.timer` keeps the shared checkout current. `VSTACK_DIR` can name a
shared checkout elsewhere.

Never install a worktree into your real HOME. Scratch installation requires both
`VSTACK_INSTALL_ANYWHERE=1` and a throwaway HOME.

## Checks

```sh
timeout 60 python3 scripts/check-hook-paths --repo .
timeout 60 python3 scripts/skill-validate.py
for h in hooks/*.py; do echo "== $h"; timeout 60 python3 "$h" --self-test; done
timeout 300 python3 -m unittest discover -s tests
timeout 180 bash tests/install.sh
```

CI runs these checks on GitHub-hosted runners. Independent verification uses
`pstack-sources.yml`, `pick-verifier-model`, `run-verifier` and the shared verdict
reader. PRs identify their author with `Author model: <family>/<model>`.

Scratch-install journeys live in `.claude/skills/verify-vstack/`; the retained
reconcile model is checked by `.claude/skills/verify-reconcile-formal/`.
Server facts live in `docs/servers.md` and `config/servers.json`.
