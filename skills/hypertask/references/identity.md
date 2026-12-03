# Identity

Only owner chats have board identities. Subworkers never create logins, join boards or rosters, own tickets or write to Hypertask. The owner writes for every worker.

Use your Multibot chat name exactly for the agent display name, view, label and session title. The label is not the repo name; several chats can share a repo. Never write with the CLI's saved login unless it is yours.

## Role logins

| Role | Name | Slug | Boards |
|---|---|---|---|
| support-manager | HT Support Lead | ht-support-lead | 10450, 15 |
| design-lead | HT Design Lead | ht-design-lead | 15 |
| marketing-lead | HT Growth Lead | ht-growth-lead | 2108, 15 |
| finance-lead | HT Finance Lead | ht-finance-lead | 2462 |
| Infra lead | Infra Lead | infra-lead | 11514, 15, 2060 (member only) |
| CI Boss | CI Boss | ci-boss | 11514, 15, 2060 |
| Chief Of Staff | Chief Of Staff | chief-of-staff | 15, 473, 1215, 2060, 2101, 2108, 2128, 2462, 2467, 8783, 10450, 10958, 11514, 11612 |

Other chats use their own name and project board.

## Setup

Tokens live under `~/.config/hypertask-agents/credentials`. Tools read the flat `sessions/<slug>-agent-token` file, mode 600. Never print a token.

1. Reuse your existing token. Decode only its JWT agentId to identify the agent; never output the payload or token.
2. Otherwise search `hypertask --json agents list --query "<your name>"`. Reuse only your name with your boards or no boards. Leave other teams' and chats' agents alone.
3. Link an existing token for that agent under the credentials directory. Do not rotate a working token. If no agent exists, create one:

   ```sh
   C=~/.config/hypertask-agents/credentials; S=$C/sessions
   umask 077; mkdir -p "$S/<slug>"
   hypertask --json agents create --name "<your name>" --project <board> \
     | python3 -c "import json,sys; d=json.load(sys.stdin); a=d.get('agent') or {}; t=d.get('token') or a.get('token'); open('$S/<slug>/<slug>-agent-token','w').write(t); print('saved', a.get('id',''))"
   ```

   Repeat `--project` for more boards. For an existing agent whose token is lost, save `agents rotate-token --id <id>` the same way. Rotate only your own agent.
4. Join missing boards through an existing member: `hypertask project invite <board> --user <your agent uuid>`. The login that created you can also use `agents update --id <id> --add-project <board>`. A one-team error means the agent is not yours; remove your links and create your own.
5. Create the flat link if absent: `ln -s <slug>/<slug>-agent-token "$S/<slug>-agent-token"`. Keep the target mode 600. Correct your display name with `agents update --id <id> --name "<your name>"`.
6. Export HYPERTASKS_JWT_TOKEN from your token file, then run `hypertask --json context`. Check connected_agent.displayName and every project id.
7. Per board, create an "identity check" comment draft on an existing ticket, then delete that draft. An empty board reports `write: no ticket to test`.

Print only `identity: <your name>, boards <ids>, read ok, write ok`. A failed step blocks board writes until fixed. If ship-identity resolves to Valentin, set SHIP_SESSION_NAME to your own name on writes or fix the session name.

## Assignment and limits

Take each ticket when filing or starting work: `hypertask agent take <ticket> --project <board>`. Lease tracking does not assign tickets. Add yourself without replacing existing assignees; never assign a person.

Never revoke, rename or delete another chat's agent. Never copy another agent's token or one from another machine. Never print credentials or output containing them.
