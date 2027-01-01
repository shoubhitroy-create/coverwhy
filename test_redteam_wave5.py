"""Wave 5 red-team reproductions. Every test here fails on candidate 6638406.

Each test states the severity, the cause and a suggested minimal fix.
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import coverwhy_codecov_migrate as migrate
import coverwhy_policy


def new_file_diff(path, text):
    lines = text.splitlines()
    return (f"diff --git a/{path} b/{path}\nnew file mode 100644\n--- /dev/null\n+++ b/{path}\n"
            f"@@ -0,0 +1,{len(lines)} @@\n" + "".join(f"+{line}\n" for line in lines))


class Project(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def check(self, config, *args):
        self.write("coverwhy.json", json.dumps(config))
        if "--diff" in args:
            index = args.index("--diff") + 1
            args = (*args[:index], str(self.root / args[index]), *args[index + 1:])
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = coverwhy_policy.main(["--config", str(self.root / "coverwhy.json"), "--json", *args])
        return code, json.loads(out.getvalue()) if out.getvalue() else err.getvalue()


class MigrationLoosensPolicy(Project):
    """HIGH. coverwhy_codecov_migrate.py, Translator.globs.

    A trailing "/" (or a literal last segment) names a folder, but the wildcard
    branch (``if "*" in pattern``) returns the stripped pattern alone, which
    matches only a *file* of that name. The literal branch adds ``/**``.
    Fix: in the wildcard branch, return [pattern + "/**"] when raw ends with "/",
    and [pattern, pattern + "/**"] when the last segment has no "*".
    """

    def migrated(self, yaml):
        result = migrate.migrate(migrate.parse_yaml(yaml), {"u": ("lcov", ["cov.info"])}, {}, True)
        return result

    def test_wildcard_directory_status_path_must_not_pass_untested_patch(self):
        result = self.migrated('coverage:\n  status:\n    project: off\n    patch:\n      default:\n'
                               '        target: 80%\n        paths:\n          - "**/api/"\n')
        self.assertEqual(result["exit_code"], 0, "reported as fully translated")
        text = "def handler():\n    return 1\n"
        self.write("src/api/h.py", text)
        self.write("cov.info", "SF:src/api/h.py\nDA:1,1\nDA:2,0\nend_of_record\n")
        self.write("p.diff", new_file_diff("src/api/h.py", text))
        code, report = self.check(result["config"], "--diff", "p.diff")
        # Codecov: patch of src/api is 50%, target 80%. CoverWhy: not_applicable, exit 0.
        self.assertEqual(code, 1, report["checks"])

    def test_wildcard_directory_ignore_covers_the_folder_contents(self):
        config = self.migrated('ignore:\n  - "**/tests/"\ncoverage:\n  status: false\n')["config"]
        patterns = [coverwhy_policy.glob_regex(p) for p in config["ignore"]]
        # Well covered test files stay in the total and inflate it.
        self.assertTrue(coverwhy_policy._matches("pkg/tests/test_a.py", patterns), config["ignore"])

    def test_single_star_directory_ignore_does_not_hide_direct_files(self):
        config = self.migrated('ignore:\n  - "src/*/"\ncoverage:\n  status: false\n')["config"]
        patterns = [coverwhy_policy.glob_regex(p) for p in config["ignore"]]
        # "every folder under src" became "every file directly in src".
        self.assertFalse(coverwhy_policy._matches("src/uncovered.py", patterns), config["ignore"])

    def test_flag_paths_negation_is_not_silently_dropped(self):
        """LOW. flag_settings: any(v in _EVERYTHING) discards the other entries.
        Fix: require every entry to be in _EVERYTHING."""
        result = self.migrated('flags:\n  u:\n    paths:\n      - "**"\n      - "!vendor/"\ncoverage:\n'
                               '  status:\n    patch: off\n    project:\n      default:\n'
                               '        target: 80%\n        flags: [u]\n')
        self.assertNotEqual(result["exit_code"], 0, result["diagnostics"])


class UnlistedExtensions(Project):
    """HIGH, pre-existing in 76edc89; the new metric patch gates inherit it.

    coverwhy_policy.py _FAMILIES lacks .h/.hpp/.hh/.hxx (and .mts/.cts/.kts), so
    a new file of that kind that no report mentions is not treated as source:
    the patch gate passes even when the reports already measure other headers.
    Fix: add those suffixes to their families.
    """

    def test_new_untested_header_is_not_a_pass(self):
        self.write("include/old.hpp", "inline int a() { return 1; }\n")
        text = "inline int b(int x) { if (x) return 1; return 0; }\n"
        self.write("include/new.hpp", text)
        self.write("cov.info", "SF:include/old.hpp\nFN:1,a\nFNDA:1,a\nFNF:1\nFNH:1\nDA:1,1\nend_of_record\n")
        self.write("p.diff", new_file_diff("include/new.hpp", text))
        gate = {"patch": {"min": "100"}}
        code, report = self.check({"schema_version": 1, "flags": {"u": {"format": "lcov", "reports": ["cov.info"]}},
                                   "patch": {"min": "100"}, "functions": gate}, "--diff", "p.diff")
        self.assertEqual(code, 1, report["checks"])


class CoveragePyFunctionLine(Project):
    """MEDIUM. coverage.py LCOV puts the FN start on the first body line.

    docs/coverage-policy.md says the patch function gate counts functions whose
    declaration line was added, and names only JaCoCo as different. Here a
    renamed, never-called function is not_applicable and the run exits 0.
    Cause: coverwhy_function_evidence.function_totals (start in lines).
    Fix: also count a function when an added line falls in the lines between the
    previous statement and FN start, or make coverage.py-LCOV patch function
    gates inconclusive; at minimum document it.
    """

    def test_renamed_uncalled_function_is_counted(self):
        try:
            import coverage  # noqa: F401
        except ImportError:
            self.skipTest("coverage.py is not installed")
        self.write("app.py", "def renamed():\n    return 1\n\n\nx = 1\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith("COVERAGE_")}
        for args in (["run", "--branch", "app.py"], ["lcov", "-o", "cov.info"]):
            subprocess.run([sys.executable, "-m", "coverage", *args], cwd=self.root, env=env,
                           check=True, capture_output=True)
        if "FN:" not in (self.root / "cov.info").read_text():
            self.skipTest("this coverage.py writes no LCOV function records")
        self.write("p.diff", "diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n@@ -1,2 +1,2 @@\n"
                             "-def original():\n+def renamed():\n     return 1\n")
        code, report = self.check({"schema_version": 1, "flags": {"u": {"format": "lcov", "reports": ["cov.info"]}},
                                   "functions": {"patch": {"min": "100"}}}, "--diff", "p.diff")
        self.assertEqual(code, 1, report["checks"])


class ReplayedFixVariants(Project):
    """Variants that still pass on 727b3b0 (coordinator's replay round)."""

    def changed_line(self, path, lines, number, report, gates):
        self.write(path, "".join(line + "\n" for line in lines))
        self.write("cov.info", report)
        self.write("p.diff", f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n"
                             f"@@ -{number} +{number} @@\n-old\n+{lines[number - 1]}\n")
        config = {"schema_version": 1, "flags": {"u": {"format": "lcov", "reports": ["cov.info"]}}, **gates}
        return self.check(config, "--diff", "p.diff")

    def renamed_java_method(self, lines, reported):
        report = (f"SF:A.java\nFN:{reported},f\nFNDA:0,f\nFNF:1\nFNH:0\nDA:{reported},0\n"
                  "end_of_record\n")
        code, result = self.changed_line("A.java", lines, 2, report, {"functions": {"patch": {"min": "100"}}})
        self.assertEqual(code, 1, result["checks"])

    def test_blank_line_after_brace_keeps_the_signature(self):
        """HIGH. coverwhy_policy_metrics._brace_header stops at any blank line, also
        between "{" and the first statement. Real JaCoCo reports that statement
        (def line 4, reported line 6). Fix: skip blank and comment-only lines
        until the opening "{" has been seen."""
        self.renamed_java_method(["class A {", "    int renamed() {", "", "        return 1;", "    }", "}"], 4)

    def test_comment_ending_in_semicolon_keeps_the_signature(self):
        """MEDIUM. Same function: "{ // returns;" ends with ";". Fix: strip
        comments before testing the line ending."""
        self.renamed_java_method(["class A {", "    int renamed() { // returns;", "        return 1;",
                                  "    }", "}"], 3)

    def test_python_match_guard_continuation_is_counted(self):
        """MEDIUM. _python_spans keys match spans on the "match" line, but
        coverage.py reports the arcs on the "case" line. Fix: for each case,
        key range(pattern.lineno, body[0].lineno) on pattern.lineno."""
        lines = ["def f(v):", "    match v:", "        case x if (x > 0", "                   and x < 5):",
                 "            return 1", "    return 0"]
        # BRDA lines as written by coverage.py 7.18.1 for this source.
        report = ("SF:m.py\n" + "".join(f"DA:{n},1\n" for n in (1, 2, 3, 5, 6))
                  + "BRDA:3,0,jump to line 5,1\nBRDA:3,0,jump to line 6,0\nBRF:2\nBRH:1\nend_of_record\n")
        code, result = self.changed_line("m.py", lines, 4, report, {"branches": {"patch": {"min": "100"}}})
        self.assertEqual(code, 1, result["checks"])

    def test_measured_suffix_outside_the_families_is_not_a_pass(self):
        """HIGH, rest of the header finding: .kts, .tpp, .inl, .ipp, .H still pass
        although the reports measure that suffix. Fix in measure_patch:
        extensions.update(suffixes), so any measured suffix counts as source."""
        for suffix in ("kts", "tpp", "inl"):
            with self.subTest(suffix=suffix):
                self.write(f"old.{suffix}", "x\n")
                self.write(f"new.{suffix}", "y\n")
                self.write("cov.info", f"SF:old.{suffix}\nDA:1,1\nend_of_record\n")
                self.write("p.diff", new_file_diff(f"new.{suffix}", "y\n"))
                code, result = self.check({"schema_version": 1, "patch": {"min": "100"},
                                           "flags": {"u": {"format": "lcov", "reports": ["cov.info"]}}},
                                          "--diff", "p.diff")
                self.assertEqual(code, 1, result["checks"])

    def test_grouped_records_without_fnf_are_not_complete(self):
        """LOW (hand-made input). coverwhy_function_evidence._Section.close exempts
        FNL/FNA from the FNF requirement, so lost pairs read as 100%. lcov writes
        FNF for this style too. Fix: drop "not grouped and"."""
        self.write("a.c", "a\nb\n")
        self.write("cov.info", "SF:a.c\nFNL:0,1\nFNA:0,1,a\nDA:1,1\nDA:2,0\nend_of_record\n")
        code, result = self.check({"schema_version": 1, "functions": {"project": {"min": "100"}},
                                   "flags": {"u": {"format": "lcov", "reports": ["cov.info"]}}})
        self.assertEqual(code, 1, result["checks"])


class Rendering(unittest.TestCase):
    """TRIVIAL, cosmetic. coverwhy_policy.render: "<14" equals len("NOT_APPLICABLE"),
    so the status runs into the scope name. Fix: width 16."""

    def test_status_is_separated_from_scope(self):
        report = {"verdict": "pass", "scopes": {}, "flags": {}, "patch_files": None, "indirect": None,
                  "problems": [], "checks": [{"status": "not_applicable", "scope": "total", "kind": "patch",
                                              "rule": "min", "threshold": "90", "actual": None}]}
        self.assertIn("NOT_APPLICABLE total", coverwhy_policy.render(report))


if __name__ == "__main__":
    unittest.main()
