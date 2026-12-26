"""Adversarial and functional fixtures for opt-in saved-log ingestion."""
import gzip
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
import warnings
import zipfile
from unittest.mock import patch

import log_input_extended as ext
from log_classify import classify
from log_input import LogInputError


class NonSeekable(io.BytesIO):
    def seek(self, *args):
        raise io.UnsupportedOperation("non-seekable")


class ExtendedInputTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.path = self.directory / "job.log"

    def read(self, data, **kwargs):
        self.path.write_bytes(data)
        return ext.read_log_extended(str(self.path), **kwargs)

    def archive(self, entries, *, compression=zipfile.ZIP_DEFLATED, data_descriptor=False):
        stream = NonSeekable() if data_descriptor else io.BytesIO()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            with zipfile.ZipFile(stream, "w", compression=compression) as archive:
                for name, content in entries:
                    archive.writestr(name, content)
        return stream.getvalue()

    def command(self, data, *options):
        self.path.write_bytes(data)
        run = subprocess.run(
            [sys.executable, "-m", "log_input_extended", str(self.path), *options],
            capture_output=True, check=False,
        )
        return run

    def test_gzip_happy_path_and_marker(self):
        # Real gzip format but no private names or fixtures.
        result = self.read(gzip.compress(b"FAILED tests/test_smoke.py::test_setup\n"))
        self.assertEqual(result.source_format, "gzip")
        self.assertEqual(classify(result.lines)["matched_lines"], 1)
        self.assertFalse(result.partial)

    def test_gzip_rejects_corrupt_crc_and_truncation(self):
        payload = gzip.compress(b"TEST_ONLY_VALUE\n")
        for corrupt in (payload[:-1], payload[:-8] + b"\0"*8, payload + b"junk"):
            with self.subTest(size=len(corrupt)), self.assertRaises(LogInputError) as ctx:
                self.read(corrupt)
            self.assertNotIn("TEST_ONLY_VALUE", str(ctx.exception))

    def test_gzip_rejects_extra_streams(self):
        with self.assertRaisesRegex(LogInputError, "extra streams"):
            self.read(gzip.compress(b"first\n") + gzip.compress(b"second\n"))

    def test_gzip_expanded_budget(self):
        with patch.object(ext, "MAX_BYTES", 128), self.assertRaisesRegex(LogInputError, "expanded"):
            self.read(gzip.compress(b"x" * 129))

    def test_archive_input_byte_budget(self):
        with patch.object(ext, "MAX_ARCHIVE_BYTES", 16), self.assertRaisesRegex(LogInputError, "input size"):
            self.read(gzip.compress(b"abc"))

    def test_gzip_entrypoint_masks_content(self):
        run = self.command(gzip.compress(b"SECRET_TOKEN=synthetic_example\n"))
        self.assertEqual(run.returncode, 0)
        self.assertNotIn(b"synthetic_example", run.stdout + run.stderr)
        self.assertEqual(json.loads(run.stdout)["source_format"], "gzip")

    def test_zip_list_and_select_job_member(self):
        payload = self.archive([
            ("build/", b""), ("build/job.txt", b"FAILED tests/test_unit.py::test_case\n"),
            ("0_test.txt", b"ModuleNotFoundError: No module named 'example'\n"),
        ])
        self.path.write_bytes(payload)
        members = ext.list_zip_members(str(self.path))
        self.assertEqual([m.name for m in members], ["build/job.txt", "0_test.txt"])
        result = ext.read_log_extended(str(self.path), member="build/job.txt")
        self.assertEqual(result.lines, ["FAILED tests/test_unit.py::test_case"])
        self.assertEqual(result.source_format, "zip")
        self.assertEqual(classify(result.lines)["matched_lines"], 1)
        self.assertEqual(sorted(p.name for p in self.directory.iterdir()), ["job.log"])

    def test_zip_descriptor_layout(self):
        result = self.read(self.archive([("job.txt", b"example\n")], data_descriptor=True), member="job.txt")
        self.assertEqual(result.lines, ["example"])

    def test_stored_zip_job(self):
        result = self.read(self.archive([("job.txt", b"example\n")], compression=zipfile.ZIP_STORED),
                           member="job.txt")
        self.assertEqual(result.lines, ["example"])

    def test_zip_requires_explicit_member(self):
        payload = self.archive([("one.txt", b"example\n")])
        with self.assertRaisesRegex(LogInputError, "choose a single"):
            self.read(payload)
        with self.assertRaisesRegex(LogInputError, "not found"):
            self.read(payload, member="TEST_ONLY_VALUE")

    def test_zip_unsafe_names_any_member(self):
        for name in ("../private", "a/../x", "/absolute", "C:/x", "a//x", "NUL.txt",
                     "x.", "x ", "a/./x", "a\u202e.log"):
            with self.subTest(name=name):
                payload = self.archive([("safe", b"safe\n"), (name, b"data")])
                with self.assertRaisesRegex(LogInputError, "unsafe member"):
                    self.read(payload, member="safe")

    def test_zip_raw_backslash_member_rejected_on_all_platforms(self):
        # Windows zipfile writers normalize backslashes before encoding. Build
        # a valid two-member archive, then alter the exact same-length local
        # and/or central name of the UNSELECTED second member to raw a\\b.
        # The selected safe log must still be rejected for an unsafe archive.
        clean = self.archive([("safe", b"safe\n"), ("a/b", b"data")])
        with zipfile.ZipFile(io.BytesIO(clean)) as archive:
            local = archive.infolist()[1].header_offset + 30
        central_first = clean.index(b"PK\x01\x02")
        central = clean.index(b"PK\x01\x02", central_first + 4) + 46
        self.assertEqual(clean[local:local + 3], b"a/b")
        self.assertEqual(clean[central:central + 3], b"a/b")
        self.assertEqual(self.read(clean, member="safe").lines, ["safe"])
        for changed, expected in (((local,), "names disagree"), ((central,), "unsafe member"),
                                  ((local, central), "unsafe member")):
            with self.subTest(changed=changed):
                data = bytearray(clean)
                for start in changed:
                    data[start:start + 3] = b"a\\b"
                    self.assertEqual(bytes(data[start:start + 3]), b"a\\b")
                with zipfile.ZipFile(io.BytesIO(data)) as archive:
                    # orig_filename preserves the raw decoded central field
                    # even where ZipInfo.filename normalizes separators.
                    self.assertEqual(archive.infolist()[1].orig_filename,
                                     "a\\b" if central in changed else "a/b")
                with self.assertRaisesRegex(LogInputError, expected):
                    self.read(bytes(data), member="safe")
                with self.assertRaisesRegex(LogInputError, expected):
                    ext.list_zip_members(str(self.path))

    def test_zip_duplicates_and_normalized_aliases(self):
        for names in (("job", "job"), ("JOB", "job"), ("e\u0301", "é"), ("dir/", "dir")):
            with self.subTest(names=names), self.assertRaisesRegex(LogInputError, "duplicate"):
                self.read(self.archive([(names[0], b""), (names[1], b"")]), member=names[0])

    def test_zip_rejects_file_directory_overlap(self):
        with self.assertRaisesRegex(LogInputError, "conflict"):
            self.read(self.archive([("a", b""), ("a/b", b"")]), member="a")

    def test_zip_no_links_or_special_members(self):
        for mode in (stat.S_IFLNK, stat.S_IFIFO, stat.S_IFCHR, stat.S_IFSOCK):
            entry = zipfile.ZipInfo("SPECIAL_TEST_VALUE")
            entry.create_system = 3
            entry.external_attr = (mode | 0o755) << 16
            with self.subTest(mode=mode), self.assertRaisesRegex(LogInputError, "special") as ctx:
                self.read(self.archive([("safe", b"safe"), (entry, b"data")]), member="safe")
            self.assertNotIn("SPECIAL_TEST_VALUE", str(ctx.exception))

    def test_zip_reparse_attribute(self):
        entry = zipfile.ZipInfo("reparse")
        entry.create_system = 0
        entry.external_attr = 0x400
        with self.assertRaisesRegex(LogInputError, "special"):
            self.read(self.archive([(entry, b"data")]), member="reparse")

    def test_zip_member_count_and_total_limits(self):
        payload = self.archive([("a", b"123"), ("b", b"456")])
        with patch.object(ext, "MAX_MEMBERS", 1), self.assertRaisesRegex(LogInputError, "member count"):
            self.read(payload, member="a")
        with patch.object(ext, "MAX_ZIP_UNCOMPRESSED_BYTES", 5), self.assertRaisesRegex(LogInputError, "total"):
            self.read(payload, member="a")
        with patch.object(ext, "MAX_BYTES", 2), self.assertRaisesRegex(LogInputError, "member exceeds"):
            self.read(payload, member="a")

    def test_zip_rejects_encryption_and_unsupported_method(self):
        encrypted = bytearray(self.archive([("a", b"x")]))
        central = encrypted.index(b"PK\x01\x02")
        encrypted[6] |= 1
        encrypted[central + 8] |= 1
        with self.assertRaisesRegex(LogInputError, "encrypted"):
            self.read(bytes(encrypted), member="a")
        unsupported = bytearray(self.archive([("a", b"x")]))
        central = unsupported.index(b"PK\x01\x02")
        struct.pack_into("<H", unsupported, 8, 99)
        struct.pack_into("<H", unsupported, central + 10, 99)
        with self.assertRaisesRegex(LogInputError, "unsupported"):
            self.read(bytes(unsupported), member="a")

    def test_zip_crc_mismatch_and_actual_payload_limit(self):
        payload = bytearray(self.archive([("a", b"abc")], compression=zipfile.ZIP_STORED))
        payload[31] = ord("z")
        with self.assertRaisesRegex(LogInputError, "checksum"):
            self.read(bytes(payload), member="a")
        # Corrupt advertised decompressed size while preserving the compressed
        # stream. The explicit inflate bound must detect this discrepancy.
        payload = bytearray(self.archive([("a", b"abcdefghijk")]))
        central = payload.index(b"PK\x01\x02")
        struct.pack_into("<L", payload, 22, 1)
        struct.pack_into("<L", payload, central + 24, 1)
        with self.assertRaisesRegex(LogInputError, "expanded"):
            self.read(bytes(payload), member="a")

    def test_zip_malformed_header_and_overlap(self):
        payload = bytearray(self.archive([("a", b"abc"), ("b", b"def")]))
        payload[30] = ord("x")
        with self.assertRaisesRegex(LogInputError, "names disagree"):
            self.read(bytes(payload), member="a")
        payload = bytearray(self.archive([("a", b"abc"), ("b", b"def")]))
        central = payload.index(b"PK\x01\x02")
        struct.pack_into("<L", payload, central + 20, 999)
        with self.assertRaisesRegex(LogInputError, "overlapping"):
            self.read(bytes(payload), member="a")

    def test_zip_private_list_entrypoint(self):
        payload = self.archive([("job.txt", b"TEST_ONLY_VALUE")])
        run = self.command(payload, "--list-members")
        self.assertEqual(run.returncode, 0)
        self.assertEqual(json.loads(run.stdout), {"private": True, "members": [{"name": "job.txt", "size": 15}]})
        run = self.command(payload, "--member", "job.txt")
        self.assertEqual(run.returncode, 0)
        self.assertNotIn(b"job.txt", run.stdout + run.stderr)
        self.assertNotIn(b"TEST_ONLY_VALUE", run.stdout + run.stderr)

    def test_narrow_bom_compatibility(self):
        content = "日本語 ✓\r\nFAILED tests/test_unit.py::test_x\n"
        for name, bom, codec in (("utf-8-sig", b"\xef\xbb\xbf", "utf-8"),
                                 ("utf-16-le", b"\xff\xfe", "utf-16-le"),
                                 ("utf-16-be", b"\xfe\xff", "utf-16-be")):
            with self.subTest(name=name):
                result = self.read(bom + content.encode(codec))
                self.assertEqual(result.encoding, name)
                self.assertEqual(result.lines, content.replace("\r", "").splitlines())
                self.assertEqual(classify(result.lines)["matched_lines"], 1)
                run = self.command(bom + content.encode(codec))
                self.assertEqual(json.loads(run.stdout)["encoding"], name)

    def test_bom_rejects_guessing_malformed_and_utf32(self):
        for data in ("text\n".encode("utf-16-le"), b"\xff\xfe\x00", b"\xfe\xff\xd8\x00",
                     "text".encode("utf-32")):
            with self.subTest(data=data), self.assertRaises(LogInputError):
                self.read(data)

    def test_progress_retain_last_nonblank_frame_and_line_reference(self):
        result = self.read(b"start\n10%\r50%\r100%\r\n\x1b[31mFAIL initial\x1b[0m\rFAILED tests/test.py::test_x\n")
        self.assertEqual(result.lines, ["start", "100%", "FAILED tests/test.py::test_x"])
        self.assertEqual(result.overwritten_lines, 2)
        self.assertEqual(result.line_reference, "source")
        self.assertEqual(classify(result.lines)["clusters"][0]["line_numbers"], [3])

    def test_progress_controls_and_private_key_state(self):
        result = self.read(b"start\x1b]8;;hidden\rstill_hidden\x1b\\label\n"
                           b"-----BEGIN TEST PRIVATE KEY-----\rsynthetic_chunk\n"
                           b"synthetic_key_body\n-----END TEST PRIVATE KEY-----\nend\n")
        self.assertEqual(result.lines, ["startlabel", "[REDACTED]", "[REDACTED]", "[REDACTED]", "end"])

    def test_progress_entrypoint_evidence(self):
        run = self.command(b"1%\r10%\r100%\n")
        self.assertEqual(json.loads(run.stdout)["overwritten_lines"], 1)

    def test_tail_partial_and_exact_discard_count(self):
        content = b"whole prefix\nstart cut here\nlast line\n"
        for amount in (15, 10):
            with self.subTest(amount=amount):
                result = self.read(content, tail_bytes=amount)
                self.assertEqual(result.lines, ["last line"])
                self.assertTrue(result.partial)
                self.assertEqual(result.omitted_prefix_bytes, len(content) - len(b"last line\n"))
                self.assertEqual(result.line_reference, "retained_window")

    def test_tail_not_partial_when_it_fits(self):
        result = self.read(b"all there\n", tail_bytes=100)
        self.assertFalse(result.partial)
        self.assertEqual(result.omitted_prefix_bytes, 0)
        self.assertEqual(result.line_reference, "source")

    def test_tail_cut_mid_utf8_codepoint_discards_incomplete_record(self):
        result = self.read("prefix日本語\nlast\n".encode(), tail_bytes=7)
        self.assertEqual(result.lines, ["last"])

    def test_tail_rejects_no_complete_line(self):
        with self.assertRaisesRegex(LogInputError, "no complete line"):
            self.read(b"oversized line", tail_bytes=2)

    def test_tail_rejects_unsupported_inputs(self):
        for data in (gzip.compress(b"abc\n"), self.archive([("a", b"data")]), "initial\nlast\n".encode("utf-16")):
            with self.subTest(data=data), self.assertRaises(LogInputError):
                self.read(data, tail_bytes=4)
        with self.assertRaises(LogInputError):
            self.read(b"x", tail_bytes=0)
        with self.assertRaises(LogInputError):
            self.read(b"x", tail_bytes=ext.MAX_BYTES + 1)

    def test_tail_real_large_sparse_file_bounded_read(self):
        # Only read the final window and a few format/alignment bytes.
        with self.path.open("wb") as stream:
            stream.write(b"x")
            stream.seek(ext.MAX_BYTES + 128)
            stream.write(b"\nkept\n")
        result = ext.read_log_extended(str(self.path), tail_bytes=5)
        self.assertEqual(result.lines, ["kept"])
        self.assertTrue(result.partial)
        with self.assertRaises(LogInputError):
            ext.read_log_extended(str(self.path))

    def test_tail_entrypoint_keeps_partial_visible(self):
        run = self.command(b"unknown earlier evidence\nkept\n", "--tail-bytes", "5")
        output = json.loads(run.stdout)
        self.assertEqual(run.returncode, 0)
        self.assertTrue(output["partial"])
        self.assertEqual(output["line_reference"], "retained_window")
        self.assertEqual(output["omitted_prefix_bytes"], len(b"unknown earlier evidence\n"))

    def test_regular_files_only(self):
        alias = self.directory / "alias"
        self.path.write_bytes(b"abc")
        try:
            alias.symlink_to(self.path)
        except (OSError, NotImplementedError):
            self.skipTest("host cannot create symlinks")
        with self.assertRaisesRegex(LogInputError, "regular"):
            ext.read_log_extended(str(alias))

    @unittest.skipUnless(hasattr(os, "mkfifo"), "no native FIFOs")
    def test_fifo_rejected_before_open(self):
        os.mkfifo(self.path)
        with patch.object(os, "open", side_effect=AssertionError("not opened")):
            with self.assertRaisesRegex(LogInputError, "regular"):
                ext.read_log_extended(str(self.path))


if __name__ == "__main__":
    unittest.main()
