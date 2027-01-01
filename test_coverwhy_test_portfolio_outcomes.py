"""Ordinary outcome-change cohort checks; no claim of causal flakiness."""
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest
from xml.etree import ElementTree as ET

import coverwhy_test_portfolio as portfolio

ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / "tests" / "fixtures" / "junit"


class OutcomeReview(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.serial = 0

    def series(self, project, sequence, identities=1):
        paths = []
        for state in sequence:
            self.serial += 1
            if state is None:
                paths.append(None)
                continue
            suite = ET.Element("testsuite", name="S", tests=str(identities), id=str(self.serial))
            for i in range(identities):
                c = ET.SubElement(suite, "testcase", name=f"check_{i}", classname="C", time="0.2")
                if state in ("failure", "error", "skipped"):
                    ET.SubElement(c, state)
                elif state == "retry":
                    ET.SubElement(c, "flakyFailure")
                elif state == "unknown":
                    c.set("status", "unknown")
            path = self.root / f"run-{self.serial}.xml"
            path.write_bytes(ET.tostring(suite))
            paths.append(path)
        return portfolio.ProjectSeries(project, paths)

    def review(self, *series):
        return portfolio.analyze_portfolio(list(series), same_scope=True, outcome_review=True)

    def test_project_local_sequences_and_optional_schema(self):
        alpha = self.series("alpha", ["passed", "failure", "passed", "error"])
        beta = self.series("beta", ["passed"] * 4)
        data = self.review(alpha, beta)
        self.assertEqual(data["schema"], portfolio.OUTCOME_REVIEW_SCHEMA)
        self.assertIsNone(data["outcome_change_review"]["confirmed_flaky_tests"])
        a, b = (row["outcome_change_review"] for row in data["projects"])
        self.assertEqual(a["disposition_counts"]["repeated_outcome_change_candidate"], 1)
        self.assertEqual(b["disposition_counts"]["only_one_known_polarity"], 1)
        row = a["mixed_identity_rows"][0]
        self.assertEqual(row["known_outcomes"], {"passed": 2, "adverse": 2, "known": 4})
        self.assertEqual(row["qualifying_known_segment"], {
            "first_slot": 1, "last_slot": 4, "known": 4, "passed": 2, "adverse": 2,
            "adjacent_polarity_changes": 3,
        })
        self.assertEqual(data["outcome_change_review"]["project_scoped_identity_counts"]["scoped_identities"], 2)
        base = portfolio.analyze_portfolio([alpha, beta], same_scope=True)
        data.pop("outcome_change_review")
        data["schema"] = base["schema"]
        for item in data["projects"]:
            item.pop("outcome_change_review")
        self.assertEqual(base, data)

    def test_gaps_break_sequence_and_copies_do_not_add_samples(self):
        raw = self.series("source", ["passed", "failure", "passed", "failure"]).reports
        a = portfolio.ProjectSeries("gap", [*raw[:2], None, *raw[2:]])
        partial = FIXTURES / "pytest-subtests.base.junit"
        b = portfolio.ProjectSeries("partial", [*raw[:2], partial, *raw[2:]])
        c = portfolio.ProjectSeries("copy", [*raw[:2], raw[0], *raw[2:]])
        result = self.review(a, b, c)
        copy, gap, partial = (row["outcome_change_review"]["mixed_identity_rows"][0] for row in result["projects"])
        self.assertEqual(copy["disposition"], "repeated_outcome_change_candidate")
        self.assertEqual(copy["known_outcomes"]["known"], 4)
        self.assertEqual(copy["identity_run_slot_counts"]["duplicate"], 1)
        self.assertEqual(copy["qualifying_known_segment"]["last_slot"], 5)
        for row, state in ((gap, "unavailable"), (partial, "partial")):
            self.assertEqual(row["known_outcomes"]["known"], 4)
            self.assertEqual(row["disposition"], "mixed_without_repeated_pattern")
            self.assertEqual(row["identity_run_slot_counts"][state], 1)
            self.assertEqual(row["longest_known_segment_samples"], 2)
            self.assertIsNone(row["qualifying_known_segment"])

    def test_one_way_mixed_and_sparse_observations_not_repeated_candidates(self):
        sparse = self.series("sparse", ["passed", "failure", "passed"])
        one_way = self.series("one-way", ["passed", "passed", "failure", "failure"])
        result = self.review(sparse, one_way)
        a, b = (row["outcome_change_review"] for row in result["projects"])
        self.assertEqual(a["disposition_counts"]["mixed_without_repeated_pattern"], 1)
        self.assertEqual(b["disposition_counts"]["insufficient_known_samples"], 1)
        self.assertEqual(b["identity_counts"]["mixed_with_insufficient_samples"], 1)
        self.assertEqual(result["outcome_change_review"]["project_scoped_identity_counts"]["mixed_known_outcome_identities"], 2)

    def test_nonknown_outcomes_break_sequences_without_converting_to_samples(self):
        for state in ("skipped", "retry", "unknown"):
            with self.subTest(state=state):
                series = self.series("project", ["passed", "failure", state, "passed", "error"])
                row = self.review(series)["projects"][0]["outcome_change_review"]["mixed_identity_rows"][0]
                self.assertEqual(row["known_outcomes"]["known"], 4)
                self.assertEqual(row["identity_run_slot_counts"][state], 1)
                self.assertEqual(row["disposition"], "mixed_without_repeated_pattern")

    def test_detail_limit_does_not_truncate_identity_counts(self):
        n = portfolio.OUTCOME_REVIEW_ROWS + 2
        series = self.series("project", ["passed", "failure", "passed", "failure"], identities=n)
        review = self.review(series)["projects"][0]["outcome_change_review"]
        self.assertEqual(review["disposition_counts"]["repeated_outcome_change_candidate"], n)
        self.assertEqual(len(review["mixed_identity_rows"]), portfolio.OUTCOME_REVIEW_ROWS)
        self.assertEqual(review["omitted_mixed_identity_rows"], 2)

    def test_cli_retained_native_pair_has_mixed_but_insufficient_evidence(self):
        manifest = self.root / "manifest.json"
        manifest.write_text(json.dumps({"projects": [{"project": "pytest", "reports": [
            str(FIXTURES / f"pytest.{side}.junit") for side in ("base", "head")]}]}))
        args = [sys.executable, str(ROOT / "coverwhy_test_portfolio.py"), str(manifest),
                "--same-scope-per-project", "--json", "--outcome-review"]
        process = subprocess.run(args, capture_output=True, text=True, timeout=10)
        self.assertEqual(process.returncode, 2, process.stderr)  # one-sided identities in native fixtures
        data = json.loads(process.stdout)
        review = data["projects"][0]["outcome_change_review"]
        self.assertEqual(review["identity_counts"]["mixed_with_insufficient_samples"], 2)
        self.assertEqual(review["disposition_counts"]["repeated_outcome_change_candidate"], 0)
        self.assertIsNone(data["outcome_change_review"]["confirmed_flaky_tests"])


if __name__ == "__main__":
    unittest.main()
