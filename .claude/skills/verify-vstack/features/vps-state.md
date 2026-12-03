# Check the host verdict

Run `"$HOME/.local/bin/vps-state"` for the human block, or `"$HOME/.local/bin/vps-state" --brief` for its first line. Always use the full path; Claude Code may omit ~/.local/bin from PATH.

Run `.claude/skills/verify-vstack/tools/vps-state/run` on this server. It drives the checkout by default; use `--script "$HOME/.local/bin/vps-state"` to check the installed copy. It needs python3, ps, free, df and readable /proc. Leave at least one second between runs.

The run compares reported cores, load, memory and disk with independent reads, checks verdict exit codes, human output and the status file. Exit 0 is PASS, 1 FAIL, 3 a doctor failure. Near a threshold, verdicts can change between reads.

Evidence stays under `~/.local/state/verify-vps-state/<run-id>/`. Attach verdict.txt. The run rewrites `~/.local/state/vps-load/status`; never edit it to force ADD. It deletes nothing. Clean only this session's files.
