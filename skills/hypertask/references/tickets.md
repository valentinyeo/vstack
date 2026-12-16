# Tickets and comments

## Scope

File one ticket before each unit of work: branch, PR, worker, bug, missing capability or rule correction. Search first; link separate problems rather than combine them. Answers and status updates belong on existing tickets or in chat.

Shared vstack, house-rules or pstack setup faults go to `vstack-feedback` on board 13556. Hypertask faults use `hypertask feedback`; see `cli.md`.

## Ticket parts

- Title names the user-visible change, not code.
- Problem has 2 to 4 short bullets; quote Valentin when he asked.
- Fix says what we do in plain words.
- Done when names proof for each check.
- Risk gives the worst case and undo.
- Decision is one marked Question or none.
- Now is the first line while he must act; keep it current.
- Result records the outcome in 3 to 4 bullets.

Name the app and screen. Exactly one brain label is required: brain-light for tiny obvious fixes, brain-medium by default, brain-hard for hard bugs or security, money and cross-system work, brain-extra-hard for rare auth/account integrity or security plus money. Runners skip extra-hard. Preserve other labels.

## Two lanes

Human text includes titles, descriptions, question/qa/done comments and any mention of a person. Evidence, results, verdicts and closure always belong here, never in the agent log.

- Run pospeak first. Aim for at most 8 words per sentence; the guard rejects over 12.
- Answer first in product-owner words. No paths, function names, logs or transcript paths.
- Use full clickable proof URLs and attachments, not server paths or embedded images.
- Wrap descriptions and comments in HTML blocks. Start comments with a bold lede in a p tag; one idea per paragraph, lists for multiple items. Never bare text or runs of br tags.
- Ticket links show the full URL: `https://app.hypertask.ai/detail/project-<board>/<n>`, never a bare key.
- Fix comments with `hypertask comment update <id> --text`; do not delete and repost or repeat unchanged status.

Mentions need real markup, not plain names:

```html
<span data-type="mention" class="mention" data-id="Full Name" data-label="name-<userId>" data-mention-suggestion-char="@">Full Name</span>
```

Get userId from comment creatorId or an existing mention. Read back to check name-<userId> survived.

Agent coordination uses `hypertask activity add <ticket> --text`. Plain text only. Claims, Next, branches and resume commands go here; no proof or done summaries.

## Progress comments

Every changed stage gets a short people comment with `comment add --kind qa`, or `--kind done` at closure. Say what changed, what happens next and link proof:

- Start: current work and next update.
- PR: its link.
- Checks: run link and next action.
- Verifier: verdict and report link.
- Live: screenshot or video link.
- Blocked: obstacle and who acts.

Do not create or archive tickets, or mention people, unless the owner requested it or this skill requires it. Never touch Done tickets.

## Questions

Keep one open Question, marked as blocker; retire older ones. Use blank lines between these parts:

```text
What this is: <4 to 8 short lines about the app and what changes>
Question: **<yes/no question?>**
My recommendation: Yes|No.
Why: <one line>
Yes: <what happens>
No: <what happens>
```

The explanation comes first; the recommendation immediately follows the question. Include evidence links and amounts for money asks. Ask only when the answer can act today. Never ask for rule exceptions, test locations or tool permission.

Only Chief Of Staff and the board lead set Valentin as waiting person. Runners use their lead, then Chief Of Staff after two hours without a live lead. His thumbs-up accepts the recommendation; act, then clear waiting person and red border. Clear stale marks when work moves.

## File or onboard

For `/hypertask <problem>`, extract image, PDF and screencast URLs as attachments. Search `hypertask task search "<keywords>"`; reuse a matching ticket. Otherwise create:

```sh
hypertask task create --project <board> --title "<title>" \
  --description-file <file> --markdown --labels "brain-medium" [--attach <url> ...]
```

Polish a non-trivial ticket with `hypertask ai write "<prompt>" --project <board> --task <key> --mode task-writer --apply`. Polish a comment with `hypertask comment add <key> --kind qa --markdown --improve --body "<text>"`.

Take it with `hypertask agent take <ticket> --project <board>`, then onboard:

1. Read `hypertask task get <key>`, comment list and task agent-log. For a URL-only input, find the key via task list on that board.
2. Move to its working column; see `board.md`. Add yourself as assignee without replacing others.
3. Record this session's resume command once in the agent log.
4. Print `/rename PREFIX-NNN | <Full Title>` and start without waiting.

Reply with the full ticket URL. Runners put it in a comment. Only HT Product Lead opens it in Valentin's browser when mentioning it.

Before human-lane writes, run `skills/hypertask/scripts/ticket-lint <file>`; use `--old <file>` on edits to check new lines. Run it manually if no wrapper does. Closure leads with the bold outcome, one proof line, "Nothing to decide." and the change link.
