"""Behavioral tests for the offline input adapter; no real credentials or remote access."""
import io
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

import log_input as li


class InputTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = pathlib.Path(self.tmp.name, "job.log")

    def read(self, data):
        self.path.write_bytes(data)
        return li.read_log(str(self.path))

    def test_mixed_lf_and_crlf(self):
        self.assertEqual(self.read(b"a\r\n\nb\nc"), ["a", "", "b", "c"])

    def test_empty_file(self):
        self.assertEqual(self.read(b""), [])

    def test_utf8_and_bom(self):
        self.assertEqual(self.read("\ufeff日本語 ✅\n".encode()), ["日本語 ✅"])

    def test_binary_stdin_not_closed(self):
        stdin = io.TextIOWrapper(io.BytesIO(b"FAILED\n"))
        self.addCleanup(stdin.close)
        with mock.patch.object(sys, "stdin", stdin):
            self.assertEqual(li.read_log("-"), ["FAILED"])
        self.assertFalse(stdin.closed)

    def test_text_only_stdin(self):
        with mock.patch.object(sys, "stdin", io.StringIO("✅\n")):
            self.assertEqual(li.read_log("-"), ["✅"])

    def test_non_utf8_is_rejected_without_data(self):
        with self.assertRaisesRegex(ValueError, r"line 2 is not UTF-8") as error:
            self.read(b"good\n\xffPRIVATE\n")
        self.assertNotIn("PRIVATE", str(error.exception))

    def test_binary_nul_rejected(self):
        with self.assertRaisesRegex(ValueError, "NUL"):
            self.read(b"a\0b")

    def test_multibyte_line_bound(self):
        with mock.patch.object(li, "MAX_LINE_BYTES", 4):
            self.assertEqual(self.read("éé\r\n".encode()), ["éé"])
            with self.assertRaisesRegex(ValueError, "line 1 exceeds 4"):
                self.read("ééé\n".encode())

    def test_unterminated_line_bound(self):
        with mock.patch.object(li, "MAX_LINE_BYTES", 4):
            self.assertEqual(self.read(b"abcd"), ["abcd"])
            with self.assertRaisesRegex(ValueError, "line 1 exceeds 4"):
                self.read(b"abcde")

    def test_whole_file_size_limit(self):
        with mock.patch.object(li, "MAX_BYTES", 5):
            self.assertEqual(self.read(b"abcd\n"), ["abcd"])
            with self.assertRaisesRegex(ValueError, "exceeds 5 bytes"):
                self.read(b"abcde\n")

    def test_stream_size_limit_counts_encoded_bytes(self):
        with mock.patch.object(li, "MAX_BYTES", 5), mock.patch.object(sys, "stdin", io.StringIO("éé\na")):
            with self.assertRaisesRegex(ValueError, "exceeds 5 bytes"):
                li.read_log("-")

    def test_empty_lines_count(self):
        with mock.patch.object(li, "MAX_LINES", 2):
            self.assertEqual(self.read(b"\n\n"), ["", ""])
            with self.assertRaisesRegex(ValueError, "exceeds 2 lines"):
                self.read(b"\n\n\n")

    def test_ansi_and_formatting_controls(self):
        self.assertEqual(li.normalize_text("\x1b[1;32mOK\x1b[0m\t\x07\u202e✓\x7f"), "OK ✓")
        self.assertEqual(li.normalize_text("prev\rcurrent\nnext"), "prev current\nnext")
        self.assertEqual(li.normalize_text("A\u2028B\u2066C"), "ABC")

    def test_terminal_hyperlink_discards_target_not_label(self):
        content = "\x1b]8;;https://example.test/private\x1b\\useful\x1b]8;;\x1b\\"
        self.assertEqual(li.normalize_text(content), "useful")

    def test_multi_record_terminal_strings(self):
        content = "start\x1b]2;hidden\nmore hidden\x1b\\finish\n"
        self.assertEqual(self.read(content.encode()), ["start", "finish"])

    def test_incomplete_terminal_string_does_not_unhide_payload(self):
        with self.assertRaisesRegex(li.LogInputError, "terminal control"):
            self.read(b"notice\x1b]2;hidden\nsecond\n")

    def test_c1_controls(self):
        self.assertEqual(li.normalize_text("\x9b31mred\x9b0m \x9d2;hidden\x9cOK"), "red OK")

    def test_read_masks_assignments_headers_options(self):
        for chunk in ("GITHUB_TOKEN=example_value", "Authorization: Bearer example_value",
                      '--password "example_value more"', '"api_key": "example_value"',
                      "Set-Cookie: a=example_value"):
            with self.subTest(text=chunk):
                self.assertEqual(self.read(("warning: " + chunk).encode()), ["warning: " + ('"' if chunk.startswith('"') else '') + "[REDACTED]"])

    def test_masked_bearer_tokens_and_userinfo(self):
        self.assertEqual(li.redact_text("git https://user:pwd@example.test/r failed"), "git https://[REDACTED]@example.test/r failed")
        for value in ("ghp_" + "T" * 15, "github_pat_" + "T" * 17, "xoxb-" + "a" * 12):
            with self.subTest(prefix=value[:4]):
                self.assertEqual(li.redact_text("saw " + value + " here"), "saw [REDACTED] here")
        self.assertEqual(li.redact_text("used Bearer EXAMPLETOKEN"), "used Bearer [REDACTED]")

    def test_credential_block(self):
        data = b"start\n-----BEGIN TEST PRIVATE KEY-----\nsynthetic\n-----END TEST PRIVATE KEY-----\nnext"
        self.assertEqual(self.read(data), ["start", "[REDACTED]", "[REDACTED]", "[REDACTED]", "next"])
        self.assertEqual(li.redact_text(data.decode()), "\n".join(self.read(data)))

    def test_plain_diagnostic_is_preserved(self):
        plain = "FAILED tests/test_build.py::test_config — token expired"
        self.assertEqual(li.redact_text(plain), plain)

    def test_directory_rejected(self):
        with self.assertRaisesRegex(ValueError, "regular"):
            li.read_log(self.tmp.name)

    def test_explicit_input_and_network_paths(self):
        with mock.patch.object(os, "lstat", side_effect=AssertionError("should not look up")):
            for name in ("", "https://example.test/log", "//example.test/share", r"\\host\share", r"\??\UNC\example.test"):
                with self.subTest(name=name):
                    with self.assertRaises(ValueError):
                        li.read_log(name)

    def test_missing_file(self):
        with self.assertRaises(OSError):
            li.read_log(str(self.path))

    def test_symlink_rejected(self):
        self.path.write_bytes(b"synthetic")
        alias = self.path.with_suffix(".link")
        try:
            alias.symlink_to(self.path)
        except (OSError, NotImplementedError):
            self.skipTest("cannot create symlink on this host")
        with self.assertRaisesRegex(ValueError, "regular"):
            li.read_log(str(alias))

    @unittest.skipUnless(hasattr(os, "mkfifo"), "no native FIFO support")
    def test_fifo_rejected_before_open(self):
        os.mkfifo(self.path)
        with mock.patch.object(os, "open", side_effect=AssertionError("must not open FIFO")):
            with self.assertRaisesRegex(ValueError, "regular"):
                li.read_log(str(self.path))


if __name__ == "__main__":
    unittest.main()
