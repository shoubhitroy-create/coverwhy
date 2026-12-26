"""Honest reporting of test changes that JUnit reports cannot fully express.

Expected counts were worked out by hand from the test sources behind each fixture
(see tests/fixtures/junit/README.md) and from the inline reports below.
"""
import tempfile
import unittest
from pathlib import Path

import testhealth

REPORTS = Path(__file__).parent / "tests" / "fixtures" / "junit"
UNMATCHED_FAILURE = ("a previously passing record is absent and a new record fails in the same "
                     "suite, class and file; this may be a regression under a changed test name")
FAIL = "<failure/>"


def case(name, child="", classname="c"):
    return f'<testcase classname="{classname}" name="{name}">{child}</testcase>'


def xml(body, suite="s"):
    return f'<testsuite name="{suite}">{body}</testsuite>'


def compare(base, head, **options):
    with tempfile.TemporaryDirectory() as folder:
        reports = []
        for side, text in (("base", base), ("head", head)):
            path = Path(folder) / f"{side}.xml"
            path.write_text(text, encoding="utf-8")
            reports.append(testhealth.read_report(path, strict_totals=False))
    return testhealth.compare_reports(*reports, **options)


def fixture(name):
    reports = [testhealth.read_report(REPORTS / f"{name}.{side}.junit", strict_totals=False)
               for side in ("base", "head")]
    return testhealth.compare_reports(*reports, comparable=True)


def nonzero(counts):
    return {key: value for key, value in counts.items() if value}


class GateOnUnmatchedFailure(unittest.TestCase):
    def test_xmlrunner_subtest_failure_is_inconclusive(self):
        report = fixture("xmlrunner-subtests")
        self.assertEqual(nonzero(report["change_counts"]),
                         {"baseline_only": 1, "candidate_only": 1, "unchanged": 1})
        self.assertEqual(report["presence"]["unmatched_failure_scopes"], 1)
        self.assertEqual(testhealth.gate_result(report, fail_on_regression=True), (2, [UNMATCHED_FAILURE]))
        # Other gates and the advisory result are not affected.
        self.assertEqual(testhealth.gate_result(report, fail_on_skip=True)[0], 0)
        self.assertEqual(testhealth.gate_result(report)[0], 0)

    def test_a_matched_regression_is_still_named(self):
        report = compare(xml(case("a") + case("b")), xml(case("a", FAIL) + case("b (x)", FAIL)),
                         comparable=True)
        self.assertEqual(testhealth.gate_result(report, fail_on_regression=True),
                         (2, [UNMATCHED_FAILURE, "previously passing test regressed"]))

    def test_only_the_same_scope_and_a_previously_passing_record_count(self):
        keep = case("keep")
        for label, base, head, scopes in (
            ("same scope", case("old"), case("new", FAIL), 1),
            ("new error", case("old"), case("new", "<error/>"), 1),
            ("other class", case("old"), case("new", FAIL, "d"), 0),
            ("was failing", case("old", FAIL), case("new", FAIL), 0),
            ("new one passes", case("old"), case("new"), 0),
        ):
            with self.subTest(label):
                report = compare(xml(keep + base), xml(keep + head), comparable=True)
                self.assertEqual(report["presence"]["unmatched_failure_scopes"], scopes)
                self.assertEqual(testhealth.gate_result(report, fail_on_regression=True)[0],
                                 2 if scopes else 0)


if __name__ == "__main__":
    unittest.main()
