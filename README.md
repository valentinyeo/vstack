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
  `hypertask-work` retains standalone worker leases, session login, label helpers
  and aliases. Lease writes local heartbeats without reading or moving cards.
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

## Board ownership and host timers

Each owner runs `board-check` from its own `agent-loop`. There is no central
board daemon or shared board list. Pass the board, owner label and the owner's
agent token explicitly:

```sh
board-check --board <board-id> --label '<owner-label>' --token-file <agent-token-file>
agent-loop start --name my-board --session <multibot-session-id> --every 3m \
  --check "board-check --board <board-id> --label '<owner-label>' --token-file <agent-token-file>" \
  --prompt 'Check my board and continue the work.'
```

`board-check` reports abandoned work, waiting reviews and untouched backlog.
It never moves cards. Exit 0 wakes the owner; exit 1 means no work was found;
exit 2 means the board could not be read. The owner assigns and moves tickets
using its own login. `lease` only records local worker ownership and heartbeats.

Install stops and disables the retired `board-reconcile.timer` and service,
then removes their unit files and command link. Scratch installs remove legacy
files only, without contacting systemd.

`vps-tidy.timer` still runs `host-tidy --apply` daily at 03:00, with up to ten
minutes of jitter. It removes only current-user `/tmp` entries older than three
days, including their contents. Git repositories, worktrees, open files,
symlinks, sockets and runtime directories stay. Docker cleanup is opt-in via
`host-tidy --apply --docker`, never enabled by the timer.

Preview cleanup with `host-tidy --max-age-days 3`; add `--apply` to act. Scratch
installs write cleanup/update units without enabling them. Unit files respect
`XDG_CONFIG_HOME`; `--write-units --dir <checkout> --no-enable` only writes files.

## Self-wake loops

pstack owns loops (`poteto-mode/playbooks/autonomous-run.md`): each session defines
its own exit condition and wakes itself. vstack ships one thin primitive for
Antigravity chats, which must not hold built-in timers open:

```sh
agent-loop start --name pr-412 --session <multibot-session-id> --every 5m \
  --check 'gh pr view 412 --json state -q .state | grep -qx MERGED' \
  --prompt 'PR 412 merged. Continue the run.' [--once] [--cooldown 900]
agent-loop list
agent-loop stop --name pr-412
```

Each loop owns `~/.local/state/agent-loop/<name>.json` and its own
`agent-loop-<name>.timer`/`.service` user units; nothing is shared between loops.
Every tick skips quietly unless the Multibot chat is idle, then runs `--check`
(60 s limit). A non-zero exit costs no tokens and sends nothing. Exit 0 sends the
prompt plus the first 600 characters of the check's output with
`multibotd sessions send`. `--once` removes the loop after its first wake; otherwise
stop it once the exit condition is met. `start --no-enable` and `stop --no-systemctl`
only touch files.

## Checks

```sh
timeout 60 python3 scripts/check-hook-paths --repo .
timeout 60 python3 scripts/skill-validate.py
for h in hooks/*.py; do echo "== $h"; timeout 60 python3 "$h" --self-test; done
timeout 300 python3 -m unittest discover -s tests
timeout 180 bash tests/install.sh
```

CI runs these checks on GitHub-hosted runners. `pstack-sources.yml` keeps only
the fast regression job. Protected-lane repos reuse `pick-verifier-model`,
`run-verifier` and the shared verdict reader. PRs identify their author with
`Author model: <family>/<model>`.

Scratch-install journeys live in `.claude/skills/verify-vstack/`.
The repo's own user-driving check is `.agents/skills/verify/SKILL.md`, which is
also what `ship-ready-check` requires from any repo before `verify` goes green.
Server facts live in `docs/servers.md` and `config/servers.json`.
