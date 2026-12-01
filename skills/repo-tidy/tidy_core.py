"""repo-tidy core: tunables, bounded child processes, discovery, git and GitHub reads."""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import threading
import time
from pathlib import Path

STALE_CLOSED_DAYS = 14
STALE_UNMERGED_PR_DAYS = 30
RECENT_SECONDS = 2 * 60 * 60
FETCH_TIMEOUT = 60
GIT_TIMEOUT = 180
GH_TIMEOUT = 120
PR_LIMIT = 2000
DEFAULT_MAX_REMOVE = 200
DEFAULT_REPO_TIMEOUT = 180
DEFAULT_JOBS = 4
MAX_JOBS = 8
PROBE_TIMEOUT = 5
# The load probe's verdict mapped to repos in flight. This host is shared: a
# HOLD means one repo at a time, not twelve.
JOBS_AT_VERDICT = {"ADD": DEFAULT_JOBS, "CAREFUL": 2, "HOLD": 1}
NICE_INCREMENT = 10
# Leave a slice of the per-repo cap for the summary, not the child.
DEADLINE_MARGIN = 0.2
KILL_WAIT = 5
ALL_PR_FIELDS = "headRefName,headRefOid,number,mergedAt,closedAt,state"
OWNERS_THAT_ALLOW_THE_SETTING = {"valentinyeo", "hypertask-ai"}
SHARE_REPOS = [".local/share/vstack", ".local/share/house-rules"]
FORBIDDEN = ".local/state/vcc-evidence"
SKIP_DIRS = {".git", "node_modules"}

# Past this many files one folder's idleness is not proven, so it is held.
SCAN_CAP = 200000

# Hygiene: disk, not git. Nothing here reads a PR, so it answers in seconds.
IDLE_SECONDS = 48 * 60 * 60
TMP_AGE_SECONDS = 48 * 60 * 60
BUILD_OUTPUT_DIRS = ("target", "node_modules", ".next", "dist", ".turbo")

# A gitignored path that a rebuild recreates, so its folder may still go. Kept
# narrow on purpose: anything not listed holds the folder it sits in.
IGNORED_BUILD_DIRS = set(BUILD_OUTPUT_DIRS) | {"__pycache__", ".pytest_cache",
                                               ".mypy_cache", ".ruff_cache"}
IGNORED_BUILD_FILES = {"next-env.d.ts", "tsconfig.tsbuildinfo"}
DEFAULT_TIME_BUDGET = 20


def utc_stamp():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


class Budget(Exception):
    """The per-repo cap ran out. Stop this repo; do not start another child."""


_STATE = threading.local()


def set_deadline(seconds):
    """Give this thread, and the children it starts, a wall-clock budget."""
    _STATE.deadline = time.monotonic() + max(0.1, float(seconds) - DEADLINE_MARGIN)


def clear_deadline():
    _STATE.deadline = None


def bounded(timeout):
    """A child's own timeout, never longer than what the repo has left."""
    left = getattr(_STATE, "deadline", None)
    if left is None:
        return timeout
    left = left - time.monotonic()
    if left <= 0:
        raise Budget()
    return min(timeout, left)


def run_command(command, timeout, cwd=None):
    """One child in its own process group, killed whole when it overruns.

    subprocess.run's timeout kills only the process it started. A git that
    hangs on the network leaves children holding the pipe, so the caller waits
    anyway. Here the whole group goes.
    """
    try:
        proc = subprocess.Popen([str(part) for part in command], cwd=cwd,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True,
                                start_new_session=True)
    except OSError as exc:
        return 1, "", str(exc)
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except OSError:
            proc.kill()
        try:
            out, err = proc.communicate(timeout=KILL_WAIT)
        except subprocess.TimeoutExpired:
            out, err = "", ""
        return 1, out or "", "timeout after %ss" % round(timeout, 1)
    return proc.returncode, out, err


def git(args, cwd=None, timeout=GIT_TIMEOUT):
    return run_command(["git"] + [str(a) for a in args], bounded(timeout), cwd=cwd)


def gh(args, timeout=GH_TIMEOUT):
    return run_command(["gh"] + [str(a) for a in args], bounded(timeout))


def free_bytes(path):
    try:
        stats = os.statvfs(str(path))
    except OSError:
        return 0
    return stats.f_bavail * stats.f_frsize


# -- discovery -----------------------------------------------------------

def is_repo(path):
    """A normal checkout or a linked worktree, which has .git as a file."""
    dot = Path(path) / ".git"
    if dot.is_dir():
        return True
    target = gitdir_target(path)
    return bool(target and target.exists())


def is_main_checkout(path):
    """Directory discovery: a worktree is not a repo of its own."""
    return (Path(path) / ".git").is_dir()


def under(path, root):
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except ValueError:
        return False


def gitdir_target(path):
    """Where a folder's `.git` file points, or None for a folder that has none."""
    dot = Path(path) / ".git"
    if not dot.is_file():
        return None
    try:
        text = dot.read_text(errors="replace").strip()
    except OSError:
        return None
    if not text.startswith("gitdir:"):
        return None
    target = Path(text[len("gitdir:"):].strip())
    if not target.is_absolute():
        target = Path(path) / target
    return target


def slice_homes(repo, projects_root):
    """Where this project's slice folders live: beside it, and in its grouping folders.

    Chats keep their copies beside the main checkout (`projects/<repo>-wt-<ticket>`)
    and sometimes in a grouping folder (`projects/<repo>-trees/<chat>-...`). The
    grouping folders carry the project's own name, so two levels is the whole scan:
    one listing per folder, never another project's tree.
    """
    main = Path(repo).resolve()
    parent = main.parent
    root = Path(projects_root).resolve()
    homes = [parent]
    try:
        children = sorted(parent.iterdir())
    except OSError:
        children = []
    for child in children:
        if (child.is_dir() and child.name.startswith(main.name + "-")
                and not is_repo(child)):
            homes.append(child)
    return [home for home in homes if under(home, root)]


def slice_candidates(repo, main_path, projects_root, slug):
    """Folders beside this project that hold its own work, never another repo's.

    Three kinds belong here: a registered worktree (git already lists it), a
    worktree folder whose registration is gone (a stale copy of this repo's own
    admin), and a standalone clone whose origin remote is this project's. A
    registered one is left to the worktree pass; the rest come back here.
    """
    common = Path(main_path) / ".git"
    owned_by_admin = str(common / "worktrees") + os.sep
    registered = {str(Path(entry["path"]).resolve()) for entry in parse_worktrees(main_path)}
    found = []
    seen = set()
    for home in slice_homes(main_path, projects_root):
        try:
            children = sorted(home.iterdir())
        except OSError:
            continue
        for child in children:
            if not child.is_dir() or child.is_symlink():
                continue
            path = child.resolve()
            if str(path) == str(Path(main_path).resolve()) or str(path) in seen:
                continue
            if str(path) in registered:
                continue
            seen.add(str(path))
            target = gitdir_target(path)
            if target is not None:
                if str(target.resolve()).startswith(owned_by_admin):
                    found.append({"path": str(path), "stale": True, "branch": None,
                                  "head": None})
                continue
            if not slug or repo_slug(path) != slug:
                continue
            found.append({"path": str(path), "stale": False,
                          "branch": clone_branch(path), "head": clone_head(path)})
    return found


def clone_head(path):
    code, out, _ = git(["-C", str(path), "rev-parse", "HEAD"])
    return out.strip() if code == 0 else None


def clone_branch(path):
    code, out, _ = git(["-C", str(path), "symbolic-ref", "--short", "HEAD"])
    return out.strip() if code == 0 and out.strip() else None


def session_repo(session_cwd):
    """The main checkout of the repo the session works in, or None."""
    code, out, _ = git(["-C", session_cwd, "rev-parse", "--git-common-dir"])
    if code != 0:
        return None
    common = Path(out.strip())
    if not common.is_absolute():
        common = (Path(session_cwd) / common).resolve()
    if common.name != ".git":
        return None
    return common.parent


def discover_repos(projects_root):
    """Every project under the root, once. A leftover copy beside one is not a project.

    A chat names its copy after the repo it came from, so `<repo>-<ticket>` beside
    `<repo>` with the same origin is a slice of that project. The project's own pass
    removes it, and a sweep that also treated it as a project of its own would race
    that removal and read the same PR list twice.
    """
    repos = []
    if projects_root.is_dir():
        for child in sorted(projects_root.iterdir()):
            if child.is_dir() and is_main_checkout(child):
                repos.append(child.resolve())
    for share in SHARE_REPOS:
        path = Path.home() / share
        if is_main_checkout(path):
            repos.append(path.resolve())
    slugs = {repo: origin_slug_from_config(repo) for repo in repos}
    kept = []
    for repo in repos:
        copy_of = [other.name for other in repos
                   if other != repo and slugs.get(other) and slugs.get(other) == slugs.get(repo)
                   and repo.name.startswith(other.name + "-")]
        if copy_of:
            continue
        if repo not in kept:
            kept.append(repo)
    return kept


# -- git reads -----------------------------------------------------------

def parse_worktrees(repo):
    code, out, _ = git(["-C", str(repo), "worktree", "list", "--porcelain"])
    if code != 0:
        return []
    entries = []
    current = None
    for line in out.splitlines():
        if line.startswith("worktree "):
            current = {"path": line[len("worktree "):], "head": None, "branch": None}
            entries.append(current)
        elif current is None:
            continue
        elif line.startswith("HEAD "):
            current["head"] = line[len("HEAD "):]
        elif line.startswith("branch "):
            current["branch"] = line[len("branch "):].replace("refs/heads/", "", 1)
        elif line == "detached":
            current["branch"] = None
    return entries


def base_ref(repo):
    candidates = []
    code, out, _ = git(["-C", str(repo), "symbolic-ref", "--short",
                        "refs/remotes/origin/HEAD"])
    if code == 0 and out.strip():
        candidates.append(out.strip())
    candidates += ["origin/main", "origin/master", "origin/production"]
    for candidate in candidates:
        if git(["-C", str(repo), "rev-parse", "--verify", "--quiet",
                candidate + "^{commit}"])[0] == 0:
            return candidate
    return None


def commit_set(repo, *args):
    code, out, _ = git(["-C", str(repo), "rev-list", *args], timeout=600)
    return set(out.split()) if code == 0 else set()


def local_branches(repo):
    code, out, _ = git(["-C", str(repo), "for-each-ref",
                        "--format=%(refname:short) %(objectname)",
                        "refs/heads"])
    branches = {}
    if code == 0:
        for line in out.splitlines():
            name, _, sha = line.partition(" ")
            if name:
                branches[name] = sha
    return branches


def remote_branches(repo):
    """origin/<name> -> tip, with committer date, minus origin/HEAD."""
    code, out, _ = git(["-C", str(repo), "for-each-ref",
                        "--format=%(refname:short)%09%(committerdate:unix)%09%(objectname)",
                        "refs/remotes/origin"])
    branches = {}
    if code == 0:
        for line in out.splitlines():
            parts = line.split("\t")
            if len(parts) < 3 or parts[0] == "origin/HEAD":
                continue
            name = parts[0][len("origin/"):]
            if not name or name == "HEAD":
                continue
            try:
                date = int(parts[1])
            except ValueError:
                date = 0
            branches[name] = {"sha": parts[2], "date": date}
    return branches


SLUG = re.compile(r"github\.com[:/]+([^/]+)/(.+?)(?:\.git)?/?$")


def slug_from_url(url):
    match = SLUG.search(url or "")
    return "%s/%s" % (match.group(1), match.group(2)) if match else None


def repo_slug(repo):
    # git config, not `remote get-url`: a url.<base>.insteadOf rewrite would
    # turn the GitHub URL into the local path it fetches from.
    code, out, _ = git(["-C", str(repo), "config", "--get", "remote.origin.url"])
    if code != 0:
        return None
    return slug_from_url(out.strip())


def git_config_file(path):
    """The config that names this folder's remotes, with no child process."""
    dot = Path(path) / ".git"
    if dot.is_dir():
        return dot / "config"
    target = gitdir_target(path)
    if target is None:
        return None
    # A linked worktree's admin dir sits inside the main checkout's `.git`.
    if target.parent.name == "worktrees":
        return target.parent.parent / "config"
    return target / "config"


def origin_slug_from_config(path):
    """This folder's origin slug read straight from the file, never from a child.

    Discovery runs before any repo's own budget, so a git here has no deadline to
    die at: a hung filesystem or a stuck remote would run out GIT_TIMEOUT once per
    repo and hang the whole sweep. Discovery only needs to tell a project from its
    copies, and the config file answers that in one open.
    """
    config = git_config_file(path)
    if config is None:
        return None
    try:
        text = config.read_text(errors="replace")
    except OSError:
        return None
    section = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("["):
            section = line
            continue
        if section != '[remote "origin"]':
            continue
        key, sep, value = line.partition("=")
        if sep and key.strip() == "url":
            return slug_from_url(value.strip())
    return None


# -- github --------------------------------------------------------------

class Github:
    """PR and setting reads for one repo, cached for the run."""

    def __init__(self, repo):
        self.repo = repo
        self.slug = repo_slug(repo)
        self.ok = False
        self.merged = {}
        self.open = set()
        self.closed = {}
        self.protected = None
        self.setting = None

    def load(self):
        if not self.slug:
            return False
        code, out, err = gh(["pr", "list", "-R", self.slug, "--state", "all",
                             "--limit", str(PR_LIMIT), "--json", ALL_PR_FIELDS])
        if code != 0:
            self.error = err.strip().splitlines()[-1] if err.strip() else "gh failed"
            return False
        try:
            rows = json.loads(out or "[]")
        except ValueError:
            self.error = "gh returned unreadable JSON"
            return False
        for pr in rows:
            branch = pr.get("headRefName")
            if not branch:
                continue
            state = (pr.get("state") or "").upper()
            if pr.get("mergedAt") or state == "MERGED":
                self.merged.setdefault(branch, []).append(pr)
            elif state == "OPEN" or (not pr.get("closedAt") and not pr.get("mergedAt")):
                self.open.add(branch)
            elif not pr.get("mergedAt"):
                self.closed.setdefault(branch, []).append(pr)
        self.ok = True
        return True

    # -- queries --
    def merged_tip(self, branch, sha):
        return any(pr.get("headRefOid") == sha for pr in self.merged.get(branch, []))

    def closed_pr(self, branch):
        rows = self.closed.get(branch) or []
        return rows[0] if rows else None

    def age_days(self, pr):
        stamp = pr.get("closedAt") or pr.get("updatedAt")
        if not stamp:
            return None
        try:
            closed = time.mktime(time.strptime(stamp[:19], "%Y-%m-%dT%H:%M:%S"))
        except ValueError:
            return None
        return (time.time() - closed) / 86400.0

    def read_protected(self):
        if self.protected is not None:
            return self.protected
        self.protected = set()
        code, out, _ = gh(["api", "repos/%s/branches?protected=true&per_page=100" % self.slug,
                           "--jq", ".[].name"])
        if code == 0:
            self.protected = {name.strip() for name in out.splitlines() if name.strip()}
        return self.protected

    def read_setting(self):
        code, out, _ = gh(["api", "repos/%s" % self.slug, "--jq",
                           ".delete_branch_on_merge"])
        if code != 0:
            return None
        return out.strip() == "true"
