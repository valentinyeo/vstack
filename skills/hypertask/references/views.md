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
- The label is per chat: when the line has no `label`, the owner takes it from the chat's resolved Multibot name.
- A chat with no resolved name must resolve its own loop target; never borrow another chat's name.
- A label on the line wins over the chat name. Use it only for a one-chat repo.

## Label every ticket you touch

A ticket you file or work carries your label, so your view shows it.

- `task create --labels "<your name>,brain-medium"`
- `hypertask task update <ticket> --labels ...` only adds or replaces the labels you name; keep the others.
- A ticket of yours found on another view gets your label.
- A label can classify work and name a chat at the same time: a chat named Triage owns its Triage cards.
- A ticket another chat owns moves to that chat's label. Tell that chat.

Never invent a label for a person, and never use Valentin's name as a label.

## Owner wakeups

Each owner arms its own `agent-loop` with a read-only `board-check` command,
passing its board, label and agent token. See [board.md](board.md#per-owner-board-checks).
The check reports work; the owner decides what to do and moves its own cards.
There is no host-wide board sync or wake registry. A loop only wakes its own
idle Multibot session and stops when the owner's exit condition is met.

Host cleanup is independent of views: `vps-tidy.timer` runs `host-tidy --apply`
at 03:00 daily. No chat needs to load the deleted cleanup skill or run a daemon.
