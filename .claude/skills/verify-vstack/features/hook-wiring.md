# Hook wiring

Run `python3 scripts/check-hook-paths --repo .` to check shipped references without reading live settings.

On GitHub-hosted runners, `bash tests/install.sh` verifies scratch-HOME migrations. Retired hooks must lose their registrations and stale links; preserve unrelated hooks and user-owned files. Never install a worktree into real HOME.

`run-hook` warns and fails open for missing scripts. That is not a reason to keep a dead registration.
