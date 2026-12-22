"""Short-reply enforcement through the installed Stop entry point, for GitHub CI."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'hooks'))
from reply_brevity_guard import (REPLY_BREVITY_MESSAGE, explicit_long_request,  # noqa: E402
                                 reply_brevity_violations, scan_text)

HOOK = ROOT / 'hooks/no-bare-ids.py'
HARNESSES = ('claude', 'codex', 'agy')
# Reconstruction of the reported five-paragraph inbox-split mistake, not a verbatim transcript.
ESSAY = (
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
SHORT = ('**Split the inbox by what needs you.**\n\n'
         '- **Attention:** questions and completed replies.\n'
         '- **Working:** agents still running, using the existing conversation state.\n'
         '- **Keep context:** preserve unread markers and selection when rows move.')
MONZO_QUESTION = 'Did you ever reply to me when I asked you how we can remove Monzo?'
MONZO_REPLY = (
    '**No, I never replied to your Monzo question.**\n\n'
    '- **Remove Monzo:** open Settings, Connected apps, select Monzo, then Remove access.\n'
    '- **Why you did not see it:** my earlier turn ended before your question arrived.\n\n'
    'Waiting on you: please confirm before I start the removal steps.')
PULSE_FOOTER = (
    'View: [Vstack](https://app.hypertask.ai/project?id=13556&view=vstack) '
    'Open: 5 · Done: 1h 2 · 3h 1 · 6h 0 · 12h 0 · Loop: on (5m) · 20:05 CET')


def user(text):
    return {'type': 'user', 'message': {'role': 'user', 'content': [{'type': 'text', 'text': text}]}}


class ReplyBrevityStop(unittest.TestCase):
    def hook(self, harness, reply, prompt='What should change?', extra=None, user_entries=None):
        with tempfile.TemporaryDirectory() as raw:
            transcript = Path(raw) / 'transcript.jsonl'
            if harness == 'agy':
                entries = [{'type': 'USER_MESSAGE', 'content': prompt},
                           {'type': 'PLANNER_RESPONSE', 'source': 'MODEL', 'content': reply}]
                payload = {'hookEventName': 'Stop', 'transcriptPath': str(transcript)}
            elif harness == 'codex':
                entries = [{'type': 'response_item', 'payload': {'type': 'message', 'role': 'user',
                            'content': [{'type': 'input_text', 'text': prompt}]}}]
                payload = {'hook_event_name': 'Stop', 'transcript_path': str(transcript),
                           'last_assistant_message': reply}
            else:
                entries = [user(prompt), {'type': 'assistant', 'message': {'role': 'assistant',
                           'content': [{'type': 'text', 'text': reply}]}}]
                payload = {'hook_event_name': 'Stop', 'transcript_path': str(transcript)}
            entries.extend(user_entries or [])
            transcript.write_text(''.join(json.dumps(entry) + '\n' for entry in entries))
            payload.update(extra or {})
            env = {**os.environ, 'HOME': raw, 'MULTIBOT_SESSION_ID': '', 'PLAN_PICK_WORKER': '1',
                   'SETTLED_DECISIONS_PATH': str(Path(raw) / 'missing.json')}
            result = subprocess.run([sys.executable, str(HOOK), '--harness', harness],
                                    input=json.dumps(payload), text=True, capture_output=True,
                                    env=env, cwd=raw, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout or '{}')

    def assert_allowed(self, harness, reply, **kwargs):
        self.assertEqual(self.hook(harness, reply, **kwargs), {})

    def assert_blocked(self, harness, reply, phrase, **kwargs):
        verdict = self.hook(harness, reply, **kwargs)
        self.assertEqual(verdict.get('decision'), 'continue' if harness == 'agy' else 'block')
        self.assertIn('BLOCKED by reply_brevity_guard:', verdict.get('reason', ''))
        self.assertIn(phrase, verdict['reason'])

    def test_inbox_essay_blocks_and_bluf_passes_on_all_harnesses(self):
        self.assertLessEqual(len(SHORT.split()), len(ESSAY.split()) / 4)
        for harness in HARNESSES:
            with self.subTest(harness=harness):
                self.assert_blocked(harness, ESSAY, '5 prose paragraphs')
                self.assert_allowed(harness, SHORT)

    def test_each_mechanical_violation_on_every_harness(self):
        cases = [('Done — ready.', 'em dash'), ('Great question!', 'filler opener'),
                 ('Ready. Hope this helps!', 'filler closer'), ('Oops, retrying.', 'hand-wringing'),
                 ('\n'.join('- item' for _ in range(6)), 'list has 6 items'),
                 ('- ' + 'word ' * 36, 'bullet is 36 words'),
                 ('word ' * 56, 'paragraph is 56 words'),
                 ('word ' * 161, 'reply is 161 words (limit 160)')]
        for harness in HARNESSES:
            for text, phrase in cases:
                with self.subTest(harness=harness, phrase=phrase):
                    self.assert_blocked(harness, text, phrase)

    def test_deep_dive_transcripts_exempt_only_length(self):
        for harness in HARNESSES:
            with self.subTest(harness=harness):
                args = {'prompt': 'Give me a full report / deep dive'}
                self.assert_allowed(harness, ESSAY, **args)
                self.assert_allowed(harness, '\n'.join('- ' + 'word ' * 36 for _ in range(6)), **args)
                self.assert_blocked(harness, ESSAY + ' —', 'em dash', **args)
                self.assert_blocked(harness, 'Great question!\n' + ESSAY, 'filler opener', **args)
                self.assert_blocked(harness, ESSAY + '\nHope this helps!', 'filler closer', **args)

    def test_markdown_report_links_block_on_every_harness(self):
        for harness in HARNESSES:
            with self.subTest(harness=harness):
                verdict = self.hook(harness, '[Report](https://yeoux.net/reports/abc-notes.md)')
                self.assertEqual(verdict.get('decision'), 'continue' if harness == 'agy' else 'block')
                for required in ('built HTML', '/report-page', 'skills/report-page/template.html'):
                    self.assertIn(required, verdict.get('reason', ''))
                self.assert_allowed(harness, '[Report](https://yeoux.net/reports/abc-notes.html)')

    def test_second_stop_does_not_loop(self):
        for harness in HARNESSES:
            self.assert_allowed(harness, ESSAY, extra={'stop_hook_active': True})
        self.assert_allowed('agy', ESSAY, extra={'continuationActive': True})

    def test_non_prose_and_long_link_destinations_pass(self):
        cases = ['\n'.join('> ' + line for line in ESSAY.splitlines()),
                 '```text\n' + ESSAY + ' —\n```', '~~~~text\n~~~\n' + ESSAY + ' —\n~~~~',
                 'Read `Oops — ' + 'word ' * 200 + '`.',
                 '[Documentation](https://example.com/' + 'long/' * 200 + ')',
                 '![Oops — preview](https://example.com/image.png)',
                 '[Documentation][ref]\n\n[ref]: https://example.com/' + 'long/' * 200,
                 '\n'.join('| ' + 'word ' * 80 + '|' for _ in range(8))]
        for harness in HARNESSES:
            for text in cases:
                with self.subTest(harness=harness, text=text[:40]):
                    self.assert_allowed(harness, text)

    def test_monzo_question_answer_is_not_forced_into_blocked_waiting(self):
        for harness in HARNESSES:
            with self.subTest(harness=harness):
                self.assert_allowed(harness, MONZO_REPLY, prompt=MONZO_QUESTION)
                self.assert_blocked(harness, MONZO_REPLY, 'buried confirmation trap',
                                    prompt='Remove Monzo from my connected apps.')

    def test_buried_confirmation_suppressed_by_explicit_blocked_line(self):
        reply = (
            '**Start the Click Blades autopilot.**\n\n'
            'Blocked: waiting on Valentin for the dev store link.\n'
            '- **Start** Reply "go" to kick off Owners 1 and 2 now.')
        for harness in HARNESSES:
            with self.subTest(harness=harness):
                self.assert_allowed(harness, reply,
                                    prompt='Run the Click Blades autopilot.')

    def test_pulse_footer_is_not_counted_against_word_limit(self):
        bullets = '\n'.join('- ' + 'word ' * 31 for _ in range(5))
        for harness in HARNESSES:
            with self.subTest(harness=harness):
                self.assert_allowed(harness, f'{bullets}\n\n{PULSE_FOOTER}')

    def test_existing_go_ahead_diagnostic_is_preserved(self):
        for harness in HARNESSES:
            verdict = self.hook(harness, 'Let me know if you want me to implement the fix.')
            self.assertIn('stops to ask Valentin for go-ahead', verdict.get('reason', ''))
            self.assertNotIn('reply_brevity_guard', verdict['reason'])
            self.assert_allowed(harness, 'Sure. This will cost $20 on the paid plan, so should I fix it?')

    def test_latest_real_user_turn_not_tool_results_controls_exemption(self):
        entries = [user('Give me a deep dive'), user('Keep it short'),
                   {'type': 'user', 'message': {'role': 'user', 'content': [
                       {'type': 'tool_result', 'content': 'Give me a full report'}]}},
                   dict(user('Give me a full report'), isSidechain=True),
                   dict(user('Give me a full report'), isMeta=True)]
        self.assert_blocked('claude', ESSAY, '5 prose paragraphs', user_entries=entries)


class ReplyBrevityRules(unittest.TestCase):
    def test_publication_guidance_requires_built_html(self):
        messages = [REPLY_BREVITY_MESSAGE]
        for reply, prefix in (('word ' * 161, 'reply is 161'),
                              ('\n'.join('- item' for _ in range(6)), 'list has 6')):
            messages.append(next(message for message in reply_brevity_violations(reply)
                                 if message.startswith(prefix)))
        for message in messages:
            for required in ('built HTML', '.html', '/report-page',
                             '~/.local/share/vstack/skills/report-page/template.html',
                             'never raw .md or .markdown', 'https://yeoux.net', 'yeoshare'):
                with self.subTest(message=message, required=required):
                    self.assertIn(required, message)

    def test_scan_keeps_titles_not_markdown_destinations(self):
        text = ('[Article [beta]](https://example.com/wiki/Foo_(bar) "Title")\n'
                '![alt —](https://example.com/image_(beta).png)\n'
                '[ref]: <https://example.com/long> "Title"\n> Oops —\n`Oops —`')
        self.assertEqual(scan_text(text).strip(), 'Article [beta]')

    def test_length_boundaries(self):
        self.assertEqual(reply_brevity_violations('word ' * 55), [])
        self.assertEqual(reply_brevity_violations('- ' + 'word ' * 35), [])
        self.assertEqual(reply_brevity_violations('\n'.join('- item' for _ in range(5))), [])
        text = '\n\n'.join('word ' * 24 for _ in range(3))
        self.assertEqual(reply_brevity_violations(text), [])
        text = '\n\n'.join('word ' * 25 for _ in range(3))
        self.assertTrue(any('3 prose paragraphs' in v for v in reply_brevity_violations(text)))
        text = '\n'.join('- ' + 'word ' * 32 for _ in range(5))
        self.assertEqual(reply_brevity_violations(text), [])

    def test_wrapped_and_numbered_lists(self):
        for marker in ('-', '*', '+', '1.', '1)'):
            self.assertTrue(any('list has 6' in v for v in reply_brevity_violations(
                '\n'.join(marker + ' item' for _ in range(6)))))
        violations = reply_brevity_violations('- ' + 'word ' * 20 + '\n  ' + 'word ' * 16)
        self.assertTrue(any('bullet is 36' in v for v in violations))
        self.assertEqual(reply_brevity_violations('- one\n- two\n\n- three\n- four\n- five\n- six'), [])

    def test_full_opener_and_closer_sets(self):
        for opener in ('Good point.', 'Excellent catch!', 'Interesting question.', 'Certainly,',
                       'Absolutely!', 'Sure!', "Sure, I'd be happy to help", 'Sure, I can do that',
                       'Sure, let me do that', 'Let me start', 'Let me begin', 'Let me walk',
                       'Let me explain', 'Let me think', "I'll now check", 'Ill go ahead',
                       'Looking at your code', 'To answer your question', 'Thanks for asking'):
            self.assertTrue(reply_brevity_violations(opener), opener)
        for closer in ('Hope that helps', 'Happy to clarify', 'Happy to dig', 'Happy to assist',
                       'Feel free to ask', "Don't hesitate to ask", 'If you have any questions',
                       'If you need any help', 'Anything else you need', 'Anything else I can do'):
            self.assertTrue(reply_brevity_violations('Ready. ' + closer), closer)

    def test_transcript_precedes_fallback_and_codex_event_messages_work(self):
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / 'transcript.jsonl'
            path.write_text('not json\n[]\n' + json.dumps({'type': 'event_msg', 'payload': {
                'type': 'user_message', 'message': 'Give me a FULL REPORT'}}) + '\n')
            self.assertTrue(explicit_long_request({'transcript_path': str(path)}))
            path.write_text(json.dumps(user('Keep it short')) + '\n')
            self.assertFalse(explicit_long_request({'transcriptPath': str(path),
                                                   'last_user_message': 'Give me a full report'}))
        self.assertTrue(explicit_long_request({'transcript_path': '/missing/transcript',
                                              'last_user_message': 'Give me a deep dive'}))
        self.assertFalse(explicit_long_request({'last_user_message': 'Brief status please'}))

    def test_pulse_footer_excluded_from_word_and_paragraph_limits(self):
        bullets = '\n'.join('- ' + 'word ' * 31 for _ in range(5))
        self.assertGreater(len(PULSE_FOOTER.split()) + 155, 160)
        self.assertEqual(reply_brevity_violations(f'{bullets}\n\n{PULSE_FOOTER}'), [])
        self.assertEqual(reply_brevity_violations('word ' * 40 + '\n' + PULSE_FOOTER), [])
        self.assertTrue(any('reply is ' in v for v in reply_brevity_violations(
            '\n'.join('- ' + 'word ' * 33 for _ in range(5)))))

    def test_user_question_and_blocked_suppression(self):
        buried = (
            '**Start the Click Blades autopilot.**\n\n'
            '- **Start** Reply "go" to kick off Owners 1 and 2 now.')
        self.assertTrue(any('buried confirmation trap' in v
                            for v in reply_brevity_violations(buried)))
        self.assertFalse(any('buried confirmation trap' in v for v in
                             reply_brevity_violations(
                                 buried, {'last_user_message': MONZO_QUESTION})))
        self.assertFalse(any('buried confirmation trap' in v for v in
                             reply_brevity_violations(
                                 buried + '\n\nBlocked: waiting on Valentin.')))
        self.assertFalse(any('Waiting on you: please confirm' in v
                             for v in reply_brevity_violations(buried)))


if __name__ == '__main__':
    unittest.main()
