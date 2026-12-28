"""Zero recorded candidate times must not be advertised as verified speedups."""
from decimal import Decimal
import unittest

from coverwhy_benchmarks import InputError, compare
from test_coverwhy_benchmarks import agg, google, grow, py, pyrow


class ZeroObservation(unittest.TestCase):
    def assert_unverified_zero(self, before, after):
        result = compare(before, after, Decimal(10))
        self.assertEqual(result["improvement_candidates"], 0)
        self.assertEqual(result["observed_pairs"], 0)
        self.assertEqual(result["unavailable_pairs"][0]["reason"], "zero_candidate_duration_unverified")
        self.assertEqual(Decimal(result["unavailable_pairs"][0]["after"]["seconds"]), 0)
        self.assertEqual(result["largest_improvements"]["count"], 0)

    def test_zero_candidate_cannot_establish_speedup(self):
        self.assert_unverified_zero(google(grow()), google(grow(val=0)))
        self.assert_unverified_zero(google(grow()), google(grow(val=Decimal("-0.0"))))
        self.assert_unverified_zero(py(pyrow()), py(pyrow(median=0, spread=0)))

    def test_zero_selected_clock_not_unselected_clock(self):
        self.assert_unverified_zero(google(grow(), clock="cpu"), google(grow(cpu=0), clock="cpu"))
        result = compare(google(grow(cpu=500), clock="cpu"),
                         google(grow(val=0, cpu=450), clock="cpu"), Decimal(10))
        self.assertEqual(result["improvement_candidates"], 1)
        self.assertEqual(result["pairs"][0]["change_percent"], "-10.000000")

    def test_zero_repeated_and_aggregate_medians_are_unavailable(self):
        before = google(agg(value=100))
        after = google(agg(value=0))
        self.assert_unverified_zero(before, after)
        def repeated(values):
            return google(*(grow(val=v, repeat=3, index=i) for i, v in enumerate(values)))
        self.assert_unverified_zero(repeated([100, 100, 100]), repeated([0, 0, 1]))

    def test_zero_baseline_still_undefined_even_when_candidate_zero(self):
        result = compare(google(grow(val=0)), google(grow(val=0)), Decimal(10))
        self.assertEqual(result["observed_pairs"], 0)
        self.assertEqual(result["unavailable_pairs"][0]["reason"], "zero_baseline_percentage_undefined")

    def test_missing_and_negative_time_rejected_not_classified(self):
        for bad in (grow(val=-1), grow(val=None)):
            with self.subTest(bad=bad), self.assertRaises(InputError):
                google(bad)
        with self.assertRaises(InputError):
            py(pyrow(median=-1))
        with self.assertRaises(InputError):
            py(pyrow(median=None))

    def test_positive_elapsed_changes_use_exact_threshold(self):
        before = google(grow(val=100))
        cases = ((Decimal("90"), "improvement_candidate"),
                 (Decimal("90.000001"), "within_threshold"),
                 (Decimal("110"), "regression_candidate"),
                 (Decimal("109.999999"), "within_threshold"),
                 (Decimal("100"), "within_threshold"))
        for value, state in cases:
            with self.subTest(value=value):
                result = compare(before, google(grow(val=value)), Decimal(10))
                self.assertEqual(result["compared_pairs"], 1)
                self.assertEqual(result["pairs"][0]["state"], state)
