"""Ordinary observed-only parent testcase comparisons in partial JUnit slots."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import coverwhy_test_analytics as analytics
import coverwhy_test_portfolio as portfolio

ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / "tests/fixtures/junit"


class PartialPortfolioTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def fixture(self, side):
        return FIXTURES / f"pytest-subtests.{side}.junit"

    def review(self, paths, **options):
        return portfolio.analyze_portfolio([portfolio.ProjectSeries("project", paths)],
                                            same_scope=True, partial_review=True, **options)

    def test_native_partial_pair_has_parent_regression_and_declared_counts_but_no_samples(self):
        paths = [self.fixture("base"), self.fixture("head")]
        result = self.review(paths)
        self.assertEqual(result["schema"], portfolio.PARTIAL_REVIEW_SCHEMA)
        self.assertEqual(result["status"], "evidence_incomplete")
        project = result["projects"][0]
        partial = project["partial_record_review"]
        self.assertEqual(project["distinct_project_test_identities"], 0)
        self.assertEqual(project["recorded_known_pass_or_adverse"], {"adverse": 0, "known": 0})
        self.assertEqual(partial["eligible_aggregate_samples_contributed"], 0)
        for slot in partial["partial_slots"]:
            self.assertEqual(slot["observed_record_counts"]["test_total_mismatch_examples"],
                             [{"container": "testsuite", "declared_tests": 5, "recorded_tests": 2}])
        pair = partial["adjacent_pairs"][0]
        self.assertEqual(pair["gate_status"], "inconclusive")
        c = pair["comparison"]
        self.assertEqual(c["matched_unambiguous_record_identities"], 2)
        self.assertEqual({k: v for k, v in c["change_counts"].items() if v}, {"regression": 1, "unchanged": 1})
        self.assertEqual(c["changed_record_details"][0]["display_identity"]["name"], "test_s")
        self.assertNotIn("timing", c)
        self.assertNotIn("duration_seconds", c["changed_record_details"][0])
        default = portfolio.analyze_portfolio([portfolio.ProjectSeries("project", paths)], same_scope=True)
        self.assertEqual(result["totals"], default["totals"])
        both = self.review(paths, outcome_review=True)
        self.assertEqual(both["schema"], portfolio.OUTCOME_AND_PARTIAL_SCHEMA)
        self.assertEqual(both["totals"], default["totals"])
        self.assertEqual(both["projects"][0]["outcome_change_review"]["identity_counts"]["scoped_identities"], 0)

    def test_partial_review_retains_captured_records_without_rereading_default_unchanged(self):
        paths = [self.fixture("base"), self.fixture("head")]
        with patch.object(analytics, "read_selected_bytes", wraps=analytics.read_selected_bytes) as read:
            self.review(paths)
        self.assertEqual(read.call_count, 2)
        runs, _ = analytics._read_runs(paths)
        self.assertTrue(all(row.diagnostic_report is None for row in runs))
        for row in runs:
            self.assertNotIn("diagnostic_report", row.view())

    def test_gap_and_copy_slots_block_adjacent_pairs_without_bridging(self):
        base, head = self.fixture("base"), self.fixture("head")
        result = self.review([base, None, head, head])["projects"][0]["partial_record_review"]
        self.assertEqual([p["slot"] for p in result["partial_slots"]], [1, 3])
        pairs = result["adjacent_pairs"]
        self.assertEqual([(p["before_slot"], p["after_slot"]) for p in pairs], [(1, 2), (2, 3), (3, 4)])
        for pair in pairs:
            self.assertEqual(pair["status"], "not_compared")
            self.assertEqual(pair["reason"], "adjacent_report_unavailable_or_duplicate")
            self.assertIsNone(pair["comparison"])

    def test_retry_marked_record_blocks_pair_rather_than_inferring_parent_execution(self):
        retry = self.root / "retry.xml"
        retry.write_text('<testsuite name="S" tests="2"><testcase classname="C" name="t">'
                         '<flakyFailure/></testcase></testsuite>', encoding="utf-8")
        review = self.review([self.fixture("base"), retry])["projects"][0]["partial_record_review"]
        self.assertEqual(review["adjacent_pairs"][0]["reason"], "retry_marked_records_present")
        self.assertIsNone(review["adjacent_pairs"][0]["comparison"])

    def test_ambiguous_record_groups_not_promoted_to_matching_regressions(self):
        before, after = self.root / "before.xml", self.root / "after.xml"
        before.write_text('<testsuite name="S" tests="3"><testcase classname="C" name="t"/>'
                          '<testcase classname="C" name="t"/></testsuite>', encoding="utf-8")
        after.write_text('<testsuite name="S" tests="2"><testcase classname="C" name="t">'
                         '<failure/></testcase></testsuite>', encoding="utf-8")
        review = self.review([before, after])["projects"][0]["partial_record_review"]["adjacent_pairs"][0]["comparison"]
        self.assertEqual(review["matched_unambiguous_record_identities"], 0)
        self.assertEqual(review["change_counts"]["ambiguous_identity"], 1)
        self.assertEqual(review["change_counts"]["regression"], 0)
        self.assertEqual(review["changed_record_details"][0]["before_record_count"], 2)

    def test_detail_cap_does_not_truncate_change_counts(self):
        n = portfolio.PARTIAL_REVIEW_ROWS + 2
        before, after = self.root / "before.xml", self.root / "after.xml"
        for path, child in ((before, ""), (after, "<failure/>")):
            cases = "".join(f'<testcase classname="C" name="t{i}">{child}</testcase>' for i in range(n))
            path.write_text(f'<testsuite name="S" tests="{n+1}">{cases}</testsuite>', encoding="utf-8")
        comp = self.review([before, after])["projects"][0]["partial_record_review"]["adjacent_pairs"][0]["comparison"]
        self.assertEqual(comp["change_counts"]["regression"], n)
        self.assertEqual(len(comp["changed_record_details"]), portfolio.PARTIAL_REVIEW_ROWS)
        self.assertEqual(comp["omitted_changed_record_details"], 2)

    def test_cli_partial_review_requires_json_and_keeps_incomplete_exit(self):
        manifest = self.root / "manifest.json"
        manifest.write_text(json.dumps({"projects": [{"project": "x", "reports": [str(self.fixture("base")), str(self.fixture("head"))]}]}))
        args = [sys.executable, str(ROOT / "coverwhy_test_portfolio.py"), str(manifest), "--same-scope-per-project", "--partial-review"]
        missing = subprocess.run(args, capture_output=True, text=True, timeout=12)
        self.assertEqual(missing.returncode, 2)
        self.assertIn("Use --help", missing.stderr)
        hint = subprocess.run(args[:2] + ["--help"], capture_output=True, text=True, timeout=12)
        self.assertIn("requires --json", hint.stdout)
        result = subprocess.run(args + ["--json"], capture_output=True, text=True, timeout=12)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(json.loads(result.stdout)["schema"], portfolio.PARTIAL_REVIEW_SCHEMA)


if __name__ == "__main__":
    unittest.main()
