"""Observed record diagnostics for retained native pytest subtest reports."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import testhealth

ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / "tests" / "fixtures" / "junit"


class CountMismatchDiagnostic(unittest.TestCase):
    def cli(self, *args):
        return subprocess.run([sys.executable, str(ROOT / "testhealth.py"), *map(str, args)],
                              capture_output=True, text=True, timeout=10)

    def subtests(self, *args):
        return self.cli(FIXTURES / "pytest-subtests.base.junit",
                        FIXTURES / "pytest-subtests.head.junit", *args)

    def test_default_strict_mode_still_rejects_mismatch(self):
        result = self.subtests("--comparable", "--fail-on-regression", "--json")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("aggregate tests inconsistent", result.stderr)

    def test_native_pytest_subtests_observed_failure_and_count_evidence(self):
        result = self.subtests("--explain-count-mismatch", "--comparable",
                               "--fail-on-regression", "--json")
        self.assertEqual(result.returncode, 2, result.stderr)
        data = json.loads(result.stdout)
        self.assertTrue(data["scope"]["count_mismatch_diagnostic"])
        self.assertEqual(data["scope"]["matched_identities"], 2)
        self.assertEqual({k: v for k, v in data["change_counts"].items() if v},
                         {"regression": 1, "unchanged": 1})
        self.assertEqual(data["changes"][0]["identity"]["name"], "test_s")
        for label in ("baseline", "candidate"):
            self.assertEqual(data[label]["records"], 2)
            self.assertEqual(data[label]["summary_mismatches"], 1)
            self.assertEqual(data[label]["test_total_mismatch_examples"],
                             [{"container": "testsuite", "declared_tests": 5, "recorded_tests": 2}])
        self.assertIn("previously passing test regressed", data["decision"]["messages"])

    def test_incomplete_diagnostic_no_gate_still_exits_two_with_text(self):
        result = self.subtests("--explain-count-mismatch", "--comparable")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("5 declared tests, 2 recorded", result.stdout)
        self.assertIn("observed changes only", result.stdout)

    def test_even_unchanged_incomplete_reports_have_no_full_comparison(self):
        path = FIXTURES / "pytest-subtests.base.junit"
        result = self.cli(path, path, "--explain-count-mismatch", "--comparable",
                          "--fail-on-skip", "--json")
        self.assertEqual(result.returncode, 2, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["change_counts"]["unchanged"], 2)
        self.assertTrue(data["scope"]["gate_uncertainty"])

    def test_complete_native_reports_keep_matching_gate_result(self):
        pair = [FIXTURES / f"pytest.{side}.junit" for side in ("base", "head")]
        ordinary = self.cli(*pair, "--comparable", "--fail-on-regression", "--json")
        diagnostic = self.cli(*pair, "--comparable", "--fail-on-regression",
                              "--explain-count-mismatch", "--json")
        self.assertEqual((ordinary.returncode, diagnostic.returncode), (1, 1))
        left, right = map(json.loads, (ordinary.stdout, diagnostic.stdout))
        self.assertTrue(right["scope"].pop("count_mismatch_diagnostic"))
        self.assertEqual(left, right)

    def test_nested_container_totals_are_separate_not_added(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "report.xml"
            path.write_text('<testsuites tests="5"><testsuite name="S" tests="5">'
                            '<testcase classname="C" name="t"/></testsuite></testsuites>',
                            encoding="utf-8")
            parsed = testhealth.read_report(path, strict_totals=False)
            data = testhealth.compare_reports(parsed, parsed, comparable=True, explain_count_mismatch=True)
            self.assertEqual(data["baseline"]["records"], 1)
            self.assertEqual(data["baseline"]["summary_mismatches"], 2)
            self.assertEqual(data["baseline"]["test_total_mismatch_examples"], [
                {"container": "testsuite", "declared_tests": 5, "recorded_tests": 1},
                {"container": "testsuites", "declared_tests": 5, "recorded_tests": 1},
            ])
            self.assertEqual(testhealth.gate_result(data, fail_on_regression=True)[0], 2)

    def test_count_difference_examples_are_bounded(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "report.xml"
            limit = testhealth.MAX_COUNT_MISMATCH_EXAMPLES
            suites = ''.join(f'<testsuite name="S{i}" tests="2">'
                             '<testcase classname="C" name="t"/></testsuite>'
                             for i in range(limit + 1))
            path.write_text("<testsuites>" + suites + "</testsuites>", encoding="utf-8")
            report = testhealth.read_report(path, strict_totals=False)
            data = testhealth.compare_reports(report, report, explain_count_mismatch=True)
            self.assertEqual(data["baseline"]["summary_mismatches"], limit + 1)
            self.assertEqual(len(data["baseline"]["test_total_mismatch_examples"]), limit)
            self.assertEqual(data["baseline"]["test_total_mismatch_examples_omitted"], 1)


if __name__ == "__main__":
    unittest.main()
