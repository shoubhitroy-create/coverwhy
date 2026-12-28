"""Pinned native producer replay and hostile XML/diagnostic controls."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from coverwhy_changed_quality import compare_changed_quality
from coverwhy_quality import QualityError
from coverwhy_quality_extra_adapters import parse_more_saved_quality
from coverwhy_quality_java_js_adapters import parse_java_js_saved_quality
from coverwhy_quality_merge import QualityShard, merge_changed_quality

ROOT = Path(__file__).resolve().parent
FIX = ROOT / "examples/changed-quality-java-js"
NATIVE = (
    ("jshint.txt", "jshint-text", "jshint", "2.13.6", False, (2, 3)),
    ("jshint-checkstyle.xml", "jshint-checkstyle-xml", "jshint", "2.13.6", True, (2, 3)),
    ("cppcheck.xml", "cppcheck-xml", "cppcheck", "2.17.1", True, (2, 6)),
    ("pmd.xml", "pmd-xml", "pmd", "7.10.0", True, (3, 7)),
    ("spotbugs.xml", "spotbugs-xml", "spotbugs", "4.9.3", True, (3, 6)),
    ("spotbugs-messages.xml", "spotbugs-xml", "spotbugs", "4.9.3", True, (3, 6)),
)


class JavaJsQualityTests(unittest.TestCase):
    def test_native_formats_and_attested_gate(self):
        for artifact, fmt, producer, _, complete, lines in NATIVE:
            with self.subTest(artifact=artifact):
                report = parse_more_saved_quality((FIX / artifact).read_bytes(), fmt)
                self.assertEqual((report.producer, report.complete, report.inventory), (producer, complete, None))
                self.assertEqual(tuple(x.line for x in report.findings), lines)
                for budget, gate in ((0, "fail"), (1, "pass" if complete else "fail")):
                    result = compare_changed_quality(report, (FIX / (producer + ".patch")).read_bytes(),
                        source_root=FIX, analyzed_files=(FIX / (producer + "-manifest.json")).read_bytes(),
                        attest_complete_scope=True, max_changed_findings=budget)
                    self.assertEqual(result["counts"], {"changed": 1, "outside_changed_lines": 1, "outside_patch": 0, "unresolved": 0})
                    self.assertEqual(result["changed_quality_gate"]["status"], gate)
                    self.assertEqual(result["status"], "complete_attested" if complete else "inconclusive")
                    self.assertNotIn("neverRead", json.dumps(result))
                    self.assertNotIn("definitelyUndefined", json.dumps(result))
                    self.assertNotIn("SpotSample.first", json.dumps(result))
                result = compare_changed_quality(report, (FIX / (producer + ".patch")).read_bytes(),
                    source_root=FIX, max_changed_findings=1)
                self.assertEqual(result["changed_quality_gate"]["status"], "fail")

    def test_cli_single_and_duplicate_receipt_bound_union(self):
        for artifact, fmt, producer, version, complete, _ in NATIVE:
            with self.subTest(artifact=artifact):
                report_path = FIX / artifact
                patch = FIX / (producer + ".patch")
                manifest = FIX / (producer + "-manifest.json")
                payload = report_path.read_bytes()
                receipt = dict(report_sha256=sha256(payload).hexdigest(), format=fmt, producer_version=version,
                    configuration_sha256=sha256((producer + " native test controls").encode()).hexdigest(),
                    source_revision="a"*40, analyzed_files=json.loads(manifest.read_bytes()), scope_complete=True, report_root=None)
                shard = QualityShard(payload, receipt["report_sha256"], fmt, version, receipt["configuration_sha256"],
                    receipt["source_revision"], tuple(receipt["analyzed_files"]), True)
                merged = merge_changed_quality((shard, shard), patch.read_bytes(), source_root=FIX, max_changed_findings=1)
                self.assertEqual(merged["duplicate_observations"], 2)
                self.assertEqual(merged["changed_quality_gate"]["status"], "pass" if complete else "fail")
                single = subprocess.run([sys.executable, "-B", "-m", "coverwhy_changed_quality", str(report_path), str(patch),
                    "--format", fmt, "--source-root", str(FIX), "--analyzed-files", str(manifest), "--attest-complete-scope", "--max-changed-findings", "1"],
                    cwd=ROOT, capture_output=True, text=True)
                self.assertEqual(single.returncode, 0 if complete else 1, single.stderr)
                self.assertEqual(json.loads(single.stdout)["counts"]["changed"], 1)
                with tempfile.TemporaryDirectory() as temp:
                    path = Path(temp) / "receipts.json"
                    path.write_text(json.dumps([receipt, receipt]), encoding="utf-8")
                    base = [sys.executable, "-B", "-m", "coverwhy_quality_union_cli", str(report_path), str(report_path),
                        "--receipts", str(path), "--diff", str(patch), "--source-root", str(FIX), "--max-changed-findings", "1"]
                    for attest in (True, False):
                        command = base + (["--attest-receipts"] if attest else [])
                        proc = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
                        self.assertEqual(proc.returncode, 0 if complete and attest else 1, proc.stderr)
                        result = json.loads(proc.stdout)
                        self.assertEqual(result["duplicate_observations"], 2)
                        self.assertEqual(result["counts"]["changed"], 1)
                        self.assertEqual(result["attested_clean_changed_line_fraction"], [0, 1] if complete and attest else None)

    def test_native_jshint_aborted_syntax_incomplete_and_text_summary_mismatch(self):
        for artifact, fmt in (("jshint-syntax.txt", "jshint-text"), ("jshint-syntax.xml", "jshint-checkstyle-xml")):
            data = (FIX / artifact).read_bytes()
            report = parse_java_js_saved_quality(data, fmt)
            self.assertFalse(report.complete)
            self.assertEqual(len(report.findings), 5)
        text = (FIX / "jshint.txt").read_bytes()
        for corrupt in (text.replace(b"2 errors", b"1 error"), text.replace(b"\n\n", b"\n"), b"unrelated\n"+text,
                        text.replace(b"line 2, col 9", b"line 0, col 9")):
            with self.subTest(corrupt=corrupt), self.assertRaises(QualityError):
                parse_java_js_saved_quality(corrupt, "jshint-text")
        native = (FIX / "jshint-checkstyle.xml").read_bytes()
        with self.assertRaises(QualityError):
            parse_java_js_saved_quality(native.replace(b"warning", b"error"), "jshint-checkstyle-xml")

    def test_cppcheck_multilocation_is_unresolved_and_analysis_blockers_incomplete(self):
        data = (FIX / "cppcheck.xml").read_bytes()
        second = b'<location file="sources/sample.cpp" line="2" column="17"/>'
        raw = data.replace(b'<symbol>unused</symbol>', second+b'<symbol>unused</symbol>')
        report = parse_java_js_saved_quality(raw, "cppcheck-xml")
        self.assertFalse(report.complete)
        self.assertIsNone(report.findings[0].line)
        self.assertEqual(report.findings[0].source, ("", ""))
        for rule in (b"syntaxError", b"internalError", b"missingInclude"):
            self.assertFalse(parse_java_js_saved_quality(data.replace(b"unreadVariable", rule), "cppcheck-xml").complete)
        with self.assertRaises(QualityError):
            parse_java_js_saved_quality(data.replace(b'line="2"', b'line="9999999999"'), "cppcheck-xml")

    def test_pmd_processing_error_is_incomplete_and_range_conflict_is_rejected(self):
        data = (FIX / "pmd.xml").read_bytes()
        raw = data.replace(b"</pmd>", b'<error filename="other.java" msg="failure">private</error></pmd>')
        self.assertFalse(parse_java_js_saved_quality(raw, "pmd-xml").complete)
        for raw in (data.replace(b'endline="3"', b'endline="2"'), data.replace(b'priority="3"', b'priority="9"'),
                    data.replace(b'version="7.10.0"', b'version="6.55.0"')):
            with self.subTest(raw=raw), self.assertRaises(QualityError):
                parse_java_js_saved_quality(raw, "pmd-xml")

    def test_spotbugs_uses_direct_location_not_nested_class_or_library_and_rejects_old(self):
        data = (FIX / "spotbugs.xml").read_bytes()
        report = parse_java_js_saved_quality(data, "spotbugs-xml")
        self.assertEqual([f.source[1] for f in report.findings], ["SpotSample.java"]*2)
        self.assertEqual([f.line for f in report.findings], [3, 6])
        self.assertFalse(parse_java_js_saved_quality(data.replace(b'missingClasses="0"', b'missingClasses="1"'), "spotbugs-xml").complete)
        self.assertFalse(parse_java_js_saved_quality(data.replace(b'total_bugs="2"', b'total_bugs="1"', 1), "spotbugs-xml").complete)
        raw = data.replace(b'<Property name=', b'<SourceLine classname="SpotSample" start="4" end="4" sourcepath="SpotSample.java"/><Property name=', 1)
        report = parse_java_js_saved_quality(raw, "spotbugs-xml")
        self.assertFalse(report.complete)
        self.assertIsNone(report.findings[0].line)
        with self.assertRaises(QualityError):
            parse_java_js_saved_quality(data.replace(b'version="4.9.3"', b'version="3.0.1"'), "spotbugs-xml")

    def test_xml_entities_doctype_deep_nesting_and_other_dialects_rejected(self):
        for artifact, fmt, _, _, _, _ in NATIVE[1:]:
            data = (FIX / artifact).read_bytes()
            body = data.split(b"?>", 1)[1]
            for raw in (b'<!DOCTYPE x [<!ENTITY e SYSTEM "file:///tmp/private">]>'+body,
                        b'<?unsafe target?>'+body, b'<a>'*40 + b'</a>'*40, body[:-8]):
                with self.subTest(fmt=fmt, raw=raw[:42]), self.assertRaises(QualityError):
                    parse_java_js_saved_quality(raw, fmt)
        with self.assertRaises(QualityError):
            parse_java_js_saved_quality((FIX / "jshint-checkstyle.xml").read_bytes(), "cppcheck-xml")


if __name__ == "__main__":
    unittest.main()
