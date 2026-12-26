"""Action summary, path notes and error texts. Each test failed on v0.7.0."""
import contextlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import coverwhy
import lcov

ROOT = Path(__file__).resolve().parent
LONG = "packages/very-long-workspace-name/src/components/" * 30 + "index.ts"


def record(name, *hits, extra=""):
    lines = "".join(f"DA:{number},{hit}\n" for number, hit in enumerate(hits, 1))
    return f"SF:{name}\n{lines}{extra}end_of_record\n"


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)

    def put(self, name, text):
        (self.tmp / name).write_text(text, encoding="utf-8")
        return name

    def run_script(self, script, *args, **inputs):
        env = {k: v for k, v in os.environ.items() if not k.startswith("COVER_")}
        env.update({f"COVER_{k}": v for k, v in inputs.items()})
        env.update(GITHUB_STEP_SUMMARY=str(self.tmp / "summary.md"), GITHUB_OUTPUT=str(self.tmp / "output"),
                   PYTHONDONTWRITEBYTECODE="1")
        (self.tmp / "summary.md").write_text("", encoding="utf-8")
        return subprocess.run([sys.executable, str(ROOT / script), *args], capture_output=True, text=True,
                              encoding="utf-8", cwd=self.tmp, env=env)

    def action(self, **inputs):
        result = self.run_script("summary.py", **inputs)
        return result, (self.tmp / "summary.md").read_text(encoding="utf-8")


class ActionSummary(Case):
    def test_reasons_after_a_long_path_are_not_cut_off(self):
        base = self.put("b.info", record(LONG, 1, 1))
        head = self.put("h.info", record(LONG, 1, extra="LF:5\n"))
        result, summary = self.action(BASE=base, HEAD=head, MAX_DROP_PP="0")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("head report is incomplete: packages/", summary)
        self.assertIn("index.ts: LF declares 5 lines but only 1 DA records are present", summary)
        self.assertIn("index.ts: LF says 5 but line records give 1; using line records", summary)
        self.assertLess(max(map(len, summary.splitlines())), 1500)

    def test_long_notes_are_complete(self):
        base = self.put("b.info", record("src/a.js", 1, 0))
        head = self.put("h.info", record("/ci/src/a.js", 1, 1))
        _, summary = self.action(BASE=base, HEAD=head)
        self.assertIn("before comparing individual files.", summary)

    def test_long_names_keep_their_ending(self):
        head = self.put("h.info", record(LONG, 1))
        _, summary = self.action(HEAD=head)
        self.assertRegex(summary, "<code>packages/[^<]*\u2026[^<]*index\\.ts</code>")

    def emptied(self):
        return (self.put("b.info", record("a", 1) + record("b", 1, 1)),
                self.put("h.info", record("a", 1) + record("b")))

    def test_strict_scope_alone_warns_about_an_emptied_file(self):
        base, head = self.emptied()
        result, summary = self.action(BASE=base, HEAD=head, STRICT="true")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--strict-scope does not detect this", summary)

    def test_gap_warnings_are_kept_when_a_threshold_fails(self):
        base, head = self.emptied()
        result, summary = self.action(BASE=base, HEAD=head, MIN_COVERAGE="100", MAX_DROP_PP="0",
                                      STRICT="true")
        self.assertIn("--strict-scope does not detect this", summary)
        gone = self.put("g.info", record("a", 0))
        result, summary = self.action(BASE=base, HEAD=gone, MAX_DROP_PP="0")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("only in the base report", summary)
        self.assertNotIn("thresholds passed", summary)

    def test_single_report_warns_about_notes(self):
        head = self.put("h.info", record("a", 1, extra="LH:9\n"))
        result, summary = self.action(HEAD=head, MIN_COVERAGE="50")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("**Warning:** thresholds passed, but used a report", summary)

    def test_failures_reach_the_job_log_without_workflow_commands(self):
        name = "##[error]x"
        base = self.put("b.info", record(name, 1, 1))
        head = self.put("h.info", record(name, 1, extra="LF:2\n"))
        result, _ = self.action(BASE=base, HEAD=head, MAX_DROP_PP="0")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Threshold failed: head report is incomplete", result.stderr)
        self.assertNotIn("##[", result.stdout + result.stderr)

    def test_strict_scope_failure_is_named(self):
        base = self.put("b.info", record("a", 1) + record("b", 1))
        head = self.put("h.info", record("a", 1))
        result, summary = self.action(BASE=base, HEAD=head, STRICT="true")
        self.assertEqual(result.returncode, 1)
        self.assertIn("strict-scope: the file lists differ", summary)
        self.assertIn("strict-scope: the file lists differ", result.stderr)


class StrictAdvice(Case):
    def test_strict_scope_is_not_advised_when_already_on(self):
        base = self.put("b.info", record("a", 1) + record("b", 1))
        head = self.put("h.info", record("a", 1))
        for strict, advised in (("true", False), ("false", True)):
            flags = ["--strict-scope"] if strict == "true" else []
            cli = self.run_script("coverwhy.py", base, head, "--min-coverage", "1", *flags)
            _, summary = self.action(BASE=base, HEAD=head, MIN_COVERAGE="1", STRICT=strict)
            for text in (cli.stderr, summary):
                self.assertIn("only in the base report", text)
                self.assertEqual("Use --strict-scope" in text, advised, text)


class PathNotes(unittest.TestCase):
    def notes(self, base, head, **options):
        profiles = [lcov.parse_lcov("".join(record(n, 1) for n in names)) for names in (base, head)]
        return coverwhy.compare(*profiles, **options).get("notes", [])

    def test_separator_only_differences_are_named_but_not_matched(self):
        notes = self.notes(["src\\a.js", "src\\b.js"], ["src/a.js", "src/b.js"])
        self.assertEqual(len(notes), 1, notes)
        self.assertIn("2 file paths differ only in \\ and /", notes[0])
        self.assertIn("--normalize-separators", notes[0])
        self.assertEqual(self.notes(["src\\a.js"], ["src/a.js"], normalize_separators=True), [])

    def test_other_differences_get_no_separator_note(self):
        self.assertEqual(self.notes(["src/a.js"], ["lib/a.js"]), [])
        self.assertEqual(self.notes(["src\\a.js"], ["src/b.js"]), [])

    def test_absolute_and_relative_paths_are_noted_for_every_format(self):
        for fmt, unit in coverwhy.UNITS.items():
            base, head = (coverwhy.Profile({name: (1, 1)}, fmt, unit, {}) for name in ("src/a", "/ci/src/a"))
            report = coverwhy.compare(base, head)
            self.assertTrue(any("absolute source paths" in n for n in report.get("notes", [])), fmt)
            self.assertEqual({row["scope"] for row in report["files"]}, {"base-only", "head-only"})


class ErrorTexts(Case):
    def cli(self, *args):
        result = self.run_script("coverwhy.py", *args)
        self.assertEqual(result.returncode, 2, result.stderr)
        return result.stderr

    def test_other_json_reports_are_named(self):
        cases = {
            "Istanbul coverage-final.json": {"/a.js": {"path": "/a.js", "statementMap": {}, "s": {}}},
            "SimpleCov .resultset.json": {"RSpec": {"coverage": {}, "timestamp": 1}},
            "Istanbul coverage-summary.json": {"total": {"lines": {"total": 1, "pct": 100}}},
        }
        for words, data in cases.items():
            with self.assertRaisesRegex(ValueError, "missing or invalid 'meta' object.*" + words):
                coverwhy.parse_coverage_py_json(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "coverage.py JSON$"):
            coverwhy.parse_coverage_py_json('{"files": {}}')

    def test_empty_go_profile_says_it_is_empty(self):
        self.put("empty.out", "")
        self.assertIn("missing or invalid profile mode: the file is empty", self.cli("empty.out"))

    def test_one_junit_file_explains_tests_usage(self):
        go = "mode: set\na.go:1.1,2.2 1 1\n"
        args = ("--tests", self.put("j.xml", "<testsuite/>"), self.put("b.out", go), self.put("h.out", go))
        self.assertIn("--tests BASE.xml HEAD.xml", self.cli(*args).split("error:")[1])

    def test_files_that_are_not_reports_are_named(self):
        import sqlite3

        database = self.put(".coverage", "")
        with contextlib.closing(sqlite3.connect(self.tmp / database)) as connection:
            connection.execute("create table t (x)")
            connection.commit()
        jacoco = ('<?xml version="1.0"?><!DOCTYPE report PUBLIC "-//JACOCO//DTD Report 1.1//EN" "report.dtd">'
                  '<report name="x"/>')
        cases = ((database, "run `coverage json`"),
                 (self.put("jacoco.xml", jacoco), "JaCoCo XML report"),
                 (self.put("index.html", "<!DOCTYPE html>\n<html></html>"), "HTML page, not a coverage report"))
        for path, words in cases:
            with self.subTest(words):
                self.assertIn(words, self.cli(path))

    def test_threshold_with_a_percent_sign(self):
        report = self.put("r.out", "mode: set\na.go:1.1,2.2 1 1\n")
        self.assertIn("give a number without %, for example 80", self.cli(report, "--min-coverage", "80%"))


if __name__ == "__main__":
    unittest.main()
