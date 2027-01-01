"""Ordinary project-scoped timing window observations."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from xml.etree import ElementTree as ET

import coverwhy_test_portfolio_timing as timing

ROOT = Path(__file__).resolve().parent


class PortfolioTimingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.serial = 0

    def report(self, records):
        self.serial += 1
        suite = ET.Element("testsuite", name="S", id=str(self.serial), tests=str(len(records)))
        for name, status, duration in records:
            attrs = {"classname": "C", "name": name}
            if duration is not None:
                attrs["time"] = duration
            node = ET.SubElement(suite, "testcase", attrs)
            if status in ("failure", "error", "skipped"):
                ET.SubElement(node, status)
            elif status == "retry":
                ET.SubElement(node, "flakyFailure")
        path = self.root / f"{self.serial}.xml"
        path.write_bytes(ET.tostring(suite))
        return path

    def series(self, values, names=("same",)):
        return [self.report([(name, "passed", t) for name in names]) for t in values]

    def analyze(self, *projects, limit=20):
        return timing.analyze_windows(list(projects), same_scope=True, disjoint_windows=True, limit=limit)

    def test_opposite_project_timing_shifts_are_not_pooled(self):
        slow = timing.ProjectWindows("a", self.series(("0.2", "0.22", "0.25")), self.series(("0.6", "0.65", "0.7")))
        fast = timing.ProjectWindows("b", self.series(("0.6", "0.65", "0.7")), self.series(("0.2", "0.22", "0.25")))
        report = self.analyze(slow, fast)
        self.assertEqual(report["status"], "observations")
        a, b = (project["matched_tests"][0]["timing"] for project in report["projects"])
        self.assertEqual((a["status"], b["status"]), ("slower_candidate", "faster_candidate"))
        self.assertEqual((a["p50_delta_seconds"], b["p50_delta_seconds"]), ("0.43", "-0.43"))
        for row in (a, b):
            self.assertEqual((row["baseline_positive_samples"], row["candidate_positive_samples"]), (3, 3))
            self.assertIsNone(row["p95_delta_seconds"])
        totals = report["totals"]
        self.assertEqual(totals["project_scoped_identity_counts"]["eligible_matched_timing_identities"], 2)
        self.assertEqual(totals["project_scoped_timing_disposition_counts"]["slower_candidate"], 1)
        self.assertEqual(totals["project_scoped_timing_disposition_counts"]["faster_candidate"], 1)
        self.assertNotIn("p50_delta_seconds", totals)
        self.assertFalse(report["independent_executions_verified"])

    def test_gaps_and_sparse_counts_remain_excluded(self):
        before = self.series(("0.2", "0.21", "0.22"), names=("stable", "gap", "one-side"))
        after = [self.report([("stable", "passed", "0.6"), ("gap", "passed", "0.7")]),
                 self.report([("stable", "passed", "0.65"), ("gap", "passed", "0")]),
                 self.report([("stable", "passed", "0.7"), ("gap", "passed", None)])]
        project = timing.ProjectWindows("gaps", before, after)
        sparse = timing.ProjectWindows("sparse", self.series(("0.2", "0.21")), self.series(("0.6", "0.65", "0.7")))
        report = self.analyze(project, sparse)
        a, b = report["projects"]
        self.assertEqual(report["status"], "evidence_incomplete")
        self.assertEqual(a["summary"]["before_only_unambiguous_observed_identities"], 1)
        self.assertEqual(a["summary"]["eligible_matched_timing_identities"], 1)
        gap = next(r for r in a["matched_tests"] if r["display_identity"]["name"] == "gap")
        self.assertEqual(gap["timing"]["status"], "inconclusive_evidence_gap")
        self.assertIsNone(gap["timing"]["p50_delta_seconds"])
        self.assertEqual(gap["after_duration_distribution"]["positive_samples"], 1)
        self.assertEqual(gap["after_duration_distribution"]["zero_duration_passing_records"], 1)
        self.assertEqual(gap["after_duration_distribution"]["missing_duration_passing_records"], 1)
        self.assertEqual(b["matched_tests"][0]["timing"]["status"], "insufficient_samples")

    def test_cross_window_copy_blocks_project_but_inside_window_copy_not_new_sample(self):
        before = self.series(("0.2", "0.21", "0.22"))
        after = self.series(("0.6", "0.65", "0.7"))
        cross = timing.ProjectWindows("cross", before, [before[0], *after])
        inside = timing.ProjectWindows("inside", [before[0], before[0], *before[1:]], after)
        blocked, observed = self.analyze(cross, inside)["projects"]
        self.assertEqual(blocked["blockers"], ["same_report_bytes_across_windows"])
        self.assertEqual(blocked["cross_window_duplicate_slots"], [4])
        self.assertEqual(blocked["matched_tests"], [])
        self.assertEqual(blocked["summary"]["not_compared_due_to_project_blockers"], 1)
        self.assertEqual(observed["before"]["run_counts"]["duplicate"], 1)
        self.assertEqual(observed["matched_tests"][0]["timing"]["baseline_positive_samples"], 3)
        self.assertEqual(observed["matched_tests"][0]["timing"]["status"], "slower_candidate")

    def test_partial_and_unprovided_slots_block_only_affected_projects(self):
        before = self.series(("0.2", "0.21", "0.22"))
        after = self.series(("0.6", "0.65", "0.7"))
        partial = ROOT / "tests/fixtures/junit/pytest-subtests.base.junit"
        a = timing.ProjectWindows("a-partial", [*before, partial], after)
        b = timing.ProjectWindows("b-missing", before, [*after, None])
        c = timing.ProjectWindows("c-complete", before, after)
        projects = self.analyze(a, b, c)["projects"]
        for row in projects[:2]:
            self.assertIn("partial_or_unavailable_report_slots", row["blockers"])
            self.assertEqual(row["matched_tests"], [])
        self.assertEqual(projects[0]["before"]["run_counts"]["partial"], 1)
        self.assertEqual(projects[1]["after"]["run_counts"]["unavailable"], 1)
        self.assertEqual(projects[2]["summary"]["eligible_matched_timing_identities"], 1)

    def test_detail_limit_does_not_truncate_summary(self):
        before = self.series(("0.2", "0.21", "0.22"), names=("a", "b"))
        after = self.series(("0.6", "0.65", "0.7"), names=("a", "b"))
        row = self.analyze(timing.ProjectWindows("one", before, after), limit=1)["projects"][0]
        self.assertEqual(row["summary"]["timing_disposition_counts"]["slower_candidate"], 2)
        self.assertEqual(len(row["matched_tests"]), 1)
        self.assertEqual(row["omitted_matched_rows"], 1)

    def test_cli_explicit_windows_and_scopes(self):
        before = self.series(("0.2", "0.21", "0.22"))
        after = self.series(("0.6", "0.65", "0.7"))
        p = self.root / "manifest.json"
        p.write_text(json.dumps({"projects": [{"project": "one", "before_reports": list(map(str, before)),
                                               "after_reports": list(map(str, after))}]}))
        args = [sys.executable, str(ROOT / "coverwhy_test_portfolio_timing.py"), str(p),
                "--same-scope-per-project", "--disjoint-windows"]
        process = subprocess.run(args, capture_output=True, text=True, timeout=12)
        self.assertEqual(process.returncode, 0, process.stderr)
        report = json.loads(process.stdout)
        self.assertEqual(report["schema"], timing.SCHEMA)
        self.assertEqual(report["totals"]["project_scoped_timing_disposition_counts"]["slower_candidate"], 1)


if __name__ == "__main__":
    unittest.main()
