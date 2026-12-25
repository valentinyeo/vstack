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
Loop exploration runs the real tick, wake, alert and removal code against in-memory files, units and clock.
It diffs every tick against an independent model of the same rules, so any divergence names its own counterexample.
Each state is explored against exit codes 0, 1 and 2 and a check timeout, an idle and a busy chat, a sending chat that accepts or fails the message, and dry-run on and off.
The bounded state is `--once` on or off, cooldowns 0 and 12, error thresholds 0, 1 and 2, strikes 0, 1 and 2, a silent window off or 6s, silence below, at and above that window, and whether the last activity was a wake, an alert or only the arming time. Cooldown 12 outlasts the 6s window, so a blocked staleness wake is reachable too.
State files written before the watchdog shipped are explored separately, with only `last_wake_at` present at ages below, at and far above the 6h default.
Invariants the model asserts by name:

- A busy chat is never woken and keeps its loop armed, except the once-only crash recovery below.
- Exit 1 never records a strike, and it wakes only when the silent window is on, silence has reached it, and the cooldown has passed.
- A crash or timeout below the threshold, with alerts disabled, or inside cooldown stays quiet and only records the strike and its detail.
- A crash or timeout that reaches the threshold wakes with `[agent-loop error]`, resets the strikes, sets `last_alert_at` and leaves `last_wake_at` untouched, so it never disarms a once-only loop.
- A stale loop wakes with `[agent-loop stale]` and resets its silence window through `last_alert_at`.
- An exit 0 recurring loop suppresses identical `last_wake_output` inside `max_silent` (or forever when `max_silent` is 0), and wakes again once `max_silent` elapses past its last activity (unless `--repeat` opts out or cooldown holds it).
- An exit 0 wake still removes a once-only loop even when sending fails or times out.
- A once-only loop whose wake is recorded is removed on the next tick without waking again, whatever the check returns.
- A dry tick never sends and never rewrites state.
- State with no timestamps at all gets its silence window initialized to now instead of firing immediately.

A first eligible once-only wake removes state and timer, even when sending fails.
Guard exploration runs the real hook entry point for Claude, Codex and Antigravity payloads.
Every ordered sequence of zero, one or two env/timeout/nice/sudo/bash wrappers is explored.
Each sequence encloses pytest, cargo test, vercel build and inline Python importing unittest.
Require deny decisions for every combination; the banned commands are strings, never executed.
These are bounded safety claims, not a proof for arbitrary shell syntax, parallel ticks or clock skew.
A failure reports a counterexample; fix the source or model and rerun before shipping.
When source paths or behavior change, run /maintain-formal-verification-skill to update this skill.
