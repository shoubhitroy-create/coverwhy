"""Synthetic mixed-language logs, contract checks and local producer smoke tests."""
from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import log_locations as loc

HERE = Path(__file__).resolve().parent


class LocationTests(unittest.TestCase):
    def test_compiler_forms_and_exact_merged_repeat(self) -> None:
        lines = [
            "2026-01-01T12:04:01.1111111Z /job/path/main.c:3:9: warning: unused [-Wunused-variable]",
            "C:\\work tree\\src.cpp(12,6): error C2143: sample",
            "src/lib.ts(7,3): error TS2307: sample",
            "src/view.tsx:2:9 - error TS2322: sample",
            "./main.go:11:5: undefined: x",
            "error[E0425]: cannot find value",
            "  --> src/main.rs:4:9",
            "##[error]src/lib.ts(7,3): error TS2307: different content",
            "src/lib.ts(7,3): error TS2322: distinct code",
            "src/lib.ts(7,4): error TS2307: distinct column",
            "src/lib.ts(7,3): warning TS2307: distinct severity",
            "src/lib.ts(8,3): error TS2307: distinct source line",
            "./src/lib.ts(7,3): error TS2307: exact path differs",
        ]
        result = loc.analyze_locations(lines)
        rows = result["diagnostics"]
        self.assertEqual(result["counts"]["diagnostic_occurrences"], 12)
        self.assertEqual(len(rows), 11)
        self.assertEqual(result["counts"]["retained_diagnostic_occurrences"], 12)
        self.assertEqual(rows[0]["code"], "-Wunused-variable")
        self.assertEqual(rows[1]["producer"], "msvc")
        self.assertEqual(rows[1]["code"], "C2143")
        self.assertEqual(rows[2]["count"], 2)
        self.assertEqual([x["start_line"] for x in rows[2]["log_refs"]], [3, 8])
        self.assertEqual(rows[4]["producer"], "go")
        self.assertIsNone(rows[4]["code"])
        self.assertEqual(rows[5]["code"], "E0425")
        self.assertEqual(rows[5]["log_refs"][0]["location_line"], 7)
        self.assertEqual(rows[2]["source_id"], rows[-2]["source_id"])
        self.assertNotEqual(rows[2]["source_id"], rows[-1]["source_id"])
        self.assertNotIn("src/lib.ts", json.dumps(result))
        self.assertFalse(result["limited"])

    def test_js_node_syntax_caret_and_confirmation_required(self) -> None:
        result = loc.analyze_locations([
            "./bad.js:17", "const = 1;", "      ^", "", "SyntaxError: Unexpected token '='",
            "./mere_text.js:99", "unrelated", "SyntaxError: not connected to reported location",
            "./another.js:8", "text", "    ^", "warning: no syntax error follows",
        ])
        rows = result["diagnostics"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["producer"], "node_syntax")
        self.assertEqual(rows[0]["source_line"], 17)
        self.assertIsNone(rows[0]["column"])
        self.assertEqual(rows[0]["log_refs"], [
            {"start_line": 1, "location_line": 1, "confirmation_line": 5},
        ])

    def test_node_file_url_remains_unverified_text(self) -> None:
        result = loc.analyze_locations([
            "file:///private/module.mjs:19", "let = 1", "    ^", "",
            "SyntaxError: example",
        ], show_paths=True)
        self.assertEqual(result["sources"][0]["path"], "file:///private/module.mjs")
        self.assertEqual(result["diagnostics"][0]["source_line"], 19)

    def test_rust_header_must_immediately_precede_arrow(self) -> None:
        result = loc.analyze_locations([
            "error[E0001]: benign repeat",
            "information text",
            " --> src/main.rs:10:1",
            "warning: unused variable",
            "  --> src/other.rs:40:2",
            "error: compile step failed", "warning: unrelated prose",
            "   --> file.rs:1:2", "error: aborting due to 1 previous error",
        ])
        rows = result["diagnostics"]
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["severity"], "warning")
        self.assertIsNone(rows[0]["code"])
        self.assertEqual(rows[0]["log_refs"][0]["location_line"], 5)
        self.assertEqual(rows[1]["source_line"], 1)
        self.assertEqual(rows[1]["log_refs"][0]["start_line"], 7)

    def test_python_complete_chained_incomplete_and_custom_exceptions(self) -> None:
        logging = [
            "Traceback (most recent call last):",
            '  File "/hidden/app.py", line 6, in main',
            "    run()",
            '  File "/hidden/app.py", line 10, in run',
            "    raise ValueError('super private content')",
            "ValueError: super private content",
            "",
            "During handling of the above exception, another exception occurred:",
            "",
            "2026-01-02T00:00:00Z Traceback (most recent call last):",
            '2026-01-02T00:00:00Z   File "/hidden/script.py", line 99, in <module>',
            "2026-01-02T00:00:00Z     exec()",
            "2026-01-02T00:00:00Z custom_namespace.MySensitiveError: user data",
            "",
            "Traceback (most recent call last):",
            '  File "/hidden/app.py", line 1, in another_call',
        ]
        result = loc.analyze_locations(logging)
        traces = result["tracebacks"]
        self.assertEqual(len(traces), 3)
        self.assertTrue(traces[0]["complete"])
        self.assertEqual(traces[0]["exception_type"], "ValueError")
        self.assertEqual(traces[0]["exception_log_line"], 6)
        self.assertEqual([fr["source_line"] for fr in traces[0]["frames"]], [6, 10])
        self.assertEqual([fr["log_line"] for fr in traces[0]["frames"]], [2, 4])
        self.assertEqual(traces[1]["exception_type"], "other_exception")
        self.assertEqual(traces[1]["exception_log_line"], 13)
        self.assertFalse(traces[2]["complete"])
        self.assertIsNone(traces[2]["exception_type"])
        self.assertNotIn("super private content", json.dumps(result))
        self.assertNotIn("MySensitiveError", json.dumps(result))

    def test_background_frame_and_source_snippet_do_not_become_diagnostics(self) -> None:
        result = loc.analyze_locations([
            '  File "irrelevant.py", line 42, in not_a_trace',
            "RuntimeError: not associated",
            "Traceback (most recent call last):",
            '  File "script.py", line 1, in <module>',
            "    app.c:1:2: error: source excerpt",
            "    Error: indented excerpt",
            "TypeError: actual terminal exception marker",
        ])
        self.assertEqual(result["diagnostics"], [])
        self.assertEqual(result["counts"]["traceback_frames_seen"], 1)
        self.assertEqual(result["tracebacks"][0]["exception_type"], "TypeError")

    def test_false_positive_negative_controls(self) -> None:
        logs = [
            "echo src/lib.ts(1,2): error TS1234: documented sample",
            "Run example.cpp:1:2: error: documentation",
            "warning: src/foo.go:7:5: undefined: old",
            "> app.c:3:5: error: sample",
            "Reading the previous src/a.cpp:7:1: warning: old log",
            "This old line src/lib.ts(2,1): error TS1234: documentary",
            "example.js:1", "Success!",
            "a.java:1:5: error: not a supported location shape",
            "main.c:-1:2: error: impossible", "foo.ts(0,1): warning TS1000: bad",
            "[INFO] Build complete; 0 errors",
        ]
        self.assertEqual(loc.analyze_locations(logs)["diagnostics"], [])

    def test_paths_and_codes_never_copy_raw_messages(self) -> None:
        lines = [
            "/privateCompany/path/src.c:5:3: warning: myBearerString [-WprivateCompany]",
            "/project/[REDACTED]/script.c:1:2: error: accidentally opaque path",
            "main.cpp:4:3: error: hidden text",
        ]
        report = loc.analyze_locations(lines, show_paths=True)
        rendered = json.dumps(report)
        self.assertIn("/privateCompany/path/src.c", rendered)
        self.assertNotIn("WprivateCompany", rendered)
        self.assertNotIn("myBearerString", rendered)
        self.assertNotIn("hidden text", rendered)
        self.assertNotIn("[REDACTED]", rendered)
        self.assertEqual(report["counts"]["withheld_locations"], 1)
        self.assertTrue(report["limited"])

    def test_caps_counts_and_contiguous_python_gap(self) -> None:
        fixture = [
            "same.c:1:2: error: repeated",
            "same.c:1:2: error: repeated",
            "same.c:1:2: error: repeated",
            "another.c:1:2: error: omitted",
            "Traceback (most recent call last):",
            '  File "one.py", line 3, in x',
            '  File "two.py", line 3, in y',
            "ValueError",
            "Traceback (most recent call last):",
            '  File "omitted.py", line 3, in z',
            "TypeError",
            "x" * (loc.MAX_LINE_CHARS + 1),
            "line omitted by boundary",
        ]
        with patch.multiple(loc, MAX_GROUPS=1, MAX_FRAMES=1, MAX_TRACES=1,
                            MAX_REFS=1, MAX_LINES=len(fixture) - 1):
            r = loc.analyze_locations(fixture)
        self.assertEqual(r["diagnostics"][0]["count"], 3)
        self.assertEqual(len(r["diagnostics"][0]["log_refs"]), 1)
        self.assertEqual(r["counts"]["diagnostic_occurrences"], 4)
        self.assertEqual(r["counts"]["omitted_diagnostic_occurrences"], 1)
        self.assertEqual(r["counts"]["omitted_frames"], 2)
        self.assertEqual(r["counts"]["omitted_tracebacks"], 1)
        self.assertEqual(r["counts"]["uninspected_lines"], 2)
        self.assertTrue(r["limited"])

    def test_location_api_never_opens_references(self) -> None:
        with patch("builtins.open", side_effect=AssertionError("unexpected open")):
            res = loc.analyze_locations([
                "/../../etc/sample.c:999999999:3: fatal error: no filesystem access",
                "C:\\Windows\\path\\sample.h(1,2): error C2001: no filesystem access",
            ], show_paths=True)
        self.assertEqual(len(res["diagnostics"]), 2)
        self.assertEqual(res["diagnostics"][0]["source_line"], 999999999)

    def test_python39_grammar(self) -> None:
        ast.parse(Path(loc.__file__).read_text(encoding="utf-8"), feature_version=(3, 9))


class CliTests(unittest.TestCase):
    def run_cli(self, args: list[str], data: bytes = b"") -> subprocess.CompletedProcess[bytes]:
        return subprocess.run([sys.executable, "-B", "-m", "log_locations", *args],
                              cwd=HERE, input=data, capture_output=True, timeout=30)

    def test_raw_ansi_and_private_path_opt_in(self) -> None:
        raw = b"\x1b[31m/hidden/customer.c:5:4: warning:\x1b[0m secret text [-Wunused-variable]\n"
        normal = self.run_cli(["-", "--json"], raw)
        explicit = self.run_cli(["-", "--json", "--show-paths"], raw)
        self.assertEqual(normal.returncode, 0, normal.stderr)
        self.assertEqual(explicit.returncode, 0, explicit.stderr)
        self.assertNotIn(b"/hidden/customer.c", normal.stdout)
        self.assertNotIn(b"secret text", explicit.stdout)
        self.assertIn(b"/hidden/customer.c", explicit.stdout)
        self.assertEqual(json.loads(normal.stdout)["diagnostics"][0]["code"], "-Wunused-variable")
        raw_token = b"/p/ghp_abcdefghijklmnopqrstuvwxyz12345/file.c:5:3: error: sample\n"
        masked = self.run_cli(["-", "--show-paths", "--json"], raw_token)
        self.assertEqual(masked.returncode, 0)
        self.assertNotIn(b"ghp_", masked.stdout)
        self.assertEqual(json.loads(masked.stdout)["counts"]["withheld_locations"], 1)

    def test_invalid_inputs_do_not_echo_path_or_traceback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for arg, data in [
                (str(Path(tmp) / "private-path-not-present"), b""),
                ("-", b""),
                ("-", b"\xff"),
            ]:
                proc = self.run_cli([arg, "--json"], data)
                self.assertEqual(proc.returncode, 2)
                self.assertFalse(proc.stdout)
                self.assertNotIn(b"private-path-not-present", proc.stderr)
                self.assertNotIn(b"Traceback", proc.stderr)

    def test_invalid_arguments_are_private(self) -> None:
        result = self.run_cli(["--unsupported-sensitive-argument"])
        self.assertEqual(result.returncode, 2)
        self.assertNotIn(b"unsupported-sensitive-argument", result.stderr)

    def test_real_python_traceback(self) -> None:
        failure = subprocess.run(
            [sys.executable, "-B", "-c", 'def f(): raise ValueError("internal test message")\nf()'],
            capture_output=True, timeout=10,
        )
        self.assertNotEqual(failure.returncode, 0)
        proc = self.run_cli(["-", "--json"], failure.stderr)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        trace = json.loads(proc.stdout)["tracebacks"][0]
        self.assertEqual(trace["exception_type"], "ValueError")
        self.assertEqual(len(trace["frames"]), 2)
        self.assertNotIn(b"internal test message", proc.stdout)

    @unittest.skipUnless(shutil.which("node"), "Node not installed")
    def test_real_node_syntax_failure(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "bad.js"
            path.write_text("const = 1;\n", encoding="utf-8")
            # Cold Node startup on a hosted Windows runner can exceed 10s;
            # still fail a genuine hang rather than hiding a diagnostic failure.
            run = subprocess.run(["node", "--check", str(path)], timeout=30, capture_output=True)
            self.assertNotEqual(run.returncode, 0)
            proc = self.run_cli(["-", "--json"], run.stderr)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        diag = json.loads(proc.stdout)["diagnostics"][0]
        self.assertEqual(diag["producer"], "node_syntax")
        self.assertEqual(diag["source_line"], 1)

    @unittest.skipUnless(shutil.which("gcc"), "GCC not installed")
    def test_real_gcc_warning(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "sample.c"
            path.write_text("int main(void) { int unused; return 0; }\n", encoding="utf-8")
            run = subprocess.run(
                ["gcc", "-Wall", "-fsyntax-only", str(path)], timeout=10, capture_output=True,
                env=dict(os.environ, LC_ALL="C"),
            )
            proc = self.run_cli(["-", "--json"], run.stderr)
        self.assertEqual(run.returncode, 0)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        diag = json.loads(proc.stdout)["diagnostics"][0]
        self.assertEqual(diag["producer"], "c_family")
        self.assertEqual(diag["severity"], "warning")
        self.assertEqual(diag["code"], "-Wunused-variable")
        self.assertEqual(diag["source_line"], 1)


if __name__ == "__main__":
    unittest.main()
