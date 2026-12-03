---
name: verify-vstack
description: >-
  Prove a vstack change keeps every chat working: install into a scratch HOME, run
  Doctor over hook wiring and skill links, then start one headless chat that loads
  /valentin-mode. Use on any change to hooks/, install or skill hooks, and as the
  proof on such a PR.
---

# Verify vstack

PR #278 deleted three hooks chats were still wired to and killed sessions. Treat
the install and its hook wiring as the app, and the chat as the user.

## Launch

```sh
.claude/skills/verify-vstack/run --checkout DIR --base REF
.claude/skills/verify-vstack/run --wiring FILE   # stand-in for live global settings
```

`run` makes a scratch HOME in `/tmp/vstack-verify-home.*`, seeds its `settings.json`
from the live global hook wiring filtered to hooks this repo owns, installs there,
then runs Doctor, Drive and grade. Never run the real install from a worktree.

## Doctor

Each check prints `CHECK <name> PASS|FAIL`, then one `DOCTOR PASS|FAIL`. A pass
means every hook registered at base still ships or is retired by install, and every
command names a file in the scratch HOME. A fail-open entry for a missing hook is a
wiring failure. See [hook-wiring.md](features/hook-wiring.md).

## Drive

Drive starts one headless chat at `HEAD`, prompts `/valentin-mode`, and reads the
harness debug log, never the chat's words. It passes when the chat exits 0 and no
hook line reports a non-zero status. Without Claude credentials it writes
`DRIVE SKIP <reason>`, and a skip is never a pass. Attach `verdict.txt` from
`~/.local/state/verify-vstack/<run-id>/` to the PR.

## Gotchas

- A retired hook must be unregistered by install, not kept as a dead reference.
- `hypertask-work` is linked without a `SKILL.md` on purpose.
- `run` removes only its own scratch HOME, never the evidence.
