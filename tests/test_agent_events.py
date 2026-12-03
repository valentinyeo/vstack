"""Webhook receiver and registration contracts; run on GitHub-hosted CI."""
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib import error, request

ROOT = Path(__file__).resolve().parents[1]
COMMAND = ROOT / 'scripts/agent-events'
LOADER = importlib.machinery.SourceFileLoader('agent_events', str(COMMAND))
SPEC = importlib.util.spec_from_loader(LOADER.name, LOADER)
EVENTS = importlib.util.module_from_spec(SPEC)
LOADER.exec_module(EVENTS)
SECRET = 'never-print-this-signing-secret'

MULTIBOT = '''import json, os, sys
from pathlib import Path
if sys.argv[1:] == ['sessions', 'list', '--json']:
    print(Path(os.environ['FAKE_SESSIONS']).read_text())
else:
    assert sys.argv[1:3] == ['sessions', 'send']
    with Path(os.environ['FAKE_SENDS']).open('a') as out:
        out.write(json.dumps({'session': sys.argv[3], 'message': sys.argv[4],
                              'inherited': os.environ.get('MULTIBOT_SESSION_ID')}) + '\\n')
    if os.environ.get('FAKE_SEND_FAIL'): sys.exit(1)
'''
HYPERTASK = '''import json, os, sys
from pathlib import Path
assert sys.argv[1:3] == ['--json', 'webhook']
assert os.environ.get('HYPERTASKS_JWT_TOKEN')
with Path(os.environ['FAKE_CALLS']).open('a') as out:
    out.write(json.dumps(sys.argv[3:]) + '\\n')
if os.environ.get('FAKE_HT_FAIL'):
    print(os.environ['FAKE_SECRET'], file=sys.stderr)
    sys.exit(1)
if sys.argv[3] == 'rotate-secret':
    print(json.dumps({'subscription': {'webhookSecret': os.environ['FAKE_SECRET']}}))
elif sys.argv[3] == 'configure' and not os.environ.get('FAKE_NO_SECRET'):
    print(json.dumps({'subscription': {'signingSecret': os.environ['FAKE_SECRET']}}))
else:
    print('{}')
'''


def token(agent, key='agentId'):
    payload = base64.urlsafe_b64encode(json.dumps({key: agent}).encode()).decode().rstrip('=')
    return 'header.' + payload + '.signature'


class AgentEvents(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='test-agent-events-')
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.state = self.home / 'state'
        self.session_file = self.home / 'sessions.json'
        self.sends = self.home / 'sends.jsonl'
        self.calls = self.home / 'calls.jsonl'
        self.rows = [dict(id='live', title='Test Agent', agent='codex', archived=False)]
        self.write_sessions(self.rows)
        binary = self.script('multibotd', MULTIBOT)
        self.script('hypertask', HYPERTASK)
        env = {key: value for key, value in os.environ.items() if key not in (
            'HYPERTASKS_JWT_TOKEN', 'HYPERTASK_AGENT_TOKEN_FILE', 'SHIP_SESSION_NAME',
            'MULTIPROMPT_TAB', 'MULTIBOT_SESSION', 'ZSB_SESSION', 'AGENT_EVENTS_PORT')}
        env.update(HOME=str(self.home), AGENT_EVENTS_STATE_DIR=str(self.state),
                   MULTIBOT_BIN=str(binary), MULTIBOT_SESSION_ID='caller-must-not-leak',
                   PATH=str(self.home) + os.pathsep + os.environ.get('PATH', ''),
                   FAKE_SESSIONS=str(self.session_file), FAKE_SENDS=str(self.sends),
                   FAKE_CALLS=str(self.calls), FAKE_SECRET=SECRET)
        self.environment = patch.dict(os.environ, env, clear=True)
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.registration = dict(agentId='agent-1', session='live', title='Test Agent',
                                 slug='test-agent', secret=SECRET, url='https://hooks.example/events/agent-1',
                                 events=list(EVENTS.DEFAULT_EVENTS), updatedAt=time.time())
        self.registration_path = EVENTS.agent_path(self.state, 'agent-1')
        EVENTS.atomic_write(self.registration_path, self.registration)
        self.httpd = EVENTS.server(self.state)
        self.dispatched = threading.Event()
        original = self.httpd.receiver.dispatch

        def dispatch(*args):
            try:
                original(*args)
            finally:
                self.dispatched.set()

        self.httpd.receiver.dispatch = dispatch
        self.thread = threading.Thread(target=self.httpd.serve_forever,
                                       kwargs={'poll_interval': 0.01}, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)
        self.base = f'http://127.0.0.1:{self.httpd.server_port}'

    def stop_server(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=1)

    def script(self, name, contents):
        path = self.home / name
        path.write_text(f'#!{sys.executable}\n' + contents)
        path.chmod(0o700)
        return path

    def write_sessions(self, rows):
        self.session_file.write_text(json.dumps(rows))

    def token_file(self, title='Test Agent', agent='agent-1'):
        path = self.home / '.config/hypertask-agents/credentials/sessions' / (EVENTS.slug(title) + '-agent-token')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(token(agent))
        return path

    def lines(self, path):
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def cli(self, *args):
        return subprocess.run([sys.executable, str(COMMAND), *map(str, args)],
                              capture_output=True, text=True, timeout=5)

    def http(self, path, data=None, headers=None, method=None):
        req = request.Request(self.base + path, data=data, headers=headers or {}, method=method)
        try:
            response = request.urlopen(req, timeout=2)
        except error.HTTPError as exc:
            response = exc
        with response:
            self.assertEqual(response.headers['Content-Type'], 'application/json')
            return response.status, json.load(response)

    def post(self, delivery='delivery-1', payload=None, path='/events/agent-1',
             age=0, secret=SECRET, headers=None):
        body = dict(event='comment.mention', agentId='agent-1', deliveryId=delivery,
                    projectId=15, ticketNumber=407, taskTitle='Webhook receiver',
                    actor={'displayName': 'A Person', 'agentId': 'someone-else'},
                    commentHtml='<p>Hello <b>Test Agent</b> &amp; friends</p><p>Next<br>line</p>')
        body.update(payload or {})
        raw = json.dumps(body).encode()
        timestamp = str(int(time.time()) - age)
        signing_headers = {'Content-Type': 'application/json', 'X-Hypertask-Timestamp': timestamp,
                           'X-Hypertask-Signature': EVENTS.sign_payload(secret, timestamp, raw)}
        signing_headers.update(headers or {})
        return self.http(path, raw, signing_headers)

    def sent(self):
        self.assertTrue(self.dispatched.wait(2), 'dispatch did not finish')
        return self.lines(self.sends)

    def assert_private(self, result):
        self.assertNotIn(SECRET, result.stdout + result.stderr)
        self.assertNotIn(token('agent-1'), result.stdout + result.stderr)

    def test_health_and_unknown_routes(self):
        status, body = self.http('/health')
        self.assertEqual(status, 200)
        self.assertEqual(body, dict(ok=True, service='agent-events', port=self.httpd.server_port, agents=1))
        self.assertEqual(self.http('/missing')[0], 404)
        self.assertEqual(self.http('/missing', b'{}')[0], 404)
        self.assertEqual(self.http('/health', method='DELETE')[0], 404)

    def test_valid_signature_dispatches_clean_message_and_strips_session_env(self):
        self.assertEqual(self.post(), (200, dict(ok=True, queued=True)))
        sends = self.sent()
        self.assertEqual(len(sends), 1)
        self.assertEqual(sends[0], dict(session='live', inherited=None, message=(
            '[hypertask-webhook] comment.mention on 407 (Webhook receiver) by A Person: '
            'Hello Test Agent & friends Next line (https://app.hypertask.ai/detail/project-15/407)')))
        status = EVENTS.load(self.state / 'status.json')
        self.assertEqual(status['result'], 'sent')
        self.assertEqual(status['agentId'], 'agent-1')
        self.assertNotIn(SECRET, json.dumps(status))

    def test_alias_routes_and_header_event_and_delivery_take_precedence(self):
        for index, path in enumerate(('/events', '/webhook')):
            self.dispatched.clear()
            code, result = self.post(path=path, headers={'X-Hypertask-Delivery': f'header-{index}',
                                                       'X-Hypertask-Event': 'task.assigned'})
            self.assertEqual(code, 200)
            self.assertTrue(result['queued'])
            self.assertIn('task.assigned', self.sent()[-1]['message'])
        self.assertEqual(len(self.lines(self.sends)), 2)

    def test_archived_or_missing_session_falls_back_by_title_or_slug_not_shell(self):
        self.write_sessions([dict(id='live', title='Test Agent', archived=True),
                             dict(id='shell', title='Test Agent', agent='shell'),
                             dict(id='replacement', title='Test Agent', agent='codex')])
        self.post()
        self.assertEqual(self.sent()[0]['session'], 'replacement')
        self.dispatched.clear()
        self.write_sessions([dict(id='slug-match', title='Different title', slug='test-agent', agent='codex')])
        self.post('second')
        self.assertEqual(self.sent()[-1]['session'], 'slug-match')

    def test_no_live_session_records_failure_without_exposing_secret(self):
        self.write_sessions([dict(id='live', title='Test Agent', archived=True)])
        self.assertTrue(self.post()[1]['queued'])
        self.assertEqual(self.sent(), [])
        self.assertEqual(EVENTS.load(self.state / 'status.json')['result'], 'dispatch failed')

    def test_bad_hmac_stale_future_or_malformed_timestamp_and_unknown_agent(self):
        for kwargs in (dict(secret='wrong'), dict(age=301), dict(age=-301),
                       dict(headers={'X-Hypertask-Timestamp': 'not-an-int'}),
                       dict(headers={'X-Hypertask-Signature': 'sha256=not-a-digest'})):
            with self.subTest(kwargs=kwargs):
                self.assertEqual(self.post(**kwargs)[0], 401)
        self.assertEqual(self.post(path='/events/unknown')[0], 404)
        self.assertFalse(self.dispatched.is_set())
        self.assertFalse((self.state / 'deliveries.json').exists())

    def test_raw_body_is_signed_not_reencoded_json(self):
        raw = b'{ "agentId": "agent-1", "event": "webhook.test", "deliveryId": "raw" }\n'
        ts = str(int(time.time()))
        headers = {'X-Hypertask-Timestamp': ts, 'X-Hypertask-Signature': EVENTS.sign_payload(SECRET, ts, raw)}
        self.assertEqual(self.http('/events', raw, headers)[0], 200)
        self.assertEqual(self.http('/events', raw + b' ', headers)[0], 401)

    def test_duplicate_is_persistent_and_concurrent_requests_send_once(self):
        with ThreadPoolExecutor(max_workers=6) as pool:
            responses = list(pool.map(lambda _: self.post(), range(6)))
        self.assertEqual(sum(result.get('queued', False) for _, result in responses), 1)
        self.assertEqual(sum(result.get('duplicate', False) for _, result in responses), 5)
        self.assertEqual(len(self.sent()), 1)
        fresh = EVENTS.Receiver(self.state)
        raw = json.dumps(dict(event='comment.mention', deliveryId='delivery-1')).encode()
        ts = str(int(time.time()))
        self.assertEqual(fresh.deliver('agent-1', json.loads(raw), {
            'X-Hypertask-Timestamp': ts, 'X-Hypertask-Signature': EVENTS.sign_payload(SECRET, ts, raw)}, raw),
            (200, dict(ok=True, duplicate=True)))

    def test_self_actor_and_tests_do_not_wake_and_are_deduplicated(self):
        self.assertEqual(self.post(payload={'actor': {'agentId': 'agent-1'}}),
                         (200, dict(ok=True, ignored='self')))
        self.assertTrue(self.post()[1]['duplicate'])
        for index, payload in enumerate(({'event': 'webhook.test'}, {'test': True})):
            self.assertEqual(self.post('test-' + str(index), payload),
                             (200, dict(ok=True, event='webhook.test')))
            status = EVENTS.load(self.state / 'status.json')
            self.assertGreater(status['lastTestAt'], 0)
            self.assertEqual(status['result'], 'test')
        self.assertFalse(self.dispatched.is_set())
        self.assertEqual(self.lines(self.sends), [])

    def test_dedup_prunes_old_entries_and_caps_at_5000(self):
        now = time.time()
        seen = {f'recent-{index}': now for index in range(5001)}
        seen['old'] = now - 8 * 86400
        EVENTS.atomic_write(self.state / 'deliveries.json', seen)
        self.post('new', {'test': True})
        stored = EVENTS.load(self.state / 'deliveries.json')
        self.assertEqual(len(stored), 5000)
        self.assertNotIn('old', stored)
        self.assertIn('new', stored)
        self.assertEqual((self.state / 'deliveries.json').stat().st_mode & 0o777, 0o600)

    def test_response_does_not_wait_for_dispatch(self):
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()

        def blocked(*_args):
            entered.set()
            release.wait(2)
            finished.set()

        self.httpd.receiver.dispatch = blocked
        try:
            self.assertEqual(self.post(), (200, dict(ok=True, queued=True)))
            self.assertTrue(entered.wait(1))
            self.assertFalse(finished.is_set())
        finally:
            release.set()
            self.assertTrue(finished.wait(1))

    def test_bad_body_and_unsafe_agent_path_are_rejected(self):
        for raw in (b'not-json', b'[]', b'{"actor":"not-an-object"}', b'{"agentId":"../escape"}'):
            self.assertEqual(self.http('/events', raw)[0], 400)
        # Send the oversized Content-Length header without streaming 1 MiB into a closing socket.
        import http.client
        conn = http.client.HTTPConnection('127.0.0.1', self.httpd.server_port, timeout=2)
        try:
            conn.putrequest('POST', '/events/agent-1')
            conn.putheader('Content-Length', str(1024 * 1024 + 1))
            conn.endheaders()
            self.assertEqual(conn.getresponse().status, 413)
        finally:
            conn.close()
        self.assertEqual(self.post(payload={'deliveryId': None})[0], 400)
        self.assertFalse(self.dispatched.is_set())

    def test_signing_matches_contract_and_timestamp_boundary(self):
        raw, ts = b'{"test":true}', '1000'
        expected = 'sha256=' + hmac.new(SECRET.encode(), b'1000.' + raw, hashlib.sha256).hexdigest()
        self.assertEqual(EVENTS.sign_payload(SECRET, ts, raw), expected)
        for now in (700, 1000, 1300):
            self.assertEqual(EVENTS.verify_request(SECRET, ts, expected, raw, now=now), (True, ''))
        for now in (699, 1301):
            self.assertFalse(EVENTS.verify_request(SECRET, ts, expected, raw, now=now)[0])
        self.assertFalse(EVENTS.verify_request(SECRET, '1.0', expected, raw, now=1000)[0])

    def test_excerpts_sources_entities_whitespace_limit_and_chat_format(self):
        self.assertEqual(EVENTS.plain('<p>One &amp; two</p><p>three<br>four</p>'), 'One & two three four')
        self.assertEqual(len(EVENTS.plain('<b>' + 'x' * 600 + '</b>')), 500)
        for source in ('commentHtml', 'prompt', 'commentExcerpt', 'message'):
            self.assertIn(': Clean text', EVENTS.message({source: '<p>Clean  text</p>'}, 'comment.created'))
        result = EVENTS.message({'chat': {'text': '<p>Hello <b>chat</b></p>', 'userName': 'Person'}}, 'chat.message')
        self.assertEqual(result, '[hypertask-webhook] chat.message by Person: Hello chat')
        self.assertIn('/project-15/task-id)', EVENTS.message({'projectId': 15, 'taskId': 'task-id'}, 'task.assigned'))

    def test_register_saves_private_file_and_configures_requested_events_and_test(self):
        path = self.token_file()
        result = self.cli('register', '--token-file', path, '--session', 'live', '--test',
                          '--url', 'https://hooks.example/', '--event', 'task.assigned', '--event', 'comment.mention')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_private(result)
        saved = EVENTS.load(self.registration_path)
        self.assertEqual(saved['secret'], SECRET)
        self.assertEqual(saved['session'], 'live')
        self.assertEqual(saved['slug'], 'test-agent')
        self.assertEqual(saved['title'], 'Test Agent')
        self.assertEqual(saved['url'], 'https://hooks.example/events/agent-1')
        self.assertEqual(saved['events'], ['task.assigned', 'comment.mention'])
        self.assertGreater(saved['updatedAt'], 0)
        self.assertEqual(self.registration_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.lines(self.calls), [
            ['configure', '--url', 'https://hooks.example/events/agent-1', '--enabled',
             '--event', 'task.assigned', '--event', 'comment.mention'], ['test']])
        self.assertEqual(list(self.registration_path.parent.glob('.*')), [])

    def test_register_rotates_only_when_no_secret_is_saved_or_returned(self):
        path = self.token_file()
        os.environ['FAKE_NO_SECRET'] = '1'
        self.registration_path.unlink()
        result = self.cli('register', '--token-file', path)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_private(result)
        self.assertEqual([row[0] for row in self.lines(self.calls)], ['configure', 'rotate-secret'])
        self.assertEqual(EVENTS.load(self.registration_path)['secret'], SECRET)
        self.calls.unlink()
        result = self.cli('register', '--token-file', path)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([row[0] for row in self.lines(self.calls)], ['configure'])
        self.assert_private(result)

    def test_register_uses_environment_token_or_session_login(self):
        self.token_file()
        os.environ['HYPERTASKS_JWT_TOKEN'] = token('agent-1')
        result = self.cli('register', '--title', 'Test Agent')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_private(result)
        os.environ.pop('HYPERTASKS_JWT_TOKEN')
        os.environ['SHIP_SESSION_NAME'] = 'Test Agent'
        result = self.cli('register')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_private(result)
        for key in ('agentId', 'sub', 'agent_id'):
            self.assertEqual(EVENTS.token_agent_id(token('agent-1', key)), 'agent-1')
        self.assertEqual(EVENTS.token_agent_id('invalid'), '')

    def test_register_all_skips_archived_shell_and_missing_tokens_matches_title_and_slug(self):
        self.token_file()
        self.token_file('Another Agent', 'agent-2')
        self.token_file('Archived Agent', 'agent-3')
        self.token_file('Shell Agent', 'agent-4')
        self.write_sessions(self.rows + [
            dict(id='two', title='Renamed', slug='another-agent', agent='claude'),
            dict(id='three', title='Archived Agent', archived=True),
            dict(id='four', title='Shell Agent', agent='shell'),
            dict(id='five', title='No token', agent='codex')])
        result = self.cli('register', '--all')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_private(result)
        self.assertIn('Test Agent\tagent-1\tok', result.stdout)
        self.assertIn('Renamed\tagent-2\tok', result.stdout)
        self.assertEqual(EVENTS.load(EVENTS.agent_path(self.state, 'agent-2'))['session'], 'two')
        self.assertEqual(len(list((self.state / 'agents').glob('*.json'))), 2)
        self.assertEqual(len(self.lines(self.calls)), 2)

    def test_register_failures_do_not_print_remote_secret(self):
        path = self.token_file()
        os.environ['FAKE_HT_FAIL'] = '1'
        for flags in (['--token-file', path], ['--all']):
            result = self.cli('register', *flags)
            self.assertEqual(result.returncode, 1)
            self.assert_private(result)
        self.assertEqual(EVENTS.load(self.registration_path)['secret'], SECRET)

    def test_unregister_calls_remote_delete_when_token_exists_and_removes_local_file(self):
        path = self.token_file()
        result = self.cli('unregister', '--agent', 'agent-1')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.registration_path.exists())
        self.assertEqual(self.lines(self.calls), [['delete']])
        result = self.cli('unregister', '--token-file', path)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_private(result)

    def test_health_local_only_up_and_down_and_status_never_print_secrets(self):
        result = self.cli('health', '--local-only', '--port', self.httpd.server_port)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {'local daemon': True})
        os.environ['AGENT_EVENTS_PORT'] = str(self.httpd.server_port)
        result = self.cli('status')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_private(result)
        status = json.loads(result.stdout)
        self.assertTrue(status['localHealth'])
        self.assertTrue(status['agents'][0]['hasSecret'])
        self.assertNotIn('secret', status['agents'][0])
        self.stop_server()
        result = self.cli('health', '--local-only', '--port', self.httpd.server_port)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout), {'local daemon': False})

    def test_health_names_which_hop_failed(self):
        with patch.object(EVENTS, 'endpoint_health', side_effect=[True, False]), patch('builtins.print') as output:
            self.assertEqual(EVENTS.health(8795, 'https://hooks.example'), 1)
            self.assertEqual(json.loads(output.call_args.args[0]), {'local daemon': True, 'public tunnel': False})

    def test_self_test_is_standalone_and_fast(self):
        result = self.cli('--self-test')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('agent-events self-test: ok', result.stdout)
        self.assert_private(result)


if __name__ == '__main__':
    unittest.main()
