"""Contract for the intentionally identical advisory stdout helpers."""
from __future__ import annotations

import errno
import importlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import coverwhy_safe_output as output

ROOT = Path(__file__).resolve().parent
# Aliases are retained for callers' private monkeypatch/test seams. The
# differently wrapped null-sink policies and legacy commands remain untouched.
COMMON = (
    "coverwhy_benchmarks", "coverwhy_build_changes", "coverwhy_ci_doctor",
    "coverwhy_command_changes", "coverwhy_compatibility_matrix", "coverwhy_config_contract",
    "coverwhy_crash_changes", "coverwhy_data_changes", "coverwhy_database_changes",
    "coverwhy_footprint", "coverwhy_http_changes", "coverwhy_package_artifacts",
    "coverwhy_profile_changes", "coverwhy_response_contract", "coverwhy_statbench",
    "coverwhy_telemetry_changes", "coverwhy_web_quality", "job_health",
)


class SafeOutputContract(unittest.TestCase):
    def test_shared_aliases_and_distinct_policies(self):
        for name in COMMON:
            with self.subTest(module=name):
                module = importlib.import_module(name)
                self.assertIs(module._stdout_is_pipe, output.stdout_is_pipe)
                self.assertIs(module._broken_stdout_error, output.broken_stdout_error)
                self.assertIs(module._discard_failed_stdout, output.discard_failed_stdout)
        for name in ("coverwhy_eval_changes", "coverwhy_pr_health"):
            module = importlib.import_module(name)
            self.assertIs(module._stdout_is_pipe, output.stdout_is_pipe)
            self.assertIs(module._discard_stdout, output.discard_failed_stdout)
        import coverwhy_doc_evidence as docs
        import coverwhy_i18n_changes as locale
        self.assertIs(docs._stdout_is_pipe, output.stdout_is_pipe)
        self.assertIs(docs._broken_stdout_error, output.broken_stdout_error)
        self.assertIsNot(docs._discard_failed_stdout, output.discard_failed_stdout)
        self.assertIs(locale._stdout_is_pipe, output.stdout_is_pipe)

    def test_pipe_detection(self):
        with tempfile.TemporaryFile(mode="w+") as regular, patch.object(sys, "stdout", regular):
            self.assertFalse(output.stdout_is_pipe())
        with patch.object(sys, "stdout", io.StringIO()):
            self.assertFalse(output.stdout_is_pipe())
        closed = io.StringIO()
        closed.close()
        with patch.object(sys, "stdout", closed):
            self.assertFalse(output.stdout_is_pipe())
        reader, writer = os.pipe()
        try:
            with os.fdopen(writer, "w") as pipe, patch.object(sys, "stdout", pipe):
                self.assertTrue(output.stdout_is_pipe())
        finally:
            os.close(reader)

    def test_closed_pipe_classification_is_not_generic_write_success(self):
        for platform in ("posix", "nt"):
            with patch.object(os, "name", platform):
                self.assertTrue(output.broken_stdout_error(BrokenPipeError(errno.EPIPE, "closed"), False))
                self.assertTrue(output.broken_stdout_error(OSError(errno.EPIPE, "closed"), True))
                for code in (errno.ENOSPC, errno.EIO, errno.EACCES):
                    for pipe in (False, True):
                        self.assertFalse(output.broken_stdout_error(OSError(code, "write failed"), pipe))
                self.assertFalse(output.broken_stdout_error(OSError(errno.EINVAL, "invalid"), False))
                self.assertEqual(output.broken_stdout_error(OSError(errno.EINVAL, "invalid"), True),
                                 platform == "nt")
                for code in (109, 232, 233):
                    err = OSError(errno.EIO, "simulated")
                    err.winerror = code
                    self.assertFalse(output.broken_stdout_error(err, False))
                    self.assertEqual(output.broken_stdout_error(err, True), platform == "nt")

    def test_quarantine_keeps_null_alive_and_does_not_replace_unrelated_original(self):
        for same_original in (True, False):
            with self.subTest(same_original=same_original):
                old, sink, unrelated = Mock(), Mock(), Mock()
                old.fileno.return_value = 1
                sink.fileno.return_value = 9
                old.flush.side_effect = OSError(errno.EINVAL, "persistent buffered failure")
                old.close.side_effect = OSError(errno.EINVAL, "close failure")
                original = old if same_original else unrelated
                with patch.object(sys, "stdout", old), patch.object(sys, "__stdout__", original), \
                     patch("coverwhy_safe_output.open", create=True, return_value=sink) as opened, \
                     patch.object(os, "dup2", side_effect=OSError(errno.EINVAL, "redirect failed")) as redirected:
                    output.discard_failed_stdout()
                    self.assertIs(sys.stdout, sink)
                    self.assertIs(sys.__stdout__, sink if same_original else unrelated)
                    opened.assert_called_once_with(os.devnull, "w", encoding="utf-8")
                    redirected.assert_called_once_with(9, 1)
                self.assertEqual(old.flush.call_count, 1)
                self.assertEqual(old.close.call_count, 1)
                sink.close.assert_not_called()

    def test_open_failure_keeps_migrated_policy_and_distinct_docs_policy(self):
        old = Mock()
        with patch.object(sys, "stdout", old), patch("coverwhy_safe_output.open", create=True,
                                                    side_effect=OSError(errno.EIO, "null sink unavailable")):
            with self.assertRaises(OSError):
                output.discard_failed_stdout()
            self.assertIs(sys.stdout, old)
            old.close.assert_not_called()
        import coverwhy_doc_evidence as doc
        with patch.object(sys, "stdout", old), patch.object(doc, "open", create=True,
                                                           side_effect=OSError(errno.EIO, "null sink unavailable")):
            doc._discard_failed_stdout()
            self.assertIs(sys.stdout, old)

    def test_actual_closed_pipe_preserves_intended_exit_at_shutdown(self):
        program = (
            "import sys; import coverwhy_safe_output as out\n"
            "pipe=out.stdout_is_pipe()\n"
            "try:\n print('x'*131072, flush=True)\n"
            "except OSError as error:\n out.discard_failed_stdout()\n"
            " if out.broken_stdout_error(error, pipe): raise SystemExit(7)\n"
            " raise SystemExit(2)\n"
            "raise SystemExit(9)\n"
        )
        process = subprocess.Popen([sys.executable, "-c", program], cwd=ROOT,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert process.stdout is not None
        process.stdout.close()
        process.stdout = None
        _, errors = process.communicate(timeout=15)
        self.assertEqual(process.returncode, 7, errors)
        self.assertEqual(errors, b"")

    def test_actual_regular_file_keeps_output_bytes(self):
        with tempfile.TemporaryFile() as target:
            run = subprocess.run([sys.executable, "-c",
                                  "import coverwhy_safe_output as out; print(out.stdout_is_pipe()); print('ok')"],
                                 cwd=ROOT, stdout=target, capture_output=False, stderr=subprocess.PIPE, timeout=15)
            self.assertEqual(run.returncode, 0, run.stderr)
            target.seek(0)
            self.assertEqual(target.read().replace(b"\r\n", b"\n"), b"False\nok\n")


if __name__ == "__main__":
    unittest.main()
