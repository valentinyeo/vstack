from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]


class PstackSources(unittest.TestCase):
    def test_fast_lane_keeps_regression_without_slow_verifier(self):
        text = (ROOT / '.github/workflows/pstack-sources.yml').read_text()
        self.assertRegex(text, r'(?m)^  regression:$')
        self.assertIn('python3 -m unittest discover -s tests -p test_pstack_sources.py -v', text)
        self.assertNotRegex(text, r'(?m)^  verifier:')
        self.assertNotIn('scripts/run-verifier', text)

    def test_skills_do_not_route_to_removed_playbook(self):
        for path in sorted((ROOT / 'skills').rglob('SKILL.md')):
            with self.subTest(skill=str(path.relative_to(ROOT))):
                self.assertIsNone(re.search(r'\borchestrate\b', path.read_text(), re.I),
                                  f'{path}: use autonomous-run and figure-it-out')


if __name__ == '__main__':
    unittest.main()
