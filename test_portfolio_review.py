"""Compose actual local coverage and JUnit helper interfaces with separate scopes."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


import coverwhy_test_portfolio

HERE = Path(coverwhy_test_portfolio.__file__).resolve().parent


class PortfolioReviewCLI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        cls.db = cls.root / "history.sqlite"
        cls.history("init", "--db", cls.db)
        cls.low = cls.write("low.info", "SF:quote.py\nDA:1,1\nDA:2,0\nLF:2\nLH:1\nend_of_record\n")
        cls.high = cls.write("high.info", "SF:quote.py\nDA:1,1\nDA:2,1\nLF:2\nLH:2\nend_of_record\n")
        cls.endpoint_tests = cls.write("endpoint.xml", '<testsuite name="endpoint" tests="2" failures="0"><testcase classname="quote" name="one"/><testcase classname="quote" name="two"/></testsuite>')
        # The separate timing window has a different, project-local identity
        # and 3 slots instead of 2 endpoints. It must never substitute for
        # the endpoint JUnit counts or acquire the coverage scope label.
        cls.window = [
            cls.write(f"window-{i}.xml", f'<testsuite name="latency" tests="1"><testcase classname="request" name="timed" time="{duration}"/></testsuite>')
            for i, duration in enumerate(("0.1", "0.2", "0.3"))
        ]
        for project, scope in (("api", "unit"), ("web", "integration")):
            for side, day, report in (("base", 1, cls.low), ("head", 2, cls.high)):
                cls.history("record", "--db", cls.db, "--project", project, "--branch", "main",
                            "--scope", scope, "--run-id", side, "--commit", f"{day:040x}",
                            "--observed-at", f"2026-01-0{day}T00:00:00Z",
                            "--complete", "--ci-state", "passed", "--coverage", report,
                            "--tests", cls.endpoint_tests)
        cls.history("record", "--db", cls.db, "--project", "web", "--branch", "main",
                    "--scope", "integration", "--run-id", "no-endpoint-junit", "--commit", f"{3:040x}",
                    "--observed-at", "2026-01-03T00:00:00Z", "--complete", "--ci-state", "passed",
                    "--coverage", cls.high)
        cls.api = cls.endpoint("api", "unit", "head")
        cls.web = cls.endpoint("web", "integration", "head")
        cls.missing = cls.endpoint("web", "integration", "missing")
        cls.no_endpoint_junit = cls.endpoint("web", "integration", "no-endpoint-junit")
        cls.complete_manifest = cls.manifest("complete", {"api": cls.window, "web": cls.window})
        cls.gap_manifest = cls.manifest("gap", {"api": cls.window, "web": [cls.window[0], None]})
        cls.mismatch_manifest = cls.manifest("mismatch", {"api": cls.window, "another": cls.window})
        native = HERE / "tests" / "fixtures" / "junit"
        cls.native_manifest = cls.manifest("native", {
            "api": [native / "pytest.base.junit", native / "pytest.head.junit"],
            "web": [native / "node.base.junit", native / "node.head.junit"],
        })

    @classmethod
    def write(cls, name, text):
        path = cls.root / name
        path.write_text(text, encoding="utf-8")
        return path

    @classmethod
    def manifest(cls, name, projects):
        return cls.write(name + ".json", json.dumps({"projects": [
            {"project": project, "reports": [str(path) if path is not None else None for path in reports]}
            for project, reports in projects.items()
        ]}))

    @staticmethod
    def invoke(module, *args):
        return subprocess.run([sys.executable, "-B", "-m", module, *map(str, args)],
                              capture_output=True, check=False)

    @classmethod
    def history(cls, *args):
        result = cls.invoke("coverwhy_history", *args)
        if result.returncode:
            raise AssertionError(result.stderr)
        return json.loads(result.stdout)

    @classmethod
    def endpoint(cls, project, scope, head):
        result = cls.invoke("coverwhy_history", "compare", "--db", cls.db, "--project", project,
                            "--branch", "main", "--scope", scope, "--base-run-id", "base",
                            "--head-run-id", head)
        if result.returncode:
            raise AssertionError(result.stderr)
        path = cls.root / f"{project}-{head}.json"
        path.write_bytes(result.stdout)
        return ["--member", project, "main", scope, "-", "lines", "base", head, path]

    def review(self, manifest, *members, expected=0):
        result = self.invoke("coverwhy_portfolio_review", "--test-manifest", manifest,
                             "--same-scope-per-project", *(arg for member in members for arg in member))
        self.assertEqual(result.returncode, expected, result.stderr)
        return json.loads(result.stdout), result.stdout

    def check_underlying(self, report, manifest, *members):
        cov = self.invoke("coverwhy_portfolio_analytics", *(arg for member in members for arg in member))
        window = self.invoke("coverwhy_test_portfolio", manifest, "--same-scope-per-project", "--json")
        self.assertEqual(cov.returncode, 0)
        self.assertIn(window.returncode, (0, 2))
        self.assertEqual(report["coverage_endpoint_report"], json.loads(cov.stdout))
        self.assertEqual(report["junit_window_report"], json.loads(window.stdout))

    def test_same_cohort_keeps_exact_underlying_outputs_and_distinct_measures(self):
        before = self.db.read_bytes()
        result, raw = self.review(self.complete_manifest, self.api, self.web)
        self.assertEqual(result["schema"], "coverwhy-local-portfolio-review-v1")
        self.assertEqual(result["status"], "observations")
        self.assertTrue(result["advisory_only"])
        self.assertEqual(result["cohort"]["project_labels"], ["api", "web"])
        self.assertFalse(result["cohort"]["same_repository_verified"])
        self.assertFalse(result["cohort"]["same_scope_verified"])
        self.assertEqual(result["cohort"]["endpoint_alignment"], "not_established")
        self.assertEqual([x["coverage_endpoints"]["scope"] for x in result["projects"]], ["unit", "integration"])
        for project in result["projects"]:
            self.assertEqual(project["junit_window"]["scope"], "caller_asserted_within_project_only")
            self.assertEqual(project["junit_window"]["endpoint_alignment"], "not_established")
            self.assertEqual(project["junit_window"]["report_slots"], 3)
        coverage = result["coverage_endpoint_report"]
        self.assertEqual(coverage["coverage_cohorts"][0]["delta"]["percentage_points_display"], "50.000000")
        self.assertEqual(coverage["test_cohort"]["base"]["records"], 4)
        self.assertEqual(result["junit_window_report"]["totals"]["recorded_known_pass_or_adverse"]["known"], 6)
        self.check_underlying(result, self.complete_manifest, self.api, self.web)
        _, reordered = self.review(self.complete_manifest, self.web, self.api)
        self.assertEqual(raw, reordered)
        self.assertEqual(self.db.read_bytes(), before)

    def test_gap_in_either_report_does_not_fill_other(self):
        result, _ = self.review(self.complete_manifest, self.api, self.missing, expected=2)
        self.assertEqual(result["status"], "evidence_incomplete")
        self.assertEqual(result["coverage_endpoint_report"]["coverage_cohorts"][0]["status"], "incomplete_cohort")
        self.assertEqual(result["junit_window_report"]["status"], "observations")
        self.assertIsNone(result["coverage_endpoint_report"]["test_cohort"]["delta"])
        result, _ = self.review(self.gap_manifest, self.api, self.web, expected=2)
        self.assertEqual(result["status"], "evidence_incomplete")
        self.assertEqual(result["coverage_endpoint_report"]["coverage_cohorts"][0]["status"], "observed_delta")
        self.assertEqual(result["junit_window_report"]["status"], "evidence_incomplete")
        self.assertEqual(result["junit_window_report"]["projects"][1]["unprovided_report_slots"], 1)
        result, _ = self.review(self.complete_manifest, self.api, self.no_endpoint_junit, expected=2)
        self.assertEqual(result["coverage_endpoint_report"]["coverage_cohorts"][0]["status"], "observed_delta")
        self.assertEqual(result["junit_window_report"]["status"], "observations")
        self.assertEqual(result["coverage_endpoint_report"]["test_cohort"]["status"], "incomplete_cohort")
        self.assertIsNone(result["coverage_endpoint_report"]["test_cohort"]["delta"])
        self.assertEqual(result["status"], "evidence_incomplete")

    def test_equal_count_different_labels_do_not_align(self):
        result, _ = self.review(self.mismatch_manifest, self.api, self.web, expected=2)
        self.assertEqual(result["status"], "input_rejected")
        self.assertEqual(result["reason"], "project_label_cohort_mismatch")
        self.assertNotIn("coverage_endpoint_report", result)
        self.assertNotIn("junit_window_report", result)

    def test_native_junit_windows_replay_underlying_helper(self):
        result, _ = self.review(self.native_manifest, self.api, self.web, expected=2)
        self.check_underlying(result, self.native_manifest, self.api, self.web)
        self.assertEqual(result["cohort"]["endpoint_alignment"], "not_established")
        self.assertGreater(result["junit_window_report"]["totals"]["project_scoped_test_identities"], 0)


if __name__ == "__main__":
    unittest.main()
