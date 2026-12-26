"""Subprocess end-to-end and strict projection tests for single-job log views."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from log_classify import MARKERS
from triage_output import MAX_REPORT_BYTES, ReportError, render_report, validate_support

HERE = Path(__file__).resolve().parent
CLI = [sys.executable, "-m", "triage_output"]
ORIGINAL = [sys.executable, "-m", "coverwhy_logs"]
FORMATS = ("card", "markdown", "html", "checks", "support")


def call(cmd: list[str], data: bytes = b"") -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(cmd, cwd=HERE, input=data, capture_output=True, timeout=15, check=False)


def diagnose(log: str) -> dict[str, Any]:
    result = call(ORIGINAL + ["diagnose", "-", "--json"], log.encode())
    if result.returncode:
        raise AssertionError(result.stderr)
    return json.loads(result.stdout)


def comparison(before: str, after: str) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "base.log"
        path.write_text(before, encoding="utf-8")
        result = call(ORIGINAL + ["compare", str(path), "-", "--json"], after.encode())
    if result.returncode:
        raise AssertionError(result.stderr)
    return json.loads(result.stdout)


class InspectHTML(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags: list[tuple[str, dict[str, Any]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Any]]) -> None:
        self.tags.append((tag, dict(attrs)))


class TriageOutputTests(unittest.TestCase):
    def setUp(self) -> None:
        self.report = diagnose("ordinary line\nModuleNotFoundError: No module named 'private-package'\n"
                               "npm ERR! code ETIMEDOUT\nProcess completed with exit code 2\n")

    def cli(self, fmt: str, value: Any) -> subprocess.CompletedProcess[bytes]:
        return call(CLI + [fmt], json.dumps(value).encode())

    def test_01_card_four_lines_and_observed_counts(self) -> None:
        proc = self.cli("card", self.report)
        self.assertEqual((proc.returncode, proc.stderr), (0, b""))
        lines = proc.stdout.decode().splitlines()
        self.assertEqual(len(lines), 4)
        self.assertIn("3 matching lines across 3 marker types", lines[0])
        self.assertIn("cause are unverified", lines[-1])
        self.assertNotIn("private-package", proc.stdout.decode())
        self.assertIn("more types", lines[1])

    def test_02_no_markers_not_success(self) -> None:
        report = diagnose("Nothing recognized here.")
        text = render_report(report, "card")
        self.assertIn("No recognized problem markers", text)
        self.assertIn("does not mean the run passed", text)
        self.assertIn("job outcome", text)

    def test_03_card_compare_is_not_fix_or_regression(self) -> None:
        report = comparison("FAILED a.py::test_private\n", "ordinary\n")
        card = render_report(report, "card")
        self.assertIn("1 base -> 0 candidate", card)
        self.assertIn("pytest.failed (1 -> 0)", card)
        self.assertIn("unverified", card)
        checks = render_report(report, "checks")
        self.assertIn("do not prove a change", checks)
        self.assertNotIn("test: Open the actual test report", checks)

    def test_04_card_unchanged_marker_count_not_equal_outcome(self) -> None:
        report = comparison("FAILED a.py::test_one\n", "FAILED b.py::test_two\n")
        text = render_report(report, "card")
        self.assertIn("No marker count changes observed", text)
        self.assertIn("job outcome", text)
        self.assertNotIn("same tests", text)

    def test_05_markdown_pipeline_and_safe_refs(self) -> None:
        proc = self.cli("markdown", self.report)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        md = proc.stdout.decode()
        self.assertIn("## CI log triage (advisory)", md)
        self.assertIn("| Observed marker | Matching lines | Example references |", md)
        self.assertIn("| python.missing&#95;module | 1 | Log lines 2 |", md)
        self.assertIn("Review before sharing", md)
        self.assertNotIn("private-package", md)

    def test_06_markdown_bounded_rows(self) -> None:
        sample = [
            "ModuleNotFoundError: No module named 'one'",
            "ERROR: No matching distribution found for two",
            "npm ERR! code EAI_AGAIN",
            "npm ERR! code ETIMEDOUT",
            "curl: (6) Could not resolve host",
            "curl: (28) Operation timed out",
            "OSError: [Errno 28] No space left on device",
            "PermissionError: [Errno 13] Permission denied",
            "SyntaxError: invalid syntax",
            "FAILED test_a.py::test_b",
            "AssertionError: x",
            "Process completed with exit code 1",
        ]
        md = render_report(diagnose("\n".join(sample)), "markdown")
        self.assertIn("Showing 8 of 12 types.", md)
        self.assertEqual(len([line for line in md.splitlines() if line.startswith("|")]), 10)
        self.assertLess(len(md), 5000)

    def test_07_html_semantics_csp_and_navigation(self) -> None:
        proc = self.cli("html", self.report)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        text = proc.stdout.decode()
        parser = InspectHTML()
        parser.feed(text)
        tag_names = [name for name, _ in parser.tags]
        for tag in ("html", "main", "nav", "h1", "h2", "caption", "th", "table"):
            self.assertIn(tag, tag_names)
        self.assertIn(("html", {"lang": "en"}), parser.tags)
        self.assertIn(("main", {"id": "main", "tabindex": "-1"}), parser.tags)
        self.assertTrue(any(tag == "th" and attrs.get("scope") == "row" for tag, attrs in parser.tags))
        self.assertIn("default-src 'none'", text)
        self.assertIn("form-action 'none'", text)
        self.assertIn("Skip to results", text)
        self.assertIn("not unique failures", text)
        for tag, attrs in parser.tags:
            self.assertNotIn(tag, ("script", "iframe", "form", "object", "img", "embed", "link"))
            self.assertFalse(any(k.startswith("on") or k == "src" for k in attrs))
            if "href" in attrs:
                self.assertTrue(attrs["href"].startswith("#"))

    def test_08_html_has_empty_table_notice(self) -> None:
        report = diagnose("blank-looking but not empty")
        self.assertIn("No recognized markers. Job status is unverified", render_report(report, "html"))

    def test_09_checks_guidance_all_requested_categories(self) -> None:
        report = diagnose("\n".join([
            "ModuleNotFoundError: No module named 'one'",
            "[INFO] BUILD FAILURE",
            "PermissionError: [Errno 13] Permission denied",
            "npm ERR! code ETIMEDOUT",
            "OSError: [Errno 28] No space left on device",
            "SyntaxError: invalid syntax",
            "npm ERR! code EAI_AGAIN",
        ]))
        checks = render_report(report, "checks")
        for category in ("dependency", "permission", "build", "resource", "network", "timeout", "compile"):
            self.assertIn(category + ":", checks)
        self.assertIn("Do not broaden permissions", checks)
        self.assertIn("not confirmed causes", checks)
        self.assertNotIn("sudo", checks)

    def test_10_check_guidance_unique_and_deterministic(self) -> None:
        report = diagnose("ModuleNotFoundError: No module named 'x'\nERROR: No matching distribution found for y")
        first = render_report(report, "checks")
        report["signals"]["clusters"].reverse()
        self.assertEqual(first, render_report(report, "checks"))
        self.assertEqual(first.count("dependency:"), 1)

    def test_11_support_omits_names_refs_and_timing(self) -> None:
        value = json.loads(render_report(self.report, "support"))
        self.assertEqual(value["schema"], "coverwhy-ci-log-support")
        self.assertEqual(value["schema_version"], 1)
        self.assertEqual(value["slots"], {"log": {"lines": 4, "matching": 3, "uninspected": 0}})
        self.assertIs(value["scope_verified"], False)
        self.assertIs(value["advisory_only"], True)
        self.assertEqual(value, validate_support(value))
        self.assertIn("not anonymization", value["privacy"])
        for marker in value["markers"]:
            self.assertEqual(set(marker), {"signature", "counts"})
        for key in ("line_numbers", "description", "observations", "elapsed_us", "file_path"):
            self.assertNotIn(key, json.dumps(value))

    def test_12_support_roundtrip_real_cli_and_preview(self) -> None:
        rendered = self.cli("support", self.report)
        self.assertEqual(rendered.returncode, 0, rendered.stderr)
        preview = call(CLI + ["preview-support"], rendered.stdout)
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertIn(b"source and accuracy unverified", preview.stdout)
        self.assertIn(b"python.missing_module: log=1", preview.stdout)
        self.assertIn(b"3 matching / 4 total lines", preview.stdout)
        self.assertIn(b"not an anonymization guarantee", preview.stdout)

    def test_13_support_comparison_slots_and_counts(self) -> None:
        report = comparison("FAILED a.py::test_old\nFAILED a.py::test_old\n",
                            "npm ERR! code ETIMEDOUT\n")
        data = json.loads(render_report(report, "support"))
        self.assertEqual(set(data["slots"]), {"base", "candidate"})
        self.assertEqual(data["slots"]["base"]["matching"], 2)
        self.assertEqual(data["slots"]["candidate"]["matching"], 1)
        self.assertEqual(data["markers"], [
            {"signature": "npm.timeout", "counts": {"base": 0, "candidate": 1}},
            {"signature": "pytest.failed", "counts": {"base": 2, "candidate": 0}}])
        self.assertEqual(validate_support(data), data)

    def test_14_canonical_projection_drops_all_untrusted_metadata(self) -> None:
        report = deepcopy(self.report)
        secret = "PROJECT_CANARY_1983"
        attack = f"@sensitive_team ::error::\x1b[31m\n<script>alert('{secret}')</script>|[x](https://example.invalid/{secret})"
        report["privacy"] = attack
        report["interpretation"] = attack
        report["filename"] = attack
        report["timing"] = {"basis": attack, "source": attack}
        report["signals"]["clusters"][0]["description"] = attack
        report["signals"]["clusters"][0]["unsafe"] = attack
        for fmt in FORMATS:
            self.assertEqual(render_report(report, fmt), render_report(self.report, fmt))
            rendered = self.cli(fmt, report)
            self.assertEqual(rendered.returncode, 0)
            self.assertNotIn(secret.encode(), rendered.stdout + rendered.stderr)
            self.assertNotIn(b"@sensitive_team", rendered.stdout + rendered.stderr)
            self.assertNotIn(b"::error::", rendered.stdout + rendered.stderr)

    def test_15_reject_unknown_signatures_and_categories(self) -> None:
        attack = "@team ::error::<script>secret-canary-929</script>"
        for key in ("signature", "category"):
            report = deepcopy(self.report)
            report["signals"]["clusters"][0][key] = attack
            for fmt in FORMATS:
                proc = self.cli(fmt, report)
                self.assertEqual(proc.returncode, 2)
                self.assertFalse(proc.stdout)
                self.assertNotIn(attack.encode(), proc.stderr)
                self.assertNotIn(b"Traceback", proc.stderr)

    def test_16_reject_numeric_and_reference_forgery(self) -> None:
        alterations: tuple[tuple[str, Any], ...] = (
            ("count", True), ("count", -1), ("count", 1.0),
            ("count", 100_001), ("count", 0), ("line_numbers", [5]),
            ("line_numbers", ["@team"]), ("line_numbers", []),
            ("line_numbers", [2, 3]),
        )
        for name, value in alterations:
            report = deepcopy(self.report)
            report["signals"]["clusters"][0][name] = value
            with self.subTest(name=name, value=value), self.assertRaises(ReportError):
                render_report(report, "card")

    def test_17_reject_duplicate_marker_or_overlapping_refs(self) -> None:
        report = deepcopy(self.report)
        report["signals"]["clusters"][1]["line_numbers"] = report["signals"]["clusters"][0]["line_numbers"]
        with self.assertRaises(ReportError):
            render_report(report, "markdown")
        report = deepcopy(self.report)
        report["signals"]["clusters"].append(report["signals"]["clusters"][0])
        with self.assertRaises(ReportError):
            render_report(report, "support")

    def test_18_partial_data_explicit_and_consistent(self) -> None:
        report = diagnose("ordinary\n" + "x" * 5000)
        text = render_report(report, "card")
        self.assertIn("Uninspected lines: 1", text)
        self.assertIn("1 inspected line.", text)
        report["signals"]["limited"] = False
        with self.assertRaises(ReportError):
            render_report(report, "card")

    def test_19_compare_forgery_rejected(self) -> None:
        report = comparison("FAILED a.py::test_old", "ordinary\n")
        for key, value in (("status", "confirmed_fixed"), ("delta", 0),
                           ("base_count", True), ("base_line_numbers", [2])):
            edited = deepcopy(report)
            edited["comparison"]["changes"][0][key] = value
            with self.subTest(key=key), self.assertRaises(ReportError):
                render_report(edited, "html")

    def test_20_support_strict_validation_against_hidden_fields(self) -> None:
        data = json.loads(render_report(self.report, "support"))
        versions = []
        edits: list[tuple[list[Any], str, Any]] = [
            ([], "path", "PRIVATE-CANARY-1"), (["slots", "log"], "name", "PRIVATE-CANARY-2"),
            (["markers", 0], "description", "PRIVATE-CANARY-3"), (["markers", 0, "counts"], "name", 1),
            ([], "privacy", "PRIVATE-CANARY-4"), ([], "schema_version", True),
            (["slots", "log"], "lines", 100001), (["markers", 0], "signature", "PRIVATE-CANARY-5"),
            (["slots", "log"], "matching", 0),
        ]
        for location, key, value in edits:
            edited = deepcopy(data)
            obj = edited
            for part in location:
                obj = obj[part]
            obj[key] = value
            versions.append(edited)
        for edited in versions:
            proc = self.cli("preview-support", edited)
            self.assertEqual(proc.returncode, 2)
            self.assertNotIn(b"PRIVATE-CANARY", proc.stderr)
            self.assertFalse(proc.stdout)

    def test_21_bounded_stdin_and_safe_parse_errors(self) -> None:
        invalid = (
            b"", b"not JSON SECRET-CANARY", b'{"key":"bad","key":"double"}',
            b'{"integer":9999999999999999999999999}', b'{"float":1.5}', b'{"x":NaN}',
            b'{' + b'"secret":[' * 2000 + b'null' + b']}' * 2000,
            b" " * (MAX_REPORT_BYTES + 1), b"\xff",
        )
        for data in invalid:
            proc = call(CLI + ["markdown"], data)
            self.assertEqual(proc.returncode, 2)
            self.assertFalse(proc.stdout)
            self.assertNotIn(b"SECRET-CANARY", proc.stderr)
            self.assertNotIn(b"Traceback", proc.stderr)

    def test_22_invalid_choice_does_not_echo(self) -> None:
        proc = call(CLI + ["SECRET-CANARY"])
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn(b"SECRET-CANARY", proc.stderr)

    def test_23_diagnose_versions_and_support_are_distinct(self) -> None:
        with self.assertRaises(ReportError):
            render_report(self.report, "preview-support")
        data = json.loads(render_report(self.report, "support"))
        with self.assertRaises(ReportError):
            render_report(data, "card")
        report = deepcopy(self.report)
        report["schema_version"] = 2
        with self.assertRaises(ReportError):
            render_report(report, "card")

    def test_24_marker_catalog_renderable_whole(self) -> None:
        markers = [{"signature": sig, "category": category, "count": 1, "line_numbers": [i]}
                   for i, (sig, (category, label)) in enumerate(MARKERS.items(), 1)]
        report = {"schema_version": 1, "advisory_only": True, "mode": "diagnose", "line_count": len(markers),
                  "signals": {"matched_lines": len(markers), "unmatched_lines": 0, "limited": False,
                              "uninspected_lines": 0, "clusters": markers}}
        self.assertTrue(all(render_report(report, fmt) for fmt in FORMATS))
        support = json.loads(render_report(report, "support"))
        self.assertEqual(len(support["markers"]), len(MARKERS))
        self.assertEqual(validate_support(support), support)

    @unittest.skipUnless(os.name == "posix", "closed pipe simulation uses a POSIX pipe")
    def test_25_broken_pipe(self) -> None:
        read, write = os.pipe()
        os.close(read)
        try:
            proc = subprocess.run(CLI + ["html"], cwd=HERE, input=json.dumps(self.report).encode(),
                                  stdout=write, stderr=subprocess.PIPE, check=False, timeout=15)
        finally:
            os.close(write)
        self.assertEqual((proc.returncode, proc.stderr), (0, b""))


if __name__ == "__main__":
    unittest.main()
