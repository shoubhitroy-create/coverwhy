"""Branch and function gates: pass, fail and inconclusive for each, plus opt-in safety.

Reports here are hand-written so that every expected count can be read off them.
Native producer output is covered by test_branch_evidence and test_function_evidence.
"""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import coverwhy_policy as policy

HAS_COVERAGE = importlib.util.find_spec("coverage") is not None

SOURCE = "function a(x) {\n  if (x) { return 1 }\n  return 0\n}\nfunction b() {\n  return 2\n}\n"


def lcov(path="m.js", lines=((2, 1), (3, 1), (6, 0)), branches=((2, 0, 0, "1"), (2, 0, 1, "0")),
         functions=((1, "a", 1), (5, "b", 0))):
    out = [f"SF:{path}"]
    for start, name, hits in functions or ():
        out += [f"FN:{start},{name}", f"FNDA:{hits},{name}"]
    if functions is not None:
        out += [f"FNF:{len(functions)}", f"FNH:{sum(bool(h) for *_, h in functions)}"]
    for line, block, branch, taken in branches or ():
        out.append(f"BRDA:{line},{block},{branch},{taken}")
    if branches is not None:
        out += [f"BRF:{len(branches)}", f"BRH:{sum(t not in ('0', '-') for *_, t in branches)}"]
    out += [f"DA:{n},{hit}" for n, hit in lines]
    return "\n".join(out + ["end_of_record"]) + "\n"


class Gates(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.write("m.js", SOURCE)
        self.write("r.info", lcov())
        self.flags = {"unit": {"format": "lcov", "reports": ["r.info"]}}

    def write(self, name, text):
        (self.root / name).write_text(text, encoding="utf-8")

    def check(self, extra, *args, flags=None):
        self.write("coverwhy.json", json.dumps({"schema_version": 1, "flags": flags or self.flags, **extra}))
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = policy.main(["--config", str(self.root / "coverwhy.json"), "--json", *args])
        return code, json.loads(out.getvalue()) if out.getvalue() else err.getvalue()

    def status(self, report):
        return {(c["scope"], c["kind"]): (c["status"], c["actual"]) for c in report["checks"]}

    def add_line_diff(self):
        """Append a function with one branch: lines 8-11 are new."""
        added = "function c(y) {\n  if (y) { return 3 }\n  return 4\n}\n"
        self.write("m.js", SOURCE + added)
        self.write("c.patch", "diff --git a/m.js b/m.js\n--- a/m.js\n+++ b/m.js\n@@ -7,0 +8,4 @@\n"
                   + "".join(f"+{line}\n" for line in added.splitlines()))
        return str(self.root / "c.patch")

    def test_project_gates_pass_and_fail_at_the_exact_boundary(self):
        for kind, value in (("branches", "1/2"), ("functions", "1/2")):
            for minimum, code, expected in (("50", 0, "pass"), ("50.001", 1, "fail"), ("49.999", 0, "pass")):
                with self.subTest(kind=kind, minimum=minimum, value=value):
                    got, report = self.check({kind: {"project": {"min": minimum}}})
                    prefix = "branch" if kind == "branches" else "function"
                    self.assertEqual((got, self.status(report)[("total", f"{prefix}_project")]),
                                     (code, (expected, "50.00")))

    def test_opted_in_lcov_metrics_share_one_line_validation_per_report(self):
        from unittest.mock import patch
        import lcov as line_parser

        first = lcov().replace("SF:m.js\n", "SF:m.js\nVER:fixed\n").replace("DA:2,1\n", "DA:2,1,one\n")
        second = lcov(lines=((2, 1), (3, 0), (6, 1)),
                      branches=((2, 0, 0, "0"), (2, 0, 1, "1")),
                      functions=((1, "a", 0), (5, "b", 1)))
        self.write("r.info", first)
        self.write("s.info", second.replace("SF:m.js\n", "SF:m.js\nVER:fixed\n").replace("DA:2,1\n", "DA:2,1,one\n"))
        flags = {"unit": {"format": "lcov", "reports": ["r.info", "s.info"]}}
        for gate in ({"project": {"min": "100"}},
                     {"project": {"min": "100"}, "branches": {"project": {"min": "100"}},
                      "functions": {"project": {"min": "100"}}}):
            with self.subTest(gate=gate):
                with patch.object(line_parser, "_parse_lcov", wraps=line_parser._parse_lcov) as validate:
                    code, report = self.check(gate, flags=flags)
                self.assertEqual(code, 0, report)
                self.assertEqual(set(self.status(report).values()), {("pass", "100.00")})
                self.assertEqual(validate.call_count, 2)

    def test_shared_lcov_context_keeps_checksum_and_section_conflicts(self):
        first = lcov().replace("SF:m.js\n", "SF:m.js\nVER:fixed\n").replace("DA:2,1\n", "DA:2,1,one\n")
        self.write("r.info", first)
        self.write("s.info", first.replace("DA:2,1,one", "DA:2,1,two"))
        flags = {"unit": {"format": "lcov", "reports": ["r.info", "s.info"]}}
        code, report = self.check({"branches": {"project": {"min": "0"}},
                                   "functions": {"project": {"min": "0"}}}, flags=flags)
        self.assertEqual(code, 1, report)
        self.assertIn("conflicting LCOV line checksums", json.dumps(report))
        self.assertEqual(self.status(report)[("total", "branch_project")], ("inconclusive", None))
        self.assertEqual(self.status(report)[("total", "function_project")], ("inconclusive", None))

        # A later same-source section's DA hit cannot hide an earlier
        # branch outcome reported taken on a DA-unexecuted line.
        path = (self.root / "m.js").as_posix()
        sections = first.replace("SF:m.js", f"SF:{path}")
        self.write("r.info", sections.replace("DA:2,1,one", "DA:2,0,one") + sections)
        code, report = self.check({"branches": {"project": {"min": "0"}}})
        self.assertEqual(code, 1, report)
        self.assertEqual(self.status(report)[("total", "branch_project")], ("inconclusive", None))
        self.assertIn("not executed in this section", json.dumps(report))

    def test_percent_is_rounded_down(self):
        self.write("r.info", lcov(branches=((2, 0, 0, "1"), (2, 0, 1, "1"), (2, 0, 2, "0"))))
        _, report = self.check({"branches": {"project": {"min": "66.67"}}})
        self.assertEqual(self.status(report)[("total", "branch_project")], ("fail", "66.66"))

    def test_unavailable_evidence_is_inconclusive_never_a_score(self):
        for kind, report_text in (("branches", lcov(branches=None)), ("functions", lcov(functions=None))):
            with self.subTest(kind):
                self.write("r.info", report_text)
                code, report = self.check({kind: {"project": {"min": "0"}}})
                (status, actual), = self.status(report).values()
                self.assertEqual((code, status, actual, report["verdict"]), (1, "inconclusive", None, "inconclusive"))

    def test_zero_branch_source_cannot_borrow_collection_from_another_file(self):
        # This LCOV report may combine branch and line-only inputs.
        self.write("n.js", SOURCE)
        self.write("r.info", lcov(branches=(), functions=()) + lcov(path="n.js", functions=()))
        code, report = self.check({"components": {"m": {"paths": ["m.js"], "branches": {"project": {"min": "100"}},
                                                        "functions": {"project": {"min": "100"}}}}})
        self.assertEqual(code, 1, report)
        self.assertEqual(self.status(report)[("component:m", "branch_project")], ("inconclusive", None))
        self.assertEqual(self.status(report)[("component:m", "function_project")], ("not_applicable", None))

    def test_jacoco_impossible_branch_instruction_report_is_fail_closed(self):
        from test_branch_evidence import jacoco

        (self.root / "p").mkdir()
        self.write("p/A.java", "class A {}\n")
        self.write("r.xml", jacoco('mi="3" ci="0" mb="1" cb="1"').decode())
        flags = {"unit": {"format": "jacoco", "reports": ["r.xml"]}}
        code, report = self.check({"branches": {"project": {"min": "0"}}}, flags=flags)
        self.assertEqual(code, 1, report)
        self.assertEqual(self.status(report)[("total", "branch_project")], ("inconclusive", None))
        self.assertIn("covered branch without a covered instruction", json.dumps(report))

    def test_jacoco_explicit_measured_zero_is_not_applicable(self):
        from test_branch_evidence import jacoco

        (self.root / "p").mkdir()
        self.write("p/A.java", "class A {}\n")
        self.write("r.xml", jacoco('mi="0" ci="3" mb="0" cb="0"', branch=(0, 0)).decode())
        flags = {"unit": {"format": "jacoco", "reports": ["r.xml"]}}
        code, report = self.check({"branches": {"project": {"min": "100"}}}, flags=flags)
        self.assertEqual(code, 0, report)
        self.assertEqual(self.status(report)[("total", "branch_project")], ("not_applicable", None))

    def test_no_branch_record_anywhere_cannot_prove_zero(self):
        # llvm-cov writes BRF:0 when branch collection is off.
        self.write("r.info", lcov(branches=()))
        code, report = self.check({"branches": {"project": {"min": "0"}}})
        self.assertEqual((code, self.status(report)[("total", "branch_project")][0]), (1, "inconclusive"))

    def test_line_gates_do_not_stand_in_for_branch_gates(self):
        self.write("r.info", lcov(lines=((2, 1), (3, 1), (6, 1)), branches=None))
        code, report = self.check({"project": {"min": "100"}, "branches": {"project": {"min": "0"}}})
        self.assertEqual(code, 1)
        self.assertEqual(self.status(report)[("total", "project")][0], "pass")
        self.assertEqual(self.status(report)[("total", "branch_project")][0], "inconclusive")

    def test_missing_branch_evidence_does_not_change_an_unopted_run(self):
        self.write("r.info", lcov(branches=None, functions=None))
        code, report = self.check({"project": {"min": "50"}})
        self.assertEqual(code, 0, report)
        self.assertNotIn("metrics", report["scopes"]["total"])
        self.assertEqual(report["problems"], [])

    def test_patch_gates(self):
        patch = self.add_line_diff()
        lines = ((2, 1), (3, 1), (6, 0), (9, 1), (10, 1))
        for branches, functions, expected in (
                (((9, 0, 0, "1"), (9, 0, 1, "1")), (8, "c", 1), ("pass", "100.00")),
                (((9, 0, 0, "1"), (9, 0, 1, "0")), (8, "c", 0), ("fail", None))):
            with self.subTest(expected=expected[0]):
                self.write("r.info", lcov(lines=lines, branches=((2, 0, 0, "1"), (2, 0, 1, "0")) + branches,
                                          functions=((1, "a", 1), (5, "b", 0), functions)))
                code, report = self.check({"branches": {"patch": {"min": "100"}},
                                           "functions": {"patch": {"min": "100"}}}, "--diff", patch)
                got = self.status(report)
                self.assertEqual(code, 0 if expected[0] == "pass" else 1, report)
                self.assertEqual({s for s, _ in got.values()}, {expected[0]})
                self.assertEqual(report["scopes"]["total"]["metrics"]["branches"]["patch"]["measured"], 2)
                self.assertEqual(report["scopes"]["total"]["metrics"]["functions"]["patch"]["measured"], 1)

    def test_patch_gate_without_a_diff_or_evidence_is_inconclusive(self):
        code, report = self.check({"branches": {"patch": {"min": "0"}}})
        self.assertEqual((code, self.status(report)[("total", "branch_patch")][0]), (1, "inconclusive"))
        patch = self.add_line_diff()
        self.write("r.info", lcov(lines=((2, 1), (9, 1)), branches=None))
        code, report = self.check({"branches": {"patch": {"min": "0"}}}, "--diff", patch)
        self.assertEqual((code, self.status(report)[("total", "branch_patch")][0]), (1, "inconclusive"))

    def test_editing_a_condition_continuation_line_counts_its_branches(self):
        self.write("p.py", "def f(a, b):\n    if (a\n            and b):\n        return 1\n    return 0\n")
        self.write("r.info", "SF:p.py\nDA:2,1\nDA:4,0\nDA:5,1\nBRDA:2,0,0,1\nBRDA:2,0,1,0\nBRF:2\nBRH:1\n"
                   "end_of_record\n")
        self.write("p.patch", "diff --git a/p.py b/p.py\n--- a/p.py\n+++ b/p.py\n@@ -3 +3 @@\n"
                   "-            or b):\n+            and b):\n")
        code, report = self.check({"branches": {"patch": {"min": "100"}}}, "--diff", str(self.root / "p.patch"))
        self.assertEqual((code, self.status(report)[("total", "branch_patch")]), (1, ("fail", "50.00")))

    def test_patch_gate_with_new_source_in_no_report_is_inconclusive(self):
        self.write("new.js", "function z() {}\n")
        self.write("n.patch", "diff --git a/new.js b/new.js\nnew file mode 100644\n--- /dev/null\n+++ b/new.js\n"
                   "@@ -0,0 +1 @@\n+function z() {}\n")
        code, report = self.check({"functions": {"patch": {"min": "0"}}}, "--diff", str(self.root / "n.patch"))
        self.assertEqual((code, self.status(report)[("total", "function_patch")][0]), (1, "inconclusive"))

    def test_shards_are_ored_and_disagreement_is_unknown(self):
        flags = {"unit": {"format": "lcov", "reports": ["r.info", "s.info"]}}
        gate = {"branches": {"project": {"min": "100"}}}
        self.write("s.info", lcov(branches=((2, 0, 0, "0"), (2, 0, 1, "1"))))
        code, report = self.check(gate, flags=flags)
        self.assertEqual(code, 0, report)
        for other in (lcov(branches=None), lcov(branches=((2, 0, 0, "1"),))):
            self.write("s.info", other)
            code, report = self.check(gate, flags=flags)
            self.assertEqual((code, self.status(report)[("total", "branch_project")][0]), (1, "inconclusive"))

    def test_flag_and_component_scopes(self):
        self.write("n.js", SOURCE)
        self.write("t.info", lcov(path="n.js", branches=((2, 0, 0, "1"), (2, 0, 1, "1"))))
        flags = {"unit": {"format": "lcov", "reports": ["r.info"], "branches": {"project": {"min": "100"}}},
                 "e2e": {"format": "lcov", "reports": ["t.info"], "branches": {"project": {"min": "100"}}}}
        code, report = self.check({"components": {"n": {"paths": ["n.js"], "branches": {"project": {"min": "100"}}}}},
                                  flags=flags)
        got = {scope: status for (scope, _), (status, _) in self.status(report).items()}
        self.assertEqual((code, got), (1, {"component:n": "pass", "flag:unit": "fail", "flag:e2e": "pass"}))

    def test_missing_flag_report_blocks_metric_gates(self):
        os.remove(self.root / "r.info")
        code, report = self.check({"branches": {"project": {"min": "0"}}})
        self.assertEqual((code, self.status(report)[("total", "branch_project")][0]), (1, "inconclusive"))

    def test_stale_branch_lines_are_rejected(self):
        self.write("r.info", lcov(branches=((99, 0, 0, "1"),)))
        code, report = self.check({"branches": {"project": {"min": "0"}}})
        self.assertEqual(code, 1, report)

    def test_formats_that_cannot_be_combined(self):
        self.write("c.xml", '<?xml version="1.0"?><coverage><packages><package name="p"><classes>'
                   '<class name="m" filename="m.js"><lines><line number="2" hits="1" branch="true" '
                   'condition-coverage="50% (1/2)"/><line number="3" hits="1"/><line number="6" hits="0"/>'
                   "</lines></class></classes></package></packages></coverage>")
        flags = {"a": self.flags["unit"], "b": {"format": "cobertura", "reports": ["c.xml"]}}
        code, report = self.check({"branches": {"project": {"min": "0"}}}, flags=flags)
        self.assertEqual((code, self.status(report)[("total", "branch_project")][0]), (1, "inconclusive"))

    def test_unsatisfiable_or_malformed_gates_are_usage_errors(self):
        go = {"g": {"format": "go", "reports": ["g.out"], "branches": {"project": {"min": "1"}}}}
        for extra, flags in (({}, go),
                             ({"functions": {"project": {"min": "101"}}}, None),
                             ({"branches": {"project": {"min": 80}}}, None),
                             ({"branches": {"project": {"max_drop_pp": "1"}}}, None),
                             ({"branches": {}}, None),
                             ({"branch": {"project": {"min": "1"}}}, None)):
            with self.subTest(extra=extra, flags=flags):
                self.assertEqual(self.check(extra, flags=flags)[0], 2)

    def test_go_evidence_makes_a_shared_gate_inconclusive(self):
        self.write("m.go", "package m\n\nfunc A() int {\n\treturn 1\n}\n")
        self.write("g.out", "mode: set\nm.go:3.14,5.2 1 1\n")
        flags = {"js": self.flags["unit"], "go": {"format": "go", "reports": ["g.out"]}}
        code, report = self.check({"branches": {"project": {"min": "0"}}}, flags=flags)
        self.assertEqual((code, self.status(report)[("total", "branch_project")][0]), (1, "inconclusive"))


class NativeEndToEnd(unittest.TestCase):
    """Live producers. Expected counts follow from the source, not from a parser.

    ``grade`` has two decisions (4 outcomes). The one call, grade(95), takes the
    true side of the first and never reaches the second: 1 of 4. Of the two
    functions only ``grade`` is entered: 1 of 2.
    """

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def run_tool(self, *command, **env):
        subprocess.run(command, cwd=self.root, check=True, capture_output=True, env=dict(os.environ, **env))

    def gate(self, fmt, report, kinds):
        (self.root / "coverwhy.json").write_text(json.dumps(
            {"schema_version": 1, "flags": {"u": {"format": fmt, "reports": [report]}},
             **{kind: {"project": {"min": "25"}} for kind in kinds}}), encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = policy.main(["--config", str(self.root / "coverwhy.json"), "--json"])
        result = json.loads(out.getvalue())
        return code, {m: (v["project"]["covered"], v["project"]["measured"])
                      for m, v in result["scopes"]["total"]["metrics"].items()}

    @unittest.skipUnless(HAS_COVERAGE, "coverage.py not installed")
    def test_coverage_py_branches(self):
        (self.root / "g.py").write_text(
            "def grade(n):\n    if n > 90:\n        return 'a'\n    if n > 50:\n        return 'b'\n"
            "    return 'c'\n", encoding="utf-8")
        (self.root / "run.py").write_text("import g\ng.grade(95)\n", encoding="utf-8")
        env = {"COVERAGE_FILE": str(self.root / ".coverage")}
        self.run_tool(sys.executable, "-m", "coverage", "run", "--branch", "--include=g.py", "run.py", **env)
        for fmt, command, name in (("coverage-py", "json", "c.json"), ("lcov", "lcov", "c.info"),
                                   ("cobertura", "xml", "c.xml")):
            with self.subTest(fmt):
                self.run_tool(sys.executable, "-m", "coverage", command, "-o", name, **env)
                self.assertEqual(self.gate(fmt, name, ["branches"]), (0, {"branches": (1, 4)}))

    @unittest.skipUnless(shutil.which("gcc") and shutil.which("geninfo"), "gcc and lcov not installed")
    def test_gcc_branches_and_functions(self):
        (self.root / "g.c").write_text(
            "int grade(int n) {\n  if (n > 90) return 1;\n  if (n > 50) return 2;\n  return 3;\n}\n"
            "int unused(void) { return 0; }\n"
            "int main(void) { return grade(95) - 1; }\n", encoding="utf-8")
        self.run_tool("gcc", "--coverage", "-O0", "g.c", "-o", "g")
        self.run_tool("./g")
        self.run_tool("geninfo", ".", "-o", "g.info", "--rc", "branch_coverage=1", "--no-external")
        code, got = self.gate("lcov", "g.info", ["branches", "functions"])
        # GCC counts the jumps it emits: the two ifs of grade, 1 of 4 taken.
        self.assertEqual(got, {"branches": (1, 4), "functions": (2, 3)})
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
