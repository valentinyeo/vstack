---
name: verify
description: >-
  Prove a vstack checkout still works the way a chat uses it, with read-only
  steps that run in under a minute and write nothing outside a scratch HOME.
  Use before closing a vstack ticket Done, or when a change touched hooks,
  skills, scripts or install. Fails when a readiness check, a hook self-test or
  a live board tool stops behaving.
---

# Verify vstack

The user of vstack is a chat on this server. These steps drive the tools a chat
drives; none of them mutate the real HOME, the server or a board.

1. Version: `sh skills/valentin-mode/version.sh` prints one
   `valentin-mode vNNN (latest)` line. No line means a chat cannot tell which
   rules it runs, so stop here.
2. Startup hook: `python3 hooks/harness-start.py --self-test` prints
   `harness-start self-test ok`. It covers the version line, the update line and
   the turn-one readiness audit.
3. Every other hook: `for h in hooks/*.py; do python3 "$h" --self-test; done`.
   Each prints its own ok line. A traceback names the hook a chat runs first.
4. Skills: `python3 scripts/skill-validate.py` prints `PASS`. A finding names the
   skill and the line a chat would fail to load.
5. Readiness: `python3 skills/ship-ready/ship-ready-check --repo . --home "$(mktemp -d)"`
   prints five `OK` rows, or names the rows a chat is missing before it can ship.
   The same repo with `--quiet-ok` prints nothing.
6. Board tooling loads, read only: `python3 scripts/board-check --help` prints its
   usage, and `python3 scripts/agent-loop list` lists registered loops or
   nothing. Neither call writes to a board or arms a timer.
7. Scratch install: `bash tests/install.sh` on a GitHub-hosted runner only. It
   installs into a throwaway HOME and proves the links a chat follows resolve.

Paste the command and its last line on the ticket rather than the words "tests
pass". Anything that edits a real HOME, pushes, or writes to a board belongs to the ship
skill, not here.
