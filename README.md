# vstack

Valentin's personal additions to [pstack](https://github.com/cursor/plugins/tree/main/pstack):
voice, Hypertask and shared-server guards. Pstack owns the work loop and shipping.

Install from `~/.local/share/vstack`, never a worktree into real HOME:

```sh
./install
```

Each owner checks its own board; no central daemon. GitHub reads use cached REST:

```sh
board-check --board <id> --label '<owner>' --token-file <token-file>
agent-loop start --name my-board --session <session-id> --every 5m \
  --check "board-check --board <id> --label '<owner>' --token-file <token-file>" \
  --prompt 'Check my board and continue.'
gh api --cache 1m repos/<owner>/<repo>/pulls/412 --jq .state
```

## CI checks

GitHub-hosted runners only; no local tests/builds on this VPS.

```sh
timeout 60 python3 scripts/check-hook-paths --repo .
timeout 60 python3 scripts/skill-validate.py
for h in hooks/*.py; do timeout 60 python3 "$h" --self-test; done
timeout 300 python3 -m unittest discover -s tests
timeout 180 bash tests/install.sh
```
