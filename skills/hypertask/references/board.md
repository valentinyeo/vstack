# Boards, columns and leases

## Columns

Use the name the board shows. Never invent a column.

Software Factory board 2060:

| Column | What it means |
|---|---|
| Verification Backlog | A verification ticket with the `verification` label, not started. |
| Todo | Ready, nobody on it. |
| Doing (or Building) | A live worker is on it. |
| Checks | A PR is open and its checks run, fail or are missing. |
| AI Review (or Verifier) | Checks are green, and a verifier or merge comes next. |
| Valentin Review | His call. Only he moves a ticket out. |
| Done | A merged PR with a PASS verdict on its head, or live proof. |

Board 15 (Hypertask product) uses Backlog, In Progress, AI Review and QA, and keeps its own protected columns; it has no Done column, so a finished card lands in No Flag (VSTA-267). Any other board keeps its own columns; the reconcile reads them.

Ticket keys carry the board prefix: `VSTA-` on 13556, `SOFT-` on 2060, `HTPR-` on 15.

## True column

Move the ticket the moment its stage moves. The PR outranks a live worker.

- worker starts -> Doing or Building
- PR opened -> Checks
- checks green -> AI Review or Verifier
- merged with PASS on the head -> Done, unless a PR linked to the same ticket was opened after that merge and is still open: the newer PR is the work in flight (a redo after a revert), so the card follows its stage, Checks or AI Review
- merged without PASS -> Todo, a rule break the owner must verify
- a merged PR that a later merged revert names (a `Revert "..."` title or a `Reverts owner/repo#n` line) never counts as shipped
- open PR checks red or missing, no push, check run or comment for an hour, no live worker -> Todo, and it stays there until the PR moves again. The root audits every hour, and an owner with nothing new by the first tick is stuck (pstack `autopilot-full` step 6)

A merged PR is evidence only when it merged after the card entered the column it is in now. A card parked or reopened behind an older merge keeps its column, and a card already in review stays there: an old merge is history, never a promotion, and never a demotion. Open PRs and live workers read the same as before.

A verifier PASS runs before the merge, so no card waits for live proof after one (pstack `shipping.md` step 1). Board 15 follows the same stage rules: a merged PR with PASS plans No Flag, a merged PR without PASS plans Backlog, and QA is no longer a post-merge hold.

A ticket waiting on Valentin, or blocked by a card whose own work is in flight (a live worker or an open PR), stays where it is, and the plan line names that blocker. A blocker that is Done or idle holds nothing: the card follows the idle rules. The links come from the board read itself (`blockingTasks`), never from a read per card. Never move a ticket into Valentin Review. Other boards keep their own columns; use the name the board shows, including the `Building` and `Verifier` aliases.

Verification tickets carry the label `verification` and start in Verification Backlog. The reconcile moves a labelled ticket out of Todo into that column, and an unlabelled one back to Todo. An open or merged PR still outranks the label.

## Protected columns

Valentin Review, Done and Not now never move. On board 15 the protected columns are UX needed, UX Sign-off, Agent Blocked (Infra), Valentin Review, No Flag and every Flag column; QA is managed like review, so a merged PR there moves on to No Flag (with PASS) or Backlog (without PASS). On any board, a column the reconcile does not recognise stays put.

## Manual override

```bash
hypertask task move <ticket> --section "<name>"
```

A hand move is allowed when the board is wrong and the reconcile will not fix it in time. Say why in an agent-lane note. A hand move is also a gap in the reconcile: report it through `hypertask feedback`.

## Worker leases

A launch through the lease writes a lease; a plain agent launch writes none. Wrap the launch:

```bash
cd <worktree> || exit 1
skills/hypertask-work/lease "$KEY" run -- worker-command worker-arguments
```

The `cd` needs its `|| exit 1`: without it bash carries on in whatever directory it
started in. A run in a shared checkout is refused with exit 2 and one
`lease: refusing to run a worker in a shared checkout (<path> on <branch>); make a git
worktree on a branch first` line, before any lease is taken. A linked `git worktree` on
a feature branch starts normally; a directory outside git starts only when it holds
`brief.txt`.

A start on a board over its review-debt cap is refused the same way: exit 75 and one
`lease: <KEY> held: board <id> review debt <N> > <cap> (Checks + AI Review); ship or
review first` line, where the cap is `skills/hypertask-work/labels.py`'s `REVIEW_DEBT_CAPS` row for that board
(the cards in Checks and AI Review, every label). An urgent ticket and a card already
in a working column still start, and a board with no row is unchanged.

An already running worker:

```bash
skills/hypertask-work/lease "$KEY" watch --pid "$WORKER_PID" &
```

Manual lifecycle:

```bash
skills/hypertask-work/lease "$KEY" start --pid "$WORKER_PID"
skills/hypertask-work/lease "$KEY" beat --pid "$WORKER_PID"
skills/hypertask-work/lease "$KEY" end --pid "$WORKER_PID"
```

The lease records the worker PID and host and renews every minute. It lives in `~/.local/state/fleet/leases/<KEY>.json` with `pid`, `host`, `started` and `last_beat`. A live worker cannot replace another worker's lease.

On the way out the lease prints one line with the worker's own exit code: `lease: <KEY> worker exited 75: nothing ran, waiting for a lane`. `plan-pick --run` exits 75 when every lane is used up, so that line is the report, not a start. Do not hide it: a launch command ending in `| tail` gives bash `tail`'s 0, so the run reads as a success.

A worker is live when the lease is fresh and its PID exists, or when a live agent CLI process (`hax`, `pi`, `codex`, `cursor-agent`, `claude`, `opencode`, `gemini`) names the ticket in its arguments and is not under another worker's lease. A dead PID, a lease older than 15 minutes, a search, a grep or any other command that only reads the ticket is not a live worker.

The lease syncs the card when the worker starts and ends, and takes the ticket as this chat's agent when nobody is assigned to it. A ticket a person or another agent already holds is left alone. Use `reconcile --ticket <KEY>` for a read-only plan and add `--apply` to sync that card.

## One host reconciler

`board-reconcile.timer` runs `scripts/board-reconcile --apply` every three minutes.
No chat starts a board timer or daemon. The host holds one non-blocking lock in
`~/.local/state/board-reconcile/run.lock` and runs one pass per configured board
from `hypertask-work/reconcile`'s `BOARDS`, or the `--boards <csv>` override.
Apply requests `--limit 10` per board; board 15 keeps its existing five-move cap.
Worker lease start/end syncs remain immediate, scoped to their own ticket.

Run `board-reconcile` without `--apply` for plans and `WOULD WAKE` output only.
It makes no board writes, sends no messages and does not advance wake state.
New Todo, answered waits and red/missing PR checks idle over an hour without a
live worker wake their labelled chat. A label holding five active cards receives
no new non-urgent Todo wake. Urgent Todo, answered waits and idle-red PRs bypass
that cap. Atomic state in `~/.local/state/board-reconcile/state.json` prevents
unchanged edges waking twice. Delivery failures are logged, not retried each tick.

Use agent tokens only. Boards 13556/2060 default to the Vstack Maintainer session
token; board 15 uses HT Product Lead. `--token-file`, `HT_BOARD_<id>_TOKEN_FILE`
and `HT_TOKEN` can override them. A missing or non-agent token skips the board;
the reconciler never falls back to Valentin's personal CLI login.

`install` also enables `vps-tidy.timer` for nightly `host-tidy --apply` at 03:00.
The host cleaner removes only stale current-user `/tmp` entries, never git
worktrees, active files or runtime directories. It replaces the retired
`vps-tidy` skill. Docker pruning requires an explicit `--docker` flag.
