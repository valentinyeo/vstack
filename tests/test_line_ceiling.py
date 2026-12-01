"""One repo-wide size ceiling, and valentin-mode names its required base (VSTA-378).

Every tracked source file stays at 1,000 lines or fewer. Tests and fixtures are not
sources, so they are out. No source file has an exception.

Also checks the two rules that were only prose until now: /valentin-mode names pstack
poteto-mode as its required base workflow, and it forwards the Multibot session id to
detached workers.

Run alone: python3 -m unittest tests.test_line_ceiling
"""

import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CEILING = 1000
EXTENSIONS = (".py", ".sh", ".mjs", ".js", ".ts")
SCRIPT_DIRS = ("scripts", "hooks", "skills", "tools")
EXCEPTIONS = {}


def tracked_files(root=ROOT):
    """Every tracked path with its git mode, so a missing exec bit cannot hide a script."""
    result = subprocess.run(["git", "-C", str(root), "ls-files", "-s", "-z"],
                            capture_output=True, text=True, check=True)
    for entry in result.stdout.split("\0"):
        if not entry.strip():
            continue
        mode, _sha, _stage, relative = entry.split(maxsplit=3)
        yield mode, relative.lstrip("\t")


def is_source(relative, mode):
    if relative.startswith("tests/"):
        return False
    if relative.endswith(EXTENSIONS):
        return True
    if mode != "100755" or "." in Path(relative).name:
        return False
    return relative.split("/", 1)[0] in SCRIPT_DIRS


def line_count(relative):
    return len((ROOT / relative).read_text().splitlines())


@unittest.skipUnless((ROOT / ".git").exists(), "needs a git checkout to list tracked files")
class TestCeiling(unittest.TestCase):
    def sources(self):
        return [relative for mode, relative in tracked_files() if is_source(relative, mode)]

    def test_source_files_stay_at_or_under_the_ceiling(self):
        over = [relative for relative in self.sources() if line_count(relative) > CEILING]
        unexpected = [relative for relative in over if relative not in EXCEPTIONS]
        self.assertEqual(
            unexpected, [],
            "over %d lines: %s. Split the file; no source has an exception"
            % (CEILING, ", ".join("%s (%d)" % (name, line_count(name)) for name in unexpected)))

    def test_exceptions_are_empty(self):
        self.assertEqual(EXCEPTIONS, {}, "every source must stay under the ceiling")


class TestValentinModeMandate(unittest.TestCase):
    def test_skill_mandates_poteto_mode_and_session_id_forwarding(self):
        body = (ROOT / "skills/valentin-mode/SKILL.md").read_text()
        for marker in (
                "MUST read and follow pstack `poteto-mode`",
                "poteto-mode",
                "--setenv=\"MULTIBOT_SESSION_ID=$MULTIBOT_SESSION_ID\"",
                "env -u MULTIBOT_SESSION_ID",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, body)

    def test_startup_instruction_mandates_poteto_mode(self):
        hook = (ROOT / "hooks/harness-start.py").read_text()
        self.assertIn("poteto-mode", hook)
        self.assertIn("before your first reply", hook)


if __name__ == "__main__":
    unittest.main()
