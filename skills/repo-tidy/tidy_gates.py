"""repo-tidy gates: is a folder clean, and is anybody using it."""

from __future__ import annotations

import os
import time
from pathlib import Path

from tidy_core import (BUILD_OUTPUT_DIRS, GIT_TIMEOUT, IGNORED_BUILD_DIRS,
                       IGNORED_BUILD_FILES, RECENT_SECONDS, SCAN_CAP, SKIP_DIRS, git,
                       run_command)


# -- live use ------------------------------------------------------------

class Live:
    """One scan of processes, tmux panes and lease files for the whole run."""

    def __init__(self, roots):
        self.roots = [str(Path(root).resolve()) + os.sep for root in roots if root]
        self.cwds = set()
        self.files = []
        self.panes = set()
        self.leases = ""
        self.scan_processes()
        self.scan_tmux()
        self.scan_leases()

    def scan_processes(self):
        try:
            names = os.listdir("/proc")
        except OSError:
            return
        for name in names:
            if not name.isdigit():
                continue
            base = "/proc/" + name
            try:
                self.cwds.add(os.path.realpath(os.readlink(base + "/cwd")))
            except OSError:
                pass
            try:
                fds = os.listdir(base + "/fd")
            except OSError:
                continue
            for fd in fds:
                try:
                    target = os.readlink(base + "/fd/" + fd)
                except OSError:
                    continue
                if target.startswith("/") and any(target.startswith(r) for r in self.roots):
                    self.files.append(target)

    def scan_tmux(self):
        # Only real sockets: the tmux dir collects hundreds of dead files from
        # tests, and asking tmux about each one costs a process and a timeout.
        import stat as stat_module
        sockets = []
        tmp = os.environ.get("TMUX_TMPDIR") or "/tmp/tmux-%d" % os.getuid()
        cutoff = time.time() - RECENT_SECONDS
        try:
            for entry in Path(tmp).iterdir():
                try:
                    info = entry.lstat()
                except OSError:
                    continue
                # Dead test sockets pile up by the hundred; a socket only needs
                # probing when something wrote to its server recently.
                if stat_module.S_ISSOCK(info.st_mode) and info.st_mtime > cutoff:
                    sockets.append(str(entry))
        except OSError:
            pass
        sockets = sockets[:20]
        commands = [["tmux", "list-panes", "-a", "-F", "#{pane_current_path}"]]
        commands += [["tmux", "-S", sock, "list-panes", "-a", "-F",
                      "#{pane_current_path}"] for sock in sockets]
        for command in commands:
            code, out, _ = run_command(command, 5)
            if code == 0:
                self.panes.update(line.strip() for line in out.splitlines()
                                  if line.strip())

    def scan_leases(self):
        state = Path.home() / ".local/state"
        if not state.is_dir():
            return
        chunks = []
        for entry in state.glob("*lease*"):
            try:
                if entry.is_file() and entry.stat().st_size <= 500_000:
                    chunks.append(entry.read_text(errors="replace"))
            except OSError:
                continue
        self.leases = "\n".join(chunks)

    def in_use(self, path):
        target = str(Path(path).resolve())
        prefix = target + os.sep
        for cwd in self.cwds:
            if cwd == target or cwd.startswith(prefix):
                return "process cwd %s" % cwd
        for name in self.panes:
            resolved = os.path.realpath(name)
            if resolved == target or resolved.startswith(prefix):
                return "tmux pane %s" % name
        for filename in self.files:
            if filename.startswith(prefix):
                return "open file %s" % filename
        if target in self.leases:
            return "lease file names it"
        return None


def recently_touched(path, cutoff, budget=None, cap=SCAN_CAP):
    """A file written after `cutoff` anywhere in the folder, or None.

    Every level is read, because work sits where the author put it: a scratch file
    three folders down is as recent as one at the top, and the removal does not care
    where it is. Build output and git admin are skipped, since a build or a fetch is
    not a person working. Past `cap` entries the folder's idleness is not proven,
    and this returns the folder itself, so the caller holds it.
    """
    seen = 0
    try:
        for dirpath, dirnames, filenames in os.walk(str(path)):
            if budget is not None and budget.spent():
                return str(path)
            dirnames[:] = [d for d in dirnames
                           if d not in SKIP_DIRS and d not in BUILD_OUTPUT_DIRS]
            for name in filenames:
                seen += 1
                if seen > cap:
                    return str(path)
                if name in SKIP_DIRS:
                    continue
                filename = os.path.join(dirpath, name)
                try:
                    if os.lstat(filename).st_mtime > cutoff:
                        return filename
                except OSError:
                    continue
    except OSError:
        return None
    return None


def audit_in_progress(git_dir):
    git_dir = Path(git_dir)
    return any((git_dir / marker).exists()
               for marker in ("rebase-merge", "rebase-apply", "MERGE_HEAD"))


def worktree_status(path):
    """(tracked edits, untracked files, ignored paths), or None when git cannot answer.

    Ignored files are read too: a gitignored secret, a scratch note or a local .env
    is work like any other, and `git worktree remove --force` takes it with the
    folder. The caller keeps an ignored path unless it is build output.
    """
    code, out, err = git(["--no-optional-locks", "-C", str(path), "status",
                          "--porcelain", "--untracked-files=all",
                          "--ignored=matching"], timeout=GIT_TIMEOUT)
    if code != 0:
        return None, err
    tracked = []
    untracked = []
    ignored = []
    for line in out.splitlines():
        if line.startswith("?? "):
            untracked.append(line[3:].strip())
        elif line.startswith("!! "):
            ignored.append(line[3:].strip())
        elif line.strip():
            tracked.append(line)
    return (tracked, untracked, ignored), ""


def ignored_work(ignored):
    """The ignored paths that are not rebuildable build output.

    Only a gitignored build directory may go with its folder. Anything else that is
    ignored is somebody's file, and a path that is not plainly inside a build output
    directory is safer kept than deleted.
    """
    work = []
    for entry in ignored:
        parts = [part for part in entry.strip("/").split("/") if part]
        if not parts:
            continue
        if any(part in IGNORED_BUILD_DIRS for part in parts):
            continue
        if parts[-1] in IGNORED_BUILD_FILES:
            continue
        work.append(entry)
    return work


def dirty_detail(status):
    """The one sentence a hold gives for a folder git reports as not clean."""
    tracked, untracked, ignored = status
    work = ignored_work(ignored)
    if tracked:
        return "%d tracked file(s) edited" % len(tracked)
    if untracked:
        return "untracked: %s" % shown_list(untracked)
    return "ignored: %s" % shown_list(work)


def shown_list(paths):
    shown = ", ".join(paths[:5])
    return shown if len(paths) <= 5 else shown + " (+%d more)" % (len(paths) - 5)


def has_work(status):
    """True when a folder holds anything a removal would destroy."""
    return bool(status[0] or status[1] or ignored_work(status[2]))
