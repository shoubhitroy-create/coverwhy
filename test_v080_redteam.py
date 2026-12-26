"""Red-team regressions for v0.8.0. Each test states the wanted behaviour and failed when it was written."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from xml.sax.saxutils import escape, quoteattr

import coverwhy
import coverwhy_triage as triage

ROOT = Path(__file__).resolve().parent
MARKS = {"P": "", "F": '<failure message="boom"/>', "S": "<skipped/>", "U": "<flakyFailure/>"}


def case(name, mark="P", cls="c"):
    return f'<testcase name="{name}" classname="{cls}">{MARKS.get(mark, mark)}</testcase>'


def suite(*cases, attrs=""):
    return f'<testsuite name="s" {attrs}>{"".join(cases)}</testsuite>'


def fail(message, body="", kind=""):
    text = quoteattr(message).replace("\n", "&#10;")
    return f"<failure type={quoteattr(kind)} message={text}>{escape(body)}</failure>"


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.number = 0

    def run_of(self, text):
        self.number += 1
        path = self.folder / f"r{self.number}.xml"
        path.write_text(text, encoding="utf-8")
        return triage.read_run(path)

    def one(self, *cases, attrs=""):
        return triage.diagnose_run(self.run_of(suite(*cases, attrs=attrs)))

    def two(self, old, new):
        return triage.compare_runs(self.run_of(suite(*old)), self.run_of(suite(*new)))

    def past(self, *patterns):
        return triage.history([self.run_of(suite(*(case(f"t{i}", p[day]) for i, p in enumerate(patterns) if p[day] != "."),
                                                 attrs=f'id="{day}"')) for day in range(len(patterns[0]))])


class Reader(Base):
    def test_multibyte_encoding_is_an_input_error(self):
        path = self.folder / "sjis.xml"
        path.write_text('<?xml version="1.0" encoding="shift_jis"?>' + suite(case("a")), encoding="ascii")
        done = subprocess.run([sys.executable, str(ROOT / "testhealth.py"), "diagnose", str(path)], capture_output=True, text=True)
        self.assertEqual(done.returncode, 2)
        self.assertNotIn("Traceback", done.stderr)

    def test_unknown_child_element_is_not_a_pass(self):
        for element in ("warning", "ignored", "Failure"):
            with self.subTest(element):
                self.assertEqual(self.one(case("a", f'<{element} message="x"/>'))["counts"]["passed"], 0)

    def test_empty_report_in_folder_is_not_ignored(self):
        reports = self.folder / "reports"
        reports.mkdir()
        (reports / "TEST-a.xml").write_text(suite(case("a"), attrs='tests="1"'), encoding="utf-8")
        for content in ("", '<?xml version="1.0"?>\n'):
            with self.subTest(content):
                (reports / "TEST-b.xml").write_text(content, encoding="utf-8")
                self.assertEqual(triage.diagnose_run(triage.read_run(reports))["completeness"]["status"], "incomplete")

    def test_other_xml_with_a_long_comment_is_left_out(self):
        reports = self.folder / "reports"
        reports.mkdir()
        (reports / "a.xml").write_text(suite(case("a"), attrs='tests="1"'), encoding="utf-8")
        (reports / "pom.xml").write_text("<project><!--" + "x" * 5000 + "--></project>", encoding="utf-8")
        result = triage.diagnose_run(triage.read_run(reports))
        self.assertEqual((result["completeness"]["status"], result["ignored_files"]), ("consistent", 1))

    def test_missing_tests_in_one_file_are_not_hidden_by_another(self):
        reports = self.folder / "reports"
        reports.mkdir()
        (reports / "a.xml").write_text(suite(case("a"), case("b"), attrs='tests="4"'), encoding="utf-8")
        (reports / "b.xml").write_text(suite(case("x"), case("y")), encoding="utf-8")
        self.assertEqual(triage.diagnose_run(triage.read_run(reports))["completeness"]["status"], "possibly_incomplete")

    def test_decimal_comma_is_not_thousands(self):
        result = self.one('<testcase name="a" classname="c" time="0,123"/>')
        self.assertNotEqual([row["seconds"] for row in result["slowest"]], ["123"])


class Signatures(Base):
    def groups(self, *failures):
        return len(self.one(*(case(f"t{i}", f) for i, f in enumerate(failures)))["clusters"])

    def test_different_errors_stay_apart(self):
        go = "=== RUN   T\n    a_test.go:10: {}\n    a_test.go:30: cleanup done\n--- FAIL: T (0.00s)"
        for tool, a, b in (
                ("gtest", fail("a.cc:1\nExpected equality of these values:\n  1\n  2"), fail("a.cc:9\nValue of: ok\n  Actual: false")),
                ("gtest exception", fail('unknown file\nC++ exception with description "x"'), fail('unknown file\nC++ exception with description "y"')),
                ("NUnit", fail("  Expected: 1\n  But was:  2"), fail("  Expected: 1\n  But was:  3")),
                ("RSpec", fail("\nexpected: 5\n     got: 3"), fail("\nexpected: 5\n     got: 4")),
                ("Hamcrest", fail("\nExpected: is <5>\n     but: was <3>"), fail("\nExpected: is <5>\n     but: was <4>")),
                ("JUnit assertAll", fail("Multiple Failures (2 failures)\n\tE: price"), fail("Multiple Failures (2 failures)\n\tE: user")),
                ("nextest", fail("thread 'main' panicked at src/lib.rs:5:9", "thread 'main' panicked at src/lib.rs:5:9:\ndisk full"),
                 fail("thread 'main' panicked at src/lib.rs:9:9", "thread 'main' panicked at src/lib.rs:9:9:\nindex out of bounds")),
                ("go", fail("Failed", go.format("price is wrong")), fail("Failed", go.format("user not found"))),
                ("large numbers", fail("assert 1000000 == 1000001"), fail("assert 1000000 == 2000000"))):
            with self.subTest(tool):
                self.assertEqual(self.groups(a, b), 2)

    def test_phpunit_data_sets_share_an_error(self):
        cases = [f'<testcase name="testAdd with data set #{i}" classname="M">'
                 f"<failure>M::testAdd with data set #{i} ({i}, 2)\nFailed asserting that false is true.</failure></testcase>" for i in range(2)]
        self.assertEqual(len(self.one(*cases)["clusters"]), 1)


    def title(self, failure, name="t", cls="c"):
        return self.one(f'<testcase name="{name}" classname="{cls}">{failure}</testcase>')["clusters"][0]["signature"]

    def test_second_round(self):
        self.assertEqual(self.title(fail("/s/a.cc:3\nFailed\ndisk exploded")), "disk exploded")
        self.assertEqual(self.title(fail("TcpStream::connect failed: refused", "TcpStream::connect failed: refused\nstack backtrace:\n 0: std::rt"),
                                    name="connect"), "TcpStream::connect failed: refused")
        rust = "thread 't' panicked at src/lib.rs:5:9:\nassertion `left == right` failed\n  left: {}\n right: {}"
        go = "    a_test.go:1: REAL ERROR {}\n" + "\n".join(f"    a_test.go:{i}: step {i}" for i in range(2, 9))
        catch = "FAILED:\n  REQUIRE( v == w )\nwith expansion:\n  { 1, 2 }\n  ==\n  { %d }\nat a.cpp:3"
        for tool, a, b in (("rust", fail("thread 't' panicked at src/lib.rs:5:9", rust.format(1, 2)), fail("thread 't' panicked at src/lib.rs:5:9", rust.format(7, 8))),
                           ("go", fail("Failed", go.format("TA")), fail("Failed", go.format("TB"))),
                           ("catch2", fail("v == w", catch % 3, "REQUIRE"), fail("v == w", catch % 4, "REQUIRE"))):
            with self.subTest(tool):
                self.assertEqual(self.groups(a, b), 2)

    def test_changing_waiting_time_is_the_same_error(self):
        text = "Timed out retrying after {}ms: Expected to find element"
        self.assertEqual(self.groups(fail(text.format(4000)), fail(text.format(4050))), 1)


class Headlines(Base):
    def test_class_named_at_the_end_of_a_test_name(self):
        headline = self.two([case("opens the Cart", cls="Cart"), case("closes", cls="Cart")], [case("opens the Cart", cls="Cart")])["headline"]
        self.assertNotIn("The only test", headline)

    def test_unknown_in_both_runs(self):
        self.assertIn("at least one", self.two([case("a", "U"), case("b")], [case("a", "U"), case("b"), case("c")])["headline"])

    def test_unknown_tests_ran_too(self):
        def coverage(count):
            return coverwhy.parse_profile("mode: set\n" + "".join(f"a.go:{i}.1,{i}.9 1 {int(i <= count)}\n" for i in range(1, 11)))
        tests = self.two([case("a"), case("b")], [case("a", "U"), case("b")])
        self.assertEqual(triage.combine(coverwhy.compare(coverage(5), coverage(4)), tests)["related_observations"], [])

    def test_changed_outcome_is_not_called_unchanged(self):
        for name, old, new in (("unknown to failing", "U", "F"), ("passed to unknown", "P", "U"), ("skipped to passed", "S", "P")):
            with self.subTest(name):
                headline = self.two([case("a", old), case("b")], [case("a", new), case("b")])["headline"]
                self.assertNotIn("No test changed its outcome", headline)
                self.assertNotIn("in both reports", headline)

    def test_ambiguous_tests_that_vanish_are_mentioned(self):
        headline = self.two([case("a"), case("a"), case("b")], [case("b")])["headline"]
        self.assertNotIn("No test changed its outcome", headline)

    def test_same_error_counts_only_the_tests_it_names(self):
        headline = self.two([case("a"), case("b"), case("u", "U")], [case("a", fail("ValueError: A")), case("b", fail("KeyError: B")),
                                                                    case("u", fail("ValueError: A"))])["headline"]
        self.assertNotIn("all with the same error", headline)

    def test_group_does_not_depend_on_the_test_name(self):
        headline = self.two([case("test_login", cls="tests.test_login"), case("test_logout", cls="tests.test_login")],
                            [case("test_login", cls="tests.test_login")])["headline"]
        self.assertNotIn("The only test", headline)

    def test_vanished_count_is_not_called_the_only_test(self):
        headline = self.two([case("a"), case("x", cls="V"), case("y", "S", cls="V")], [case("a")])["headline"]
        self.assertNotIn("The only test", headline)

    def test_suite_error_and_crash_reach_the_headline(self):
        for extra in ('<error message="database down"/>', "<system-out>panic: boom</system-out>"):
            with self.subTest(extra):
                self.assertNotEqual(self.one(case("a"), extra)["headline"], "No failures recorded in 1 test.")

    def test_unknown_is_not_called_skipped(self):
        self.assertNotIn("every test was skipped", " ".join(self.one(case("a", "U"))["next_steps"]))

    def test_fewer_tests_ran_only_when_true(self):
        def coverage(count):
            return coverwhy.parse_profile("mode: set\n" + "".join(f"a.go:{i}.1,{i}.9 1 {int(i <= count)}\n" for i in range(1, 11)))
        tests = self.two([case("a"), case("b")], [case("a"), case("c"), case("d"), case("e")])
        related = triage.combine(coverwhy.compare(coverage(5), coverage(4)), tests)["related_observations"]
        self.assertNotIn("Fewer tests ran", " ".join(related))


class Past(Base):
    def test_history_does_not_deny_failures(self):
        for patterns in (("FFP", "PPP"), ("SSF", "PPP"), ("UUU", "PPP"), ("...", "...")):
            with self.subTest(patterns):
                self.assertNotIn("No repeated failures", self.past(*patterns)["headline"])

    def test_duplicate_that_always_fails_is_mentioned(self):
        runs = [self.run_of(suite(case("a", "F"), case("a", "F"), attrs=f'id="{i}"')) for i in range(3)]
        self.assertNotIn("No repeated failures", triage.history(runs)["headline"])

    def test_problems_of_single_runs_are_mentioned(self):
        good = suite(case("a"), attrs='tests="1"')
        for last in (suite(case("a"), attrs='tests="9"'), suite(case("a"), '<error message="db down"/>')):
            self.assertNotIn("No repeated failures", triage.history([self.run_of(good), self.run_of(last)])["headline"])
        twice = suite(case("a"), case("a"), case("b"))
        self.assertNotIn("No repeated failures", triage.history([self.run_of(twice), self.run_of(suite(case("b")))])["headline"])
        self.assertNotIn("No repeated failures", triage.history([self.run_of(suite(case("a", "U"), case("a", "U"), attrs=f'id="{i}"')) for i in "12"])["headline"])

    def test_unknown_outcome_may_have_been_a_pass(self):
        self.assertNotIn("has not passed since", self.past("PFU")["headline"])
        self.assertNotIn("every time it ran", self.past("FUF")["headline"])


class Action(Base):
    def test_unreadable_encoding_never_fails_a_passing_coverage_job(self):
        path, summary, output = (self.folder / name for name in ("t.xml", "summary.md", "output.txt"))
        path.write_text('<?xml version="1.0" encoding="shift_jis"?>' + suite(case("a")), encoding="ascii")
        env = {k: v for k, v in os.environ.items() if not k.startswith("COVER_")}
        env.update(GITHUB_STEP_SUMMARY=str(summary), GITHUB_OUTPUT=str(output), COVER_TESTS_HEAD=str(path),
                   COVER_BASE=str(ROOT / "examples/base.out"), COVER_HEAD=str(ROOT / "examples/head.out"))
        done = subprocess.run([sys.executable, "-I", str(ROOT / "summary.py")], env=env, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)


if __name__ == "__main__":
    unittest.main()
