"""v0.8.0: the tolerant reader, error signatures, one-run, two-run, combined and history results."""
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock
from xml.sax.saxutils import quoteattr

import coverwhy
import coverwhy_samples as samples
import coverwhy_triage as triage
import testhealth
from testhealth import ReportError

ROOT = Path(__file__).resolve().parent
SHAPES = ROOT / "tests/fixtures/junit"
MESSAGES = ROOT / "tests/fixtures/junit_messages"


def case(name, outcome="", message="", body="", type_attr="", attrs='classname="c"'):
    inner = f"<{outcome} type={quoteattr(type_attr)} message={quoteattr(message)}>{body}</{outcome}>" if outcome else ""
    return f"<testcase name={quoteattr(name)} {attrs}>{inner}</testcase>"


def suite(*cases, name="s", attrs=""):
    return f'<testsuite name="{name}" {attrs}>{"".join(cases)}</testsuite>'


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.number = 0

    def run_of(self, content, **options):
        self.number += 1
        path = self.folder / f"r{self.number}.xml"
        path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
        return triage.read_run(path, **options)

    def one(self, content):
        return triage.diagnose_run(self.run_of(content))

    def two(self, old, new, **options):
        return triage.compare_runs(self.run_of(old), self.run_of(new), **options)

    def title(self, message="", body="", type_attr="", name="t"):
        return self.one(suite(case(name, "failure", message, body, type_attr)))["clusters"][0]["signature"]


class OneRun(Base):
    def test_target_report_shows_the_main_group_first(self):
        result = self.one(samples.failures())
        self.assertEqual(result["counts"], {"tests": 100, "passed": 81, "failed": 12, "errors": 2, "skipped": 5, "unknown": 0})
        self.assertEqual([(c["count"], c["failures"], c["errors"]) for c in result["clusters"]], [(12, 12, 0), (2, 0, 2)])
        self.assertTrue(result["headline"].startswith("14 of 100 tests failed. 12 of them report the same error: ConnectionRefusedError"))
        self.assertEqual(result["clusters"][0]["masked"], ["port"])
        self.assertEqual(result["clusters"][0]["groups"], [{"name": "tests.test_orders", "count": 9}, {"name": "tests.test_cart", "count": 3}])
        self.assertIn("127.0.0.1:50001", result["clusters"][0]["tests"][0]["message"])
        self.assertEqual(result["skips"][0]["reason"], "needs a browser")
        self.assertEqual(result["completeness"]["status"], "consistent")

    def test_real_messages(self):
        wanted = {
            "pytest": ("ConnectionError: could not connect to http://localhost:<port>/api after <duration> (request <id>)", 3),
            "pytest-collection": ("[collection] ModuleNotFoundError: No module named 'not_a_module'", 1),
            "jest-junit": ("TypeError: Cannot read properties of undefined (reading 'items')", 4),
            "vitest": ("TypeError: Cannot read properties of undefined (reading 'items')", 4),
            "mocha-xunit": ("TypeError: Cannot read properties of undefined (reading 'items')", 3),
            "node": ("TypeError: Cannot read properties of undefined (reading 'items')", 3),
            # One of the two tests also logs a line, which Go writes exactly like an error.
            "go-junit-report": ("No error message recorded", 2)}
        for name, (title, count) in wanted.items():
            with self.subTest(name):
                top = triage.diagnose_run(triage.read_run(MESSAGES / f"{name}.junit"))["clusters"][0]
                self.assertEqual((top["signature"], top["count"]), (title, count))

    def test_kinds_come_from_the_report(self):
        for name, kinds in {
                "pytest": {"exception", "assertion", "setup", "teardown", "timeout"},
                "jest-junit": {"exception", "assertion", "timeout"}, "vitest": {"exception", "assertion", "timeout", "unclassified"},
                "go-junit-report": {"unclassified", "build"}}.items():
            with self.subTest(name):
                self.assertEqual({c["kind"] for c in triage.diagnose_run(triage.read_run(MESSAGES / f"{name}.junit"))["clusters"]}, kinds)

    def test_ordinary_numbers_do_not_merge(self):
        result = self.one(suite(case("a", "failure", "assert 1 == 2"), case("b", "failure", "assert 3 == 4")))
        self.assertEqual(len(result["clusters"]), 2)
        self.assertIn("No two of them report the same error.", result["headline"])

    def test_masks(self):
        for text, wanted in {
                "at 0x7f00deadbeef": "at <address>", "Foo@1f2e3d4c": "Foo@<address>", "0x1F": "0x1F",
                "took 5.02s": "took <duration>", "list[5m]": "list[5m]", "/tmp/a/b.txt gone": "<temporary path> gone",
                r"C:\Users\x\AppData\Local\Temp\q\a.txt gone": "<temporary path> gone", "main.py:12:3 bad": "main.py:<line> bad",
                "2026-01-02T03:04:05.123Z late": "<time> late", "commit deadbeefcafe1234": "commit <id>", "row 1234567": "row <number>",
                "row 12345": "row 12345", "db.example:5432 down": "db.example:5432 down"}.items():
            with self.subTest(text):
                self.assertEqual(self.title(text), wanted)

    def test_generic_matcher_lines_keep_their_values(self):
        body = "Error: expect(received).toBe(expected) // Object.is equality\n\nExpected: {}\nReceived: 2\n    at Object.x (a.js:1:2)"
        result = self.one(suite(case("a", "failure", body=body.format(1)), case("b", "failure", body=body.format(3))))
        self.assertEqual(len(result["clusters"]), 2)
        self.assertIn("Expected: 1 | Received: 2", result["clusters"][0]["signature"])
        self.assertNotIn("a.js", result["clusters"][0]["signature"])

    def test_no_message_is_said_and_not_called_the_same_error(self):
        result = self.one(suite(case("a", "failure"), case("b", "failure", "Failed")))
        self.assertFalse(result["clusters"][0]["has_message"])
        self.assertEqual(result["headline"], "All 2 tests failed. They all have no error message in the report.")
        self.assertIn("does not say why", result["next_steps"][0])

    def test_java_exception_without_message_uses_the_first_own_frame(self):
        body = "java.lang.IllegalStateException\n\tat java.base/java.util.X.y(X.java:1)\n\tat shop.Cart.total(Cart.java:9)"
        self.assertEqual(self.title(body=body, type_attr="java.lang.IllegalStateException"),
                         "java.lang.IllegalStateException: (no message) at shop.Cart.total")

    def test_gotestsum_skip_message_holds_the_output(self):
        message = "=== RUN   TestPage\n    shop_test.go:10: needs a browser\n--- SKIP: TestPage (0.00s)\n"
        text = suite(case("a", "skipped", message), case("b", "failure", message))
        result = self.one(text)
        self.assertEqual(result["skips"][0]["reason"], "needs a browser")
        self.assertEqual(result["clusters"][0]["signature"], "needs a browser")

    def test_dotnet_writes_a_space_before_the_colon(self):
        result = self.one(suite(case("a", "failure", "System.InvalidOperationException : no answer", type_attr="failure")))["clusters"][0]
        self.assertEqual((result["type"], result["kind"], result["signature"]),
                         ("System.InvalidOperationException", "exception", "System.InvalidOperationException: no answer"))

    def test_retries_are_unknown_not_passed(self):
        result = self.one(suite('<testcase name="a" classname="c"><flakyFailure/></testcase>', case("b")))
        self.assertEqual((result["counts"]["unknown"], result["counts"]["passed"]), (1, 1))
        self.assertIn("unknown outcome", result["headline"])

    def test_unrecognised_status_is_never_passed(self):
        for status, field in (("Inconclusive", "unknown"), ("failed", "failed"), ("notrun", "skipped"), ("error", "errors"), ("run", "passed")):
            with self.subTest(status):
                self.assertEqual(self.one(suite(case("a", attrs=f'classname="c" status="{status}"')))["counts"][field], 1)
        self.assertEqual(self.one(suite(case("a", attrs='classname="c" status="run" result="suppressed"')))["counts"]["skipped"], 1)
        self.assertEqual(self.one(suite(case("a", attrs='classname="c" failure="x"')))["counts"]["unknown"], 1)

    def test_totals(self):
        for attrs, status, code in ((' tests="4"', "possibly_incomplete", "missing_tests"), (' tests="1"', "inconsistent", "extra_tests"),
                                    (' tests="2" failures="1"', "possibly_incomplete", "missing_failures"), (' tests="2"', "consistent", None),
                                    ("", "not_declared", None)):
            with self.subTest(attrs):
                result = self.one(suite(case("a"), case("b"), attrs=attrs))["completeness"]
                self.assertEqual(result["status"], status)
                wanted = [code] if code else []
                if code == "missing_failures":
                    wanted.append("outcome_totals")
                self.assertEqual([n["code"] for n in result["notes"]], wanted)
        self.assertIn("lists 2; 2 have no record", self.one(suite(case("a"), case("b"), attrs='tests="4"'))["completeness"]["notes"][0]["text"])

    def test_aggregate_skip_discrepancy_is_not_no_change(self):
        cases = [case(f"t{i}") for i in range(52)]
        old = suite(*cases, attrs='tests="52" failures="0" errors="0" skipped="0"')
        damaged = suite(*cases, attrs='tests="52" failures="0" errors="0" skipped="10"')
        result = self.two(old, damaged)
        self.assertEqual((result["status"], result["matched"], result["after"]["skipped"]), ("caution", 52, 0))
        self.assertEqual(result["counts"]["newly_skipped"], 0)
        self.assertNotIn("No test changed", result["headline"])
        self.assertIn("prevents a complete assessment", result["headline"])
        self.assertIn("skipped: 10 declared, 0 recorded", str(result["integrity"]))
        single = self.one(damaged)
        self.assertEqual(single["completeness"]["status"], "possibly_incomplete")
        self.assertEqual(single["counts"]["passed"], 52)  # listed observations, not an invented skip identity
        actual = suite(*(case(f"t{i}", "skipped" if i < 10 else "") for i in range(52)),
                       attrs='tests="52" failures="0" errors="0" skipped="10"')
        self.assertEqual(self.two(old, actual)["counts"]["newly_skipped"], 10)
        self.assertEqual(self.one(actual)["completeness"]["status"], "consistent")

    def test_per_container_outcome_counts_do_not_cancel(self):
        # The root totals agree, but each child declares the wrong skipped count.
        a = suite(case("a"), name="a", attrs='tests="1" skipped="1"')
        b = suite(case("b", "skipped"), name="b", attrs='tests="1" skipped="0"')
        root = '<testsuites tests="2" skipped="1">' + a + b + '</testsuites>'
        result = self.one(root)
        self.assertEqual(result["counts"]["skipped"], 1)
        notes = [n["text"] for n in result["completeness"]["notes"] if n["code"] == "outcome_totals"]
        self.assertEqual(len(notes), 1)
        self.assertIn("2 suites or containers", notes[0])
        self.assertIn("skipped: 1 declared, 0 recorded", notes[0])
        self.assertIn("skipped: 0 declared, 1 recorded", notes[0])
        for filename, data in (("a.xml", a), ("b.xml", b)):
            (self.folder / filename).write_text(data, encoding="utf-8")
        multi = triage.diagnose_run(triage.read_run([self.folder / "a.xml", self.folder / "b.xml"]))
        self.assertEqual(multi["completeness"]["status"], "possibly_incomplete")
        self.assertEqual(multi["counts"]["skipped"], 1)
        # Combined failure count agrees, but error/failure declarations disagree.
        wrong_kind = self.one(suite(case("f", "failure"), attrs='tests="1" failures="0" errors="1"'))
        self.assertIn("failure: 0 declared, 1 recorded", str(wrong_kind["completeness"]["notes"]))
        self.assertIn("error: 1 declared, 0 recorded", str(wrong_kind["completeness"]["notes"]))

    def test_conflicting_terminal_outcomes_are_unknown(self):
        old = suite(case("a"))
        for attrs, content in (('status="failure"', '<skipped/>'), ('result="failed"', '<skipped/>'),
                               ('status="passed"', '<skipped/>'), ('status="skipped"', '<failure/>'),
                               ('status="failed" result="skipped"', ''), ('skipped="true"', '<failure/>'),
                               ('', '<failure/><skipped/>'), ('', '<skipped/><failure/>'),
                               ('', '<failure/><error/>')):
            with self.subTest(attrs=attrs, content=content):
                text = suite(f'<testcase name="a" classname="c" {attrs}>{content}</testcase>')
                one = self.one(text)
                self.assertEqual(one["counts"]["unknown"], 1)
                self.assertEqual(one["counts"]["skipped"] + one["counts"]["passed"] + one["counts"]["failed"] + one["counts"]["errors"], 0)
                self.assertIn("mixed_outcome", [n["code"] for n in one["completeness"]["notes"]])
                compared = self.two(old, text)
                self.assertEqual((compared["status"], compared["counts"]["unknown"], compared["counts"]["newly_skipped"]), ("caution", 1, 0))
                self.assertNotIn("No test changed", compared["headline"])
        for attrs, content, status in (('status="run" result="suppressed"', '', "skipped"),
                                       ('status="run"', '<failure/><failure/>', "failed"),
                                       ('status="completed"', '<skipped/>', "skipped"),
                                       ('status="passed"', '', "passed")):
            one = self.one(suite(f'<testcase name="a" classname="c" {attrs}>{content}</testcase>'))
            self.assertEqual(one["counts"][status], 1)
            self.assertNotIn("mixed_outcome", [n["code"] for n in one["completeness"]["notes"]])

    def test_other_declared_count_contradictions_are_caution(self):
        # Exact real saved Jest producer report: todo changed aggregate count, not the testcase rows.
        result = triage.compare_runs(triage.read_run(SHAPES / "jest-junit-todo-change.base.junit"),
                                     triage.read_run(SHAPES / "jest-junit-todo-change.head.junit"))
        self.assertEqual(result["status"], "caution")
        self.assertNotIn("No test changed", result["headline"])
        self.assertIn("extra_tests", [n["code"] for n in result["integrity"]])
        bad = suite(case("a"), attrs='tests="1" skipped="bad"')
        self.assertEqual(self.two(suite(case("a")), bad)["status"], "caution")
        history = triage.history([self.run_of(suite(case("a"))), self.run_of(bad)])
        self.assertIn("bad_total", [n["code"] for n in history["notes"]])
        self.assertIn("Some of the reports have problems", history["headline"])

    def test_cut_off_report_keeps_the_tests_before_the_cut(self):
        text = suite(case("a", "failure", "boom"), case("b"), case("c"))
        result = self.one(text[:text.index('<testcase name="c"') + 20])
        self.assertEqual((result["counts"]["tests"], result["completeness"]["status"]), (2, "incomplete"))
        self.assertIn("The report is incomplete.", result["headline"])
        result = self.one(suite(case("a"), case("b", "failure", body="\x1b[31m")))
        self.assertIn("stops being valid XML at line 1, inside the test b", result["completeness"]["notes"][0]["text"])

    def test_tolerated_problems_become_notes(self):
        result = self.one(suite(
            case("a", attrs='classname="c" time="1,234.5"'), case("b", attrs='classname="c" time="soon"'), "<testcase/>",
            case("d", "failure", "x")[:-11] + "<error/></testcase>", '<error message="cannot start database"/>', "<group>" + case("g") + "</group>"))
        codes = {n["code"]: n["text"] for n in result["completeness"]["notes"]}
        self.assertEqual(set(codes), {"bad_time", "unnamed", "mixed_outcome", "suite_error", "unknown_element"})
        self.assertIn("cannot start database", codes["suite_error"])
        self.assertEqual(result["counts"]["tests"], 5)
        self.assertEqual(result["slowest"][0]["seconds"], "1234.5")

    def test_go_panic_in_suite_output_is_reported(self):
        result = triage.diagnose_run(triage.read_run(MESSAGES / "go-junit-report.junit"))
        self.assertIn("panic: assignment to entry in nil map", result["completeness"]["notes"][0]["text"])

    def test_no_tests_and_all_skipped(self):
        self.assertEqual(self.one("<testsuites/>")["headline"], "This report contains no tests.")
        result = self.one(suite(case("a", "skipped"), case("b", "skipped")))
        self.assertEqual(result["headline"], "No test ran: all 2 recorded tests were skipped.")

    def test_wrong_kinds_of_file(self):
        for text, words in (("<coverage/>", "coverage report"), ("<TestRun/>", "TRX"), ("<assemblies/>", "xUnit.net"), ("<html/>", "HTML"),
                            ("", "empty"), ("hello", "not readable XML"), ("<x/>", "not a JUnit report"),
                            ("<!DOCTYPE a [<!ENTITY b 'c'>]><testsuite/>", "document type")):
            with self.subTest(text), self.assertRaisesRegex(ReportError, words):
                self.one(text)

    def test_file_urls_and_external_entities_are_not_opened(self):
        secret = self.folder / "secret.txt"
        secret.write_text("hidden", encoding="utf-8")
        with self.assertRaises(ReportError):
            self.one(f'<!DOCTYPE a [<!ENTITY b SYSTEM "{secret.as_uri()}">]><testsuite><testcase name="&b;"/></testsuite>')
        self.assertNotIn("hidden", json.dumps(self.one(suite(case("a", attrs=f'classname="c" file="{secret}"')))))

    def test_folder_of_reports(self):
        reports = self.folder / "target" / "surefire-reports"
        (reports / "deep").mkdir(parents=True)
        (reports / "TEST-a.xml").write_text(suite(case("a"), attrs='tests="1"'), encoding="utf-8")
        (reports / "deep" / "TEST-b.xml").write_text(suite(case("b", "failure", "x"), attrs='tests="1" failures="1"'), encoding="utf-8")
        (reports / "pom.xml").write_text("<project/>", encoding="utf-8")
        result = triage.diagnose_run(triage.read_run(reports))
        self.assertEqual((result["counts"]["tests"], result["files"], result["ignored_files"]), (2, 2, 1))
        self.assertEqual(result["completeness"]["status"], "consistent")
        (reports / "TEST-c.xml").write_text("<testsuite><testcase", encoding="utf-8")
        result = triage.diagnose_run(triage.read_run(reports))
        self.assertEqual(result["completeness"]["status"], "incomplete")
        self.assertIn("TEST-c.xml", result["completeness"]["notes"][0]["text"])
        with self.assertRaisesRegex(ReportError, "no JUnit XML reports"):
            empty = self.folder / "empty"
            empty.mkdir()
            triage.read_run(empty)
        with self.assertRaisesRegex(ReportError, "listed twice"):
            triage.read_run([reports / "TEST-a.xml", reports])

    def test_links_inside_a_folder_are_not_followed(self):
        outside = self.folder / "outside.xml"
        outside.write_text(suite(case("secret")), encoding="utf-8")
        reports = self.folder / "reports"
        reports.mkdir()
        (reports / "a.xml").write_text(suite(case("a")), encoding="utf-8")
        try:
            (reports / "b.xml").symlink_to(outside)
            (reports / "loop").symlink_to(self.folder, target_is_directory=True)
        except OSError as error:
            self.skipTest(f"links are not available: {error}")
        self.assertEqual(triage.diagnose_run(triage.read_run(reports))["counts"]["tests"], 1)

    def test_limits(self):
        with mock.patch.object(triage, "MAX_CASES", 2), self.assertRaisesRegex(ReportError, "more than 2 tests"):
            self.one(suite(case("a"), case("b"), case("c")))
        with mock.patch.object(triage, "MAX_BYTES", 10), self.assertRaisesRegex(ReportError, "larger than"):
            self.one(suite(case("a")))
        with self.assertRaisesRegex(ReportError, "nested deeper"):
            self.one("<testsuite>" * 40 + "</testsuite>" * 40)

    def test_hostile_text_is_fast(self):
        for text in ("(" * 200_000, "a:" * 200_000, "1.1.1.1:" * 100_000, "/tmp/" * 100_000, "a." * 200_000, " " * 500_000 + "x",
                     "C:\\" + "a\\" * 200_000, "[1;" * 200_000, "0" * 400_000, "E  " * 100_000, "a\n" * 200_000, "x.go:1: " * 90_000):
            with self.subTest(text[:12]):
                started = time.perf_counter()
                self.one(suite(*(case(f"t{i}", "failure", text, text) for i in range(3))))
                self.assertLess(time.perf_counter() - started, 5)

    def test_invisible_characters_do_not_reach_the_output(self):
        dumped = json.dumps(self.one(suite(case("a\u202eb\u200b", "failure", "x\u2066y\u0085z"))), ensure_ascii=False)
        for char in "\u202e\u200b\u2066\u0085":
            self.assertNotIn(char, dumped)


class TwoRuns(Base):
    def test_every_kind_of_change(self):
        old = suite(case("breaks"), case("errors"), case("fixed", "failure", "x"), case("skips"), case("back", "skipped"), case("gone"),
                    case("still", "failure", "ValueError: a"), case("same", "failure", "ValueError: b"))
        new = suite(case("breaks", "failure", "boom"), case("errors", "error", "boom"), case("fixed"), case("skips", "skipped"), case("back"),
                    case("new"), case("still", "failure", "KeyError: a"), case("same", "failure", "ValueError: b"))
        result = self.two(old, new)
        names = {k: [r["name"] for r in v] for k, v in result["outcomes"].items() if v}
        self.assertEqual(names, {"newly_failing": ["breaks", "errors"], "fixed": ["fixed"], "still_failing": ["still", "same"],
                                 "message_changed": ["still"], "newly_skipped": ["skips"], "no_longer_skipped": ["back"]})
        self.assertEqual([r["name"] for r in result["scope"]["missing"]], ["gone"])
        self.assertEqual([r["name"] for r in result["scope"]["added"]], ["new"])
        self.assertEqual(result["status"], "worse")
        self.assertIn("2 tests fail that did not fail before, all with the same error.", result["headline"])

    def test_agrees_with_the_strict_comparison(self):
        """The advisory view and the gate share one meaning of every change."""
        compared = 0
        for base in sorted(SHAPES.glob("*.base.junit")):
            head = base.with_name(base.name.replace(".base.", ".head."))
            try:
                strict = testhealth.compare_reports(*(testhealth.read_report(p, strict_totals=False) for p in (base, head)))["change_counts"]
            except ReportError:
                continue
            counts = triage.compare_runs(triage.read_run(base), triage.read_run(head))["counts"]
            with self.subTest(base.name):
                compared += 1
                self.assertEqual((counts["fixed"], counts["newly_skipped"], counts["missing"], counts["added"], counts["ambiguous"], counts["unknown"]),
                                 tuple(strict[k] for k in ("recovered", "newly_skipped", "baseline_only", "candidate_only", "ambiguous_identity", "unknown_outcome")))
                self.assertGreaterEqual(counts["newly_failing"], strict["regression"])
        self.assertGreater(compared, 25)

    def test_same_number_of_failures_but_other_tests(self):
        result = self.two(suite(case("a", "failure"), case("b")), suite(case("a"), case("b", "failure")))
        self.assertTrue(result["failure_swap"])
        self.assertIn("did not change (1), but they are not the same tests", result["headline"])
        self.assertEqual(result["status"], "worse")

    def test_vanished_group_is_not_a_pass(self):
        result = self.two(*samples.vanished())
        self.assertEqual(result["scope"]["vanished_groups"], [{"name": "tests.test_payments", "tests": 12}])
        self.assertEqual((result["status"], result["missing_that_ran"]), ("caution", 12))
        self.assertEqual((result["ran_before"], result["ran_after"]), (50, 37))

    def test_duplicates_are_never_paired(self):
        result = self.two(suite(case("a"), case("a")), suite(case("a"), case("a", "failure", "x")))
        self.assertEqual((result["counts"]["ambiguous"], result["counts"]["newly_failing"], result["status"]), (1, 0, "worse"))
        self.assertIn("more failures than before", result["headline"])
        self.assertEqual(result["new_failure_groups"][0]["count"], 1)

    def test_renamed_group_is_a_hint_only(self):
        old = suite(*(case(n, attrs='classname="old"') for n in "abc"))
        new = suite(*(case(n, attrs='classname="new"') for n in "abc"))
        result = self.two(old, new)
        self.assertEqual(result["scope"]["possible_renames"], [{"before": "old", "after": "new", "tests": 3, "differs": ["classname"]}])
        self.assertEqual((result["counts"]["missing"], result["matching_reliable"]), (3, False))

    def test_incomplete_reports_are_refused(self):
        whole = suite(case("a"), case("b"))
        for old, new in ((whole[:-14], whole), (whole, whole[:-14])):
            with self.assertRaisesRegex(ReportError, "would look like removed tests"):
                self.two(old, new)

    def test_same_file_twice(self):
        result = self.two(suite(case("a")), suite(case("a")))
        self.assertEqual(result["status"], "caution")
        self.assertIn("same report", result["headline"])

    def test_times_only_on_request_and_only_for_passing_tests(self):
        def timed(*seconds):
            return suite(*(case(f"t{i}", "failure" if i == 9 else "", attrs=f'classname="c" time="{s}"') for i, s in enumerate(seconds)))
        old, new = timed(1, 1, .01, 2), timed(1.49, 1.5, .1, 1)
        self.assertEqual(self.two(old, new)["timing"], {"requested": False, "tests_with_times_in_both": 4, "slower": [], "faster": []})
        result = self.two(old, new, timing=True)["timing"]
        self.assertEqual([r["name"] for r in result["slower"]], ["t1"])  # t2 is below the smallest time worth comparing
        self.assertEqual([r["name"] for r in result["faster"]], ["t3"])

    def test_different_project_folders_are_explained(self):
        old, new = (suite(*(case(n, attrs=f'file="{root}/t.js"') for n in "abc")) for root in ("/base", "/head"))
        result = self.two(old, new)
        self.assertIn("--base-file-root", " ".join(result["next_steps"]))

    def test_file_roots(self):
        old = self.run_of(suite(case("a", attrs='file="/base/t.js"')), file_root="/base")
        new = self.run_of(suite(case("a", "failure", attrs='file="/head/t.js"')), file_root="/head")
        self.assertEqual(triage.compare_runs(old, new)["counts"]["newly_failing"], 1)


class Combined(Base):
    def coverage(self, old, new):
        return coverwhy.compare(coverwhy.parse_profile(old), coverwhy.parse_profile(new))

    def test_the_example_from_the_brief(self):
        result = triage.combine(self.coverage(*samples.coverage()), self.two(*samples.vanished()))
        self.assertIn("Coverage rose from 71% to 78%, but fewer executable lines are covered (710 -> 624).", result["headline"])
        self.assertIn("All 12 tests from tests.test_payments are missing", result["headline"])
        self.assertIn("before you treat this as a testing improvement", result["headline"])
        self.assertEqual(result["status"], "caution")
        self.assertIn("do not show that one caused the other", result["related_observations"][-1])
        self.assertEqual([p["about"] for p in result["priority"]], ["tests", "tests", "coverage"])

    def test_newly_listed_parameter_does_not_prove_added_source_test(self):
        before = suite(case("test_value[1]"), attrs='tests="1"')
        after = suite(case("test_value[1]"), case("test_value[2]"), attrs='tests="2"')
        comparison = self.two(before, after)
        self.assertEqual(comparison["counts"]["added"], 1)
        self.assertIn("1 test is listed only in the newer report.", comparison["headline"])
        self.assertNotIn("was added", comparison["headline"])
        coverage = self.coverage("mode: set\na.go:1.1,2.1 1 0\n", "mode: set\na.go:1.1,2.1 1 1\n")
        related = triage.combine(coverage, comparison)["related_observations"]
        self.assertIn("Tests are listed only in the newer report", related[0])
        self.assertIn("same test selection and all shards", related[-1])

    def test_incomplete_shard_artifact_selection_does_not_prove_fewer_tests_ran(self):
        old = suite(case("t1"), case("t2"), attrs='tests="2"')
        head = suite(case("t1"), attrs='tests="1"')
        comparison = self.two(old, head)
        self.assertEqual(comparison["counts"]["missing"], 1)
        coverage = self.coverage("mode: set\na.go:1.1,2.1 1 1\n", "mode: set\na.go:1.1,2.1 1 0\n")
        related = triage.combine(coverage, comparison)["related_observations"]
        self.assertIn("The newer report lists fewer non-skipped test records", related[0])
        self.assertNotIn("Fewer tests ran", " ".join(related))
        self.assertIn("same test selection and all shards", related[-1])
        self.assertFalse(triage.combine(coverage, self.two(old, old))["related_observations"])

    def test_nothing_is_related_when_only_one_side_changed(self):
        same = self.coverage(samples.coverage()[1], samples.coverage()[1])
        self.assertEqual(triage.combine(same, self.two(*samples.vanished()))["related_observations"], [])

    def test_either_side_alone(self):
        self.assertIn("Test results were not compared", triage.combine(self.coverage(*samples.coverage()), None)["limits"])
        self.assertIn("Coverage was not compared", triage.combine(None, self.two(*samples.vanished()))["limits"])
        with self.assertRaises(ValueError):
            triage.combine(None, None)

    def test_new_failures_outrank_better_coverage(self):
        better = self.coverage("mode: set\na.go:1.1,2.1 5 1\na.go:3.1,4.1 5 0\n", "mode: set\na.go:1.1,2.1 5 1\na.go:3.1,4.1 5 1\n")
        tests = self.two(suite(case("a")), suite(case("a", "failure")))
        self.assertEqual(triage.combine(better, tests)["status"], "worse")
        self.assertEqual(triage.combine(better, None)["status"], "better")


class History(Base):
    def runs(self, *patterns, seconds=None):
        """One run per column: P, F, E, S, U or . for each test (row)."""
        result = []
        for day in range(len(patterns[0])):
            cases = []
            for row, pattern in enumerate(patterns):
                mark = pattern[day]
                time_attr = f' time="{seconds[day]}"' if seconds else ""
                attrs = f'classname="c"{time_attr}' + (' status="unknown"' if mark == "U" else "")
                if mark != ".":
                    cases.append(case(f"t{row}", {"F": "failure", "E": "error", "S": "skipped"}.get(mark, ""), attrs=attrs))
            result.append(self.run_of(suite(*cases, attrs=f'id="{day}"')))
        return triage.history(result)

    def names(self, rows):
        return [r["name"] for r in rows]

    def test_patterns(self):
        result = self.runs("PFPP", "PPFF", "FFPP", "FFFF", "PPP.", "FS..", "PPPP")
        self.assertEqual(self.names(result["mixed"]), ["t0"])
        self.assertEqual([(r["name"], r["since"]) for r in result["started_failing"]], [("t1", 3)])
        self.assertEqual(self.names(result["stopped_failing"]), ["t2"])
        self.assertEqual(self.names(result["always_failing"]), ["t3"])
        self.assertEqual([(r["name"], r["last_seen"]) for r in result["missing_from_last_run"]], [("t4", 3), ("t5", 2)])
        self.assertEqual(result["failed_in_only_observation"], 1)
        self.assertEqual(result["mixed"][0]["observations"], 4)

    def test_never_says_flaky(self):
        self.assertNotIn("flaky", json.dumps(self.runs("PFPF", "PPPP")).lower())

    def test_one_change_is_not_mixed(self):
        self.assertEqual(self.runs("PF")["mixed"], [])

    def test_times_need_samples_and_no_overlap(self):
        slower = self.runs("PPPPPP", seconds=(1, 1.1, .9, 2, 2.1, 1.9))["timing"]
        self.assertEqual((slower["slower"][0]["early_median_seconds"], slower["slower"][0]["late_median_seconds"]), ("1", "2"))
        self.assertEqual(self.runs("PPPPPP", seconds=(1, 1.1, 2.5, 2, 2.1, 1.9))["timing"]["slower"], [])
        few = self.runs("PPPP", seconds=(1, 1, 5, 5))["timing"]
        self.assertEqual((few["slower"], few["tests_with_too_few_samples"]), ([], 1))

    def test_notes(self):
        a = self.run_of(suite(case("a"), case("b"), attrs='timestamp="2026-01-02T00:00:00"'))
        b = self.run_of(suite(case("a"), case("b"), attrs='timestamp="2026-01-01T00:00:00"'))
        self.assertEqual([n["code"] for n in triage.history([a, b])["notes"]], ["order"])
        self.assertEqual([n["code"] for n in triage.history([a, a])["notes"]], ["same_file"])
        other = self.run_of(suite(case("x"), case("y")))
        self.assertEqual([n["code"] for n in triage.history([a, other])["notes"]], ["not_comparable"])
        with self.assertRaisesRegex(ReportError, "at least two"):
            triage.history([a])

    def test_duplicates_are_left_out(self):
        twice = self.run_of(suite(case("a"), case("a", "failure")))
        self.assertEqual(triage.history([twice, self.run_of(suite(case("a")))])["ambiguous_tests"], 1)


if __name__ == "__main__":
    unittest.main()
