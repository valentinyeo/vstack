"""The fast shipping lanes are a pstack project playbook, not new prose in a skill.

VSTA-381 anchors one change on pstack shipping.md step 1 so a fast-lane repo
skips pull requests, and install links every playbook into ~/.agents/playbooks
where pstack reads it. VSTA-390 adds the middle `fast-pr` lane to the same
authoritative anchor. tests/install.sh runs install in a throwaway HOME and
asserts the link; this file checks the playbook itself and the install wiring.
The full suite runs on GitHub-hosted CI.
"""
import os
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
PLAYBOOK = ROOT / 'playbooks/fast-shipping.md'
# check-playbooks.mjs CHANGE shape: a list item with a verb and straight-quoted step text.
CHANGE = re.compile(r'^ {0,3}(?:[-*]|\d+\.)\s+\*\*(?:After|Before|Replace|In)\*\*\s+"([^"]+)"')
STEP_ONE = 'Resolve the forge, then verify each PR independently before it lands.'


def frontmatter(text):
    header = re.match(r'^---[ \t]*\n([\s\S]*?)\n---[ \t]*(?:\n|$)', text)
    return header.group(1) if header else ''


def bundled_shipping():
    """pstack's shipping.md, or None when pstack is not installed here."""
    candidates = []
    if os.environ.get('PSTACK_PLAYBOOKS'):
        candidates.append(Path(os.environ['PSTACK_PLAYBOOKS']) / 'shipping.md')
    home = Path.home()
    candidates += sorted(home.glob('*/*/git/*/*/plugins/pstack/skills/poteto-mode/playbooks/shipping.md'))
    candidates += sorted(home.glob('.*/plugins/*/skills/poteto-mode/playbooks/shipping.md'))
    candidates += sorted(home.glob('.claude/plugins/**/poteto-mode/playbooks/shipping.md'))
    return next((path for path in candidates if path.is_file()), None)


class FastShippingPlaybook(unittest.TestCase):
    def test_playbook_exists_with_pstack_frontmatter(self):
        self.assertTrue(PLAYBOOK.is_file(), 'playbooks/fast-shipping.md is the fast lane')
        front = frontmatter(PLAYBOOK.read_text())
        self.assertRegex(front, r'(?m)^extends: shipping$')
        self.assertRegex(front, r'(?m)^when: \S')
        # VSTA-390: one playbook covers three lanes; `fast-pr` must be named.
        when = re.search(r'(?m)^when: (.+)$', front)[1]
        for lane in ('fast', 'fast-pr', 'protected'):
            with self.subTest(lane=lane):
                self.assertIn(lane, when)

    def test_the_one_step_covers_both_pull_request_lanes(self):
        body = PLAYBOOK.read_text()
        changes = [line for line in body.splitlines() if CHANGE.match(line)]
        self.assertEqual(len(changes), 1, 'keep one anchored step, not a second playbook')
        step = changes[0]
        for marker in (
                'push small verified commits straight to `main`',
                'under 20 minutes',
                'branch-protected',
                '`--no-fail-fast`',
                'gh pr merge --squash --auto',
                '`MERGED`',
                'live proof on the Hypertask ticket before Done',
                'skip the mandatory independent second-AI pre-merge verifier',
                'continue with step 1',
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, step)

    def test_change_anchors_on_shipping_step_one(self):
        anchors = [match.group(1) for line in PLAYBOOK.read_text().splitlines()
                   if (match := CHANGE.match(line))]
        self.assertEqual(anchors, [STEP_ONE], 'one Before change, quoting step 1 word for word')
        shipping = bundled_shipping()
        if shipping is None:
            self.skipTest('pstack playbooks are not installed here')
        step = re.search(r'(?m)^1\. .*?(?=^2\. )', shipping.read_text(), re.S)
        self.assertIsNotNone(step, f'{shipping} has no numbered step 1')
        self.assertIn(' '.join(STEP_ONE.split()), ' '.join(step.group(0).split()))

    def test_install_links_playbooks_into_home(self):
        install = (ROOT / 'install').read_text()
        self.assertIn('for playbook in "$ROOT"/playbooks/*.md', install)
        self.assertIn('link_one "$(basename "$playbook")" "$playbook" "$HOME/.agents/playbooks"', install)


if __name__ == '__main__':
    unittest.main()
