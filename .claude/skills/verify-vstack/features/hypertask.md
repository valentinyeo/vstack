# Hypertask

CI: run `../tools/hypertask/run` from this folder.
Use VVM Test Agent on board 2060; keep SOFT-2849 labelled `vvm-test` idle.
Token: `~/.config/hypertask-agents/credentials/sessions/vvm-test-agent-agent-token`,
mode 600; never print it or use Valentin's token.
Require `plan-pick --claude-helper` exit 0 and normal chat hooks.
Expect one new ticket and `VERDICT PASS`; archive that ticket after proof.
