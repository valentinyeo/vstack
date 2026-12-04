---
name: verify-vstack
description: Check scratch-HOME install wiring and a headless /valentin-mode chat on GitHub-hosted CI.
---

# Verify vstack

```sh
.claude/skills/verify-vstack/run --checkout DIR --base REF
.claude/skills/verify-vstack/run --wiring FILE
```

Doctor checks installed hooks; Drive reads the chat's debug log. Attach `verdict.txt`
from `~/.local/state/verify-vstack/<run-id>/`. See [hook-wiring.md](features/hook-wiring.md).

Gotchas: never install a worktree into real HOME; retired hooks must be unregistered.
Missing credentials mean `DRIVE SKIP`, never PASS. Keep evidence; remove only your scratch HOME.
