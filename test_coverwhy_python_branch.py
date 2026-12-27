"""Native coverage.py JSON branch arcs and fail-closed controls."""
import copy
import json
from pathlib import Path
import unittest

from coverwhy_branch_diff import compare_changed_branches, evaluate_changed_branch_threshold
from coverwhy import parse_coverage_py_json

FIX = Path(__file__).parent / "examples/branch-line-adapters"


class PythonBranchTests(unittest.TestCase):
    def setUp(self):
        self.raw = json.loads((FIX / "head.json").read_bytes())
        self.patch = (FIX / "patch.diff").read_text()

    def compare(self, data=None, **kw):
        return compare_changed_branches(json.dumps(self.raw if data is None else data),
                                        "coverage-py", self.patch, source_root=FIX, **kw)

    def test_native_explicit_arc_projection(self):
        report = self.compare()
        self.assertEqual(report["status"], "complete")
        self.assertEqual(report["counts"], dict(covered=1, missed=1, branchless_lines=1,
                                                unmeasured_lines=0, unknown_lines=0, opaque_files=0))
        self.assertEqual(report["files"][0]["branches"], [dict(line=2, covered=1, missed=1)])
        self.assertEqual(report["coverage_percent"], "50.00")
        self.assertEqual(evaluate_changed_branch_threshold(report, "50"), "passed")
        self.assertEqual(evaluate_changed_branch_threshold(report, "50.00001"), "failed")

    def test_native_negative_exit(self):
        root = FIX / "python-exits"
        raw = (root / "report.json").read_bytes()
        self.assertIn([4, -1], json.loads(raw)["files"]["app.py"]["missing_branches"])
        report = compare_changed_branches(raw, "coverage-py", (root/"patch.diff").read_text(), source_root=root)
        self.assertEqual(report["files"][0]["branches"], [dict(line=4, covered=0, missed=2)])
        self.assertEqual(report["status"], "complete")
        self.assertEqual(report["counts"]["branchless_lines"], 2)

    def test_disabled_missing_metadata_or_fields_unknown(self):
        for mode in ("disabled", "missing-meta", "missing-list", "missing-file-count", "missing-root-count", "missing-excluded"):
            with self.subTest(mode=mode):
                raw = copy.deepcopy(self.raw)
                entry = raw["files"]["app.py"]
                if mode == "disabled":
                    raw["meta"]["branch_coverage"] = False
                elif mode == "missing-meta":
                    del raw["meta"]["branch_coverage"]
                elif mode == "missing-list":
                    del entry["executed_branches"]
                elif mode == "missing-excluded":
                    del entry["excluded_lines"]
                else:
                    del (entry["summary"] if mode == "missing-file-count" else raw["totals"])["num_branches"]
                report = self.compare(raw)
                self.assertEqual(report["status"], "inconclusive")
                self.assertEqual(report["counts"]["unknown_lines"], 2)
                self.assertIsNone(report["coverage_percent"])
                self.assertEqual(evaluate_changed_branch_threshold(report, "0"), "inconclusive")

    def test_exact_counts_and_contradiction(self):
        for target, field in (("file", "covered_branches"), ("root", "missing_branches"), ("file", "num_branches")):
            raw = copy.deepcopy(self.raw)
            (raw["files"]["app.py"]["summary"] if target == "file" else raw["totals"])[field] += 1
            self.assertEqual(self.compare(raw)["status"], "inconclusive")
        self.raw["files"]["app.py"]["executed_branches"] = [[2, 4]]
        self.raw["files"]["app.py"]["missing_branches"] = [[2, 3]]
        self.assertEqual(self.compare()["status"], "inconclusive")

    def test_malformed_and_duplicate_arc_controls(self):
        for invalid in ([[2, 3], [2, 3]], [[2, 4]], [[0, 3]], [[-2, 3]], [[2, 0]],
                        [[True, 3]], [[2, "3"]], [[2, 3, 4]], "text"):
            raw = copy.deepcopy(self.raw)
            raw["files"]["app.py"]["executed_branches"] = invalid
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.compare(raw)

    def test_positive_destination_source_coordinate(self):
        self.raw["files"]["app.py"]["missing_branches"] = [[2, 999]]
        with self.assertRaisesRegex(ValueError, "reported line numbers exceed"):
            self.compare()

    def test_negative_exit_absolute_coordinate(self):
        self.raw["files"]["app.py"]["missing_branches"] = [[2, -999]]
        with self.assertRaisesRegex(ValueError, "reported line numbers exceed"):
            self.compare()

    def test_explicit_no_branches_na_without_false_pass(self):
        for report in (self.raw["files"]["app.py"], self.raw):
            summary = report.get("summary", report.get("totals"))
            summary.update(num_branches=0, covered_branches=0, missing_branches=0)
        self.raw["files"]["app.py"].update(executed_branches=[], missing_branches=[])
        report = self.compare()
        self.assertEqual(report["status"], "no_measured_changed_branches")
        self.assertEqual(report["counts"]["branchless_lines"], 2)
        self.assertIsNone(report["coverage_percent"])
        self.assertEqual(evaluate_changed_branch_threshold(report, "0"), "inconclusive")

    def test_no_source_no_gate(self):
        report = compare_changed_branches(json.dumps(self.raw), "coverage-py", self.patch)
        self.assertEqual(report["status"], "inconclusive")
        self.assertIsNone(report["coverage_percent"])

    def test_branchless_or_unknown_excluded_is_not_inferred(self):
        self.raw["files"]["app.py"]["executed_branches"] = [[3, -1]]
        self.raw["files"]["app.py"]["missing_branches"] = [[3, 2]]
        # The report can have a branch on a different changed line, with identity.
        report = self.compare()
        self.assertEqual(report["counts"]["branchless_lines"], 1)
        self.assertEqual(report["files"][0]["branches"][0]["line"], 3)

    def test_nested_function_and_class_arc_summaries_not_summed(self):
        report = self.compare()
        self.assertEqual(report["counts"]["covered"] + report["counts"]["missed"], 2)

    def test_original_line_parser_unchanged_even_if_branch_metadata_is_bad(self):
        original = parse_coverage_py_json(json.dumps(self.raw))
        self.raw["files"]["app.py"]["executed_branches"] = "bad"
        result = parse_coverage_py_json(json.dumps(self.raw))
        self.assertEqual(original, result)
        with self.assertRaises(ValueError):
            self.compare()
