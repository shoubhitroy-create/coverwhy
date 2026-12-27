"""Saved actual native producer evidence and hostile-report regression tests."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from coverwhy_changed_quality import compare_changed_quality
from coverwhy_quality import QualityError
from coverwhy_quality_adapters import parse_saved_quality

ROOT = Path(__file__).resolve().parent / "examples" / "changed-quality-adapters"


class NativeAdaptersTests(unittest.TestCase):
    def test_exact_real_producer_counts_and_gates(self):
        for fmt, name, changed, other in (
            ("pycodestyle", "pycodestyle.txt", 1, 2),
            ("pyflakes", "pyflakes.txt", 1, 1),
            ("flake8", "flake8.txt", 2, 3),
            ("pylint-json", "pylint.json", 1, 2),
            ("checkstyle-xml", "checkstyle.xml", 1, 2),
            ("checkstyle-text", "checkstyle.txt", 1, 2),
            ("pylint-json2", "pylint-json2.json", 1, 2),
            ("pylint-text", "pylint-parseable.txt", 1, 2),
            ("clang-format", "clang-format.txt", 1, 2),
        ):
            with self.subTest(fmt=fmt):
                java = fmt.startswith("checkstyle")
                clang = fmt == "clang-format"
                report = parse_saved_quality((ROOT / name).read_bytes(), fmt)
                patch = (ROOT / ("java.patch" if java else "clang.patch" if clang else "python.patch")).read_bytes()
                options = dict(source_root=ROOT, report_root="/tmp/cw-quality-adapter-native/project" if java else None,
                    analyzed_files=b'["Example.java"]' if java else b'["tiny.cpp"]' if clang else b'["x.py"]',
                    attest_complete_scope=True)
                result = compare_changed_quality(report, patch, **options, max_changed_findings=changed)
                self.assertEqual(result["counts"], {"changed": changed, "outside_changed_lines": other, "unresolved": 0, "outside_patch": 0})
                self.assertEqual(result["status"], "complete_attested")
                self.assertEqual(result["changed_quality_gate"]["status"], "pass")
                self.assertEqual(result["attested_clean_changed_line_fraction"], [0, 1])
                failed = compare_changed_quality(report, patch, **options, max_changed_findings=0)
                self.assertEqual(failed["changed_quality_gate"]["status"], "fail")
                self.assertNotIn("missing_new", json.dumps(result))
                self.assertNotIn("x.py", json.dumps(result))
                options["attest_complete_scope"] = False
                self.assertEqual(compare_changed_quality(report, patch, **options, max_changed_findings=changed)["changed_quality_gate"]["status"], "fail")

    def test_standalone_cli_dispatch_with_real_producer_reports(self):
        with tempfile.TemporaryDirectory() as folder:
            scope = Path(folder) / "scope.json"
            for fmt, name, count in (
                ("pycodestyle", "pycodestyle.txt", 1),
                ("pyflakes", "pyflakes.txt", 1),
                ("flake8", "flake8.txt", 2),
                ("pylint-json", "pylint.json", 1),
                ("checkstyle-xml", "checkstyle.xml", 1),
                ("checkstyle-text", "checkstyle.txt", 1),
                ("pylint-json2", "pylint-json2.json", 1),
                ("pylint-text", "pylint-parseable.txt", 1),
                ("clang-format", "clang-format.txt", 1),
            ):
                with self.subTest(fmt=fmt):
                    java = fmt.startswith("checkstyle")
                    clang = fmt == "clang-format"
                    scope.write_bytes(b'["Example.java"]' if java else b'["tiny.cpp"]' if clang else b'["x.py"]')
                    command = [sys.executable, "-m", "coverwhy_changed_quality", str(ROOT/name),
                               str(ROOT/("java.patch" if java else "clang.patch" if clang else "python.patch")), "--format", fmt,
                               "--source-root", str(ROOT), "--analyzed-files", str(scope),
                               "--attest-complete-scope", "--max-changed-findings"]
                    if java:
                        command[3:3] = ["--report-root", "/tmp/cw-quality-adapter-native/project"]
                    for budget, expected in ((count, 0), (0, 1)):
                        run = subprocess.run(command+[str(budget)], cwd=ROOT.parents[1], capture_output=True, check=False)
                        self.assertEqual(run.returncode, expected, run.stderr)
                        self.assertEqual(json.loads(run.stdout)["counts"]["changed"], count)

    def test_pyflakes_no_rule_and_pylint_zero_based_column(self):
        pyflakes = parse_saved_quality((ROOT / "pyflakes.txt").read_bytes(), "pyflakes")
        self.assertIsNone(pyflakes.findings[0].rule)
        self.assertEqual(pyflakes.findings[0].column, 3)
        pylint = parse_saved_quality((ROOT / "pylint.json").read_bytes(), "pylint-json")
        self.assertEqual((pylint.findings[0].rule, pylint.findings[0].column, pylint.findings[0].level), ("C0103", 1, "note"))
        self.assertEqual((pylint.findings[1].line, pylint.findings[1].column, pylint.findings[1].end_column), (2, 3, 14))

    def test_text_rejects_malformed_ambiguous_or_partial_output(self):
        for data in (b"x.py:2:0: E225 foo", b"x.py:2:1: E225 foo:4:1: bar",
                     b"x.py:2:1: E225 foo\nsyntax error", b"x.py:2:1: E225 foo\n\n",
                     b"x.py:2:1: foo", b"\xff", b"x:2:1: x:2:1: E225 foo", b"x.py:9999999999:2: E225 foo"):
            with self.subTest(data=data), self.assertRaises(QualityError):
                parse_saved_quality(data, "flake8")
        report = parse_saved_quality(b"C:\\repo\\x.py:2:1: E225 foo\r\n", "flake8")
        self.assertEqual(report.findings[0].source, ("", r"C:\repo\x.py"))
        self.assertFalse(parse_saved_quality(b"x.py:2:1: E999 syntax error", "flake8").complete)

    def test_empty_native_output_not_clean_without_explicit_scope(self):
        report = parse_saved_quality(b"", "pycodestyle")
        result = compare_changed_quality(report, (ROOT / "python.patch").read_bytes(), source_root=ROOT, max_changed_findings=0)
        self.assertEqual(result["status"], "inconclusive")
        self.assertEqual(result["changed_quality_gate"]["status"], "fail")

    def test_pylint_fatal_and_unknown_location_fail_closed(self):
        row = json.loads((ROOT / "pylint.json").read_bytes())[0]
        row.update(type="fatal", **{"message-id": "F0001"}, line=0, column=0, endLine=None, endColumn=None)
        report = parse_saved_quality(json.dumps([row]).encode(), "pylint-json")
        self.assertFalse(report.complete)
        self.assertIsNone(report.findings[0].line)
        row["type"] = "warning"
        with self.assertRaises(QualityError):
            parse_saved_quality(json.dumps([row]).encode(), "pylint-json")

    def test_checkstyle_clean_file_inventory_and_invalid_xml(self):
        report = parse_saved_quality(b'<checkstyle version="10.21.4"><file name="x.py"/></checkstyle>', "checkstyle-xml")
        self.assertEqual(report.inventory, frozenset({("", "x.py")}))
        for data in (
            b'<!DOCTYPE checkstyle [<!ENTITY exploit SYSTEM "file:///etc/passwd">]><checkstyle version="1"/>',
            b'<checkstyle version="1"><file name="a"/><file name="a"/></checkstyle>',
            b'<checkstyle version="1"><file name="a"><unexpected/></file></checkstyle>',
            b'<checkstyle version="1"><file name="a"><error line="1" severity="bogus" message="a" source="b"/></file></checkstyle>',
            b'<checkstyle version="1"><file name="a"><error line="1" severity="error" message="a" source="b"><nested/></error></file></checkstyle>',
            b'<checkstyle version="1"><file name="a">not evidence</file></checkstyle>',
            b'<checkstyle version="1"><file name="a"><error line="2" severity="error" message="a" source="b"/></file>',
        ):
            with self.subTest(data=data), self.assertRaises(QualityError):
                parse_saved_quality(data, "checkstyle-xml")

    def test_xml_duplicate_location_remains_ambiguous_and_scope_intersection(self):
        finding = b'<error line="2" severity="error" message="a" source="b"/>'
        report = parse_saved_quality(b'<checkstyle version="1"><file name="x.py">'+finding+finding+b'</file></checkstyle>', "checkstyle-xml")
        result = compare_changed_quality(report, (ROOT/"python.patch").read_bytes(), source_root=ROOT, attest_complete_scope=True, max_changed_findings=5)
        self.assertEqual(result["counts"]["unresolved"], 2)
        self.assertEqual(result["changed_quality_gate"]["status"], "fail")
        unlisted = parse_saved_quality(b'<checkstyle version="1"><file name="other.py"/></checkstyle>', "checkstyle-xml")
        result = compare_changed_quality(unlisted, (ROOT/"python.patch").read_bytes(), source_root=ROOT, attest_complete_scope=True, analyzed_files=b'["x.py"]', max_changed_findings=5)
        self.assertEqual(result["changed_files_without_scope_evidence"], 1)
        self.assertEqual(result["changed_quality_gate"]["status"], "fail")

    def test_additional_formats_reject_corruption(self):
        native = json.loads((ROOT / "pylint-json2.json").read_bytes())
        native["statistics"]["messageTypeCount"]["error"] = 1
        with self.assertRaises(QualityError):
            parse_saved_quality(json.dumps(native).encode(), "pylint-json2")
        native["statistics"]["messageTypeCount"]["error"] = 2
        native["messages"][1]["absolutePath"] = "/wrong/y.py"
        with self.assertRaises(QualityError):
            parse_saved_quality(json.dumps(native).encode(), "pylint-json2")
        for fmt, data in (
            ("clang-format", b"tiny.cpp:1:8: error: code should be clang-formatted [-Wclang-format-violations]\nint a =1;\n"),
            ("clang-format", b"tiny.cpp:1:8: error: code should be clang-formatted [-Wclang-format-violations]\nint a =1;\nanything\n"),
            ("clang-format", b"error: incomplete format\n"),
            ("checkstyle-text", b"Starting audit...\n[ERROR] x.py:1:2: error [Rule]\n"),
            ("checkstyle-text", b"Starting audit...\nunknown internal error\nAudit done.\n"),
            ("pylint-text", b"************* Module x\n"),
            ("pylint-text", b"x.py:1: [E0602(undefined-variable), ] undefined\n"),
        ):
            with self.subTest(fmt=fmt, data=data), self.assertRaises(QualityError):
                parse_saved_quality(data, fmt)

    def test_clang_excerpt_not_emitted_even_with_identifiers(self):
        report = parse_saved_quality((ROOT / "clang-format.txt").read_bytes(), "clang-format")
        result = compare_changed_quality(report, (ROOT/"clang.patch").read_bytes(), source_root=ROOT,
            attest_complete_scope=True, analyzed_files=b'["tiny.cpp"]', show_identifiers=True)
        self.assertNotIn("int b =2", json.dumps(result))
        self.assertEqual(result["rows"][1]["rule"], "-Wclang-format-violations")


    def test_checkstyle_native_warning_without_column(self):
        report = parse_saved_quality((ROOT/"checkstyle-line.txt").read_bytes(), "checkstyle-text")
        self.assertEqual(len(report.findings), 4)
        self.assertTrue(all(f.level == "warning" and f.column is None for f in report.findings))
        result = compare_changed_quality(report, (ROOT/"java.patch").read_bytes(), source_root=ROOT,
            report_root="/tmp/cw-quality-adapter-native/project", attest_complete_scope=True, analyzed_files=b'["Example.java"]')
        self.assertEqual(result["counts"]["changed"], 1)
        self.assertEqual(result["counts"]["outside_changed_lines"], 3)
