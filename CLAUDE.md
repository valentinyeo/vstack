# vstack

Valentin's small personal delta on top of pstack. Use pstack for planning,
workers, reviews, shipping and verification; do not build a second work loop here.

Hypertask board: 13556, label: Vstack Maintainer

## Working here

- Read `skills/valentin-mode/SKILL.md` for personal voice and routing rules.
- Owner chats may make one-file edits directly. Multi-file work goes through
  `~/.local/bin/plan-pick --run` from a worktree on a branch.
- Use `skills/hypertask/SKILL.md` for tickets, own login and plain comments.
- Keep `hypertask-work/reconcile`, `lease`, `session_login.py` and `aliases/`
  working until their replacement in VSTA-356. Their label helper lives beside them.
- Keep the twelve approved voice, writing, design and feedback skills untouched.
- Never run `./install` from a worktree against the real HOME. Tests use a scratch
  HOME with `VSTACK_INSTALL_ANYWHERE=1`.
- Heavy builds and full suites belong on GitHub-hosted runners, not this server.
  Use focused tests while fixing, with a timeout.
- Never commit a worker's `brief.txt`.

## Rule table

| Rule | Enforced by |
| --- | --- |
| No bare ticket ids to Valentin; PR links include ticket links | `hooks/no-bare-ids.py`, `tests/test_no_bare_ids.py` |
| Owner chats can make small edits; heavy local builds/tests are blocked | `hooks/pacer-guard.py`, `tests/test_pacer_guard_pace.py` |
| A full chat saves a handover before starting fresh | `hooks/long-chat.py`, `skills/long-chat/SKILL.md`, `tests/test_long_chat_skill.py` |
| Harness startup gives the personal mode version and load instruction | `hooks/harness-start.py`, `tests/test_harness_start.py` |
| Installed hook paths resolve; retired hooks are unregistered | `scripts/check-hook-paths`, `tests/test_hook_paths.py`, `tests/install.sh` |
| Installation never rewires chats from a worktree | `install`, `tests/test_install_guard.py` |
| Skills have frontmatter and working references | `scripts/skill-validate.py`, `tests/test_skill_validate.py` |
| Independent verification uses another model family | `scripts/pick-verifier-model`, `.github/workflows/pstack-sources.yml` |

## Verification

CI runs the following checks. Run each with its timeout when verifying this prune.
Installation checks write only to a throwaway HOME.

```sh
timeout 60 python3 scripts/check-hook-paths --repo .
timeout 60 python3 scripts/skill-validate.py
for h in hooks/*.py; do echo "== $h"; timeout 60 python3 "$h" --self-test; done
timeout 300 python3 -m unittest discover -s tests
timeout 180 bash tests/install.sh
```

`.claude/skills/verify-vstack/` holds scratch-install and focused tool journeys.
`.claude/skills/verify-reconcile-formal/` checks the retained stage model.
