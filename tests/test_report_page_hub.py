"""yeoux.net is the default hub for reports, explorations, quick HTML drafts and wireframes.

Valentin, 2026-12-03 (VSTA-416): agents starting new repos kept dumping explorations,
quick HTML drafts and wireframes into local files or a localhost port instead of
https://yeoux.net. The default for every repo and every agent is yeoux.net through
yeoshare, with two exceptions: Hypertask's own surfaces, and a repo that already has an
established client-facing portal (for example Funeral Prints on crolab.org).

The rule comes with a check in the same Stop hook that guards bare ids: a reply that
points Valentin at a local .html path or a localhost HTML preview is blocked. Inline
code, quoted lines and code blocks are exempt, the way they are for every other check.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / 'hooks/no-bare-ids.py'
MODE_SKILL = ROOT / 'skills/valentin-mode/SKILL.md'
REPORT_SKILL = ROOT / 'skills/report-page/SKILL.md'
TEMPLATE = ROOT / 'skills/report-page/template.html'
RULES = ROOT / 'CLAUDE.md'
MESSAGE = 'publish reports, explorations, quick HTML drafts and wireframes to https://yeoux.net'
PUBLISHED = '[Wireframe](https://yeoux.net/wireframes/abc-nav.html)'


class LocalHtmlDumps(unittest.TestCase):
    def hook(self, reply):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        transcript = folder / 'transcript.jsonl'
        transcript.write_text(''.join(json.dumps(entry) + '\n' for entry in (
            {'type': 'user', 'message': {'role': 'user', 'content': [{'type': 'text', 'text': 'ship it'}]}},
            {'type': 'assistant', 'isSidechain': False,
             'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': reply}]}},
        )))
        return subprocess.run(
            [sys.executable, str(HOOK)],
            input=json.dumps({'hook_event_name': 'Stop', 'transcript_path': str(transcript)}),
            text=True, capture_output=True, check=False)

    def blocked(self, reply):
        result = self.hook(reply)
        self.assertEqual(result.returncode, 0, result.stderr)
        output = json.loads(result.stdout) if result.stdout.strip() else {}
        return output.get('reason', '')

    def assert_blocks(self, reply):
        reason = self.blocked(reply)
        self.assertIn(MESSAGE, reason, reply)

    def assert_passes(self, reply):
        self.assertEqual(self.blocked(reply), '', reply)

    def test_blocks_a_local_html_file_path(self):
        for reply in (
            'Saved the wireframe to /tmp/wireframe.html.',
            'Open file:///tmp/report.html when you have a minute.',
            'The draft is at file:///home/valentin/projects/foo/draft.html#top.',
            'Saved to /home/valentin/foo/draft.html.',
            'The exploration sits in /var/www/site/notes.htm.',
        ):
            with self.subTest(reply=reply):
                self.assert_blocks(reply)

    def test_blocks_a_localhost_html_preview(self):
        for reply in (
            'Open http://localhost:8080/draft.html',
            'Preview at [Wireframe](http://localhost:4173/wireframe.html).',
            'Draft: [Report](http://127.0.0.1:3000/report.html#summary)',
            'See [Draft](file:///tmp/report.html).',
        ):
            with self.subTest(reply=reply):
                self.assert_blocks(reply)

    def test_names_every_blocked_path_once_in_order(self):
        reason = self.blocked('Two: /tmp/a.html and /tmp/a.html, plus /var/www/b.html.')
        self.assertIn('/tmp/a.html, /var/www/b.html', reason)
        self.assertEqual(reason.count('/tmp/a.html'), 1)

    def test_blocks_published_markdown_not_built_html(self):
        for section in ('reports', 'explorations', 'wireframes'):
            for suffix in ('md', 'markdown', 'MD?download=1#summary'):
                with self.subTest(section=section, suffix=suffix):
                    message = self.blocked(f'[Report](https://yeoux.net/{section}/abc-notes.{suffix})')
                    for required in ('Raw Markdown upload blocked', 'built HTML',
                                     '/report-page', 'skills/report-page/template.html'):
                        self.assertIn(required, message)
            self.assert_passes(f'[Report](https://yeoux.net/{section}/abc-notes.html)')
        for reply in ('`https://yeoux.net/reports/a.md`', '> https://yeoux.net/reports/a.md',
                      '```\nhttps://yeoux.net/reports/a.md\n```'):
            self.assert_passes(reply)

    def test_allows_a_published_page(self):
        for reply in (
            PUBLISHED,
            '[Report](https://crolab.org/audit.html)',
            '[Exploration](https://yeoux.net/explorations/ede2948d-tokens.html)',
        ):
            with self.subTest(reply=reply):
                self.assert_passes(reply)

    def test_allows_inline_code_a_quote_and_a_code_block(self):
        for reply in (
            'The file `/tmp/draft.html` was uploaded to yeoux.net.',
            '> /tmp/old.html',
            'Saved it:\n\n```\nfile:///tmp/wireframe.html\n```\n\nThen published it.',
            'It lives at `http://localhost:8080/draft.html` in the dev script.',
        ):
            with self.subTest(reply=reply):
                self.assert_passes(reply)


class MarkdownUploads(unittest.TestCase):
    def test_upload_guard_on_every_harness(self):
        cases = (
            ('yeoshare notes.md', True),
            ('yeoshare --report /tmp/summary.markdown', True),
            ('yeoshare --wireframe flow.md', True),
            ('env MODE=1 /usr/local/bin/yeoshare --report "notes.MD"', True),
            ('echo ready && yeoshare --exploration notes.md', True),
            ('yeoshare --report /tmp/summary.html', False),
            ('yeoshare --delete https://yeoux.net/reports/abc-old.md', False),
            ('yeoshare --help notes.md', False),
            ('yeoshare --title notes.md --project notes.markdown page.html', False),
        )
        with tempfile.TemporaryDirectory() as raw:
            env = {**os.environ, 'HOME': raw, 'PLAN_PICK_WORKER': '1', 'MULTIBOT_SESSION_ID': ''}
            for harness in ('claude', 'codex', 'agy'):
                for command, blocked in cases:
                    with self.subTest(harness=harness, command=command):
                        if harness == 'agy':
                            payload = {'hookEventName': 'PreToolUse', 'toolName': 'run_command',
                                       'toolCall': {'args': {'command': command}}}
                        elif harness == 'codex':
                            payload = {'hook_event_name': 'PreToolUse', 'tool_name': 'exec_command',
                                       'arguments': {'cmd': command}}
                        else:
                            payload = {'hook_event_name': 'PreToolUse', 'tool_name': 'Bash',
                                       'tool_input': {'command': command}}
                        result = subprocess.run(
                            [sys.executable, str(ROOT / 'hooks/pacer-guard.py'), '--harness', harness],
                            input=json.dumps(payload), text=True, capture_output=True,
                            cwd=raw, env=env, timeout=15)
                        if harness == 'agy':
                            self.assertEqual(result.returncode, 0, result.stderr)
                            verdict = json.loads(result.stdout)
                            self.assertEqual(verdict['decision'], 'deny' if blocked else 'allow')
                            message = verdict.get('reason', '')
                        else:
                            self.assertEqual(result.returncode, 2 if blocked else 0, result.stderr)
                            message = result.stderr
                        if blocked:
                            for required in ('Raw Markdown upload blocked', 'built HTML',
                                             '/report-page', 'skills/report-page/template.html'):
                                self.assertIn(required, message)


def run_command_hook(harness, command, cwd, env):
    """Run pacer-guard the way one harness does; return (blocked, message)."""
    if harness == 'agy':
        payload = {'hookEventName': 'PreToolUse', 'toolName': 'run_command',
                   'toolCall': {'args': {'command': command}}}
    elif harness == 'codex':
        payload = {'hook_event_name': 'PreToolUse', 'tool_name': 'exec_command',
                   'arguments': {'cmd': command}}
    else:
        payload = {'hook_event_name': 'PreToolUse', 'tool_name': 'Bash',
                   'tool_input': {'command': command}}
    result = subprocess.run(
        [sys.executable, str(ROOT / 'hooks/pacer-guard.py'), '--harness', harness],
        input=json.dumps(payload), text=True, capture_output=True,
        cwd=cwd, env=env, timeout=15)
    if harness == 'agy':
        verdict = json.loads(result.stdout)
        return verdict['decision'] == 'deny', verdict.get('reason', '')
    return result.returncode == 2, result.stderr


UNSTYLED_CARD = (
    '<!doctype html><html><head><meta charset="utf-8"><style>'
    'body{font-family:sans-serif}.card{border:1px solid #ddd;padding:16px}table{border-collapse:collapse}'
    '</style></head><body><h1>Usage</h1><div class="card"><table><tr><td>Spend</td>'
    '<td>$12</td></tr></table></div></body></html>'
)


class ReportTemplateUploads(unittest.TestCase):
    """VSTA-447: `yeoshare --report` must carry the Rat Stack /report-page template."""

    def setUp(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        self.folder = folder
        self.env = {**os.environ, 'HOME': str(folder), 'PLAN_PICK_WORKER': '1',
                    'MULTIBOT_SESSION_ID': ''}

    def write(self, name, text):
        path = self.folder / name
        path.write_text(text)
        return path

    def test_unstyled_report_is_blocked_on_every_harness(self):
        plain = self.write('plain.html', UNSTYLED_CARD)
        cases = (f'yeoshare --report {plain}', f'cd {self.folder} && yeoshare --report plain.html')
        for harness in ('claude', 'codex', 'agy'):
            for command in cases:
                with self.subTest(harness=harness, command=command):
                    blocked, message = run_command_hook(harness, command, self.folder, self.env)
                    self.assertTrue(blocked, message)
                    for required in ('Unstyled report upload blocked', 'template.html',
                                     '@layer rat-base'):
                        self.assertIn(required, message)

    def test_styled_report_from_template_is_allowed_on_every_harness(self):
        styled = self.write('styled.html', TEMPLATE.read_text())
        for harness in ('claude', 'codex', 'agy'):
            for command in (f'yeoshare --report {styled}',
                            f'yeoshare --report --title "Usage" {styled}'):
                with self.subTest(harness=harness, command=command):
                    blocked, message = run_command_hook(harness, command, self.folder, self.env)
                    self.assertFalse(blocked, message)

    def test_report_targets_other_than_report_are_allowed_on_every_harness(self):
        plain = self.write('plain.html', UNSTYLED_CARD)
        for harness in ('claude', 'codex', 'agy'):
            for command in (f'yeoshare {plain}', f'yeoshare --exploration {plain}',
                            f'yeoshare --wireframe {plain}'):
                with self.subTest(harness=harness, command=command):
                    blocked, message = run_command_hook(harness, command, self.folder, self.env)
                    self.assertFalse(blocked, message)


class ImageUploads(unittest.TestCase):
    def test_image_uploads_block_and_screencast2_links_pass(self):
        cases = (
            ('yeoshare shot.png', True),
            ('yeoshare --exploration shot.jpg', True),
            ('yeoshare --wireframe shot.webp', True),
            ('yeoshare shot.gif', True),
            ('yeoshare --delete https://yeoux.net/explorations/old.png', False),
            ('yeoshare --title shot.png page.html', False),
            ('yeoshare page.html', False),
        )
        with tempfile.TemporaryDirectory() as raw:
            env = {**os.environ, 'HOME': raw, 'PLAN_PICK_WORKER': '1', 'MULTIBOT_SESSION_ID': ''}
            for harness in ('claude', 'codex', 'agy'):
                for command, blocked in cases:
                    with self.subTest(harness=harness, command=command):
                        actual, message = run_command_hook(harness, command, raw, env)
                        self.assertEqual(actual, blocked, message)
                        if blocked:
                            for required in ('Image upload/link to yeoux.net blocked',
                                             'sc2-upload', 'screencast2.com'):
                                self.assertIn(required, message)

    def test_sc2_upload_is_shipped_executable_and_linked(self):
        script = ROOT / 'scripts/sc2-upload'
        self.assertTrue(script.is_file())
        self.assertTrue(os.access(script, os.X_OK))
        self.assertIn('link_one sc2-upload "$ROOT/scripts/sc2-upload" "$HOME/.local/bin"',
                      (ROOT / 'install').read_text())
        skill = MODE_SKILL.read_text()
        for phrase in ('Visuals & image embeds', '![Caption](https://screencast2.com/<id>.png)',
                       'sc2-upload <file>', 'screencast2.com', 'HTML pages only'):
            self.assertIn(phrase, skill)
        rules = RULES.read_text()
        for phrase in ('scripts/sc2-upload', 'hooks/reply_brevity_guard.py', 'hooks/no-bare-ids.py'):
            self.assertIn(phrase, rules)


class SkillText(unittest.TestCase):
    CONTRACT = (
        'yeoux.net',
        'sf-companion',
        'Rat Stack',
        'HT Product Lead',
        'hypertask.app',
        'auto-styles',
        'template.html',
        'yeoshare --wireframe',
        'crolab.org',
        'standalone HTML',
        'without Rat Stack styling',
    )

    def test_both_skills_state_the_hub_contract(self):
        for skill in (MODE_SKILL, REPORT_SKILL):
            text = skill.read_text()
            for required in self.CONTRACT:
                with self.subTest(skill=skill.name, required=required):
                    self.assertIn(required, text)

    def test_valentin_mode_names_the_hub_and_its_exceptions(self):
        text = MODE_SKILL.read_text()
        self.assertIn('yeoshare --report', text)
        self.assertIn('Hypertask', text)
        self.assertIn('primary publish hub', text)

    def test_report_page_skill_sends_pages_to_the_hub(self):
        text = REPORT_SKILL.read_text()
        self.assertIn('yeoshare --report', text)
        self.assertIn('Publish to `https://yeoux.net`', text)

    def test_template_header_links_the_upgraded_menu(self):
        text = TEMPLATE.read_text()
        for section in ('/explorations', '/reports', '/wireframes', '/factory', '/usage', '/chats'):
            with self.subTest(section=section):
                self.assertIn(f'href="{section}"', text)

    def test_rule_table_names_the_hub_and_this_test(self):
        text = RULES.read_text()
        self.assertIn('yeoux.net', text)
        self.assertIn('tests/test_report_page_hub.py', text)


if __name__ == '__main__':
    unittest.main()
