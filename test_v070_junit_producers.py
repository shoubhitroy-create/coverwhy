"""JUnit reports from real test tools against hand-written expectations.

Offline: reads the stored reports in tests/fixtures/junit (see the README there).
The core change was written down before any tool ran. For the special cases, the
number of records each tool writes (for example, pytest stops the whole run at a
collection error) was settled from its terminal output and XML afterwards.
expectedFailure marks an open defect; the test states the wanted behaviour.
"""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import coverwhy
import testhealth

REPORTS = Path(__file__).parent / "tests" / "fixtures" / "junit"
COVERAGE = "mode: set\nexample.com/a/a.go:1.1,2.2 2 1\nexample.com/a/a.go:3.1,4.2 2 0\n"

# breaks P->F, gets_skipped P->S, removed P->absent, old_name->new_name, recovers F->P, stays P->P
CORE = {"regression": 1, "recovered": 1, "newly_skipped": 1, "baseline_only": 2, "candidate_only": 1, "unchanged": 1}
CORE_OUTCOMES = ({"passed": 5, "failure": 1}, {"passed": 3, "failure": 1, "skipped": 1})
CORE_TOOLS = ("pytest", "pytest-xdist", "xmlrunner-outsuffix", "robot", "vitest", "jest-junit", "node", "bun",
              "mocha-junit-reporter-pending", "cucumber", "jasmine-reporters")


def paths(name):
    return [REPORTS / f"{name}.{side}.junit" for side in ("base", "head")]


def health(name):
    base, head = (testhealth.read_report(path) for path in paths(name))
    return testhealth.compare_reports(base, head, comparable=True)


def nonzero(counts):
    return {key: value for key, value in counts.items() if value}


def explain(name):
    """Run `coverwhy base head --tests ... --json` with unchanged coverage."""
    with tempfile.TemporaryDirectory() as folder:
        coverage = Path(folder) / "c.out"
        coverage.write_text(COVERAGE, encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = coverwhy.main([str(coverage), str(coverage), "--json", "--tests", *map(str, paths(name))])
            except SystemExit as stop:
                code = stop.code
    return code or 0, json.loads(out.getvalue()) if out.getvalue() else None


class Producers(unittest.TestCase):
    def check(self, name, changes, outcomes=None):
        result = health(name)
        self.assertEqual(nonzero(result["change_counts"]), changes)
        if outcomes:
            self.assertEqual(tuple(nonzero(result[s]["outcomes"]) for s in ("baseline", "candidate")), outcomes)
        return result

    def check_core(self, name):
        result = self.check(name, CORE, CORE_OUTCOMES)
        named = {row["category"]: row["identity"]["name"].replace(" ", "_") for row in result["changes"]
                 if row["category"] != "baseline_only"}
        for category, test in (("regression", "breaks"), ("newly_skipped", "gets_skipped"),
                               ("recovered", "recovers"), ("candidate_only", "new_name")):
            self.assertTrue(named[category].endswith(test), (category, named[category]))
        self.assertEqual(testhealth.gate_result(result, fail_on_regression=True)[0], 1)

    def test_core_change(self):
        for name in CORE_TOOLS:
            with self.subTest(name):
                self.check_core(name)

    def test_core_diagnosis(self):
        for name in CORE_TOOLS:
            with self.subTest(name):
                code, report = explain(name)
                self.assertEqual(code, 0)
                self.assertEqual(nonzero(report["test_health"]["change_counts"]), CORE)
                headline = report["diagnosis"]["headline"]
                self.assertIn("1 test that passed before now fails.", headline)
                self.assertIn("1 test is newly skipped.", headline)
                self.assertEqual(report["diagnosis"]["severity"], "caution")

    def test_pytest_special_cases(self):
        self.check("pytest-parametrize", {"regression": 1, "unchanged": 2})
        # pytest writes an expected failure as <skipped>.
        self.check("pytest-xfail", {"newly_skipped": 1, "unchanged": 1})
        self.check("pytest-teardown-error", {"regression": 1, "unchanged": 1})
        self.check("pytest-xdist-crash", {"regression": 1, "unchanged": 1})

    def test_pytest_whole_file_skip_is_counted_not_matched(self):
        self.check("pytest-file-skip", {"baseline_only": 2, "ambiguous_identity": 1, "unchanged": 1},
                   ({"passed": 3}, {"passed": 1, "skipped": 1}))

    def test_pytest_collection_error_is_not_a_clean_result(self):
        result = self.check("pytest-collection-error", {"baseline_only": 3, "ambiguous_identity": 1},
                            ({"passed": 3}, {"error": 1}))
        self.assertEqual(testhealth.gate_result(result, fail_on_regression=True)[0], 2)

    def test_two_records_for_one_test_are_not_paired(self):
        self.check("pytest-fail-and-teardown-error", {"ambiguous_identity": 1, "unchanged": 1},
                   ({"passed": 2}, {"passed": 1, "failure": 1, "error": 1}))
        self.check("node-files", {"newly_skipped": 1, "baseline_only": 2, "candidate_only": 1, "ambiguous_identity": 1})

    def test_file_that_no_longer_loads_is_reported_failing(self):
        self.check("vitest-files", {"newly_skipped": 1, "baseline_only": 2, "candidate_only": 1, "unchanged": 2},
                   ({"passed": 5}, {"passed": 2, "failure": 1, "skipped": 1}))
        self.assertIn("1 test fails in the newer run.", explain("vitest-files")[1]["diagnosis"]["headline"])

    def test_playwright_retry_that_passed_counts_as_passed(self):
        self.check("playwright-retry", {"regression": 1, "unchanged": 2})

    def test_unmatched_reports_never_pass_the_gate(self):
        for name in ("xmlrunner", "playwright-projects"):
            with self.subTest(name):
                self.assertEqual(testhealth.gate_result(health(name), fail_on_regression=True)[0], 2)

    # Open defects.

    @unittest.expectedFailure
    def test_unreadable_test_report_keeps_the_coverage_result(self):
        # README: --tests is advisory and never changes the exit code.
        code, report = explain("playwright")
        self.assertEqual(code, 0)
        self.assertIsNotNone(report)

    @unittest.expectedFailure
    def test_playwright_float_suite_time(self):
        self.check_core("playwright")  # testsuites time="4.487246999999999"

    @unittest.expectedFailure
    def test_vitest_test_with_several_failures(self):
        self.check("vitest-retry", {"regression": 2, "unchanged": 1})

    @unittest.expectedFailure
    def test_pytest_subtests(self):
        self.check("pytest-subtests", {"regression": 1, "unchanged": 1})  # tests= also counts subtests

    @unittest.expectedFailure
    def test_pytest_rerunfailures(self):
        # tests= counts each test once, but every attempt is a testcase.
        counts = health("pytest-rerunfailures")["change_counts"]
        self.assertEqual((counts["recovered"], counts["baseline_only"], counts["candidate_only"]), (0, 0, 0))

    @unittest.expectedFailure
    def test_jest_todo(self):
        health("jest-junit-todo")  # the todo is a testcase, but tests= leaves it out

    @unittest.expectedFailure
    def test_jest_suite_error(self):
        self.assertGreaterEqual(health("jest-junit-suite-error")["candidate"]["outcomes"]["error"], 1)

    @unittest.expectedFailure
    def test_mocha_junit_reporter_default_leaves_out_skipped_records(self):
        # Without includePending the skipped test is counted but has no testcase.
        self.assertEqual(health("mocha-junit-reporter")["change_counts"]["regression"], 1)

    @unittest.expectedFailure
    def test_mocha_xunit_counts_failures_as_errors(self):
        self.check_core("mocha-xunit")

    @unittest.expectedFailure
    def test_behave_exponent_time(self):
        self.check_core("behave")  # testcase time="6e-05"

    @unittest.expectedFailure
    def test_xmlrunner_default_timestamped_suite_name(self):
        self.check_core("xmlrunner")  # suite name ends in the run time

    @unittest.expectedFailure
    def test_playwright_projects_have_distinct_identities(self):
        # The project name is only in the testsuite hostname attribute.
        self.check("playwright-projects", {key: 2 * value for key, value in CORE.items()})


if __name__ == "__main__":
    unittest.main()
