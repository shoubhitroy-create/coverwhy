"""Ordinary explicit Playwright producer identity in project timing windows."""
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest
from xml.etree import ElementTree as ET

import coverwhy_test_portfolio_timing as timing

ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / "tests/fixtures/junit"


class TimingPlaywrightTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.serial = 0

    def write_report(self, values, *, mismatch=False):
        self.serial += 1
        container = ET.Element("testsuites", id=str(self.serial))
        for host, duration in values:
            attributes = {"name": "S", "tests": "2" if mismatch else "1"}
            if host is not None:
                attributes["hostname"] = host
            suite = ET.SubElement(container, "testsuite", attributes)
            ET.SubElement(suite, "testcase", name="same", classname="C", time=duration)
        path = self.root / f"{self.serial}.xml"
        path.write_bytes(ET.tostring(container))
        return path

    def analyze(self, *projects):
        return timing.analyze_windows(list(projects), same_scope=True, disjoint_windows=True)

    def test_opposite_producer_projects_require_explicit_mode(self):
        early = [self.write_report([("chromium", a), ("firefox", b)])
                 for a, b in zip(("0.2", "0.21", "0.22"), ("0.6", "0.65", "0.7"))]
        late = [self.write_report([("chromium", a), ("firefox", b)])
                for a, b in zip(("0.6", "0.65", "0.7"), ("0.2", "0.21", "0.22"))]
        default, opted = self.analyze(timing.ProjectWindows("default", early, late),
                                      timing.ProjectWindows("opted", early, late, True))["projects"]
        self.assertNotIn("suite_hostname_is_project", default)
        self.assertEqual(default["summary"]["matched_unambiguous_observed_identities"], 0)
        self.assertIn("no_unambiguous_matched_identities", default["blockers"])
        self.assertTrue(opted["suite_hostname_is_project"])
        self.assertEqual(opted["summary"]["eligible_matched_timing_identities"], 2)
        by_project = {r["display_identity"]["suite"]["path"][0]["name"]: r["timing"] for r in opted["matched_tests"]}
        self.assertEqual(by_project["chromium"]["status"], "slower_candidate")
        self.assertEqual(by_project["firefox"]["status"], "faster_candidate")
        for record in by_project.values():
            self.assertEqual(record["baseline_positive_samples"], 3)
            self.assertEqual(record["candidate_positive_samples"], 3)

    def test_native_sparse_pairs_remain_blocked_despite_exact_identity_counts(self):
        before = [FIXTURES / "playwright-projects.base.junit", None]
        after = [FIXTURES / "playwright-projects.head.junit", None]
        default, opted = self.analyze(timing.ProjectWindows("default", before, after),
                                      timing.ProjectWindows("opted", before, after, True))["projects"]
        self.assertEqual(default["summary"]["matched_unambiguous_observed_identities"], 0)
        self.assertEqual(opted["summary"]["matched_unambiguous_observed_identities"], 8)
        self.assertEqual(opted["summary"]["eligible_matched_timing_identities"], 0)
        self.assertEqual(opted["matched_tests"], [])
        self.assertIn("insufficient_distinct_observed_reports", opted["blockers"])
        self.assertIn("partial_or_unavailable_report_slots", opted["blockers"])

    def test_default_machine_hostname_changes_not_inferred_as_project(self):
        before = [self.write_report([("worker-one", v)]) for v in ("0.2", "0.21", "0.22")]
        after = [self.write_report([("worker-two", v)]) for v in ("0.6", "0.65", "0.7")]
        default, opted = self.analyze(timing.ProjectWindows("default", before, after),
                                      timing.ProjectWindows("opted", before, after, True))["projects"]
        self.assertEqual(default["summary"]["eligible_matched_timing_identities"], 1)
        self.assertEqual(opted["summary"]["matched_unambiguous_observed_identities"], 0)
        self.assertIn("no_unambiguous_matched_identities", opted["blockers"])

    def test_project_layout_and_partial_duplicate_evidence_blocks_flagged_project(self):
        before = [self.write_report([("chromium", v)]) for v in ("0.2", "0.21", "0.22")]
        after = [self.write_report([("chromium", v)]) for v in ("0.6", "0.65", "0.7")]
        missing = self.write_report([(None, "0.2")])
        partial = self.write_report([("chromium", "0.4")], mismatch=True)
        projects = self.analyze(timing.ProjectWindows("a-missing", before, [missing, *after], True),
                                timing.ProjectWindows("b-partial", before, [partial, *after], True),
                                timing.ProjectWindows("c-copy", before, [before[0], *after], True))["projects"]
        for row in projects:
            self.assertEqual(row["status"], "window_comparison_blocked")
            self.assertEqual(row["matched_tests"], [])
        self.assertIn("suite_project_hostname_layout_unavailable", projects[0]["after"]["runs"][0]["issues"])
        self.assertEqual(projects[1]["after"]["run_counts"]["partial"], 1)
        self.assertIn("same_report_bytes_across_windows", projects[2]["blockers"])

    def test_manifest_explicit_bool_and_default_false_output(self):
        before = [str(self.write_report([("chromium", v), ("firefox", v)])) for v in ("0.2", "0.21", "0.22")]
        after = [str(self.write_report([("chromium", v), ("firefox", v)])) for v in ("0.6", "0.65", "0.7")]
        path = self.root / "manifest.json"
        args = [sys.executable, str(ROOT / "coverwhy_test_portfolio_timing.py"), str(path),
                "--same-scope-per-project", "--disjoint-windows"]
        def run(flag=None):
            row = {"project": "one", "before_reports": before, "after_reports": after}
            if flag is not None:
                row["suite_hostname_is_project"] = flag
            path.write_text(json.dumps({"projects": [row]}))
            return subprocess.run(args, capture_output=True, timeout=15)
        default, explicit_false = run(), run(False)
        self.assertEqual(default.stdout, explicit_false.stdout)
        self.assertEqual((default.returncode, explicit_false.returncode), (2, 2))
        true = run(True)
        self.assertEqual(true.returncode, 0)
        self.assertEqual(json.loads(true.stdout)["projects"][0]["summary"]["eligible_matched_timing_identities"], 2)
        bad = run("true")
        self.assertEqual(bad.returncode, 2)
        self.assertEqual(json.loads(bad.stdout)["status"], "input_rejected")


if __name__ == "__main__":
    unittest.main()
