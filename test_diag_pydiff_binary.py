"""--diff: a measured file that Git prints as binary must not vanish from the result."""
import contextlib
import io
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import pydiff

TEXT = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n"
BINARY = "diff --git a/m_pb2.py b/m_pb2.py\nindex 1..2 100644\nBinary files a/m_pb2.py and b/m_pb2.py differ\n"


def profile(files):
    return pydiff.parse_coverage_py_lines(json.dumps({
        "meta": {"format": 3, "version": "7.13.4", "branch_coverage": False},
        "files": {name: {"executed_lines": hit, "missing_lines": miss} for name, (hit, miss) in files.items()},
    }))


def run(base, head, patch):
    report = pydiff.compare_python_diff(profile(base), profile(head), pydiff.parse_git_diff(patch))
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        pydiff.render_python_diff(report)
    return report, out.getvalue(), pydiff.render_python_diff_html(report)


class BinaryEntry(unittest.TestCase):
    A = ([1], [])

    def test_modified_measured_file(self):
        report, text, page = run({"a.py": self.A, "m_pb2.py": ([1, 2], [])},
                                 {"a.py": self.A, "m_pb2.py": ([1], [2, 3])}, TEXT + BINARY)
        row = next(r for r in report["files"] if r["file"] == "m_pb2.py")
        self.assertEqual((row["status"], row["before"], row["after"]), ("binary", [2, 2], [1, 3]))
        self.assertEqual(row["existing_lost_coverage"], [])
        self.assertIsNone(report["summary"]["changed_line_coverage_pct"])
        self.assertIsNone(report["summary"]["existing_lost_coverage"])
        self.assertEqual((report["summary"]["changed_covered"], report["identity_withheld"]), (1, ["m_pb2.py"]))
        self.assertNotIn("100.00%)\nExisting", text)
        for rendered in (text, page):
            self.assertIn("m_pb2.py: the patch has no text for this measured file", rendered)

    def test_added_and_deleted_measured_file(self):
        added = BINARY.replace("index", "new file mode 100644\nindex")
        report, _, _ = run({"a.py": self.A}, {"a.py": self.A, "m_pb2.py": ([], [1])}, TEXT + added)
        self.assertIsNone(report["summary"]["changed_line_coverage_pct"])
        self.assertEqual(report["summary"]["existing_lost_coverage"], 0)
        deleted = BINARY.replace("index", "deleted file mode 100644\nindex")
        report, _, _ = run({"a.py": self.A, "m_pb2.py": self.A}, {"a.py": self.A}, TEXT + deleted)
        self.assertEqual([r["file"] for r in report["files"]], ["a.py", "m_pb2.py"])
        self.assertEqual(report["summary"]["changed_line_coverage_pct"], 100.0)
        self.assertEqual(report["source_warnings"], [])

    def test_unmeasured_binary_is_still_ignored(self):
        report, _, _ = run({"a.py": self.A}, {"a.py": self.A}, TEXT + BINARY.replace("m_pb2.py", "logo.png"))
        self.assertEqual([r["file"] for r in report["files"]], ["a.py"])
        self.assertEqual(report["summary"]["changed_line_coverage_pct"], 100.0)
        self.assertEqual((report["summary"]["existing_lost_coverage"], report["source_warnings"]), (0, []))

    def test_measured_binary_counts_as_a_path_match(self):
        docs = TEXT.replace("a.py", "guide.md")
        report, _, _ = run({"m_pb2.py": self.A}, {"m_pb2.py": self.A}, docs + BINARY)
        self.assertFalse(report["disjoint_paths"])
        report, _, _ = run({"a.py": self.A}, {"a.py": self.A}, docs)
        self.assertTrue(report["disjoint_paths"])

    @unittest.skipUnless(shutil.which("git"), "requires Git")
    def test_recommended_command_gives_text(self):
        with tempfile.TemporaryDirectory() as temp:
            def git(*args):
                return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=temp,
                                      check=True, capture_output=True, text=True).stdout
            git("init", "-q")
            Path(temp, ".gitattributes").write_text("*_pb2.py -diff\n")
            Path(temp, "m_pb2.py").write_text("A = 1\n")
            git("add", ".")
            git("commit", "-qm", "base")
            Path(temp, "m_pb2.py").write_text("A = 2\n")
            self.assertEqual(pydiff.parse_git_diff(git("diff"))[0].status, "binary")
            self.assertEqual(pydiff.parse_git_diff(git("diff", "--text"))[0].status, "modified")


if __name__ == "__main__":
    unittest.main()
