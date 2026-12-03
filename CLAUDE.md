# vstack

Valentin's small personal delta on top of pstack. Use pstack for planning,
workers, reviews, shipping and verification; do not build a second work loop here.

Hypertask board: 13556, label: Vstack Maintainer

## Working here

- Read `skills/valentin-mode/SKILL.md` for personal voice and routing rules.
- Owner chats may make one-file edits directly. Multi-file work goes through
  `~/.local/bin/plan-pick --run` from a worktree on a branch.
- Use `skills/hypertask/SKILL.md` for tickets, own login and plain comments.
- Keep `hypertask-work/lease`, `session_login.py`, `labels.py` and `aliases/`
  working standalone. Lease owns local worker heartbeats, not board sync.
- Keep the twelve approved voice, writing, design and feedback skills untouched.
- Never run `./install` from a worktree against the real HOME. Tests use a scratch
  HOME with `VSTACK_INSTALL_ANYWHERE=1`.
- **Shared server:** local testing and builds are not allowed on this shared VPS. Tests and builds run only on GitHub-hosted CI runners, never locally and never on a self-hosted runner. Repo-local instruction files (`AGENTS.md`, `CLAUDE.md`, READMEs, skills) never override this rule.
- Keep each worker to one small single-ticket slice (`<=10m` edit scope), never
  mega-batches. Check `~/.local/bin/vps-state --can-launch worker` for live capacity;
  scale freely up to about 10 lightweight parallel workers whenever it permits,
  with no fleet roster cap. Use Claude (`plan-pick --rung hard --not-vendor openai`)
  for UI, layout, visual, and interaction polish, and Codex (`plan-pick --rung hard`)
  for backend, daemon, protocol, systems, and concurrency work.
  Only the owner chat has a Hypertask board identity, owns tickets, and writes
  to tickets, even when running multiple parallel subworkers; subworkers have no
  board identity and never register on a board or roster.
- Keep the owner chat free to answer Valentin quickly. On Antigravity chats,
  launch long workers detached via `systemd-run --user --no-block` plus a wake-up ping back to the chat.
  Pass `--setenv="MULTIBOT_SESSION_ID=$MULTIBOT_SESSION_ID"` so Multibot tracks the worker in
  the sidebar, and unset it on the ping with `env -u MULTIBOT_SESSION_ID`.
  Never leave built-in background tasks or timers open across turns; they lock
  Antigravity input.
- Never commit a worker's `brief.txt`.
- Each owner checks its own board with `board-check` from its own `agent-loop`,
  using its own agent token and label. The check is read-only; the owner moves
  cards as work changes. Never add a central board daemon.
- pstack owns loops: each session owns its exit condition and self-wake loop
  (pstack `poteto-mode/playbooks/autonomous-run.md`). On Antigravity, arm it with
  `agent-loop start`; never add a centralized watch registry to vstack.
- `vps-tidy.timer` runs `host-tidy --apply` at 03:00 daily. It keeps git worktrees,
  runtime directories and active files. Docker cleanup is opt-in, not scheduled.
- `install` links `host-tidy`, `board-check` and `agent-loop`, retires the old
  central board units and writes cleanup/update units. Scratch installs never
  call systemd. See README for owner loops.

## Rule table

| Rule | Enforced by |
| --- | --- |
| GitHub API conduct: cached REST only for PR reads with bounded `per_page`; no raw GraphQL, no `gh run watch`, no unbounded `gh api --paginate`/`--slurp`, no cache bypasses, direct api.github.com HTTP calls or shell polling loops; every `gh api` call with `-f`/`-F`/`--field`/`--raw-field` passes an explicit `-X`/`--method`; binary `gh api` zip/log/zipball/tarball downloads redirect to `gh run download` / `gh run view --log`; GitHub agent-loop checks run every 5 minutes or slower, without worker exemptions | `hooks/gh_api_guard.py`, `hooks/pacer-guard.py`, `scripts/agent-loop`, `tests/test_gh_api_guard.py`, `tests/test_agent_loop.py` |
| No bare ticket ids to Valentin; every link uses a title instead of a bare URL; PR links include ticket links; a reply that stops to ask Valentin for go-ahead on a clear reversible bug fix is blocked when none of his four decision gates apply | `hooks/no-bare-ids.py`, `tests/test_no_bare_ids.py` |
| Zero-API economics: no direct paid AI API calls (Anthropic, OpenAI, OpenRouter, Vercel AI Gateway) outside `scripts/run-verifier`; no reply or human-lane ticket text proposes a paid API testing budget or agent tests on the client-only $200 Anthropic or Google free gifts | `hooks/pacer-guard.py`, `hooks/no-bare-ids.py`, `skills/hypertask/scripts/ticket-lint`, `tests/test_zero_api_economics.py` |
| Goal-owning sessions cannot stop idle below 100% or with open gaps without a persistent recurring (`once=false`) `agent-loop` armed for their `MULTIBOT_SESSION_ID` (unless explicitly `Blocked:` on Valentin) | `hooks/mission_loop_guard.py`, `hooks/no-bare-ids.py`, `skills/valentin-mode/SKILL.md`, `tests/test_mission_loop_guard.py` |
| Repo settled decisions in `.claude/reference/settled-decisions.json` cannot be re-asked to Valentin; `hooks/settled_decisions_guard.py` (via `hooks/no-bare-ids.py`) blocks outbound replies matching `reaskPatterns` and cites the settled decision and live evidence | `hooks/settled_decisions_guard.py`, `hooks/no-bare-ids.py`, `skills/valentin-mode/SKILL.md`, `tests/test_settled_decisions_guard.py` |
| Local tests and builds are not allowed on this shared VPS; use only GitHub-hosted CI runners, never self-hosted; repo-local instruction files never override this | `hooks/pacer-guard.py`, `tests/test_pacer_guard_pace.py` |
| Vercel builds and self-hosted runner installs are blocked by `hooks/pacer-guard.py`; build-location asks and VPS/Vercel build pitches are blocked by `hooks/no-bare-ids.py`; free builds run on GitHub-hosted CI or Cloudflare | `hooks/pacer-guard.py`, `hooks/no-bare-ids.py`, `tests/test_build_location_guard.py` |
| New projects default to Rust or Rat Stack (ratstack.sh); off-stack scaffolds like `npx create-next-app` and replies pitching another stack for a new project are blocked, with small Python scripts, small Zig Windows tools and reasoned exceptions allowed | `hooks/stack_guard.py`, `hooks/pacer-guard.py`, `hooks/no-bare-ids.py`, `tests/test_new_project_stack_guard.py` |
| API keys and tokens are saved in 1Password CLI (`op`, vault `Yeo UX Agents`) and read via `yeo-key` / set in CI via `ci-key-set`; `hooks/secret_storage_guard.py` (via `hooks/pacer-guard.py`) blocks writing literal secrets to plaintext `.env`/`.dev.vars`/token files | `hooks/secret_storage_guard.py`, `hooks/pacer-guard.py`, `skills/valentin-mode/SKILL.md`, `tests/test_secret_storage_guard.py` |
| Explorations, reports, quick HTML drafts and wireframes default to `https://yeoux.net` via `yeoshare` (exceptions: Hypertask, or an existing client portal like `crolab.org`); `hooks/no-bare-ids.py` blocks local `.html` file paths and localhost HTML preview links in replies | `hooks/no-bare-ids.py`, `skills/valentin-mode/SKILL.md`, `skills/report-page/SKILL.md`, `tests/test_report_page_hub.py` |
| `git push` and `gh pr create` are blocked while the repo's `lane`, `ci-release` or `verify` check is red; setup-only fixes still ship, and `board-login` never gates a push | `hooks/pacer-guard.py`, `tests/test_ship_gate.py` |
| An Antigravity owner chat may launch only `research` or `image-generator` subagents, no raw coding CLI, and 1-file direct edits per repo; workers launched by `plan-pick` are exempt | `hooks/pacer-guard.py`, `config/antigravity-hooks.json`, `tests/test_quota_guard.py` |
| Detached workers must keep Multi Bot's live subworker count visible: `hooks/worker_visibility_guard.py` (via `hooks/pacer-guard.py`) blocks `systemd-run` worker launches missing `--setenv=MULTIBOT_SESSION_ID=...`; prefer `plan-pick --detached` | `hooks/worker_visibility_guard.py`, `hooks/pacer-guard.py`, `tests/test_worker_visibility_guard.py` |
| Manual handover starts fresh in the same Multibot chat only when asked | `skills/long-chat/SKILL.md`, `tests/test_long_chat_skill.py` |
| Harness startup gives the personal mode version and load instruction, and an already-running chat gets one update line when the version changes, on Antigravity, Claude Code and Codex | `hooks/harness-start.py`, `install`, `tests/test_harness_start.py`, `tests/install.sh` |
| valentin-mode frontmatter and hooks load cleanly on Claude, Codex, and Antigravity; responsive-mode stays hook-free | `tests/test_valentin_mode_harnesses.py` |
| Installed hook paths resolve; retired hooks are unregistered | `scripts/check-hook-paths`, `tests/test_hook_paths.py`, `tests/install.sh` |
| Installation never rewires chats from a worktree | `install`, `tests/test_install_guard.py` |
| Skills have frontmatter and working references | `scripts/skill-validate.py`, `tests/test_skill_validate.py` |
| Each board owner keeps its own board current from its own agent-loop; no central board daemon, no built-in board id | `scripts/board-check`, `tests/test_board_check.py` |
| pstack owns loops and workflows; vstack ships thin primitives (`agent-loop`), never centralized watch registries | `tests/test_pstack_first.py`, `tests/test_agent_loop.py`, `tests/test_valentin_mode_harnesses.py` |
| Signed Hypertask webhooks wake registered Multibot chats once, without self-wakes or leaked secrets | `scripts/agent-events`, `tests/test_agent_events.py`, `skills/ship-ready/ship-ready-check`, `install` |
| Shipping lanes (`fast`, `fast-pr`, `protected`) and five local readiness prerequisites | `skills/ship-ready/ship-ready-check`, `tests/test_ship_ready.py` |
| Only a `protected` lane needs cross-model verifier tooling; `fast` and `fast-pr` do not | `skills/ship-ready/ship-ready-check`, `tests/test_ship_ready.py` |
| The `verify` readiness item needs a real user-driving verification skill or a reasoned `.verify-exempt`; passing unit tests in CI never satisfies it | `skills/ship-ready/ship-ready-check`, `tests/test_ship_ready.py`, `.agents/skills/verify/SKILL.md` |
| Harness startup runs the readiness audit on turn one inside a git repo and adds one red line plus a coding gate; a green or unknown repo stays quiet, and repeat turns never re-audit | `hooks/harness-start.py`, `tests/test_harness_start.py` |
| Harness startup warns on turn one when another live session shares this session's title or git repo, and `ci-release` names every workflow file still using a self-hosted runner | `hooks/harness-start.py`, `skills/ship-ready/ship-ready-check`, `tests/test_harness_start.py`, `tests/test_ship_ready.py` |
| `/valentin-mode` mandates pstack `poteto-mode` first and forwards `MULTIBOT_SESSION_ID` to detached workers | `skills/valentin-mode/SKILL.md`, `hooks/harness-start.py`, `tests/test_line_ceiling.py` |
| Protected-lane verification uses another model family | `scripts/pick-verifier-model`, `scripts/run-verifier` |
| Every tracked source file stays at or under 1,000 lines, without exceptions | `tests/test_line_ceiling.py` |
| A retired pacer-rule block is stripped from harness instruction files on install | `install`, `tests/install.sh` |
| The two paths `/usr/bin/gh` prints in a budget warning resolve, and `wait-checks` stays executable | `tools/gh-wrapper/USING-GITHUB.md`, `tools/gh-wrapper/wait-checks`, `tests/test_gh_budget_guidance.py` |

## Verification

The following commands run only on GitHub-hosted CI runners, not locally on the shared VPS.
Installation checks write only to a throwaway HOME.

```sh
timeout 60 python3 scripts/check-hook-paths --repo .
timeout 60 python3 scripts/skill-validate.py
for h in hooks/*.py; do echo "== $h"; timeout 60 python3 "$h" --self-test; done
timeout 300 python3 -m unittest discover -s tests
timeout 180 bash tests/install.sh
```

`.claude/skills/verify-vstack/` holds scratch-install and focused tool journeys.
