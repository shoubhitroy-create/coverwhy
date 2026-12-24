"""Regression for legacy coverage.py reports with unidentifiable executed statements."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from pydiff import compare_python_diff, parse_coverage_py_lines, parse_git_diff


def legacy_report(path="demo.py"):
    # coverage.py <7.13.1 can include a non-statement in executed_lines.
    # Only the exact covered count is known; the report cannot identify which
    # of the two raw executed lines is a measurable statement.
    return parse_coverage_py_lines(json.dumps({
        "meta": {"format": 3, "version": "7.12.0"},
        "files": {path: {
            "executed_lines": [1, 2],
            "missing_lines": [3],
            "excluded_lines": [],
            "summary": {"covered_lines": 1, "num_statements": 2, "missing_lines": 1},
        }},
    }))


class LegacyLineIdentity(unittest.TestCase):
    def test_changed_unidentifiable_line_is_not_falsely_covered(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            source = root / "demo.py"
            source.write_text('"""old documentation"""\ndef f():\n    raise RuntimeError\n')
            subprocess.run(["git", "add", "demo.py"], cwd=root, check=True)
            subprocess.run(["git", "-c", "user.name=Fixture", "-c",
                            "user.email=fixture@example.invalid", "commit", "-qm", "base"],
                           cwd=root, check=True)
            source.write_text('"""new documentation"""\ndef f():\n    raise RuntimeError\n')
            raw = subprocess.check_output(["git", "diff", "HEAD", "--", "demo.py"],
                                          cwd=root, text=True)
            # The same report count can describe both revisions. A line in the
            # legacy executed set is not proof it is an executed statement.
            parsed = legacy_report()
            report = compare_python_diff(parsed, parsed, parse_git_diff(raw), source_root=root)
            row = report["files"][0]
            self.assertEqual(report["before"], [1, 2])
            self.assertEqual(report["after"], [1, 2])
            self.assertIsNone(report["summary"]["changed_line_coverage_pct"])
            self.assertEqual(row["before"], [1, 2])
            self.assertEqual(row["after"], [1, 2])
            self.assertEqual(row["changed_covered"], [])
            self.assertEqual(row["changed_unmapped"], [1])
            self.assertEqual(row["deleted_covered"], [])

    def test_legacy_count_survives_path_normalization_and_unknown_transition(self):
        legacy = legacy_report("./demo.py")
        modern = parse_coverage_py_lines(json.dumps({
            "meta": {"format": 3, "version": "7.18.0"},
            "files": {"demo.py": {"executed_lines": [2], "missing_lines": [1, 3]}},
        }))
        result = compare_python_diff(legacy, modern, [])
        self.assertEqual(result["before"], [1, 2])
        self.assertEqual(result["after"], [1, 3])
        self.assertEqual(result["summary"]["existing_newly_covered"], 0)
        self.assertEqual(result["summary"]["existing_lost_coverage"], 0)
        self.assertEqual(result["files"][0]["before"], [1, 2])
        self.assertEqual(result["files"][0]["after"], [1, 3])

    def test_multiline_mapping_cannot_recredit_ambiguous_executed_line(self):
        raw = (
            "diff --git a/demo.py b/demo.py\n--- a/demo.py\n+++ b/demo.py\n"
            "@@ -2 +2 @@\n-old\n+new\n"
        )
        parsed = parse_coverage_py_lines(json.dumps({
            "meta": {"format": 3, "version": "7.12.0"},
            "files": {"demo.py": {
                "executed_lines": [1, 4], "missing_lines": [5],
                "summary": {"covered_lines": 1, "num_statements": 2},
            }},
        }))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "demo.py").write_text('\"\"\"doc\nnew\n\"\"\"\ndef f():\n    return 1\n')
            result = compare_python_diff(parsed, parsed, parse_git_diff(raw), source_root=root)
        self.assertEqual(result["files"][0]["changed_unmapped"], [2])
        self.assertEqual(result["files"][0]["multiline_mappings"], [])
        self.assertIsNone(result["summary"]["changed_line_coverage_pct"])

    def test_known_missed_line_remains_measurable(self):
        raw = (
            "diff --git a/demo.py b/demo.py\n--- a/demo.py\n+++ b/demo.py\n"
            "@@ -3 +3 @@\n-raise RuntimeError\n+raise ValueError\n"
        )
        parsed = legacy_report()
        result = compare_python_diff(parsed, parsed, parse_git_diff(raw))
        self.assertEqual(result["files"][0]["changed_missed"], [3])
        self.assertEqual(result["summary"]["changed_line_coverage_pct"], 0.0)


if __name__ == "__main__":
    unittest.main()
