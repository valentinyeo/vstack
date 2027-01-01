"""A reply to Valentin names the work in plain words, never a bare ticket key.

Valentin, 2026-11-22: "they must not just constantly give me IDs for tickets. SOFT-3072 means nothing to me.
am i supposed to memorize this?" valentin-mode already says "Full https:// URLs, never a bare ticket id", but
a rule in markdown was broken all day. The Stop hook reads the chat's last assistant reply and blocks it while
a key like ABCD-123 sits outside a full https:// link. Code blocks and his own quoted words are ignored.
Valentin, 2026-11-24: "agents must reply with hypertask tickets and pr urls, never JUST pr urls", so the same
hook blocks a reply that shows a pull request link with no ticket link beside it.
Every visible URL must be a titled Markdown link, not a bare URL or an unhelpful label.
Images, code blocks, inline code, and quoted lines are exempt from the URL check.
A reply that diagnoses a clear reversible bug and then stops to ask Valentin for go-ahead is blocked too:
pstack principle-never-block-on-the-human says file it, fix it, verify it, ship it, then report it.
Money, keys, deleting live data, exposing a private repo, and design choices still stop and ask.

The hook is declared in skills/valentin-mode/SKILL.md's frontmatter and also used by Antigravity.
It reads transcripts inline without importing another skill.
"""
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / 'hooks/no-bare-ids.py'
SKILL = ROOT / 'skills/valentin-mode/SKILL.md'
BESIDE_SKILL = ROOT / 'skills/valentin-mode/no-bare-ids.py'
RULES = ROOT / 'CLAUDE.md'
MESSAGE = 'Name the work in plain words. If he needs the ticket, give a titled Markdown link.'
PR_MESSAGE = 'Every pull request link comes with the Hypertask ticket link for that work, never alone.'
URL_MESSAGE = 'BLOCKED by no-bare-ids: your reply shows bare or untitled URLs to Valentin:'
IMAGE_MESSAGE = 'Image upload/link to yeoux.net blocked: yeoux.net sits behind login so Multi Bot cannot embed images.'
GO_AHEAD_MESSAGE = 'BLOCKED by no-bare-ids: your reply stops to ask Valentin for go-ahead on a clear reversible fix:'
GITHUB_MINUTES_MESSAGE = ('never propose raising GitHub Actions spending limits, paying for '
                          'GitHub Actions minutes, or updating GitHub billing to keep a repo private:')
TICKET = 'https://app.hypertask.ai/detail/project-13556/213'
PR = 'https://github.com/valentinyeo/vstack/pull/378'


def human(text):
    return {'type': 'user', 'message': {'role': 'user', 'content': [{'type': 'text', 'text': text}]}}


def say(text):
    return {'type': 'assistant', 'isSidechain': False,
            'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': text}]}}


class NoBareIds(unittest.TestCase):
    def hook(self, reply=None, entries=None, payload=None, harness=None):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        if payload is None:
            transcript = folder / 'transcript.jsonl'
            lines = entries if entries is not None else [human('what is left?'), say(reply)]
            transcript.write_text(''.join(json.dumps(entry) + '\n' for entry in lines))
            payload = json.dumps({'hook_event_name': 'Stop', 'transcript_path': str(transcript)})
        args = [sys.executable, str(HOOK)] + (["--harness", harness] if harness else [])
        return subprocess.run(args, input=payload, text=True,
                              capture_output=True, check=False)

    def reason(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.strip(), 'expected a blocking decision, but the reply passed')
        answer = json.loads(result.stdout)
        self.assertEqual(answer.get('decision'), 'block')
        return answer.get('reason', '')

    def assert_blocked(self, reply, message=MESSAGE):
        reason = self.reason(self.hook(reply))
        self.assertIn(message, reason)
        return reason

    def assert_passes(self, reply):
        result = self.hook(reply)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), '', 'a clean reply prints nothing: ' + result.stdout)

    def test_a_bare_key_blocks_the_reply(self):
        reason = self.assert_blocked('SOFT-3072 is first')
        self.assertIn('SOFT-3072', reason)

    def test_a_titled_ticket_link_passes(self):
        self.assert_passes('[Idle-stop removal](https://app.hypertask.ai/detail/project-2060/3072)')

    def test_bare_ticket_and_general_urls_block_the_reply(self):
        for url in (TICKET, 'http://example.com', 'https://example.com/docs'):
            with self.subTest(url=url):
                reason = self.assert_blocked(f'Read {url}', URL_MESSAGE)
                self.assertIn(url, reason)

    def test_untitled_links_block_the_reply(self):
        for label in ('', '  ', 'https://example.com', 'http://example.com', '#378', '213',
                      'PR #378', 'ticket #378', 'issue #378', 'link', 'Here', 'URL', 'pr',
                      'TICKET', 'VSTA-213'):
            with self.subTest(label=label):
                reason = self.assert_blocked(f'[{label}]({TICKET})', URL_MESSAGE)
                self.assertIn(TICKET, reason)

    def test_an_untitled_pr_link_blocks_even_with_a_titled_ticket(self):
        reason = self.assert_blocked(f'[PR #378]({PR}) for [Idle-stop removal]({TICKET})', URL_MESSAGE)
        self.assertNotIn(PR_MESSAGE, reason)

    def test_yeoux_image_links_block_while_screencast2_pass(self):
        for section in ('explorations', 'reports', 'wireframes'):
            for suffix in ('png', 'jpg', 'jpeg', 'webp', 'gif'):
                with self.subTest(section=section, suffix=suffix):
                    reason = self.assert_blocked(
                        f'[desktop proof](https://yeoux.net/{section}/shot.{suffix})', IMAGE_MESSAGE)
                    self.assertIn('sc2-upload', reason)
        for reply in ('[desktop proof](https://screencast2.com/abc12.png)',
                      '![desktop proof](https://screencast2.com/abc12.png)'):
            with self.subTest(reply=reply):
                self.assert_passes(reply)

    def test_titled_web_links_and_images_pass(self):
        for reply in ('[Example documentation](https://example.com/docs)',
                      '[Example documentation](http://example.com/docs)',
                      '![Preview](https://hypertask.app/shot.png)'):
            with self.subTest(reply=reply):
                self.assert_passes(reply)

    def test_bare_urls_in_code_and_quotes_pass(self):
        for reply in (f'```text\n{TICKET}\n```', f'Check `{TICKET}`.', f'> {TICKET}',
                      f'  > {TICKET}'):
            with self.subTest(reply=reply):
                self.assert_passes(reply)

    def test_inline_code_in_titled_labels_passes(self):
        for reply in ('[`plan-pick`](https://example.com)',
                      f'[`plan-pick` PR #378]({PR}) for [Idle-stop removal]({TICKET})',
                      '[``plan-pick``](https://example.com)'):
            with self.subTest(reply=reply):
                self.assert_passes(reply)

    def test_inline_code_does_not_make_untitled_labels_valid(self):
        for label, url in (('https://example.com', 'https://example.com'), ('#378', PR),
                           ('VSTA-213', TICKET), ('link', 'https://example.com')):
            for ticks in ('`', '``'):
                with self.subTest(label=label, ticks=ticks):
                    reason = self.assert_blocked(f'[{ticks}{label}{ticks}]({url})', URL_MESSAGE)
                    self.assertIn(url, reason)

    def test_nested_labels_hover_titles_and_balanced_url_parentheses_pass(self):
        for reply in ('[Fix [beta] feature](https://example.com)',
                      '[Example](https://example.com "Hover title")',
                      "[Example](https://example.com 'Hover title')",
                      '[Foo article](https://en.wikipedia.org/wiki/Foo_(bar))',
                      '![Preview [beta]](https://example.com/shot_(beta).png "Preview")'):
            with self.subTest(reply=reply):
                self.assert_passes(reply)

    def test_reference_links_pass_with_titled_labels(self):
        for reply in (
                '[Idle-stop removal][t1]\n\n[t1]: https://app.hypertask.ai/detail/project-2060/3072',
                f'[Idle-stop removal][link]\n\n[link]: <{TICKET}> "Hover title"',
                f"[Idle-stop removal][LINK]\n\n[link]: {TICKET} 'Hover title'",
                f'[Idle-stop removal]: {TICKET}',
                f'[`plan-pick` PR #378][pr] for [Idle-stop removal][ticket]\n\n'
                f'[pr]: {PR}\n[ticket]: {TICKET}'):
            with self.subTest(reply=reply):
                self.assert_passes(reply)

    def test_reference_links_still_require_real_titles(self):
        for label in ('', '#378', 'link', '`link`', 'https://example.com', '`VSTA-213`'):
            with self.subTest(label=label):
                self.assert_blocked(f'[{label}][ref]\n\n[ref]: {TICKET}', URL_MESSAGE)
        self.assert_blocked(f'[link]: {TICKET}', URL_MESSAGE)

    def test_extended_code_exemptions_apply_to_all_checks(self):
        content = f'VSTA-213 {PR} https://example.com'
        for reply in (f'~~~text\n{content}\n~~~',
                      f'~~~~text\n~~~\n{content}\n~~~~',
                      f'````text\n```\n{content}\n````',
                      f'    {content}', f'Check ``{content}``.',
                      f'Check ``a `backtick` {content}``.', f'Check ```{content}```.',
                      f'```{content}```', f'~~~text\n{content}\n~~~~~',
                      f'```text\n{content}\n`````'):
            with self.subTest(reply=reply):
                self.assert_passes(reply)
                self.assert_blocked(f'{reply}\n\nhttps://example.com/raw', URL_MESSAGE)
                self.assert_blocked(f'{reply}\n\nVSTA-213')
                self.assert_blocked(f'{reply}\n\n[Remove idle-stop hook]({PR})', PR_MESSAGE)

    def test_flagged_urls_are_unique_in_appearance_order(self):
        first = 'https://example.com/first'
        second = 'https://example.com/second'
        reply = f'{first}.,;:!?)> [link]({second}) {first} [here]({second})'
        reason = self.assert_blocked(reply, URL_MESSAGE)
        self.assertIn(f'{URL_MESSAGE} {first}, {second}.\n', reason)

    def test_titled_links_and_images_do_not_hide_bare_urls(self):
        reason = self.assert_blocked(
            f'![Preview](https://hypertask.app/shot.png) [Idle-stop removal]({TICKET}) '
            'https://example.com/raw', URL_MESSAGE)
        self.assertIn('https://example.com/raw', reason)
        self.assertNotIn('https://hypertask.app/shot.png', reason)
        self.assertNotIn(TICKET, reason)

    def test_a_key_only_inside_a_code_block_passes(self):
        self.assert_passes('The fix sits here:\n\n```\ngit log --grep SOFT-3072\n```\n\nIt stops the idle kill.')

    def test_a_key_only_in_his_own_words_passes(self):
        self.assert_passes('You wrote:\n\n> what about SOFT-3072?\n\nThat one shipped yesterday.')

    def test_several_keys_are_all_named(self):
        reason = self.assert_blocked('VSTA-119 and SOFT-3072 both wait on the merge.')
        self.assertIn('VSTA-119', reason)
        self.assertIn('SOFT-3072', reason)

    def test_an_inline_code_key_passes(self):
        self.assert_passes('The branch is `vsta-no-bare-ids`, named after the work, not the number.')

    def test_a_reply_without_a_key_passes(self):
        self.assert_passes('The idle-stop removal is live. Two of three checks pass.')

    def test_an_encoding_name_is_not_a_ticket(self):
        self.assert_passes('The file is read as UTF-8, then SHA-256 hashed.')

    def test_a_second_stop_does_not_loop(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        transcript = folder / 'transcript.jsonl'
        transcript.write_text(json.dumps(say('SOFT-3072 is first')) + '\n')
        result = subprocess.run([sys.executable, str(HOOK)], text=True, capture_output=True, check=False,
                                input=json.dumps({'stop_hook_active': True,
                                                  'transcript_path': str(transcript)}))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), '')

    def test_antigravity_stop_contract(self):
        with tempfile.TemporaryDirectory() as raw:
            transcript = Path(raw) / 'transcript.jsonl'
            transcript.write_text(json.dumps({'type': 'PLANNER_RESPONSE', 'source': 'MODEL',
                                              'content': 'SOFT-3072 is first'}) + '\n')
            for harness in (None, 'agy'):
                payload = {'hookEventName': 'Stop', 'transcriptPath': str(transcript)}
                result = self.hook(payload=json.dumps(payload), harness=harness)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout)['decision'], 'continue')
                payload['continuationActive'] = True
                result = self.hook(payload=json.dumps(payload), harness=harness)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout), {})

    def test_antigravity_cli_and_event_detection(self):
        for payload, harness in (({'last_assistant_message': 'SOFT-3072'}, 'agy'),
                                 ({'hookEventName': 'Stop', 'last_assistant_message': 'SOFT-3072'}, None)):
            result = self.hook(payload=json.dumps(payload), harness=harness)
            self.assertEqual(json.loads(result.stdout)['decision'], 'continue')

    def test_antigravity_allow_returns_json_for_each_detection_path(self):
        for detection, harness in (({}, 'agy'), ({'hookEventName': 'Stop'}, None),
                                   ({'transcriptPath': '/nonexistent/x.jsonl'}, None)):
            for reply, active in (('The cleanup is ready.', {}),
                                  ('SOFT-3072', {'continuationActive': True}),
                                  ('SOFT-3072', {'stop_hook_active': True})):
                with self.subTest(detection=detection, harness=harness, active=active):
                    payload = {**detection, **active, 'last_assistant_message': reply}
                    result = self.hook(payload=json.dumps(payload), harness=harness)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(json.loads(result.stdout), {})

    def test_antigravity_bad_input_fails_open_with_json(self):
        for payload in ('not json', '', 'null', '[]'):
            with self.subTest(payload=payload):
                result = self.hook(payload=payload, harness='agy')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout), {})

    def test_a_pull_request_link_alone_blocks_the_reply(self):
        reason = self.assert_blocked(f'The PR is up: {PR}', PR_MESSAGE)
        self.assertIn(PR, reason)
        self.assertIn(URL_MESSAGE, reason)

    def test_a_titled_pull_request_link_alone_still_blocks_the_reply(self):
        reason = self.assert_blocked(f'[Remove idle-stop hook (#378)]({PR})', PR_MESSAGE)
        self.assertNotIn(URL_MESSAGE, reason)

    def test_a_pull_request_link_with_its_ticket_link_passes(self):
        self.assert_passes(f'[Remove idle-stop hook (#378)]({PR}) for [Idle-stop removal]({TICKET})')

    def test_a_pull_request_link_only_inside_a_code_block_passes(self):
        self.assert_passes(f'Pushed this:\n\n```\n{PR}\n```\n\nCI is running.')

    def test_a_pull_request_link_only_in_his_own_words_passes(self):
        self.assert_passes(f'You wrote:\n\n> {PR}?\n\nThat one merged.')

    def test_several_pull_requests_with_one_ticket_link_pass(self):
        other = 'https://github.com/valentinyeo/vstack/pull/379'
        self.assert_passes(f'[Remove idle-stop hook]({PR}) and [Update idle-stop tests]({other}) '
                           f'both serve [Idle-stop removal]({TICKET})')

    def test_a_bare_key_and_a_lone_pull_request_link_are_both_named(self):
        reason = self.assert_blocked(f'SOFT-3072 is {PR}')
        self.assertIn(MESSAGE, reason)
        self.assertIn(PR_MESSAGE, reason)

    def test_garbage_input_and_a_missing_transcript_pass(self):
        for payload in ('not json', '', 'null', '[]', json.dumps({'transcript_path': '/nonexistent/x.jsonl'})):
            with self.subTest(payload=payload):
                result = self.hook(payload=payload)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), '')

    def test_antigravity_reply_is_read_without_the_retired_reader(self):
        entries = [{'type': 'PLANNER_RESPONSE', 'source': 'MODEL', 'content': 'VSTA-357 is ready'}]
        self.assertIn('VSTA-357', self.reason(self.hook(entries=entries)))
        entries.append({'type': 'PLANNER_RESPONSE', 'source': 'SYSTEM', 'content': 'not a reply'})
        self.assertIn('VSTA-357', self.reason(self.hook(entries=entries)))

    def test_last_main_assistant_reply_wins_over_sidechains(self):
        entries = [say('The cleanup is ready.'), dict(say('VSTA-357 is ready'), isSidechain=True)]
        result = self.hook(entries=entries)
        self.assertEqual(result.stdout, '')

    def test_last_assistant_payload_is_used_when_transcript_is_missing(self):
        result = self.hook(payload=json.dumps({'last_assistant_message': 'VSTA-357 is ready'}))
        self.assertIn('VSTA-357', self.reason(result))

    def test_go_ahead_questions_block_the_reply(self):
        for reply in ('Next: reply fix threads if you want me to ship all three fixes now',
                      'Should I fix it now?',
                      'Want me to apply this patch?',
                      'Let me know if you want me to implement the fix.',
                      'Say the word and I ship it.',
                      'Give me the go-ahead to fix it.'):
            with self.subTest(reply=reply):
                reason = self.assert_blocked(reply, GO_AHEAD_MESSAGE)
                self.assertIn('principle-never-block-on-the-human', reason)
                self.assertIn('Only stop to ask when money, keys, deleting live data', reason)

    def test_the_go_ahead_message_quotes_the_matched_phrase(self):
        reason = self.assert_blocked('Should I fix it now?', GO_AHEAD_MESSAGE)
        self.assertIn('"Should I fix"', reason)

    def test_a_real_decision_gate_exempts_the_ask(self):
        for reply in ('This costs $20 on the paid plan. Should I fix it now?',
                      'I need an API key and a secret to ship. Want me to apply the patch?',
                      'That job deletes live database rows. Shall I fix it?',
                      'Wiping the production bucket first. Let me know if you want me to ship.',
                      'The change makes the private repo public. Should I fix it?',
                      'Two design variants are ready: option A or option B. Want me to apply one?',
                      'This is a needs-design call and a real tradeoff. Which approach should I fix first?'):
            with self.subTest(reply=reply):
                self.assert_passes(reply)

    def test_plain_status_reports_pass_the_go_ahead_check(self):
        for reply in ('Shipped the fix.', 'Fixed it, verified it, and it is live now.'):
            with self.subTest(reply=reply):
                self.assert_passes(reply)

    def test_a_quoted_or_coded_go_ahead_question_passes(self):
        for reply in ('You wrote:\n\n> Should I fix it?\n\nI already did.',
                      'Use this:\n\n```\nShould I fix it?\n```\n\nIt shipped.',
                      'The flag is `should I fix it` in the log.'):
            with self.subTest(reply=reply):
                self.assert_passes(reply)

    def test_go_ahead_names_alongside_another_finding(self):
        reason = self.assert_blocked('VSTA-213 is the ticket. Should I fix it now?', GO_AHEAD_MESSAGE)
        self.assertIn(MESSAGE, reason)

    def test_triage_github_billing_proposal_blocks_by_reason_and_both_harnesses(self):
        quote = ('Fastest fix: Update payment or raise the Actions spending limit in GitHub Billing '
                 'and plans to keep the repo private and resume builds right away.')
        spec = importlib.util.spec_from_file_location('no_bare_ids_hook', HOOK)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertIn(GITHUB_MINUTES_MESSAGE, module.reason({'last_assistant_message': quote}))
        reason = self.assert_blocked(quote, GITHUB_MINUTES_MESSAGE)
        self.assertIn('Update payment or raise the Actions spending limit', reason)
        for payload, harness, decision in ((json.dumps({'last_assistant_message': quote}), None, 'block'),
                                           (json.dumps({'last_assistant_message': quote}), 'agy',
                                            'continue')):
            with self.subTest(harness=harness):
                result = self.hook(payload=payload, harness=harness)
                self.assertEqual(result.returncode, 0, result.stderr)
                answer = json.loads(result.stdout)
                self.assertEqual(answer.get('decision'), decision)
                self.assertIn(GITHUB_MINUTES_MESSAGE, answer.get('reason', ''))

    def test_github_minutes_variations_block_the_reply(self):
        for reply in ('Increase the GitHub Actions spending limit.',
                      'Buy extra GitHub Actions minutes to keep the repo private.',
                      'Upgrade GitHub Billing for more private CI minutes.'):
            with self.subTest(reply=reply):
                reason = self.assert_blocked(reply, GITHUB_MINUTES_MESSAGE)
                self.assertIn(reply, reason)

    def test_github_minutes_refusals_status_notes_and_private_repo_gate_pass(self):
        spec = importlib.util.spec_from_file_location('no_bare_ids_hook', HOOK)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for reply in ('Never raise the GitHub Actions spending limit or pay for private minutes; '
                      'scrub and make the repo public instead.',
                      'Checks failed because GitHub reported recent account payments have failed; '
                      'I noted it on the ticket and did not merge around CI.',
                      'This existing private repo has customer data, so please confirm before I '
                      'scrub and flip it public.'):
            with self.subTest(reply=reply):
                self.assert_passes(reply)
                self.assertEqual(module.reason({'last_assistant_message': reply}), '')

    def test_its_self_test_passes(self):
        result = subprocess.run([sys.executable, str(HOOK), '--self-test'], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('no-bare-ids self-test ok', result.stdout)


class Wiring(unittest.TestCase):
    """Loading valentin-mode is what switches the check on, so the wiring is the feature."""

    def test_the_skill_registers_the_stop_hook(self):
        text = SKILL.read_text()
        self.assertIn('command: python3 "$CLAUDE_PLUGIN_ROOT/no-bare-ids.py"', text)

    def test_the_skill_requires_titled_markdown_links(self):
        text = SKILL.read_text()
        self.assertIn('Format every link as Markdown using the ticket, pull request, or page title', text)
        self.assertIn('`[Title](https://...)`', text)
        self.assertIn('never a bare URL, a server path, or a bare ticket id', text)

    def test_pospeak_requires_titled_markdown_links_too(self):
        text = (ROOT / 'skills/pospeak/SKILL.md').read_text()
        self.assertIn('[Title](https://...)', text)
        self.assertIn('[Title](https://app.hypertask.ai/detail/project-15/3895)', text)
        self.assertIn('[PR title (#412)](https://github.com/<org>/<repo>/pull/412)', text)
        self.assertIn('open [Hypertask login](https://app.hypertask.ai/login)', text)
        self.assertIn('titled markdown links', text)
        self.assertNotIn('Plain-text URL, not a markdown', text)
        self.assertNotIn('full https URLs', text)
        self.assertNotIn('HTPR-3895', text)

    def test_screenshots_use_titled_links_or_markdown_images(self):
        text = SKILL.read_text()
        self.assertIn('Visuals & image embeds', text)
        self.assertIn('![Caption](https://screencast2.com/<id>.png)', text)

    def test_the_hook_sits_beside_the_skill_as_a_link_to_the_shared_copy(self):
        self.assertTrue(BESIDE_SKILL.is_symlink(), 'no-bare-ids.py must be a symlink to the shared hook')
        self.assertEqual(BESIDE_SKILL.resolve(), HOOK.resolve())

    def test_the_rule_table_names_the_hook_and_this_test(self):
        text = RULES.read_text()
        self.assertIn('No bare ticket ids to Valentin', text)
        self.assertIn('hooks/no-bare-ids.py', text)
        self.assertIn('tests/test_no_bare_ids.py', text)


if __name__ == '__main__':
    unittest.main()
