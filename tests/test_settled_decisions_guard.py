"""A reply cannot re-ask Valentin a policy decision the repo already settled and shipped.

Valentin, 2026-12-03 (HT Product Lead /correct): agents kept re-asking decisions he had already
shipped, the AI auto-release option (HTPR-9914 / PR #4106) and the flag-deletion exemption from the
400-line cap (HTPR-9952 / PR #4153). Each repo records its settled decisions in
`.claude/reference/settled-decisions.json`, and hooks/settled_decisions_guard.py, reached through
hooks/no-bare-ids.py, blocks an outbound reply that matches a decision's `reaskPatterns` and quotes
the decision with its live evidence.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'hooks'))
from settled_decisions_guard import (HYPERTASK_FALLBACK_DECISIONS,  # noqa: E402
                                     SETTLED_DECISION_MESSAGE, find_registry, is_hypertask_repo,
                                     load_decisions, settled_decision_reasks)

HOOK = ROOT / 'hooks/no-bare-ids.py'
SKILL = ROOT / 'skills/valentin-mode/SKILL.md'
REGISTRY = Path('.claude/reference/settled-decisions.json')
REASK = 'Should we go with Option 1 vs Option 2 for auto-release?'
AUTO_RELEASE = {
    'id': 'ai-auto-release-option',
    'decidedDate': '2026-12-02',
    'decision': 'Option 1 (auto-release on green CI) is settled.',
    'liveEvidence': 'HTPR-9914 / PR #4106 merged and live.',
    'reaskPatterns': [r'option\s*1\s*(?:vs\.?|or)\s*option\s*2.*auto[- ]?release'],
}


class SettledDecisionsGuard(unittest.TestCase):
    def setUp(self):
        self.raw = tempfile.TemporaryDirectory()
        self.addCleanup(self.raw.cleanup)
        self.base = Path(self.raw.name)

    def repo(self, name='repo', decisions=None, git_config=None):
        root = self.base / name
        (root / '.git').mkdir(parents=True)
        (root / '.claude/reference').mkdir(parents=True)
        if decisions is not None:
            (root / REGISTRY).write_text(json.dumps({'version': 1, 'decisions': decisions}))
        if git_config is not None:
            (root / '.git/config').write_text(git_config)
        return root

    def nested(self, root, name='src/deep'):
        path = root / name
        path.mkdir(parents=True)
        return path

    def clean_env(self, extra=None):
        clean = {key: value for key, value in os.environ.items()
                 if key != 'SETTLED_DECISIONS_PATH'}
        return {**clean, **(extra or {})}

    def run_hook(self, text, cwd, env=None):
        payload = json.dumps({'cwd': str(cwd), 'last_assistant_message': text})
        return subprocess.run([sys.executable, str(HOOK)], input=payload, text=True,
                              capture_output=True, cwd=str(self.base),
                              env=self.clean_env(env), timeout=120, check=False)

    def block_reason(self, text, cwd, env=None):
        result = self.run_hook(text, cwd, env)
        out = result.stdout.strip()
        if not out:
            return ''
        return json.loads(out).get('reason', '')

    def test_matching_reask_is_blocked_from_repo_root_and_nested_dir(self):
        root = self.repo(decisions=[AUTO_RELEASE])
        for cwd in (root, self.nested(root)):
            reason = self.block_reason(REASK, cwd)
            self.assertIn('BLOCKED by no-bare-ids', reason)
            self.assertIn('ai-auto-release-option', reason)
            self.assertIn('Option 1 (auto-release on green CI) is settled.', reason)
            self.assertIn('HTPR-9914 / PR #4106 merged and live.', reason)

    def test_settled_statements_and_non_replies_pass(self):
        root = self.repo(decisions=[AUTO_RELEASE])
        allowed = (
            'Option 1 vs Option 2 auto-release is already settled, so I shipped it.',
            'Already shipped: option 1 or option 2 auto-release.',
            'The rule is never re-ask a settled decision. Do not re-ask it.',
            'Shipped the login fix and closed the ticket.',
        )
        for text in allowed:
            self.assertEqual(self.block_reason(text, root), '', text)

    def test_inline_code_quotes_and_fenced_blocks_pass(self):
        root = self.repo(decisions=[AUTO_RELEASE])
        texts = (
            'The old ask read `Should we go with Option 1 vs Option 2 for auto-release?`.',
            '> Should we go with Option 1 vs Option 2 for auto-release?\n\nI shipped it.',
            'Log:\n\n```\nShould we go with Option 1 vs Option 2 for auto-release?\n```\n',
        )
        for text in texts:
            self.assertEqual(self.block_reason(text, root), '', text)

    def test_missing_malformed_and_invalid_regex_fail_open(self):
        self.assertEqual(load_decisions(str(self.repo(name='no-registry'))), [])
        for name, body in (('bad-json', '{not json'),
                           ('not-a-dict', '[]'),
                           ('no-list', json.dumps({'version': 1, 'decisions': 'nope'}))):
            root = self.repo(name=name, decisions=[])
            (root / REGISTRY).write_text(body)
            self.assertEqual(settled_decision_reasks(REASK, cwd=str(root)), [], body)
        root = self.repo(name='bad-regex', decisions=[
            {'id': 'broken', 'reaskPatterns': ['(unclosed']}])
        self.assertEqual(settled_decision_reasks(REASK, cwd=str(root)), [])
        self.assertEqual(self.block_reason(REASK, root), '')

    def test_test_override_path_is_read(self):
        root = self.repo(name='no-registry-here')
        override = self.base / 'override.json'
        override.write_text(json.dumps({'version': 1, 'decisions': [AUTO_RELEASE]}))
        matched = settled_decision_reasks(REASK, cwd=str(root),
                                          env={'SETTLED_DECISIONS_PATH': str(override)})
        self.assertEqual(len(matched), 1)
        self.assertIn('ai-auto-release-option', matched[0])

    def test_registry_search_stops_at_the_repo_root(self):
        parent = self.repo(name='outer', decisions=[AUTO_RELEASE])
        inner = self.nested(parent, 'inner')
        (inner / '.git').mkdir(parents=True)
        self.assertIsNone(find_registry(str(inner)))
        self.assertEqual(settled_decision_reasks(REASK, cwd=str(inner)), [])

    def test_hypertask_fallback_blocks_both_shipped_decisions(self):
        root = self.repo(name='hypertask', decisions=None)
        self.assertTrue(is_hypertask_repo(str(root)))
        self.assertEqual(load_decisions(str(root)), HYPERTASK_FALLBACK_DECISIONS)
        for text, decision in (
                ('Should we go with Option 1 vs Option 2 for AI auto-release?',
                 'ai-auto-release-option'),
                ('Should we go with auto-release, Option 1 or Option 2?',
                 'ai-auto-release-option'),
                ('Should flag deletions be exempt from the 400-line cap?',
                 'flag-deletion-400-line-cap')):
            reason = self.block_reason(text, root)
            self.assertIn(decision, reason, text)
        self.assertIn('HTPR-9952 / PR #4153',
                      self.block_reason('Should flag deletions be exempt from the 400-line cap?',
                                        root))

    def test_hypertask_fallback_follows_the_origin_url(self):
        root = self.repo(name='checkout', decisions=None, git_config=(
            '[remote "origin"]\n\turl = git@github.com:hypertask-ai/hypertask.git\n'))
        self.assertTrue(is_hypertask_repo(str(root)))
        self.assertTrue(self.block_reason(
            'Should flag deletions be exempt from the 400-line cap?', root))

    def test_unrelated_repo_without_a_registry_stays_quiet(self):
        root = self.repo(name='vstack-like', decisions=None)
        self.assertFalse(is_hypertask_repo(str(root)))
        self.assertEqual(load_decisions(str(root)), [])
        self.assertEqual(self.block_reason(REASK, root), '')
        self.assertEqual(self.block_reason(
            'Should flag deletions be exempt from the 400-line cap?', root), '')

    def test_message_names_the_registry_and_the_settled_decision(self):
        details = 'ai-auto-release-option (2026-12-02): Option 1 is settled.'
        message = SETTLED_DECISION_MESSAGE.format(details=details)
        self.assertIn('.claude/reference/settled-decisions.json', message)
        self.assertIn(details, message)
        self.assertIn('without re-asking Valentin', message)

    def test_skill_and_rules_document_the_guard(self):
        self.assertIn('settled-decisions.json', SKILL.read_text())
        self.assertIn('hooks/settled_decisions_guard.py', (ROOT / 'CLAUDE.md').read_text())


class SettledDecisionsInProcess(unittest.TestCase):
    def setUp(self):
        self.raw = tempfile.TemporaryDirectory()
        self.addCleanup(self.raw.cleanup)
        self.root = Path(self.raw.name)
        (self.root / '.git').mkdir()
        (self.root / '.claude/reference').mkdir(parents=True)
        (self.root / REGISTRY).write_text(json.dumps({'version': 1, 'decisions': [AUTO_RELEASE]}))

    def test_visible_text_exemptions_apply_before_matching(self):
        with patch.dict(os.environ, {'SETTLED_DECISIONS_PATH': ''}):
            matched = settled_decision_reasks(
                'The decision shipped: ' + REASK + '\n\nIt is live.', cwd=str(self.root))
        self.assertEqual(len(matched), 1)
        self.assertIn('matched', matched[0])

    def test_matching_is_case_insensitive(self):
        with patch.dict(os.environ, {'SETTLED_DECISIONS_PATH': ''}):
            matched = settled_decision_reasks(
                'should we go with OPTION 1 vs option 2 for Auto-Release?', cwd=str(self.root))
        self.assertEqual(len(matched), 1)


if __name__ == '__main__':
    unittest.main()
