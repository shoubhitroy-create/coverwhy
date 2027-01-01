"""Check literal source matching against a real Git patch."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from coverwhy_line_diff import compare_changed_lines


@unittest.skipUnless(shutil.which("git"), "Git required")
class CandidateBom(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.file = self.root / "sample.py"
        self.git("init", "-q")
        self.git("config", "core.autocrlf", "false")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root).decode("utf-8")

    def compare(self, initial, added, supplied):
        if initial:
            self.file.write_bytes(initial)
            self.git("add", "sample.py")
            self.git("-c", "user.name=QA", "-c", "user.email=qa@example.invalid",
                     "-c", "commit.gpgsign=false", "commit", "-qm", "base")
        self.file.write_bytes(added)
        self.git("add", "sample.py")
        patch = self.git("diff", "--cached", "--no-color", "--no-ext-diff")
        self.file.write_bytes(supplied)
        return compare_changed_lines("SF:sample.py\nDA:1,1\nDA:2,0\nend_of_record\n",
                                     "lcov", patch, source_root=self.root)

    def test_bom_added(self):
        body = "x = 1\ny = 2\n".encode("utf-8-sig")
        result = self.compare(b"", body, body)
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["coverage_percent"], "50.00")

    def test_bom_context(self):
        body = "x = 1\ny = 2\n".encode("utf-8-sig")
        result = self.compare("x = 1\n".encode("utf-8-sig"), body, body)
        self.assertEqual(result["files"][0]["uncovered"], [2])

    def test_mismatching_bom(self):
        body = "x = 1\ny = 2\n"
        with self.assertRaisesRegex(ValueError, "source does not match"):
            self.compare(b"", body.encode(), body.encode("utf-8-sig"))
