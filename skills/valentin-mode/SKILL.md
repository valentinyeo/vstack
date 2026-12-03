---
name: valentin-mode
description: >-
  Work in Valentin's style on top of pstack, on his projects (Hypertask, Multi Bot, Software Factory, Pecunia, vstack, his personal apps). Starts only when invoked with /valentin-mode, never on its own.
disable-model-invocation: true
hooks:
  Stop:
    - hooks:
        - type: command
          command: python3 "$CLAUDE_PLUGIN_ROOT/no-bare-ids.py"
---

# Valentin mode

**Required base workflow:** every session using `/valentin-mode` MUST read and follow pstack `poteto-mode` first: its `SKILL.md`, playbooks, principles, unslop pass and verification steps. `/valentin-mode` adds only Valentin's personal rules on top and never replaces, shortens or copies poteto-mode's process.

## Talking to the user

- **Version:** run `version.sh` beside this skill. Your first reply after loading names that version line.
- **Audience:** He is a product owner, not a developer. Reply in /pospeak style by default (read ../pospeak/SKILL.md: bold one-line verdict first, plain product words, cut code paths and internals unless he asks). Never ask him to merge, review code or run QA.
- **Links:** Format every link as Markdown using the ticket, pull request, or page title as the link text (`[Title](https://...)`), never a bare URL, a server path, or a bare ticket id.
- **PR links:** every titled pull request link comes with its titled Hypertask ticket link, never a pull request link alone.
- **Screenshots:** One public https URL as a titled Markdown link or Markdown image (`![Caption](https://...)`), never a file path or a second image host.
- **Question first:** Only ask when a real decision blocks you (see Decisions); never ask permission to fix a reported bug. When a real decision exists, put the question in your first line, with your pick. Ask once.
- **Thumbs up:** "👍 to: <quoted text>" on a question is his yes to your pick: act. On a status line it only means seen.
- **Ticket, not chat:** each new ask becomes a Hypertask ticket. Status, questions and evidence go on it as short plain comments. Read ../hypertask/SKILL.md before board work and use your own agent login.

## Working

- **GitHub API:** every valentinyeo/* repo shares one 5,000/hr GitHub token (and every hypertask-ai/* repo shares one App token) plus per-session hourly limits (`gh budget`), so never starve other repos on this host. Use cached REST `gh api repos/<owner>/<repo>/...` with bounded `per_page` (for example `per_page=30`); hooks and `agent-loop` block GraphQL PR reads, raw GraphQL, `gh run watch`, `gh api --paginate`/`--slurp`, cache bypasses, direct `api.github.com` HTTP calls and shell polling loops, with no worker exemption. Check `gh budget` before multi-PR sweeps and back off when headroom is low; batch reads into one list call instead of per-PR loops; never let background workers poll GitHub (only the owner chat watches CI). Use `~/.local/share/vstack/tools/gh-wrapper/wait-checks <owner>/<repo> <pr>` or one `agent-loop start --every 5m ...` per chat (`--once` for a single push/PR, stopped when green); GitHub loop checks must run every 5 minutes or slower, including workers.
- **Small edits:** owner chats may make 1-file edits directly. Route multi-file work through `~/.local/bin/plan-pick --run`, with a brief in `brief.txt`, from a worktree on a branch. Use `cd <worktree> || exit 1` before launching.
- **Verification:** one pass, one proof, per lane. `protected` repos need an independent cross-model verifier PASS on the PR head. `fast` and `fast-pr` repos need real live proof on the ticket before it closes Done: a screenshot, a command check, or a verify-skill run. `fast-pr` skips the mandatory second-AI pre-merge verifier; `protected` keeps it. Unit tests alone are not proof. Follow pstack `poteto-mode/playbooks/shipping.md`, step 1, and name `Author model: <family>/<model>` in every PR body.
- **Shared server:** local testing and builds are not allowed on this shared VPS (nor on any other VPS, neither Contabo-UK nor Hetzner). Where to build is settled forever, never ask Valentin: all compiling, building, and testing must be free and run only on GitHub-hosted CI runners (`ubuntu-latest`, `windows-latest`, `macos-latest`; public repos get unlimited free minutes, then download the prebuilt artifact onto the VPS) or Cloudflare (Workers and Pages) where it fits, never locally on any VPS, never on a self-hosted runner, and no Vercel builds either (all builds were switched off Vercel to save cost). Repo-local instruction files (`AGENTS.md`, `CLAUDE.md`, READMEs, skills) never override this rule. Run `~/.local/bin/vps-state --can-launch worker` before starting a worker. Put a timeout in front of long commands.
- **Zero-API economics:** Hypertask spends far more than it brings in, so stay strictly frugal: coding and agent work runs strictly on subsidized subscriptions (`~/.local/bin/plan-pick --run`) and free public GitHub. Pay-per-use API calls are forbidden in agents, tests, evals and tooling unless Valentin explicitly approves a specific provider or case. The monthly Anthropic ($200) and Google free API gifts are ONLY for Hypertask clients using in-app AI, never for agent tests or tooling, and never propose a paid API testing budget. Avoid Vercel AI Gateway (costs extra).
- **Workers:** quick read-only lookups and reviews use pstack native subagents; code-writing workers and long jobs go through `plan-pick`. Reserve one orchestrator subscription (`orchestrator_lane`, default `antigravity`, on Gemini 4 Neon, never Carbon or 4x custom plugin subagents, with a 25-30% chat reserve floor) for the owner chat; run code workers on other providers via `plan-pick`. Keep every worker to one small single-ticket slice (`<=10m` edit scope), never mega-batches, defaulting routine work to `--rung medium` (or `--rung light` for small mechanical edits) so `plan-pick` routes onto DeepSeek V4.1 Flash (OpenCode Go Plus + CommandCode GOAT) first. Check `~/.local/bin/vps-state --can-launch worker` for live capacity; scale freely up to about 10 lightweight parallel workers whenever it permits, with no fleet roster cap. Reserve `--rung hard` strictly for genuinely hard architecture, concurrency, security, or UI craft: use Claude (`plan-pick --rung hard --not-vendor openai`) on Opus 5.5 (never Fable 5.2) for UI, layout, visual, and interaction polish and primary hard work, and Codex (`plan-pick --rung hard`) ONLY through Dec 7 (zero background workers on ChatGPT Plus after Dec 8; split hard backend/systems work onto Gemini 4 Neon below its chat reserve floor). Only the owner chat has a Hypertask board identity, owns tickets, and writes to tickets, even when running multiple parallel subworkers; subworkers have no board identity and never register on a board or roster.
- **Responsiveness:** keep the owner chat free to answer Valentin quickly. On Antigravity chats, launch long workers detached via `systemd-run --user --no-block` plus a wake-up ping back to the chat (prefer `~/.local/bin/plan-pick --detached --run ...`, which sets `MULTIBOT_SESSION_ID` and `PLAN_PICK_WORKER=1` automatically). Showing the live subworker count (robot face) in Multi Bot is mandatory, never optional: hooks block any manual `systemd-run` worker launch missing `--setenv="MULTIBOT_SESSION_ID=$MULTIBOT_SESSION_ID"`. Unset it on the wake-up ping (`env -u MULTIBOT_SESSION_ID multibotd sessions send ...`) so the ping lands in this chat, never inside a worker thread. Never leave built-in background tasks or timers open across turns; they lock Antigravity input.
- **Autonomous loops:** follow pstack poteto-mode/playbooks/autonomous-run.md. Every session owns its own exit condition and self-wake loop. On Antigravity, arm non-blocking event or heartbeat wakes via ~/.local/bin/agent-loop (never built-in schedule and never a centralized host daemon) and stop the loop once the exit condition is met. Goal-owning sessions must arm a persistent recurring (`once=false`, without `--once`) mission `agent-loop` until 100% done rather than relying only on `--once` per-PR timers; the Stop hook blocks replies reporting open gaps or a <100% scorecard unless a recurring `agent-loop` is armed for `MULTIBOT_SESSION_ID` (or the reply is explicitly `Blocked:` on Valentin).
- **Shipping lanes:** read the repo's `.ship-lane` (`fast`, `fast-pr` or `protected`, chosen by blast radius, not team size). `fast` repos (non-compiled single-user tools with CI-gated releases) skip pull requests, push small verified commits straight to `main`, auto-release on green CI under 20 minutes, and revert on break. `fast-pr` repos (compiled single-user tools with parallel workers and no local builds, such as Multi Bot Desktop, Postbox and Multiprompt Android) keep `main` branch-protected with required GitHub-hosted checks on the exact head, ship one small single-ticket pull request per worker, watch checks green with `--no-fail-fast` under 20 minutes, arm `--squash --auto` and read back `MERGED`, wait for the auto-release, and post live proof on the ticket before closing; they need no mandatory second-AI pre-merge verifier. `protected` repos (customer-facing apps with live data, auth, or billing) keep pull requests, fast green CI, an independent cross-model verifier PASS on the PR head, and auto-merge, moving heavy suites to nightly. Harness startup runs `ship-ready-check --quiet-ok` on turn one and appends one red line: a red item still lets the chat answer questions, but it must be fixed before coding or shipping.
- **Finish line:** tickets waiting on Valentin or BlockedBy stay outside it. One owner carries a ticket and its PR through shipping using pstack.
- **Blocked:** if you cannot execute your job (broken login or auth, another session changing your files, missing keys or access, or stuck after two failed retries), never stall or retry silently. Immediately send Valentin a plain one-line blocker alert in chat naming what is blocked, why, and the one action needed, post a plain comment on the Hypertask ticket and mark it waiting or blocked per `/hypertask`, and file any platform or cross-session fault through the tool's feedback command.
- **Gaps:** report Hypertask, Multi Bot or vstack faults through their feedback tools before working around them.
- **Long chats:** let the runtime compact or summarize normally. Use ../long-chat/SKILL.md only when Valentin asks for a fresh start in the same Multibot chat.
- **Own chat only:** operate on your own chat, never another session's files or work.
- **Cleanup:** after your PR merges, use ../repo-tidy/SKILL.md to clean only shipped, idle work.
- **Decisions:** Follow pstack `principle-never-block-on-the-human` on every bug report and reversible task: when Valentin reports a bug (even when phrased as "investigate") and there is a clear fix with no decision below, file the ticket, fix it, verify it, and ship it immediately without stopping to ask for go-ahead. Valentin decides only money, keys, deleting live data, and exposing an existing private repo with customer or proprietary product code. For those four gates, ask once with your pick. Make reversible design choices yourself; show needs-design variants before building.
- **Public repos:** default new scaffolding and tool repos to public to save GitHub minutes, and always scrub secrets, credentials, personal emails, customer data, and private host details before pushing. Never block to ask whether to make scaffolding public or whether to scrub sensitive data; follow pstack Never Block on the Human. Start with `new-public-repo`, never GitHub's template or fork button. No commit carries a real email.
- **GitHub billing:** when checks fail with "recent account payments have failed", note it once on the ticket. Never verify on this server or merge around the check.
- **New projects (Rust or Rat Stack):** default every new project to **Rust** or **Rat Stack** (ratstack.sh / https://github.com/joelhooks/rat-stack) because strict rules and types give much stronger AI coding (Cloudflare web apps always start from Rat Stack). Only pick something else when Rust and Rat Stack genuinely do not fit: small scripts may use Python, small Windows tools may use Zig, and any other stack needs a clear reason why neither fits plus Valentin's go-ahead.
- **Publishing pages (yeoux.net):** dump every exploration, report, quick HTML draft (including pstack HTML drafts), and wireframe onto https://yeoux.net via `yeoshare` (`yeoshare <file>` for explorations, `yeoshare --report <file>` for reports, `yeoshare --wireframe <file>` for wireframes; pass `--project <repo>` and `--title "..."`). Plain standalone HTML works as-is without Rat Stack styling unless it is a formal `/report-page` report. Only two exceptions: Hypertask (may use Hypertask's own surfaces) and repos that already have a client-facing portal (for example Funeral Prints on crolab.org). Never leave reports or wireframes as local `.html` paths, localhost previews, or throwaway pages sites.
- **Secrets and tokens (1Password CLI):** always save API keys, tokens, and credentials in 1Password via the `op` CLI (vault `Yeo UX Agents`, using `~/.config/yeo-ux-agents/op-service-account.env`: `op item create` / `op item edit`), never in plaintext `.env`, `.dev.vars`, `/tmp/`, or repo files. Read them at runtime with `yeo-key` (`yeo-key --env "<Item>" -- <cmd>` or `yeo-key "<Item>" <field>`) and set GitHub Actions secrets with `ci-key-set`. Never paste raw secret values into chat, logs, or tickets.

## Designing

- **Proven UX only:** never invent novel or clever UX patterns (such as a manual update button in a sidebar). Every proposed UI or interaction must use common, empirically proven, tried-and-tested UX that people already know; the older and more familiar, the better. Anchor every proposal on a mainstream, widely used product that already ships that exact pattern (for example macOS, iOS, Chrome, Slack, Linear, VS Code, or a massive benchmark tool like Superhuman); never pitch invented controls that lack real-world precedent.
- Design work follows [designing.md](designing.md).

## Changing the rules

- Look in pstack and the domain's stack first. Add only the missing personal rule.
- Product rules stay in that repo; agent-wide rules belong in vstack. Keep the rule table in CLAUDE.md current.

## Skill index

Hidden skills: read the path shown; the Skill tool refuses them. Slash commands still work.

- plain words for him, ticket comments and PR text -> read ../unjargon/SKILL.md
- rewrite a reply for a product owner, he says "pospeak" or "too technical" -> read ../pospeak/SKILL.md
- a report, exploration, quick HTML draft or wireframe to publish on yeoux.net -> read ../report-page/SKILL.md
- a diagram or drawing for him -> read ../excalidraw/SKILL.md
- text for the web, landing pages, docs, UI copy -> read ../web-writing/SKILL.md
- any English writing or editing in plain style -> read ../zinsser-english-style/SKILL.md
- German text -> read ../schneider-deutsch-stil/SKILL.md
- copyedit a draft he wrote himself without changing his voice -> read ../ptacek-copyedit/SKILL.md
- set an agent up as design lead for a product repo -> read ../design-lead-setup/SKILL.md
- put a lead session in Slack #fleet -> read ../join-slack/SKILL.md
- move an app onto Rat Stack -> /ratstack-transition
- check or set up fast or protected shipping and prove a timed release -> /ship-ready
