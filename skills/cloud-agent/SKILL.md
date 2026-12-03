---
name: cloud-agent
description: >-
  Send a coding brief to a vendor cloud agent (Codex, Claude) instead of running it on this server, and get back the agent link and pull request. Use when starting a code worker, when the server is busy, when pstack asks for environment "cloud", or at /cloud-agent.
---

# Cloud agent

Send repo-only code workers to Codex cloud. Work needing the QA phone, local apps, board logins or unpushed files stays here. Owner chats stay here on Claude. Claude cloud is for Claude-native jobs only, after `plan-pick --claude-helper` exits 0. Cursor is disabled.

Push the branch first: cloud agents cannot see local files. Put everything needed in the brief, including `Owner chat: <your chat name>`, and require that line in the PR body.

```sh
skills/cloud-agent/cloud-agent codex --repo <checkout> --brief brief.txt --env <codex env>
```

Launch as a tracked background job. Verify its PR diff and checks before accepting the work.

The launcher checks `~/.local/bin/plan-pick --lane-ok <vendor> --cloud` before preflight. A refusal exits 75. A missing picker warns and permits launch; an old or broken picker refuses. Install token-ladder's `--lane-ok` support before retrying.

## One-time setup

- Codex needs a repo environment at https://chatgpt.com/codex. Copy its `environment_label` from `codex cloud list --json` into the config map `{"owner/repo": "<label>"}`. The launcher reports the map path.
- Claude needs the Claude GitHub App so its session can push.
