---
name: vps-state
description: >-
  Ask this shared VPS if it can take another chat, worker, build or test run right now, and see what this session can clean up. Use before starting any chat, worker, build or test run, and for housekeeping.
---

# vps-state

Run `"$HOME/.local/bin/vps-state"` before starting a chat, worker, build or test, and when the host feels slow. Always use the full path; Claude Code's PATH may omit ~/.local/bin.

In your own launcher, run `"$HOME/.local/bin/vps-state" --can-launch worker` or `"$HOME/.local/bin/vps-state" --can-launch chat`. No central enforcer does this for you.

- ADD, exit 0: start within the room line's cap.
- CAREFUL, exit 1: start one, then check again.
- HOLD, exit 2: start nothing new. Report the reason, finish existing work and clean your own scratch files. Recheck in 10 minutes.
- Exit 3: a probe failed. Never treat unknown as ADD.

Worker capacity depends on CPU, IO and memory; chat capacity on memory first. Read the reason line, not just free RAM. The room line reserves 24G.

At 85% disk use, CAREFUL names `repo-tidy --prune-caches --project .`. The warning alone never means HOLD; lower free-space limits can. Limits scale down on disks smaller than 400G.

The last section reports cleanup candidates; it deletes nothing. Clean only what this session made. Never touch another session's files, worktrees or /tmp entries.
