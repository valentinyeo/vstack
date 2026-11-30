# Valentin mode

Personal voice and routing rules supplement pstack without a second work loop.

## Sub-features

- One-file owner edits are allowed; multi-file work uses `plan-pick --run`.
- The Stop hook rejects bare ticket ids, bare or untitled URLs, and PR links without ticket links. Links use the ticket, PR, or page title; screenshots use a titled Markdown link or Markdown image. Code blocks, inline code outside links, and quoted lines are exempt.
- Startup context names the version and asks Antigravity to read the skill.
- Codex gets only the heavy-build guard from `config/codex-hooks.json`, not a startup hook.
- Pi reads the version through its own startup extension.

## How to get to it (user POV)

Load `/valentin-mode` and follow its personal rules and skill index.

## Driving it with verify-vstack

Run `.claude/skills/verify-vstack/tools/valentin-mode/run`. It exercises startup
and the actual Stop hook with temporary transcripts, including malformed input.

## Gotchas

The skill has no PreToolUse hook or transcript retry sleep. The Stop hook is a
symlink to the shared implementation in `hooks/no-bare-ids.py`.
