---
name: repo-tidy
description: >-
  Remove git worktrees and branches whose work already shipped, across many repos at once, with gates that protect uncommitted, unpushed and in-use work. Use after a merge your session made, or when dead worktrees fill the disk.
---

# repo-tidy

Dry run by default. Read each hold before using `--apply`.

After your merge, run from outside the finished worktree:

```sh
"$HOME/.local/bin/repo-tidy" --apply --mine "<main checkout>" --branch "<merged branch>"
```

On a new project, use `"$HOME/.local/bin/repo-tidy" --project .` to inspect that project's registered worktrees, orphan worktrees and sibling clones. Add `--apply` to remove eligible copies. The main checkout and other projects stay. `--mine` never reaches other chats' copies.

Use `"$HOME/.local/bin/repo-tidy" --all` to inspect every repo; apply across repos only when intended. No timer sweeps other chats' work. Retry held items on your next loop tick.

## Keep every gate

- Shipped: the tip is in the base, a merged PR carries that exact commit, or its PR closed unmerged over 14 days ago and the commit is remote.
- Clean: no tracked edits, untracked files or irreplaceable ignored files. Rebuildable output may go; .env files and scratch notes block removal.
- Idle: no process cwd or open file, tmux pane, lease, or file touched in two hours. More than 200,000 files holds the folder because idleness cannot be proved.
- Restorable: a detached commit must exist on a remote ref.

Branches stay while checked out, unpushed or attached to an open PR. Remote deletion requires the tip in the base or an exact merged PR head. Protected and default branches stay. Skip repos mid-merge or mid-rebase. Preserve vcc evidence and worktrees outside the projects root. Leave the removal cap on.

Read each item's reason in the output. `--quick` is read-only local git: no fetch, GitHub call or log. It can miss squash merges; use the gated apply run for those.
