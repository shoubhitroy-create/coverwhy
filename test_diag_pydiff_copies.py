"""--diff: a copied file is new; its source's baseline must not be shown as its own."""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import pydiff


def profile(files):
    return pydiff.parse_coverage_py_lines(json.dumps({
        "meta": {"format": 3, "version": "7.13.4", "branch_coverage": False},
        "files": {name: {"executed_lines": hit, "missing_lines": miss} for name, (hit, miss) in files.items()},
    }))


def run(base, head, patch):
    return pydiff.compare_python_diff(profile(base), profile(head), pydiff.parse_git_diff(patch))


COPY = ("diff --git a/a.py b/b.py\nsimilarity index 90%\ncopy from a.py\ncopy to b.py\n"
        "--- a/a.py\n+++ b/b.py\n@@ -3,0 +4 @@\n+y = 2\n")


class CopiedFile(unittest.TestCase):
    A = ([1, 2, 3], [])

    def test_copy_has_no_baseline(self):
        report = run({"a.py": self.A}, {"a.py": self.A, "b.py": ([1, 4], [2, 3])}, COPY)
        row = report["files"][0]
        self.assertEqual((row["file"], row["status"], row["before"], row["after"], row["in_base"]),
                         ("b.py", "copied", [0, 0], [2, 4], False))
        self.assertEqual((row["changed_covered"], row["old_path"]), ([4], "a.py"))
        # Rows never claim more baseline than the report has.
        self.assertLessEqual(sum(r["before"][1] for r in report["files"]), report["before"][1])
        self.assertEqual(len(report["source_warnings"]), 1)
        self.assertIn("2 missed line(s) copied without edits", report["source_warnings"][0])

    def test_covered_copy_and_unmeasured_copy_are_quiet(self):
        covered = run({"a.py": self.A}, {"a.py": self.A, "b.py": ([1, 2, 3, 4], [])}, COPY)
        self.assertEqual(covered["source_warnings"], [])
        unmeasured = run({"a.py": self.A}, {"a.py": self.A}, COPY)
        self.assertEqual((unmeasured["disjoint_paths"], unmeasured["source_warnings"]), (False, []))

    def test_rename_still_keeps_its_baseline(self):
        report = run({"a.py": self.A}, {"b.py": ([1, 2, 4], [3])}, COPY.replace("copy ", "rename "))
        row = report["files"][0]
        self.assertEqual((row["status"], row["before"]), ("renamed", [3, 3]))
        self.assertEqual(row["existing_lost_coverage"], [{"old_line": 3, "new_line": 3}])

    def test_binary_copy_leaves_the_source_alone(self):
        patch = ("diff --git a/a.py b/b.py\nsimilarity index 90%\ncopy from a.py\ncopy to b.py\n"
                 "Binary files a/a.py and b/b.py differ\n")
        report = run({"a.py": self.A}, {"a.py": ([1, 2], [3]), "b.py": ([1], [2])}, patch)
        rows = {r["file"]: r for r in report["files"]}
        self.assertEqual((rows["b.py"]["before"], rows["b.py"]["in_base"]), ([0, 0], False))
        self.assertEqual((rows["a.py"]["status"], rows["a.py"]["before"]), ("unchanged", [3, 3]))
        self.assertEqual(report["summary"]["existing_lost_coverage"], 1)

    @unittest.skipUnless(shutil.which("git"), "requires Git")
    def test_recommended_command_reports_a_new_file(self):
        with tempfile.TemporaryDirectory() as temp:
            def git(*args):
                return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
                                       "-c", "diff.renames=copies", *args], cwd=temp,
                                      check=True, capture_output=True, text=True).stdout
            git("init", "-q")
            body = "".join(f"v{i} = {i}\n" for i in range(20))
            Path(temp, "a.py").write_text(body)
            git("add", ".")
            git("commit", "-qm", "base")
            Path(temp, "a.py").write_text(body + "z = 1\n")
            Path(temp, "b.py").write_text(body)
            git("add", ".")
            self.assertIn("copied", [e.status for e in pydiff.parse_git_diff(git("diff", "--cached"))])
            self.assertEqual([e.status for e in pydiff.parse_git_diff(git("diff", "-M", "--cached"))],
                             ["modified", "added"])


if __name__ == "__main__":
    unittest.main()
