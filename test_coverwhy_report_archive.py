"""Real source entrypoint and hostile ZIP boundary tests, using only local evidence."""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile

from coverwhy_doctor import _single
from coverwhy_report_archive import (
    ARCHIVE_ERROR, MAX_MEMBERS, ReportArchiveError, _inspect_bytes, inspect_archive,
)

ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / "tests" / "fixtures"
GO = b"mode: set\nprivate_code.go:1.1,2.1 3 1\nprivate_code.go:3.1,4.1 2 0\n"
JUNIT = (b'<testsuite name="INTERNALCANARY" tests="2" skipped="1" failures="0" errors="0">'
         b'<testcase classname="INTERNALCANARY" name="INTERNALCANARY" file="INTERNALCANARY.py"/>'
         b'<testcase name="skip"><skipped message="INTERNALCANARY"/></testcase></testsuite>')
CANARY = "INTERNALCANARY"


class NonSeekable(io.BytesIO):
    def seek(self, *args, **kwargs):
        raise OSError("stream cannot seek")


def make_zip(entries, *, method=zipfile.ZIP_DEFLATED, streaming=False):
    stream = NonSeekable() if streaming else io.BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)  # intentionally duplicated fixtures
        with zipfile.ZipFile(stream, "w", compression=method) as archive:
            for name, data in entries:
                archive.writestr(name, data)
    return stream.getvalue()


def fixed_error(test, payload):
    with test.assertRaises(ReportArchiveError) as raised:
        # Use real public file API below; avoid depending on private exception
        # translation details for malformed in-memory internals.
        test.path.write_bytes(payload)
        inspect_archive(str(test.path))
    test.assertEqual(str(raised.exception), ARCHIVE_ERROR)
    test.assertNotIn(CANARY, str(raised.exception))


class ReportArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="report-zip-")
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.path = self.directory / f"{CANARY}.zip"

    def inspect(self, payload):
        self.path.write_bytes(payload)
        return inspect_archive(str(self.path))

    def cli(self, *args):
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "cp1252:strict"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return subprocess.run([sys.executable, "-B", "-m", "coverwhy_report_archive", *args],
                              cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)

    def test_native_saved_reports_and_direct_engine_parity(self):
        # Actual Go, coverage.py, Node and pytest-cov producer exports from
        # frozen fixtures; see each fixture README for provenance/native sums.
        native = [
            ("cobertura/producers/gocover-input.out", "go", None),
            ("v071/coveragepy-7.13.0-empty-module.json", "coverage-py", (4, 4)),
            ("v071/node-22.24.0-test.info", "lcov", (20, 27)),
            ("v071/pytest-cov-7.1.0-two-roots-head.xml", "cobertura", (17, 23)),
            ("junit/pytest.head.junit", "junit", None),
            ("lcov/jest.info", "lcov", None),
            ("junit/jest-junit.head.junit", "junit", None),
        ]
        entries = [("jobs/", b"")]
        for i, (name, _, _) in enumerate(native):
            entries.append((f"jobs/{CANARY}-{i}.data", (FIXTURES / name).read_bytes()))
        entries.append(("readme.txt", b"Not a report\n"))
        payload = make_zip(entries)
        sentinel = self.directory / "untouched.txt"
        sentinel.write_bytes(b"do not change")
        result = self.inspect(payload)
        self.assertEqual(result["status"], "observations_only")
        self.assertEqual(result["summary"], {"current": len(native), "partial": 0, "unusable": 0,
                                             "not_recognized": 1, "regular_members": len(native) + 1, "directories": 1})
        self.assertFalse(result["combined_or_paired"])
        self.assertFalse(result["scope_confirmed_by_user"])
        for i, ((name, fmt, expected), member) in enumerate(zip(native, result["members"]), 1):
            with self.subTest(fmt=fmt, name=name):
                direct = _single((FIXTURES / name).read_bytes())
                self.assertEqual(member["slot"], i)
                self.assertEqual(member["format"], fmt)
                self.assertEqual(member["status"], direct["status"])
                for key, value in direct["metrics"].items():
                    self.assertEqual(member["metrics"][key], value)
                if expected:
                    self.assertEqual((member["metrics"]["covered"], member["metrics"]["measured"]), expected)
        self.assertEqual(result["members"][4]["metrics"]["outcomes"],
                         {"passed": 3, "failure": 1, "error": 0, "skipped": 1, "unknown": 0})
        for args in (("inspect", str(self.path), "--json"), ("inspect", str(self.path))):
            proc = self.cli(*args)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stderr, b"")
            output = proc.stdout.decode("ascii")
            self.assertNotIn(CANARY, output)
            self.assertNotIn("test_shop", output)
            if "--json" in args:
                self.assertEqual(json.loads(output), result)
            else:
                self.assertIn("20 of 27", output)
                self.assertIn("5 records, 3 passed, 1 failing or errored, 1 skipped", output)
                self.assertIn("not combined or paired", output)
        self.assertEqual(self.path.read_bytes(), payload)
        self.assertEqual(sentinel.read_bytes(), b"do not change")
        self.assertEqual(set(p.name for p in self.directory.iterdir()), {self.path.name, sentinel.name})

    def test_duplicate_report_bytes_are_not_unique_run_or_summed(self):
        result = self.inspect(make_zip([("run-a/report", GO), ("run-b/report", GO), ("test.xml", JUNIT)]))
        self.assertEqual(result["summary"]["current"], 3)
        self.assertEqual(result["members"][0]["metrics"], result["members"][1]["metrics"])
        self.assertEqual(result["members"][0]["metrics"]["measured"], 5)
        self.assertNotIn("total_coverage", result)
        self.assertFalse(result["combined_or_paired"])
        self.assertNotIn(CANARY, json.dumps(result))

    def test_conventional_report_names_are_candidates_even_when_unavailable(self):
        entries = [("valid/coverage.coverprofile", GO), ("empty.COVERPROFILE", b""),
                   ("missing/coverprofile", b"job aborted"),
                   ("missing/coverage", b""), ("failed/coverage.txt", b"no data"),
                   ("failed/cover.txt", b""), ("missing/lcov", b""),
                   ("note.txt", b"notes"), ("NOTES", b"job metadata")]
        report = self.inspect(make_zip(entries))
        self.assertEqual(report["status"], "needs_evidence")
        self.assertEqual([row["status"] for row in report["members"]],
                         ["current"] + ["unusable"] * 6 + ["not_recognized"] * 2)
        self.assertEqual(report["members"][0]["format"], "go")
        self.assertEqual(report["summary"]["unusable"], 6)
        self.assertNotIn("coverage.coverprofile", json.dumps(report))

    def test_missing_partial_unsupported_and_malformed_reports_are_visible(self):
        partial = JUNIT.replace(b'tests="2"', b'tests="3"')
        native_partial = (FIXTURES / "v071" / "coveragepy-7.17.0-two-roots-dropped.cobertura").read_bytes()
        result = self.inspect(make_zip([
            ("coverage.json", b"{}"), ("partial-tests.xml", partial),
            ("incomplete.cobertura", native_partial), ("broken.info", b"SF:abc\nDA:1,1"),
            ("empty.junit", b""), ("unknown.bin", b"not report"), ("working.out", GO),
        ]))
        self.assertEqual(result["status"], "needs_evidence")
        self.assertEqual([m["status"] for m in result["members"]],
                         ["unusable", "partial", "partial", "unusable", "unusable", "not_recognized", "current"])
        self.assertGreater(result["members"][1]["metrics"]["summary_mismatches"], 0)
        self.assertEqual(result["members"][1]["metrics"]["outcomes"]["skipped"], 1)
        self.assertIn("partial", " ".join(result["members"][2]["review_reasons"]))
        self.assertNotIn(CANARY, json.dumps(result))
        proc = self.cli("inspect", str(self.path))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn(b"More evidence is needed", proc.stdout)

    def test_junit_unknown_and_duplicate_counts_are_not_clean_test_passes(self):
        xml = (b'<testsuite tests="3"><testcase name="a"><failure/></testcase>'
               b'<testcase name="a"/><testcase name="b"><flakyFailure/></testcase></testsuite>')
        row = self.inspect(make_zip([("junit.xml", xml)]))["members"][0]
        self.assertEqual(row["metrics"]["records"], 3)
        self.assertEqual(row["metrics"]["duplicate_identities"], 1)
        self.assertTrue(row["metrics"]["retry_marked_records"] or row["metrics"]["outcomes"]["unknown"])
        self.assertTrue(any("Duplicate" in reason for reason in row["review_reasons"]))

    def test_large_go_counts_keep_exact_interoperable_json_projection(self):
        boundary = b"mode: set\nmodule/a.go:1.1,2.1 9007199254740991 1\n"
        large = (b"mode: set\nmodule/a.go:1.1,2.1 9007199254740992 1\n"
                 b"module/a.go:3.1,4.1 1 0\n")
        result = self.inspect(make_zip([("boundary.out", boundary), ("large.out", large), ("normal.out", GO)]))
        edge, big, normal = [row["metrics"] for row in result["members"]]
        self.assertEqual(edge["covered"], 9007199254740991)
        self.assertIs(type(edge["covered"]), int)
        self.assertEqual((big["covered"], big["measured"]), ("9007199254740992", "9007199254740993"))
        self.assertEqual((normal["covered"], normal["measured"]), (3, 5))
        direct = _single(large)["metrics"]
        self.assertEqual(int(big["covered"]), direct["covered"])
        self.assertEqual(int(big["measured"]), direct["measured"])
        proc = self.cli("inspect", str(self.path), "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), result)
        text = self.cli("inspect", str(self.path))
        self.assertEqual(text.returncode, 0, text.stderr)
        self.assertIn(b"9007199254740992 of 9007199254740993 measured", text.stdout)

    def test_empty_archive_and_directories_do_not_prove_success(self):
        for entries in ([], [("results/", b"")], [("notes.txt", b"No supported saved report")]):
            with self.subTest(entries=entries):
                result = self.inspect(make_zip(entries))
                self.assertEqual(result["status"], "needs_evidence")
                self.assertEqual(result["summary"]["current"], 0)

    def test_streaming_descriptor_and_stored_and_native_metadata(self):
        for method in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            for streaming in (False, True):
                info = zipfile.ZipInfo("results/test.xml")
                info.compress_type = method
                info.extra = (struct.pack("<HHBI", 0x5455, 5, 1, 123)
                              + struct.pack("<HHBBBBB", 0x7875, 5, 1, 1, 42, 1, 42)
                              + struct.pack("<HH", 0x000A, 32) + b"\0" * 4
                              + struct.pack("<HH", 1, 24) + b"\0" * 24)
                with self.subTest(method=method, streaming=streaming):
                    result = self.inspect(make_zip([(info, JUNIT)], method=method, streaming=streaming))
                    self.assertEqual(result["summary"]["current"], 1)

    def test_slot_order_is_local_header_order_not_central_listing_order(self):
        payload = make_zip([("first.xml", JUNIT), ("second.out", GO)])
        start = payload.find(b"PK\x01\x02")
        middle = payload.find(b"PK\x01\x02", start + 4)
        end = payload.find(b"PK\x05\x06", middle + 4)
        self.assertTrue(0 < start < middle < end)
        reversed_cd = payload[:start] + payload[middle:end] + payload[start:middle] + payload[end:]
        result = self.inspect(reversed_cd)
        self.assertEqual([(r["slot"], r["format"]) for r in result["members"]], [(1, "junit"), (2, "go")])

    def test_no_extra_file_access_after_explicit_byte_snapshot(self):
        payload = make_zip([("report.xml", JUNIT), ("coverage", GO)])
        with patch("builtins.open", side_effect=AssertionError("extra file read")), \
                patch.object(Path, "open", side_effect=AssertionError("extra file read")), \
                patch("os.open", side_effect=AssertionError("extra file read")), \
                patch.object(zipfile.ZipFile, "extract", side_effect=AssertionError("extraction")), \
                patch.object(zipfile.ZipFile, "extractall", side_effect=AssertionError("extraction")):
            result = _inspect_bytes(payload)
        self.assertEqual(result["summary"]["current"], 2)

    def test_private_and_unsafe_names_rejected_before_parsing(self):
        for name in ("../outside.xml", "/absolute.xml", "C:/x.xml", "a/../x.xml", "a//x.xml",
                     "foo/NUL.xml", "a. /x.xml", "a//", ".env", "folder/.ssh/test.xml", "private.pem",
                     "api_key.json", "foo/secret.json", "a/./b", "a/\u202eb.xml"):
            with self.subTest(name=name):
                fixed_error(self, make_zip([(name, JUNIT)]))
        # Windows zipfile writers normalize backslashes. Patch the actual raw
        # local and central names, preserving length, so the adversarial test
        # really contains the intended byte on every host.
        original = make_zip([("a/b.xml", JUNIT)])
        self.assertEqual(original.count(b"a/b.xml"), 2)
        raw = original.replace(b"a/b.xml", b"a\\b.xml")
        self.assertEqual(raw.count(b"a\\b.xml"), 2)
        fixed_error(self, raw)
        fixed_error(self, original.replace(b"a/b.xml", b"a\0b.xml"))

    def test_duplicate_and_alias_prefixes_rejected(self):
        for names in (("a.xml", "a.xml"), ("A.xml", "a.xml"), ("A/test.xml", "a/coverage.json"),
                      ("é/test.xml", "e\u0301/coverage.json"), ("a", "a/b.xml"), ("a/", "a")):
            with self.subTest(names=names):
                fixed_error(self, make_zip([(name, b"" if name.endswith("/") else JUNIT) for name in names]))

    def test_link_special_attributes_and_unsupported_extras_rejected(self):
        for mode in (stat.S_IFLNK, stat.S_IFIFO, stat.S_IFCHR, stat.S_IFBLK, stat.S_IFSOCK):
            with self.subTest(mode=mode):
                info = zipfile.ZipInfo("special.xml")
                info.create_system = 3
                info.external_attr = (mode | 0o644) << 16
                fixed_error(self, make_zip([(info, b"target")]))
        for attributes in (0x400, 0x08, 0x40):
            info = zipfile.ZipInfo("reparse.xml")
            info.external_attr = attributes
            fixed_error(self, make_zip([(info, JUNIT)]))
        for extra in (struct.pack("<HH", 0x7075, 0), struct.pack("<HH", 0x000D, 0),
                      struct.pack("<HHB", 0x5455, 1, 1), struct.pack("<HH", 0x7875, 7) + b"\x01"):
            with self.subTest(extra=extra):
                info = zipfile.ZipInfo("test.xml")
                info.extra = extra
                fixed_error(self, make_zip([(info, JUNIT)]))

    def test_nested_archive_payloads_and_names_rejected_without_recursion(self):
        for name, data in (("inner.zip", b"anything"), ("inner.blob", make_zip([("test.xml", JUNIT)])),
                           ("not-a-zip.bin", b"\x1f\x8bmore"), ("tar.bin", b"\0" * 257 + b"ustar\0"),
                           ("compressed.tar.gz", b"opaque")):
            with self.subTest(name=name):
                fixed_error(self, make_zip([("good.xml", JUNIT), (name, data)]))

    def test_crc_on_unrecognized_member_and_descriptor_tamper(self):
        marker = b"ARBITRARY-NONREPORT-MARKER"
        payload = make_zip([("report.xml", JUNIT), ("readme.txt", marker)], method=zipfile.ZIP_STORED)
        self.assertEqual(payload.count(marker), 1)
        fixed_error(self, payload.replace(marker, b"X" + marker[1:]))
        streamed = make_zip([("test.xml", JUNIT)], streaming=True)
        descriptor = streamed.find(b"PK\x07\x08")
        self.assertGreater(descriptor, 0)
        altered = bytearray(streamed)
        altered[descriptor + 4] ^= 1
        fixed_error(self, bytes(altered))

    def test_bad_local_central_name_version_and_layout_rejected(self):
        payload = make_zip([("test.xml", JUNIT)])
        self.assertEqual(payload.count(b"test.xml"), 2)
        fixed_error(self, payload.replace(b"test.xml", b"lost.xml", 1))
        altered = bytearray(payload)
        altered[4] = 21  # local extract version, central left unchanged
        fixed_error(self, bytes(altered))
        cd = payload.find(b"PK\x01\x02")
        altered = bytearray(payload)
        struct.pack_into("<H", altered, cd + 32, 100)  # lie about central comment length
        fixed_error(self, bytes(altered))
        for bad in (b"", b"no ZIP", payload[:-3], b"prefix" + payload, payload + b"suffix"):
            with self.subTest(size=len(bad)):
                fixed_error(self, bad)

    def test_oversize_entry_total_and_count_limits(self):
        fixed_error(self, make_zip([(f"a{i}.txt", b"") for i in range(MAX_MEMBERS + 1)]))
        fixed_error(self, make_zip([("big.bin", b"x" * (8 * 1024 * 1024 + 1))]))
        # Narrow patch makes total-limit regression cheap while testing exact
        # declared accounting and high-compression payloads.
        with patch("coverwhy_report_archive.MAX_EXPANDED_BYTES", 1000):
            fixed_error(self, make_zip([("a.txt", b"x" * 600), ("b.txt", b"y" * 600)]))
        with patch("coverwhy_report_archive.MAX_ARCHIVE_BYTES", 100):
            fixed_error(self, make_zip([("good.xml", JUNIT)]))
        with patch("coverwhy_report_archive.MAX_DIRECTORY_BYTES", 40):
            fixed_error(self, make_zip([("good.xml", JUNIT)]))

    def test_forged_large_expansion_and_unsupported_methods(self):
        payload = bytearray(make_zip([("large.bin", b"x" * 4096)]))
        cd = payload.find(b"PK\x01\x02")
        self.assertGreater(cd, 0)
        struct.pack_into("<I", payload, 22, 5)  # matching lie in local and central sizes
        struct.pack_into("<I", payload, cd + 24, 5)
        fixed_error(self, bytes(payload))
        for method in (zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA):
            with self.subTest(method=method):
                fixed_error(self, make_zip([("report.xml", JUNIT)], method=method))
        encrypted = bytearray(make_zip([("report.xml", JUNIT)]))
        cd = encrypted.find(b"PK\x01\x02")
        encrypted[6] |= 1  # local and central flags, encrypted bit
        encrypted[cd + 8] |= 1
        fixed_error(self, bytes(encrypted))

    def test_hostile_report_contents_are_not_echoed_or_resolved(self):
        result = self.inspect(make_zip([
            ("test.xml", b'<!DOCTYPE testsuite [<!ENTITY x SYSTEM "file:///INTERNALCANARY">]>' + JUNIT),
            ("coverage.json", b'{"meta":{"version":"1.0"},"files":{"INTERNALCANARY":false}}'),
            ("bad.json", b'{"x":' + b'1' * 10000 + b'}'),
            ("good.xml", JUNIT),
        ]))
        self.assertEqual(result["summary"]["unusable"], 3)
        self.assertEqual(result["summary"]["current"], 1)
        self.assertNotIn(CANARY, json.dumps(result))
        proc = self.cli("inspect", str(self.path), "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn(CANARY.encode(), proc.stdout + proc.stderr)
        with patch("coverwhy_report_archive._single", side_effect=ValueError(CANARY)):
            result = self.inspect(make_zip([("good.xml", JUNIT)]))
        self.assertEqual(result["summary"]["unusable"], 1)
        self.assertNotIn(CANARY, json.dumps(result))

    def test_unsafe_explicit_paths_and_cli_errors_are_fixed(self):
        self.path.write_bytes(make_zip([("test.xml", JUNIT)]))
        for selected in ("-", "https://example.invalid/" + CANARY, str(self.directory),
                         str(self.directory / "no-file.zip"), str(self.directory / ".." / CANARY)):
            with self.subTest(selected=selected), self.assertRaisesRegex(ReportArchiveError, "Unable to inspect this ZIP safely"):
                inspect_archive(selected)
        for argv in (("inspect", str(self.directory / "missing.zip"), "--json"),
                     ("unexpected" + CANARY, str(self.path)), ("inspect", str(self.path), "--" + CANARY)):
            proc = self.cli(*argv)
            self.assertEqual(proc.returncode, 2)
            self.assertNotIn(CANARY.encode(), proc.stdout + proc.stderr)
            self.assertNotIn(b"Traceback", proc.stdout + proc.stderr)
        self.path.write_bytes(make_zip([("../" + CANARY, JUNIT)]))
        proc = self.cli("inspect", str(self.path))
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, b"")
        self.assertNotIn(CANARY.encode(), proc.stderr)

    def test_explicit_link_and_hardlink_rejected_if_native_available(self):
        self.path.write_bytes(make_zip([("test.xml", JUNIT)]))
        original = hashlib.sha256(self.path.read_bytes()).digest()
        made = 0
        for creator, name in ((os.symlink, "link.zip"), (os.link, "hard.zip")):
            alias = self.directory / name
            try:
                creator(self.path, alias)
            except (OSError, NotImplementedError):
                continue
            made += 1
            with self.assertRaises(ReportArchiveError):
                inspect_archive(str(alias))
            if creator is os.link:
                with self.assertRaises(ReportArchiveError):
                    inspect_archive(str(self.path))
            alias.unlink()
        if not made:
            self.skipTest("host cannot create symlink or hardlink control")
        self.assertEqual(hashlib.sha256(self.path.read_bytes()).digest(), original)


if __name__ == "__main__":
    unittest.main()
