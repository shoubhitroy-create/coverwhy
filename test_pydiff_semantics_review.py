"""Regression cases for source identity and the limits of statement attribution."""
import difflib
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from pydiff import compare_python_diff, parse_coverage_py_lines, parse_git_diff


CLI = [sys.executable, str(Path(__file__).with_name("coverwhy.py").resolve())]


def profile(files):
    return json.dumps({"meta": {"format": 3}, "files": files})


def patch(old, new):
    return "".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True),
                                        fromfile="a/demo.py", tofile="b/demo.py"))


class SourceAttributionTests(unittest.TestCase):
    def test_exclusion_leaving_only_empty_file_is_clean_input_error(self):
        data = profile({"active.py": {"executed_lines": [1], "missing_lines": []},
                        "empty.py": {"executed_lines": [], "missing_lines": []}})
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "p.json").write_text(data, encoding="utf-8")
            (root / "pr.diff").write_text("", encoding="utf-8")
            result = subprocess.run(CLI + ["p.json", "p.json", "--diff", "pr.diff",
                                           "--exclude", "active.py", "--json"],
                                    cwd=root, capture_output=True, text=True)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("no measurable executable lines", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_any_unknown_changed_line_withholds_percentage_not_counts(self):
        parsed = parse_coverage_py_lines(profile({"demo.py": {"executed_lines": [1], "missing_lines": []}}))
        result = compare_python_diff(parsed, parsed, parse_git_diff(patch("x = 0\n", "x = 1\ny = 2\n")))
        self.assertEqual(result["summary"]["changed_covered"], 1)
        self.assertEqual(result["summary"]["changed_unmapped"], 1)
        self.assertIsNone(result["summary"]["changed_line_coverage_pct"])

    def test_reject_stale_candidate_for_added_and_context_lines(self):
        base = "def f():\n    return dict(\n        count=1,\n    )\n"
        head = base.replace("count=1", "count=2")
        parsed = parse_coverage_py_lines(profile({"demo.py": {"executed_lines": [1], "missing_lines": [2]}}))
        diff = parse_git_diff(patch(base, head))
        with tempfile.TemporaryDirectory() as d:
            for stale in (head.replace("count=2,", "# unrelated revision"),
                          head.replace("def f():", "def some_other_function():")):
                with self.subTest(stale=stale):
                    Path(d, "demo.py").write_text(stale, encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "does not match patch head"):
                        compare_python_diff(parsed, parsed, diff, source_root=Path(d).resolve())

    def test_report_cannot_refer_to_lines_beyond_candidate(self):
        old, new = "x = 0\n", "x = 1\n"
        parsed = parse_coverage_py_lines(profile({"demo.py": {"executed_lines": [1, 2], "missing_lines": []}}))
        with tempfile.TemporaryDirectory() as d:
            Path(d, "demo.py").write_text(new, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "coverage extends past"):
                compare_python_diff(parsed, parsed, parse_git_diff(patch(old, new)), source_root=Path(d).resolve())

    def test_decorated_first_body_is_not_part_of_outer_definition_header(self):
        base = "def outer():\n    @decorator(\n        value='A',\n    )\n    def inner():\n        pass\n"
        head = base.replace("value='A'", "value='B'")
        parsed = parse_coverage_py_lines(profile({"demo.py": {"executed_lines": [1], "missing_lines": [2, 5, 6]}}))
        with tempfile.TemporaryDirectory() as d:
            Path(d, "demo.py").write_text(head, encoding="utf-8")
            result = compare_python_diff(parsed, parsed, parse_git_diff(patch(base, head)), source_root=Path(d).resolve())
        self.assertEqual(result["files"][0]["changed_unmapped"], [3])
        self.assertIsNone(result["summary"]["changed_line_coverage_pct"])

    @unittest.skipUnless(importlib.util.find_spec("coverage"), "requires coverage.py")
    def test_real_short_circuit_does_not_turn_unreached_call_into_covered_line(self):
        base = ('def bomb():\n    raise AssertionError("cannot be called")\n\n'
                'def f(flag):\n    return (flag and\n            bomb()\n            )\n')
        head = base.replace("            bomb()", "            (bomb() or bomb())")
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "runner.py").write_text("from demo import f\nassert f(False) is False\n", encoding="utf-8")
            for side, source in (("base", base), ("head", head)):
                (root / "demo.py").write_text(source, encoding="utf-8")
                for command in (["run", "runner.py"], ["json", "--include=demo.py", "-o", side + ".json"]):
                    subprocess.run([sys.executable, "-m", "coverage", *command], cwd=root, check=True,
                                   capture_output=True, text=True)
            (root / "pr.diff").write_text(patch(base, head), encoding="utf-8")
            result = subprocess.run(CLI + ["base.json", "head.json", "--diff", "pr.diff", "--source-root", ".", "--json"],
                                    cwd=root, check=True, capture_output=True, text=True)
            measured = json.loads((root / "head.json").read_text(encoding="utf-8"))["files"]["demo.py"]
        row = json.loads(result.stdout)["files"][0]
        self.assertIn(5, measured["executed_lines"])
        self.assertNotIn(6, measured["executed_lines"])
        self.assertEqual(row["changed_covered"], [])
        # Some coverage.py/interpreter pairs could directly identify line 6 as missed.
        self.assertIn(6, row["changed_unmapped"] + row["changed_missed"])

    def test_stale_missing_measurement_on_added_comment_or_blank_is_rejected(self):
        base = "def f():\n    return 1\n    pass\n"
        # The measured line 2 was a return, but the patch head has a comment or blank.
        data = parse_coverage_py_lines(profile({"demo.py": {"executed_lines": [1], "missing_lines": [2, 3]}}))
        for content in ("    # stale return", ""):
            head = "def f():\n" + content + "\n    pass\n"
            with self.subTest(content=content), tempfile.TemporaryDirectory() as d:
                Path(d, "demo.py").write_text(head, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, r"demo\.py:2: .*non-code"):
                    compare_python_diff(data, data, parse_git_diff(patch(base, head)), source_root=Path(d).resolve())

    def test_commentlike_string_content_and_excluded_pragma_do_not_conflict(self):
        base = 's = """text\nold\n"""\n# old\n'
        head = base.replace("old\n", "# string data\n", 1).replace("# old", "# pragma: no cover")
        data = parse_coverage_py_lines(profile({"demo.py": {
            "executed_lines": [1, 2], "missing_lines": [], "excluded_lines": [4],
        }}))
        with tempfile.TemporaryDirectory() as d:
            Path(d, "demo.py").write_text(head, encoding="utf-8")
            result = compare_python_diff(data, data, parse_git_diff(patch(base, head)), source_root=Path(d).resolve())
        self.assertEqual(result["files"][0]["changed_covered"], [2])
        self.assertEqual(result["files"][0]["changed_excluded"], [4])

    @unittest.skipUnless(importlib.util.find_spec("coverage"), "requires coverage.py")
    def test_real_report_measuring_replaced_code_cannot_cover_a_new_comment(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            src = root / "demo.py"
            old, new = "answer = 42\nother = 2\n", "# no answer now\nother = 2\n"
            def measure(side):
                for cmd in (["run", "demo.py"], ["json", "--include=demo.py", "-o", side + ".json"]):
                    subprocess.run([sys.executable, "-m", "coverage", *cmd], cwd=root, check=True,
                                   capture_output=True, text=True)
            src.write_text(old, encoding="utf-8")
            measure("old")
            src.write_text(new, encoding="utf-8")
            measure("new")
            (root / "pr.diff").write_text(patch(old, new), encoding="utf-8")
            def compare(side):
                return subprocess.run(CLI + ["old.json", side + ".json", "--diff", "pr.diff",
                                             "--source-root", ".", "--json"], cwd=root, capture_output=True, text=True, check=False)
            matched = compare("new")
            self.assertEqual(matched.returncode, 0, matched.stderr)
            self.assertEqual(json.loads(matched.stdout)["files"][0]["changed_skipped_non_code"], [1])
            stale = compare("old")
            self.assertEqual(stale.returncode, 2, stale.stdout)
            self.assertIn("demo.py:1:", stale.stderr)
            self.assertIn("non-code", stale.stderr)
