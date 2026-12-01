"""repo-tidy sweep: one repo's gated worktree, slice and branch pass, and --quick."""

from __future__ import annotations

import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tidy_core import (FETCH_TIMEOUT, FORBIDDEN, OWNERS_THAT_ALLOW_THE_SETTING,
                       RECENT_SECONDS, STALE_CLOSED_DAYS, STALE_UNMERGED_PR_DAYS, _STATE,
                       Github, base_ref, clear_deadline, commit_set, free_bytes, gh, git,
                       is_repo, local_branches, parse_worktrees, remote_branches,
                       repo_slug, set_deadline, slice_candidates, under)
from tidy_gates import (Live, audit_in_progress, dirty_detail, has_work, ignored_work,
                        recently_touched, shown_list, worktree_status)


# -- per-repo work -------------------------------------------------------


class RepoRun:
    def __init__(self, repo, opts, live):
        self.repo = Path(repo)
        self.opts = opts
        self.live = live
        self.plan = []
        self._slices = None
        self._main_path = None
        self._slice_cutoff = None
        self.result = {
            "repo": str(self.repo),
            "skipped": None,
            "base": None,
            "slug": None,
            "fetch_ok": False,
            "remote_decisions": False,
            "worktrees": {"removed": [], "held": [], "deferred": 0, "pruned": [],
                          "outside": 0},
            "slices": {"removed": [], "held": [], "deferred": 0, "pruned": []},
            "branches": {"deleted": [], "kept": [], "deferred": 0},
            "remote": {"deleted": [], "kept": [], "stale": [], "deferred": 0},
            "setting": {"before": None, "set": False, "changed": False},
            "freed_bytes": 0,
        }

    # action logging ----------------------------------------------------
    def note(self, verb, kind, target, detail):
        self.plan.append("%s %s %s (%s)" % (verb, kind, target, detail))

    def run(self):
        """The repo's whole budget. Children never outlive it."""
        set_deadline(self.opts.repo_timeout)
        try:
            return self.sweep()
        finally:
            clear_deadline()

    def sweep(self):
        before = free_bytes(self.opts.projects_root)
        result = self.result
        if not is_repo(self.repo):
            result["skipped"] = "not a repo"
            self.note("SKIP", "repo", self.repo, result["skipped"])
            return result
        # Given a linked worktree, work from the main checkout instead.
        entries = parse_worktrees(self.repo)
        if entries:
            self.repo = Path(entries[0]["path"]).resolve()
            result["repo"] = str(self.repo)
        code, out, _ = git(["-C", str(self.repo), "rev-parse", "--absolute-git-dir"])
        if code != 0:
            result["skipped"] = "git cannot read it"
            self.note("SKIP", "repo", self.repo, result["skipped"])
            return result
        if audit_in_progress(out.strip()):
            result["skipped"] = "mid-rebase or mid-merge, left alone"
            self.note("SKIP", "repo", self.repo, result["skipped"])
            return result

        self.budget = self.opts.max_remove
        base = base_ref(self.repo)
        result["base"] = base
        slug = repo_slug(self.repo)
        result["slug"] = slug

        if not slug:
            fetch_ok = False
            self.note("WARN", "repo", self.repo,
                      "no GitHub origin, fetch and remote decisions skipped")
        elif self.opts.apply:
            fetch_ok = git(["-C", str(self.repo), "fetch", "--prune", "--quiet", "origin"],
                           timeout=FETCH_TIMEOUT)[0] == 0
        else:
            code, out, _ = git(["-C", str(self.repo), "for-each-ref", "--format=%(refname)",
                                "refs/remotes/origin"])
            fetch_ok = code == 0 and bool(out.strip())
        result["fetch_ok"] = fetch_ok
        if slug and not fetch_ok:
            self.note("WARN", "repo", self.repo,
                      "fetch failed, remote-dependent decisions skipped")

        cutoff = time.time() - RECENT_SECONDS
        self._slice_cutoff = cutoff
        main_path = self.main_path(entries)
        self._main_path = main_path

        github = Github(self.repo)
        remote_ok = bool(slug) and fetch_ok and github.load()
        result["remote_decisions"] = remote_ok
        if fetch_ok and not remote_ok:
            reason = getattr(github, "error", "no GitHub slug") or "no GitHub slug"
            self.note("WARN", "repo", self.repo,
                      "gh failed (%s), remote decisions skipped" % reason)

        base_set = commit_set(self.repo, base) if base else set()
        remote_set = commit_set(self.repo, "--remotes") if fetch_ok else set()

        self.tidy_worktrees(base, base_set, remote_set, github, remote_ok, cutoff)
        # The cap is one repo's removal budget, and a repo's own worktrees come
        # first: they are the copies a chat made, so they are what --max-remove
        # defers last. Sibling folders spend whatever is left.
        self.tidy_slices(base, base_set, remote_set, github, remote_ok, cutoff,
                         main_path)
        self.tidy_local_branches(base, base_set, github, remote_ok)
        if remote_ok:
            self.tidy_remote_branches(base, base_set, github)
            if not self.opts.mine:
                self.tidy_setting(github)
        removed = (len(result["worktrees"]["removed"]) + len(result["branches"]["deleted"])
                   + len(result["remote"]["deleted"]) + len(result["slices"]["removed"]))
        # statvfs is the whole filesystem, so a dry run frees nothing and a run
        # that removed nothing reports nothing.
        if self.opts.apply and removed:
            result["freed_bytes"] = max(0, free_bytes(self.opts.projects_root) - before)
        return result

    @staticmethod
    def main_path(entries):
        return str(Path(entries[0]["path"]).resolve()) if entries else None

    def slice_rows(self):
        """This project's other folders, found once and read by both passes."""
        if self._slices is None:
            self._slices = slice_candidates(self.repo, self._main_path,
                                            self.opts.projects_root, repo_slug(self.repo))
        return self._slices

    # sibling slices ----------------------------------------------------
    def tidy_slices(self, base, base_set, remote_set, github, remote_ok, cutoff,
                    main_path):
        """Clean this project's other folders: stale registrations and old clones.

        A chat's copy belongs to the project, not to the chat that left it, so these
        are the missed cleanups a chat starting on the project finishes. The same four
        gates judge each one: a clone's own tip is what shipped or did not, and the same
        merged-PR and remote reads answer for it. --mine never reaches them.
        """
        if self.opts.mine or not main_path:
            return
        candidates = self.slice_rows()
        for row in [row for row in candidates if row["stale"]]:
            # A folder whose admin is gone cannot answer git status, so nothing here
            # can promise it holds no uncommitted work. It is named and left alone.
            self.hold_slice(row["path"], "unreadable",
                            "its git registration is gone, so git cannot check its "
                            "files; remove it by hand once you have looked")
        live = [row for row in candidates if not row["stale"]]
        if not live:
            return

        def one(row):
            return row, self.verdict_for(row, base, base_set, remote_set, github,
                                         remote_ok, cutoff)

        workers = min(8, (os.cpu_count() or 2))
        left = (getattr(_STATE, "deadline", None) or 0) - time.monotonic()
        with ThreadPoolExecutor(max_workers=workers, initializer=set_deadline,
                                initargs=(left,)) as pool:
            verdicts = list(pool.map(one, live))
        for row, verdict in verdicts:
            kind, reason = verdict
            if kind != "remove":
                self.hold_slice(row["path"], reason[0], reason[1])
                continue
            self.remove_slice(row["path"], main_path, reason[1])

    def hold_slice(self, path, reason, detail):
        self.result["slices"]["held"].append(
            {"path": path, "reason": reason, "detail": detail})
        self.note("HOLD", "slice", path, "%s: %s" % (reason, detail))

    def remove_slice(self, path, main_path, why):
        if self.budget <= 0:
            self.result["slices"]["deferred"] += 1
            self.note("DEFER", "slice", path, "over --max-remove")
            return
        if self.opts.apply:
            removed, detail = self.remove_clone(path, main_path)
            if not removed:
                self.hold_slice(path, "remove-failed", detail)
                return
        self.budget -= 1
        self.result["slices"]["removed"].append({"path": path, "why": why})
        self.note("REMOVE", "slice", path, why)

    def remove_clone(self, path, main_path):
        """rm -rf a folder this run checked, behind the same last walls."""
        target = Path(path)
        if main_path and str(target.resolve()) == str(Path(main_path).resolve()):
            return False, "refused: main checkout"
        if not under(target, self.opts.projects_root):
            return False, "refused: outside the projects root"
        if str(target.resolve()) == str(Path(self.opts.projects_root).resolve()):
            return False, "refused: that is the projects root itself"
        if str(Path.home() / FORBIDDEN) in str(target.resolve()):
            return False, "refused: vcc evidence"
        status, err = worktree_status(path)
        if status is None or has_work(status):
            return False, "changed since the scan: " + ((err or "").strip()
                                                         or dirty_detail(status))
        use = self.live.in_use(path) or recently_touched(path, self._slice_cutoff)
        if use:
            return False, "started using it since the scan: " + str(use)
        try:
            shutil.rmtree(str(target))
        except OSError as exc:
            return False, "rm -rf failed: %s" % exc
        return True, "removed"

    # worktrees ---------------------------------------------------------
    def tidy_worktrees(self, base, base_set, remote_set, github, remote_ok, cutoff):
        entries = parse_worktrees(self.repo)
        if not entries:
            return
        main_path = str(Path(entries[0]["path"]).resolve())

        candidates = entries[1:]
        if self.opts.mine:
            candidates = [e for e in candidates if e.get("branch") == self.opts.branch]
        missing = [e for e in candidates if not Path(e["path"]).exists()]
        for entry in missing:
            if self.opts.mine:
                if not under(entry["path"], self.opts.projects_root) or self.live.in_use(entry["path"]):
                    self.note("HOLD", "registration", entry["path"], "outside root or in use")
                    continue
                if self.opts.apply:
                    code, _, err = git(["-C", str(self.repo), "worktree", "remove", entry["path"]])
                    if code != 0:
                        self.note("HOLD", "registration", entry["path"], err.strip())
                        continue
            elif self.opts.apply:
                git(["-C", str(self.repo), "worktree", "prune"])
            self.result["worktrees"]["pruned"].append(entry["path"])
            self.note("PRUNE", "worktree", entry["path"], "directory is gone")

        candidates = [e for e in candidates if Path(e["path"]).exists()]
        verdicts = self.inspect_worktrees(
            candidates, base, base_set, remote_set, github, remote_ok, cutoff)

        for entry, verdict in verdicts:
            kind, reason = verdict
            path = entry["path"]
            if reason[0] == "outside":
                self.result["worktrees"]["outside"] += 1
            if kind != "remove":
                self.result["worktrees"]["held"].append(
                    {"path": path, "reason": reason[0], "detail": reason[1]})
                self.note("HOLD", "worktree", path, "%s: %s" % reason)
                continue
            if self.budget <= 0:
                self.result["worktrees"]["deferred"] += 1
                self.note("DEFER", "worktree", path, "over --max-remove")
                continue
            if not self.opts.apply:
                self.budget -= 1
                self.result["worktrees"]["removed"].append({"path": path, "why": reason[1]})
                self.note("REMOVE", "worktree", path, reason[1])
                continue
            # Last look before the destructive call: the scan above took a
            # while, and another session may have started in here since.
            status, err = worktree_status(path)
            if status is None or has_work(status):
                detail = "changed since the scan: " + ((err or "").strip()
                                                        or dirty_detail(status))
                self.result["worktrees"]["held"].append(
                    {"path": path, "reason": "wip", "detail": detail})
                self.note("HOLD", "worktree", path, "wip: " + detail)
                continue
            use = self.live.in_use(path) or recently_touched(path, cutoff)
            if use:
                detail = "started using it since the scan: " + str(use)
                self.result["worktrees"]["held"].append(
                    {"path": path, "reason": "in use", "detail": detail})
                self.note("HOLD", "worktree", path, "in use: " + detail)
                continue
            removed, detail = self.remove_worktree(path, main_path)
            if removed:
                self.budget -= 1
                self.result["worktrees"]["removed"].append({"path": path, "why": reason[1]})
                self.note("REMOVE", "worktree", path, reason[1])
            else:
                self.result["worktrees"]["held"].append(
                    {"path": path, "reason": "remove-failed", "detail": detail})
                self.note("HOLD", "worktree", path, "remove failed: " + detail)

    def inspect_worktrees(self, entries, base, base_set, remote_set, github,
                          remote_ok, cutoff):
        def one(entry):
            return entry, self.verdict_for(entry, base, base_set, remote_set,
                                           github, remote_ok, cutoff)

        workers = min(8, (os.cpu_count() or 2))
        left = (getattr(_STATE, "deadline", None) or 0) - time.monotonic()
        with ThreadPoolExecutor(max_workers=workers, initializer=set_deadline,
                                initargs=(left,)) as pool:
            return list(pool.map(one, entries))

    def verdict_for(self, entry, base, base_set, remote_set, github, remote_ok, cutoff):
        path = Path(entry["path"])
        head = entry.get("head")
        branch = entry.get("branch")
        if not under(path, self.opts.projects_root):
            return "hold", ("outside", "outside the projects root, reported only")

        status, err = worktree_status(path)
        if status is None:
            return "hold", ("unreadable", "git status failed: " + (err or "").strip())
        tracked, untracked, ignored = status
        if has_work(status):
            if tracked:
                return "hold", ("wip", "%d tracked file(s) edited" % len(tracked))
            if untracked:
                return "hold", ("scratch", "untracked: " + shown_list(untracked))
            return "hold", ("scratch", "ignored: " + shown_list(ignored_work(ignored)))

        shipped = None
        if head and head in base_set:
            shipped = "tip is in %s" % base
        elif branch and remote_ok and github.merged_tip(branch, head):
            shipped = "merged PR carries this tip"
        elif branch and remote_ok:
            pr = github.closed_pr(branch)
            age = github.age_days(pr) if pr else None
            if (pr and age is not None and age > STALE_CLOSED_DAYS
                    and (head in remote_set or pr.get("headRefOid") == head)):
                shipped = "PR closed %d days ago, commit is on the remote" % age
        if not shipped:
            if branch is None:
                return "hold", ("unshipped",
                                "detached HEAD, commit is on no remote ref")
            return "hold", ("unshipped", "no merged PR and not in %s" % (base or "base"))

        use = self.live.in_use(path)
        if use:
            return "hold", ("in use", use)
        touched = recently_touched(path, cutoff)
        if touched:
            return "hold", ("in use", "touched in the last 2 hours: %s" % touched)
        return "remove", ("shipped", shipped)

    def remove_worktree(self, path, main_path):
        target = Path(path)
        if str(target.resolve()) == main_path:
            return False, "refused: main worktree"
        if not self.is_registered(str(target)):
            return False, "refused: not a registered worktree"
        if not under(target, self.opts.projects_root):
            return False, "refused: outside the projects root"
        if str(target.resolve()) == str(Path(self.opts.projects_root).resolve()):
            return False, "refused: that is the projects root itself"
        if str(Path.home() / FORBIDDEN) in str(target.resolve()):
            return False, "refused: vcc evidence"
        git(["-C", str(self.repo), "worktree", "remove", "--force", str(target)])
        if target.exists():
            if self.is_registered(str(target)):
                return False, "git kept it registered"
            if not under(target, self.opts.projects_root):
                return False, "refused: outside the projects root"
            try:
                shutil.rmtree(str(target))
            except OSError as exc:
                return False, "rm -rf failed: %s" % exc
        if not self.opts.mine:
            git(["-C", str(self.repo), "worktree", "prune"])
        return True, "removed"

    def is_registered(self, path):
        target = str(Path(path).resolve())
        return any(str(Path(entry["path"]).resolve()) == target
                   for entry in parse_worktrees(self.repo))

    # local branches ----------------------------------------------------
    def tidy_local_branches(self, base, base_set, github, remote_ok):
        branches = local_branches(self.repo)
        if not branches:
            return
        expected = self.expected_base(base)
        removed = {str(Path(row["path"]).resolve())
                   for row in self.result["worktrees"]["removed"]}
        worktree_branches = set()
        for entry in parse_worktrees(self.repo):
            path = Path(entry["path"])
            if not path.exists():
                continue
            # A dry run has not removed anything yet, so count a worktree this
            # run plans to remove as already gone, and its branch as free.
            if str(path.resolve()) in removed:
                continue
            if entry.get("branch"):
                worktree_branches.add(entry["branch"])
        code, out, _ = git(["-C", str(self.repo), "symbolic-ref", "--short", "HEAD"])
        current = out.strip() if code == 0 else None
        remote = remote_branches(self.repo)

        for name, sha in sorted(branches.items()):
            if self.opts.mine and name != self.opts.branch:
                continue
            if name == expected:
                continue
            if name in worktree_branches or name == current:
                self.result["branches"]["kept"].append(
                    {"name": name, "reason": "in use", "detail": "checked out"})
                continue
            why = None
            if sha in base_set:
                why = "tip is in %s" % base
            elif remote_ok and github.merged_tip(name, sha):
                why = "merged PR carries this tip"
            elif remote_ok and name in github.open:
                self.result["branches"]["kept"].append(
                    {"name": name, "reason": "open PR", "detail": "PR still open"})
                self.note("KEEP", "branch", name, "open PR")
                continue
            elif remote_ok:
                pr = github.closed_pr(name)
                age = github.age_days(pr) if pr else None
                local_tip = remote.get(name, {}).get("sha")
                if pr and age is not None and age > STALE_UNMERGED_PR_DAYS and local_tip == sha:
                    why = "PR closed unmerged %d days ago, tip is on the remote" % age
                elif pr and age is not None:
                    detail = "closed-unmerged PR %d days old, under %d" % (
                        age, STALE_UNMERGED_PR_DAYS)
                    self.result["branches"]["kept"].append(
                        {"name": name, "reason": "unshipped", "detail": detail})
                    self.note("KEEP", "branch", name, detail)
                    continue
            if not why:
                ahead = git(["-C", str(self.repo), "rev-list", "--count", sha,
                             "--not", "--remotes"])
                count = ahead[1].strip() if ahead[0] == 0 else "?"
                detail = "unpushed: %s commits" % count
                self.result["branches"]["kept"].append(
                    {"name": name, "reason": "unpushed", "detail": detail})
                self.note("KEEP", "branch", name, detail)
                continue
            if self.budget <= 0:
                self.result["branches"]["deferred"] += 1
                self.note("DEFER", "branch", name, "over --max-remove")
                continue
            if self.opts.apply:
                code, _, err = git(["-C", str(self.repo), "branch", "-D", name])
                if code != 0:
                    self.result["branches"]["kept"].append(
                        {"name": name, "reason": "delete-failed", "detail": err.strip()})
                    self.note("HOLD", "branch", name, "delete failed: " + err.strip())
                    continue
            self.budget -= 1
            self.result["branches"]["deleted"].append({"name": name, "why": why})
            self.note("DELETE", "branch", name, why)

    def expected_base(self, base):
        if not base:
            return None
        return base[len("origin/"):] if base.startswith("origin/") else base

    # remote branches ---------------------------------------------------
    def tidy_remote_branches(self, base, base_set, github):
        remote = remote_branches(self.repo)
        if not remote:
            return
        default = self.expected_base(base)
        protected = github.read_protected()
        candidates = []
        for name, info in sorted(remote.items()):
            if self.opts.mine and name != self.opts.branch:
                continue
            if name == default:
                continue
            if name in github.open:
                self.result["remote"]["kept"].append(
                    {"name": name, "reason": "open PR"})
                self.note("KEEP", "remote", "origin/" + name, "open PR")
                continue
            if name in protected:
                self.result["remote"]["kept"].append(
                    {"name": name, "reason": "protected"})
                self.note("KEEP", "remote", "origin/" + name, "protected branch")
                continue
            sha = info["sha"]
            if sha in base_set:
                candidates.append((name, "tip is in %s" % base))
            elif github.merged_tip(name, sha):
                candidates.append((name, "merged PR carries this tip"))
            elif github.merged.get(name):
                self.result["remote"]["kept"].append(
                    {"name": name, "reason": "merged PR, different tip"})
                self.note("KEEP", "remote", "origin/" + name,
                          "merged PR does not carry this tip, commits after the merge")
            else:
                pr = github.closed_pr(name)
                if pr:
                    age = github.age_days(pr)
                    detail = "PR closed unmerged %s days ago" % (
                        "?" if age is None else int(age))
                    self.result["remote"]["kept"].append(
                        {"name": name, "reason": "closed PR", "detail": detail})
                    self.note("KEEP", "remote", "origin/" + name, detail)
                    continue
                age = int((time.time() - info["date"]) / 86400)
                self.result["remote"]["stale"].append({"name": name, "age_days": age})
        self.result["remote"]["stale"].sort(key=lambda row: -row["age_days"])
        for row in self.result["remote"]["stale"][:10]:
            self.note("STALE", "remote", "origin/" + row["name"],
                      "%d days old, no merged PR, left alone" % row["age_days"])
        for name, why in candidates:
            if self.budget <= 0:
                self.result["remote"]["deferred"] += 1
                self.note("DEFER", "remote", "origin/" + name, "over --max-remove")
                continue
            if self.opts.apply:
                code, _, err = git(["-C", str(self.repo), "push", "origin", "--delete", name])
                if code != 0:
                    self.result["remote"]["kept"].append(
                        {"name": name, "reason": "delete-failed", "detail": err.strip()})
                    self.note("HOLD", "remote", "origin/" + name,
                              "delete failed: " + err.strip())
                    continue
            self.budget -= 1
            self.result["remote"]["deleted"].append({"name": name, "why": why})
            self.note("DELETE", "remote", "origin/" + name, why)

    # github setting ----------------------------------------------------
    def tidy_setting(self, github):
        if not github.slug:
            return
        owner = github.slug.split("/")[0]
        if owner not in OWNERS_THAT_ALLOW_THE_SETTING:
            return
        before = github.read_setting()
        self.result["setting"]["before"] = before
        if before is None or before:
            return
        self.result["setting"]["changed"] = True
        if not self.opts.apply:
            self.note("SET", "setting", github.slug, "delete_branch_on_merge=true")
            return
        code, _, err = gh(["api", "-X", "PATCH", "repos/%s" % github.slug,
                           "-F", "delete_branch_on_merge=true"])
        if code == 0:
            self.result["setting"]["set"] = True
            self.note("SET", "setting", github.slug, "delete_branch_on_merge=true")
        else:
            self.note("HOLD", "setting", github.slug, "PATCH failed: " + err.strip())


# -- the chat's own quick check ------------------------------------------

def local_owed(repo, opts, live, merged, cutoff):
    """The cleanups this repo still owes, judged from local git alone.

    An item counts only when it is past the gates that need no network: clean, and
    neither in use nor touched in the last two hours. `merged` is every commit on
    the base branch, so naming a folder here is the local half of apply's shipped
    test: a tip on some remote branch but not in the base may still be unshipped,
    and --apply holds it. Guessing from a remote ref is what made quick report
    folders apply refused; anything local git cannot settle waits for --apply,
    which asks GitHub.
    """
    owed = []
    entries = parse_worktrees(repo)
    for entry in entries[1:]:
        path = Path(entry["path"])
        if not under(path, opts.projects_root):
            continue
        if not path.exists():
            owed.append(entry["path"])
            continue
        if entry.get("head") not in merged:
            continue
        status, _ = worktree_status(path)
        if status is None or has_work(status):
            continue
        if live.in_use(path) or recently_touched(path, cutoff):
            continue
        owed.append(entry["path"])
    return owed


def slice_owed(repo, opts, live, merged, cutoff):
    """The sibling folders of this project this repo could clean without the network.

    A folder whose git registration is gone is never named: --apply holds it as
    unreadable because git cannot check its files, so the chat has to look at it.
    """
    owed = []
    main_path = RepoRun.main_path(parse_worktrees(repo))
    if not main_path:
        return owed
    for row in slice_candidates(repo, main_path, opts.projects_root, repo_slug(repo)):
        path = Path(row["path"])
        if row["stale"]:
            continue
        if not under(path, opts.projects_root) or not path.exists():
            continue
        if row.get("head") not in merged:
            continue
        status, _ = worktree_status(path)
        if status is None or has_work(status):
            continue
        if live.in_use(path) or recently_touched(path, cutoff):
            continue
        owed.append(row["path"])
    return owed


def quick_sweep(repos, opts):
    """One TIDY line per folder --apply would remove now, unsaid when unproven."""
    live = Live([opts.projects_root] + repos)
    cutoff = time.time() - RECENT_SECONDS
    owed = []
    for repo in repos:
        entries = parse_worktrees(repo)
        repo = Path(entries[0]["path"]).resolve() if entries else repo
        base = base_ref(repo)
        merged = commit_set(repo, base) if base else set()
        owed += local_owed(repo, opts, live, merged, cutoff)
        if not opts.mine:
            owed += slice_owed(repo, opts, live, merged, cutoff)
    for path in sorted(set(owed)):
        print("TIDY %s" % path)
    if not owed:
        print("tidy: PASS")
    return 0
