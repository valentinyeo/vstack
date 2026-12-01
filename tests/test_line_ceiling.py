"""One repo-wide size ceiling, and valentin-mode names its required base (VSTA-378).

Every tracked source file stays at 1,000 lines or fewer. Tests and fixtures are not
sources, so they are out. A file that was already over the ceiling when the gate
landed keeps a dated, ticket-tagged exception; a new one gets none.

Also checks the two rules that were only prose until now: /valentin-mode names pstack
poteto-mode as its required base workflow, and it forwards the Multibot session id to
detached workers.

Run alone: python3 -m unittest tests.test_line_ceiling
"""

import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CEILING = 1000
EXTENSIONS = (".py", ".sh", ".mjs", ".js", ".ts")
SCRIPT_DIRS = ("scripts", "hooks", "skills", "tools")
TICKET = re.compile(r"^VSTA-\d+$")
DATED = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# Legacy files that were already over the ceiling. Each entry is (ticket, first seen).
# Remove an entry in the pull request that brings its file under the ceiling.
EXCEPTIONS = {
    "skills/hypertask-work/reconcile": ("VSTA-380", "2026-12-01"),
}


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
            "over %d lines with no exception: %s. Split the file, or add a dated "
            "ticket-tagged exception in tests/test_line_ceiling.py"
            % (CEILING, ", ".join("%s (%d)" % (name, line_count(name)) for name in unexpected)))

    def test_exceptions_are_tiny_dated_and_ticketed(self):
        self.assertLessEqual(len(EXCEPTIONS), 5, "the exception list is not tiny any more")
        for relative, (ticket, dated) in EXCEPTIONS.items():
            with self.subTest(file=relative):
                self.assertRegex(ticket, TICKET, "every exception names its ticket")
                self.assertRegex(dated, DATED, "every exception carries the date it was accepted")
                path = ROOT / relative
                self.assertTrue(path.is_file(), "%s no longer exists; drop its exception" % relative)

    def test_no_exception_survives_its_own_fix(self):
        for relative in EXCEPTIONS:
            with self.subTest(file=relative):
                self.assertGreater(
                    line_count(relative), CEILING,
                    "%s is under the ceiling now; delete its exception entry" % relative)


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
