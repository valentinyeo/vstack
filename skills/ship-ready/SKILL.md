---
name: ship-ready
description: Set up a repo for fast or protected shipping, fix any failing readiness check, and prove one timed release under 20 minutes. Use when Valentin invokes /ship-ready or when ship-ready-check reports missing items.
disable-model-invocation: true
---

# Ship ready

Choose by blast radius, not team size:

- **fast:** single-user tools with CI-gated release artifacts, such as Multi Bot Desktop and Android. Skip pull requests. Push small verified commits straight to `main`, auto-release on green CI under 20 minutes, and revert on break.
- **protected:** customer-facing apps with live data, auth, or billing, such as Hypertask. Keep pull requests, fast green CI, an independent cross-model verifier, and auto-merge. Move heavy suites to nightly.

## Setup

1. In the repo root, run `~/.local/bin/ship-ready-check`.
2. Fix every failing check:
   - Set `.ship-lane` to `fast` or `protected`. Ask Valentin once only if blast radius is unclear; recommend the safer lane.
   - Get your own board login via `/hypertask`, `references/identity.md`. Never use Valentin's login.
   - Trim GitHub-hosted CI so release/checks and their dependencies complete under 20 minutes. Move heavy suites to nightly. Never run builds or tests on the shared VPS or use self-hosted runners.
   - Add a real user-driving verification skill via pstack's `/create-verification-skill`: a `SKILL.md` under `.claude/skills/verify*/` or `.agents/skills/verify*/` with frontmatter and the steps that prove the shipped feature works. Unit tests in CI alone no longer satisfy `verify`. A pure docs or config repo adds `.verify-exempt` with one line saying why nothing can be driven.
   - Keep your own board current from your own chat, with no shared board daemon: `~/.local/bin/agent-loop start --name board --session <your chat id> --every 5m --cooldown 300 --check "$HOME/.local/bin/board-check --board <id> --label <name> --token-file <your agent token>" --prompt "Work the <board> board: pick the oldest stale card."`
   - `board-check` reports a stale Doing card, a review waiting on nobody, or an unstarted Todo card, and exits 0 only then. Exit 1 means the board is clean and the loop stays quiet; exit 2 means the board could not be read and nothing wakes. It never writes to the board and needs no board id built in.
   - Update vstack with `~/.local/share/vstack/install` from its canonical checkout, never a worktree against the real HOME. Confirm `plan-pick`, `vps-state`, `agent-loop` and `board-check` are executable.
   - In a `protected` repo, confirm the cross-model verifier tooling is installed: `pick-verifier-model` or `run-verifier` in the repo's `scripts/`, or in `~/.local/share/vstack/scripts/`.
3. Re-run `~/.local/bin/ship-ready-check` until all five checks pass. It is local and safe to repeat; passing means setup is present, not that a release was measured.
4. Prove one timed release. Measure from the shipping push until the released artifact is available, including CI and any waiting. It must take under 20 minutes. Report the elapsed minutes and run/release link in `/pospeak` style. If it exceeds 20 minutes, fix the slow path and repeat; do not claim readiness from configuration alone.
