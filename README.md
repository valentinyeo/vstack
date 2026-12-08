# vstack

Valentin's personal additions to [pstack](https://github.com/cursor/plugins/tree/main/pstack):
voice, Hypertask and shared-server guards. Pstack owns the work loop and shipping.

Install from `~/.local/share/vstack`, never a worktree into real HOME:

```sh
./install
```

Each owner checks its own board; no central daemon. GitHub reads use cached REST:

```sh
agent-loop check board --board <id> --label '<owner>' --token-file <token-file>
agent-loop check pr --repo <owner>/<repo> --pr 412 --mode ready
agent-loop check deploy --repo <owner>/<repo> --sha <sha>
agent-loop start --name my-board --session <session-id> --every 5m \
  --check "agent-loop check board --board <id> --label '<owner>'" \
  --prompt 'Check my board and continue.'
```

Each check prints one short line and exits `0` (wake), `1` (still waiting) or `2`
(the check broke, so the loop's two-strike alert reports it).

## CI checks

GitHub-hosted runners only; no local tests/builds on this VPS.

```sh
timeout 60 python3 scripts/check-hook-paths --repo .
timeout 60 python3 scripts/skill-validate.py
for h in hooks/*.py; do timeout 60 python3 "$h" --self-test; done
timeout 300 python3 -m unittest discover -s tests
timeout 180 bash tests/install.sh
```
