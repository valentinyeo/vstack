"""Agent-facing text stays true: no dead paths, no retired words, no orphan hooks.

A chat reads CLAUDE.md, a skill or a reference and follows what it names. A path
that no longer exists, a rule that was retired, or a hook nobody runs costs a
chat a retry and hides a real gap. This test makes each of those a red check.
"""
from pathlib import Path
import re
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
RULES = ROOT / "CLAUDE.md"
README = ROOT / "README.md"
HOOKS = ROOT / "hooks"
PREFIXES = ("hooks/", "scripts/", "tests/", "skills/", "tools/", "config/",
            "docs/", "playbooks/", ".agents/", ".claude/")
PLACEHOLDERS = ("<", ">", "{", "}", "*", "$", "…", "...")
FIXTURES = "tests/fixtures/"

# A retired tool, a deleted rule file or a banned command must not survive in prose.
RETIRED = {
    "Pacer launch:": "a retired pacer-rule block",
    "skills/hypertask-triage/scripts/flow-check": "a deleted triage script",
    "skills/unblock/learned.md": "a deleted decision file",
    "host-disk-sweep": "a retired cleanup tool",
    "tmp-cleanup": "a retired cleanup tool",
}
SCOPED_RETIRED = {
    ".claude/skills/verify-vstack/": ("ANTHROPIC_API_KEY",
                                      "a paid key a verification dry run never needs"),
    "README.md": ("gh pr view", "a GraphQL PR read; use cached REST"),
}


def tracked(pattern):
    """Every tracked file matching the pattern, as repo-relative posix paths."""
    result = subprocess.run(["git", "ls-files", "-z", pattern], cwd=ROOT,
                            capture_output=True, text=True, check=True)
    return [name for name in result.stdout.split("\0") if name]


def code_spans(text):
    """Repo paths a line names in inline code, outside fenced blocks."""
    found = []
    fence = None
    for number, line in enumerate(text.splitlines(), 1):
        marker = re.match(r"^\s*(`{3,}|~{3,})", line)
        if marker:
            token = marker.group(1)[0]
            fence = None if fence == token else token
            continue
        if fence is not None:
            continue
        for span in re.findall(r"`([^`\n]+)`", line):
            parts = span.split()
            path = parts[0].strip("\"'") if parts else ""
            if not path.startswith(PREFIXES):
                continue
            if any(token in path for token in PLACEHOLDERS):
                continue
            found.append((number, path))
    return found


def rule_table(text):
    """The Rule table section alone, so Working here prose stays out of the path check."""
    lines = text.splitlines()
    try:
        start = next(i for i, line in enumerate(lines) if line.strip() == "## Rule table")
    except StopIteration:
        return ""
    body = []
    for line in lines[start + 1:]:
        if line.startswith("## "):
            break
        body.append(line)
    return "\n".join(body)


class WorkerBriefs(unittest.TestCase):
    def test_gitignore_keeps_worker_briefs_out_of_git(self):
        ignored = subprocess.run(["git", "check-ignore", "-q", "brief.txt"],
                                 cwd=ROOT, check=False)
        self.assertEqual(ignored.returncode, 0, "brief.txt is not in .gitignore")

    def test_no_worker_brief_is_tracked(self):
        tracked_briefs = [name for name in tracked("*") if name.endswith("brief.txt")]
        self.assertEqual(tracked_briefs, [], "a worker brief.txt must never be committed")


class RuleTablePaths(unittest.TestCase):
    def test_every_python_hook_is_registered_in_the_rule_table(self):
        table = rule_table(RULES.read_text())
        registered = {path for _, path in code_spans(table)}
        hooks = sorted(path.relative_to(ROOT).as_posix() for path in HOOKS.rglob("*.py")
                       if path.name != "run-hook")
        self.assertTrue(hooks, "hooks/ ships no Python hook")
        missing = [path for path in hooks if path not in registered]
        self.assertEqual(missing, [], "Python hooks missing from CLAUDE.md Rule table")

    def test_every_backticked_path_in_the_rule_table_exists(self):
        table = rule_table(RULES.read_text())
        self.assertTrue(table.strip(), "CLAUDE.md has no Rule table")
        missing = [f"CLAUDE.md:{number}: {path}" for number, path in code_spans(table)
                   if not (ROOT / path).exists()]
        self.assertEqual(missing, [], "the Rule table names a path that is gone")


class RetiredWords(unittest.TestCase):
    def test_no_retired_tool_or_rule_survives_in_tracked_markdown(self):
        problems = []
        for name in tracked("*.md"):
            if name.startswith(FIXTURES):
                continue
            text = (ROOT / name).read_text(encoding="utf-8", errors="replace")
            for token, why in RETIRED.items():
                for number, line in enumerate(text.splitlines(), 1):
                    if token in line:
                        problems.append(f"{name}:{number}: {token} is {why}")
        self.assertEqual(problems, [], "\n".join(problems))

    def test_a_scoped_doc_names_no_retired_token(self):
        problems = []
        for prefix, (token, why) in SCOPED_RETIRED.items():
            for name in tracked("*.md"):
                if not name.startswith(prefix):
                    continue
                text = (ROOT / name).read_text(encoding="utf-8", errors="replace")
                for number, line in enumerate(text.splitlines(), 1):
                    if token in line:
                        problems.append(f"{name}:{number}: {token} is {why}")
        self.assertEqual(problems, [], "\n".join(problems))


class HookInventory(unittest.TestCase):
    def test_every_hook_runs_its_own_self_test_or_is_imported(self):
        hooks = sorted(path for path in HOOKS.glob("*.py"))
        self.assertTrue(hooks, "hooks/ ships no Python hook")
        sources = {path: path.read_text(encoding="utf-8", errors="replace") for path in hooks}
        orphaned = []
        for path, text in sources.items():
            if "--self-test" in text:
                continue
            imported = any(other != path and path.stem in body
                           for other, body in sources.items())
            if not imported:
                orphaned.append(path.name)
        self.assertEqual(orphaned, [], "these hooks run no self-test and nothing imports them")


if __name__ == "__main__":
    unittest.main()
