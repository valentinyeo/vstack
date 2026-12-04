---
name: verify-formal
description: Exhaustively explore bounded vstack loop transitions and cross-harness guard decisions before shipping changes to either state machine.
---

# Verify vstack invariants

Run from the checkout root before shipping loop or shell-guard changes.
Read `scripts/agent-loop`, `hooks/pacer-guard.py` and `hooks/verification_skill_guard.py` when changing the model.
Run `python3 hooks/verification_skill_guard.py --self-test` for skipped skills, verified-code drift, unmapped UI and Done/reply interception.
Run `python3 .claude/skills/verify-formal/check-invariants.py`.
Require exit 0 and a `PASS` line naming both explored state counts.
The checker uses only the Python standard library and performs no external commands.
Loop exploration runs the real tick and removal code against in-memory files.
Its finite state is active/removed, cooldown age and whether a wake was recorded.
Cooldowns 0..2 and time advances 0..2 cover the equality boundary and repeated ticks.
Every reachable state explores idle/busy, exit codes 0/1/2, dry-run and send success/failure.
No non-zero check or busy chat may wake; no second wake may occur inside cooldown.
A first eligible once-only wake removes state and timer, even when sending fails.
A recorded once-only wake also disarms after crash recovery without waking again.
Guard exploration runs the real hook entry point for Claude, Codex and Antigravity payloads.
Every ordered sequence of zero, one or two env/timeout/nice/sudo/bash wrappers is explored.
Each sequence encloses pytest, cargo test, vercel build and inline Python importing unittest.
Require deny decisions for every combination; the banned commands are strings, never executed.
These are bounded safety claims, not a proof for arbitrary shell syntax or parallel ticks.
A failure reports a counterexample; fix the source or model and rerun before shipping.
When source paths or behavior change, run /maintain-formal-verification-skill to update this skill.
