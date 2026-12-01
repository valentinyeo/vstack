#!/usr/bin/env python3
"""The gh wrapper's budget line points at two files that must exist (VSTA-382).

`/usr/bin/gh` writes `Rules: ~/.local/share/vstack/tools/gh-wrapper/USING-GITHUB.md` and
`Next: ~/.local/share/vstack/tools/gh-wrapper/wait-checks <repo> <pr>` into every budget
warning and refusal. `install` links that folder from this repo, so a prune here leaves a chat
pointing at nothing. These tests hold the paths, the file contents and the helper's syntax.
"""
import os
import stat
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WRAPPER = ROOT / "tools" / "gh-wrapper"
USING_GITHUB = WRAPPER / "USING-GITHUB.md"
WAIT_CHECKS = WRAPPER / "wait-checks"

INSTALLED = "~/.local/share/vstack/tools/gh-wrapper"


class BudgetGuidanceTests(unittest.TestCase):
    def read(self, path):
        self.assertTrue(path.is_file(), "%s is missing; %s in a budget warning would point at nothing"
                        % (path, INSTALLED))
        return path.read_text(encoding="utf-8")

    def test_using_github_rules_exist_and_are_not_empty(self):
        text = self.read(USING_GITHUB)
        self.assertTrue(text.strip(), "USING-GITHUB.md is empty")
        self.assertFalse(text.startswith("---"), "USING-GITHUB.md is a note, not a skill: no frontmatter")

    def test_rules_describe_the_budget_lines_the_wrapper_enforces(self):
        text = self.read(USING_GITHUB)
        for fact in ("~/.local/share/vstack/tools/gh-wrapper/wait-checks", "gh budget", "exit 75"):
            self.assertIn(fact, text, "USING-GITHUB.md does not mention %s" % fact)

    def test_wait_checks_is_executable_and_parses(self):
        self.assertTrue(WAIT_CHECKS.is_file(), "%s is missing" % WAIT_CHECKS)
        mode = WAIT_CHECKS.stat().st_mode
        self.assertTrue(mode & stat.S_IXUSR, "%s is not executable" % WAIT_CHECKS)
        self.assertTrue(WAIT_CHECKS.read_text(encoding="utf-8").startswith("#!"), "no shebang")

    def test_wait_checks_compiles(self):
        """Compile in a subprocess so no bytecode lands beside the tracked helper."""
        result = subprocess.run(
            ["python3", "-c",
             "import py_compile,sys,tempfile,os;"
             "d=tempfile.mkdtemp();"
             "py_compile.compile(sys.argv[1], cfile=os.path.join(d,'t.pyc'), doraise=True)",
             str(WAIT_CHECKS)],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_no_bytecode_left_in_the_wrapper_folder(self):
        stray = sorted(p.name for p in WRAPPER.iterdir() if p.name == "__pycache__")
        self.assertEqual(stray, [], "tools/gh-wrapper must hold source only")

    def test_install_links_both_paths_where_the_wrapper_looks(self):
        text = (ROOT / "install").read_text(encoding="utf-8")
        for line in ('link_one wait-checks "$ROOT/tools/gh-wrapper/wait-checks" "$SHARE/tools/gh-wrapper"',
                     'link_one USING-GITHUB.md "$ROOT/tools/gh-wrapper/USING-GITHUB.md" "$SHARE/tools/gh-wrapper"'):
            self.assertIn(line, text, "install no longer links %s" % INSTALLED)


if __name__ == "__main__":
    unittest.main()
