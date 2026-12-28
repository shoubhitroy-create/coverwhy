"""v0.8.0: commands, exit codes, output safety, and the test section of the GitHub Action."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import coverwhy_samples as samples
import coverwhy_tests_cli as cli
import coverwhy_triage as triage

ROOT = Path(__file__).resolve().parent
PASS = '<testsuite name="s"><testcase classname="c" name="a"/><testcase classname="c" name="b"/></testsuite>'
FAIL = '<testsuite name="s"><testcase classname="c" name="a"><failure message="boom"/></testcase><testcase classname="c" name="b"/></testsuite>'


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        for name, text in (("old.xml", PASS), ("new.xml", FAIL), ("bad.xml", "<testsuite"), ("cut.xml", FAIL[:-40])):
            (self.folder / name).write_text(text, encoding="utf-8")

    def cli(self, *args, cwd=None, **options):
        return subprocess.run([sys.executable, str(ROOT / "testhealth.py"), *args], cwd=cwd or self.folder, capture_output=True,
                              text=True, encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8"}, **options)


class Commands(Base):
    def test_failing_tests_are_a_result_not_an_error(self):
        for args in (("diagnose", "new.xml"), ("compare", "old.xml", "new.xml"), ("history", "old.xml", "new.xml"),
                     ("changes", "--tests", "old.xml", "new.xml"), ("demo",), ("demo", "changes")):
            with self.subTest(args):
                done = self.cli(*args)
                self.assertEqual((done.returncode, done.stderr), (0, ""))
                self.assertIn("Limits: ", done.stdout)

    def test_unusable_input_exits_2_with_one_clear_line(self):
        for args, words in ((("diagnose", "none.xml"), "does not exist"), (("diagnose", "bad.xml"), "not readable XML"),
                            (("compare", "old.xml", "cut.xml"), "missing tests would look like removed tests"),
                            (("history", "old.xml"), "coverwhy-tests diagnose REPORT.xml"), (("changes",), "--tests OLD NEW"),
                            (("changes", "--coverage", "old.xml", "new.xml"), "JUnit test results"), (("diagnose", "."), "")):
            with self.subTest(args):
                done = self.cli(*args)
                if args[-1] == ".":  # a folder with readable and damaged reports is still a result
                    self.assertEqual(done.returncode, 0)
                    self.assertIn("The report is incomplete.", done.stdout)
                    continue
                self.assertEqual((done.returncode, done.stdout), (2, ""))
                self.assertIn(words, done.stderr)
                self.assertNotIn("Traceback", done.stderr)

    def test_json_is_complete_and_versioned(self):
        for args, schema in ((("diagnose", "new.xml"), "diagnose"), (("compare", "old.xml", "new.xml"), "compare"),
                             (("history", "old.xml", "new.xml"), "history"), (("changes", "--tests", "old.xml", "new.xml"), "changes")):
            with self.subTest(schema):
                done = self.cli(*args, "--json")
                data = json.loads(done.stdout)
                self.assertEqual((data["schema"], data["schema_version"]), (f"coverwhy.tests.{schema}", 1))
                self.assertTrue(done.stdout.isascii())

    def test_aggregate_outcome_uncertainty_is_advisory(self):
        (self.folder / "damaged.xml").write_text(PASS.replace('name="s"', 'name="s" tests="2" skipped="1"'), encoding="utf-8")
        (self.folder / "old.out").write_text("mode: set\nx.go:1.1,1.2 1 0\n", encoding="utf-8")
        (self.folder / "new.out").write_text("mode: set\nx.go:1.1,1.2 1 1\n", encoding="utf-8")
        for args in (("compare", "old.xml", "damaged.xml"),
                     ("changes", "--tests", "old.xml", "damaged.xml", "--coverage", "old.out", "new.out")):
            done = self.cli(*args, "--json")
            self.assertEqual((done.returncode, done.stderr), (0, ""))
            result = json.loads(done.stdout)
            self.assertEqual(result["status"], "caution")
            self.assertIn("prevents a complete assessment", result["headline"])
            self.assertNotIn("No test changed", result["headline"])
        done = self.cli("history", "old.xml", "damaged.xml", "--json")
        self.assertEqual(done.returncode, 0)
        self.assertIn("outcome_totals", [n["code"] for n in json.loads(done.stdout)["notes"]])
        self.assertEqual(self.cli("old.xml", "damaged.xml", "--comparable", "--fail-on-skip").returncode, 2)

    def test_repeated_runs_print_the_same(self):
        (self.folder / "big.xml").write_text(samples.failures(), encoding="utf-8")
        outputs = {self.cli("diagnose", "big.xml", "--json").stdout for _ in range(3)}
        self.assertEqual(len(outputs), 1)

    def test_all_lists_every_test(self):
        (self.folder / "big.xml").write_text(samples.failures(), encoding="utf-8")
        self.assertIn("and 7 more (--all lists every one)", self.cli("diagnose", "big.xml").stdout)
        everything = self.cli("diagnose", "big.xml", "--all").stdout
        self.assertIn("tests.test_cart::test_cart_3", everything)
        self.assertNotIn("more (--all", everything)

    def test_older_meaning_is_kept(self):
        # Two positional reports, with the gate, exactly as in v0.7.1.
        self.assertEqual(self.cli("old.xml", "new.xml", "--comparable", "--fail-on-regression").returncode, 1)
        self.assertEqual(self.cli("old.xml", "new.xml").returncode, 0)
        done = self.cli("old.xml")
        self.assertEqual(done.returncode, 2)
        self.assertIn("coverwhy-tests diagnose REPORT.xml", done.stderr)
        # A file that has the name of a command is still a file.
        (self.folder / "diagnose").write_text(PASS, encoding="utf-8")
        self.assertEqual(self.cli("diagnose", "new.xml", "--comparable", "--fail-on-regression").returncode, 1)

    def test_commands_have_no_gate_options(self):
        for name in cli.COMMANDS:
            self.assertEqual(self.cli(name, "--fail-on-regression").returncode, 2)

    @unittest.skipIf(os.name == "nt", "Windows reports a closed pipe as an invalid argument, which exits 2")
    def test_closed_pipe(self):
        (self.folder / "big.xml").write_text(samples.failures(), encoding="utf-8")
        process = subprocess.Popen([sys.executable, str(ROOT / "testhealth.py"), "diagnose", "big.xml", "--json"], cwd=self.folder,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        process.stdout.close()
        error = process.stderr.read()
        process.stderr.close()
        self.assertEqual((process.wait(), error), (0, b""))

    def test_old_console_encoding(self):
        (self.folder / "u.xml").write_text(PASS.replace('name="a"', 'name="\u65e5\u672c"').replace("/><", "><failure message='\u2603'/></testcase><", 1), encoding="utf-8")
        done = subprocess.run([sys.executable, str(ROOT / "testhealth.py"), "diagnose", "u.xml"], cwd=self.folder, capture_output=True,
                              env={**os.environ, "PYTHONIOENCODING": "cp1252"})
        self.assertEqual((done.returncode, done.stderr), (0, b""))
        self.assertIn(b"\\u65e5", done.stdout)


class OutputSafety(Base):
    ATTACK = "::error::x ##[error]y \x1b[31m <script>alert(1)</script> [l](http://evil.example) `code` @someone $GITHUB | cell"

    def result(self):
        from xml.sax.saxutils import quoteattr
        attack = quoteattr(self.ATTACK.replace("\x1b", ""))
        path = self.folder / "attack.xml"
        path.write_text(f'<testsuite name={attack}><testcase classname="" name={attack}><failure type={attack} message={attack}/></testcase>'
                        f'<testcase classname={attack} name="::set-output name=a::b"><skipped message={attack}/></testcase></testsuite>', encoding="utf-8")
        return triage.diagnose_run(triage.read_run(path))

    def test_text_cannot_issue_runner_commands(self):
        text = cli.render(self.result(), show_all=True)
        self.assertNotIn("##[", text)
        self.assertNotIn("\x1b", text)
        for line in text.splitlines():
            self.assertFalse(line.lstrip().startswith("::"), line)
        self.assertNotIn("##[", self.cli("diagnose", "attack.xml", "--json").stdout)

    def test_markdown_is_escaped(self):
        text = cli.render(self.result(), markdown=True)
        for raw in ("<script", "](", "://", "`code`", "@someone", " | cell"):
            self.assertNotIn(raw, text)

    def test_markdown_stays_small(self):
        rows = "".join(f'<testcase classname="c{i}" name="{"n" * 900}{i}"><failure message="{"m" * 900} {i}x"/></testcase>' for i in range(3000))
        path = self.folder / "big.xml"
        path.write_text(f'<testsuite name="s">{rows}</testsuite>', encoding="utf-8")
        self.assertLess(len(cli.render(triage.diagnose_run(triage.read_run(path)), markdown=True)), 100_000)

    def test_error_messages_are_escaped(self):
        done = self.cli("diagnose", "a\n::error::b ##[x].xml")
        self.assertEqual(done.returncode, 2)
        self.assertEqual(len(done.stderr.strip().splitlines()), 1)
        self.assertNotIn("##[", done.stderr)


class Action(Base):
    def action(self, **values):
        summary, output = self.folder / "summary.md", self.folder / "output.txt"
        for path in (summary, output):
            path.write_text("", encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if not k.startswith("COVER_")}
        env.update({"GITHUB_STEP_SUMMARY": str(summary), "GITHUB_OUTPUT": str(output), **{f"COVER_{k}": str(v) for k, v in values.items()}})
        done = subprocess.run([sys.executable, "-I", str(ROOT / "summary.py")], cwd=self.folder, env=env, capture_output=True, text=True, encoding="utf-8")
        return done, summary.read_text(encoding="utf-8"), output.read_text(encoding="utf-8")

    COVERAGE = {"BASE": ROOT / "examples/base.out", "HEAD": ROOT / "examples/head.out"}

    def test_tests_are_added_below_unchanged_coverage(self):
        _, alone, outputs = self.action(**self.COVERAGE)
        done, both, more = self.action(**self.COVERAGE, TESTS_BASE="old.xml", TESTS_HEAD="new.xml")
        self.assertEqual(done.returncode, 0)
        self.assertTrue(both.startswith(alone))
        self.assertIn("## Test results", both)
        self.assertIn("1 test fails that did not fail before", both)
        self.assertEqual(more, outputs + "tests_failing=1\ntests_missing=0\n")

    def test_coverage_gate_still_decides(self):
        for minimum, code in (("99", 1), ("10", 0)):
            done, text, _ = self.action(**self.COVERAGE, MIN_COVERAGE=minimum, TESTS_HEAD="new.xml")
            self.assertEqual(done.returncode, code)
            self.assertIn("1 of 2 tests failed", text)

    def test_inconsistent_test_outcomes_visible_without_changing_gate(self):
        (self.folder / "damaged.xml").write_text(PASS.replace('name="s"', 'name="s" tests="2" skipped="1"'), encoding="utf-8")
        for minimum, code in (("99", 1), ("10", 0)):
            done, text, output = self.action(**self.COVERAGE, MIN_COVERAGE=minimum, TESTS_BASE="old.xml", TESTS_HEAD="damaged.xml")
            self.assertEqual(done.returncode, code)
            self.assertIn("prevents a complete assessment", text)
            self.assertIn("skipped: 1 declared, 0 recorded", text)
            self.assertNotIn("No test changed", text)
            self.assertIn("does not pass or fail the job", text)
            self.assertIn("tests_failing=0", output)

    def test_tests_alone(self):
        done, text, output = self.action(TESTS_HEAD="new.xml")
        self.assertEqual((done.returncode, output), (0, "tests_failing=1\ntests_missing=\n"))
        self.assertIn("does not pass or fail the job", text)

    def test_a_gate_without_its_report_never_passes(self):
        for extra in ({"MIN_COVERAGE": "80"}, {"MAX_DROP_PP": "1"}, {"STRICT": "true"}, {"BASE": "x.out"}):
            with self.subTest(extra):
                done, _, _ = self.action(TESTS_HEAD="new.xml", **extra)
                self.assertEqual(done.returncode, 2)
                self.assertIn("head input is required", done.stderr)
        self.assertEqual(self.action()[0].returncode, 2)

    def test_unreadable_test_reports(self):
        done, text, output = self.action(TESTS_HEAD="bad.xml")
        self.assertEqual((done.returncode, output), (2, ""))
        self.assertIn("test results were not read", text)
        done, text, _ = self.action(**self.COVERAGE, TESTS_HEAD="bad.xml")
        self.assertEqual(done.returncode, 0)  # advisory: the coverage result stands, with a visible warning
        self.assertIn("**Warning:** test results were not read", text)
        for given in ({"TESTS_HEAD": "none.xml"}, {"TESTS_HEAD": "x" * 5000}, {"TESTS_BASE": "none.xml", "TESTS_HEAD": "new.xml"}, {"TESTS_BASE": "old.xml"}):
            for minimum, code in (("10", 0), ("99", 1)):
                with self.subTest(given, minimum=minimum):
                    done, text, _ = self.action(**self.COVERAGE, MIN_COVERAGE=minimum, **given)
                    self.assertEqual(done.returncode, code)
                    self.assertIn("**Warning:** test results were not read", text)
            self.assertEqual(self.action(**given)[0].returncode, 2)


if __name__ == "__main__":
    unittest.main()
