"""Changed-line and branch evidence may not read linked/private source paths."""
import json
import os
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest

from coverwhy_line_diff import compare_changed_lines
from coverwhy_branch_diff import compare_changed_branches, evaluate_changed_branch_threshold

PATCH = "diff --git a/a.js b/a.js\n--- a/a.js\n+++ b/a.js\n@@ -1 +1,2 @@\n old\n+new\n"
REPORT = "SF:a.js\nDA:1,1\nDA:2,1\nLF:2\nLH:2\nBRDA:2,0,0,1\nBRDA:2,0,1,0\nBRF:2\nBRH:1\nend_of_record\n"


class ProtectedSourceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "repo"
        self.root.mkdir()
        self.source = self.root / "a.js"
        self.source.write_bytes(b"old\nnew\n")
        self.outside = self.base / "outside.js"
        self.outside.write_bytes(b"old\nnew\n")

    def read_both(self, root):
        return (compare_changed_lines(REPORT, "lcov", PATCH, source_root=root),
                compare_changed_branches(REPORT, "lcov", PATCH, source_root=root))

    def assert_denied(self, root):
        line, branch = self.read_both(root)
        for result in (line, branch):
            self.assertEqual(result["status"], "inconclusive")
            self.assertFalse(result["source_verified"])
        # The low-level line adapter preserves its observed-subset percentage;
        # the public CLI and branch adapter suppress incomplete headline scores.
        self.assertIsNone(branch["coverage_percent"])
        self.assertEqual(evaluate_changed_branch_threshold(branch, "0"), "inconclusive")
        report_file, patch_file = self.base/"report.info", self.base/"changes.diff"
        report_file.write_text(REPORT, encoding="utf-8")
        patch_file.write_text(PATCH, encoding="utf-8")
        proc = subprocess.run([sys.executable, str(Path(__file__).with_name("coverwhy.py")),
                               str(report_file), str(report_file), "--format", "lcov",
                               "--diff", str(patch_file), "--source-root", str(root),
                               "--min-changed-coverage", "0", "--json"], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertFalse(data["changed_line_gate"]["complete"])
        self.assertIsNone(data["changed_line_evidence"]["coverage_percent"])

    def test_regular_and_crlf(self):
        for raw in (b"old\nnew\n", b"old\r\nnew\r\n"):
            self.source.write_bytes(raw)
            for result in self.read_both(self.root):
                self.assertEqual(result["status"], "complete")
                self.assertTrue(result["source_verified"])

    def test_hardlink_to_outside_source_refused(self):
        self.source.unlink()
        try:
            os.link(self.outside, self.source)
        except (OSError, NotImplementedError):
            self.skipTest("hardlinks unavailable")
        self.assert_denied(self.root)

    def test_symlink_to_outside_source_refused(self):
        self.source.unlink()
        try:
            self.source.symlink_to(self.outside)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        self.assert_denied(self.root)

    def test_symlinked_root_or_ancestor_refused(self):
        alias = self.base / "alias"
        try:
            alias.symlink_to(self.root, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("directory symlinks unavailable")
        self.assert_denied(alias)
        sub = self.root / "sub"
        sub.mkdir()
        (sub/"a.js").write_bytes(b"old\nnew\n")
        self.assert_denied(alias/"sub")

    def test_private_source_root_refused(self):
        private = self.base / ".ssh"
        private.mkdir()
        (private/"a.js").write_bytes(b"old\nnew\n")
        self.assert_denied(private)

    def test_missing_source_refused(self):
        self.source.unlink()
        self.assert_denied(self.root)

    def test_hard_coordinate_mismatch_still_rejected(self):
        self.source.write_bytes(b"old\nwrong\n")
        for compare in (compare_changed_lines, compare_changed_branches):
            with self.assertRaisesRegex(ValueError, "source does not match"):
                compare(REPORT, "lcov", PATCH, source_root=self.root)
