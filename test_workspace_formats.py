"""Workspace recognition tests against native artifacts and malformed siblings."""

import codecs
import unittest
from pathlib import Path
from unittest.mock import patch

from coverwhy_workspace.formats import identify


FIXTURES = Path(__file__).parent / "tests" / "fixtures"
CASE = b'<testsuite name="suite" tests="1"><testcase name="pass" classname="C"/></testsuite>'
GO = b"module/pkg/x.go:10.2,12.5 1 0\r\n"


class WorkspaceFormats(unittest.TestCase):
    def test_producer_signatures(self):
        # File origins and native summaries are recorded in each fixture README.
        expected = {
            "cobertura/producers/gocover-input.out": ("go", "statements", "count"),
            "v071/coveragepy-7.13.0-empty-module.json": ("coverage-py", "lines", ""),
            "lcov/jest.info": ("lcov", "lines", ""),
            "lcov/vitest.info": ("lcov", "lines", ""),
            "v071/node-22.24.0-test.info": ("lcov", "lines", ""),
            "cobertura/producers/coverlet-tests-a.xml": ("cobertura", "lines", ""),
            "cobertura/producers/java-cobertura.xml": ("cobertura", "lines", ""),
            "v071/pytest-cov-7.1.0-two-roots-head.xml": ("cobertura", "lines", ""),
            "junit/pytest.head.junit": ("junit", "tests", ""),
            "junit/vitest.head.junit": ("junit", "tests", ""),
            "junit/jest-junit.head.junit": ("junit", "tests", ""),
        }
        for name, result in expected.items():
            with self.subTest(name):
                self.assertEqual(identify((FIXTURES / name).read_bytes()), result)

    def test_go_modes_and_windows_newlines(self):
        for mode in ("atomic", "set", "count"):
            data = codecs.BOM_UTF8 + f"mode: {mode}\r\n".encode() + GO
            with self.subTest(mode):
                self.assertEqual(identify(data), ("go", "statements", mode))

    def test_native_newlines_bom_comments_and_unicode(self):
        text = (
            "# exporter\r\n\r\nTN:\r\nSF:C:\\repo\\résumé.js\r\nDA:1,0\r\nend_of_record"
        )
        self.assertEqual(identify(text.encode("utf-8-sig")), ("lcov", "lines", ""))
        self.assertEqual(
            identify(CASE.decode().encode("utf-16")), ("junit", "tests", "")
        )

    def test_reject_unrelated_empty_and_structurally_incomplete_reports(self):
        for data in (
            b"",
            b"  ",
            b"\x00\xff",
            b"SQLite format 3\0",
            b"mode: atomic\n",
            b"mode: unavailable\n" + GO,
            b"mode: set\nbroken\n",
            b"SF:abc\nDA:1,1",
            b"SF:abc\nDA:1,1\nLF:9\nend_of_record\n",
            b'{"name":"pkg","files":[],"scripts":{"test":"jest"}}',
            b'{"meta":{"format":3},"files":{"x":{"missing_lines":[]}}}',
            b'{"meta":{"format":3},"meta":{"format":3},"files":{}}',
            b"<project/>",
            b"<coverage><project/></coverage>",
            b"<testsuites/>",
            b'<TestRun xmlns="trx"/>',
            b"<report><package/></report>",
            CASE[:-2],
            CASE.replace(b'tests="1"', b'tests="2"'),
            (
                FIXTURES / "v071/coveragepy-7.17.0-two-roots-dropped.cobertura"
            ).read_bytes(),
        ):
            with self.subTest(prefix=data[:64]), self.assertRaises(ValueError):
                identify(data)

    def test_duplicate_da_cannot_make_declared_gap_a_current_report(self):
        from coverwhy_doctor import _single

        native = (FIXTURES / "lcov/dart/dart-run-a.info").read_bytes()
        control = native[native.index(b"SF:/work/shapes/lib/src/area.dart"):]
        honest = control.replace(b"DA:3,0\n", b"DA:3,0\nDA:1,0\n", 1)
        bad = control.replace(b"DA:3,0\n", b"DA:1,1\n", 1)
        self.assertEqual(identify(control), ("lcov", "lines", ""))
        self.assertEqual(identify(honest), ("lcov", "lines", ""))
        with self.assertRaises(ValueError):
            identify(bad)
        # The doctor can still display partial observed counts, but discovery
        # may not classify the incomplete report as a comparable current pair.
        result = _single(bad)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["signature"], ["lcov", "lines", None])
        self.assertEqual((result["metrics"]["covered"], result["metrics"]["measured"]), (4, 4))
        self.assertIn("Full-run coverage is unknown", result["headline"])

    def test_hostile_xml_and_json(self):
        for data in (
            b'<!DOCTYPE testsuite SYSTEM "file:///absent">' + CASE,
            b'<!DOCTYPE coverage [<!ENTITY e "expanded">]><coverage>&e;</coverage>',
            b'<!DOCTYPE testsuite [<!ENTITY e "expanded">]>' + CASE,
            b'<?xml version="1.0" encoding="utf-7"?>' + CASE,
            b"<testsuite>" * 40 + CASE + b"</testsuite>" * 40,
            b'{"x":' + b"[" * 3000 + b"]" * 3000 + b"}",
            b'{"x":' + b"1" * 100000 + b"}",
            b'{"meta":{"version":"1"},"files":{"SENSITIVE":false}}',
        ):
            with (
                self.subTest(prefix=data[:64]),
                self.assertRaises(ValueError) as caught,
            ):
                identify(data)
            self.assertNotIn("SENSITIVE", str(caught.exception))

    def test_metadata_only_and_no_file_access(self):
        payload = CASE.replace(
            b'classname="C"', b'file="/untrusted/injected::warning::"'
        )
        with (
            patch("builtins.open", side_effect=AssertionError),
            patch.object(Path, "open", side_effect=AssertionError),
        ):
            self.assertEqual(identify(payload), ("junit", "tests", ""))
