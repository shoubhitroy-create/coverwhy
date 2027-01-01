"""Ordinary combined-command forwarding tests for project-scoped outcome review."""
import json
import unittest

import coverwhy_portfolio_review as combined
import coverwhy_test_portfolio as tests
import test_portfolio_review as fixtures


class CombinedOutcomeReview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = fixtures.PortfolioReviewCLI
        cls.addClassCleanup(cls.fixture.doClassCleanups)
        cls.fixture.setUpClass()

    def run_review(self, manifest, *, endpoint_records=False, outcome_review=False, expected=0):
        f = self.fixture
        flags = (["--endpoint-records"] if endpoint_records else []) + (["--outcome-review"] if outcome_review else [])
        result = f.invoke("coverwhy_portfolio_review", "--test-manifest", manifest,
                          "--same-scope-per-project", *f.api, *f.web, *flags)
        self.assertEqual(result.returncode, expected, result.stderr)
        return json.loads(result.stdout)

    def matching_underlying(self, manifest, report):
        f = self.fixture
        standalone = f.invoke("coverwhy_test_portfolio", manifest, "--same-scope-per-project",
                              "--json", "--outcome-review")
        self.assertIn(standalone.returncode, (0, 2), standalone.stderr)
        self.assertEqual(report["junit_window_report"], json.loads(standalone.stdout))
        self.assertEqual(report["junit_window_report"]["schema"], tests.OUTCOME_REVIEW_SCHEMA)
        self.assertIsNone(report["junit_window_report"]["outcome_change_review"]["confirmed_flaky_tests"])
        self.assertEqual(report["cohort"]["endpoint_alignment"], "not_established")
        for project in report["projects"]:
            self.assertEqual(project["junit_window"]["endpoint_alignment"], "not_established")

    def test_default_v1_unchanged_and_v3_is_exact_standalone_projection(self):
        f = self.fixture
        default = self.run_review(f.complete_manifest)
        report = self.run_review(f.complete_manifest, outcome_review=True)
        self.assertEqual(default["schema"], combined.SCHEMA)
        self.assertEqual(report["schema"], combined.OUTCOME_REVIEW_SCHEMA)
        self.assertNotIn("outcome_change_review", default["junit_window_report"])
        self.assertEqual(default["coverage_endpoint_report"], report["coverage_endpoint_report"])
        self.assertEqual(default["projects"], report["projects"])
        self.assertEqual(default["status"], report["status"])
        self.matching_underlying(f.complete_manifest, report)
        self.assertIn("not confirmed flakiness", report["limits"][-1])

    def test_endpoint_records_v2_v4_remain_separate_from_repeated_outcome_review(self):
        f = self.fixture
        data = []
        for i, state in enumerate(("passed", "failure", "passed", "failure")):
            child = "<failure/>" if state == "failure" else ""
            data.append(f.write(f"repeat-{i}.xml", f'<testsuite name="S" tests="1" id="{i}">'
                                f'<testcase classname="C" name="same">{child}</testcase></testsuite>'))
        manifest = f.manifest("repeat", {"api": data, "web": f.window})
        endpoint_only = self.run_review(manifest, endpoint_records=True)
        both = self.run_review(manifest, endpoint_records=True, outcome_review=True)
        self.assertEqual(endpoint_only["schema"], combined.ENDPOINT_RECORDS_SCHEMA)
        self.assertEqual(both["schema"], combined.ENDPOINT_RECORDS_OUTCOME_REVIEW_SCHEMA)
        self.assertEqual(endpoint_only["projects"], both["projects"])
        for project in both["projects"]:
            self.assertFalse(project["endpoint_junit_records"]["raw_report_binding_verified"])
            self.assertEqual(project["endpoint_junit_records"]["window_alignment"], "not_established")
        self.matching_underlying(manifest, both)
        reviews = {p["project"]: p["outcome_change_review"] for p in both["junit_window_report"]["projects"]}
        self.assertEqual(reviews["api"]["disposition_counts"]["repeated_outcome_change_candidate"], 1)
        self.assertEqual(reviews["web"]["disposition_counts"]["repeated_outcome_change_candidate"], 0)

    def test_retained_native_windows_keep_incomplete_status_and_exact_review(self):
        f = self.fixture
        report = self.run_review(f.native_manifest, outcome_review=True, expected=2)
        self.matching_underlying(f.native_manifest, report)
        self.assertEqual(report["status"], "evidence_incomplete")
        review = report["junit_window_report"]["outcome_change_review"]
        self.assertEqual(review["project_scoped_disposition_counts"]["repeated_outcome_change_candidate"], 0)
        self.assertGreater(review["project_scoped_identity_counts"]["mixed_with_insufficient_samples"], 0)

    def test_rejected_cohort_uses_selected_version_without_joining_projects(self):
        f = self.fixture
        bad = self.run_review(f.mismatch_manifest, outcome_review=True, expected=2)
        self.assertEqual(bad["schema"], combined.OUTCOME_REVIEW_SCHEMA)
        self.assertEqual(bad["reason"], "project_label_cohort_mismatch")
        self.assertNotIn("junit_window_report", bad)
        bad_both = self.run_review(f.mismatch_manifest, endpoint_records=True, outcome_review=True, expected=2)
        self.assertEqual(bad_both["schema"], combined.ENDPOINT_RECORDS_OUTCOME_REVIEW_SCHEMA)
        self.assertNotIn("coverage_endpoint_report", bad_both)


if __name__ == "__main__":
    unittest.main()
