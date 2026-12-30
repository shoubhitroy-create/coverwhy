"""CTest puts the error in <system-out>; the failure element only says "Failed"."""
from pathlib import Path
import tempfile
import unittest
from xml.sax.saxutils import escape

import coverwhy_triage as triage

FIXTURE = Path(__file__).parent / "tests/fixtures/ctest/failures.junit"


def case(name, output, message="Failed", status="fail", body=""):
    return (f'<testcase name="{name}" classname="{name}" status="{status}">'
            f'<failure message="{message}">{body}</failure><system-out>{escape(output)}</system-out></testcase>')


def diagnose(*cases):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder, "results.xml")
        path.write_text(f"<testsuite>{''.join(cases)}</testsuite>", encoding="utf-8")
        return triage.diagnose_run(triage.read_run(path))


def groups(result):
    return [(c["count"], c["signature"]) for c in result["clusters"]]


class CTestOutputTests(unittest.TestCase):
    def test_real_report(self):
        result = triage.diagnose_run(triage.read_run(FIXTURE))
        found = {tuple(t["name"] for t in c["tests"]): c["signature"] for c in result["clusters"]}
        self.assertIn("connection refused: db at 127.0.0.1:<port>", found[("net1", "net2")])
        self.assertIn("refused 127.0.0.1:<port>", found[("gtest_a",)])
        self.assertIn("Expected equality of these values: | 3 | 4", found[("gtest_b",)])
        self.assertNotIn("Running main()", found[("gtest_a",)])
        # CTest's own words stay as they are, and a test that printed nothing has no message.
        self.assertEqual(found[("assert",)], "Subprocess aborted")
        self.assertEqual(found[("segv",)], "SEGFAULT")
        self.assertEqual(found[("slow",)], "Timeout")
        self.assertEqual(found[("quiet",)], "No error message recorded")

    def test_different_output_stays_apart(self):
        result = diagnose(case("a", "starting\ncannot open a.cfg"), case("b", "starting\ncannot open b.cfg"))
        self.assertEqual([count for count, _ in groups(result)], [1, 1])

    def test_later_assertions_are_compared_too(self):
        def log(name, second):
            return (f"[ RUN      ] S.{name}\nt.cc:1: Failure\nshared\n\nt.cc:2: Failure\n{second}\n\n"
                    f"[  FAILED  ] S.{name} (0 ms)\n")
        self.assertEqual(len(groups(diagnose(case("a", log("a", "x")), case("b", log("b", "y"))))), 2)
        self.assertEqual([count for count, _ in groups(diagnose(case("a", log("a", "x")), case("b", log("b", "x"))))], [2])

    def test_plain_log_saying_failure_keeps_every_line(self):
        result = diagnose(case("a", "open a.cfg\nresult: Failure"), case("b", "open b.cfg\nresult: Failure"))
        self.assertEqual([count for count, _ in groups(result)], [1, 1])

    def test_very_long_output_is_not_guessed_from(self):
        long = "same start\n" * 7000
        result = diagnose(case("a", long + "end a"), case("b", long + "end b"))
        self.assertEqual(groups(result), [(2, "No error message recorded")])

    def test_other_reports_are_unchanged(self):
        for row in (case("a", "log line", status="run"),
                    case("a", "log line", message="expected 1, got 2"),
                    case("a", "log line", body="expected 1, got 2")):
            self.assertNotIn("log line", groups(diagnose(row))[0][1])

    def test_timeout_word_in_a_log_is_not_a_timeout(self):
        self.assertEqual(diagnose(case("a", "request timed out"))["clusters"][0]["kind"], "unclassified")


class DisabledTestTotalsTests(unittest.TestCase):
    """CTest and GoogleTest count disabled tests apart from skipped ones."""

    def test_real_reports_are_consistent(self):
        for name, skipped in (("ctest-disabled.junit", 1), ("gtest-disabled.junit", 2)):
            with self.subTest(name=name):
                result = triage.diagnose_run(triage.read_run(FIXTURE.with_name(name)))
                self.assertEqual(result["counts"]["skipped"], skipped)
                self.assertNotIn("outcome_totals", [n["code"] for n in result["completeness"]["notes"]])

    def test_wrong_totals_are_still_reported(self):
        body = '<testsuite tests="1" skipped="0" disabled="3"><testcase name="a" status="disabled"/></testsuite>'
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "results.xml")
            path.write_text(body, encoding="utf-8")
            result = triage.diagnose_run(triage.read_run(path))
        self.assertIn("outcome_totals", [n["code"] for n in result["completeness"]["notes"]])


if __name__ == "__main__":
    unittest.main()
