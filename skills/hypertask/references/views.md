# Views and labels

## Your own view

Own a view named exactly like your Multibot chat, or like the repo when the repo has one chat. Its filter is one label with the same name.

- One name everywhere: the view title, the label, your agent name and your session title are the same string (see `identity.md`).
- Create it when it is missing:

  ```bash
  hypertask view create --project <board id> --title "<your name>" --label "<your name>"
  ```

- List views: `hypertask view list --project <board id>`.
- Work from your view, not from the whole board.

## The board line

Each repo's project notes carry one line:

```
Hypertask board: <board id>
```

A repo with one chat may add the label as an override:

```
Hypertask board: <board id>, label: <label>
```

- The board is per repo.
- The label is per chat: when the line has no `label`, ticket and lease tools take it from the chat's resolved Multibot name.
- A chat with no resolved name gets no wakeup. Host board sync still runs; never borrow another chat's name.
- A label on the line wins over the chat name. Use it only for a one-chat repo.

## Label every ticket you touch

A ticket you file or work carries your label, so your view shows it.

- `task create --labels "<your name>,brain-medium"`
- `hypertask task update <ticket> --labels ...` only adds or replaces the labels you name; keep the others.
- A ticket of yours found on another view gets your label.
- A label can classify work and name a chat at the same time: a chat named Triage owns its Triage cards.
- A ticket another chat owns moves to that chat's label. Tell that chat.

Never invent a label for a person, and never use Valentin's name as a label.

## Host wakeups

One `board-reconcile.timer` reconciles every configured board every three minutes;
views do not arm their own sync timers. The host reads ticket labels once per
board and sends `mp-send` only for newly actionable keys, not unchanged backlog.
A label at five active Doing/Checks/AI Review cards blocks non-urgent Todo wakes,
not urgent work, answered waits or idle-red PRs.

A label resolves to the newest matching name in
`~/.local/state/multiprompt/chat-names.json`, then the matching tab and session in
`~/.local/state/multiprompt/agent-host/*.config.json`. The supported targets are
claude, codex, pi, hax and cursor. Missing or unsupported targets are logged and
skipped, never redirected to another chat. Dry-run `board-reconcile` prints
`WOULD WAKE` without sending or consuming the edge.

Host cleanup is independent of views: `vps-tidy.timer` runs `host-tidy --apply`
at 03:00 daily. No chat needs to load the deleted cleanup skill or run a daemon.
