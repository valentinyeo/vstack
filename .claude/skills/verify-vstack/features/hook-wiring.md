# Hook wiring

Installed hooks must resolve after an update, including an update that retires old hooks.

## Sub-features

- `run-hook` warns and fails open for missing scripts.
- `check-hook-paths --repo .` checks shipped references without reading live settings.
- Install removes retired registrations and links while preserving unrelated hooks.
- The one skill-local Stop hook points to the shared ticket-link checker.

## How to get to it (user POV)

Run the install from the shared checkout. Never install a worktree into real HOME.

## Driving it with verify-vstack

Run `timeout 180 bash tests/install.sh` for a scratch-HOME migration, then
`timeout 60 python3 scripts/check-hook-paths --repo .` for shipped references.
`tests/test_hook_wiring.py` deletes the live pacer guard in a scratch copy and
requires the reference check to fail. Doctor checks that base hooks still ship or
are explicitly retired, and that all surviving scratch registrations resolve.

## Gotchas

Never keep a registration merely because the launcher fails open. Retirement must
remove it. Real user-owned files are preserved; only stale links are removed.
