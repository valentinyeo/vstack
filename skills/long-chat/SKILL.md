---
name: long-chat
description: >-
  Use only when the user explicitly asks to hand over and start fresh in the same Multibot chat.
---

# Manual handover

1. Finish or stop running background jobs, or note them and how to resume them in the handover.
2. Write `~/.local/state/long-chat/<session_id>.md`, using this chat's session id. Keep it under about 6000 characters.
   The first line must be: If valentin-mode is not loaded in this chat, read ~/.claude/skills/valentin-mode/SKILL.md in full first.
   Also record whether valentin-mode was loaded in the old chat. Include the goal, ticket and PR URLs, running jobs, decisions, next step, and blockers.
3. Run `mp-fresh --handover <file>` with that handover file.
   If it exits 0, end the turn so Multibot can start fresh in this same chat.
   If it fails, tell the user the error directly.
