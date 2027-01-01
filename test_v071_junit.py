"""Honest reporting of test changes that JUnit reports cannot fully express.

Expected counts were worked out by hand from the test sources behind each fixture
(see tests/fixtures/junit/README.md) and from the inline reports below.
"""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import diagnose
import testhealth

REPORTS = Path(__file__).parent / "tests" / "fixtures" / "junit"
UNRELIABLE = "tests could be matched between the two test reports, so test changes are not reliable."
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


def explain(test_report):
    coverage = {"before": (5, 10), "after": (5, 10), "files": []}
    return diagnose.diagnose(coverage, test_report)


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
                         (1, ["previously passing test regressed", UNMATCHED_FAILURE]))
        # With another uncertainty the gate stays inconclusive, as before.
        unasserted = compare(xml(case("a") + case("b")), xml(case("a", FAIL) + case("b (x)", FAIL)))
        self.assertEqual(testhealth.gate_result(unasserted, fail_on_regression=True),
                         (2, ["comparable completed run scope not asserted", UNMATCHED_FAILURE,
                              "previously passing test regressed"]))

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


class GateOnUnmatchedSkip(unittest.TestCase):
    REASON = ("a previously passing record is absent and a new record is skipped in the same "
              "class and file; this may be a newly skipped test under a changed name")

    def test_xmlrunner_subtest_skip_is_inconclusive(self):
        report = fixture("xmlrunner-subtest-skip")
        self.assertEqual(nonzero(report["change_counts"]),
                         {"baseline_only": 1, "candidate_only": 1, "unchanged": 1})
        self.assertEqual(report["presence"]["unmatched_skip_scopes"], 1)
        self.assertEqual(testhealth.gate_result(report, fail_on_skip=True), (2, [self.REASON]))
        self.assertEqual(testhealth.gate_result(report, fail_on_regression=True)[0], 0)

    def test_file_and_class_or_else_the_suite_must_agree(self):
        def one(name, child="", file="", suite="s"):
            attr = f' file="{file}"' if file else ""
            return (f'<testsuite name="{suite}"><testcase classname="c" name="{name}"{attr}>{child}'
                    "</testcase></testsuite>")

        def both(first, second):
            return f"<testsuites>{first}{second}</testsuites>"

        keep = one("keep", suite="k")
        for label, old, new, scopes in (
            ("same file, other suite", one("a", file="t.py"), one("b", "<skipped/>", "t.py", "x"), 1),
            ("other file", one("a", file="t.py"), one("b", "<skipped/>", "u.py"), 0),
            ("no file, same suite", one("a"), one("b", "<skipped/>"), 1),
            ("no file, other suite", one("a"), one("b", "<skipped/>", suite="x"), 0),
        ):
            with self.subTest(label):
                report = compare(both(keep, old), both(keep, new), comparable=True)
                self.assertEqual(report["presence"]["unmatched_skip_scopes"], scopes)

    def test_a_proven_skip_still_fails_the_gate(self):
        report = compare(xml(case("a") + case("b")), xml(case("a", "<skipped/>") + case("b (x)", "<skipped/>")),
                         comparable=True)
        self.assertEqual(testhealth.gate_result(report, fail_on_skip=True),
                         (1, ["test newly skipped", self.REASON]))


class GateOnRelocatedName(unittest.TestCase):
    def check(self, old, new, expected, *, gate, matched=1):
        report = compare(xml(case("keep", classname="stable") + old),
                         xml(case("keep", classname="stable") + new), comparable=True)
        self.assertEqual(report["scope"]["matched_identities"], matched)
        self.assertEqual(report["change_counts"]["regression"], 0)
        self.assertEqual(report["change_counts"]["newly_skipped"], 0)
        self.assertEqual(testhealth.gate_result(report, **{gate: True})[0], expected)
        other = "fail_on_regression" if gate == "fail_on_skip" else "fail_on_skip"
        self.assertEqual(testhealth.gate_result(report, **{other: True})[0], 0)
        self.assertEqual(testhealth.gate_result(report)[0], 0)
        return report

    def test_relocated_pytest_function_with_adverse_state(self):
        for child, gate, field in ((FAIL, "fail_on_regression", "unmatched_failure_names"),
                                   ("<error/>", "fail_on_regression", "unmatched_failure_names"),
                                   ("<skipped/>", "fail_on_skip", "unmatched_skip_names")):
            with self.subTest(child):
                report = self.check(case("test_validate_invoice", classname="test_invoice_old"),
                                    case("test_validate_invoice", child, "test_invoice_relocated"),
                                    2, gate=gate)
                self.assertEqual(report["presence"][field], 1)
                self.assertEqual(report["change_counts"]["baseline_only"], 1)
                self.assertEqual(report["change_counts"]["candidate_only"], 1)

    def test_existing_and_unrelated_candidate_names_stay_allowed(self):
        for child, gate in ((FAIL, "fail_on_regression"), ("<skipped/>", "fail_on_skip")):
            with self.subTest(child):
                # A retained same-name adverse case was already adverse in both reports.
                old = case("test_common", classname="removed") + case("test_common", child, "retained")
                new = case("test_common", child, "retained")
                self.check(old, new, 0, gate=gate, matched=2)
                # An adverse candidate-only name is genuinely new in the reports;
                # the removed passing test has a different name.
                self.check(case("test_removed", classname="old"), case("test_common", child, "new"),
                           0, gate=gate)
                # A new adverse same-name test without a missing passing identity.
                self.check(case("test_common", classname="same"), case("test_common", classname="same") +
                           case("test_common", child, "new"), 0, gate=gate, matched=2)
                # Same name disappeared, but it was already adverse.
                self.check(case("test_common", child, "old"), case("test_common", child, "new"),
                           0, gate=gate)
                # A relocated passing test need not block the selected gate.
                self.check(case("test_common", classname="old"), case("test_common", classname="new"),
                           0, gate=gate)

    def test_multiple_possible_destinations_are_not_paired(self):
        for child, gate, field in ((FAIL, "fail_on_regression", "unmatched_failure_names"),
                                   ("<skipped/>", "fail_on_skip", "unmatched_skip_names")):
            with self.subTest(child):
                report = self.check(case("test_common", classname="old"),
                                    case("test_common", child, "new1") + case("test_common", child, "new2"),
                                    2, gate=gate)
                self.assertEqual(report["presence"][field], 1)
                self.assertEqual(report["change_counts"]["baseline_only"], 1)
                self.assertEqual(report["change_counts"]["candidate_only"], 2)


class RenameBesideRemoval(unittest.TestCase):
    def test_stays_inconclusive(self):
        # Nothing got worse, but the reports cannot show that: "old" may be "new", or "gone" may be.
        for child, gate in ((FAIL, "fail_on_regression"), ("<skipped/>", "fail_on_skip")):
            with self.subTest(gate):
                report = compare(xml(case("keep") + case("gone") + case("old", child)),
                                 xml(case("keep") + case("new", child)), comparable=True)
                self.assertEqual(testhealth.gate_result(report, **{gate: True})[0], 2)


class FileThatStopsLoading(unittest.TestCase):
    def test_vitest_makes_the_regression_gate_inconclusive(self):
        report = fixture("vitest-files")
        self.assertEqual(testhealth.gate_result(report, fail_on_regression=True), (2, [UNMATCHED_FAILURE]))


class TotalsThatDisagree(unittest.TestCase):
    def test_jest_test_turned_into_todo_is_not_called_unchanged(self):
        # jest-junit writes the todo as a passing testcase; only tests="1" differs.
        result = explain(fixture("jest-junit-todo-change"))
        self.assertEqual(result["severity"], "caution")
        self.assertIn("A test report's own totals disagree with the tests it lists; "
                      "the listed tests are used.", result["facts"])
        self.assertNotIn("no changes seen", " ".join(result["facts"]))

    def test_equal_disagreement_on_both_sides_requires_caution(self):
        report = '<testsuite name="s" tests="1">' + case("a") + case("b") + "</testsuite>"
        result = explain(compare(report, report))
        self.assertEqual(result["severity"], "caution")
        self.assertIn("test changes are uncertain", result["headline"])
        self.assertIn("A test report's own totals disagree with the tests it lists; "
                      "the listed tests are used.", result["facts"])
        self.assertNotIn("no changes seen", " ".join(result["facts"]))


class FailuresAreNamed(unittest.TestCase):
    def test_ambiguous_failures_are_named(self):
        # Two projects share names, so breaks, hard and the rest cannot be matched.
        result = explain(compare(xml(case("a") * 2 + case("hard") * 2),
                                 xml(case("a") * 2 + case("hard") + case("hard", FAIL))))
        self.assertIn("Failing in the newer run without a matched older result: 1 (c::hard).",
                      result["facts"])

    def test_at_most_three_names(self):
        result = explain(compare(xml(case("k")), xml(case("k") + "".join(case(f"n{i}", FAIL) for i in range(5)))))
        self.assertIn("Failing in the newer run without a matched older result: 5 "
                      "(c::n0, c::n1, c::n2, and 2 more).", result["facts"])

    def test_unknown_outcomes_are_named(self):
        result = explain(compare(xml(case("a")), xml(case("a", "<flakyFailure/>"))))
        self.assertIn("Outcome unknown in the newer run (for example retried): 1 (c::a).", result["facts"])


class TimestampHint(unittest.TestCase):
    def test_needs_unmatched_suites_on_both_sides(self):
        stamped = xml(case("a"), "c-20260101000000")
        for label, base, head, hinted in (
            ("both", stamped, xml(case("a"), "c-20260101000001"), True),
            ("one", stamped, xml(case("a"), "c"), False),
        ):
            with self.subTest(label):
                checks = " ".join(explain(compare(base, head))["checks"])
                self.assertEqual("--outsuffix ci" in checks, hinted)


class MostlyUnmatched(unittest.TestCase):
    def test_nothing_matched_is_said_first_and_hinted(self):
        result = explain(fixture("xmlrunner"))
        self.assertIn(f"did. None of the {UNRELIABLE} 1 test fails in the newer run.", result["headline"])
        self.assertIn("Tests matched between the two test reports: 0 (older report: 6, newer report: 5).",
                      result["facts"])
        self.assertTrue(any(c.startswith("Hint only: suite names differ") for c in result["checks"]))
        self.assertTrue(any("--outsuffix ci" in c for c in result["checks"]))

    def test_one_of_many_matched(self):
        def report(prefix, classname):
            return xml(case("k") + "".join(case(f"{prefix}{i}", classname=classname) for i in range(9)))

        result = explain(compare(report("t", "old"), report("u", "new")))
        self.assertIn(f"did. Only 1 of 10 {UNRELIABLE} 9 tests from the older report", result["headline"])
        self.assertEqual(result["severity"], "caution")

    def test_half_matched_and_added_tests_do_not_warn(self):
        def report(*names):
            return xml("".join(case(n) for n in names))

        for label, base, head, matched in (
            ("half", ("a", "b"), ("a", "z"), "1 (older report: 2, newer report: 2)"),
            ("many added", ("a",), ("a", "b", "c", "d", "e"), "1 (older report: 1, newer report: 5)"),
        ):
            with self.subTest(label):
                result = explain(compare(report(*base), report(*head)))
                self.assertNotIn("could be matched", result["headline"])
                self.assertIn(f"Tests matched between the two test reports: {matched}.", result["facts"])

class RunnerCommandsInNames(unittest.TestCase):
    NAME = "a ##[error]x \\##[group]"

    def run_main(self, *arguments):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = testhealth.main(list(arguments))
        return code, out.getvalue(), err.getvalue()

    def test_text_and_json_output_never_contain_a_command(self):
        with tempfile.TemporaryDirectory() as folder:
            base, head = Path(folder) / "b.xml", Path(folder) / "h.xml"
            base.write_text(xml(case(self.NAME)), encoding="utf-8")
            head.write_text(xml(case(self.NAME, FAIL)), encoding="utf-8")
            text = self.run_main(str(base), str(head))[1]
            raw = self.run_main(str(base), str(head), "--json")[1]
        for output in (text, raw):
            self.assertNotIn("##[", output)
        row = next(line for line in text.splitlines() if line.startswith("regression: {"))
        self.assertEqual(json.loads(row.partition(": ")[2])["identity"]["name"], self.NAME)
        self.assertEqual(json.loads(raw)["changes"][0]["identity"]["name"], self.NAME)

    def test_usage_error(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as stop:
            testhealth.main(["b", "h", "x\n::error::argv ##[error]y"])
        self.assertEqual(stop.exception.code, 2)
        self.assertIn("unrecognized arguments", err.getvalue())
        self.assertNotIn("##[", err.getvalue())
        self.assertEqual([line for line in err.getvalue().splitlines() if line.startswith("::")], [])

    def test_error_line(self):
        with mock.patch.object(testhealth, "read_report", side_effect=testhealth.ReportError("##[error]x")):
            code, _, err = self.run_main("b", "h")
        self.assertEqual((code, err), (2, "coverwhy-tests: #\\x23[error]x\n"))


class FailureCounts(unittest.TestCase):
    def test_same_named_failing_records_are_each_counted(self):
        result = explain(compare(xml(case("k")), xml(case("k") + case("a", FAIL) * 2)))
        self.assertIn("2 tests fail in the newer run.", result["headline"])
        self.assertIn("Failing in the newer run without a matched older result: 2 (c::a, c::a).",
                      result["facts"])

    def test_unknown_older_outcome_is_not_called_unmatched(self):
        result = explain(compare(xml(case("a", "<flakyFailure/>")), xml(case("a", FAIL))))
        facts = " ".join(result["facts"])
        self.assertNotIn("without a matched older result", facts)
        self.assertIn("Failing in the newer run, older outcome unknown: 1 (c::a).", result["facts"])


class ControlCharacters(unittest.TestCase):
    def test_pattern_matches_exactly_c0_del_and_c1(self):
        wrong = [n for n in range(0x110000)
                 if bool(testhealth.CONTROL.search(chr(n))) != (n < 32 or 127 <= n < 160)]
        self.assertEqual(wrong, [])


class PlaywrightProjectInTestName(unittest.TestCase):
    def test_both_projects_are_matched(self):
        report = fixture("playwright-named")
        # Per project: breaks fails in firefox only, gets_skipped is skipped, hard fails in both runs.
        self.assertEqual(nonzero(report["change_counts"]),
                         {"regression": 1, "newly_skipped": 2, "persistent_failure": 2, "unchanged": 5})
        self.assertIn("Tests matched between the two test reports: 10 (older report: 10, newer report: 10).",
                      explain(report)["facts"])


if __name__ == "__main__":
    unittest.main()
