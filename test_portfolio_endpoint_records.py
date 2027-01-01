"""Same-history-record endpoint JUnit evidence, independent of ordered windows."""
import json
import unittest

import test_portfolio_review as fixture


class EndpointRecordsCLI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        helper = fixture.PortfolioReviewCLI
        helper.setUpClass()
        cls.addClassCleanup(helper.doClassCleanups)
        cls.helper = helper
        cls.base_report = helper.write("endpoint-counts-base.xml",
            '<testsuite name="endpoint" tests="3" failures="0" errors="0" skipped="1">'
            '<testcase classname="parcel" name="one"/><testcase classname="parcel" name="two"/>'
            '<testcase classname="parcel" name="three"><skipped/></testcase></testsuite>')
        cls.head_report = helper.write("endpoint-counts-head.xml",
            '<testsuite name="endpoint" tests="3" failures="1" errors="1" skipped="0">'
            '<testcase classname="parcel" name="one"/>'
            '<testcase classname="parcel" name="two"><failure/></testcase>'
            '<testcase classname="parcel" name="three"><error/></testcase></testsuite>')
        cls.empty_report = helper.write("zero-selected-tests.xml",
            '<testsuite name="endpoint" tests="0" failures="0" errors="0" skipped="0"/>')
        cls.record("evidence-base", 1, cls.base_report, complete=True)
        cls.record("evidence-head", 2, cls.head_report, complete=True, ci="failed")
        cls.record("uncollected", 3, None, complete=True)
        cls.record("empty-selection", 3, cls.empty_report, complete=True)
        cls.record("unattested", 3, cls.head_report, complete=False, ci="unknown")
        cls.record("explicit-gap", 3, None, complete=False, no_reports=True, ci="unknown")

    @classmethod
    def record(cls, run, day, report, *, complete, ci="passed", no_reports=False):
        helper = cls.helper
        args = ["record", "--db", helper.db, "--project", "api", "--branch", "main",
                "--scope", "unit", "--run-id", run, "--commit", f"{day:040x}",
                "--observed-at", f"2026-01-0{day}T00:00:00Z", "--ci-state", ci]
        if no_reports:
            args.append("--no-reports")
        else:
            args.extend(("--coverage", helper.low if day == 1 else helper.high))
        if complete:
            args.append("--complete")
        if report is not None:
            args.extend(("--tests", report))
        helper.history(*args)

    def review(self, head, *, endpoint_records=True, expected=0):
        helper = self.helper
        base = "evidence-base"
        result = helper.invoke("coverwhy_history", "compare", "--db", helper.db, "--project",
                               "api", "--branch", "main", "--scope", "unit",
                               "--base-run-id", base, "--head-run-id", head)
        self.assertEqual(result.returncode, 0, result.stderr)
        path = helper.root / f"api-{base}-{head}.json"
        path.write_bytes(result.stdout)
        args = ["--member", "api", "main", "unit", "-", "lines", base, head, path,
                *helper.web, "--test-manifest", helper.complete_manifest, "--same-scope-per-project"]
        if endpoint_records:
            args.append("--endpoint-records")
        result = helper.invoke("coverwhy_portfolio_review", *args)
        self.assertEqual(result.returncode, expected, result.stderr)
        return json.loads(result.stdout)

    def test_observed_records_match_hand_counts_metadata_and_independent_delta(self):
        before = self.helper.db.read_bytes()
        result = self.review("evidence-head")
        self.assertEqual(result["schema"], "coverwhy-local-portfolio-review-v2")
        project = result["projects"][0]
        self.assertEqual(project["project"], "api")
        companion = project["endpoint_junit_records"]
        self.assertEqual(companion["evidence_origin"], "same_selected_history_observation")
        self.assertFalse(companion["raw_report_binding_verified"])
        self.assertEqual(companion["window_alignment"], "not_established")
        self.assertEqual(result["cohort"]["endpoint_alignment"], "not_established")
        self.assertEqual(project["junit_window"]["endpoint_alignment"], "not_established")
        self.assertEqual(project["junit_window"]["report_slots"], 3)
        for side, day, ci, counts in (
            ("base", 1, "passed", {"records": 3, "passed": 2, "failure": 0, "error": 0, "skipped": 1, "unknown": 0}),
            ("head", 2, "failed", {"records": 3, "passed": 1, "failure": 1, "error": 1, "skipped": 0, "unknown": 0}),
        ):
            record = companion[side]
            self.assertEqual(record["requested_run_id"], f"evidence-{side}")
            self.assertEqual(record["recorded_run_id"], f"evidence-{side}")
            self.assertEqual(record["commit_sha"], f"{day:040x}")
            self.assertEqual(record["observed_at"], f"2026-01-0{day}T00:00:00Z")
            self.assertEqual(record["reported_ci_state"], ci)
            self.assertTrue(record["completeness_attested"])
            self.assertEqual(record["report_state"], "observed")
            for metric, want in counts.items():
                self.assertEqual(record["report_record_counts"][metric], want)
        self.assertEqual(companion["delta"], {"status": "observed_delta", "records": 0,
            "passed": -1, "failure": 1, "error": 1, "skipped": -1, "unknown": 0})
        v1 = self.review("evidence-head", endpoint_records=False)
        self.assertEqual(v1["schema"], "coverwhy-local-portfolio-review-v1")
        self.assertNotIn("endpoint_junit_records", v1["projects"][0])
        for original in ("coverage_endpoint_report", "junit_window_report", "status", "cohort"):
            self.assertEqual(v1[original], result[original])
        self.assertEqual(self.helper.db.read_bytes(), before)

    def test_missing_never_invented_and_not_collected_is_not_zero(self):
        result = self.review("not-recorded", expected=2)
        companion = result["projects"][0]["endpoint_junit_records"]
        head = companion["head"]
        self.assertEqual(head["requested_run_id"], "not-recorded")
        self.assertEqual(head["report_state"], "missing_endpoint")
        for name in ("recorded_run_id", "commit_sha", "observed_at", "reported_ci_state",
                     "completeness_attested", "report_record_counts"):
            self.assertIsNone(head[name])
        self.assertEqual(companion["delta"], {"status": "missing_endpoint"})
        for run, complete in (("uncollected", True), ("explicit-gap", False)):
            with self.subTest(run=run):
                result = self.review(run, expected=2)
                companion = result["projects"][0]["endpoint_junit_records"]
                head = companion["head"]
                self.assertEqual(head["recorded_run_id"], run)
                self.assertEqual(head["report_state"], "not_collected")
                self.assertEqual(head["completeness_attested"], complete)
                self.assertIsNone(head["report_record_counts"])
                self.assertEqual(companion["delta"], {"status": "no_comparable_observation"})
                self.assertEqual(result["junit_window_report"]["status"], "observations")

    def test_incomplete_and_unattested_counts_remain_visible_but_noncomparable(self):
        result = self.review("empty-selection", expected=2)
        companion = result["projects"][0]["endpoint_junit_records"]
        self.assertEqual(companion["head"]["report_state"], "incomplete")
        self.assertTrue(companion["head"]["completeness_attested"])
        self.assertEqual(companion["head"]["report_record_counts"]["records"], 0)
        self.assertEqual(companion["delta"], {"status": "no_comparable_observation"})
        result = self.review("unattested", expected=2)
        companion = result["projects"][0]["endpoint_junit_records"]
        self.assertEqual(companion["head"]["report_state"], "observed")
        self.assertFalse(companion["head"]["completeness_attested"])
        self.assertEqual(companion["head"]["report_record_counts"]["failure"], 1)
        self.assertEqual(companion["head"]["reported_ci_state"], "unknown")
        self.assertEqual(companion["delta"], {"status": "completeness_not_attested"})
        self.assertEqual(result["junit_window_report"]["status"], "observations")
        self.assertEqual(result["status"], "evidence_incomplete")


if __name__ == "__main__":
    unittest.main()
