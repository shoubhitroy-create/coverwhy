"""Ordinary explicit combined partial-report review forwarding."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

import coverwhy_portfolio_review as combined
import coverwhy_test_portfolio as tests
import test_portfolio_review as fixtures

NATIVE = Path(tests.__file__).resolve().parent / "tests/fixtures/junit"


class CombinedPartialReview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = fixtures.PortfolioReviewCLI
        cls.addClassCleanup(cls.fixture.doClassCleanups)
        cls.fixture.setUpClass()
        cls.partial = cls.fixture.manifest("partial", {
            "api": [NATIVE / "pytest-subtests.base.junit", NATIVE / "pytest-subtests.head.junit"],
            "web": cls.fixture.window})

    def run_review(self, manifest, *flags, expected=2, markdown=False):
        f = self.fixture
        args = ["--test-manifest", manifest, "--same-scope-per-project", *f.api, *f.web, *flags]
        if markdown:
            # The saved Markdown is decoded as UTF-8; make the producer use
            # that same encoding on Windows redirected stdout as on POSIX.
            result = subprocess.run(
                [sys.executable, "-B", "-m", "coverwhy_portfolio_review", *map(str, args), "--markdown"],
                env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                capture_output=True, check=False,
            )
        else:
            result = f.invoke("coverwhy_portfolio_review", *args)
        self.assertEqual(result.returncode, expected, result.stderr)
        return result.stdout.decode("utf-8") if markdown else json.loads(result.stdout)

    def exact_window(self, result, *flags):
        f = self.fixture
        standalone = f.invoke("coverwhy_test_portfolio", self.partial, "--same-scope-per-project", "--json",
                              "--partial-review", *flags)
        self.assertEqual(standalone.returncode, 2)
        self.assertEqual(result["junit_window_report"], json.loads(standalone.stdout))
        self.assertEqual(result["cohort"]["endpoint_alignment"], "not_established")

    def test_v5_partial_forwards_exact_observed_parent_records(self):
        original = self.run_review(self.partial)
        result = self.run_review(self.partial, "--partial-review")
        self.assertEqual(result["schema"], combined.PARTIAL_REVIEW_SCHEMA)
        self.assertEqual(result["review_options"], {"endpoint_records": False, "outcome_review": False, "partial_review": True})
        self.assertEqual(original["projects"], result["projects"])
        self.assertEqual(original["coverage_endpoint_report"], result["coverage_endpoint_report"])
        self.assertEqual(original["junit_window_report"]["totals"], result["junit_window_report"]["totals"])
        self.exact_window(result)
        self.assertEqual(result["junit_window_report"]["schema"], tests.PARTIAL_REVIEW_SCHEMA)
        api = result["junit_window_report"]["projects"][0]
        pair = api["partial_record_review"]["adjacent_pairs"][0]
        self.assertEqual(pair["comparison"]["change_counts"]["regression"], 1)
        self.assertEqual(pair["gate_status"], "inconclusive")
        self.assertEqual(api["recorded_known_pass_or_adverse"], {"known": 0, "adverse": 0})

    def test_v5_all_options_preserve_endpoint_records_and_outcome_counts(self):
        original = self.run_review(self.partial, "--endpoint-records", "--outcome-review")
        result = self.run_review(self.partial, "--endpoint-records", "--outcome-review", "--partial-review")
        self.assertEqual(original["schema"], combined.ENDPOINT_RECORDS_OUTCOME_REVIEW_SCHEMA)
        self.assertEqual(result["schema"], combined.PARTIAL_REVIEW_SCHEMA)
        self.assertEqual(result["review_options"], {"endpoint_records": True, "outcome_review": True, "partial_review": True})
        self.assertEqual(result["projects"], original["projects"])
        self.assertEqual(result["coverage_endpoint_report"], original["coverage_endpoint_report"])
        self.assertEqual(result["junit_window_report"]["outcome_change_review"], original["junit_window_report"]["outcome_change_review"])
        self.exact_window(result, "--outcome-review")
        for project in result["projects"]:
            self.assertEqual(project["endpoint_junit_records"]["window_alignment"], "not_established")
        self.assertEqual(result["junit_window_report"]["schema"], tests.OUTCOME_AND_PARTIAL_SCHEMA)

    def test_partial_markdown_is_explicitly_inconclusive_and_separate(self):
        markdown = self.run_review(self.partial, "--partial-review", markdown=True)
        self.assertIn("Optional observed-only partial JUnit record review (window only)", markdown)
        self.assertIn("5 declared / 2 recorded", markdown)
        self.assertIn("1 regressions", markdown)
        self.assertIn("observed only inconclusive", markdown)
        self.assertIn("not individual subtest outcomes", markdown)
        self.assertIn("contribute no eligible observations", markdown)

    def test_complete_no_partial_and_rejected_schema_flags(self):
        complete = self.run_review(self.fixture.complete_manifest, "--partial-review", expected=0)
        self.assertEqual(complete["status"], "observations")
        self.assertEqual(complete["junit_window_report"]["partial_record_review"]["gate_status"],
                         "not_applicable_no_partial_slots")
        bad = self.run_review(self.fixture.mismatch_manifest, "--partial-review", "--outcome-review")
        self.assertEqual(bad["schema"], combined.PARTIAL_REVIEW_SCHEMA)
        self.assertEqual(bad["status"], "input_rejected")
        self.assertEqual(bad["reason"], "project_label_cohort_mismatch")
        self.assertEqual(bad["review_options"], {"endpoint_records": False, "outcome_review": True, "partial_review": True})
        self.assertNotIn("junit_window_report", bad)


if __name__ == "__main__":
    unittest.main()
