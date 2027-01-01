"""Deterministic controls for the source-only local JUnit analytics preview."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

import coverwhy_test_analytics as analytics

ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / "tests/fixtures/junit"


def case(name: str = "test_check", outcome: str = "passed", duration: Optional[str] = "1",
         classname: str = "sample", file: str = "") -> tuple[str, str, Optional[str], str, str]:
    return name, outcome, duration, classname, file


class LocalAnalyticsTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory(prefix="cw-local-analytics-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.serial = 0

    def write(self, data: bytes) -> Path:
        self.serial += 1
        name = self.root / f"results-{self.serial}.xml"
        name.write_bytes(data)
        return name

    def report(self, records, *, package="", suite_name="unit", declared=None, unchecked=False) -> Path:
        # Root attributes make independently supplied controlled snapshots
        # byte-distinct without pretending that this proves independent runs.
        xml = ET.Element("testsuites", {"name": "project", "id": str(self.serial + 1)})
        suite = ET.SubElement(xml, "testsuite", {"name": suite_name, "package": package})
        if not unchecked:
            suite.set("tests", str(len(records) if declared is None else declared))
        for name, outcome, duration, classname, file in records:
            attrs = {"name": name, "classname": classname}
            if file:
                attrs["file"] = file
            if duration is not None:
                attrs["time"] = duration
            if outcome == "unknown":
                attrs["status"] = "unknown"
            element = ET.SubElement(suite, "testcase", attrs)
            if outcome in ("failure", "error", "skipped"):
                ET.SubElement(element, outcome)
            elif outcome == "retry_failure":
                ET.SubElement(element, "failure")
                ET.SubElement(element, "rerunFailure")
            elif outcome == "retry_unknown":
                ET.SubElement(element, "flakyFailure")
        return self.write(ET.tostring(xml))

    def subject(self, *outcomes: str) -> list[Path]:
        return [self.report([case(outcome=o)]) for o in outcomes]

    def analyze(self, reports, limit=analytics.DEFAULT_ROWS):
        return analytics.analyze(reports, same_scope=True, limit=limit)

    def test_alternating_known_results_is_observation_not_verified_flakiness(self):
        result = self.analyze(self.subject("passed", "failure", "passed", "error"))
        row = result["tests"][0]
        self.assertEqual(row["states_in_supplied_run_order"], ["passed", "failure", "passed", "error"])
        self.assertEqual(row["adjacent_pass_adverse_changes"], 3)
        self.assertTrue(row["alternation_candidate"])
        self.assertTrue(row["recurrent_adverse_candidate"])
        self.assertEqual((row["recorded_adverse_observations"], row["known_pass_or_adverse_observations"]), (2, 4))
        self.assertFalse(result["scope_verified"])
        self.assertFalse(result["independent_executions_verified"])
        self.assertTrue(result["advisory_only"])

    def test_distinct_failure_recurrence_without_alternation(self):
        row = self.analyze(self.subject("failure", "error", "failure"))["tests"][0]
        self.assertTrue(row["recurrent_adverse_candidate"])
        self.assertFalse(row["alternation_candidate"])
        self.assertEqual(row["adjacent_pass_adverse_changes"], 0)
        self.assertEqual(row["known_pass_or_adverse_observations"], 3)
        self.assertEqual(row["duration_distribution"]["positive_samples"], 0)

    def test_copied_pass_report_does_not_create_new_execution_or_flips(self):
        a, b, later = self.subject("passed", "failure", "failure")
        copied = self.write(a.read_bytes())
        result = self.analyze([a, b, copied, later])
        row = result["tests"][0]
        self.assertEqual(result["run_counts"]["duplicate"], 1)
        self.assertEqual(result["runs"][2]["duplicate_of"], 1)
        self.assertEqual(row["state_counts"]["duplicate"], 1)
        self.assertEqual(row["state_counts"]["passed"], 1)
        self.assertEqual(row["state_counts"]["failure"], 2)
        self.assertEqual(row["adjacent_pass_adverse_changes"], 1)
        self.assertFalse(row["alternation_candidate"])
        self.assertEqual(row["duration_distribution"]["positive_samples"], 1)

    def test_gap_does_not_join_two_one_way_changes_into_alternation(self):
        reports = self.subject("passed", "failure") + [self.root / "unavailable.xml"] + self.subject("passed", "failure")
        result = self.analyze(reports)
        row = result["tests"][0]
        self.assertEqual(result["status"], "evidence_incomplete")
        self.assertEqual(row["adjacent_pass_adverse_changes"], 2)
        self.assertEqual(row["maximum_changes_in_uninterrupted_known_segment"], 1)
        self.assertFalse(row["alternation_candidate"])
        self.assertEqual(row["state_counts"]["unavailable"], 1)
        self.assertEqual(row["known_pass_or_adverse_observations"], 4)

    def test_missing_identity_distinguished_from_entire_unavailable_run(self):
        reports = self.subject("passed") + [self.report([case("other")]), self.root / "missing.xml"] + self.subject("failure")
        result = self.analyze(reports)
        row = next(r for r in result["tests"] if r["display_identity"]["name"] == "test_check")
        self.assertEqual(row["states_in_supplied_run_order"], ["passed", "missing", "unavailable", "failure"])
        self.assertEqual(row["adjacent_pass_adverse_changes"], 0)
        self.assertEqual(row["known_pass_or_adverse_observations"], 2)
        self.assertEqual(row["duration_trend"]["status"], "inconclusive_evidence_gap")

    def test_retry_unknown_skip_are_not_definite_single_execution_samples(self):
        result = self.analyze(self.subject("passed", "retry_failure", "retry_unknown", "unknown", "skipped", "failure"))
        row = result["tests"][0]
        self.assertEqual(row["states_in_supplied_run_order"], ["passed", "retry:failure", "retry:unknown", "unknown", "skipped", "failure"])
        self.assertEqual(row["retry_marked_outcomes"]["failure"], 1)
        self.assertEqual(row["retry_marked_outcomes"]["unknown"], 1)
        self.assertEqual(result["runs"][1]["recorded"]["outcomes"]["failure"], 1)
        self.assertEqual(row["known_pass_or_adverse_observations"], 2)
        self.assertEqual(row["recorded_adverse_observations"], 1)
        self.assertEqual(row["adjacent_pass_adverse_changes"], 0)
        self.assertFalse(row["alternation_candidate"])

    def test_partial_and_unchecked_suite_evidence_not_sampled(self):
        reports = self.subject("passed") + [self.report([case(outcome="failure")], declared=3),
                  self.report([case(outcome="failure")], unchecked=True)] + self.subject("passed")
        result = self.analyze(reports)
        row = result["tests"][0]
        self.assertEqual(result["run_counts"]["partial"], 2)
        self.assertEqual(result["runs"][1]["recorded"]["summary_mismatches"], 1)
        self.assertEqual(result["runs"][2]["recorded"]["suites_without_tests_count"], 1)
        self.assertEqual(row["states_in_supplied_run_order"], ["passed", "partial", "partial", "passed"])
        self.assertEqual(row["recorded_adverse_observations"], 0)
        self.assertEqual(row["known_pass_or_adverse_observations"], 2)

    def test_duplicate_and_unidentifiable_names_not_followed_as_independent_tests(self):
        a = self.report([case(), case("unknown", classname=""), case("ambiguous"), case("ambiguous")])
        b = self.report([case(outcome="failure"), case(outcome="passed"), case("unknown", classname=""),
                         case("ambiguous"), case("ambiguous")])
        result = self.analyze([a, b])
        self.assertEqual(result["summary"]["test_identities"], 1)
        self.assertEqual(result["runs"][0]["recorded"]["unidentifiable_records"], 1)
        self.assertEqual(result["runs"][1]["recorded"]["duplicate_identity_groups"], 2)
        row = result["tests"][0]
        self.assertEqual(row["states_in_supplied_run_order"], ["passed", "ambiguous"])
        self.assertEqual(row["recorded_adverse_observations"], 0)
        self.assertEqual(row["known_pass_or_adverse_observations"], 1)

    def test_exact_suite_package_and_file_keep_separate_identities(self):
        reports = [self.report([case(file="a.py")], package="a"), self.report([case(file="b.py")], package="b"),
                   self.report([case(file="a.py", outcome="failure")], package="a")]
        result = self.analyze(reports)
        self.assertEqual(result["summary"]["test_identities"], 2)
        self.assertEqual(result["summary"]["suite_groups"], 2)
        by_package = {r["display_suite"]["path"][-1]["package"]: r for r in result["suites"]}
        self.assertEqual(by_package["a"]["test_identity_run_slot_counts"]["failure"], 1)
        self.assertEqual(by_package["b"]["test_identity_run_slot_counts"]["failure"], 0)
        self.assertEqual(sum(r["distinct_test_identities"] for r in result["suites"]), 2)

    def test_identical_clipped_display_never_pairs_distinct_long_names(self):
        prefix = "x" * 170
        result = self.analyze([self.report([case(prefix+"A", outcome="failure")]), self.report([case(prefix+"B")])])
        a,b = result["tests"]
        self.assertEqual(a["display_identity"]["name"], b["display_identity"]["name"])
        self.assertTrue(a["display_identity"]["display_truncated"])
        self.assertNotEqual(a["identity_slot"], b["identity_slot"])
        self.assertFalse(a["alternation_candidate"] or b["alternation_candidate"])
        self.assertEqual(a["state_counts"]["missing"], 1)
        self.assertEqual(b["state_counts"]["missing"], 1)

    def test_nearest_rank_positive_p50_p95_and_small_sample_withholding(self):
        reports = [self.report([case(duration=str(n))]) for n in range(1, 21)]
        row = self.analyze(reports)["tests"][0]
        self.assertEqual(row["duration_distribution"]["positive_samples"], 20)
        self.assertEqual(row["duration_distribution"]["p50_seconds"], "10")
        self.assertEqual(row["duration_distribution"]["p95_seconds"], "19")
        self.assertEqual(row["duration_distribution"]["maximum_seconds"], "20")
        self.assertIsNone(self.analyze(reports[:-1])["tests"][0]["duration_distribution"]["p95_seconds"])

    def test_suite_duration_distribution_pools_observations_not_wall_time(self):
        reports = [self.report([case("a", duration="1"), case("b", duration="10")]),
                   self.report([case("a", duration="2"), case("b", duration="20")])]
        result = self.analyze(reports)
        suite = result["suites"][0]
        dist = suite["pooled_passing_test_record_duration_distribution"]
        self.assertEqual(suite["distinct_test_identities"], 2)
        self.assertEqual(dist["positive_samples"], 4)
        self.assertEqual(dist["p50_seconds"], "2")
        self.assertEqual(dist["maximum_seconds"], "20")

    def test_slower_faster_overlap_ties_and_absolute_floor(self):
        matrix = [(["1", "1.1", "1.2", "2", "2.1", "2.2"], "slower_candidate"),
                  (["2", "2.1", "2.2", "1", "1.1", "1.2"], "faster_candidate"),
                  (["1", "1", "2", "2", "3", "4"], "no_separated_shift"),
                  (["0.01", "0.02", "0.03", "0.04", "0.05", "0.06"], "no_separated_shift"),
                  (["1", "1.1", "1.2", "2", "2.1"], "insufficient_samples")]
        for values, expected in matrix:
            with self.subTest(values=values):
                reports = [self.report([case(duration=v)]) for v in values]
                row = self.analyze(reports)["tests"][0]
                self.assertEqual(row["duration_trend"]["status"], expected)

    def test_zero_and_missing_times_excluded_from_distributions_and_trends(self):
        reports = [self.report([case(duration=v)]) for v in ("1", "1.1", "0", "2", None, "2.2", "3")]
        row = self.analyze(reports)["tests"][0]
        dist = row["duration_distribution"]
        self.assertEqual((dist["positive_samples"], dist["zero_duration_passing_records"], dist["missing_duration_passing_records"]), (5, 1, 1))
        self.assertEqual(dist["p50_seconds"], "2")
        self.assertEqual(row["duration_trend"]["status"], "inconclusive_evidence_gap")

    def test_malformed_and_over_legacy_identity_limit_do_not_become_lossy_pairs(self):
        a = self.report([case(name="n"*2049)])
        b = self.write(b"<coverage/>")
        c = self.report([case(name="n"*2048)])
        result = self.analyze([a, b, c])
        self.assertEqual(result["run_counts"]["unavailable"], 2)
        self.assertEqual(result["status"], "insufficient_distinct_observed_reports")
        self.assertEqual(result["summary"]["test_identities"], 1)
        self.assertEqual(result["tests"][0]["state_counts"]["unavailable"], 2)

    def test_row_limits_keep_summary_counts_and_explicit_series_resource_block(self):
        a,b = [self.report([case("a"), case("b"), case("c")]) for _ in range(2)]
        result = self.analyze([a,b], limit=1)
        self.assertEqual(result["summary"]["test_identities"], 3)
        self.assertEqual(len(result["tests"]), 1)
        self.assertEqual(result["omitted_test_rows"], 2)
        with patch.object(analytics,"MAX_RECORDS",4):
            capped = self.analyze([a,b,a])
        self.assertEqual(capped["runs"][1]["issues"], ["series_record_limit"])
        self.assertEqual(capped["runs"][2]["issues"], ["series_resource_limit"])
        self.assertEqual(capped["run_counts"]["observed"], 1)
        self.assertEqual(capped["tests"][0]["state_counts"]["unavailable"], 2)
        with patch.object(analytics,"MAX_IDENTITIES",2):
            capped = self.analyze([a,b])
        self.assertEqual(capped["runs"][0]["issues"], ["series_identity_count_limit"])
        self.assertEqual(capped["summary"]["test_identities"], 0)
        with patch.object(analytics,"MAX_INPUT_BYTES",a.stat().st_size):
            capped = self.analyze([a,b])
        self.assertEqual(capped["runs"][1]["issues"], ["series_resource_limit"])

    def test_native_saved_pytest_and_node_fixtures_have_expected_report_counts(self):
        for runner in ("pytest", "node"):
            with self.subTest(runner=runner):
                result = self.analyze([FIXTURES / f"{runner}.base.junit", FIXTURES / f"{runner}.head.junit"])
                self.assertEqual(result["run_counts"]["observed"], 2)
                self.assertEqual([r["recorded"]["records"] for r in result["runs"]], [6,5])
                self.assertEqual([r["recorded"]["outcomes"]["failure"] for r in result["runs"]], [1,1])
                self.assertEqual(result["summary"]["test_identities"], 7)
                self.assertEqual(result["summary"]["alternation_candidates"], 0)

    def test_cli_scope_required_before_reads_and_no_observed_report_returns_two(self):
        reports = self.subject("passed", "failure")
        with patch.object(analytics,"read_selected_bytes",side_effect=AssertionError("read before scope")):
            with self.assertRaises(ValueError):
                analytics.analyze(reports)
        args=[sys.executable,"-B","-m","coverwhy_test_analytics"]
        env={**os.environ,"PYTHONDONTWRITEBYTECODE":"1"}
        p=subprocess.run(args+list(map(str,reports)),cwd=ROOT,env=env,capture_output=True,text=True,timeout=15)
        self.assertEqual(p.returncode,2)
        self.assertNotIn(str(self.root),p.stderr)
        p=subprocess.run(args+["--same-scope","--json",str(self.root/"missing-1.xml"),str(self.root/"missing-2.xml")],
                         cwd=ROOT,env=env,capture_output=True,text=True,timeout=15)
        self.assertEqual(p.returncode,2)
        self.assertEqual(json.loads(p.stdout)["run_counts"]["unavailable"],2)
        p=subprocess.run(args+["--same-scope",*map(str,reports)],cwd=ROOT,env=env,capture_output=True,text=True,timeout=15)
        self.assertEqual(p.returncode,0)
        self.assertIn("advisory only",p.stdout)
        self.assertIn("Suite 1",p.stdout)
        self.assertNotIn(str(self.root),p.stdout)


if __name__ == "__main__":
    unittest.main()
