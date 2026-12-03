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
import types
import unittest
from unittest.mock import patch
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
        self.assertIn('SHARE=${VSTACK_DIR:-$HOME/.local/share/vstack}', text)
        self.assertIn('ln -sfn "$ROOT" "$SHARE"', text,
                      "install no longer exposes %s via the shared checkout link" % INSTALLED)


class WaitChecksEnvironment(unittest.TestCase):
    def load_helper(self):
        module = types.ModuleType('wait_checks')
        exec(compile(WAIT_CHECKS.read_text(), str(WAIT_CHECKS), 'exec'), module.__dict__)
        return module

    def test_default_gh_ignores_gh_real_and_keeps_explicit_test_override(self):
        for override, expected in ((None, 'gh'), ('', 'gh'), ('/tmp/fake-gh', '/tmp/fake-gh')):
            env = {'GH_REAL': '/usr/bin/gh.real'}
            if override is not None:
                env['GH_WAIT_CHECKS_GH'] = override
            with self.subTest(override=override), patch.dict(os.environ, env, clear=True):
                module = self.load_helper()
                with patch.object(module.subprocess, 'run') as run:
                    run.return_value = subprocess.CompletedProcess([], 0, 'passed', '')
                    self.assertEqual(module.read_once('o/r', '12'), (0, 'passed', ''))
                self.assertEqual(run.call_args.args[0][0], expected)

    def test_budget_name_defaults_to_multibot_and_preserves_explicit_name(self):
        cases = (({'MULTIBOT_SESSION_ID': '12345678-abcdef'}, 'mb-12345678'),
                 ({'MULTIBOT_SESSION_ID': 'short'}, 'mb-short'),
                 ({'MULTIBOT_SESSION_ID': '12345678', 'HT_SESSION_NAME': 'owner'}, 'owner'),
                 ({}, None))
        for env, expected in cases:
            with self.subTest(env=env), patch.dict(os.environ, env, clear=True):
                module = self.load_helper()
                with patch.object(module.subprocess, 'run') as run:
                    run.return_value = subprocess.CompletedProcess([], 0, '', '')
                    module.read_once('o/r', '12')
                child_env = run.call_args.kwargs['env']
                self.assertEqual(child_env.get('HT_SESSION_NAME'), expected)
                self.assertEqual(dict(os.environ), env, 'helper must not mutate its parent environment')


if __name__ == "__main__":
    unittest.main()
