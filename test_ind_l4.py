"""A zero in a JUnit timer may mean that its resolution was exhausted."""
import tempfile
import unittest
from pathlib import Path

import coverwhy_triage as triage
import testhealth
from coverwhy_tests_cli import render


class NonpositiveTiming(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def sample(self, seconds, index=0):
        path = self.root / f"{index}.xml"
        path.write_text(f'<testsuite name="s" tests="1" id="{index}">'
                        f'<testcase name="t" classname="c" time="{seconds}"/></testsuite>')
        return path

    def test_strict_gate_needs_a_positive_candidate(self):
        old = testhealth.read_report(self.sample(1))
        for value in ("0", "1e-14"):
            with self.subTest(value=value):
                new = testhealth.read_report(self.sample(value))
                pair = testhealth.compare_reports(old, new, comparable=True, comparable_timing=True)
                self.assertEqual(pair["timing"]["changes"], [])
                self.assertEqual(pair["timing"]["eligible_matched_passing"], 0)
                self.assertEqual(testhealth.gate_result(pair, fail_on_slowdown=True)[0], 2)

    def test_compare_does_not_claim_speedup(self):
        pair = triage.compare_runs(triage.read_run(self.sample(1)),
                                   triage.read_run(self.sample(0)), timing=True)
        self.assertEqual(pair["timing"]["faster"], [])
        self.assertEqual(pair["status"], "caution")
        self.assertIn("zero", render(pair))

    def test_history_needs_three_positive_samples_per_half(self):
        for values in ((1, 2, 3, 0, 0, 0), (0, 0, 0, 1, 2, 3), (1, 2, 3, 0, .1, .2)):
            with self.subTest(values=values):
                runs = [triage.read_run(self.sample(t, i)) for i, t in enumerate(values)]
                timing = triage.history(runs)["timing"]
                # v4 separately reports zero-duration evidence and excludes
                # its entire timing series, a stricter policy than simply
                # discarding zeros and calling the sample count too small.
                self.assertEqual(timing["tests_with_zero_duration_samples"], 1)
                self.assertGreater(timing["excluded_zero_duration_samples"], 0)
                self.assertEqual(timing["tests_with_enough_samples"], 0)
                self.assertEqual(timing["slower"] + timing["faster"], [])
