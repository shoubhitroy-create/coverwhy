"""--diff: totals that move because lines enter or leave measurement must be explained."""
import contextlib
import io
import json
import unittest

import pydiff


def profile(files, version="7.13.4", covered=None):
    entries = {}
    for name, lines in files.items():
        hit, miss = ([n for n, s in lines.items() if s == status] for status in "CM")
        entries[name] = {"executed_lines": hit, "missing_lines": miss,
                         "excluded_lines": [n for n, s in lines.items() if s == "X"]}
        if covered is not None:
            entries[name]["summary"] = {"covered_lines": covered}
    return pydiff.parse_coverage_py_lines(json.dumps(
        {"meta": {"format": 3, "version": version, "branch_coverage": False}, "files": entries}))


def run(base, head, patch=""):
    report = pydiff.compare_python_diff(base, head, pydiff.parse_git_diff(patch))
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        pydiff.render_python_diff(report)
    return report, out.getvalue(), pydiff.render_python_diff_html(report)


class Measurement(unittest.TestCase):
    def test_lines_that_leave_and_enter_are_listed(self):
        report, text, page = run(profile({"calc.py": {1: "C", 2: "C", 3: "C", 4: "C", 5: "M", 6: "C"}}),
                                 profile({"calc.py": {1: "C", 4: "C", 5: "M", 6: "C", 7: "M"}}))
        row = report["files"][0]
        self.assertEqual((row["file"], row["before"], row["after"]), ("calc.py", [5, 6], [3, 5]))
        self.assertEqual(row["no_longer_measured"], [{"old_line": 2, "new_line": 2, "status": "covered"},
                                                     {"old_line": 3, "new_line": 3, "status": "covered"}])
        self.assertEqual(row["newly_measured"], [{"old_line": 7, "new_line": 7, "status": "missed"}])
        self.assertEqual((report["summary"]["no_longer_measured"], report["summary"]["newly_measured"]), (2, 1))
        self.assertEqual(report["summary"]["existing_lost_coverage"], 0)
        for rendered in (text, page):
            self.assertIn("calc.py", rendered)
            self.assertIn("2 no longer measured (2 covered), 1 newly measured (1 missed)", rendered)
        self.assertNotIn("No file or line-level changes detected", page)

    def test_equal_totals_do_not_hide_the_exchange(self):
        report, _, _ = run(profile({"a.py": {1: "C", 2: "C"}}), profile({"a.py": {1: "C", 3: "C"}}))
        self.assertEqual([r["file"] for r in report["files"]], ["a.py"])

    def test_shifted_line_numbers(self):
        patch = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -2,0 +3,2 @@\n+x = 1\n+y = 1\n@@ -5 +6,0 @@\n-z = 1\n"
        report, _, _ = run(profile({"a.py": {1: "C", 4: "M", 5: "C", 8: "X"}}),
                           profile({"a.py": {1: "C", 2: "C", 3: "C", 4: "C", 5: "M"}}), patch)
        row = report["files"][0]
        # Old 1,2,3,4 are new 1,2,5,6; 5 was deleted; 6 and later move by one.
        self.assertEqual(row["no_longer_measured"], [{"old_line": 4, "new_line": 6, "status": "missed"},
                                                     {"old_line": 8, "new_line": 9, "status": "excluded"}])
        self.assertEqual(row["newly_measured"], [{"old_line": 2, "new_line": 2, "status": "covered"},
                                                 {"old_line": 3, "new_line": 5, "status": "missed"}])
        self.assertEqual((row["changed_covered"], row["deleted_covered"]), ([3, 4], [5]))

    def test_identical_reports_stay_clean(self):
        same = {"a.py": {1: "C", 2: "M", 3: "X"}}
        report, text, page = run(profile(same), profile(same))
        self.assertEqual(report["files"], [])
        self.assertNotIn("Lines the patch did not change", text)
        self.assertIn("No file or line-level changes detected", page)

    def test_ambiguous_legacy_lines_are_not_called_newly_measured(self):
        base = profile({"a.py": {1: "C", 2: "C", 3: "M"}}, "7.4.0", covered=1)
        report, text, _ = run(base, profile({"a.py": {2: "C", 3: "M"}}))
        self.assertEqual((report["summary"]["no_longer_measured"], report["summary"]["newly_measured"]), (0, 0))
        self.assertNotIn("Lines the patch did not change", text)


if __name__ == "__main__":
    unittest.main()
