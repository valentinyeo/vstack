# vstack

Valentin's personal delta on top of [pstack](https://github.com/cursor/plugins/tree/main/pstack).
Pstack owns the work loop, planning, reviews, shipping and verification. Vstack
adds personal voice, Hypertask integration and a few shared-server tools.

## What remains

- **Writing and presentation:** unjargon, pospeak, report-page, web-writing,
  zinsser-english-style, schneider-deutsch-stil, ptacek-copyedit and excalidraw.
- **Design and setup:** design-lead-setup, ratstack-transition and join-slack.
- **Personal rules:** valentin-mode, with one Stop hook for clear ticket links.
  Owner chats may edit one file directly; multi-file work uses `plan-pick --run`.
- **Hypertask:** own login, tickets, plain comments, boards, views and ticket-lint.
  `hypertask-work` retains reconcile, worker leases, session login and aliases
  until the next migration. Its helpers no longer import retired skills.
- **Tools:** cloud-agent, repo-tidy, vps-state and vstack-feedback.
  `/long-chat` is a manual handover skill.
- **Hooks:** run-hook, no-bare-ids, harness-start and pacer-guard.
  Local tests and builds are not allowed on this shared VPS; use GitHub-hosted
  CI runners only. Repo-local instructions never override this rule. Source edits
  and lightweight tools remain allowed.

Antigravity gets startup context (`PreInvocation`), the local build/test guard
(`PreToolUse`) and the ticket/link check (`Stop`). Codex gets the local build/test
guard (`PreToolUse`). Pi keeps its mode startup extension. Long chats compact
normally; `/long-chat` runs manual handover only when asked.

## Install

The shared checkout is `~/.local/share/vstack`. From that checkout:

```sh
./install
```

Installation links skills for Claude Code, Codex, Cursor, Pi, shared agents and
Antigravity. Hook commands use `run-hook`, which warns and fails open if a script
is missing. Existing real skill folders are preserved in
`~/.local/state/skill-dupes-<epoch>/`.

Re-running install removes retired skill and hook links and unregisters their old
Claude hooks, preserving unrelated settings. It replaces the owned Antigravity
fragment and merges the Codex guard without duplicating it. The
`vstack-update.timer` keeps the shared checkout current. `VSTACK_DIR` can name a
shared checkout elsewhere.

Never install a worktree into your real HOME. Scratch installation requires both
`VSTACK_INSTALL_ANYWHERE=1` and a throwaway HOME.

## Host timers

Install writes and enables two user timers, once per host. Do not start board
sync loops or cleanup daemons from individual chats.

- `board-reconcile.timer` runs `scripts/board-reconcile --apply` every three
  minutes. One lock covers the host; each configured board is read in one pass
  through `skills/hypertask-work/reconcile`, with at most ten moves requested per
  board (board 15 retains its five-move safety cap).
- `vps-tidy.timer` runs `scripts/host-tidy --apply` daily at 03:00, with up to ten
  minutes of jitter. It removes only current-user `/tmp` entries older than three
  days, including their contents. Git repositories, worktrees, open files,
  symlinks, sockets and runtime directories stay. Docker cleanup is opt-in via
  `host-tidy --apply --docker`, never enabled by the timer.

Both commands are linked into `~/.local/bin` and default to dry-run. Preview with
`board-reconcile --boards 13556,2060` or `host-tidy --max-age-days 3`. Add `--apply`
to act. Scratch installs write units without enabling them. Unit files respect
`XDG_CONFIG_HOME`; `--write-units --dir <checkout> --no-enable` only writes files.

The reconciler uses agent tokens, never the personal CLI login. Boards 13556 and
2060 default to `~/.config/hypertask-agents/credentials/sessions/vstack-maintainer-agent-token`;
board 15 defaults to `ht-product-lead-agent-token` in that folder. Override with
`--token-file`, `HT_BOARD_<id>_TOKEN_FILE`, or `HT_TOKEN`, in that order. Missing or
non-agent tokens skip the board. The existing board-15 membership guard remains.

Wakes fire only for new Todo, answered-wait or idle-red PR edges. Each chat may
hold five Doing/Checks/AI Review cards across the boards read in the pass before
non-urgent Todo wakes stop; urgent Todo, answers and idle-red PRs bypass that cap.
A live Multibot chat (`multibotd sessions list`, any provider but Shell) is woken
with `multibotd sessions send`, and wins over a legacy Multiprompt tab of the same
name (`chat-names.json` plus `agent-host/*.config.json`, woken with `mp-send`).
A working Multibot chat is never interrupted: its edge stays open until it is idle.
Missing targets and delivery failures are logged without blocking other chats.
State is atomically saved in `~/.local/state/board-reconcile/state.json` before
delivery, so unchanged edges are not retried, even after failed delivery. Dry runs
never consume wake edges.

Any other board or view registers its owner once:

```sh
board-reconcile --watch --board 14063 --session <multibot-session-id> \
  --token-file ~/.config/hypertask-agents/credentials/sessions/<slug>-agent-token \
  [--label <name>] [--exclude-label <name>] [--worker-pattern <regex>] [--cooldown-minutes 15]
board-reconcile --list-watches
board-reconcile --unwatch --session <id> [--board <id>]
```

Watches live in `~/.local/state/board-reconcile/watches.json`. Each tick, an idle
owner is woken when its open, unblocked tickets not waiting on Valentin sit in
Doing with zero live workers, or wait in Todo while `vps-state --can-launch worker`
allows a start and fewer than ten workers run. Live workers are active
`vstack-worker-<PREFIX>-*` units for the board's ticket prefix plus processes
matching `--worker-pattern`. Labels and exclusions also match assignee names. The
same tickets wake again only after the cooldown. Never install per-session timers.

## Checks

```sh
timeout 60 python3 scripts/check-hook-paths --repo .
timeout 60 python3 scripts/skill-validate.py
for h in hooks/*.py; do echo "== $h"; timeout 60 python3 "$h" --self-test; done
timeout 300 python3 -m unittest discover -s tests
timeout 180 bash tests/install.sh
python3 .claude/skills/verify-reconcile-formal/check_model.py
```

CI runs these checks on GitHub-hosted runners. `pstack-sources.yml` keeps only
the fast regression job. Protected-lane repos reuse `pick-verifier-model`,
`run-verifier` and the shared verdict reader. PRs identify their author with
`Author model: <family>/<model>`.

Scratch-install journeys live in `.claude/skills/verify-vstack/`; the retained
reconcile model is checked by `.claude/skills/verify-reconcile-formal/`.
Server facts live in `docs/servers.md` and `config/servers.json`.
