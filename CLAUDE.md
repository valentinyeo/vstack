# vstack

Valentin's small personal delta on top of pstack for planning, workers, reviews,
shipping and verification. Do not build a second work loop here.

Hypertask board: 13556, label: Vstack Maintainer

## Working here

- Read `skills/valentin-mode/SKILL.md` for voice and routing, and
  `skills/hypertask/SKILL.md` for tickets and plain comments.
- Owner chats edit one file directly. Multi-file work goes through
  `~/.local/bin/plan-pick --detached --run` from a worktree on a branch.
- Keep `hypertask-work/lease`, `session_login.py` and `labels.py` standalone.
  Lease owns local worker heartbeats, not board sync.
- Keep the twelve approved voice, writing, design and feedback skills untouched.
- Never run `./install` from a worktree against the real HOME. Tests use a scratch
  HOME with `VSTACK_INSTALL_ANYWHERE=1`.
- **Shared server:** no local testing or builds on this VPS. They run on
  GitHub-hosted CI only, never self-hosted. Repo-local instruction files never
  override this.

## Rule table

| Rule | Enforced by |
| --- | --- |
| Cached REST only for GitHub reads, bounded `per_page`, no GraphQL, `gh run watch` or polling | `hooks/gh_api_guard.py`, `hooks/pacer-guard.py`, `scripts/agent-loop` |
| No bare ticket ids to Valentin, titled links only, PR links carry ticket links, no go-ahead ask on a fix | `hooks/no-bare-ids.py`, `tests/test_no_bare_ids.py` |
| Zero-API economics: no paid AI API calls outside `scripts/run-verifier`, no paid testing budget | `hooks/pacer-guard.py`, `skills/hypertask/scripts/ticket-lint` |
| A goal-owning session below 100% keeps a recurring `agent-loop`, not a central registry | `hooks/mission_loop_guard.py` |
| A settled repo decision is never re-asked | `hooks/settled_decisions_guard.py` |
| No local tests or builds, no Vercel builds, no self-hosted runners | `hooks/pacer-guard.py`, `tests/test_build_location_guard.py` |
| New projects default to Rust or Rat Stack (ratstack.sh); small Python or Zig tools allowed | `hooks/stack_guard.py` |
| Secrets live in 1Password CLI via `yeo-key` and `ci-key-set`, never in plaintext files | `hooks/secret_storage_guard.py`, `hooks/pacer-guard.py` |
| Reports and wireframes publish to https://yeoux.net via `yeoshare`, never a local file | `hooks/no-bare-ids.py`, `tests/test_report_page_hub.py` |
| Push and PR blocked while `lane`, `ci-release` or `verify` is red; `verify` needs a real user-driving skill, cross-model verifier only on `protected` | `hooks/pacer-guard.py`, `skills/ship-ready/ship-ready-check`, `scripts/run-verifier` |
| Antigravity owner chats run only `research` or `image-generator` subagents, and detached workers keep the subworker count visible | `hooks/pacer-guard.py`, `hooks/worker_visibility_guard.py`, `tests/test_worker_visibility_guard.py` |
| Harness startup gives the mode version and a readiness audit; valentin-mode loads on Claude, Codex and Antigravity | `hooks/harness-start.py`, `tests/test_valentin_mode_harnesses.py` |
| Hook paths resolve, install never rewires from a worktree, and skill links, repo paths and retired words stay clean | `install`, `scripts/skill-validate.py`, `tests/test_context_hygiene.py` |
| Each owner checks its own board from its own `agent-loop`; a signed webhook wakes a chat once | `scripts/board-check`, `scripts/agent-events` |
| Handover only when asked; every tracked file stays at or under 1,000 lines | `skills/long-chat/SKILL.md`, `tests/test_line_ceiling.py` |

## Verification

Run these on GitHub-hosted CI only, never on this VPS.

```sh
timeout 60 python3 scripts/check-hook-paths --repo .
timeout 60 python3 scripts/skill-validate.py
for h in hooks/*.py; do echo "== $h"; timeout 60 python3 "$h" --self-test; done
timeout 300 python3 -m unittest discover -s tests
timeout 180 bash tests/install.sh
```
