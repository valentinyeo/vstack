"""VPS bug fixes extend pstack's reproduction and verification steps."""
import os
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
PLAYBOOK = ROOT / 'playbooks/vps-bug-fix.md'
CHANGE = re.compile(r'^ {0,3}(?:[-*]|\d+\.)\s+\*\*After\*\*\s+"([^"]+)"')
ANCHORS = {
    1: 'Reproduce it yourself on the matching surface via the driver skill (Non-negotiables), '
       'even when a debug or instrumentation protocol says to ask the user to reproduce.',
    4: 'Verify on the same surface. The original repro now passes.',
}


def bundled_bug_fix():
    """pstack's bug-fix.md, or None when pstack is not installed here."""
    candidates = []
    if os.environ.get('PSTACK_PLAYBOOKS'):
        candidates.append(Path(os.environ['PSTACK_PLAYBOOKS']) / 'bug-fix.md')
    home = Path.home()
    candidates += sorted(home.glob('*/*/git/*/*/plugins/pstack/skills/poteto-mode/playbooks/bug-fix.md'))
    candidates += sorted(home.glob('.*/plugins/*/skills/poteto-mode/playbooks/bug-fix.md'))
    candidates += sorted(home.glob('.gemini/config/plugins/*/skills/poteto-mode/playbooks/bug-fix.md'))
    candidates += sorted(home.glob('.claude/plugins/**/poteto-mode/playbooks/bug-fix.md'))
    return next((path for path in candidates if path.is_file()), None)


class VpsBugFixPlaybook(unittest.TestCase):
    def test_playbook_has_pstack_frontmatter(self):
        self.assertTrue(PLAYBOOK.is_file())
        header = re.match(r'^---[ \t]*\n([\s\S]*?)\n---[ \t]*(?:\n|$)', PLAYBOOK.read_text())
        self.assertIsNotNone(header)
        self.assertRegex(header.group(1), r'(?m)^extends: bug-fix$')
        self.assertRegex(header.group(1), r'(?m)^when: \S')

    def test_changes_anchor_on_reproduction_and_verification_verbatim(self):
        anchors = [match.group(1) for line in PLAYBOOK.read_text().splitlines()
                   if (match := CHANGE.match(line))]
        self.assertEqual(anchors, list(ANCHORS.values()))
        bundled = bundled_bug_fix()
        if bundled is None:
            self.skipTest('pstack playbooks are not installed here')
        for number, anchor in ANCHORS.items():
            with self.subTest(step=number):
                step = re.search(rf'(?m)^{number}\. (.*?)(?=^\d+\. |\Z)',
                                 bundled.read_text(), re.S)
                self.assertIsNotNone(step, f'{bundled} has no numbered step {number}')
                self.assertTrue(step.group(1).startswith(anchor))

    def test_extensions_require_live_repro_and_reading_failed_verifier_artifacts(self):
        body = PLAYBOOK.read_text()
        for marker in ('live production surface or preview URL', "repo's verification skill",
                       'download and read', 'plan, logs, and evidence artifacts',
                       'before changing code or pushing a retry', 'never push blind retries'):
            with self.subTest(marker=marker):
                self.assertIn(marker, body)

    def test_install_links_playbooks_into_home(self):
        install = (ROOT / 'install').read_text()
        self.assertIn('for playbook in "$ROOT"/playbooks/*.md', install)
        self.assertIn('link_one "$(basename "$playbook")" "$playbook" "$HOME/.agents/playbooks"', install)


if __name__ == '__main__':
    unittest.main()
