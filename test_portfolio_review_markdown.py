"""Markdown projection of real local portfolio review CLI results."""
import json
import unittest

import coverwhy_portfolio_review_markdown as markdown
import test_portfolio_review as fixture


class ReviewMarkdownCLI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        helper = fixture.PortfolioReviewCLI
        helper.setUpClass()
        cls.addClassCleanup(helper.doClassCleanups)
        cls.helper = helper

    def invoke(self, manifest, *members, expected=0, endpoint_records=False, as_markdown=True):
        args = ["--test-manifest", manifest, "--same-scope-per-project",
                *(arg for member in members for arg in member)]
        if endpoint_records:
            args.append("--endpoint-records")
        if as_markdown:
            args.append("--markdown")
        result = self.helper.invoke("coverwhy_portfolio_review", *args)
        self.assertEqual(result.returncode, expected, result.stderr)
        return result.stdout.decode("utf-8").replace("\r\n", "\n")

    def test_complete_report_projects_exact_weighted_values_and_separate_windows(self):
        helper = self.helper
        original_db = helper.db.read_bytes()
        text = self.invoke(helper.complete_manifest, helper.api, helper.web)
        raw = self.invoke(helper.complete_manifest, helper.api, helper.web, as_markdown=False)
        self.assertEqual(text, markdown.render_markdown(json.loads(raw)) + "\n")
        self.assertIn("**Status:** observations", text)
        self.assertIn("| lines | observed delta | 2/2 | 2/4 (50.000000%) | 4/4 (100.000000%) | "
                      "+50.000000 pp; covered +2, measured +0 |", text)
        self.assertIn("api / main / unit / unflagged", text)
        self.assertIn("web / main / integration / unflagged", text)
        self.assertIn("base; 2026-01-01T00:00:00Z; reported CI: passed", text)
        self.assertIn("head; 2026-01-02T00:00:00Z; reported CI: passed", text)
        self.assertIn("## JUnit records at selected endpoints", text)
        self.assertIn("4 records; 4 passed, 0 failed", text)
        self.assertIn("## Separately ordered JUnit windows", text)
        self.assertIn("3 observed, 0 partial, 0 unavailable (0 not supplied)", text)
        self.assertIn("0/3 adverse/known observations", text)
        self.assertIn("3 positive passing samples; project-local p50 0.2 s", text)
        self.assertIn("No combined score or correlation is inferred", text)
        self.assertIn("not a raw JUnit identity or window-slot binding", text)
        self.assertNotIn(str(helper.root), text)
        self.assertEqual(text, self.invoke(helper.complete_manifest, helper.web, helper.api))
        self.assertEqual(helper.db.read_bytes(), original_db)

    def test_missing_endpoint_withholds_whole_cohort_not_available_subset(self):
        h = self.helper
        text = self.invoke(h.complete_manifest, h.api, h.missing, expected=2, endpoint_records=True)
        self.assertIn("**Status:** evidence incomplete", text)
        self.assertIn("| lines | incomplete cohort | 1/2 | Withheld | Withheld | Withheld |", text)
        self.assertIn("lines unavailable members: web: missing endpoint", text)
        self.assertIn("Endpoint JUnit unavailable members: web: missing endpoint", text)
        self.assertIn("missing (missing endpoint)", text)
        self.assertIn("raw-report identity or window alignment", text)
        self.assertIn("**Window status:** observations", text)

    def test_independent_window_gap_and_endpoint_junit_gap_remain_visible(self):
        h = self.helper
        text = self.invoke(h.gap_manifest, h.api, h.web, expected=2)
        self.assertIn("**Status:** evidence incomplete", text)
        self.assertIn("| lines | observed delta | 2/2", text)
        self.assertIn("**Window status:** evidence incomplete", text)
        self.assertIn("1 unavailable (1 not supplied)", text)
        text = self.invoke(h.complete_manifest, h.api, h.no_endpoint_junit, expected=2)
        self.assertIn("| lines | observed delta | 2/2", text)
        self.assertIn("| incomplete cohort | 1/2 | Withheld | Withheld | Withheld |", text)
        self.assertIn("Endpoint JUnit unavailable members: web: no comparable observation", text)
        self.assertIn("Not collected", text)
        self.assertIn("**Window status:** observations", text)

    def test_mismatched_labels_report_rejection_without_metrics(self):
        h = self.helper
        text = self.invoke(h.mismatch_manifest, h.api, h.web, expected=2)
        self.assertIn("**Status:** input rejected", text)
        self.assertIn("Selection rejected: project label cohort mismatch", text)
        self.assertNotIn("## Coverage cohorts", text)
        self.assertNotIn("## Separately ordered JUnit windows", text)

    def test_optional_window_outcome_review_rendered_from_actual_helper(self):
        h = self.helper
        raw = self.invoke(h.complete_manifest, h.api, h.web, as_markdown=False)
        result = h.invoke("coverwhy_test_portfolio", h.complete_manifest, "--same-scope-per-project",
                          "--outcome-review", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        # Direct helper is the actual optional window result, not hand-built
        # counts; the unified CLI forwards this same object when enabled.
        report = json.loads(raw)
        report["junit_window_report"] = json.loads(result.stdout)
        text = markdown.render_markdown(report)
        self.assertIn("### Optional outcome-change evidence (window only)", text)
        self.assertIn("descriptive candidates, never confirmed flaky tests", text)
        for project in report["junit_window_report"]["projects"]:
            outcome = project["outcome_change_review"]
            self.assertIn(f"| {project['project']} | "
                          f"{outcome['identity_counts']['mixed_known_outcome_identities']} | "
                          f"{outcome['disposition_counts']['repeated_outcome_change_candidate']} | "
                          f"{outcome['identity_counts']['identities_with_uncertain_slots']} |", text)


if __name__ == "__main__":
    unittest.main()
