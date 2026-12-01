---
name: responsive-mode
description: Keep an owner chat fast and unblocked when Valentin messages it by running workers and check watches detached.
disable-model-invocation: true
---

# Responsive mode

- Answer Valentin within seconds. Never hold the turn waiting on workers, builds, or CI.
- Launch long workers and GitHub CI watchers detached via `systemd-run --user --no-block`, with a wake-up ping back to this chat using `multibot sessions send <chat-id> ...` when they finish or need attention.
- Never use bare `setsid ... &` inside a subshell: the command runner tears down its child cgroup on exit and kills the work.
- Offload multi-file edits, reviews, and waits to workers. Keep each worker slice to one ticket and `<=10m` of edits.
- Report status in one plain line and end the turn with zero open background jobs in the chat. Never leave built-in background tasks or timers open across turns; input must stay unlocked.
