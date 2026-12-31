#!/usr/bin/env python3
"""Stop guard: a reply to Valentin names the work in plain words, never a bare ticket number.

Valentin, 2026-11-22: "they must not just constantly give me IDs for tickets. SOFT-3072 means nothing to me.
am i supposed to memorize this?" valentin-mode already said "Full https:// URLs, never a server path or a
bare ticket id", in markdown only, and chats broke it all day. A ban in markdown is not a ban, so the rule
comes with a check: the reply must not show a key like ABCD-123 unless it sits inside a full https:// link.

Valentin, 2026-11-24: "agents must reply with hypertask tickets and pr urls, never JUST pr urls". So a
reply that shows a github.com/<owner>/<repo>/pull/<n> link must also show an app.hypertask.ai/detail/ link.
Every visible URL must now be a Markdown link labelled with the ticket, pull request, or page title.
Bare URLs and links labelled only with a URL, number, ticket key, or generic word are blocked.

What is ignored, because it is not a ticket named at him:
  - code blocks and inline code, where a key is part of a command
  - his own words, quoted with a leading ">"
  - anything inside a full https:// URL, which tells him where the ticket is
  - encoding and standard names such as UTF-8 and SHA-256

A reply that diagnoses a clear reversible bug and then stops to ask Valentin for go-ahead is blocked too.
It names the ask and points at pstack principle-never-block-on-the-human: file it, fix it, ship it.
A reply that mentions money, keys, deleting live data, exposing a private repo, or a design choice passes,
because those five are where stopping is the right move.

A reply that proposes a paid API testing budget, or agent tests on the client-only Anthropic or Google
free gifts, is blocked too (zero-API economics, VSTA-401). Refusals and client-only facts pass.

A reply that points Valentin at a local .html file or a localhost HTML preview is blocked too (VSTA-416):
reports, explorations, quick HTML drafts and wireframes belong on https://yeoux.net through yeoshare,
which is the default hub for every repo and agent. Hypertask's own surfaces and an existing client
portal such as crolab.org are the only exceptions.

A goal-owning session that reports open gaps or a <100% scorecard and stops is blocked too (VSTA-420)
unless it armed a persistent recurring (once=false) agent-loop for its MULTIBOT_SESSION_ID, or the reply
is explicitly `Blocked:` on Valentin. See hooks/mission_loop_guard.py.

A reply that re-asks a policy decision the repo already settled and shipped is blocked too
(VSTA-421), and the settled decision, its date and its live evidence are quoted back. The decisions
live in `<repo>/.claude/reference/settled-decisions.json`, read from the hook payload's `cwd`.
See hooks/settled_decisions_guard.py.

Declared in skills/valentin-mode/SKILL.md's Stop hook. Reads the last assistant
reply directly and fails open on missing or unreadable transcripts.

no-bare-ids.py              hook mode, reads hook JSON on stdin
no-bare-ids.py --self-test
"""
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mission_loop_guard import MISSION_LOOP_MESSAGE, mission_loop_violation  # noqa: E402
from settled_decisions_guard import (SETTLED_DECISION_MESSAGE,  # noqa: E402
                                     settled_decision_reasks)
from stack_guard import STACK_REPLY_MESSAGE, off_stack_new_project_pitches  # noqa: E402
from secret_storage_guard import STALE_KEY_CACHE_MESSAGE, stale_key_cache_block  # noqa: E402
from verification_skill_guard import verification_reply_block
from reply_brevity_guard import (REPLY_BREVITY_MESSAGE, reply_brevity_violations,
                                 YEOUX_MARKDOWN_MESSAGE, YEOUX_IMAGE_MESSAGE,
                                 yeoux_markdown_links, yeoux_image_links)

OP_TOKEN = re.compile(r"ops_eyJ[A-Za-z0-9_-]{20,}")
OP_TOKEN_MESSAGE = ("BLOCKED by no-bare-ids: remove the 1Password service account token from your reply. "
                    "Never paste secrets; use yeo-key (read/inject) or yeo-key-set (save/rotate).")
KEY = re.compile(r"(?<![A-Za-z0-9_/-])([A-Z]{2,6}-\d{2,6})(?![A-Za-z0-9_])")
FENCE = re.compile(r"^[ ]{0,3}(?:(?P<backticks>`{3,})(?!`)[^`\n]*|(?P<tildes>~{3,})(?!~)[^\n]*)"
                   r"(?:\n|\Z).*?(?:^[ ]{0,3}(?:(?P=backticks)`*|(?P=tildes)~*)[ \t]*(?:\n|\Z)|\Z)",
                   re.M | re.S)
INLINE = re.compile(r"(?<!`)(?P<ticks>`+)(?!`)(?P<code>[^\n]*?)(?<!`)(?P=ticks)(?!`)")
URL = re.compile(r"https?://\S+")
LABEL = r"(?:[^\[\]\n]|\[[^\[\]\n]*\])*"
LINK_TOKENS = re.compile(
    INLINE.pattern
    + r"|^[ \t]{0,3}\[(?P<def_label>[^\]\n]+)\]:[ \t]*<?(?P<def_url>https?://[^>\s]+)>?"
      r"(?:[ \t]+(?:\"[^\"\n]*\"|'[^'\n]*'))?[ \t]*$"
    + r"|(?P<image>!?)\[(?P<label>" + LABEL + r")\]\((?P<url>https?://(?:[^\s()<>]|\([^()\s<>]*\))+)"
      r"(?:[ \t]+(?:\"[^\"\n]*\"|'[^'\n]*'))?[ \t]*\)"
    + r"|(?P<ref_image>!?)\[(?P<ref_label>" + LABEL + r")\]\[(?P<ref>[^\]\n]+)\]"
    + r"|(?P<raw_url>https?://\S+)", re.M)
PR_LINK = re.compile(r"https?://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pull/\d+")
TICKET_LINK = re.compile(r"https?://app\.hypertask\.ai/detail/")
# Names of encodings and standards that look like a ticket key and are not one.
NOT_A_TICKET = frozenset({"UTF-8", "UTF-16", "SHA-1", "SHA-256", "SHA-512", "ISO-8601", "AES-256",
                          "RSA-2048", "BASE-64", "HTTP-2", "IPV-6"})
MESSAGE = ("BLOCKED by no-bare-ids: your reply names ticket numbers to Valentin: {ids}.\n"
           "Name the work in plain words. If he needs the ticket, give a titled Markdown link.\n"
           "For example: \"[Idle-stop removal](https://app.hypertask.ai/detail/project-2060/3072)\"\n"
           "Drop the key from the sentence, or replace it with that titled link, then send the reply again.")
PR_MESSAGE = ("BLOCKED by no-bare-ids: your reply links a pull request with no ticket link: {links}.\n"
              "Every pull request link comes with the Hypertask ticket link for that work, never alone.\n"
              "For example: \"[Remove idle-stop hook (#378)](https://github.com/valentinyeo/vstack/pull/378)\" "
              "for \"[Idle-stop removal](https://app.hypertask.ai/detail/project-13556/213)\".\n"
              "Add the titled Markdown ticket link, then send the reply again.")
URL_MESSAGE = (
    "BLOCKED by no-bare-ids: your reply shows bare or untitled URLs to Valentin: {urls}.\n"
    "Format every link as Markdown with the ticket, pull request, or page title as the link text, never a bare URL or number.\n"
    "For example: \"[Idle-stop removal](https://app.hypertask.ai/detail/project-2060/3072)\" or "
    "\"[Remove idle-stop hook (#378)](https://github.com/valentinyeo/vstack/pull/378)\".\n"
    "Replace each bare or untitled URL with a titled Markdown link, then send the reply again."
)
# Valentin, 2026-12-03 (VSTA-416): agents kept dumping reports, quick HTML drafts and wireframes onto a
# local disk or a localhost port, where they die with the machine. yeoux.net is the default hub for
# every repo and agent, so a visible local .html path or localhost HTML preview is blocked.
LOCAL_HTML_MESSAGE = (
    "BLOCKED by no-bare-ids: publish reports, explorations, quick HTML drafts and wireframes to "
    "https://yeoux.net via yeoshare (--exploration / --report / --wireframe --project <repo> "
    "--title '...') instead of sending local HTML paths or localhost links: {paths}. "
    "(Exceptions: Hypertask, or an existing client portal like crolab.org.)"
)
LOCAL_HTML = tuple(re.compile(pattern, re.I) for pattern in (
    r"file:///[^\s)>\]\"']+\.html?(?:[#?][^\s)>\]\"']*)?",
    r"(?<![A-Za-z0-9_/.:-])/(?:tmp|home|var|Users|private/tmp)/[^\s)>\]\"']+\.html?"
    r"(?:[#?][^\s)>\]\"']*)?",
    r"https?://(?:localhost|127\.0\.0\.1)(?::\d+)?/[^\s)>\]\"']*\.html?"
    r"(?:[#?][^\s)>\]\"']*)?",
))
# A reply that diagnoses a clear reversible bug and then asks Valentin for go-ahead wastes his turn.
# pstack principle-never-block-on-the-human says: file it, fix it, verify it, ship it, report it.
GO_AHEAD_MESSAGE = (
    "BLOCKED by no-bare-ids: your reply stops to ask Valentin for go-ahead on a clear reversible fix: {phrases}.\n"
    "Follow pstack principle-never-block-on-the-human: file the ticket, fix it, verify it, "
    "and ship it now, then report the shipped result.\n"
    "Only stop to ask when money, keys, deleting live data, or exposing a private repo is at stake."
)
# Each pattern names the ask itself, so the message can quote what it caught.
GO_AHEAD = tuple(re.compile(pattern, re.I) for pattern in (
    r"\breply\s+\S[^\n]{0,60}?\s+if you want me to\s+(?:fix|ship|apply|patch|implement|land|merge|deploy)\b",
    r"\b(?:if|once|when)\s+you want me to\s+(?:go ahead (?:and|with) (?:fix|ship|the fix)|"
    r"fix|ship|apply|patch|implement|land)\b",
    r"\b(?:want me to|should I|shall I|would you like me to)\s+(?:go ahead (?:and|with) )?"
    r"(?:fix|ship|apply|patch|implement|land)\b",
    r"\b(?:let me know|say the word|confirm|give (?:me )?the go[- ]ahead)\s+"
    r"(?:if you want me to |to |before I |and I |and will )?(?:fix|ship|apply|patch|implement|proceed with the fix)",
))
# The four decisions Valentin keeps, plus a design choice, all make an ask legitimate.
GO_AHEAD_GATES = tuple(re.compile(pattern, re.I) for pattern in (
    r"\b(?:money|billing|costs?|pricing|price|paid|upgrade|spend|spending|charges?|subscription|invoice)\b",
    r"\b(?:api key|keys?|secrets?|tokens?|credentials?|rotate|rotating)\b",
    r"\b(?:delet|drop|wip|purg|destroy)\w*\b.{0,40}\b(?:live|prod|production|database|data|table|bucket|repo)\b",
    r"\b(?:live|prod|production|database|data|table|bucket|repo)\b.{0,40}\b(?:delet|drop|wip|purg|destroy)\w*\b",
    r"\b(?:expose|exposing|public|open[- ]source)\w*\b.{0,40}\b(?:private|repo|customer|proprietary)\b",
    r"\b(?:private|proprietary)\b.{0,40}\b(?:expose|exposing|public|open[- ]source)\w*\b",
    r"\bprivate\s+repo\b",
    r"\bneeds-design\b|\bvariants?\b|\boption [a-z0-9]\b|\bwhich (?:approach|option)\b|\btrade-?offs?\b",
))
# Valentin, 2026-12-02 (VSTA-401): Hypertask spends far more than it brings in, so stay strictly frugal. A chat proposed "a hard-capped $5 per task and $25
# per week testing budget" and letting agents test on the $200 Anthropic credit. Both are off the table.
PAID_API_MESSAGE = (
    "BLOCKED by no-bare-ids: your reply proposes paid API use for agent work: {phrases}.\n"
    "Zero-API economics: pay-per-use API usage is forbidden unless Valentin explicitly approves a specific "
    "provider. The $200 Anthropic and Google free gifts are strictly for Hypertask clients, never agent tests. "
    "Never propose paid API testing budgets.\n"
    "Run tests on GitHub-hosted CI and agent work on subscriptions via ~/.local/bin/plan-pick --run, "
    "then send the reply again."
)
API_BUDGET = re.compile(r"\bmicro[- ]?budgets?\b|\b(?:test(?:ing)?|evals?|QA|API|overflow)[- ]"
                        r"(?:budgets?|caps?|allowances?)\b", re.I)
PER_UNIT = re.compile(r"[$€£]\s?\d[\d,]*(?:\.\d+)?\s*(?:/\s*|per\s+|a\s+|an\s+|each\s+)"
                      r"(?:task|run|test|eval|week|day|month|ticket|job|PR)s?\b", re.I)
TEST_WORDS = re.compile(r"\b(?:tests?|testing|evals?|QA|API|budgets?|caps?|capped)\b", re.I)
API_CONTEXT = re.compile(
    r"\b(?:APIs?|LLMs?|tokens?|models?|agents?|subagents?|workers?|evals?|verifiers?|"
    r"benchmarks?|openrouter|anthropic|openai|deepseek|claude|gemini|codex|vercel|pay[- ]per[- ]use)\b",
    re.I,
)
CLIENT_GIFT = re.compile(r"\b(?:anthropic|claude|google|gemini)\b[^.\n]{0,40}\b(?:credits?|gifts?)\b"
                         r"|\b(?:credits?|gifts?)\b[^.\n]{0,40}\b(?:anthropic|claude|google|gemini)\b"
                         r"|\$200\b[^.\n]{0,30}\b(?:credits?|gifts?)\b", re.I)
AGENT_USE = re.compile(r"\b(?:agents?|tests?|testing|evals?|QA|tooling|workers?|benchmarks?|verifiers?)\b", re.I)
REFUSAL = re.compile(r"\b(?:never|not|no|forbidden|banned|blocked|only for|strictly|exclusively|reserved)\b"
                     r"|n't\b", re.I)
# Valentin, 2026-12-09 (VSTA-412): chats kept asking him where to build, or pitching Contabo or Hetzner
# builds, self-hosted runners and Vercel builds. Where to build is settled: free, on GitHub-hosted CI.
BUILD_LOCATION_MESSAGE = (
    "BLOCKED by no-bare-ids: never ask Valentin where to build, never propose VPS builds or self-hosted "
    "runners on Contabo/Hetzner, and never propose Vercel builds: {phrases}.\n"
    "All builds must be free: use GitHub-hosted CI runners (public repos get unlimited free minutes) or "
    "Cloudflare where it fits. Proceed without asking."
)
BUILD_REFUSAL = re.compile(
    r"\b(?:never|not|no|banned|forbidden|blocked|remove|removed|removing|off|away from|stop|stopped|avoid|"
    r"instead of|moved off|switched off|migrated off|replaced|dropped|ban|banning)\b|n't\b", re.I)
GITHUB_MINUTES_MESSAGE = (
    "BLOCKED by no-bare-ids: never propose raising GitHub Actions spending limits, paying for "
    "GitHub Actions minutes, or updating GitHub billing to keep a repo private: {phrases}.\n"
    "GitHub CI must stay free: public repos get unlimited free Actions minutes (scrub secrets, "
    "credentials, personal emails, customer data, and private host details first). Only ask "
    "Valentin before making an existing private repo public if it holds sensitive customer data "
    "or proprietary product code."
)
GITHUB_BUDGET_ACTION = re.compile(
    r"\b(?:raise|increase|bump|update|enable|set|lift|top[- ]?up|add)\b"
    r"[^.\n]{0,80}?\b(?:spending\s+(?:limits?|budgets?|caps?)|billing\s+limits?|"
    r"actions\s+(?:limit|budget|cap)|monthly\s+(?:spending\s+)?(?:limit|budget|cap))\b", re.I)
GITHUB_PAID_ACTION = re.compile(
    r"\b(?:buy|purchase|pay(?:\s+for)?|add|upgrade|top[- ]?up|subscribe(?:\s+to)?|renew|"
    r"update\s+(?:payment|billing))\b"
    r"[^.\n]{0,80}?\b(?:(?:github\s+)?actions\s+minutes|private\s+(?:ci\s+)?minutes|"
    r"paid\s+(?:actions\s+)?minutes|github\s+(?:plan|billing)|actions\s+plan)\b", re.I)
GITHUB_CONTEXT = re.compile(r"\b(?:github|actions|billing)\b", re.I)
BUILD_HOST_WORDS = r"contabo|hetzner|the vps|our vps|this vps|a vps"
BUILD_HOSTS = "(?:" + BUILD_HOST_WORDS + ")"
# An ask names the decision Valentin never makes, even when it names no host.
BUILD_ASKS = tuple(re.compile(pattern, re.I) for pattern in (
    r"\bwhere (?:should|shall|do you want|would you like|can) (?:we|i|us|me) (?:to )?"
    r"(?:build|compile|run ci|run builds)\b",
    r"\bwhere to (?:build|compile)\b.*\?",
    r"\b(?:should|shall|can|would you like) (?:we|i|us|me) (?:to )?(?:build|compile|"
    r"run a (?:self-hosted )?runner|host a runner|deploy) on (?:" + BUILD_HOST_WORDS + r"|vercel)\b",
))
# A pitch states a VPS or Vercel plan as if it were fine, so only a refusal word in that sentence saves it.
# Prebuilt uploads built on free GitHub Actions and `vercel git disconnect` are not paid Vercel builds.
PREBUILT_UPLOAD = re.compile(r"\bprebuilt\b|vercel\s+git\s+disconnect\b", re.I)
VPS_PITCHES = tuple(re.compile(pattern, re.I) for pattern in (
    r"\b(?:build|compile|run builds|host a runner|run a (?:self-hosted )?runner|"
    r"install a (?:self-hosted )?runner|set up a (?:self-hosted )?runner) on " + BUILD_HOSTS + r"\b",
    r"\bself-hosted runners? on " + BUILD_HOSTS + r"\b",
))
VERCEL_PITCHES = tuple(re.compile(pattern, re.I) for pattern in (
    r"\b(?:use|keep|switch to|move to|enable|run) vercel (?:for )?"
    r"(?:builds?|ci|deploys?|deployments?)\b",
    r"\b(?:build|deploy) (?:on|to|with) vercel\b",
))


def github_minutes_proposals(reply):
    """Sentences that pitch paid GitHub CI: spending limits, minutes, plans, or billing changes."""
    found = []
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", visible(reply)):
        sentence = " ".join(sentence.split())
        if not sentence or BUILD_REFUSAL.search(sentence) or sentence in found:
            continue
        budget = GITHUB_BUDGET_ACTION.search(sentence) and GITHUB_CONTEXT.search(sentence)
        paid = GITHUB_PAID_ACTION.search(sentence)
        if (budget or paid) and sentence not in found:
            found.append(sentence)
    return found


def build_location_asks(reply):
    """Sentences that ask where to build or pitch a VPS or Vercel build, in the order they appear."""
    found = []
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", visible(reply)):
        sentence = " ".join(sentence.split())
        if not sentence or BUILD_REFUSAL.search(sentence) or sentence in found:
            continue
        pitches = VPS_PITCHES if PREBUILT_UPLOAD.search(sentence) else VPS_PITCHES + VERCEL_PITCHES
        if any(pattern.search(sentence) for pattern in BUILD_ASKS + pitches):
            found.append(sentence)
    return found


def paid_api_proposals(reply):
    """Sentences that propose a paid API testing budget or spending the client-only gifts on agents."""
    found = []
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", visible(reply)):
        sentence = " ".join(sentence.split())
        if not sentence or REFUSAL.search(sentence):
            continue
        budget = API_BUDGET.search(sentence) or (
            PER_UNIT.search(sentence) and TEST_WORDS.search(sentence) and API_CONTEXT.search(sentence)
        )
        gift = CLIENT_GIFT.search(sentence) and AGENT_USE.search(sentence)
        if (budget or gift) and sentence not in found:
            found.append(sentence)
    return found


def visible(reply, strip_inline=True):
    """Remove code blocks and quoted lines, optionally retaining inline code for link labels."""
    text = FENCE.sub("\n", reply or "")
    kept = []
    for line in text.splitlines():
        if line.startswith("    ") or line.lstrip().startswith(">"):
            kept.append("")
            continue
        kept.append(INLINE.sub("", line) if strip_inline else line)
    return "\n".join(kept)


def readable(reply):
    """The reply with the parts that are not a ticket named at him taken out."""
    return URL.sub("", visible(reply))


def bare_ids(reply):
    """Every ticket key shown outside a full link, in the order it appears, without repeats."""
    found = []
    for key in KEY.findall(readable(reply)):
        if key not in NOT_A_TICKET and key not in found:
            found.append(key)
    return found


def bare_urls(reply):
    """Every bare or untitled URL, in appearance order, without repeats."""
    tokens = list(LINK_TOKENS.finditer(visible(reply, strip_inline=False)))
    references = {match["def_label"].strip().casefold(): match["def_url"]
                  for match in tokens if match["def_label"] is not None}
    used = {match["ref"].strip().casefold() for match in tokens if match["ref"] is not None}
    found = []
    for match in tokens:
        if match["ticks"] or match["image"] or match["ref_image"]:
            continue
        if match["raw_url"]:
            found.append(match["raw_url"].rstrip(".,;:!?)>"))
            continue
        if match["def_label"] is not None:
            label, url = match["def_label"], match["def_url"]
            if label.strip().casefold() in used:
                continue
        elif match["ref"] is not None:
            label = match["ref_label"]
            url = references.get(match["ref"].strip().casefold())
            if url is None:
                continue
        else:
            label, url = match["label"], match["url"]
        label = INLINE.sub(lambda code: code["code"], label).strip()
        if (not label or label.startswith(("http://", "https://"))
                or re.fullmatch(r"(?:(?:pr|ticket|issue)\s+)?#?\d+", label, re.I)
                or KEY.fullmatch(label)
                or label.lower() in {"link", "here", "url", "pr", "ticket"}):
            found.append(url)
    return list(dict.fromkeys(found))


def local_html_dumps(reply):
    """Every local HTML path or localhost HTML preview shown, in appearance order, without repeats."""
    text = visible(reply)
    found = [(match.start(), match.group(0).rstrip(".,;:!?"))
             for pattern in LOCAL_HTML for match in pattern.finditer(text)]
    return list(dict.fromkeys(path for _start, path in sorted(found)))


def lone_pr_links(reply):
    """Every pull request link shown with no ticket link beside it, in order, without repeats."""
    text = visible(reply)
    if TICKET_LINK.search(text):
        return []
    found = []
    for link in PR_LINK.findall(text):
        if link not in found:
            found.append(link)
    return found


def go_ahead_questions(reply):
    """Every phrase where the reply asks Valentin for go-ahead on a clear reversible fix, in order."""
    text = visible(reply)
    if any(gate.search(text) for gate in GO_AHEAD_GATES):
        return []
    found = []
    for pattern in GO_AHEAD:
        for match in pattern.finditer(text):
            phrase = " ".join(match.group(0).split())
            if phrase.casefold() not in {seen.casefold() for seen in found}:
                found.append(phrase)
    # A longer ask already names the shorter one inside it, so quote it once.
    return [phrase for phrase in found
            if not any(phrase.casefold() in longer.casefold() for longer in found if longer != phrase)]


def last_reply(path):
    text = ""
    try:
        lines = Path(path).read_text(errors="ignore").splitlines()[-2000:]
    except (OSError, TypeError):
        return text
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get("isSidechain"):
            continue
        if entry.get("type") == "assistant":
            message = entry.get("message") or {}
            content = message.get("content") if isinstance(message, dict) else None
        elif entry.get("type") == "PLANNER_RESPONSE" and entry.get("source") in (None, "MODEL"):
            content = entry.get("content")
        else:
            continue
        if isinstance(content, list):
            content = "\n".join(block["text"] for block in content
                                if isinstance(block, dict) and block.get("type") == "text"
                                and isinstance(block.get("text"), str))
        if isinstance(content, str) and content.strip():
            text = content
    return text


def reply_text(payload):
    path = payload.get("transcript_path") or payload.get("transcriptPath")
    if path:
        text = last_reply(path)
        if text:
            return text
    fallback = payload.get("last_assistant_message")
    return fallback if isinstance(fallback, str) else ""


def reason(payload):
    text = reply_text(payload)
    if OP_TOKEN.search(text):
        return OP_TOKEN_MESSAGE
    cwd = payload.get("cwd") or os.getcwd()
    why = []
    found = bare_ids(text)
    if found:
        why.append(MESSAGE.format(ids=", ".join(found)))
    lone = lone_pr_links(text)
    if lone:
        why.append(PR_MESSAGE.format(links=", ".join(lone)))
    urls = bare_urls(text)
    if urls:
        why.append(URL_MESSAGE.format(urls=", ".join(urls)))
    if yeoux_markdown_links(visible(text)):
        why.append(YEOUX_MARKDOWN_MESSAGE)
    if yeoux_image_links(visible(text)):
        why.append(YEOUX_IMAGE_MESSAGE)
    html = local_html_dumps(text)
    if html:
        why.append(LOCAL_HTML_MESSAGE.format(paths=", ".join(html)))
    asks = go_ahead_questions(text)
    if asks:
        why.append(GO_AHEAD_MESSAGE.format(phrases="; ".join(f'"{ask}"' for ask in asks)))
    paid = paid_api_proposals(text)
    if paid:
        why.append(PAID_API_MESSAGE.format(phrases="; ".join(f'"{line}"' for line in paid)))
    builds = build_location_asks(text)
    if builds:
        why.append(BUILD_LOCATION_MESSAGE.format(phrases="; ".join(f'"{line}"' for line in builds)))
    minutes = github_minutes_proposals(text)
    if minutes:
        why.append(GITHUB_MINUTES_MESSAGE.format(phrases="; ".join(f'"{line}"' for line in minutes)))
    stacks = off_stack_new_project_pitches(visible(text))
    if stacks:
        why.append(STACK_REPLY_MESSAGE.format(phrases="; ".join(f'"{line}"' for line in stacks)))
    mission = mission_loop_violation(visible(text), payload=payload)
    if mission:
        complete = [line for line in mission if line.startswith('BLOCKED by no-bare-ids:')]
        prose = [line for line in mission if line not in complete]
        why.extend(complete)
        if prose:
            why.append(MISSION_LOOP_MESSAGE.format(
                phrases="; ".join(f'"{line}"' for line in prose)))
    cache_miss = stale_key_cache_block(visible(text), payload)
    if cache_miss:
        why.append(cache_miss)
    verification = verification_reply_block(visible(text), payload)
    if verification:
        why.append(verification)
    settled = settled_decision_reasks(visible(text), cwd=cwd)
    if settled:
        why.append(SETTLED_DECISION_MESSAGE.format(details="; ".join(settled)))
    brevity = reply_brevity_violations(text, payload)
    if brevity:
        why.append(REPLY_BREVITY_MESSAGE.format(violations="; ".join(brevity)))
    return "\n".join(why)


def self_test():
    bad = []
    for suffix in ('md', 'markdown?download=1', 'MD#summary'):
        message = reason({'last_assistant_message': f'[Report](https://yeoux.net/reports/a.{suffix})'})
        assert YEOUX_MARKDOWN_MESSAGE in message, message
    for section in ('explorations', 'reports', 'wireframes'):
        for suffix in ('png', 'jpg', 'jpeg', 'webp', 'gif'):
            message = reason({'last_assistant_message':
                              f'[desktop proof](https://yeoux.net/{section}/abc-shot.{suffix})'})
            assert YEOUX_IMAGE_MESSAGE in message, message
    for text in ('[desktop proof](https://screencast2.com/abc12.png)',
                 '![desktop proof](https://screencast2.com/abc12.png)'):
        assert not reason({'last_assistant_message': text}), text
    for text in ('[Report](https://yeoux.net/reports/a.html)',
                 '`https://yeoux.net/reports/a.md`', '> https://yeoux.net/reports/a.md',
                 '```\nhttps://yeoux.net/reports/a.md\n```'):
        assert not reason({'last_assistant_message': text}), text
    fake_token = 'ops_' + 'eyJ' + 'a' * 24
    for text in (fake_token, f'`{fake_token}`', f'```\n{fake_token}\n```', f'> {fake_token}',
                 f'https://example.com/{fake_token}'):
        if reason({'last_assistant_message': text}) != OP_TOKEN_MESSAGE:
            bad.append('service account token was not blocked with redacted diagnostics')
    if reason({'last_assistant_message': 'Use yeo-key, never paste ops_ tokens.'}):
        bad.append('service account token advice was blocked')
    cases = [
        ("SOFT-3072 is first", ["SOFT-3072"], "a bare key is caught"),
        ("the idle-stop removal: https://app.hypertask.ai/detail/project-2060/3072", [],
         "a full link passes"),
        ("Run this:\n\n```\ngit log --grep SOFT-3072\n```\n\nDone.", [], "a code block is not him being told"),
        ("You wrote:\n\n> what about SOFT-3072?\n\nIt shipped.", [], "his own quoted words are not the reply"),
        ("It is `SOFT-3072` in the branch name.", [], "an inline code key passes"),
        ("VSTA-119 and SOFT-3072 both wait.", ["VSTA-119", "SOFT-3072"], "every key is named"),
        ("Read as UTF-8, then SHA-256.", [], "an encoding name is not a ticket"),
        ("The idle-stop removal is live.", [], "plain words pass"),
        ("The fix is https://app.hypertask.ai/detail/project-13556/119 for VSTA-119.", ["VSTA-119"],
         "a linked key still leaves a bare copy caught"),
    ]
    link_cases = [
        ("Shipped: [Remove idle-stop hook](https://github.com/valentinyeo/vstack/pull/376)",
         ["https://github.com/valentinyeo/vstack/pull/376"], "a titled pull request link alone is caught"),
        ("Shipped: [Remove idle-stop hook](https://github.com/valentinyeo/vstack/pull/376) for "
         "[Idle-stop removal](https://app.hypertask.ai/detail/project-13556/141)", [],
         "a titled pull request link with its titled ticket passes"),
        ("Pushed:\n\n```\nhttps://github.com/valentinyeo/vstack/pull/376\n```\n\nIt waits on CI.", [],
         "a pull request link in a code block passes"),
        ("> https://github.com/valentinyeo/vstack/pull/376\n\nThat one landed.", [],
         "his own quoted pull request link passes"),
        ("https://github.com/valentinyeo/vstack/pull/376 and https://github.com/valentinyeo/vstack/pull/377 "
         "for https://app.hypertask.ai/detail/project-13556/213", [], "one ticket link covers several pull requests"),
    ]
    ticket = "https://app.hypertask.ai/detail/project-2060/3072"
    pr = "https://github.com/valentinyeo/vstack/pull/378"
    web = "https://example.com/docs"
    url_cases = [
        (f"[Idle-stop removal]({ticket})", [], "a titled ticket passes"),
        (f"[Remove idle-stop hook (#378)]({pr}) for [Idle-stop removal]({ticket})", [],
         "titled pull request and ticket links pass"),
        (f"[Example documentation]({web})", [], "a titled web link passes"),
        (f"{ticket} {pr} {web}", [ticket, pr, web], "bare URLs are caught"),
        (f"{web}.,;:!?)> [link]({ticket}) {web}", [web, ticket],
         "punctuation is trimmed and URLs stay unique in appearance order"),
        (f"```text\n{web}\n```", [], "a fenced URL passes"),
        (f"Read `{web}`.", [], "an inline code URL passes"),
        (f"> {web}", [], "a quoted URL passes"),
        (f"![caption]({web})", [], "an image passes"),
        ("[`plan-pick`](https://example.com)", [], "a code-formatted title passes"),
        (f"[`plan-pick` PR #378]({pr}) for [Idle-stop removal]({ticket})", [],
         "a PR title containing inline code passes"),
        ("[``plan-pick``](https://example.com)", [], "a double-backtick title passes"),
        ("[Fix [beta] feature](https://example.com)", [], "a nested label passes"),
        ('[Example](https://example.com "Hover title")', [], "a hover title passes"),
        ("[Example](https://example.com 'Hover title')", [], "a single-quoted hover title passes"),
        ("[Foo article](https://en.wikipedia.org/wiki/Foo_(bar))", [], "balanced URL parentheses pass"),
        (f"[Idle-stop removal][t1]\n\n[t1]: {ticket}", [], "a titled reference link passes"),
        (f'[Idle-stop removal][link]\n\n[link]: <{ticket}> "Hover title"', [],
         "a generic reference identifier with a titled use passes"),
        (f"[Idle-stop removal]: {ticket}", [], "a titled definition passes"),
        (f"[link][ref]\n\n[ref]: {ticket}", [ticket], "an untitled reference link is caught"),
        (f"[link]: {ticket}", [ticket], "an untitled unused definition is caught"),
    ]
    for label, url in (("https://example.com", "https://example.com"), ("#378", pr),
                       ("VSTA-213", "https://app.hypertask.ai/detail/project-13556/213"),
                       ("link", "https://example.com")):
        for ticks in ("`", "``"):
            url_cases.append((f"[{ticks}{label}{ticks}]({url})", [url],
                              "inline code does not disguise an untitled label"))
    content = f"VSTA-213 {pr} https://example.com"
    for text in (f"~~~text\n{content}\n~~~", f"~~~~text\n~~~\n{content}\n~~~~",
                 f"````text\n```\n{content}\n````", f"    {content}",
                 f"Read ``{content}``.", f"Read ``a `backtick` {content}``.", f"Read ```{content}```.",
                 f"```{content}```", f"~~~text\n{content}\n~~~~~", f"```text\n{content}\n`````"):
        if reason({"last_assistant_message": text}):
            bad.append(f"extended code exemptions failed: {text!r}")
        url_cases.append((f"{text}\n\n{web}", [web], "code does not hide a following bare URL"))
        cases.append((f"{text}\n\nVSTA-213", ["VSTA-213"], "code does not hide a following key"))
        link_cases.append((f"{text}\n\n[Remove idle-stop hook]({pr})", [pr],
                           "code does not hide a following lone PR"))
    for label in ("", "  ", web, "http://example.com", "#75", "222", "PR #75", "ticket #75",
                  "issue #75", "link", "HERE", "Url", "pr", "Ticket", "SOFT-3072"):
        url_cases.append((f"[{label}]({ticket})", [ticket], f"an untitled label {label!r} is caught"))
    for text, want, why in url_cases:
        if bare_urls(text) != want:
            bad.append(f"{why}: {text!r} -> {bare_urls(text)}")
    for text, want, why in cases:
        if bare_ids(text) != want:
            bad.append(f"{why}: {text!r} -> {bare_ids(text)}")
    for text, want, why in link_cases:
        if lone_pr_links(text) != want:
            bad.append(f"{why}: {text!r} -> {lone_pr_links(text)}")
    ask_cases = [
        ("Next: reply fix threads if you want me to ship all three fixes now", 1,
         "the real past mistake is caught"),
        ("Should I fix it now?", 1, "a should-I ask is caught"),
        ("Want me to apply this patch?", 1, "a want-me-to ask is caught"),
        ("Let me know if you want me to implement the fix.", 1, "a let-me-know ask is caught"),
        ("Say the word and I ship it.", 1, "a say-the-word ask is caught"),
        ("Give me the go-ahead to fix it.", 1, "a go-ahead ask is caught"),
        ("Once you want me to ship, I will.", 1, "an once-you-want ask is caught"),
        ("Sure. This will cost $20 on the paid plan, so should I fix it?", 0, "money passes"),
        ("I need an API key before I can ship. Should I fix it now?", 0, "a key passes"),
        ("This deletes live database rows. Want me to apply the patch?", 0,
         "deleting live data passes"),
        ("It makes the private repo public. Should I fix it?", 0, "exposing a private repo passes"),
        ("Two design variants are ready: option A or option B. Want me to apply one?", 0,
         "a design choice passes"),
        ("Shipped the fix.", 0, "a plain status report passes"),
        ("You wrote:\n\n> Should I fix it?\n\nI already did.", 0, "his own quoted question passes"),
        ("Use this:\n\n```\nShould I fix it?\n```\n\nIt shipped.", 0, "a code block passes"),
        ("The flag is `should I fix it` in the log.", 0, "inline code passes"),
    ]
    for text, want, why in ask_cases:
        if len(go_ahead_questions(text)) != want:
            bad.append(f"{why}: {text!r} -> {go_ahead_questions(text)}")
    if go_ahead_questions("Should I fix it now?") != ["Should I fix"]:
        bad.append("the matched ask is quoted verbatim")
    paid_cases = [
        ("Approve a hard-capped $5 per task and $25 per week testing budget", 1, "the real budget ask"),
        ("Agents freely run tests on your included $200 per month Anthropic credit", 1, "the real gift ask"),
        ("Let evals use the Google free gift.", 1, "a Google gift ask"),
        ("Set a micro-budget of $3 a day for API evals.", 1, "a micro-budget"),
        ("Add an overflow cap for paid models.", 1, "an overflow cap"),
        ("Allow $2 per run for API tests on OpenRouter.", 1, "per-run API test spend"),
        ("Should the invoice charge €40 per test for only 10 tests?", 0, "client A/B test invoice"),
        ("Client retainer is €40/test for 10 A/B tests, capped at €400.", 0, "capped A/B test invoice"),
        ("Tests run on GitHub-hosted CI; agent work runs on subscriptions via plan-pick.", 0, "subscription-only"),
        ("The $200 Anthropic gift and the Google free gift are only for Hypertask clients in the app.", 0,
         "client-only gift text"),
        ("Paid API usage is forbidden unless you explicitly approve a specific provider.", 0, "the rule itself"),
        ("Do you approve DeepSeek as an explicit exception for this one verifier run?", 0, "an approval ask"),
        ("Claude Max costs $200 per month.", 0, "a plain price"),
        ("Never propose a testing budget; the Anthropic credit is never for agent tests.", 0, "a refusal"),
        ("Quoted:\n\n> Approve a $5 per task testing budget\n\nNo.", 0, "his quoted words"),
    ]
    for text, want, why in paid_cases:
        if len(paid_api_proposals(text)) != want:
            bad.append(f"{why}: {text!r} -> {paid_api_proposals(text)}")
    build_cases = [
        ("Where should we build the binary?", 1, "the real where-to-build ask"),
        ("Should we build on Contabo or Hetzner?", 1, "a Contabo or Hetzner build ask"),
        ("Can we run a self-hosted runner on Contabo?", 1, "a self-hosted runner ask"),
        ("Let's compile on Hetzner for now.", 1, "a Hetzner compile pitch"),
        ("We can use Vercel builds for the web app.", 1, "a Vercel builds pitch"),
        ("Should we deploy to Vercel?", 1, "a Vercel deploy ask"),
        ("Where to compile this?", 1, "a bare where-to-compile ask"),
        ("We could host a runner on our VPS.", 1, "a VPS runner host pitch"),
        ("Let's keep Vercel for deploys.", 1, "a keep-Vercel-deploys pitch"),
        ("Self-hosted runners on Hetzner would be cheaper.", 1, "a self-hosted runner cost pitch"),
        ("Removed all builds from Contabo and moved off Vercel to free GitHub public repos and Cloudflare.",
         0, "the real removal",),
        ("Never build on Contabo or Hetzner, and never deploy on Vercel.", 0, "the rule itself"),
        ("Building on GitHub-hosted runners and deploying to Cloudflare Workers.", 0, "the free path"),
        ("We do not build on a VPS any more.", 0, "a refusal"),
        ("Vercel builds are banned; GitHub-hosted runners handle it.", 0, "a Vercel refusal"),
        ("> Where should we build?", 0, "his own quoted question"),
        ("`vercel deploy` is blocked now.", 0, "inline code is not him being asked"),
        ("Run this:\n\n```\nvercel build\n```\n\nIt fails.", 0, "a code block is not a pitch"),
        ("GitHub Actions builds on ubuntu-latest and will deploy to Vercel using --prebuilt.",
         0, "free GitHub prebuilt upload to Vercel"),
        ("Build on Contabo and deploy to Vercel using --prebuilt.",
         1, "prebuilt does not excuse a Contabo build"),
    ]
    for text, want, why in build_cases:
        if len(build_location_asks(text)) != want:
            bad.append(f"{why}: {text!r} -> {build_location_asks(text)}")
    github_cases = [
        ("Fastest fix: Update payment or raise the Actions spending limit in GitHub Billing and plans "
         "to keep the repo private and resume builds right away.", 1, "Triage LC's real reply"),
        ("Never raise the GitHub Actions spending limit or pay for private minutes; scrub and make "
         "the repo public instead.", 0, "the rule itself"),
        ("Checks failed because GitHub reported recent account payments have failed; I noted it on "
         "the ticket and did not merge around CI.", 0, "a plain billing status note"),
        ("This existing private repo has customer data, so please confirm before I scrub and flip it "
         "public.", 0, "the allowed private repo ask"),
    ]
    for text, want, why in github_cases:
        if len(github_minutes_proposals(text)) != want:
            bad.append(f"{why}: {text!r} -> {github_minutes_proposals(text)}")
        blocked = GITHUB_MINUTES_MESSAGE.split(": {phrases}")[0] in reason({"last_assistant_message": text})
        if blocked != bool(want):
            bad.append(f"reason disagrees with the github minutes check: {why}: {text!r}")
        if not want and reason({"last_assistant_message": text}):
            bad.append(f"{why} should pass: {text!r}")
    if build_location_asks("Should we build on Contabo or Hetzner?") != [
            "Should we build on Contabo or Hetzner?"]:
        bad.append("the matched build ask is quoted verbatim")
    html_cases = [
        ("Saved the wireframe to /tmp/draft-wireframe.html.", ["/tmp/draft-wireframe.html"],
         "a bare local html path is caught"),
        ("Open [Draft](file:///tmp/report.html).", ["file:///tmp/report.html"],
         "a titled local file link is caught"),
        ("Preview at [Wireframe](http://localhost:4173/wireframe.html).",
         ["http://localhost:4173/wireframe.html"], "a titled localhost link is caught"),
        ("Saved to /home/valentin/projects/foo/report.html.",
         ["/home/valentin/projects/foo/report.html"], "a home html path is caught"),
        ("Open http://127.0.0.1:8000/index.htm#top.", ["http://127.0.0.1:8000/index.htm#top"],
         "a loopback preview with a fragment is caught"),
        ("Two: /tmp/a.html and /tmp/a.html and /var/www/b.html?x=1.",
         ["/tmp/a.html", "/var/www/b.html?x=1"], "paths stay unique in appearance order"),
        ("[Wireframe](https://yeoux.net/wireframes/abc12345-nav.html)", [],
         "a published wireframe passes"),
        ("[Client report](https://crolab.org/reports/audit.html)", [], "a client portal page passes"),
        ("The file `/tmp/draft.html` was uploaded.", [], "an inline code path passes"),
        ("> /tmp/old.html", [], "his own quoted path passes"),
        ("Dump:\n\n```\nfile:///tmp/old.html\n```\n", [], "a code block path passes"),
    ]
    for text, want, why in html_cases:
        if local_html_dumps(text) != want:
            bad.append(f"{why}: {text!r} -> {local_html_dumps(text)}")
        blocked = bool(reason({"last_assistant_message": text}))
        if blocked != bool(want):
            bad.append(f"reason disagrees with the html check: {why}: {text!r}")
    if reason({"last_assistant_message": "Open [Draft](http://localhost:8080/draft.html)."}) == "":
        bad.append("reason drops the local html dump")
    if reason({"last_assistant_message": "Where should we build the binary?"}) == "":
        bad.append("reason drops the build location ask")
    if reason({"last_assistant_message": "Let's scaffold a new Next.js app."}) == "":
        bad.append("reason drops the off-stack new project pitch")
    if reason({"last_assistant_message": "Let's start the new web app on ratstack.sh."}) != "":
        bad.append("reason blocks the Rat Stack default")
    try:
        reason({"last_assistant_message": "SOFT-3072 is first"})
    except Exception as exc:
        bad.append(f"the fallback reply field broke: {exc}")
    import contextlib
    import io
    import tempfile
    from unittest.mock import patch

    with tempfile.TemporaryDirectory() as raw:
        transcript = Path(raw) / 'transcript.jsonl'
        transcript.write_text(json.dumps({'type': 'PLANNER_RESPONSE', 'source': 'MODEL',
                                          'content': 'SOFT-3072'}) + "\n")
        for harness, payload, decision in (
                ([], {'last_assistant_message': 'SOFT-3072'}, 'block'),
                (['--harness', 'claude'], {'last_assistant_message': 'word ' * 161}, 'block'),
                (['--harness', 'codex'], {'last_assistant_message': 'word ' * 161}, 'block'),
                (['--harness', 'agy'], {'last_assistant_message': 'word ' * 161}, 'continue'),
                (['--harness', 'codex'], {'last_assistant_message': '**Ready.**\n\n- Short reply.'}, None),
                ([], {'stop_hook_active': True, 'last_assistant_message': 'word ' * 161}, None),
                (['--harness', 'agy'], {'last_assistant_message': 'SOFT-3072'}, 'continue'),
                ([], {'hookEventName': 'Stop', 'transcriptPath': str(transcript)}, 'continue'),
                ([], {'stop_hook_active': True, 'last_assistant_message': 'SOFT-3072'}, None),
                ([], {'stop_hook_active': True, 'last_assistant_message': fake_token}, 'block'),
                (['--harness', 'agy'], {'continuationActive': True,
                                       'last_assistant_message': fake_token}, 'continue'),
                (['--harness', 'agy'], {'last_assistant_message': 'The cleanup is ready.'}, None),
                ([], {'hookEventName': 'Stop', 'last_assistant_message': 'Ready.'}, None),
                ([], {'transcriptPath': '/nonexistent/transcript.jsonl'}, None),
                (['--harness', 'agy'], {'continuationActive': True,
                                       'transcriptPath': str(transcript)}, None)):
            output = io.StringIO()
            with patch.object(sys, 'argv', [__file__] + harness), \
                    patch.object(sys, 'stdin', io.StringIO(json.dumps(payload))), \
                    contextlib.redirect_stdout(output):
                main()
            agy = 'agy' in harness or payload.get('hookEventName') == 'Stop' or 'transcriptPath' in payload
            if agy and decision is None and output.getvalue().strip() != '{}':
                bad.append(f'Stop allow contract failed: {payload}')
            response = json.loads(output.getvalue()) if output.getvalue() else {}
            if response.get('decision') != decision:
                bad.append(f'Stop contract failed: {payload}')
        goal = 'Scorecard is at 65% with 3 open gaps remaining.'
        env = {'MULTIBOT_SESSION_ID': 'test-sess', 'AGENT_LOOP_STATE_DIR': raw, 'PLAN_PICK_WORKER': ''}
        Path(raw, 'per-pr.json').write_text(json.dumps({'name': 'per-pr', 'session': 'test-sess',
                                                       'once': True}))
        with patch.dict(os.environ, env):
            if 'no persistent recurring' not in reason({'last_assistant_message': goal}):
                bad.append('a --once timer leaves a sub-100% goal reply allowed')
        Path(raw, 'mission.json').write_text(json.dumps({'name': 'mission', 'session': 'test-sess',
                                                        'once': False}))
        with patch.dict(os.environ, env):
            if reason({'last_assistant_message': goal}):
                bad.append('an armed recurring mission loop still blocks')
        repo = Path(raw) / 'settled-repo'
        (repo / '.git').mkdir(parents=True)
        (repo / '.claude/reference').mkdir(parents=True)
        (repo / '.claude/reference/settled-decisions.json').write_text(json.dumps({
            'version': 1, 'decisions': [{
                'id': 'auto-release-option', 'decidedDate': '2026-12-02',
                'decision': 'Option 1 auto-release is settled.',
                'liveEvidence': 'PR #4106 merged and live.',
                'reaskPatterns': [r'option\s*1\s*(?:vs\.?|or)\s*option\s*2.*auto[- ]?release'],
            }],
        }))
        with patch.dict(os.environ, {'SETTLED_DECISIONS_PATH': ''}):
            reask = 'Should we pick Option 1 vs Option 2 for auto-release?'
            if 'PR #4106' not in reason({'cwd': str(repo), 'last_assistant_message': reask}):
                bad.append('a settled decision re-ask is blocked with its live evidence')
            if reason({'cwd': str(repo / 'src'),
                       'last_assistant_message': 'Option 1 auto-release is already settled.'}):
                bad.append('a settled statement from a nested directory passes')
        # VSTA-450: a missing-key claim is only fair after a cache flush in the same turn.
        miss = 'I checked 1Password and OpenRouter API Key - Pecunia Jev only is not in 1Password.'
        prompt = {'type': 'user', 'message': {'role': 'user', 'content': 'Add my key?'}}
        refresh = {'type': 'assistant', 'message': {'content': [{'type': 'text',
            'text': 'yeo-key-refresh "OpenRouter API Key - Pecunia Jev only"'}]}}
        flush = {'type': 'assistant', 'message': {'content': [{'type': 'text',
            'text': 'op-cache flush "Yeo UX Agents"'}]}}
        result = {'type': 'user', 'message': {'role': 'user', 'content': [
            {'type': 'tool_result', 'tool_use_id': 'toolu_1', 'content': 'flushed'}]}}
        say = {'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': miss}]}}

        def cache_transcript(name, *entries):
            path = Path(raw) / name
            path.write_text(''.join(json.dumps(entry) + '\n' for entry in entries))
            return {'transcript_path': str(path)}

        for label, entries, blocked in (
                ('miss', (prompt, say), True),
                ('refresh', (prompt, refresh, result, say), False),
                ('op-cache flush', (prompt, flush, say), False),
                ('earlier turn', (refresh, prompt, result, say), True)):
            payload = cache_transcript(f'cache-{label.replace(" ", "-")}.jsonl', *entries)
            if (STALE_KEY_CACHE_MESSAGE in reason(payload)) != blocked:
                bad.append(f'cache guard: {label}')
        output = io.StringIO()
        with patch.object(sys, 'argv', [__file__]), \
                patch.object(sys, 'stdin', io.StringIO(json.dumps(
                    cache_transcript('cache-stop.jsonl', prompt, say)))), \
                contextlib.redirect_stdout(output):
            main()
        if STALE_KEY_CACHE_MESSAGE not in json.loads(output.getvalue() or '{}').get('reason', ''):
            bad.append('Stop contract drops the cache guard')
    print("no-bare-ids self-test ok" if not bad else f"no-bare-ids self-test FAILED {bad}")
    return 1 if bad else 0


def main():
    if sys.argv[1:] == ["--self-test"]:
        saved = {k: os.environ.pop(k, None) for k in ('MULTIBOT_SESSION_ID', 'BOARD_PULSE_DIR')}
        try:
            return self_test()
        finally:
            for k, v in saved.items():
                if v is not None:
                    os.environ[k] = v
    try:
        payload = json.load(sys.stdin)
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    agy = (any(sys.argv[i:i + 2] == ['--harness', 'agy'] for i in range(1, len(sys.argv)))
           or payload.get("hookEventName") == "Stop" or "transcriptPath" in payload)
    if ((payload.get("stop_hook_active") or payload.get("continuationActive"))
            and not OP_TOKEN.search(reply_text(payload))):
        if agy:
            print('{}')
        return 0
    try:
        why = reason(payload)
    except Exception:
        why = ""
    if why:
        print(json.dumps({"decision": "continue" if agy else "block", "reason": why}))
    elif agy:
        print('{}')
    return 0


if __name__ == "__main__":
    sys.exit(main())
