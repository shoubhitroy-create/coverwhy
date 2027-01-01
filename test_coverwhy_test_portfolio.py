"""Ordinary native-fixture and controlled scope checks for local test portfolios."""
from collections import Counter
from decimal import Decimal
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from xml.etree import ElementTree as ET

import coverwhy_test_portfolio as portfolio

ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / "tests" / "fixtures" / "junit"


def fixture_pair(name):
    return [FIXTURES / f"{name}.{side}.junit" for side in ("base", "head")]


def oracle_cases(path):
    """Independent XML enumeration for these ordinary unique-identity fixtures."""
    records = {}

    def visit(element, ancestry=()):
        if element.tag in ("testsuite", "testsuites"):
            label = (element.tag, element.get("name", ""), element.get("package", ""))
            if element.tag == "testsuite" or label[1] or label[2]:
                ancestry += (label,)
            for child in element:
                visit(child, ancestry)
        elif element.tag == "testcase":
            key = (ancestry, element.get("classname", ""), element.get("file", ""), element.get("name"))
            assert key not in records
            outcome = next((o for o in ("failure", "error", "skipped") if element.find(o) is not None), "passed")
            duration = Decimal(element.get("time")) if "time" in element.attrib else None
            records[key] = outcome, duration

    visit(ET.parse(path).getroot())
    return records


class PortfolioTests(unittest.TestCase):
    def analyze(self, *series):
        return portfolio.analyze_portfolio(list(series), same_scope=True)

    def test_native_fixtures_match_independent_xml_counts_and_timing(self):
        result = self.analyze(*(portfolio.ProjectSeries(name, fixture_pair(name)) for name in ("pytest", "node")))
        summed = Counter()
        positive_total = zero_total = missing_duration_total = 0
        for project in result["projects"]:
            paths = fixture_pair(project["project"])
            runs = [oracle_cases(path) for path in paths]
            registry = set().union(*(run.keys() for run in runs))
            states = Counter()
            positive = []
            zero = missing_duration = 0
            for run in runs:
                for key in registry:
                    status, duration = run.get(key, ("missing", None))
                    states[status] += 1
                    if status == "passed":
                        if duration is None:
                            missing_duration += 1
                        elif duration == 0:
                            zero += 1
                        else:
                            positive.append(duration)
            summed.update(states)
            self.assertEqual(project["distinct_project_test_identities"], len(registry))
            self.assertEqual(project["identity_run_slot_counts"], {k: states[k] for k in project["identity_run_slot_counts"]})
            expected_adverse = states["failure"] + states["error"]
            self.assertEqual(project["recorded_known_pass_or_adverse"],
                             {"adverse": expected_adverse, "known": expected_adverse + states["passed"]})
            dist = project["timing"]["pooled_positive_passing_record_distribution"]
            self.assertEqual(dist["positive_samples"], len(positive))
            self.assertEqual(dist["zero_duration_passing_records"], zero)
            self.assertEqual(dist["missing_duration_passing_records"], missing_duration)
            self.assertEqual(Decimal(dist["p50_seconds"]), sorted(positive)[(len(positive) - 1) // 2])
            positive_total += len(positive)
            zero_total += zero
            missing_duration_total += missing_duration
        totals = result["totals"]
        self.assertEqual(totals["project_scoped_identity_run_slot_counts"],
                         {k: summed[k] for k in totals["project_scoped_identity_run_slot_counts"]})
        self.assertEqual(totals["passing_record_timing_sample_counts"], {
            "positive_samples": positive_total, "zero_duration_passing_records": zero_total,
            "missing_duration_passing_records": missing_duration_total,
        })
        self.assertNotIn("p50_seconds", totals["passing_record_timing_sample_counts"])
        self.assertFalse(result["cross_project_comparability_verified"])

    def test_same_names_and_report_bytes_stay_scoped_duplicate_copy_excluded_within_project(self):
        base, head = fixture_pair("pytest")
        result = self.analyze(portfolio.ProjectSeries("one", [None, base, base, head]),
                              portfolio.ProjectSeries("two", [base, head]))
        one, two = result["projects"]
        self.assertEqual(one["runs"][2]["duplicate_of"], 2)
        self.assertEqual(one["runs"][0]["issues"], ["report_not_supplied"])
        self.assertEqual(one["run_counts"], {"observed": 2, "partial": 0, "unavailable": 1, "duplicate": 1})
        self.assertEqual(two["run_counts"], {"observed": 2, "partial": 0, "unavailable": 0, "duplicate": 0})
        self.assertEqual(one["distinct_project_test_identities"], two["distinct_project_test_identities"])
        self.assertEqual(one["recorded_known_pass_or_adverse"], two["recorded_known_pass_or_adverse"])
        identities = one["distinct_project_test_identities"]
        self.assertEqual(one["identity_run_slot_counts"]["unavailable"], identities)
        self.assertEqual(one["identity_run_slot_counts"]["duplicate"], identities)
        self.assertEqual(result["totals"]["project_scoped_test_identities"], 2 * identities)
        self.assertEqual(result["totals"]["recorded_known_pass_or_adverse"], {"adverse": 4, "known": 20})

    def test_partial_and_unavailable_reports_withhold_record_observations(self):
        with tempfile.TemporaryDirectory() as folder:
            missing = Path(folder) / "not-produced.xml"
            base = fixture_pair("pytest")[0]
            partial = fixture_pair("pytest-subtests")[0]
            result = self.analyze(portfolio.ProjectSeries("one", [base, partial, None, missing]),
                                  portfolio.ProjectSeries("two", [partial, missing]))
            one, two = result["projects"]
            self.assertEqual(one["status"], "insufficient_distinct_observed_reports")
            self.assertEqual(one["run_counts"], {"observed": 1, "partial": 1, "unavailable": 2, "duplicate": 0})
            self.assertEqual(one["unprovided_report_slots"], 1)
            self.assertEqual(one["runs"][1]["recorded"]["records"], 2)
            identities = one["distinct_project_test_identities"]
            self.assertEqual(one["identity_run_slot_counts"]["partial"], identities)
            self.assertEqual(one["identity_run_slot_counts"]["unavailable"], 2 * identities)
            self.assertEqual(one["recorded_known_pass_or_adverse"], {"adverse": 1, "known": 6})
            self.assertEqual(two["distinct_project_test_identities"], 0)
            self.assertEqual(two["recorded_known_pass_or_adverse"], {"adverse": 0, "known": 0})
            self.assertIsNone(two["timing"]["pooled_positive_passing_record_distribution"]["p50_seconds"])
            self.assertEqual(result["totals"]["unprovided_report_slots_subset_of_unavailable"], 1)

    def test_text_explains_withheld_partial_records_and_no_eligible_observations(self):
        partial = fixture_pair("pytest-subtests")[0]
        result = self.analyze(portfolio.ProjectSeries("subtests", [partial, None]))
        rendered = portfolio.render(result)
        self.assertIn("no eligible known pass/adverse observations", rendered)
        self.assertIn("Run 1: 2 recorded testcase rows withheld from comparisons (partial report).", rendered)
        self.assertNotIn("0/0 adverse/known", rendered)
        self.assertNotIn("Run 2:", rendered)  # no raw rows for an unprovided report

    def test_independent_opposite_project_timing_shifts_are_not_pooled(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            def series(label, durations):
                reports = []
                for i, seconds in enumerate(durations):
                    path = root / f"{label}-{i}.xml"
                    path.write_text(f'<testsuite name="S" tests="1"><testcase classname="C" '
                                    f'name="same" time="{seconds}"/></testsuite>', encoding="utf-8")
                    reports.append(path)
                return portfolio.ProjectSeries(label, reports)

            slow = series("a", ("0.3", "0.33", "0.36", "0.8", "0.9", "1"))
            fast = series("b", ("0.8", "0.9", "1", "0.3", "0.33", "0.36"))
            report = self.analyze(slow, fast)
        a, b = report["projects"]
        self.assertEqual(a["timing"]["identity_trend_counts"]["slower_candidate"], 1)
        self.assertEqual(b["timing"]["identity_trend_counts"]["faster_candidate"], 1)
        self.assertEqual(report["totals"]["project_scoped_timing_trend_counts"]["slower_candidate"], 1)
        self.assertEqual(report["totals"]["project_scoped_timing_trend_counts"]["faster_candidate"], 1)
        self.assertEqual(report["totals"]["passing_record_timing_sample_counts"]["positive_samples"], 12)

    def test_cli_manifest_complete_and_incomplete(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            base, head = fixture_pair("playwright-named")
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps({"projects": [{"project": "sample", "reports": [str(base), str(head)]}]}))
            args = [sys.executable, str(ROOT / "coverwhy_test_portfolio.py"), str(manifest),
                    "--same-scope-per-project", "--json"]
            complete = subprocess.run(args, capture_output=True, text=True, timeout=15)
            self.assertEqual(complete.returncode, 0, complete.stderr)
            self.assertEqual(json.loads(complete.stdout)["status"], "observations")
            manifest.write_text(json.dumps({"projects": [{"project": "sample", "reports": [str(base), None]}]}))
            incomplete = subprocess.run(args, capture_output=True, text=True, timeout=15)
            self.assertEqual(incomplete.returncode, 2, incomplete.stderr)
            self.assertEqual(json.loads(incomplete.stdout)["status"], "evidence_incomplete")

    def test_distinct_labels_and_scope_assertion_required(self):
        a = portfolio.ProjectSeries("sample", [None, None])
        with self.assertRaisesRegex(ValueError, "distinct named project"):
            self.analyze(a, a)
        with self.assertRaisesRegex(ValueError, "explicit per-project comparable"):
            portfolio.analyze_portfolio([a])


if __name__ == "__main__":
    unittest.main()
