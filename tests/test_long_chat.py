"""Long-chat uses transcript usage without importing the retired mode detector."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('long_chat', ROOT / 'hooks/long-chat.py')
hook = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hook)


class LongChat(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        transcript = self.home / 'plain.jsonl'
        transcript.write_text(json.dumps({'type': 'assistant', 'message': {
            'usage': {'input_tokens': 160000}, 'model': 'claude-sonnet'}}) + '\n')
        self.payload = {'session_id': 'large-plain-chat', 'transcript_path': str(transcript)}
        self.env = {'HOME': str(self.home), 'LONG_CHAT_WINDOW': '200000'}

    def test_large_transcript_warns_without_a_mode_load_marker(self):
        result = hook.user_prompt(self.payload, self.env)
        self.assertIn('additionalContext', result['hookSpecificOutput'])

    def test_stop_retains_handover_warning(self):
        self.assertEqual(hook.stop_or_precompact(self.payload, self.env, 'Stop'), hook.warn_no_host())

    def test_auto_precompact_retains_handover_warning(self):
        self.assertEqual(hook.stop_or_precompact(dict(self.payload, trigger='auto'), self.env,
                                                'PreCompact'), hook.warn_no_host())

    def test_manual_precompact_and_repeated_stop_pass(self):
        self.assertEqual(hook.stop_or_precompact(dict(self.payload, trigger='manual'), self.env,
                                                'PreCompact'), {})
        self.assertEqual(hook.stop_or_precompact(dict(self.payload, stop_hook_active=True), self.env,
                                                'Stop'), {})


if __name__ == '__main__':
    unittest.main()
