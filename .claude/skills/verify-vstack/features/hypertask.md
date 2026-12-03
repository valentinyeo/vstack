# Hypertask sets up a fresh chat

Run `.claude/skills/verify-vstack/tools/hypertask/run`. Expect `VERDICT PASS` after a fresh chat reads the skill, uses its own login, creates a view, writes a board line and files exactly one ticket.

## Setup

- Install the skill at `~/.local/share/vstack`. For branch testing, use scratch HOME; never repoint the shared checkout from a worktree.
- Use "VVM Test Agent" on board 2060. Its token is `~/.config/hypertask-agents/credentials/sessions/vvm-test-agent-agent-token`, mode 600. Never print it or use Valentin's token.
- Keep scratch ticket SOFT-2849 on board 2060 with label `vvm-test`; nobody works it.
- Require `~/.local/bin/plan-pick --claude-helper` exit 0. Keep normal chat hooks.

## Results

Evidence stays under `~/.local/state/verify-hypertask/<run-id>/`. Attach the verdict files, never the raw stream. Regrade with `.claude/skills/verify-vstack/tools/hypertask/grade.py <evidence-dir>`.

The existing scratch ticket does not count. Zero or multiple new tickets fail. Reusing the view and label is expected; skipping the skill read fails. The run removes its scratch repo, not evidence. Archive the newly filed ticket afterwards.
