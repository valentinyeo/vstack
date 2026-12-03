"""GitHub rate-limit mistakes are refused before a shell command can execute."""
import importlib.util
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / 'hooks/pacer-guard.py'
SPEC = importlib.util.spec_from_file_location('gh_api_guard', ROOT / 'hooks/gh_api_guard.py')
GUARD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(GUARD)

# Commands reported from calls.tsv and ps.txt on the shared host (VSTA-403).
MISTAKES = (
    'gh pr view 93 --repo valentinyeo/multibot --json state,mergeStateStatus,statusCheckRollup',
    'gh pr list --state open', 'gh pr checks 123', 'gh api graphql', 'gh api /graphql',
    'curl https://api.github.com/repos/o/r/pulls', '/usr/bin/gh.real api repos/o/r/pulls',
    '/opt/gh-release/gh run list', 'GH_WRAPPER_NO_CACHE=1 gh api repos/o/r/pulls',
    'env GH_WRAPPER_TTL=0 gh api repos/o/r/pulls', 'gh --no-cache api repos/o/r/pulls',
    'export GH_WRAPPER_NO_CACHE=1; gh api repos/o/r/pulls',
    'while true; do gh run list; sleep 10; done',
    'for n in 1 2; do gh api repos/o/r/pulls/$n; done', "bash -lc 'gh pr view 4086'",
)
SAFE = (
    'gh api repos/valentinyeo/vstack/pulls?state=open',
    'gh api repos/valentinyeo/vstack/pulls/469',
    'gh api repos/valentinyeo/vstack/commits/abc1234/check-runs',
    'gh api -X PUT repos/o/r/pulls/12/merge -f merge_method=squash',
    'gh pr merge 12 --squash --auto', 'gh pr create --fill', 'gh pr edit 12',
    'gh pr comment 12', 'gh pr ready 12', 'gh pr close 12', 'gh pr diff 12', 'gh pr checkout 12',
    'gh run list -R valentinyeo/vstack --limit 5', 'gh run view 12345',
    'gh release list', 'gh release view v1.0', 'gh budget', 'gh auth status',
    '~/.local/share/vstack/tools/gh-wrapper/wait-checks valentinyeo/vstack 12',
    'gh pr view --help', 'echo gh pr list', 'printf "gh pr view"',
    'grep -rn "gh pr view" scripts', 'rg "gh pr list" scripts',
    'git commit -m "block gh pr view"', "cat <<'EOF'\ngh pr list\nEOF",
)
# VSTA-405: `gh api` with fields and no -X/--method, which /usr/bin/gh reads as a cached GET.
IMPLICIT_POST = (
    'gh api repos/hypertask-ai/hypertask/pulls -f title="Fix" -f head="feat/x" -f base="production"',
    'gh api repos/o/r/issues --raw-field title=Bug',
    'gh api repos/o/r/pulls --field=draft=true',
    'gh api repos/o/r/pulls -F draft=true',
    'gh api repos/o/r/pulls -ftitle=Fix',
    'gh api -H "Accept: application/vnd.github+json" repos/o/r/pulls -f title=Fix',
    'gh api repos/o/r/pulls -f title=Fix --jq .title',
)
# VSTA-406: binary zip/log/archive downloads crash /usr/bin/gh decoding the stream as UTF-8.
BINARY_DOWNLOAD = (
    'gh api repos/valentinyeo/postbox/actions/artifacts/12345/zip',
    'gh api /repos/valentinyeo/postbox/actions/artifacts/12345/zip > out.zip',
    'gh api repos/valentinyeo/postbox/actions/runs/999/logs',
    'gh api repos/valentinyeo/postbox/actions/runs/999/attempts/2/logs',
    'gh api repos/valentinyeo/postbox/zipball/main',
    'gh api repos/valentinyeo/postbox/tarball/v1.0',
)
BINARY_DOWNLOAD_WORKING = (
    'gh run download 999 -R valentinyeo/postbox -n verify-evidence -D /tmp/out',
    'gh run view 999 -R valentinyeo/postbox --log-failed',
    'gh release download v1.0 -R valentinyeo/postbox',
    'gh api repos/valentinyeo/postbox/actions/artifacts',
    'gh api repos/valentinyeo/postbox/actions/runs/999/artifacts',
    'gh api repos/valentinyeo/postbox/actions/artifacts/12345',
)
EXPLICIT_METHOD = (
    'gh api -X POST repos/hypertask-ai/hypertask/pulls -f title="Fix" -f head="feat/x" -f base="production"',
    'gh api --method POST repos/o/r/pulls -f title=Fix',
    'gh api --method=PUT repos/o/r/pulls/12/merge -f merge_method=squash',
    'gh api -XPOST repos/o/r/pulls -f title=Fix',
    'gh api -X GET repos/o/r/pulls -f state=open',
    'gh api -XGET "repos/o/r/issues?state=open"',
    'gh api repos/o/r/pulls?state=open',
    'gh api repos/o/r/pulls --jq \'.[] | select(.title == "-f")\'',
    'gh api -X GET repos/o/r/pulls -H "X-Note: -f"',
)
# VSTA-414: `gh run watch` tight-polls and unbounded pagination starves other repos.
WATCH_AND_PAGINATION = (
    'timeout 1500 gh run watch --repo valentinyeo/multibot 47195483123 --exit-status --interval 30',
    'gh run watch 12345', 'gh -R owner/repo run watch 12345',
    "bash -lc 'gh run watch 12345'",
    'gh api --paginate repos/valentinyeo/vstack/pulls',
    'gh api repos/valentinyeo/vstack/issues --paginate',
    'gh api --slurp repos/valentinyeo/vstack/pulls',
)
FAIR_SHARE_WORKING = (
    'gh run view 47195483123 --log-failed',
    'gh run rerun --repo valentinyeo/multibot 47195483123 --failed',
    'gh run download 47195483123 -R valentinyeo/multibot',
    'gh run list -R valentinyeo/multibot --limit 5',
    'gh api "repos/valentinyeo/vstack/pulls?state=open&per_page=30"',
    'gh api repos/valentinyeo/vstack/pulls --jq \'.[] | "--paginate"\'',
)


class GitHubApiGuard(unittest.TestCase):
    def test_past_mistakes_are_blocked(self):
        for command in MISTAKES:
            with self.subTest(command=command):
                reason = GUARD.gh_api_block(command)
                self.assertIsNotNone(reason)
                self.assertIn('GitHub API conduct', reason)
                self.assertTrue(GUARD.uses_github(command))

    def test_replacements_name_exact_cached_rest_commands(self):
        replacements = {
            'list': 'gh api "repos/<owner>/<repo>/pulls?state=open&per_page=30"',
            'view 93': 'gh api repos/<owner>/<repo>/pulls/<n>',
            'checks 123': 'gh api repos/<owner>/<repo>/commits/<sha>/check-runs',
            'status': 'gh api "repos/<owner>/<repo>/pulls?state=open"',
        }
        for action, replacement in replacements.items():
            for prefix in ('gh', 'gh -R owner/repo', 'gh --repo=owner/repo'):
                with self.subTest(action=action, prefix=prefix):
                    self.assertIn(replacement, GUARD.gh_api_block(f'{prefix} pr {action}'))
        self.assertIn('gh api repos/<owner>/<repo>/...', GUARD.gh_api_block('gh api graphql'))

    def test_cached_rest_and_non_graphql_commands_pass(self):
        for command in SAFE:
            with self.subTest(command=command):
                self.assertIsNone(GUARD.gh_api_block(command))

    def test_direct_http_clients_must_use_the_cache(self):
        for tool in ('curl', 'wget', 'http', 'https', 'xh', 'httpie', 'node', 'python', 'python3.12'):
            command = f'{tool} https://api.github.com/repos/o/r/pulls'
            with self.subTest(tool=tool):
                self.assertIn('gh api repos/<owner>/<repo>/...', GUARD.gh_api_block(command))
                self.assertTrue(GUARD.uses_github(command))
        for command in ('node -e "fetch(\'https://api.github.com/repos/o/r/pulls\')"',
                        'python3 -c \'import requests; requests.get("https://api.github.com/repos/o/r/pulls")\''):
            self.assertIsNotNone(GUARD.gh_api_block(command))

    def test_nested_shells_substitutions_and_wrappers(self):
        for command in ('gh pr view 4086', 'gh api graphql', 'curl https://api.github.com/repos/o/r',
                        'GH_WRAPPER_TTL=0 gh api repos/o/r/pulls'):
            for wrapper in ('sh -c {}', 'bash -lc {}', 'zsh -c {}', 'env CI=1 timeout 60 bash -lc {}'):
                with self.subTest(command=command, wrapper=wrapper):
                    wrapped = wrapper.format(shlex.quote(command))
                    self.assertIsNotNone(GUARD.gh_api_block(wrapped))
                    self.assertTrue(GUARD.uses_github(wrapped))
            for wrapped in (f'echo "$({command})"', f'printf "%s" `{command}`',
                            f'x=$(echo "$({command})")'):
                self.assertIsNotNone(GUARD.gh_api_block(wrapped), wrapped)
        command = 'gh pr view 4086'
        for _ in range(4):
            command = 'bash -lc ' + shlex.quote(command)
        self.assertIsNotNone(GUARD.gh_api_block(command))

    def test_only_executed_commands_count(self):
        for command in ("echo '$(gh pr list)'", "printf '%s' '`gh pr view 93`'",
                        "cat <<-'EOF'\n\tgh pr list\n\tEOF", 'gh pr list -h',
                        'gh pr view --version', 'gh pr checks -V',
                        'echo GH_WRAPPER_NO_CACHE=1', 'grep api.github.com notes',
                        '# gh pr list\necho okay', "bash -lc 'echo api.github.com'",
                        "watch 'grep api.github.com notes'"):
            with self.subTest(command=command):
                self.assertIsNone(GUARD.gh_api_block(command))
                self.assertFalse(GUARD.uses_github(command))
        self.assertIsNotNone(GUARD.gh_api_block("cat <<'EOF'\ngh budget\nEOF\ngh pr list"))

    def test_polling_is_blocked_but_budget_and_unrelated_loops_pass(self):
        for command in ('until gh run list; do sleep 10; done', 'watch -n 10 "gh run list"',
                        'while true; do curl https://api.github.com/repos/o/r; done',
                        'while true; do echo "$(gh api repos/o/r/pulls)"; done',
                        'while true; do { gh run list; }; done',
                        'while true; do if test -f /tmp/done; then true; else gh run list; fi; done',
                        "for n in 1 2; do bash -lc 'gh run list'; done"):
            with self.subTest(command=command):
                reason = GUARD.gh_api_block(command)
                self.assertIn('wait-checks <owner>/<repo> <pr>', reason)
                self.assertIn('agent-loop start --every 5m', reason)
        for command in ('while true; do gh budget; sleep 10; done',
                        'for n in 1 2; do echo gh run list; done',
                        'for gh in 1 2; do echo $gh; done',
                        'for url in https://api.github.com; do echo "$url"; done',
                        'for n in 1 2; do echo $n; done; gh api repos/o/r/pulls'):
            self.assertIsNone(GUARD.gh_api_block(command), command)

    def test_github_usage_includes_allowed_api_calls_not_local_helpers(self):
        for command in ('gh api repos/o/r/pulls', 'gh pr merge 12 --squash', 'gh run list',
                        "bash -lc 'gh release view v1.0'", 'echo $(gh api repos/o/r/pulls)'):
            self.assertTrue(GUARD.uses_github(command), command)
        for command in ('gh budget', 'gh auth status', 'gh --version', 'gh --help',
                        'gh -R o/r auth status',
                        '~/.local/share/vstack/tools/gh-wrapper/wait-checks o/r 12', 'test -f /tmp/done'):
            self.assertFalse(GUARD.uses_github(command), command)


class ImplicitPostRegression(unittest.TestCase):
    """VSTA-405: `gh api` field flags without -X/--method became cached GET reads."""

    def test_pr_create_with_fields_and_no_method_is_blocked(self):
        command = IMPLICIT_POST[0]
        reason = GUARD.gh_api_block(command)
        self.assertIn('explicit -X/--method', reason)
        self.assertIn('/usr/bin/gh treats implicit POST writes as cached GET reads', reason)

    def test_every_implicit_post_form_is_blocked(self):
        for command in IMPLICIT_POST:
            with self.subTest(command=command):
                reason = GUARD.gh_api_block(command)
                self.assertIsNotNone(reason, command)
                self.assertIn('explicit -X/--method', reason)
                self.assertTrue(GUARD.uses_github(command))

    def test_explicit_method_forms_and_query_reads_pass(self):
        for command in EXPLICIT_METHOD:
            with self.subTest(command=command):
                self.assertIsNone(GUARD.gh_api_block(command))

    def test_header_and_jq_values_are_not_read_as_field_flags(self):
        for command in ('gh api repos/o/r/pulls --jq \'.[] | select(.title == "-f")\'',
                        'gh api repos/o/r/pulls -q \'.[] | select(.body == "--field=x")\'',
                        'gh api repos/o/r/pulls -H "X-Note: -F draft=true"'):
            with self.subTest(command=command):
                self.assertIsNone(GUARD.gh_api_block(command))

    def test_pacer_guard_blocks_implicit_post_for_workers(self):
        payload = json.dumps({'tool_input': {'command': IMPLICIT_POST[0]}})
        for worker in ('0', '1'):
            with self.subTest(worker=worker):
                result = subprocess.run(
                    [sys.executable, str(HOOK), '--harness', 'claude'], input=payload,
                    capture_output=True, text=True,
                    env={**os.environ, 'PLAN_PICK_WORKER': worker}, timeout=10)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn('explicit -X/--method', result.stderr)

    def test_pacer_guard_allows_the_explicit_post_that_creates_the_pr(self):
        with tempfile.TemporaryDirectory() as scratch:
            result = subprocess.run(
                [sys.executable, str(HOOK), '--harness', 'agy'], cwd=scratch,
                input=json.dumps({'tool_input': {'command': EXPLICIT_METHOD[0]}}),
                capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), {'decision': 'allow'})


class BinaryDownloadRegression(unittest.TestCase):
    """VSTA-406: `gh api` binary downloads must point at `gh run download` and `gh run view --log`."""

    def test_artifact_zip_points_at_run_download(self):
        reason = GUARD.gh_api_block(BINARY_DOWNLOAD[0])
        self.assertIn('gh run download <run-id> -R <owner>/<repo>', reason)
        self.assertIn('UTF-8 decode error', reason)

    def test_run_logs_point_at_run_view_log(self):
        for command in BINARY_DOWNLOAD[2:4]:
            with self.subTest(command=command):
                reason = GUARD.gh_api_block(command)
                self.assertIn('gh run view <run-id> -R <owner>/<repo> --log', reason)

    def test_source_archive_points_at_archive_tools(self):
        for command in BINARY_DOWNLOAD[4:]:
            with self.subTest(command=command):
                reason = GUARD.gh_api_block(command)
                self.assertIn('Use git archive or gh release download instead.', reason)

    def test_artifact_json_listings_and_metadata_still_pass(self):
        for command in BINARY_DOWNLOAD_WORKING:
            with self.subTest(command=command):
                self.assertIsNone(GUARD.gh_api_block(command), command)

    def test_flag_values_are_never_read_as_the_endpoint_path(self):
        for command in ('gh api -H "Accept: application/zip" repos/o/r/pulls',
                        'gh api --jq .zipball repos/o/r/pulls',
                        'gh api -X GET repos/o/r/pulls/1 -f body=zipball',
                        'gh api -X GET -fnothing=zipball repos/o/r/pulls'):
            with self.subTest(command=command):
                self.assertIsNone(GUARD.gh_api_block(command), command)
        self.assertIn('binary artifact zip',
                      GUARD.gh_api_block('gh api -X GET repos/o/r/actions/artifacts/1/zip'))

    def test_pacer_guard_blocks_binary_downloads_for_workers(self):
        for worker in ('0', '1'):
            payload = json.dumps({'tool_input': {'command': BINARY_DOWNLOAD[0]}})
            with self.subTest(worker=worker):
                result = subprocess.run(
                    [sys.executable, str(HOOK), '--harness', 'claude'], input=payload,
                    capture_output=True, text=True,
                    env={**os.environ, 'PLAN_PICK_WORKER': worker}, timeout=10)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn('gh run download', result.stderr)

    def test_every_harness_blocks_workers_and_allows_the_fix(self):
        payloads = {
            'claude': lambda command: {'tool_input': {'command': command}},
            'codex': lambda command: {'arguments': json.dumps({'cmd': command})},
            'agy': lambda command: {'toolCall': {'args': {'CommandLine': command}}},
        }
        for worker in ('0', '1'):
            for harness, payload in payloads.items():
                for command in BINARY_DOWNLOAD:
                    with self.subTest(worker=worker, harness=harness, command=command):
                        result = subprocess.run(
                            [sys.executable, str(HOOK), '--harness', harness],
                            input=json.dumps(payload(command)), capture_output=True, text=True,
                            env={**os.environ, 'PLAN_PICK_WORKER': worker}, timeout=10)
                        self.assertIn('GitHub API conduct', result.stdout + result.stderr)
                        if harness != 'agy':
                            self.assertEqual(result.returncode, 2, result.stderr)
                for command in BINARY_DOWNLOAD_WORKING:
                    with self.subTest(worker=worker, harness=harness, allow=command):
                        result = subprocess.run(
                            [sys.executable, str(HOOK), '--harness', harness],
                            input=json.dumps(payload(command)), capture_output=True, text=True,
                            env={**os.environ, 'PLAN_PICK_WORKER': worker}, timeout=10)
                        self.assertEqual(result.returncode, 0, result.stderr)


class FairShareRegression(unittest.TestCase):
    """VSTA-414: `gh run watch` and unbounded pagination spend the shared token on one repo."""

    def test_gh_run_watch_is_blocked(self):
        command = WATCH_AND_PAGINATION[0]
        reason = GUARD.gh_api_block(command)
        self.assertIn('gh run watch tight-polls GitHub', reason)
        self.assertIn('wait-checks <owner>/<repo> <pr>', reason)
        self.assertIn('agent-loop start --every 5m', reason)

    def test_every_watch_and_pagination_form_is_blocked(self):
        for command in WATCH_AND_PAGINATION:
            with self.subTest(command=command):
                reason = GUARD.gh_api_block(command)
                self.assertIsNotNone(reason, command)
                self.assertIn('GitHub API conduct', reason)
                self.assertTrue(GUARD.uses_github(command))

    def test_pagination_message_names_one_bounded_page(self):
        for command in WATCH_AND_PAGINATION[-3:]:
            with self.subTest(command=command):
                reason = GUARD.gh_api_block(command)
                self.assertIn('unbounded gh api --paginate/--slurp is forbidden', reason)
                self.assertIn('?per_page=30', reason)

    def test_bounded_reads_and_run_inspection_still_pass(self):
        for command in FAIR_SHARE_WORKING:
            with self.subTest(command=command):
                self.assertIsNone(GUARD.gh_api_block(command), command)

    def test_pacer_guard_blocks_watch_for_workers_and_harnesses(self):
        payloads = {
            'claude': lambda command: {'tool_input': {'command': command}},
            'agy': lambda command: {'toolCall': {'args': {'CommandLine': command}}},
        }
        for worker in ('0', '1'):
            for harness, payload in payloads.items():
                for command in WATCH_AND_PAGINATION:
                    with self.subTest(worker=worker, harness=harness, command=command):
                        result = subprocess.run(
                            [sys.executable, str(HOOK), '--harness', harness],
                            input=json.dumps(payload(command)), capture_output=True, text=True,
                            env={**os.environ, 'PLAN_PICK_WORKER': worker}, timeout=10)
                        self.assertIn('GitHub API conduct', result.stdout + result.stderr)
                        if harness == 'agy':
                            self.assertEqual(result.returncode, 0, result.stderr)
                            self.assertEqual(json.loads(result.stdout)['decision'], 'deny')
                        else:
                            self.assertEqual(result.returncode, 2, result.stderr)
                for command in FAIR_SHARE_WORKING:
                    with self.subTest(worker=worker, harness=harness, allow=command):
                        result = subprocess.run(
                            [sys.executable, str(HOOK), '--harness', harness],
                            input=json.dumps(payload(command)), capture_output=True, text=True,
                            env={**os.environ, 'PLAN_PICK_WORKER': worker}, timeout=10)
                        self.assertEqual(result.returncode, 0, result.stderr)

    def test_valentin_mode_explains_shared_host_fair_share(self):
        body = (ROOT / 'skills/valentin-mode/SKILL.md').read_text()
        for phrase in ('gh budget', 'gh run watch', 'per_page', '5,000/hr',
                       'no worker exemption', 'only the owner chat watches CI'):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, body)


class GitHubHook(unittest.TestCase):
    def test_all_harnesses_block_real_mistakes_even_for_plan_pick_workers(self):
        payloads = {
            'claude': lambda command: {'tool_input': {'command': command}},
            'codex': lambda command: {'arguments': json.dumps({'cmd': command})},
            'agy': lambda command: {'toolCall': {'args': {'CommandLine': command}}},
        }
        for worker in ('0', '1'):
            for harness, payload in payloads.items():
                for command in MISTAKES:
                    with self.subTest(worker=worker, harness=harness, command=command):
                        result = subprocess.run(
                            [sys.executable, str(HOOK), '--harness', harness],
                            input=json.dumps(payload(command)), capture_output=True, text=True,
                            env={**os.environ, 'PLAN_PICK_WORKER': worker}, timeout=10)
                        if harness == 'agy':
                            self.assertEqual(result.returncode, 0, result.stderr)
                            response = json.loads(result.stdout)
                            self.assertEqual(response['decision'], 'deny')
                            self.assertIn('GitHub API conduct', response['reason'])
                        else:
                            self.assertEqual(result.returncode, 2, result.stderr)
                            self.assertIn('GitHub API conduct', result.stderr)

    def test_safe_commands_pass_through_the_hook(self):
        with tempfile.TemporaryDirectory() as scratch:
            for command in SAFE:
                with self.subTest(command=command):
                    result = subprocess.run(
                        [sys.executable, str(HOOK), '--harness', 'agy'], cwd=scratch,
                        input=json.dumps({'tool_input': {'command': command}}),
                        capture_output=True, text=True, timeout=10)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(json.loads(result.stdout), {'decision': 'allow'})


if __name__ == '__main__':
    unittest.main()
