"""Ordinary changed-line mapping of physical blank lines in Python literals."""
from difflib import unified_diff
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from pydiff import FileLines, PythonLineProfile, compare_python_diff, parse_git_diff


ROOT = Path(__file__).parent
BASE = 'def covered():\n    return """first\nlast"""\ndef missed():\n    return """first\nlast"""\n'
HEAD = 'def covered():\n    return """first\n\nlast"""\n\ndef missed():\n    return """first\n  \nlast"""\n'


def patch_text():
    return "diff --git a/sample.py b/sample.py\n" + "".join(unified_diff(
        BASE.splitlines(keepends=True), HEAD.splitlines(keepends=True),
        fromfile="a/sample.py", tofile="b/sample.py",
    ))


def check_classifications(test, report):
    row = report["files"][0]
    # Lines 3 and 8 are literal data, while line 5 is genuine physical whitespace.
    test.assertEqual(row["changed_covered"], [3])
    test.assertEqual(row["changed_missed"], [8])
    test.assertEqual(row["changed_skipped_non_code"], [5])
    test.assertEqual(row["changed_unmapped"], [])
    test.assertEqual(row["multiline_mappings"], [
        {"line": 3, "mapped_to": 2, "status": "covered"},
        {"line": 8, "mapped_to": 7, "status": "missed"},
    ])
    test.assertEqual(report["summary"]["changed_line_coverage_pct"], 50.0)


class LiteralBlankLines(unittest.TestCase):
    def test_source_aware_literal_data_and_exterior_whitespace(self):
        base = PythonLineProfile({"sample.py": FileLines(frozenset({1, 2, 4}), frozenset({5}), frozenset())})
        head = PythonLineProfile({"sample.py": FileLines(frozenset({1, 2, 6}), frozenset({7}), frozenset())})
        diff = parse_git_diff(patch_text())
        self.assertEqual([line for entry in diff for hunk in entry.hunks for line, _ in hunk.added_lines],
                         [3, 5, 8])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "sample.py").write_text(HEAD, encoding="utf-8")
            check_classifications(self, compare_python_diff(base, head, diff, source_root=root))

    def test_text_only_blank_lines_are_unmapped_without_source(self):
        base = PythonLineProfile({"sample.py": FileLines(frozenset({1, 2, 4}), frozenset({5}), frozenset())})
        head = PythonLineProfile({"sample.py": FileLines(frozenset({1, 2, 6}), frozenset({7}), frozenset())})
        row = compare_python_diff(base, head, parse_git_diff(patch_text()))["files"][0]
        self.assertEqual(row["changed_unmapped"], [3, 5, 8])
        self.assertEqual(row["changed_skipped_non_code"], [])

    @unittest.skipUnless(importlib.util.find_spec("coverage"), "requires locally installed coverage.py")
    def test_native_coveragepy_cli_literal_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source = root / "sample.py"
            (root / "run_sample.py").write_text("from sample import covered\nassert covered().startswith('first')\n",
                                               encoding="utf-8")
            (root / "patch.diff").write_text(patch_text(), encoding="utf-8")
            for name, text in (("base", BASE), ("head", HEAD)):
                source.write_text(text, encoding="utf-8")
                for args in (["run", "--source=sample", "run_sample.py"],
                             ["json", "-o", name + ".json"]):
                    subprocess.run([sys.executable, "-m", "coverage", *args], cwd=root, capture_output=True,
                                   text=True, check=True)
            # Confirm native measured/absent line identities, independent of the CoverWhy mapper.
            native_base = json.loads((root / "base.json").read_text())["files"]["sample.py"]
            native_head = json.loads((root / "head.json").read_text())["files"]["sample.py"]
            self.assertEqual(native_base["executed_lines"], [1, 2, 4])
            self.assertEqual(native_base["missing_lines"], [5])
            self.assertEqual(native_head["executed_lines"], [1, 2, 6])
            self.assertEqual(native_head["missing_lines"], [7])
            completed = subprocess.run(
                [sys.executable, str(ROOT / "coverwhy.py"), "base.json", "head.json",
                 "--format", "coverage-py", "--diff", "patch.diff", "--source-root", ".", "--json"],
                cwd=root, capture_output=True, text=True, check=True,
            )
            check_classifications(self, json.loads(completed.stdout))


if __name__ == "__main__":
    unittest.main()
