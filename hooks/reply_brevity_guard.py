#!/usr/bin/env python3
"""Mechanical, harness-independent checks for short, scannable replies."""
import json
import os
import re
import sys
from pathlib import Path

MAX_WORDS = 160
BUILT_HTML_GUIDANCE = (
    'publish built HTML (.html) to https://yeoux.net via yeoshare, built with /report-page '
    '(~/.local/share/vstack/skills/report-page/template.html), never raw .md or .markdown'
)
YEOUX_MARKDOWN_MESSAGE = (
    'Raw Markdown upload blocked: yeoshare publishes built HTML (.html), never raw .md/.markdown. '
    'Build a styled Rat Stack HTML page with /report-page '
    '(~/.local/share/vstack/skills/report-page/template.html) and upload the .html file instead.'
)
YEOUX_IMAGE_MESSAGE = (
    'Image upload/link to yeoux.net blocked: yeoux.net sits behind login so Multi Bot cannot embed images. '
    'Upload screenshots and images to screencast2.com with `sc2-upload <file>` and link the public '
    'https://screencast2.com/<id>.png URL instead.'
)
IMAGE_EXTS = ('.png', '.jpg', '.jpeg', '.webp', '.gif')
YEOUX_UNSTYLED_REPORT_MESSAGE = (
    'Unstyled report upload blocked: yeoshare --report requires a Rat Stack HTML page built from '
    '/report-page (~/.local/share/vstack/skills/report-page/template.html) with @layer rat-base '
    'and the Software Factory Companion header. Rebuild from template.html before uploading, or '
    'omit --report only for standalone explorations/wireframes.'
)
YEOUX_MARKDOWN_URL = re.compile(
    r'''https?://yeoux\.net/(?:explorations|reports|wireframes)/[^\s)>\]"']+'''
    r'''\.(?:md|markdown)(?:[#?][^\s)>\]"']*)?(?=$|[\s)>\]"']|[.,;!](?:\s|$))''', re.I)
YEOUX_IMAGE_URL = re.compile(
    r'''https?://yeoux\.net/(?:explorations|reports|wireframes)/[^\s)>\]"']+\.(?:png|jpe?g|webp|gif)(?:[#?][^\s)>\]"']*)?(?=$|[\s)>\]"']|[.,;!](?:\s|$))''', re.I)


def unstyled_report(path):
    """True when an existing HTML file lacks the Rat Stack report-page markers."""
    try:
        with path.open('rb') as stream:
            text = stream.read(65536).decode('utf-8', 'replace')
    except OSError:
        return False
    if '@layer rat-base' not in text:
        return True
    return 'class="site-nav"' not in text and 'Software Factory Companion' not in text


def yeoshare_markdown_block(command, cwd=None):
    """Block raw Markdown uploads and unstyled --report HTML, using the shell-group parser."""
    from importlib import import_module
    base = Path(cwd).expanduser() if cwd else Path.cwd()
    for args in import_module('pacer-guard').groups(command):
        if Path(args[0]).name == 'cd' and len(args) == 2 and args[1] != '-':
            try:
                base = (base / Path(args[1]).expanduser()).resolve()
            except OSError:
                pass
            continue
        if Path(args[0]).name != 'yeoshare' or any(
                flag in args[1:] for flag in ('--delete', '-h', '--help')):
            continue
        values = iter(args[1:])
        options, is_report, positional = True, False, []
        for arg in values:
            if options and arg == '--':
                options = False
            elif options and arg in ('--project', '--title', '--date'):
                next(values, None)
            elif options and arg == '--report':
                is_report = True
            elif options and arg.startswith('-'):
                continue
            else:
                positional.append(arg)
        for arg in positional:
            if arg.strip('\"\'').lower().endswith(('.md', '.markdown')):
                return YEOUX_MARKDOWN_MESSAGE
            if arg.strip('\"\'').lower().endswith(IMAGE_EXTS):
                return YEOUX_IMAGE_MESSAGE
        if not is_report:
            continue
        for arg in positional:
            raw = arg.strip('\"\'')
            if not raw.lower().endswith(('.html', '.htm')):
                continue
            target = Path(raw).expanduser()
            if not target.is_absolute():
                target = base / target
            if target.is_file() and unstyled_report(target):
                return YEOUX_UNSTYLED_REPORT_MESSAGE
    return None


def yeoux_markdown_links(text):
    """Find published Markdown URLs; callers supply visible text, retaining link targets."""
    return list(dict.fromkeys(match.group(0) for match in YEOUX_MARKDOWN_URL.finditer(text)))


def yeoux_image_links(text):
    """Find published yeoux.net image URLs; callers supply visible text, retaining link targets."""
    return list(dict.fromkeys(match.group(0) for match in YEOUX_IMAGE_URL.finditer(text)))


REPLY_BREVITY_MESSAGE = (
    "BLOCKED by reply_brevity_guard: cut the reply to short scannable pospeak + i-have-adhd "
    "shape ({violations}). Answer the user's question or lead with one bold verdict, max 160 "
    "prose words, max 5 short bullets (<=35 words each), zero em dashes or filler openers/closers. "
    "For longer write-ups, " + BUILT_HTML_GUIDANCE + " and link it with a 3-line summary."
)
FENCE = re.compile(
    r"^[ ]{0,3}(?:(?P<ticks>`{3,})(?!`)[^`\n]*|(?P<tildes>~{3,})(?!~)[^\n]*)"
    r"(?:\n|\Z).*?(?:^[ ]{0,3}(?:(?P=ticks)`*|(?P=tildes)~*)[ \t]*(?:\n|\Z)|\Z)",
    re.M | re.S)
INLINE = re.compile(r"(?<!`)(?P<ticks>`+)(?!`)[^\n]*?(?<!`)(?P=ticks)(?!`)")
LINK = re.compile(
    r"(?P<image>!?)\[(?P<label>(?:[^\[\]\n]|\[[^\[\]\n]*\])*)\]"
    r"\((?:[^\s()]|\([^()\n]*\))+(?:[ \t]+(?:\"[^\"\n]*\"|'[^'\n]*'))?\)")
BULLET = re.compile(r"^\s*(?:[-*+] |\d+[.)] )")
LONG_REQUEST = re.compile(
    r"\b(?:deep dive|full report|full breakdown|detailed explanation|long version|don't cut|"
    r"do not cut|walk me through everything|write an essay|exhaustive)\b", re.I)
OPENER = re.compile(
    r"^(?:Great|Good|Excellent|Interesting)\s+(?:question|point|catch)\b"
    r"|^(?:Certainly|Absolutely)[!,.]|^Sure(?:!|,\s+(?:I'd be happy|I can|let me)\b)"
    r"|^Let me (?:start|begin|walk|explain|think)\b|^I'?ll (?:now|start|begin|go ahead)\b"
    r"|^(?:Looking at your\b|To answer your question\b|Thanks for )", re.I)
NOTHING_WAITS = re.compile(
    r"^(?:nothing\s+(?:waits|is\s+waiting|is\s+blocked|needs\s+your?\b)"
    r"|no\s+(?:action|decision|call)\s+(?:waits|needed|is\s+waiting))\b", re.I)
BURIED_CONFIRM = re.compile(
    r"\b(?:reply|type|send|say)\s+['\"]?(?:go|yes|ok|start|confirm|approve|proceed|1\s+or\s+2|option\s+\w+)['\"]?"
    r"(?:\s+(?:to|when|if|and)\b|[.,!]|$)"
    r"|\b(?:confirm|approve)\s+(?:before\s+I\s+(?:start|begin|kick\s+off|launch|proceed|run|ship)"
    r"|to\s+(?:start|begin|kick\s+off|launch|proceed|run|ship))"
    r"|\b(?:waiting|paused|idle|holding)\s+(?:on|for)\s+(?:your?\s+(?:go|yes|confirmation|approval|reply|ok|input|decision)"
    r"|you\s+to\s+(?:confirm|reply|approve|say\s+go))"
    r"|\bonce\s+you\s+(?:confirm|reply|approve|say\s+['\"]?go['\"]?),?\s+I(?:'ll|\s+will)\s+(?:start|begin|kick\s+off|launch|run)",
    re.I)
IDLE_ANNOUNCED = re.compile(
    r"(?:^|\b)(?:please\s+confirm|waiting\s+on\s+you|paused\b|idle\b|blocked\s+on\s+you"
    r"|confirm\s+before|decision\s+needed|approval\s+needed|need\s+your?\s+(?:confirmation|approval|go|decision|input)"
    r"|reply\s+['\"]?(?:go|yes|1|2)\b|before\s+I\s+(?:start|begin|kick\s+off|launch))|\?$",
    re.I)
CLOSER = re.compile(
    r"\b(?:Hope (?:this|that) helps|Happy to (?:help|clarify|dig|assist)|Feel free to|"
    r"Don'?t hesitate to|If you (?:have any|need any) (?:questions|help)|"
    r"Anything else (?:you need|I can))\b", re.I)
CLI_LOOP_WAKE = re.compile(r"\[Message from CLI\]|\[agent-loop\]", re.I)
PULSE_FOOTER_LINE = re.compile(
    r"^\s*(?:(?:View|Board):\s+.+\s+)?Open:\s*\d+\s*·\s*Done:\s*1h\s+\d+\s*·\s*3h\s+\d+.*$",
    re.M)


def scan_text(text):
    """Keep visible prose and link labels, not code, quotes, images or destinations."""
    text = FENCE.sub("\n", text or "")
    text = "\n".join("" if line.lstrip().startswith(">") else line for line in text.splitlines())
    text = INLINE.sub("", text)
    text = re.sub(r"^\s{0,3}\[[^\]\n]+\]:[ \t]*<?https?://[^\n]*$", "", text, flags=re.M)
    return LINK.sub(lambda match: "" if match['image'] else match['label'], text)


def latest_user_message(payload):
    """Text of the latest real user turn, preferring transcript over fallback."""
    payload = payload or {}
    latest = payload.get('last_user_message', '')
    path = payload.get('transcript_path') or payload.get('transcriptPath')
    if path:
        try:
            with Path(path).open('rb') as stream:
                stream.seek(0, os.SEEK_END)
                offset = max(0, stream.tell() - 512_000)
                stream.seek(offset)
                lines = stream.read().decode('utf-8', 'ignore').splitlines()
            if offset > 0 and lines:
                lines = lines[1:]
        except (OSError, TypeError, ValueError):
            lines = []
        for line in lines:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict) or any(entry.get(key) for key in ('isSidechain', 'isMeta')):
                continue
            message = entry.get('message') if entry.get('type') == 'user' else None
            if entry.get('type') == 'response_item':
                message = entry.get('payload')
            if isinstance(message, dict) and message.get('role', 'user') == 'user':
                content = message.get('content')
            elif entry.get('type') == 'USER_MESSAGE':
                content = entry.get('content')
            elif entry.get('type') == 'event_msg' and isinstance(entry.get('payload'), dict):
                event = entry['payload']
                if event.get('type') != 'user_message':
                    continue
                content = event.get('message')
            else:
                continue
            if isinstance(content, list):
                content = '\n'.join(block['text'] for block in content if isinstance(block, dict)
                                    and block.get('type') in ('text', 'input_text')
                                    and isinstance(block.get('text'), str))
            if isinstance(content, str) and content.strip():
                latest = content
    return latest if isinstance(latest, str) else ''


def is_user_question(payload):
    """True for a direct human question turn, never a CLI or agent-loop wake."""
    message = latest_user_message(payload)
    return bool(message.strip()) and '?' in message and not CLI_LOOP_WAKE.search(message)


def explicit_long_request(payload):
    """Only the latest real user turn can authorize length, never tool results."""
    return bool(LONG_REQUEST.search(latest_user_message(payload)))


def word_count(text):
    return len(re.findall(r"\b\w+(?:['’-]\w+)*\b", text))


def reply_brevity_violations(text, payload=None):
    text = scan_text(text)
    found = []
    if '—' in text:
        found.append('em dash (—) banned — use period, comma, or parentheses')
    non_empty = [line.strip() for line in text.splitlines() if line.strip()]
    first = non_empty[0].lstrip('#* ').strip() if non_empty else ''
    rest = '\n'.join(non_empty[1:])
    if OPENER.search(first):
        found.append('filler opener — lead with the verdict')
    if NOTHING_WAITS.search(first) and word_count(text) > 15:
        found.append("empty 'Nothing waits on you' opener — lead with the actual outcome or verdict instead; "
                     "only open with waiting items when something actually waits on the user")
    if (rest and BURIED_CONFIRM.search(rest) and not IDLE_ANNOUNCED.search(first)
            and not is_user_question(payload)
            and not re.search(r'(?m)^\s*Blocked(?:\s+on\s+you)?(?:\s*\([^)]+\))?\s*:', rest, re.I)):
        found.append("buried confirmation trap: put the decision you need up front in plain words, "
                     "or start reversible work without asking")
    if CLOSER.search(text[-400:]):
        found.append('filler closer — end after the useful information')
    if re.search(r'\b(?:Uh oh|Oh no|Oops)\b', text, re.I):
        found.append('hand-wringing tone — state the problem and next action plainly')
    if explicit_long_request(payload):
        return found
    counted = PULSE_FOOTER_LINE.sub('', text)
    total_words = word_count('\n'.join(BULLET.sub('', line) for line in counted.splitlines()
                                      if not line.lstrip().startswith('|')))
    if total_words > MAX_WORDS:
        found.append(f'reply is {total_words} words (limit 160) — cut to BLUF + <=5 short bullets, '
                     'or ' + BUILT_HTML_GUIDANCE + ' and link it with a 3-line summary')
    paragraphs = []
    for block in re.split(r'\n\s*\n', counted):
        items, prose = [], []

        def flush_list():
            if len(items) > 5:
                found.append(f'list has {len(items)} items (limit 5) — keep the top 5 '
                             'or ' + BUILT_HTML_GUIDANCE)
            for item in items:
                w = word_count(item)
                if w > 35:
                    found.append(f'bullet is {w} words (limit 35) — 1 short sentence per bullet')
            items.clear()

        for line in block.splitlines():
            bullet = BULLET.match(line)
            if bullet:
                items.append(line[bullet.end():])
            elif items and line.startswith((' ', '\t')) and line.strip():
                items[-1] += ' ' + line.strip()
            else:
                flush_list()
                if line.strip() and not line.lstrip().startswith(('#', '|')):
                    prose.append(line)
        flush_list()
        w = word_count(' '.join(prose))
        if w > 55:
            found.append(f'paragraph is {w} words (limit 55) — split into bold lead-in + short bullets')
        if w >= 25:
            paragraphs.append(w)
    if len(paragraphs) >= 3:
        found.append(f'{len(paragraphs)} prose paragraphs — cut essays to a 1-line verdict '
                     '+ <=5 short bullets')
    return found


def self_test():
    # Reconstructed inbox-split regression: the original chat transcript is not in this repo.
    essay = (
        'First, the Multi Bot Android inbox currently mixes conversations that need your attention '
        'with conversations where an agent is still working. That makes the same screen serve two '
        'different purposes, so you have to read every row to decide whether to act.\n\n'
        'Second, splitting the inbox into attention and working views would make that distinction '
        'visible before you open a conversation. The attention view would contain questions and '
        'completed replies, while the working view would contain agents that are still running.\n\n'
        'Third, this does not require separate storage or duplicate conversations. Each conversation '
        'would stay in the existing data model, with the current agent state determining which view '
        'shows it, and updates would move the row when that state changes.\n\n'
        'Fourth, the Android navigation should keep both views easy to reach without adding a new '
        'screen for every state. A small switch above the existing list would preserve the familiar '
        'layout while making the distinction clear on a phone.\n\n'
        'Finally, the split needs to preserve unread markers, archived conversations, and the selected '
        'conversation when an agent finishes. Otherwise the list could jump while you are reading, '
        'which would make a supposedly simpler inbox harder to use in practice.'
    )
    short = ('**Split the inbox by what needs you.**\n\n'
             '- **Attention:** questions and completed replies.\n'
             '- **Working:** agents still running, using the existing conversation state.\n'
             '- **Keep context:** preserve unread markers and selection when rows move.')
    cases = [(essay, True), (short, False), ('Done — ready.', True),
             ('Great question!', True), ('Ready. Hope this helps!', True), ('Oops, retrying.', True),
             ('\n'.join('- item' for _ in range(6)), True), ('- ' + 'word ' * 36, True),
             ('word ' * 56, True), ('\n'.join('> ' + line for line in essay.splitlines()), False),
             ('```text\n' + essay + ' —\n```', False), ('~~~\n' + essay + ' —\n~~~', False),
             ('Read `Oops — ' + 'word ' * 200 + '`.', False),
             ('[Documentation](https://example.com/' + 'long/' * 200 + ')', False),
             ('![Oops — preview](https://example.com/image.png)', False),
             ('[reference]: https://example.com/' + 'word/' * 200, False),
             ('Sure. This will cost $20 on the paid plan, so should I fix it?', False),
             ('Let me know if you want me to implement the fix.', False)]
    for text, blocked in cases:
        assert bool(reply_brevity_violations(text)) == blocked, repr(text)
    unfinished_link = '[Documentation](https://example.com/' + 'long/' * 200
    assert scan_text(unfinished_link) == unfinished_link
    long = {'last_user_message': 'Give me a full report / deep dive'}
    assert not reply_brevity_violations(essay, long)
    for text in (essay + ' —', 'Great question!\n' + essay, essay + '\nHope this helps!'):
        assert reply_brevity_violations(text, long)
    import tempfile
    with tempfile.TemporaryDirectory() as raw:
        path = Path(raw) / 'transcript.jsonl'
        for entry in (
                {'type': 'user', 'message': {'role': 'user', 'content': [
                    {'type': 'text', 'text': 'Give me a deep dive'}]}},
                {'type': 'response_item', 'payload': {'role': 'user', 'content': [
                    {'type': 'input_text', 'text': 'Give me a full report'}]}},
                {'type': 'USER_MESSAGE', 'content': 'Give me an exhaustive breakdown'}):
            path.write_text(json.dumps(entry) + '\n')
            assert not reply_brevity_violations(essay, {'transcriptPath': str(path)})
        path.write_text(json.dumps({'type': 'user', 'message': {'content': 'Keep it short'}})
                        + '\n' + json.dumps({'type': 'user', 'message': {'content': [
                            {'type': 'tool_result', 'content': 'Give me a deep dive'}]}}) + '\n')
        assert not explicit_long_request({'transcript_path': str(path), **long})
    for command in ('yeoshare notes.md', 'yeoshare --report /tmp/summary.markdown',
                    'yeoshare --wireframe flow.md', 'true && /usr/bin/yeoshare "notes.MD"',
                    'env MODE=1 yeoshare --title "Report title" --report notes.md',
                    'yeoshare -- --notes.md'):
        assert yeoshare_markdown_block(command) == YEOUX_MARKDOWN_MESSAGE, command
    for command in ('yeoshare --report page.html', 'echo yeoshare notes.md',
                    'yeoshare --delete https://yeoux.net/reports/old.md',
                    'yeoshare -h notes.md', 'yeoshare --help notes.md',
                    'yeoshare --project project.md --title title.markdown --date date.md page.html',
                    'yeoshare --title=notes.md --exploration page.html'):
        assert yeoshare_markdown_block(command) is None, command
    for command in ('yeoshare shot.png', 'yeoshare --exploration shot.jpg',
                    'yeoshare --wireframe shot.jpeg', 'yeoshare shot.webp',
                    'yeoshare --exploration shot.gif'):
        assert yeoshare_markdown_block(command) == YEOUX_IMAGE_MESSAGE, command
    for command in ('yeoshare --delete https://yeoux.net/explorations/old.png',
                    'yeoshare --title shot.png page.html', 'yeoshare page.html'):
        assert yeoshare_markdown_block(command) is None, command
    template = Path(__file__).resolve().parents[1] / 'skills/report-page/template.html'
    with tempfile.TemporaryDirectory() as raw:
        styled = Path(raw) / 'rat_stack.html'
        if template.is_file():
            styled.write_bytes(template.read_bytes())
        else:
            styled.write_text('<!doctype html><html><head><style>@layer rat-base {}</style></head>'
                              '<body><header class="site-nav">Software Factory Companion</header>'
                              '</body></html>')
        plain = Path(raw) / 'plain.html'
        plain.write_text('<!doctype html><html><head><style>body{font-family:sans-serif}</style>'
                         '</head><body><h1>List</h1></body></html>')
        # VSTA-447: --report must carry the Rat Stack /report-page template markers.
        for command in (f'yeoshare --report {plain}',
                        f'cd {raw} && yeoshare --report plain.html'):
            assert yeoshare_markdown_block(command) == YEOUX_UNSTYLED_REPORT_MESSAGE, command
        assert yeoshare_markdown_block('yeoshare --report plain.html',
                                       cwd=raw) == YEOUX_UNSTYLED_REPORT_MESSAGE
        assert yeoshare_markdown_block(f'yeoshare --report {styled}') is None
        for command in (f'yeoshare {plain}', f'yeoshare --exploration {plain}',
                        f'yeoshare --wireframe {plain}', f'yeoshare --delete {plain}'):
            assert yeoshare_markdown_block(command) is None, command
    for section in ('explorations', 'reports', 'wireframes'):
        url = f'https://yeoux.net/{section}/a.MARKDOWN?download=1#top'
        assert yeoux_markdown_links(f'[Report]({url})') == [url]
    assert not yeoux_markdown_links('[Report](https://yeoux.net/reports/a.html)')
    for section in ('explorations', 'reports', 'wireframes'):
        url = f'https://yeoux.net/{section}/a-shot.PNG?raw=1#top'
        assert yeoux_image_links(f'![Proof]({url})') == [url]
    assert not yeoux_image_links('[Page](https://yeoux.net/reports/a.html)')
    assert not yeoux_image_links('[Proof](https://screencast2.com/abc12.png)')
    assert reply_brevity_violations(
        '**Nothing waits on you from Vstack; all verification checks are live.**\n\n- Tests pass across all repos.')
    assert reply_brevity_violations(
        '**Nothing is blocked on you right now.**\n\n- Three UI fixes shipped to production and passed live checks.')
    assert not reply_brevity_violations('Nothing changed and nothing waits on you.')
    # VSTA-441: Clickshades Matt real screenshot trap — buried 'Reply "go"' at the bottom.
    assert reply_brevity_violations(
        '**This autopilot builds only the new Click Blades wiper dev store.**\n\n'
        '- **Owner 1** Wire all 2,506 cars.\n'
        '- **Start** Reply "go" to kick off Owners 1 and 2 now.')
    assert not reply_brevity_violations(
        '**Waiting on you: please confirm before I start the Click Blades autopilot.**\n\n'
        '- **Owner 1** Wire all 2,506 cars.\n'
        '- **Start** Reply "go" to kick off Owners 1 and 2 now.')
    # VSTA-482: direct human questions and explicit Blocked lines never fire the trap.
    buried = (
        '**This autopilot builds only the new Click Blades wiper dev store.**\n\n'
        '- **Owner 1** Wire all 2,506 cars.\n'
        '- **Start** Reply "go" to kick off Owners 1 and 2 now.')
    assert any('buried confirmation trap' in v for v in reply_brevity_violations(buried))
    question = {'last_user_message':
                'Did you ever reply to me when I asked you how we can remove Monzo?'}
    assert is_user_question(question)
    assert not any('buried confirmation trap' in v
                   for v in reply_brevity_violations(buried, question))
    assert not is_user_question({'last_user_message': '[Message from CLI] drain the view?'})
    assert any('buried confirmation trap' in v for v in reply_brevity_violations(
        buried, {'last_user_message': '[Message from CLI] drain the view?'}))
    assert not any('buried confirmation trap' in v for v in reply_brevity_violations(
        buried + '\n\nBlocked: waiting on Valentin for the store link.'))
    for violation in reply_brevity_violations(buried):
        assert 'Waiting on you: please confirm' not in violation
    footer = ('View: [Vstack](https://app.hypertask.ai/project?id=13556&view=vstack) '
              'Open: 5 · Done: 1h 2 · 3h 1 · 6h 0 · 12h 0 · Loop: on (5m) · 20:05 CET')
    assert not reply_brevity_violations(
        '\n'.join('- ' + 'word ' * 31 for _ in range(5)) + '\n\n' + footer)
    assert not reply_brevity_violations('word ' * 40 + '\n' + footer)
    for message in (REPLY_BREVITY_MESSAGE, *reply_brevity_violations('word ' * 161),
                    *reply_brevity_violations('\n'.join('- item' for _ in range(6)))):
        if message.startswith(('paragraph', 'bullet')):
            continue
        for required in ('built HTML', '/report-page', 'template.html', 'never raw .md'):
            assert required in message, message
    print('reply_brevity_guard self-test ok')
    return 0


if __name__ == '__main__':
    if sys.argv[1:] == ['--self-test']:
        sys.exit(self_test())
    sys.exit('Use --self-test or import reply_brevity_violations.')
