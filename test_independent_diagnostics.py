"""Regression cases for saved-report comparisons. No runners or network required."""
import json
import unittest

import coverwhy
import coverwhy_triage as triage
from coverwhy_tests_cli import render
import diagnose
import testhealth
from test_testhealth import case, suite
from test_v080_triage import Base


class DiagnosticEvidence(Base):
    def test_failure_kind_change_with_identical_message(self):
        for old, new in (("failure", "error"), ("error", "failure")):
            before = suite([case("x", old)])
            after = suite([case("x", new)])
            result = self.two(before, after)
            self.assertEqual(result["status"], "caution")
            self.assertEqual(result["counts"]["still_failing"], 1)
            self.assertIn("between failure and error", result["headline"])
            self.assertNotIn("No test changed", result["headline"])

    def test_reliability_requires_a_match(self):
        original = suite([case("x")])
        for candidate in [suite([case("y")]), suite([]), suite([case("x", classname=None)])]:
            result = self.two(original, candidate)
            self.assertEqual(result["matched"], 0)
            self.assertFalse(result["matching_reliable"])
        self.assertTrue(self.two(original, suite([case("x"), case("y")]))["matching_reliable"])

    def test_requested_slowdown_gets_attention(self):
        before = suite([case("x", time="0.2")])
        after = suite([case("x", time="0.3")])
        self.assertEqual(self.two(before, after)["status"], "same")
        result = self.two(before, after, timing=True)
        self.assertEqual(result["status"], "caution")
        self.assertIn("longer", result["headline"])
        self.assertEqual(triage.combine(None, result)["status"], "caution")

    def test_no_eligible_timing(self):
        for time in ("0", "0.001", None):
            result = self.two(suite([case("x", time=time)]), suite([case("x", time="2")]), timing=True)
            self.assertEqual(result["status"], "caution")
            self.assertIn("eligible", result["headline"])
            self.assertNotIn("No difference", render(result))
            if time:
                self.assertIn("below the 0.1 s baseline minimum", render(result))

    def test_equal_counts_do_not_establish_equal_lines(self):
        def profile(hit, miss):
            return coverwhy.parse_coverage_py_json(json.dumps({
                "meta": {"version": "7.18.1", "branch_coverage": False},
                "files": {"calc.py": {"executed_lines": [hit], "missing_lines": [miss]}},
            }))
        pair = coverwhy.compare(profile(1, 2), profile(2, 1))
        result = diagnose.diagnose(pair)
        self.assertIn("counts", result["headline"])
        self.assertIn("same lines", " ".join(result["checks"]))
        self.assertIn("same lines", " ".join(triage.combine(pair, None)["next_steps"]))


    def test_equal_native_line_counts_do_not_establish_equal_lines(self):
        def lcov(hit, miss):
            return f"SF:calc.py\nDA:{hit},1\nDA:{miss},0\nend_of_record\n"

        def cobertura(hit, miss):
            return ('<coverage><packages><package><classes><class filename="calc.py"><lines>'
                    f'<line number="{hit}" hits="1"/><line number="{miss}" hits="0"/>'
                    '</lines></class></classes></package></packages></coverage>')

        for make in (lcov, cobertura):
            with self.subTest(format=make.__name__):
                pair = coverwhy.compare(*(coverwhy.parse_profile(make(a,b)) for a,b in ((1,2),(2,1))))
                result = diagnose.diagnose(pair)
                self.assertIn("Coverage counts did not change", result["headline"])
                self.assertIn("same lines", " ".join(result["checks"]))


class EligibleTiming(unittest.TestCase):
    def test_gate_needs_an_eligible_denominator(self):
        def gate(values, minimum):
            def report(times):
                return testhealth.Report(tuple(
                    testhealth.Case(((("testsuite", "s", ""),), "c", "", str(i)), "passed",
                                    testhealth._number(value, "time"), True)
                    for i, value in enumerate(times)), 0, 1, 0)
            pair = testhealth.compare_reports(
                report(values), report(["2"] * len(values)), comparable=True, comparable_timing=True,
                timing=testhealth.TimingPolicy(min_base=testhealth._number(minimum, "minimum")))
            return testhealth.gate_result(pair, fail_on_slowdown=True)[0]
        self.assertEqual(gate(["0"], "0"), 2)
        self.assertEqual(gate(["0.001"], "0.1"), 2)
        self.assertEqual(gate(["0.001"], "0.001"), 1)
        self.assertEqual(gate(["0", "0.1"], "0.1"), 1)
        self.assertEqual(gate(["0", "2"], "0.1"), 0)
