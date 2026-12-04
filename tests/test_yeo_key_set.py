"""Only stub 1Password is used; no real token file or vault is accessed."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/yeo-key-set'
VALUE = 'stub-sensitive-1234; $(false)\n'


class YeoKeySet(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.state = root / 'state.json'
        stub = root / 'op'
        stub.write_text('''#!/usr/bin/env python3
import json, os, pathlib, sys
args = sys.argv[1:]
assert os.environ['OP_SERVICE_ACCOUNT_TOKEN'] == 'stub-service-token'
state = pathlib.Path(os.environ['STUB_STATE'])
if args[:2] == ['item', 'get']:
    assert args[3:] == ['--vault', 'Yeo UX Agents', '--format', 'json']
    sys.exit(0 if state.exists() else 1)
assert args[:2] in (['item', 'create'], ['item', 'edit'])
history = json.loads(state.read_text()) if state.exists() else []
state.write_text(json.dumps(history + [args]))
print(args[-1])
print(args[-1], file=sys.stderr)
sys.exit(int(os.environ.get('STUB_FAIL', '0')))
''')
        stub.chmod(0o700)
        token = root / 'token.env'
        token.write_text("OP_SERVICE_ACCOUNT_TOKEN='stub-service-token'\n")
        self.env = dict(PATH=os.defpath, HOME=str(root), YEO_KEY_OP_BIN=str(stub),
                        YEO_KEY_TOKEN_FILE=str(token), STUB_STATE=str(self.state), STUB_VALUE=VALUE)

    def run_script(self, *args, value='', code=0):
        result = subprocess.run([sys.executable, str(SCRIPT), *args], input=value,
                                capture_output=True, text=True, env=self.env, timeout=5)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertNotIn(VALUE, result.stdout + result.stderr)
        self.assertNotIn('stub-service-token', result.stdout + result.stderr)
        return result

    def test_self_test(self):
        self.assertEqual(self.run_script('--self-test').stdout, 'yeo-key-set self-test ok\n')

    def test_create_then_rotate_from_env(self):
        first = self.run_script('Stub', value=VALUE)
        second = self.run_script('Stub', '--from-env', 'STUB_VALUE')
        expected = 'yeo-key-set: saved Stub/credential in vault Yeo UX Agents (value redacted)\n'
        self.assertEqual(first.stdout, expected)
        self.assertEqual(second.stdout, expected)
        self.assertEqual(first.stderr + second.stderr, '')
        history = json.loads(self.state.read_text())
        self.assertEqual([args[1] for args in history], ['create', 'edit'])
        self.assertEqual(history[0][2:-1], ['--vault', 'Yeo UX Agents', '--category',
                                          'API Credential', '--title', 'Stub'])
        self.assertEqual(history[1][2:-1], ['Stub', '--vault', 'Yeo UX Agents'])
        self.assertTrue(all(args[-1] == f'credential[concealed]={VALUE}' for args in history))

    def test_custom_field_and_category(self):
        self.run_script('Stub', 'password', '--category', 'Login', value=VALUE)
        args = json.loads(self.state.read_text())[0]
        self.assertEqual(args[args.index('--category') + 1], 'Login')
        self.assertEqual(args[-1], f'password[concealed]={VALUE}')

    def test_refuses_positional_secret_without_echoing_it(self):
        result = self.run_script('Stub', 'credential', VALUE, code=2)
        self.assertIn('stdin', result.stderr)
        self.assertIn('--from-env', result.stderr)
        self.assertFalse(self.state.exists())

    def test_refuses_empty_short_and_placeholder_values(self):
        for value in ('', '  ', 'short', ' a b c d e f g ', 'your_api_key', 'placeholder',
                      'example', 'changeme', 'op://vault/item/field', '$VAR'):
            with self.subTest(value=value):
                self.run_script('Stub', value=value, code=2)
        self.run_script('Stub', '--from-env', 'MISSING', code=2)
        self.assertFalse(self.state.exists())

    def test_allow_short_does_not_allow_placeholders(self):
        self.run_script('Stub', '--allow-short', value='tiny')
        self.run_script('Stub', '--allow-short', value='example', code=2)
        self.assertEqual(len(json.loads(self.state.read_text())), 1)

    def test_op_failure_is_redacted(self):
        self.env['STUB_FAIL'] = '1'
        result = self.run_script('Stub', value=VALUE, code=1)
        self.assertIn('diagnostics redacted', result.stderr)
        self.assertEqual(result.stdout, '')


if __name__ == '__main__':
    unittest.main()
