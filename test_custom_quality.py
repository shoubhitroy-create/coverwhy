"""Neutral custom checker interchange, explicit scope, and hostile input guards."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from coverwhy_changed_quality import compare_changed_quality, render_quality_output
from coverwhy_custom_quality import (
    COORDINATES, ERROR, FORMAT, SCHEMA, canonical_custom_path, decode_custom_quality,
    parse_custom_quality,
)
from coverwhy_quality import MAX_BYTES, QualityError

PATCH = (b"diff --git a/src.py b/src.py\n--- a/src.py\n+++ b/src.py\n"
         b"@@ -1,2 +1,3 @@\n a = 1\n+b = 2\n c = 3\n")


def finding(**overrides):
    item = {"path": "src.py", "line": 2, "column": 1, "end_line": None,
            "end_column": None, "code": "T001", "severity": "warning",
            "message": "private checker message"}
    item.update(overrides)
    return item


def report(**overrides):
    data = {"schema": SCHEMA, "coordinate_system": COORDINATES,
            "tool": {"id": "acme.example-checker", "version": "4.2"},
            "source_revision": "a"*40, "configuration_sha256": "b"*64,
            "scope": {"complete": True, "analyzed_files": ["src.py", "other.py"]},
            "findings": [finding()]}
    data.update(overrides)
    return data


def payload(data):
    return json.dumps(data, ensure_ascii=True).encode()


class CustomQualityTests(unittest.TestCase):
    def reject(self, data):
        with self.assertRaisesRegex(QualityError, "^" + ERROR.replace(".", r"\.") + "$"):
            parse_custom_quality(payload(data) if not isinstance(data, bytes) else data)

    def test_valid_neutral_metadata_and_exact_identity(self):
        decoded = decode_custom_quality(payload(report(findings=[
            finding(), finding(path="other.py", line=4, column=None, code=None,
                               severity="info", message="private\nmessage"),
        ])))
        self.assertEqual(decoded.source_revision, "a"*40)
        self.assertEqual(decoded.configuration_sha256, "b"*64)
        parsed = decoded.report
        self.assertEqual(parsed.format, FORMAT)
        self.assertEqual(parsed.producer, "custom:acme.example-checker")
        self.assertEqual(parsed.version, "4.2")
        self.assertTrue(parsed.complete)
        self.assertEqual(parsed.inventory, frozenset({("", "src.py"), ("", "other.py")}))
        self.assertEqual(parsed.findings[0].identity, (("", "src.py"), "T001", 2, 1))
        self.assertEqual(parsed.findings[1].message, ("private\nmessage",))

    def test_advisory_mapping_without_inventory_or_digests_is_incomplete(self):
        parsed = parse_custom_quality(payload(report(source_revision=None, configuration_sha256=None,
            scope={"complete": False, "analyzed_files": None})))
        self.assertFalse(parsed.complete)
        self.assertIsNone(parsed.inventory)
        self.assertEqual(len(parsed.findings), 1)

    def test_complete_scope_requires_exact_provenance_and_inventory(self):
        for item in (report(source_revision=None), report(configuration_sha256=None),
                     report(scope={"complete": True, "analyzed_files": None}),
                     report(source_revision="A"*40), report(configuration_sha256="b"*63),
                     report(scope={"complete": 1, "analyzed_files": ["src.py"]}),
                     report(scope={"complete": True, "analyzed_files": ["other.py"]})):
            with self.subTest(item=item):
                self.reject(item)

    def test_unknown_missing_duplicate_fields_and_nonfinite_rejected(self):
        for field in report():
            item = report()
            del item[field]
            self.reject(item)
        for parent, key in (("tool", "command"), ("scope", "expected_count")):
            item = report()
            item[parent][key] = "secret"
            self.reject(item)
        self.reject(report(extra="secret"))
        self.reject(report(schema="coverwhy-custom-diagnostics-v2"))
        self.reject(report(coordinate_system="zero-based"))
        for field in finding():
            item = report()
            del item["findings"][0][field]
            self.reject(item)
        self.reject(payload(report()).replace(b'"message": "private checker message"',
                                               b'"message": "secret", "message": "again"'))
        self.reject(payload(report()).replace(b'"line": 2', b'"line": NaN'))
        self.reject(b'['*70 + b'0' + b']'*70)
        self.reject(b' '* (MAX_BYTES + 1))

    def test_inert_fields_and_bounded_source_identity(self):
        for path in ("/tmp/src.py", "C:/src.py", "file:///src.py", "//host/share/a",
                     "foo/../src.py", "./src.py", "foo//src.py", "foo\\src.py",
                     "src.py:stream", "src.py ", "dir./source", "CON.txt", "NUL", "COM1.py", "CONIN$", "LPT2 .txt",
                     "abc\x00def.py", "abc\u202edef.py", "a/*"):
            with self.subTest(path=path):
                self.reject(report(scope={"complete": True, "analyzed_files": [path]},
                                   findings=[finding(path=path)]))
        # Literal percent-encoding never decodes/changes identity.
        self.assertEqual(canonical_custom_path("src/%2e%2e/x.py"), "src/%2e%2e/x.py")
        for inventory in (["src.py", "SRC.py"], ["é.py", "e\u0301.py"], ["src.py", "src.py"],
                          ["Foo/a.py", "foo/b.py"], ["src.py", "src.py/sub"], ["a/b.py", "a"]):
            self.reject(report(scope={"complete": True, "analyzed_files": inventory}, findings=[]))
        self.reject(report(tool={"id": "external:command", "version": "1"}))
        self.reject(report(tool={"id": "a"*129, "version": "1"}))
        self.reject(report(tool={"id": "safe", "version": "a"*257}))
        # Pure parse must not open a file or start a process; tool is a label.
        with patch("builtins.open") as opened, patch("subprocess.Popen") as ran:
            parsed = parse_custom_quality(payload(report(tool={"id": "pytest", "version": "do-not-run"})))
            self.assertTrue(parsed.complete)
            opened.assert_not_called()
            ran.assert_not_called()

    def test_invalid_range_coordinate_severity_and_message_reject(self):
        for fields in ({"line": True}, {"line": 0}, {"line": 2.0}, {"line": 2147483648},
                       {"line": None}, {"line": 4, "end_line": 2},
                       {"end_column": 4}, {"end_line": 2, "column": 4, "end_column": 1},
                       {"severity": "fatal"}, {"message": "x"*16385}, {"code": "\x00"}):
            with self.subTest(fields=fields):
                self.reject(report(findings=[finding(**fields)]))

    def test_missing_line_and_duplicate_identity_preserve_findings_but_no_complete_scope(self):
        missing = parse_custom_quality(payload(report(findings=[finding(line=None, column=None)])))
        self.assertFalse(missing.complete)
        self.assertIsNone(missing.findings[0].line)
        duplicate = parse_custom_quality(payload(report(findings=[finding(), finding(message="other")])))
        self.assertFalse(duplicate.complete)
        self.assertEqual(len(duplicate.findings), 2)

    def test_exact_changed_line_scope_gate_with_attestation_and_privacy(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            (root/"src.py").write_text("a = 1\nb = 2\nc = 3\n", encoding="utf-8")
            observed = parse_custom_quality(payload(report()))
            gate = compare_changed_quality(observed, PATCH, source_root=root,
                     attest_complete_scope=True, max_changed_findings=0, show_identifiers=True)
            self.assertEqual(gate["counts"]["changed"], 1)
            self.assertEqual(gate["changed_quality_gate"]["status"], "fail")
            self.assertNotIn("private checker message", render_quality_output(gate, "json"))
            clean = parse_custom_quality(payload(report(findings=[])))
            for attest, expected in ((False, "fail"), (True, "pass")):
                with self.subTest(attest=attest):
                    result = compare_changed_quality(clean, PATCH, source_root=root,
                             attest_complete_scope=attest, max_changed_findings=0)
                    self.assertEqual(result["changed_quality_gate"]["status"], expected)
            advisory = parse_custom_quality(payload(report(findings=[], source_revision=None,
                configuration_sha256=None, scope={"complete": False, "analyzed_files": ["src.py"]})))
            result = compare_changed_quality(advisory, PATCH, source_root=root,
                         attest_complete_scope=True, max_changed_findings=0)
            self.assertEqual(result["changed_quality_gate"]["status"], "fail")
            missing = parse_custom_quality(payload(report(findings=[], scope={
                "complete": True, "analyzed_files": ["other.py"]})))
            result = compare_changed_quality(missing, PATCH, source_root=root, attest_complete_scope=True,
                     analyzed_files=payload(["src.py"]), max_changed_findings=0)
            self.assertEqual(result["changed_quality_gate"]["status"], "fail")
