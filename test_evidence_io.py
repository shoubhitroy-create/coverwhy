"""Protected selected input and bounded output/parser adapter regressions."""
from __future__ import annotations

import argparse
import contextlib
import errno
import io
import os
from pathlib import Path, PureWindowsPath
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import coverwhy_evidence_io as boundary
from coverwhy_workspace import safeio

ROOT = Path(__file__).resolve().parent
CANARY = "PrivateBoundaryFixture_58341"


class ReaderTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="cw-evidence-io-")
        self.addCleanup(temporary.cleanup)
        # Resolve the *test fixture root*, not user paths. Native macOS stdlib
        # temporary roots can use a system symlink.
        self.root = Path(temporary.name).resolve()
        self.file = self.root / "receipt.json"
        self.file.write_bytes(b'{"count":1}')

    def assert_rejected(self, path, limit=1024):
        with self.assertRaises(boundary.EvidenceIOError) as err:
            boundary.read_selected_bytes(path, limit)
        self.assertEqual(str(err.exception), boundary.INPUT_ERROR)
        self.assertNotIn(str(path), str(err.exception))

    def test_explicit_regular_source_pair_and_relative(self):
        self.assertEqual(boundary.read_selected_bytes(self.file, 1024), b'{"count":1}')
        source = self.root / "example.py"
        source.write_bytes(b"x = 1\n")
        self.assertEqual(boundary.read_selected_pair(self.file, source, 1024), (b'{"count":1}', b'x = 1\n'))
        previous = Path.cwd()
        try:
            os.chdir(self.root)
            self.assertEqual(boundary.read_selected_bytes("./receipt.json", 1024), self.file.read_bytes())
            self.assert_rejected("../" + self.root.name + "/receipt.json")
        finally:
            os.chdir(previous)

    def test_byte_limit_and_missing_nonregular_private(self):
        self.assert_rejected(self.file, 1)
        self.assert_rejected(self.file, True)
        self.assert_rejected(self.root)
        self.assert_rejected(self.root / "absent.json")
        name = self.root / "private-key.json"
        name.write_bytes(self.file.read_bytes())
        self.assert_rejected(name)
        hidden = self.root / ".secrets"
        hidden.mkdir()
        (hidden / "receipt.json").write_bytes(self.file.read_bytes())
        self.assert_rejected(hidden / "receipt.json")
        if hasattr(os, "mkfifo"):
            fifo = self.root / "fifo.json"
            os.mkfifo(fifo)
            self.assert_rejected(fifo)

    def test_symlink_and_linked_ancestor(self):
        final = self.root / "linked.json"
        directory = self.root / "real-dir"
        directory.mkdir()
        written = directory / "receipt.json"
        written.write_bytes(b'{}')
        ancestor = self.root / "linked-dir"
        try:
            final.symlink_to(self.file)
            ancestor.symlink_to(directory, target_is_directory=True)
        except OSError:
            self.skipTest("symlink creation unavailable on this test host")
        self.assert_rejected(final)
        self.assert_rejected(ancestor / "receipt.json")

    def test_hardlink(self):
        link = self.root / "same.json"
        try:
            os.link(self.file, link)
        except OSError:
            self.skipTest("hardlink creation unavailable on this test host")
        self.assert_rejected(self.file)
        self.assert_rejected(link)

    def test_mutation_after_stat_never_returned(self):
        original = safeio.Directory.read
        def mutate(folder, name, prior, limit):
            # This simulates a changed file between the captured stat and
            # opening its held handle. Real anchored read must reject it.
            self.file.write_bytes(b'changed and different size')
            return original(folder, name, prior, limit)
        with mock.patch.object(safeio.Directory, "read", mutate):
            self.assert_rejected(self.file)

    def test_remote_device_and_traversal_rejected_before_filesystem_io(self):
        forbidden = [
            "//server/share/file.json", "\\\\server\\share\\file.json", "file://server/share/file.json",
            "https://example.test/file", "../receipt.json", "work/../receipt.json", ".secrets/receipt.json",
            "private-key.json", CANARY + "\n.json", "file.json:stream",
            "\\\\?\\C:\\temp\\file.json", "\\\\.\\PhysicalDrive0",
        ]
        if os.name == "nt":
            forbidden.extend(["C:receipt.json", "\\folder\\receipt.json", "/folder/receipt.json"])
        else:
            forbidden.extend(["C:\\temp\\file.json", "path\\receipt.json"])
        with mock.patch.object(safeio, "validate_root", side_effect=AssertionError("unexpected path resolution")), mock.patch.object(
            safeio, "directory", side_effect=AssertionError("unexpected read")
        ):
            for raw in forbidden:
                with self.subTest(raw=raw):
                    self.assert_rejected(raw)

    def test_windows_lexical_controls_are_testable_on_linux(self):
        for path in (r"C:\Users\fixture\report.json", "D:/reports/report.json", r"relative\file.py", "relative/file.py"):
            self.assertTrue(boundary._lexical_path(path, windows=True).parts)
        for path in (
            r"\\server\share\report.json", r"\folder\report.json", r"C:relative\report.json",
            r"\\?\C:\temp\report.json", r"\\.\C:\report.json", "C:/folder/report.json:stream",
            "C:/folder/../report.json", "C:/folder/CON.txt", "C:/folder/trailing./report.json",
            r"\??\C:\report.json", r"//server/share/report.json",
        ):
            with self.subTest(path=path), self.assertRaises(boundary.EvidenceIOError):
                boundary._lexical_path(path, windows=True)

    def test_windows_drive_type_rejects_remote_and_unknown_without_opening_files(self):
        for drive_kind in (0, 1, 4):
            with self.subTest(drive_kind=drive_kind), mock.patch("ctypes.WinDLL", create=True) as api:
                call = api.return_value.GetDriveTypeW
                call.return_value = drive_kind
                with self.assertRaises(boundary.EvidenceIOError):
                    boundary._check_windows_drive(PureWindowsPath("Z:/report.json"))
                call.assert_called_once_with("Z:\\")
        with mock.patch("ctypes.WinDLL", create=True) as api:
            api.return_value.GetDriveTypeW.return_value = 3
            boundary._check_windows_drive(PureWindowsPath("C:/report.json"))

    @unittest.skipUnless(os.name == "nt", "actual Windows drive-type API only")
    def test_native_windows_drive_type_local(self):
        # Native Windows-only, never probe a remote drive.
        boundary._check_windows_drive(self.file)


class OutputTests(unittest.TestCase):
    def test_regular_output_and_byte_budget(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(boundary.emit_stdout("ok"), 0)
            self.assertEqual(boundary.emit_stdout("💡", limit_bytes=4), 2)  # newline also counts
        self.assertEqual(out.getvalue(), "ok\n")
        self.assertEqual(err.getvalue(), boundary.OUTPUT_ERROR + "\n")

    def test_bound_is_utf8_projection_not_forced_stream_encoding(self):
        stream = io.BytesIO()
        text = io.TextIOWrapper(stream, encoding="utf-16-le", newline="\n")
        with contextlib.redirect_stdout(text):
            self.assertEqual(boundary.emit_stdout("abc", limit_bytes=4), 0)
        text.flush()
        self.assertEqual(stream.getvalue(), b"a\x00b\x00c\x00\n\x00")
        text.detach()

    def test_nonpipe_errors_stay_errors(self):
        for code in (errno.ENOSPC, errno.EIO, errno.EINVAL):
            stream = mock.Mock(spec=io.TextIOBase)
            stream.fileno.return_value = 1
            stream.isatty.return_value = False
            stream.encoding = "utf-8"
            stream.flush.side_effect = OSError(code, CANARY)
            err = io.StringIO()
            with mock.patch.object(sys, "stdout", stream), contextlib.redirect_stderr(err), mock.patch.object(
                boundary, "stdout_is_pipe", return_value=False
            ), mock.patch.object(boundary, "discard_failed_stdout") as discard:
                self.assertEqual(boundary.emit_stdout("safe"), 2)
                discard.assert_called_once()
            self.assertEqual(err.getvalue(), boundary.OUTPUT_ERROR + "\n")
            self.assertNotIn(CANARY, err.getvalue())

    def test_closed_pipe_is_quarantined(self):
        stream = mock.Mock(spec=io.TextIOBase)
        stream.write.side_effect = BrokenPipeError(errno.EPIPE, CANARY)
        err = io.StringIO()
        with mock.patch.object(sys, "stdout", stream), contextlib.redirect_stderr(err), mock.patch.object(
            boundary, "stdout_is_pipe", return_value=True
        ), mock.patch.object(boundary, "discard_failed_stdout") as discard:
            self.assertEqual(boundary.emit_stdout("safe"), 0)
            discard.assert_called_once()
        self.assertEqual(err.getvalue(), "")

    def test_parser_error_non_echo_and_subparser_inheritance(self):
        parser = boundary.EvidenceArgumentParser(prog="controlled")
        sub = parser.add_subparsers(dest="command", required=True)
        child = sub.add_parser("analyze")
        child.add_argument("file")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as error:
            parser.parse_args(["analyze", "--" + CANARY])
        self.assertEqual(error.exception.code, 2)
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(err.getvalue(), boundary.ARGUMENT_ERROR + "\n")
        self.assertIsInstance(child, argparse.ArgumentParser)
        self.assertIsInstance(child, boundary.EvidenceArgumentParser)

    def _closed_child(self, script):
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        with subprocess.Popen([sys.executable, "-B", "-c", script], cwd=ROOT, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as child:
            self.assertIsNotNone(child.stdout)
            child.stdout.close()
            child.stdout = None  # avoid Windows communicate reader-thread error
            _, err = child.communicate(timeout=15)
        self.assertEqual(child.returncode, 0, err)
        self.assertEqual(err, "")

    def test_actual_closed_output_and_help_pipe(self):
        self._closed_child("from coverwhy_evidence_io import emit_stdout; raise SystemExit(emit_stdout('x' * 70000))")
        self._closed_child("from coverwhy_evidence_io import EvidenceArgumentParser; "
                           "EvidenceArgumentParser(description='help ' * 20000).parse_args(['--help'])")


if __name__ == "__main__":
    unittest.main()
