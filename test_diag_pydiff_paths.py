"""--diff: line identity must not be claimed when patch and report paths may not line up."""
import contextlib
import io
import json
import unittest

import pydiff


def profile(files):
    return pydiff.parse_coverage_py_lines(json.dumps({
        "meta": {"format": 3, "version": "7.13.4", "branch_coverage": False},
        "files": {name: {"executed_lines": hit, "missing_lines": miss} for name, (hit, miss) in files.items()},
    }))


def edit(path):
    """Insert one line at the top of a file."""
    return f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -0,0 +1 @@\n+import logging\n"


def run(base, head, patch, **options):
    report = pydiff.compare_python_diff(profile(base), profile(head), pydiff.parse_git_diff(patch), **options)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        pydiff.render_python_diff(report)
    return report, out.getvalue(), pydiff.render_python_diff_html(report)


# Old line 4 is new line 5 and lost coverage; compared by equal number nothing seems lost.
BASE, HEAD = ([1, 2, 3, 4], [5]), ([1, 2, 3, 4, 6], [5])


class PathMismatch(unittest.TestCase):
    def assert_withheld(self, report, text, page, name, edited):
        self.assertEqual(report["identity_withheld"], [name])
        for key in ("existing_newly_covered", "existing_lost_coverage", "newly_excluded", "no_longer_excluded"):
            self.assertIsNone(report["summary"][key], key)
        row = next(r for r in report["files"] if r["file"] == name)
        self.assertEqual((row["status"], row["existing_lost_coverage"], row["existing_newly_covered"]),
                         ("path-mismatch", [], []))
        warning = " ".join(report["source_warnings"])
        self.assertIn(name, warning)
        self.assertIn(edited, warning)
        self.assertIn("git diff --relative", warning)
        for rendered in (text, page):
            self.assertIn("withheld for 1 file(s)", rendered)
            self.assertIn("git diff --relative", rendered)
        self.assertNotIn("Existing mapped lines: 0", text)

    def test_report_from_a_subdirectory(self):
        result = run({"shop/auth.py": BASE}, {"shop/auth.py": HEAD}, edit("backend/shop/auth.py"))
        self.assert_withheld(*result, "shop/auth.py", "backend/shop/auth.py")
        self.assertEqual((result[0]["before"], result[0]["after"]), ([4, 5], [5, 6]))

    def test_absolute_report_paths_and_flat_project(self):
        for name, edited in (("/ci/repo/shop/auth.py", "shop/auth.py"), ("auth.py", "backend/auth.py"),
                             ("shop\\auth.py", "shop/auth.py")):
            with self.subTest(name=name):
                self.assert_withheld(*run({name: BASE}, {name: HEAD}, edit(edited)), name, edited)

    def test_other_files_keep_their_results(self):
        report, text, _ = run({"shop/auth.py": BASE, "shop/z.py": ([1, 2], [])},
                              {"shop/auth.py": HEAD, "shop/z.py": ([1], [2])}, edit("backend/shop/auth.py"))
        row = next(r for r in report["files"] if r["file"] == "shop/z.py")
        self.assertEqual(row["existing_lost_coverage"], [{"old_line": 2, "new_line": 2}])
        self.assertIn("all other files: 0 newly covered, 1 lost coverage", text)

    def test_matching_paths_are_unchanged(self):
        report, text, _ = run({"shop/auth.py": BASE}, {"shop/auth.py": HEAD}, edit("shop/auth.py"))
        self.assertEqual(report["summary"]["existing_lost_coverage"], 1)
        self.assertNotIn("identity_withheld", report)
        self.assertEqual(report["source_warnings"], [])
        self.assertIn("Existing mapped lines: 1 newly covered, 1 lost coverage", text)

    def test_unrelated_edits_do_not_withhold(self):
        base, head = {"shop/auth.py": ([1, 2], [])}, {"shop/auth.py": ([1], [2])}
        added = ("diff --git a/tests/shop/auth.py b/tests/shop/auth.py\nnew file mode 100644\n"
                 "--- /dev/null\n+++ b/tests/shop/auth.py\n@@ -0,0 +1 @@\n+x = 1\n")
        for patch in (edit("docs/guide.md"), edit("tests/test_auth.py"), edit("shop/oauth.py"),
                      edit("lib/myshop/auth.py"), added):
            with self.subTest(patch=patch.split()[2]):
                report, _, _ = run(base, head, patch)
                self.assertEqual(report["summary"]["existing_lost_coverage"], 1)
                self.assertNotIn("identity_withheld", report)
                self.assertEqual(report["source_warnings"], [])

    def test_partial_root_match_does_not_prove_other_paths(self):
        base = {"shop/auth.py": ([1, 2], []), "shop/z.py": ([1], [])}
        head = {"shop/auth.py": ([1], [2]), "shop/z.py": ([1, 2], [])}
        report, _, _ = run(base, head, edit("shop/z.py") + edit("old/shop/auth.py") + edit("old/z.py"))
        self.assertIsNone(report["summary"]["existing_lost_coverage"])
        self.assertEqual(report["identity_withheld"], ["shop/auth.py"])
        self.assertEqual(len(report["source_warnings"]), 1)
        self.assertIn("old/shop/auth.py", report["source_warnings"][0])

    def test_common_or_repeated_names_are_mentioned_not_withheld(self):
        for name in ("__init__.py", "utils.py"):
            with self.subTest(name=name):
                files = {f"{folder}/{name}": ([1, 2], []) for folder in "abcde"}
                report, _, _ = run(files, {**files, f"a/{name}": ([1], [2])}, edit(name))
                self.assertEqual(report["summary"]["existing_lost_coverage"], 1)
                self.assertNotIn("identity_withheld", report)
                self.assertEqual(len(report["source_warnings"]), 1)
                self.assertIn("and 2 more", report["source_warnings"][0])


if __name__ == "__main__":
    unittest.main()
