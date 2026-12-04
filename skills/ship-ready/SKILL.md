---
name: ship-ready
description: Set up a repo for fast, fast-pr or protected shipping, fix any failing readiness check, and prove one timed release under 20 minutes. Use when Valentin invokes /ship-ready or when ship-ready-check reports missing items.
disable-model-invocation: true
---

# Ship ready

Choose by blast radius, not team size:

- **fast:** non-compiled single-user tools with CI-gated release artifacts. Skip pull requests. Push small verified commits straight to `main`, auto-release on green CI under 20 minutes, and revert on break.
- **fast-pr:** compiled single-user tools that run parallel workers with no local builds, such as Multi Bot Desktop, Postbox, and Multiprompt Android. Keep small one-ticket worker pull requests against a branch-protected `main`, with required GitHub-hosted status checks on the exact head so `--auto` can never land red code. Watch checks green with `--no-fail-fast` under 20 minutes, arm `gh pr merge --squash --auto`, read the PR back as `MERGED`, wait for the auto-release under 20 minutes, and post live proof on the ticket before closing. Skip the mandatory second-AI pre-merge verifier.
- **protected:** customer-facing apps with live data, auth, or billing, such as Hypertask. Keep pull requests, fast green CI, an independent cross-model verifier, and auto-merge. Move heavy suites to nightly.

## Setup

1. In the repo root, run `~/.local/bin/ship-ready-check --audit-context`.
2. Fix every failing check:
   - Run `~/.local/bin/context-audit` to inventory repo instructions, rules, and skills; move mechanically enforceable prose into CI, lints, or tests, prune dead prose, and prove any remaining non-trivial instruction set earns its context window with a pre-registered blinded 3-condition ablation (full vs domain-only vs minimal root, transcript leak audit, separate judge) before keeping it.
   - Set `.ship-lane` to `fast`, `fast-pr` or `protected`. Ask Valentin once only if blast radius is unclear; recommend the safer lane.
   - In a `fast-pr` repo, protect `main` and require the GitHub-hosted check names as required status checks on the exact head. `gh pr merge --squash --auto` is armed only behind that protection, because it lands whatever head is ready.
   - Get your own board login via `/hypertask`, `references/identity.md`. Never use Valentin's login.
   - Trim GitHub-hosted CI so release/checks and their dependencies complete under 20 minutes. Move heavy suites to nightly. Never run builds or tests on the shared VPS or use self-hosted runners. A `fast-pr` repo runs the same checks on `pull_request` and `push`, or on `release`.
   - Add a real user-driving verification skill via pstack's `/create-verification-skill`: a `SKILL.md` under `.claude/skills/verify*/` or `.agents/skills/verify*/` with frontmatter and the steps that prove the shipped feature works. Unit tests in CI alone no longer satisfy `verify`. A pure docs or config repo adds `.verify-exempt` with one line saying why nothing can be driven.
   - Add formal proof via pstack's `/create-formal-verification-skill` under `.claude/skills/*formal*/` or `.agents/skills/*formal*/`. If no concurrency, state-machine, parser, protocol, auth, billing or unsafe-code invariant applies, add `.formal-verify-exempt` with a one-line reason of at least 10 characters.
   - `formal-verify` is mandatory: supply the formal skill or a reasoned `.formal-verify-exempt`. Hooks require active session use of existing verification skills and block unmapped UI or verified-code drift until maintained or rerun on the current HEAD tree, including refactors and optimizations.
   - Both verification skills need nonempty `name` and `description`, at least 10 nonempty body lines, and no `disable-model-invocation: true`. Broken repo paths in `SKILL.md` or `features/*.md` fail readiness; repair them with `/maintain-verification-skill` or `/maintain-formal-verification-skill` before shipping.
   - Keep your own board current from your own chat, with no shared board daemon: `~/.local/bin/agent-loop start --name board --session <your chat id> --every 5m --cooldown 300 --check "$HOME/.local/bin/board-check --board <id> --label <name> --token-file <your agent token>" --prompt "Work the <board> board: pick the oldest stale card."`
   - `board-check` reports a stale Doing card, a review waiting on nobody, or an unstarted Todo card, and exits 0 only then. Exit 1 means the board is clean and the loop stays quiet; exit 2 means the board could not be read and nothing wakes. It never writes to the board and needs no board id built in.
   - Update vstack with `~/.local/share/vstack/install` from its canonical checkout, never a worktree against the real HOME. Confirm `plan-pick`, `vps-state`, `agent-loop` and `board-check` are executable.
   - In a `protected` repo, confirm the cross-model verifier tooling is installed: `pick-verifier-model` or `run-verifier` in the repo's `scripts/`, or in `~/.local/share/vstack/scripts/`.
3. Re-run `~/.local/bin/ship-ready-check --audit-context` until all six checks and the context audit pass. It is local and safe to repeat; passing means setup is present, not that a release was measured.
4. Prove one timed release. Measure from the shipping push until the released artifact is available, including CI and any waiting. It must take under 20 minutes. Report the elapsed minutes and run/release link in `/pospeak` style. If it exceeds 20 minutes, fix the slow path and repeat; do not claim readiness from configuration alone.
