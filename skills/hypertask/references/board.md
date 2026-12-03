# Boards, columns and leases

## Columns

Read the board's columns; never invent one. Ticket prefixes are `VSTA-` on 13556, `SOFT-` on 2060 and `HTPR-` on 15.

Board 2060 uses Verification Backlog, Todo, Doing or Building, Checks, AI Review or Verifier, Valentin Review and Done. Board 15 uses Backlog, In Progress, AI Review and QA; finished work lands in No Flag, not Done.

## True column

The owner moves the ticket as its stage changes. A PR outranks a worker:

- Worker starts: Doing or Building.
- PR opens: Checks.
- Checks green: AI Review or Verifier.
- Merged with PASS on that head: Done, or No Flag on board 15.
- Merged without PASS: Todo, or Backlog on board 15. Verify the rule break.
- Open PR with red or missing checks, no activity for an hour and no worker: Todo until activity resumes. Audit hourly.

A newer open PR after a merge determines the stage. A reverted merge does not count as shipped. An older merge cannot promote or demote a card parked, reopened or already in review. Merge evidence must postdate entry into the current column. PASS precedes merge; do not add a post-merge proof hold.

Waiting on Valentin, or on a blocker with a live worker or open PR, keeps the card in place. Name the blocker. Done or idle blockers hold nothing; read `blockingTasks` from the board response, not per-card requests.

Tickets labelled `verification` start in Verification Backlog rather than Todo. Unlabelled tickets return to Todo. Open or merged PRs outrank that label.

## Protected columns

Never move cards out of Valentin Review, Done or Not now, or into Valentin Review. On board 15 also preserve UX needed, UX Sign-off, Agent Blocked (Infra), No Flag and every Flag column. QA follows review rules. Leave unfamiliar columns alone until the owner checks their meaning.

Move with `hypertask task move <ticket> --section "<name>"`. Explain the move in an agent-lane note. Report tool gaps through `hypertask feedback`.

## Worker leases

Wrap the worker launch:

```sh
cd <worktree> || exit 1
skills/hypertask-work/lease "$KEY" run -- worker-command worker-arguments
```

The directory guard prevents a failed cd from launching in the shared checkout. Shared checkouts are refused with exit 2. Use a linked worktree on a feature branch; outside git, the directory must hold brief.txt.

For an existing worker, use `skills/hypertask-work/lease "$KEY" watch --pid "$WORKER_PID"`. Manual lifecycle commands are `start`, `beat` and `end`, each with that PID.

Leases record PID, host, start and heartbeat in `~/.local/state/fleet/leases/<KEY>.json`, renewing each minute. A worker cannot replace a live lease. Fresh means no older than 15 minutes with an existing PID. An unleased live agent CLI naming the ticket also counts; searches and read-only commands do not.

Preserve the worker's exit status. Exit 75 from plan-pick means no lane ran; piping through tail hides that failure.

The owner checks work limits and review debt, assigns the ticket, and moves it at worker start and end. A lease never reads, assigns or moves tickets, gates on board state, or starts board sync. Leave another holder's ticket alone.
