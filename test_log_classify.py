"""Positive and negative controls on synthetic, sanitized log text."""
import ast
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import log_classify as lc


# Each entry is one marker observed, NOT a claimed discrete root cause.
SAMPLES = {
    "python.missing_module": "ModuleNotFoundError: No module named 'pytest_cov'",
    "node.missing_module": "Error [ERR_MODULE_NOT_FOUND]: Cannot find package 'vitest' imported from /job/test.mjs",
    "pip.no_distribution": "ERROR: No matching distribution found for internal-library==9.8",
    "go.missing_module": "examples/main.go:2:8: no required module provides package example.org/printer",
    "nuget.package_not_found": "C:\\job\\Sample.csproj : error NU1101: Unable to find package Sample",
    "npm.dns": "npm error code EAI_AGAIN",
    "npm.timeout": "npm ERR! code ETIMEDOUT",
    "curl.dns": "curl: (6) Could not resolve host: example.invalid",
    "curl.timeout": "curl: (28) Operation timed out after 1501 milliseconds",
    "python.connection_refused": "ConnectionRefusedError: [Errno 111] Connection refused",
    "node.connection_refused": "Error: connect ECONNREFUSED 127.0.0.1:1111",
    "git.dns": "fatal: unable to access 'https://example.invalid/repo': Could not resolve host: example.invalid",
    "runner.timeout": "The job running on runner X has exceeded the maximum execution time of 6 minutes.",
    "os.no_space": "OSError: [Errno 28] No space left on device: 'archive'",
    "runtime.out_of_memory": "FATAL ERROR: Reached heap limit Allocation failed - JavaScript heap out of memory",
    "os.permission_denied": "PermissionError: [Errno 13] Permission denied: 'cache'",
    "typescript.module_resolution": "ui/Sample.tsx(9,17): error TS2307: Cannot find module 'view'",
    "typescript.compiler": "ui/Thing.ts(12,5): error TS2322: Type 'number' is not assignable to type 'string'.",
    "dotnet.compiler": "C:\\job\\lib.cs(3,12): error CS1002: ; expected [C:\\job\\project.csproj]",
    "java.compiler": "[ERROR] /tmp/Foo.java:[12,41] cannot find symbol",
    "go.compiler": "./main.go:11:6: undefined: Compute",
    "python.syntax": "IndentationError: expected an indented block after 'def'",
    "pytest.failed": "FAILED tests/test_sums.py::test_positive[5-9] - assert False",
    "pytest.collection": "______________ ERROR collecting tests/test_model.py ______________",
    "python.unittest_failure": "FAILED (errors=1, skipped=3)",
    "python.assertion": "E    AssertionError: deliberately wrong sample",
    "go.test_failed": "    --- FAIL: TestCart/empty (0.01s)",
    "go.package_failed": "FAIL\tbuild.example.org/project/library\t0.004s",
    "go.package_build_failed": "FAIL\tbuild.example.org/mod\t[build failed]",
    "jest.test_failed": "FAIL src/thing.test.ts (0.2 s)",
    "java.test_failed": "[ERROR] Tests run: 18, Failures: 0, Errors: 1, Skipped: 2, Time elapsed: 1.6 s",
    "dotnet.test_failed": "Failed! - Failed:  2,   Passed:  14,   Skipped: 0, Total: 16",
    "node.unhandled_rejection": "(node:123) UnhandledPromiseRejectionWarning: Error: sample",
    "java.uncaught": 'Exception in thread "main" java.lang.IllegalStateException: not ready',
    "go.panic": "panic: runtime error: integer divide by zero",
    "java.build_failed": "[INFO] BUILD FAILURE",
    "node.lifecycle": "npm error Lifecycle script `build` failed with error:",
    "process.nonzero_exit": "Process completed with exit code 2.",
    "actions.error_annotation": "::error title=My build::Check the log for details",
}


class ClassifierTests(unittest.TestCase):
    def test_positive_controls_cover_catalog(self):
        self.assertEqual(set(SAMPLES), set(lc.MARKERS))
        for signature, example in SAMPLES.items():
            with self.subTest(signature=signature):
                report = lc.classify([example])
                category, label = lc.MARKERS[signature]
                self.assertEqual(report["clusters"], [{
                    "signature": signature, "category": category, "count": 1,
                    "line_numbers": [1], "example": label,
                }])
                self.assertEqual((1, 0, 0, False), (
                    report["matched_lines"], report["unmatched_lines"],
                    report["uninspected_lines"], report["limited"],
                ))

    def test_authentic_shaped_pytest_output_grouped_by_family_not_test(self):
        logs = [
            "============================= test session starts =============================",
            "collected 4 items", "tests/test_cache.py F..F",
            "E    AssertionError: expected green", "_____ test_expiry _____",
            "E       AssertionError: expected a TTL",
            "=========================== short test summary info ===========================",
            "FAILED tests/test_cache.py::test_lookup - AssertionError",
            "FAILED tests/test_cache.py::test_expiry - AssertionError",
            "========================= 2 failed, 2 passed in 0.09s =========================",
            "2026-12-10T01:20:55.5031000Z ##[error]Process completed with exit code 1.",
        ]
        r = lc.classify(logs)
        self.assertEqual([(c["signature"], c["line_numbers"]) for c in r["clusters"]], [
            ("python.assertion", [4, 6]), ("pytest.failed", [8, 9]), ("process.nonzero_exit", [11]),
        ])
        self.assertEqual(r["matched_lines"], 5)
        self.assertEqual(r["unmatched_lines"], 6)

    def test_positive_variants(self):
        variants = [
            ("python.missing_module", "E   ModuleNotFoundError: No module named 'A'"),
            ("node.missing_module", "Error: Cannot find module './tools.mjs'"),
            ("runtime.out_of_memory", 'Exception in thread "worker" java.lang.OutOfMemoryError: heap space'),
            ("os.no_space", "tar: central: Cannot write: No space left on device"),
            ("os.permission_denied", "/bin/bash: line 1: ./test.sh: Permission denied"),
            ("runner.timeout", "Job failed: execution took longer than 1h20m0s"),
            ("dotnet.compiler", "CSC : error CS5001: Program does not contain a static 'Main' method"),
            ("java.compiler", "/home/build/Name.java:35: error: cannot find symbol"),
            ("java.test_failed", "[INFO] Tests run: 8, Failures: 2, Errors: 0, Skipped: 0"),
            ("process.nonzero_exit", "ERROR: Job failed: exit code 1"),
            ("process.nonzero_exit", "script returned exit code -1"),
        ]
        for key, line in variants:
            with self.subTest(line=line):
                self.assertEqual([c["signature"] for c in lc.classify([line])["clusters"]], [key])

    def test_timestamps_and_annotations_do_not_count_twice(self):
        lines = [
            "[2026-01-01T12:34:56.123+05:30] ::error file=a.py,line=1::ModuleNotFoundError: No module named 'abc'",
            "##[error]unknown detail containing SECRET",
            "::error::Process completed with exit code 1.",
            "::errorish::bad",
            "::error", "::warning file=a.py::AssertionError: test",
            "plain error: coverage increased", "", "nothing happened",
        ]
        result = lc.classify(lines)
        self.assertEqual(result["matched_lines"], 3)
        self.assertEqual([c["signature"] for c in result["clusters"]], [
            "python.missing_module", "actions.error_annotation", "process.nonzero_exit",
        ])

    def test_quoted_documentation_echoes_and_success_are_not_failures(self):
        negatives = [
            "##[group]Run echo '::error::bad'", "+ echo 'ModuleNotFoundError: No module named X'",
            "Run npm error code ETIMEDOUT", "# Error: Cannot find module 'x'",
            "$ printf 'Error: Cannot find module'", "2026-12-22T08:01:00Z Run echo FAILED a.py::x",
            "If you see Process completed with exit code 1, read our wiki",
            "[WARNING] Tests run: 61, Failures: 0, Errors: 0, Skipped: 1",
            "Tests run: 123, Failures: 0, Errors: 0, Skipped: 0, Time elapsed: 123.4s",
            "Failed! - Failed:  0, Passed:  8,", "Process completed with exit code 0.",
            "assert raises(ModuleNotFoundError)", "documented panic: runtime error: ...",
            "WARN net: retrying DNS resolution", "FAILED (failures=0, errors=0, skipped=1)",
            "[INFO] BUILD SUCCESS", "PASS src/widget.test.js", "ok   repo/mod   0.2s",
            "build.ts(2,8): warning TS1234: example", "Killed", "0 failed, 20 passed",
            "##[warning]Process completed with exit code 1.", "##[debug]Error: Cannot find module A",
            "✓ test should throw TypeError", "E AssertionErrors are printed by unittest",
            "Read the old transcript: Foo.java:1: error: missing symbol",
            "Earlier src/file.go:4:9: cannot use two different types",
            "The message foo.cs(2,1): error CS1000: represents the earlier build",
        ]
        self.assertEqual(lc.classify(negatives)["clusters"], [])

    def test_stable_signature_and_bounded_refs_over_redactions(self):
        one = lc.classify(["2026-01-01T00:00:00Z FAILED x.py::secret_name"] * 27)
        two = lc.classify(["FAILED a.py::other_test_name"] * 2)
        a, b = one["clusters"][0], two["clusters"][0]
        self.assertEqual(a["signature"], b["signature"])
        self.assertEqual(a["count"], 27)
        self.assertEqual(a["line_numbers"], list(range(1, lc.MAX_REFERENCES + 1)))
        self.assertTrue(one["matched_lines"] == 27 and not one["limited"])
        self.assertEqual(a["example"], b["example"])

    def test_text_is_not_exposed_even_when_it_isnt_redacted(self):
        secret = "internalUniqueKeyWithNoKnownPattern"
        result = lc.classify([
            "ModuleNotFoundError: No module named '" + secret + "'",
            f"::error file={secret}::{secret}",
            "tests/" + secret + ".java:9: error: " + secret,
        ])
        serialized = json.dumps(result)
        self.assertNotIn(secret, serialized)
        self.assertEqual(result["matched_lines"], 3)

    def test_full_line_and_total_line_limits_are_explicit(self):
        with patch.object(lc, "MAX_LINES", 3):
            r = lc.classify(["", "x" * (lc.MAX_LINE_CHARS + 1), SAMPLES["pytest.failed"], "x", "y"])
        self.assertEqual(r["clusters"][0]["line_numbers"], [3])
        self.assertEqual((1, 1, 3, True), (
            r["matched_lines"], r["unmatched_lines"], r["uninspected_lines"], r["limited"],
        ))

    def test_empty_input_and_record_accounting(self):
        r = lc.classify([])
        self.assertEqual(r, {"clusters": [], "matched_lines": 0, "unmatched_lines": 0,
                             "uninspected_lines": 0, "limited": False})
        lines = [" ", "", "constant", SAMPLES["pytest.failed"]] * 100 + ["x" * 7000]
        r = lc.classify(lines)
        self.assertEqual(len(lines), r["matched_lines"] + r["unmatched_lines"] + r["uninspected_lines"])
        self.assertEqual(r["matched_lines"], sum(c["count"] for c in r["clusters"]))

    def test_python39_grammar(self):
        ast.parse(Path(lc.__file__).read_text(encoding="utf-8"), feature_version=(3, 9))


if __name__ == "__main__":
    unittest.main()
