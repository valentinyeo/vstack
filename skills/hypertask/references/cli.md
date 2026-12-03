# The hypertask CLI

Use the native Zig CLI; MCP is off in Claude Code. Read command `--help` before using unfamiliar flags. `hypertask capabilities --json` lists the full catalog.

## Shapes and traps

- Global `--json` and `--token` precede the subcommand. In scripts, export HYPERTASKS_JWT_TOKEN from your own mode-600 `~/.config/hypertask-agents/credentials/sessions/<slug>-agent-token`; keep tokens out of argv and logs.
- Use ticket keys, not bare numbers: `hypertask --json task get VSTA-33`.
- Lists cap at 100; page with `--offset`. Piped text is tab-separated.
- Comments are top-level: `hypertask comment add <ticket> --text "<html>"`. There is no task comment command.
- Creation rejects multiline descriptions; use `--description-file`.
- Attach files or URLs with repeated `--attach` on task create or comment add. Never embed images in HTML.
- Archive with `task update <ticket> --status Archive`; never use Deleted.
- Move with `task move <ticket> --section "<name>"`. Cross-board moves return 404; create on the target board, then archive the old ticket.
- `agent take <ticket>` assigns you. Never clear other assignees.
- `task agent-log <ticket>` reads coordination notes; `activity add <ticket> --text` writes them.

## Failures

File feedback the same minute, then continue:

```sh
hypertask feedback --kind bug|friction|missing --category <category> \
  --tool "<command>" --error-code <slug> "<sanitized note>"
```

Categories are call_failed, empty_result, unexpected_result, auth_failed, slow, user_reported_broken and other. Include `--status` only for an observed HTTP status. Never include ticket, board or comment content. Feedback lands on board 15; link it on the working ticket.

The CLI also reports unexpected command failures automatically. Disable with HYPERTASK_NO_ERROR_REPORTS=1 only when a person asks.
