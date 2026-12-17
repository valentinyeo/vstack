# vstack

- Hypertask board: 13556, label: Vstack Maintainer.
- Owner chats edit 1 file directly; otherwise `~/.local/bin/plan-pick --detached --run` from a branch worktree.
- Leave the 12 approved skills untouched, including `skills/valentin-mode/SKILL.md`.
- Route `/correct` fixes to the highest pstack layer: hook/tool gate first, global `playbooks/*.md` extension second, slim `valentin-mode` rule last.
- No local tests/builds on this VPS; GitHub-hosted CI only. Fast checks below are allowed.
- Never `./install` against real `$HOME` from a worktree; use scratch HOME with `VSTACK_INSTALL_ANYWHERE=1`.
- Every tracked source file must stay <=1,000 lines.

## Rule table

| Rule | Enforcers |
| --- | --- |
| No bare ticket ids to Valentin | `hooks/no-bare-ids.py`, `tests/test_no_bare_ids.py` |
| Keep replies short and scannable (pospeak + i-have-adhd) | `hooks/reply_brevity_guard.py`, `hooks/no-bare-ids.py`, `tests/test_reply_brevity_guard.py` |
| No local tests or builds | `hooks/pacer-guard.py`, `tests/test_build_location_guard.py` |
| Active verification, bugfix regression tests and two-failure retry breaker | `hooks/verification_skill_guard.py`, `hooks/retry_guard.py`, `playbooks/vps-bug-fix.md` |
| Route verifier waits after tests stay green for 30 minutes | `tools/gh-wrapper/wait-checks`, `tests/test_wait_checks.py` |
| Cached REST reads only | `hooks/gh_api_guard.py` |
| Keep goal loops running | `hooks/mission_loop_guard.py`, `scripts/loop_checks.py`, `tests/test_loop_checks.py` |
| Deduplicate unchanged loop wakes; skip cards with a `blockerCommentId` | `scripts/agent-loop`, `scripts/board-check`, `.claude/skills/verify-formal/check-invariants.py`, `tests/test_agent_loop.py`, `tests/test_board_check.py` |
| End board status replies with verified board-pulse telemetry | `hooks/pacer-guard.py`, `scripts/agent-loop`, `scripts/board-check`, `scripts/board-pulse`, `scripts/loop_checks.py`, `tests/test_loop_checks.py` |
| Never reopen settled decisions | `hooks/settled_decisions_guard.py` |
| Approved stack; Cloudflare cf default | `hooks/stack_guard.py`, `hooks/cf_cli_guard.py`, `hooks/secrets-guard.py` |
| Keep detached workers visible | `hooks/worker_visibility_guard.py` |
| Enforce Hypertask agent identity, Markdown formatting and AI Task Writer on writes | `hooks/hypertask_write_guard.py`, `tests/test_hypertask_write_guard.py` |
| Never store plaintext secrets or reuse dedicated keys across projects; refresh the 1Password cache after vault changes | `scripts/yeo-key-set`, `scripts/yeo-key-refresh`, `hooks/secret_storage_guard.py`, `tests/test_secret_storage_guard.py` |
| Guard credential folders against accidental deletion, without blocking CSS/TS heredoc comments | `hooks/secrets-guard.py`, `tests/test_secrets_guard.py` |
| Verify OpenRouter slugs live; use `typesafe/jev-router` on Jev keys | `hooks/pacer-guard.py`, `hooks/secret_storage_guard.py`, `tests/test_secret_storage_guard.py` |
| Audit harness startup wiring | `hooks/harness-start.py` |
| Gate shipping on current verify and formal-verify skills | `skills/ship-ready/ship-ready-check`, `hooks/pacer-guard.py` |
| Prove loop and guard invariants | `.claude/skills/verify-formal/check-invariants.py` |
| Publish HTML to yeoux.net; upload images to screencast2.com with `scripts/sc2-upload` | `scripts/sc2-upload`, `hooks/reply_brevity_guard.py`, `hooks/no-bare-ids.py`, `tests/test_report_page_hub.py` |
| Register hooks; keep paths valid | `tests/test_context_hygiene.py`, `scripts/skill-validate.py`, `scripts/context-audit`, `tests/test_context_audit.py` |
| New repos default public; private needs `PRIVATE_REASON` approval | `hooks/repo_public_guard.py`, `tests/test_repo_public_guard.py` |

## Verification

GitHub-hosted CI runs all five; on this VPS, only the first three fast checks.

```sh
timeout 60 python3 scripts/check-hook-paths --repo .
timeout 60 python3 scripts/skill-validate.py
for h in hooks/*.py; do echo "== $h"; timeout 60 python3 "$h" --self-test; done
timeout 300 python3 -m unittest discover -s tests
timeout 180 bash tests/install.sh
```
