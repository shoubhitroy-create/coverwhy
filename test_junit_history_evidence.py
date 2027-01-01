"""CLI-level regression tests for duplicate reports and coverage-aware test analytics."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent

def make_report(rows, stamp=""):
    cases = []
    for name, outcome, duration in rows:
        time = "" if duration is None else f' time="{duration}"'
        state = ' status="unknown"' if outcome == "U" else ""
        child = {"F": '<failure message="bad"/>', "E": '<error message="broken"/>',
                 "S": "<skipped/>"}.get(outcome, "")
        cases.append(f'<testcase classname="Suite" name="{name}"{time}{state}>{child}</testcase>')
    return f'<testsuite name="suite" id="{stamp}">' + "".join(cases) + "</testsuite>"

class HistoryEvidence(unittest.TestCase):
    def invoke(self, reports, *flags):
        with tempfile.TemporaryDirectory() as directory:
            paths = []
            for i, xml in enumerate(reports):
                p = Path(directory, f"run-{i}.xml")
                p.write_text(xml, encoding="utf-8")
                paths.append(str(p))
            cmd = [sys.executable, "-B", str(ROOT / "testhealth.py"), "history", *paths, *flags]
            p = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            return json.loads(p.stdout) if "--json" in flags else p.stdout

    def test_exact_duplicate_failure_is_not_repeated(self):
        bad = make_report([("t", "F", 1)])
        result = self.invoke([bad, bad, bad], "--json")
        self.assertEqual(result["always_failing"], [])
        self.assertEqual(result["failed_in_only_observation"], 1)
        self.assertEqual(result["trend_evidence"]["repeated_report_copies"], 2)
        self.assertEqual(result["runs"][2]["duplicate_of_run"], 1)
        self.assertEqual(result["observed_failure_frequency"][0]["distinct_report_observations"], 1)
        self.assertEqual(result["observed_failure_frequency"][0]["repeated_report_observations_excluded"], 2)

    def test_shard_copy_is_independent_of_filename_order(self):
        failed = make_report([("f", "F", 1)])
        passed = make_report([("p", "P", 2)])
        changed = make_report([("f", "P", 1)])
        with tempfile.TemporaryDirectory() as directory:
            runs = []
            for i, reports in enumerate(((failed, passed), (passed, failed), (changed, passed))):
                folder = Path(directory, str(i))
                folder.mkdir()
                for j, body in enumerate(reports):
                    (folder / f"{j}.xml").write_text(body, encoding="utf-8")
                runs.append(str(folder))
            def run(command, *paths):
                p = subprocess.run([sys.executable, "-B", str(ROOT / "testhealth.py"), command,
                                    *paths, "--json"], capture_output=True, text=True)
                self.assertEqual(p.returncode, 0, p.stderr)
                return json.loads(p.stdout)

            copy = run("history", *runs[:2])
            self.assertEqual(copy["runs"][1].get("duplicate_of_run"), 1)
            self.assertEqual(copy["always_failing"], [])
            self.assertEqual(copy["failed_in_only_observation"], 1)
            self.assertEqual(copy["observed_failure_frequency"][0]["distinct_report_failures"], 1)
            self.assertIn("same_file", [n["code"] for n in run("compare", *runs[:2])["integrity"]])
            different = run("history", *runs)
            self.assertEqual(different["trend_evidence"]["distinct_report_contents"], 2)
            self.assertEqual(different["stopped_failing"][0]["trend_evidence"]["observed_failure_pct"], "50.000")

    def test_shard_multiset_preserves_multiplicity_and_boundaries(self):
        import coverwhy_triage as triage
        first, second = (make_report([(name, "P", 1)]) for name in ("a", "b"))
        with tempfile.TemporaryDirectory() as directory:
            def read(index, contents):
                folder = Path(directory, str(index))
                folder.mkdir()
                for i, body in enumerate(contents):
                    (folder / f"{i}.xml").write_text(body, encoding="utf-8")
                return triage.read_run(folder).digest
            # Equal concatenated bytes can encode different file boundaries.
            self.assertNotEqual(read(0, [first + " ", second]), read(1, [first, " " + second]))
            self.assertNotEqual(read(2, [first, second]), read(3, [first, first, second]))
            self.assertEqual(read(4, [first, second, first]), read(5, [second, first, first]))

    def test_late_duplicate_disagreeing_with_distinct_transition_is_uncertain(self):
        for first, middle in (("P", "F"), ("F", "P"), ("E", "P")):
            with self.subTest(first=first, middle=middle):
                original = make_report([("t", first, 1)])
                changed = make_report([("t", middle, 1)])
                reports = [original, changed, original]
                result = self.invoke(reports, "--json")
                self.assertEqual(result["mixed"], [])
                self.assertEqual(result["started_failing"], [])
                self.assertEqual(result["stopped_failing"], [])
                row = result["ambiguous_transitions"][0]
                self.assertEqual(row["outcomes"], first + middle + first)
                self.assertEqual(row["observations"], 3)
                self.assertEqual(row["trend_evidence"]["distinct_report_observations"], 2)
                self.assertEqual(row["trend_evidence"]["observed_failure_pct"], "50.000")
                self.assertEqual((row["latest_known_run"], row["latest_known_outcome"]), (3, first))
                self.assertEqual((row["latest_distinct_known_run"], row["latest_distinct_known_outcome"]), (2, middle))
                self.assertIn("uncertain pass/fail transition", result["headline"])
                for flags in ((), ("--markdown",)):
                    rendered = self.invoke(reports, *flags)
                    self.assertIn("same bytes as run 1", rendered)
                    self.assertIn("Transition uncertain", rendered)
                    self.assertIn(f"last known supplied outcome {first} in run 3", rendered)
                    self.assertIn(f"last distinct known outcome {middle} in run 2", rendered)
                    self.assertNotIn("Started to fail:", rendered)
                    self.assertNotIn("Stopped failing:", rendered)

    def test_directional_history_preserved_when_latest_copy_agrees(self):
        passed = make_report([("t", "P", 1)])
        failed = make_report([("t", "F", 1)])
        for reports, section, row in (([passed, failed, failed], "started_failing", "PFF"),
                                      ([failed, passed, passed], "stopped_failing", "FPP"),
                                      ([passed, passed, failed], "started_failing", "PPF"),
                                      ([failed, failed, passed], "stopped_failing", "FFP")):
            with self.subTest(row=row):
                result = self.invoke(reports, "--json")
                self.assertEqual(result["ambiguous_transitions"], [])
                self.assertEqual(result[section][0]["outcomes"], row)
                self.assertEqual(result[section][0]["trend_evidence"]["observed_failure_pct"], "50.000")
        # Byte-distinct PFP still supplies evidence of multiple changes.
        result = self.invoke([passed, failed, make_report([("t", "P", 1)], "new")], "--json")
        self.assertEqual(result["ambiguous_transitions"], [])
        self.assertEqual(result["mixed"][0]["outcomes"], "PFP")

    def test_timing_split_is_invariant_to_added_copies(self):
        for values, direction in (
            ((1, 1.1, 1.2, 3.5, 3, 3.1, 3.2, 3.3), None),
            ((1, 1.1, .9, 2, 2.1, 1.9), "slower"),
            ((3, 3.1, 2.9, 1, 1.1, .9), "faster"),
            ((1, 1.1, 1.2, .9, 3, 3.1, 3.2), "slower"),
        ):
            with self.subTest(values=values):
                reports = [make_report([("t", "P", v)], str(i)) for i, v in enumerate(values)]
                baseline = self.invoke(reports, "--json")["timing"]
                if direction is None:
                    self.assertEqual(baseline["slower"] + baseline["faster"], [])
                else:
                    self.assertEqual(len(baseline[direction]), 1)
                    self.assertEqual(baseline[direction][0]["early_samples"], (len(values) + 1) // 2)
                    self.assertEqual(baseline[direction][0]["late_samples"], len(values) // 2)
                variants = (
                    [reports[0], reports[0], *reports],
                    reports + [reports[0]] * 8,
                    reports[:2] + [reports[0]] * 2 + reports[2:5] + [reports[4]] * 3 + reports[5:],
                )
                for with_copies in variants:
                    result = self.invoke(with_copies, "--json")
                    self.assertEqual(result["timing"], baseline)
                    self.assertEqual(result["trend_evidence"]["distinct_report_contents"], len(values))
                rendered = self.invoke(variants[2])
                if direction is None:
                    self.assertNotIn("became slower", rendered)
                    self.assertIn("No clear change.", rendered)
                else:
                    self.assertIn("distinct reports", rendered)

    def test_distinct_report_frequency_excludes_unknown_skips_absent_and_duplicates(self):
        reports = [
            make_report([("a", "P", 1), ("b", "E", 3), ("amb", "F", 1), ("amb", "P", 2)], "0"),
            make_report([("a", "F", 1), ("b", "F", 3), ("amb", "P", 1)], "1"),
            make_report([("a", "S", 1), ("b", "U", 3)], "2"),
            make_report([("b", "P", 3)], "3"),
        ]
        result = self.invoke(reports + [reports[1]], "--json")
        self.assertEqual([r["name"] for r in result["observed_failure_frequency"]], ["b", "a"])
        b, a = result["observed_failure_frequency"]
        self.assertEqual((b["distinct_report_errors"], b["distinct_report_failures"], b["observed_failure_pct"]), (1, 1, "66.667"))
        self.assertEqual((a["distinct_report_observations"], a["observed_failure_pct"]), (2, "50.000"))
        self.assertEqual(result["ambiguous_tests"], 1)
        self.assertFalse(result["trend_evidence"]["independent_executions_verified"])

    def test_duplicate_timing_cannot_supply_three_samples(self):
        early = make_report([("t", "P", 1)])
        late = make_report([("t", "P", 3)])
        result = self.invoke([early]*3 + [late]*3, "--json")
        self.assertEqual(result["timing"]["slower"], [])
        self.assertEqual(result["timing"]["tests_with_enough_samples"], 0)
        self.assertEqual(result["timing"]["tests_with_too_few_samples"], 1)

    def test_zero_duration_timing_never_establishes_a_trend(self):
        for vals in ((0, 0, 0, 2, 2, 2), (2, 2, 2, 0, 0, 0), (1, 1, 1, 0, 3, 3, 3)):
            with self.subTest(vals=vals):
                reports = [make_report([("t", "P", v)], str(i)) for i, v in enumerate(vals)]
                result = self.invoke(reports, "--json")
                self.assertEqual(result["timing"]["slower"] + result["timing"]["faster"], [])
                self.assertEqual(result["timing"]["tests_with_zero_duration_samples"], 1)
                self.assertGreater(result["timing"]["excluded_zero_duration_samples"], 0)

    def test_unique_positive_durations_and_real_changes_survive(self):
        reports = [make_report([("t", "P", v), ("changing", s, 1)], str(i))
                   for i, (v,s) in enumerate(zip([1, 1.1, .9, 2, 2.1, 1.9], "PFPFPF"))]
        result = self.invoke(reports, "--json")
        self.assertEqual(result["timing"]["slower"][0]["early_median_seconds"], "1")
        self.assertEqual(result["timing"]["slower"][0]["late_median_seconds"], "2")
        self.assertEqual(result["mixed"][0]["trend_evidence"]["observed_failure_pct"], "50.000")
        rendered = self.invoke(reports, "--markdown")
        self.assertIn("Observed failure frequency", rendered)
        self.assertIn("50.000%", rendered)

    def test_ambiguous_identity_blocks_timing_even_with_good_halves(self):
        rows = [make_report([("t", "P", v)], str(i)) for i,v in enumerate([1,1,1,2,2,2])]
        rows.insert(3, make_report([("t", "P", 1), ("t", "P", 2)], "amb"))
        result = self.invoke(rows, "--json")
        self.assertEqual(result["timing"]["slower"], [])
        self.assertEqual(result["timing"]["tests_with_ambiguous_identity"], 1)

    def test_native_pytest_fixture_does_not_invent_subtest_identities(self):
        fixture = ROOT/"tests"/"fixtures"/"junit"
        for side in ("base","head"):
            p = subprocess.run([sys.executable, "-B", str(ROOT/"testhealth.py"), "diagnose",
                                str(fixture/f"pytest-subtests.{side}.junit"), "--json"],
                               capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            result = json.loads(p.stdout)
            self.assertEqual(result["counts"]["tests"], 2)
            self.assertEqual(result["completeness"]["declared_tests"], 5)
            self.assertEqual(result["completeness"]["status"], "possibly_incomplete")
        p = subprocess.run([sys.executable, "-B", str(ROOT/"testhealth.py"),
                            str(fixture/"pytest-subtests.base.junit"), str(fixture/"pytest-subtests.head.junit"),
                            "--comparable", "--fail-on-regression"], capture_output=True, text=True)
        self.assertEqual(p.returncode, 2)

if __name__ == "__main__":
    unittest.main()
