#!/usr/bin/env python3
"""Built-in agent-loop checks: one strict exit contract for every session loop.

Exit 0 means the condition is met, so the loop wakes the chat (one short line on
stdout). Exit 1 is a clean no-op: still waiting, stay quiet. Exit 2 means the
check itself broke (bad args, API error, timeout), so the loop's two-strike
crash alert reports it.

Every GitHub read is one cached, bounded REST call: `gh api --cache 60s` with
per_page=30. No GraphQL, no `gh pr view`, no `gh run watch`, no `--paginate`.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

GH_TIMEOUT = 60
BOARD_TIMEOUT = 300
FAILED_CONCLUSIONS = ('failure', 'timed_out', 'cancelled', 'action_required')
FAILED_STATES = ('failure', 'error')
DEPLOY_FAILED = ('failure', 'timed_out', 'cancelled')
REPO = re.compile(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+')
SHA = re.compile(r'[0-9a-fA-F]{7,40}')


def execute(argv, timeout):
    """(returncode, stdout, stderr), or (None, '', reason) when the command cannot run."""
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                                check=False)
    except subprocess.TimeoutExpired:
        return None, '', f'{Path(argv[0]).name} timed out after {timeout}s'
    except (OSError, subprocess.SubprocessError) as error:
        return None, '', f'cannot run {Path(argv[0]).name}: {error}'
    return result.returncode, result.stdout or '', result.stderr or ''


def quiet():
    return 1


def met(message):
    print(message)
    return 0


def broken(*lines):
    for line in lines:
        if line:
            print(line, file=sys.stderr)
    return 2


def gh_api(endpoint, timeout=GH_TIMEOUT):
    """One cached, bounded REST read. Returns (data, error); error is None on success."""
    code, out, err = execute(['gh', 'api', '--cache', '60s', endpoint], timeout)
    if code is None:
        return None, err
    if code:
        detail = ' '.join((err or out).split())[:300]
        return None, f'gh api {endpoint} failed (exit {code})' + (f': {detail}' if detail else '')
    try:
        data = json.loads(out)
    except ValueError:
        return None, f'gh api {endpoint} returned invalid JSON'
    if not isinstance(data, dict):
        return None, f'gh api {endpoint} returned no JSON object'
    return data, None


def latest_check_runs(data):
    """One check-run per name, newest id wins, so a re-run replaces its own old verdict."""
    latest = {}
    for item in data.get('check_runs') or []:
        name = item.get('name') if isinstance(item, dict) else None
        if not isinstance(name, str):
            continue
        if name not in latest or (item.get('id') or 0) > (latest[name].get('id') or 0):
            latest[name] = item
    return latest


def failed_checks(runs, statuses):
    names = [name for name, item in runs.items()
             if item.get('conclusion') in FAILED_CONCLUSIONS]
    names += [item.get('context') or item.get('description') or 'commit status'
              for item in statuses if item.get('state') in FAILED_STATES]
    return list(dict.fromkeys(str(name) for name in names))


def check_pr(repo, number, mode='checks', sha=None):
    pr, error = gh_api(f'repos/{repo}/pulls/{number}')
    if error:
        return broken(error)
    if mode == 'merged':
        if pr.get('merged') is True or pr.get('state') == 'closed':
            return met(f'PR #{number} merged')
        return quiet()
    target = sha or (pr.get('head') or {}).get('sha')
    if not target:
        return broken(f'PR #{number} has no head sha, so its checks cannot be read')
    runs_data, error = gh_api(f'repos/{repo}/commits/{target}/check-runs?per_page=30')
    if error:
        return broken(error)
    status_data, error = gh_api(f'repos/{repo}/commits/{target}/status')
    if error:
        return broken(error)
    runs = latest_check_runs(runs_data)
    statuses = [item for item in (status_data.get('statuses') or []) if isinstance(item, dict)]
    failures = failed_checks(runs, statuses)
    if failures:
        return met(f'PR #{number} ({target[:7]}) failed checks: ' + ', '.join(failures))
    if not runs and not statuses:
        return quiet()
    if any(item.get('status') != 'completed' for item in runs.values()):
        return quiet()
    if any(item.get('state') == 'pending' for item in statuses):
        return quiet()
    if mode == 'ready':
        mergeable = pr.get('mergeable_state')
        if mergeable == 'dirty':
            return met(f'PR #{number} has merge conflicts')
        if mergeable == 'behind':
            return quiet()
    return met(f'PR #{number} ({target[:7]}) all checks completed green')


def board_bin():
    """The sibling board-check, or BOARD_CHECK_BIN so tests never reach a real board."""
    return os.environ.get('BOARD_CHECK_BIN') or str(Path(__file__).resolve().parent / 'board-check')


def check_board(board, label=None, token_file=None, owners=(), view=None,
                include_unassigned=False):
    command = [board_bin(), '--board', str(board), '--write-pulse']
    if label:
        command += ['--label', label]
    if token_file:
        command += ['--token-file', token_file]
    for owner in owners or ():
        command += ['--owner', owner]
    if view:
        command += ['--view', str(view)]
    if include_unassigned:
        command += ['--include-unassigned']
    code, out, err = execute(command, BOARD_TIMEOUT)
    if code is None:
        return broken(err)
    if code == 0:
        return met(out.strip())
    if code == 1:
        return quiet()
    return broken(f'board-check exited {code}', err.strip())


def check_deploy(repo, sha, workflow=None, min_runs=1):
    data, error = gh_api(f'repos/{repo}/actions/runs?head_sha={sha}&per_page=20')
    if error:
        return broken(error)
    runs = [item for item in (data.get('workflow_runs') or []) if isinstance(item, dict)]
    if workflow:
        wanted = workflow.lower()
        runs = [item for item in runs if wanted in str(item.get('name') or '').lower()]
    if len(runs) < min_runs:
        return quiet()
    failed = [str(item.get('name') or 'workflow') for item in runs
              if item.get('status') == 'completed' and item.get('conclusion') in DEPLOY_FAILED]
    if failed:
        return met(f'{repo} {sha[:7]} failed workflows: ' + ', '.join(dict.fromkeys(failed)))
    if all(item.get('status') == 'completed' for item in runs):
        summary = ', '.join(f'{item.get("name") or "workflow"} {item.get("conclusion")}'
                            for item in runs)
        return met(f'{repo} {sha[:7]} workflows completed: ' + summary)
    return quiet()


def repo_name(value):
    if not REPO.fullmatch(value):
        raise argparse.ArgumentTypeError(f'invalid repo (owner/repo): {value!r}')
    return value


def positive(value):
    if not value.isdigit() or int(value) < 1:
        raise argparse.ArgumentTypeError(f'invalid positive number: {value!r}')
    return int(value)


def sha_value(value):
    if not SHA.fullmatch(value):
        raise argparse.ArgumentTypeError(f'invalid sha: {value!r}')
    return value


def add_commands(commands):
    """Attach `check pr|board|deploy` to agent-loop's subparsers."""
    check = commands.add_parser('check', help='built-in checks with the strict exit contract')
    kinds = check.add_subparsers(dest='kind', required=True)
    pr = kinds.add_parser('pr', help='wake on red checks, or on a green or merged PR')
    pr.add_argument('--repo', required=True, type=repo_name)
    pr.add_argument('--pr', required=True, type=positive)
    pr.add_argument('--mode', choices=('checks', 'merged', 'ready'), default='checks')
    pr.add_argument('--sha', type=sha_value, help='check this sha instead of the PR head')
    board = kinds.add_parser('board', help='wake when one board has work nobody started')
    board.add_argument('--board', required=True, help='Hypertask board (project) id')
    board.add_argument('--label', help='keep only cards with this label')
    board.add_argument('--owner', action='append', default=[],
                       help='keep only cards assigned to this owner '
                            '(add --include-unassigned for whole-board owners)')
    board.add_argument('--view',
                       help='Hypertask saved view slug, title, or id on this board')
    board.add_argument('--include-unassigned', action='store_true',
                       help='with --owner, also include unassigned cards '
                            '(for whole-board owners)')
    board.add_argument('--token-file', help='file holding a board JWT')
    deploy = kinds.add_parser('deploy', help='wake when a commit\'s workflows finish or fail')
    deploy.add_argument('--repo', required=True, type=repo_name)
    deploy.add_argument('--sha', required=True, type=sha_value)
    deploy.add_argument('--workflow', help='keep only run names containing this (case-insensitive)')
    deploy.add_argument('--min-runs', type=positive, default=1,
                        help='how many matching runs must exist before waking (default 1)')
    return check


def run(args):
    if args.kind == 'pr':
        return check_pr(args.repo, args.pr, args.mode, args.sha)
    if args.kind == 'board':
        return check_board(args.board, args.label, args.token_file, args.owner,
                           getattr(args, 'view', None),
                           getattr(args, 'include_unassigned', False))
    return check_deploy(args.repo, args.sha, args.workflow, args.min_runs)
