# Views and labels

Own a view and filter label named exactly like your Multibot chat. Use the repo name only when it has one chat. Agent name and session title use the same string; see `identity.md`.

```sh
hypertask view list --project <board>
hypertask view create --project <board> --title "<your name>" --label "<your name>"
```

Create only if missing. Work from your view, not the whole board.

View owners scope their loop to the saved view with `agent-loop check board --board <board> --view "<slug-or-title>"`; only dedicated single-session whole-board owners use `agent-loop check board --board <board> --whole-board` (which counts unassigned cards). Hooks and `agent-loop` reject unscoped loops and `--whole-board` on shared boards.

## Board line

Project notes carry `Hypertask board: <board id>`. The board is per repo; without a label override, the owner resolves its label from its own Multibot name. Never borrow another chat's name or loop target.

A one-chat repo may use `Hypertask board: <board id>, label: <label>`. That label wins over the resolved name; do not use a shared repo line to redirect other chats.

## Ticket labels

Every ticket you file or work carries your label. Create with `--labels "<your name>,brain-medium"`; keep unrelated labels on updates. Add your label to your tickets found in other views. If another chat owns the work, use its label and tell it.

Never invent a label for a person or use Valentin's name. Owner wakeups use read-only checks; the owner decides and moves cards. Views do not run host cleanup or board sync.
