"""Branch/function gates on multiline source declarations, isolated fixtures."""
import contextlib
import difflib
import io
import json
import tempfile
import unittest
from pathlib import Path

import coverwhy_policy


class ContinuationPolicyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def gate(self, path, before, after, lcov, metric, minimum="100"):
        (self.root / path).write_text(after, encoding="utf-8")
        (self.root / "report.info").write_text("SF:" + path + "\n" + lcov + "end_of_record\n",
                                               encoding="utf-8")
        diff = "diff --git a/" + path + " b/" + path + "\n" + "".join(
            difflib.unified_diff(before.splitlines(True), after.splitlines(True),
                                   "a/" + path, "b/" + path))
        (self.root / "patch.diff").write_text(diff, encoding="utf-8")
        config = {"schema_version": 1, "flags": {"u": {"format": "lcov", "reports": ["report.info"]}},
                  metric: {"patch": {"min": minimum}}}
        (self.root / "policy.json").write_text(json.dumps(config), encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = coverwhy_policy.main(["--config", str(self.root / "policy.json"),
                                         "--diff", str(self.root / "patch.diff"), "--json"])
        result = json.loads(out.getvalue())
        self.assertEqual(len(result["checks"]), 1, (code, result, err.getvalue()))
        gate = result["checks"][0]
        return code, gate["status"], gate["actual"]

    def test_python_windowed_extension_branch_continuation(self):
        before = "def choose(x):\n    if (\n        x >= 0\n    ):\n        return 1\n    return 0\n"
        after = before.replace("x >= 0", "x > 0")
        evidence = "DA:2,1\nDA:5,1\nDA:6,0\nBRDA:2,0,0,1\nBRDA:2,0,1,0\nBRF:2\nBRH:1\n"
        for suffix in (".py", ".pyw"):
            with self.subTest(suffix=suffix):
                self.assertEqual(self.gate("sample" + suffix, before, after, evidence, "branches"),
                                 (1, "fail", "50.00"))

    def test_python_windowed_extension_function_continuation(self):
        before = "def unused(\n    value: int = 1\n):\n    return value\n\ndef used():\n    return 2\n"
        after = before.replace("int = 1", "int = 3")
        evidence = ("FN:4,4,unused\nFNDA:0,unused\nFN:7,7,used\nFNDA:1,used\nFNF:2\nFNH:1\n"
                    "DA:4,0\nDA:7,1\n")
        for suffix in (".py", ".pyw"):
            with self.subTest(suffix=suffix):
                self.assertEqual(self.gate("sample" + suffix, before, after, evidence, "functions", "50"),
                                 (1, "fail", "0.00"))

    def test_lcov_cpp_declaration_below_reported_start(self):
        before = ("int unused(\n    int value = 1,\n    int increment = 2\n) {\n"
                  "    return value + increment;\n}\nint main() {\n    return 0;\n}\n")
        evidence = ("FN:1,6,unused\nFNDA:0,unused\nFN:7,9,main\nFNDA:1,main\nFNF:2\nFNH:1\n"
                    "DA:1,0\nDA:5,0\nDA:7,1\nDA:8,1\n")
        self.assertEqual(self.gate("sample.cpp", before, before.replace("value = 1", "value = 3"),
                                   evidence, "functions"), (1, "fail", "0.00"))
        # Editing only a body statement is still not a declaration edit.
        self.assertEqual(self.gate("sample.cpp", before, before.replace("value + increment", "value - increment"),
                                   evidence, "functions"), (0, "not_applicable", None))

    def test_lcov_cpp_multiline_call_not_a_function_header(self):
        before = "int g() {\n    return f(\n        1\n    );\n}\n"
        after = before.replace("        1", "        2")
        # Some producers report the first instruction rather than the name.
        evidence = "FN:2,5,g\nFNDA:0,g\nFNF:1\nFNH:0\nDA:2,0\nDA:3,0\n"
        self.assertEqual(self.gate("sample.cpp", before, after, evidence, "functions"),
                         (0, "not_applicable", None))

    def test_cpp_native_reported_starts_with_common_definition_qualifiers(self):
        # Native GCC 14.2 gcov JSON reports the first named declaration line
        # for these unentered functions, including the split return type.
        cases = (
            ("auto unused(\n    int x = 1\n) -> int {\n    return x;\n}\n", 1),
            ("int unused(\n    int x = 1\n) noexcept(false) {\n    return x;\n}\n", 1),
            ("int\nunused(\n    int x = 1\n) {\n    return x;\n}\n", 2),
            ("Thing::Thing(\n    int x = 1\n) : value(x) {\n}\n", 1),
            ("Thing::Thing(\n    int x = 1\n) : first{x},\n    second(x) {\n}\n", 1),
        )
        for source, start in cases:
            evidence = (f"FN:{start},unused\nFNDA:0,unused\nFNF:1\nFNH:0\n"
                        f"DA:{start},0\n")
            for suffix in (".cpp", ".C"):
                with self.subTest(source=source, suffix=suffix):
                    self.assertEqual(self.gate("sample" + suffix, source, source.replace("= 1", "= 2"),
                                               evidence, "functions"), (1, "fail", "0.00"))

    def test_cpp_continued_trailing_return_with_complete_first_line_parameters(self):
        before = "auto unused(int x)\n    -> long {\n    return x;\n}\n"
        evidence = "FN:1,unused\nFNDA:0,unused\nFNF:1\nFNH:0\nDA:1,0\n"
        self.assertEqual(self.gate("sample.cpp", before, before.replace("long", "int"),
                                   evidence, "functions"), (1, "fail", "0.00"))

    def test_cpp_unknown_continued_declaration_suffix_is_inconclusive_not_waived(self):
        before = ("template <class T>\nint unused(\n    int x = 1\n) requires C<T> {\n"
                  "    return x;\n}\n")
        evidence = "FN:2,unused\nFNDA:0,unused\nFNF:1\nFNH:0\nDA:2,0\n"
        self.assertEqual(self.gate("sample.cpp", before, before.replace("= 1", "= 2"),
                                   evidence, "functions"), (1, "inconclusive", None))
        # A directly edited reported start is already an identified function.
        self.assertEqual(self.gate("sample.cpp", before, before.replace("int unused(", "long unused("),
                                   evidence, "functions"), (1, "fail", "0.00"))
        # A body edit after the ambiguous declaration is not a signature edit.
        self.assertEqual(self.gate("sample.cpp", before, before.replace("return x;", "return x+1;"),
                                   evidence, "functions"), (0, "not_applicable", None))

    def test_cpp_typed_and_qualified_multiline_calls_ending_in_semicolon_are_not_headers(self):
        for line in ("    ns::f(", "    Thing obj("):
            with self.subTest(line=line):
                before = "void g() {\n" + line + "\n        1\n    );\n}\n"
                after = before.replace("        1", "        2")
                evidence = "FN:2,5,g\nFNDA:0,g\nFNF:1\nFNH:0\nDA:2,0\nDA:3,0\n"
                self.assertEqual(self.gate("sample.cpp", before, after, evidence, "functions"),
                                 (0, "not_applicable", None))

    def test_cpp_supported_complex_header_does_not_absorb_body_changes(self):
        before = ("auto unused(\n    int x = 1\n) noexcept(false) -> int {\n"
                  "    return x;\n}\n")
        evidence = "FN:1,unused\nFNDA:0,unused\nFNF:1\nFNH:0\nDA:1,0\nDA:4,0\n"
        self.assertEqual(self.gate("sample.cpp", before, before.replace("return x;", "return x+1;"),
                                   evidence, "functions"), (0, "not_applicable", None))
