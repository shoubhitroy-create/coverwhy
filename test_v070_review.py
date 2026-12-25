"""Independent release review for v0.7.0.

Each ClosedGateDefects test was a confirmed defect.
"In v0.6.3" says whether the production tag behaves the same way.
Expected JUnit results are worked out by hand from the documented contract.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import coverwhy
import diagnose
import testhealth

ROOT = Path(__file__).resolve().parent
DROP = ("--max-drop-pp", "0")


def py(**files):
    return json.dumps({"meta": {"format": 3}, "files": {
        name + ".py": {"executed_lines": list(range(1, c + 1)), "missing_lines": list(range(c + 1, n + 1))}
        for name, (c, n) in files.items()}})


def lcov(**files):
    return "".join(f"SF:{name}.js\n" + "".join(f"DA:{i + 1},{int(i < c)}\n" for i in range(n)) + "end_of_record\n"
                   for name, (c, n) in files.items())


def cobertura(name="a.js", hits=1, count=10, root="<coverage>"):
    lines = "".join(f'<line number="{i + 1}" hits="{hits}"/>' for i in range(count))
    return (f'{root}<packages><package name="p"><classes><class name="c" filename="{name}"><lines>{lines}'
            "</lines></class></classes></package></packages></coverage>")


GO = "mode: set\nf.go:1.1,2.2 1 1\n"
GOOD, BAD = py(a=(9, 10)), py(a=(0, 10))


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)

    def put(self, name, text):
        path = self.tmp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
        return path

    def dirs(self, base, head):
        for side, files in (("base", base), ("head", head)):
            for name, text in files.items():
                self.put(f"{side}/{name}", text)

    def cli(self, *args):
        return subprocess.run([sys.executable, "-B", str(ROOT / "coverwhy.py"), *map(str, args)],
                              cwd=self.tmp, capture_output=True, text=True, encoding="utf-8",
                              env=dict(os.environ, PYTHONIOENCODING="utf-8"))

    def gate(self, *args):
        return self.cli("base", "head", *args)


class ClosedGateDefects(Case):
    def test_explicit_format_still_ignores_files_v063_never_read(self):
        """Regression. In v0.6.3: no (exit 0); now exit 2."""
        cases = (("coverage-py", "c.json", GOOD, "coverage.xml", cobertura()),
                 ("go", "c.out", GO, "lcov.info", lcov(a=(9, 10))))
        for fmt, native, text, extra, extra_text in cases:
            self.dirs({native: text, extra: extra_text}, {native: text, extra: extra_text})
            result = self.gate("--format", fmt, *DROP)
            self.assertEqual(result.returncode, 0, result.stderr)
            for side in ("base", "head"):
                (self.tmp / side / native).unlink()
                (self.tmp / side / extra).unlink()

    def test_advice_to_pass_format_for_a_skipped_companion_works(self):
        """In v0.6.3: no such advice. It says "pass --format", which always exits 2 here."""
        files = {"c.json": GOOD, "l.info": lcov(a=(9, 10))}
        self.dirs(files, files)
        self.assertIn("run again with --format lcov", self.gate().stderr)
        result = self.gate("--format", "lcov")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_native_report_new_in_head_does_not_hide_matched_lcov(self):
        """Auto mode compares the native reports only, says so, and --format lcov gates the rest."""
        self.dirs({"ok/c.json": GOOD, "w/l.info": lcov(a=(9, 10))},
                  {"ok/c.json": GOOD, "w/l.info": lcov(a=(0, 10)), "w/z.json": GOOD})
        flags = (*DROP, "--min-coverage", "50")
        self.assertIn("2 LCOV/XML file(s) beside Go or coverage.py reports were not compared", self.gate(*flags).stderr)
        self.assertEqual(self.gate(*flags, "--format", "lcov").returncode, 1)
        for path in ("base/ok/c.json", "head/ok/c.json"):  # native reports on one side only
            (self.tmp / path).unlink()
        self.assertEqual(self.gate(*flags).returncode, 2)

    def test_deleted_companion_fails_strict_scope(self):
        """v0.6.3 also exits 0, but never read LCOV."""
        self.dirs({"c.json": GOOD, "l.info": lcov(a=(9, 10))}, {"c.json": GOOD})
        self.assertIn("were not compared", self.gate("--strict-scope").stderr)
        self.assertEqual(self.gate("--strict-scope", "--format", "lcov").returncode, 1)

    def test_lcov_in_a_subfolder_does_not_change_an_existing_go_or_python_gate(self):
        """Regression. In v0.6.3: no (exit 0); now exit 1, because only the same folder is exempt."""
        self.dirs({"c.json": GOOD}, {"c.json": GOOD, "web/l.info": lcov(a=(0, 10))})
        self.assertEqual(self.gate("--strict-scope", "--min-coverage", "50").returncode, 0)

    def test_file_whose_measured_lines_all_vanish_is_not_silent(self):
        """In v0.6.3: yes for coverage.py and Go. b goes 5/10 -> 0/0 and the total rises."""
        pairs = ((py(a=(9, 10), b=(5, 10)), py(a=(9, 10), b=(0, 0))),
                 (lcov(a=(9, 10), b=(5, 10)), lcov(a=(9, 10), b=(0, 0))))
        for base, head in pairs:
            b, h = self.put("b.txt", base), self.put("h.txt", head)
            result = self.cli(b, h, *DROP, "--strict-scope")
            self.assertTrue(result.returncode or result.stderr, result.stdout)

    def test_report_missing_most_declared_lines_does_not_pass_a_gate(self):
        """In v0.6.3: no; its coverage.py totals mismatch exits 2. Here only a stdout Note."""
        base = self.put("b.info", lcov(a=(9, 10)))
        head = self.put("h.info", "SF:a.js\nDA:1,1\nLF:10\nLH:1\nend_of_record\n")
        self.assertEqual(self.cli(base, head, *DROP, "--min-coverage", "50").returncode, 1)
        # Real .NET reports inflate lines-valid, so Cobertura warns instead of failing.
        base = self.put("b.xml", cobertura())
        head = self.put("h.xml", cobertura(count=1, root='<coverage lines-valid="10" lines-covered="1">'))
        self.assertIn("disagrees with its line records", self.cli(base, head, *DROP, "--min-coverage", "50").stderr)

    def test_diff_mode_warns_when_a_file_is_missing_in_head(self):
        """In v0.6.3: yes. Pair mode warns now, --diff neither warns nor lists b.py."""
        base = self.put("b.json", py(a=(9, 10), b=(5, 10)))
        head = self.put("h.json", GOOD)
        patch = self.put("p.diff", "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-x\n+y\n")
        result = self.cli(base, head, "--diff", patch, *DROP)
        self.assertIn("only in the base report", result.stderr)

    def test_symlinked_report_folder_is_not_silently_ignored(self):
        """In v0.6.3: yes. Unreadable folders behave the same (os.walk drops the error)."""
        self.dirs({"ok/c.json": GOOD}, {"ok/c.json": GOOD})
        for side, text in (("base", GOOD), ("head", BAD)):
            self.put(f"real-{side}/c.json", text)
            try:
                (self.tmp / side / "svc").symlink_to(self.tmp / f"real-{side}", target_is_directory=True)
            except OSError:
                self.fail("symlinks unavailable here")  # keeps the expected failure
        result = self.gate(*DROP, "--strict-scope")
        self.assertTrue(result.returncode or result.stderr)

    def test_uncertain_xml_is_kept_for_the_strict_parser(self):
        """In v0.6.3: no (XML not read). A skip warning only, although the docstring promises an error."""
        prolog = "<!--" + "x" * 70000 + "-->&"
        self.dirs({"w/c.xml": prolog + cobertura()},
                  {"w/c.xml": prolog + cobertura(hits=0)})
        self.assertNotEqual(self.gate(*DROP).returncode, 0)

    def test_latin1_cobertura_is_read_in_auto_mode(self):
        """In v0.6.3: no (XML not read). Works with --format cobertura; auto exits 2."""
        path = self.put("c.xml", ('<?xml version="1.0" encoding="iso-8859-1"?>' + cobertura("\xe9.js")).encode("latin-1"))
        self.assertEqual(coverwhy.read_profile(path, fmt="cobertura").files, {"\xe9.js": (10, 10)})
        self.assertEqual(coverwhy.read_profile(path).files, {"\xe9.js": (10, 10)})

    def test_threshold_message_escapes_the_report_name(self):
        """In v0.6.3: yes. A newline in a file name can start a workflow command."""
        name = "a\n::error::x.json"
        try:
            self.dirs({name: GOOD}, {name: BAD})
        except OSError:
            self.fail("file name not allowed here")  # keeps the expected failure
        self.assertNotIn("\n::error::", self.gate(*DROP).stderr)


class ConfirmedGateBehaviour(Case):
    def test_unusable_head_fails_and_absent_head_warns(self):
        self.dirs({"ok/c.json": GOOD, "s.json": GOOD}, {"ok/c.json": GOOD, "s.json": "{}"})
        for text in ("{}", "null", "[]", '{"files":{}}', '{"totals":{}}', "[" + GOOD + "]"):
            self.put("head/s.json", text)
            self.assertEqual(self.gate(*DROP).returncode, 1, text)
        for text in ("", "{", '{"meta":{},"meta":{}}', GOOD[:-3]):
            self.put("head/s.json", text)
            self.assertEqual(self.gate(*DROP).returncode, 2, text)
        (self.tmp / "head/s.json").unlink()
        result = self.gate(*DROP)
        self.assertEqual(result.returncode, 0)
        self.assertIn("missing in head: 's.json'", result.stderr)
        self.assertEqual(self.gate("--strict-scope").returncode, 1)

    def test_long_prolog_and_utf16_cobertura_are_gated(self):
        for encoding in ("utf-8", "utf-16", "utf-16-le"):
            prolog = "<!--" + "x" * 5000 + "-->"
            self.dirs({"w/c.xml": (prolog + cobertura()).encode(encoding)},
                      {"w/c.xml": (prolog + cobertura(hits=0)).encode(encoding)})
            self.assertEqual(self.gate(*DROP).returncode, 1, encoding)


def test_case(name, outcome="", attributes="", classname="c"):
    return f'<testcase classname="{classname}" name="{name}" {attributes}>{outcome}</testcase>'


test_case.__test__ = False
FAIL, ERROR, SKIP = "<failure/>", "<error/>", "<skipped/>"
SAME, UP = ((9, 10), (9, 10)), ((8, 10), (9, 10))


class JUnitDiagnosis(Case):
    def diagnose(self, base, head, coverage=SAME):
        reports = [testhealth.read_report(self.put(f"{side}.xml", f'<testsuite name="s">{body}</testsuite>'))
                   for side, body in (("b", base), ("h", head))]
        pair = coverwhy.compare({"a": coverage[0]}, {"a": coverage[1]})
        return diagnose.diagnose(pair, testhealth.compare_reports(*reports))

    def test_hand_derived_results(self):
        t = test_case
        quiet = "Coverage did not change (90%)."
        moved = "Coverage did not change, but test results did."
        up = "Coverage increased. More statements are covered (8 -> 9)."
        # name, base, head, coverage, severity, exact headline, a required fact
        table = (
            ("no change", t("a"), t("a"), SAME, "neutral", quiet, "Test outcomes: no changes seen across 1 records."),
            ("new failure", t("a") + t("b"), t("a") + t("b", FAIL), UP, "caution",
             up + " 1 test that passed before now fails.", "Passed before, now failing: 1 (c::b)."),
            ("error", t("a"), t("a", ERROR), SAME, "caution",
             moved + " 1 test that passed before now fails.", "Passed before, now failing: 1 (c::a)."),
            ("skipped", t("a") + t("b"), t("a") + t("b", SKIP), SAME, "caution",
             moved + " 1 test is newly skipped.", "Newly skipped: 1 (c::b)."),
            ("absent", t("a") + t("b"), t("a"), SAME, "caution",
             moved + " 1 test from the older report is not in the newer one.", "Test records: 2 -> 1 (-1)."),
            ("renamed", t("a"), t("z"), SAME, "caution",
             moved + " 1 test from the older report is not in the newer one.", "Only in the newer test report: 1 (c::z)."),
            ("added and failing", t("a"), t("a") + t("b", FAIL), SAME, "caution",
             moved + " 1 test fails in the newer run.", "Only in the newer test report: 1 (c::b)."),
            ("already failing", t("a", FAIL), t("a", FAIL), SAME, "caution",
             quiet + " 1 test fails in the newer run.", "Failing in both: 1 (c::a)."),
            ("recovered", t("a", FAIL), t("a"), UP, "better", up, "Failing before, now passing: 1 (c::a)."),
            ("flaky then passed", t("a"), t("a", "<flakyFailure/>"), SAME, "caution", moved,
             "Newer test run: 0 passed, 0 failing, 0 skipped, 1 unknown."),
            ("parameterised", t("t[1]") + t("t[2]"), t("t[1]") + t("t[2]", FAIL), SAME, "caution",
             moved + " 1 test that passed before now fails.", "Passed before, now failing: 1 (c::t[2])."),
            ("duplicate, one fails", t("a") * 2, t("a") + t("a", FAIL), SAME, "caution",
             moved + " 1 test fails in the newer run.",
             "Could not be matched reliably (duplicate or incomplete identity): 1 (c::a)."),
            ("empty newer", t("a"), "", SAME, "caution",
             moved + " The newer test report contains no tests.", "Test records: 1 -> 0 (-1)."),
            ("empty older", "", t("a"), SAME, "caution", moved, "Test records: 0 -> 1 (+1)."),
            ("both empty", "", "", UP, "caution", up + " The newer test report contains no tests.",
             "Test records: 0 -> 0 (no change)."),
            ("explicit unknown", t("a"), t("a", attributes='status="unknown"'), SAME, "caution", moved,
             "Newer test run: 0 passed, 0 failing, 0 skipped, 1 unknown."),
        )
        for name, base, head, coverage, severity, headline, fact in table:
            with self.subTest(name):
                result = self.diagnose(base, head, coverage)
                self.assertEqual((result["severity"], result["headline"]), (severity, headline))
                self.assertIn(fact, result["facts"])
                self.assertTrue(diagnose.render_text(result).startswith(f"Diagnosis [{severity}]: {headline}"))
                text = " ".join([result["headline"], *result["facts"], *result["checks"]]).lower()
                for claim in ("deleted", "caused", "safe to merge", "flaky"):
                    self.assertNotIn(claim, text)

    def test_unsupported_status_is_an_error(self):
        for body in (test_case("a", attributes='status="aborted"'), test_case("a", FAIL + ERROR),
                     test_case("a", attributes='status="passed"', outcome=FAIL)):
            with self.assertRaises(ValueError):
                self.diagnose(test_case("a"), body)

    def test_test_results_never_change_the_exit_code(self):
        good, bad = self.put("b.info", lcov(a=(9, 10))), self.put("h.info", lcov(a=(0, 10)))
        for index, body in enumerate((test_case("a"), test_case("a", FAIL), "")):
            tests = self.put(f"t{index}.xml", f'<testsuite name="s">{body}</testsuite>')
            flags = ("--tests", self.put("t.xml", f'<testsuite name="s">{test_case("a")}</testsuite>'), tests)
            self.assertEqual(self.cli(good, good, *DROP, "--strict-scope", *flags).returncode, 0)
            self.assertEqual(self.cli(good, bad, *DROP, *flags).returncode, 1)

    def test_final_failure_with_reruns_is_not_reported_as_zero_failing(self):
        """Surefire writes <failure> plus <rerunFailure> when every attempt failed. New in 0.7.0."""
        result = self.diagnose(test_case("a"), test_case("a", FAIL + "<rerunFailure/>"))
        self.assertNotIn(" 0 failing,", " ".join(result["facts"]))

    def test_unmatched_replaced_tests_are_not_better(self):
        """Duplicate test a vanished and z appeared, yet severity is "better" with no check. New in 0.7.0."""
        result = self.diagnose(test_case("a") * 2 + test_case("k"), test_case("z") * 2 + test_case("k"), UP)
        self.assertEqual(result["severity"], "caution")


if __name__ == "__main__":
    unittest.main()
