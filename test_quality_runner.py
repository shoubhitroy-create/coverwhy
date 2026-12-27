"""Opt-in checker runner tests; native tests only require separately installed tools."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
from pathlib import Path
import sys
import sysconfig
import tempfile
import unittest
from unittest.mock import patch

from coverwhy_quality import QualityError
from coverwhy_quality_runner import _capture, _command, run_changed_quality

PATCH = b"diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1,2 +1,3 @@\n a=1\n+b=missing_new\n c=missing_old\n"


class RunnerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root/"x.py").write_text("a=1\nb=missing_new\nc=missing_old\n", encoding="utf-8")

    def test_opt_in_paths_tools_and_link_reject_before_process(self):
        with patch("coverwhy_quality_runner._capture") as call:
            for files, tool, trusted in ((["x.py"], "pyflakes", False), (["../x.py"], "pyflakes", True),
                (["-x.py"], "pyflakes", True), (["x.py", "X.py"], "pyflakes", True), (["x.py"], "sh", True),
                (["not-python.txt"], "ruff", True)):
                with self.subTest(files=files, tool=tool, trusted=trusted), self.assertRaises(QualityError):
                    run_changed_quality(self.root, files, PATCH, tool, trusted_source_and_tools=trusted)
            try:
                (self.root/"alias.py").symlink_to(self.root/"x.py")
            except (OSError, NotImplementedError):
                pass
            else:
                with self.assertRaises(QualityError):
                    run_changed_quality(self.root, ["alias.py"], PATCH, "pyflakes", trusted_source_and_tools=True)
            call.assert_not_called()

    def test_fixed_pyflakes_command_never_path_search_or_shell(self):
        self.assertEqual(_command("pyflakes", "x.py"), [sys.executable, "-I", "-B", "-m", "pyflakes", "x.py"])

    def test_failure_never_turns_into_clean_result(self):
        for captured in ((1, b""), (0, b"x.py:2:1: undefined\n"), (1, b"other.py:2:1: undefined\n")):
            with self.subTest(captured=captured), patch("coverwhy_quality_runner._capture", return_value=captured):
                with self.assertRaises(QualityError):
                    run_changed_quality(self.root, ["x.py"], PATCH, "pyflakes", trusted_source_and_tools=True, max_changed_findings=0)

    def test_output_and_timeout_are_bounded(self):
        for code, timeout in (("import sys; sys.stderr.write('private diagnostic')", 3),
                              ("import time; time.sleep(3)", .05),
                              ("import sys; sys.stdout.write('x'*10000)", 3)):
            with self.subTest(code=code), patch("coverwhy_quality_runner.MAX_TOOL_BYTES", 1000):
                with self.assertRaises(QualityError):
                    _capture([sys.executable, "-I", "-c", code], self.root, timeout)

    def test_checker_mutation_is_rejected(self):
        def changed(_cmd, root, _timeout):
            (root/"x.py").write_text("mutated", encoding="utf-8")
            return 0, b""
        with patch("coverwhy_quality_runner._capture", side_effect=changed), self.assertRaises(QualityError):
            run_changed_quality(self.root, ["x.py"], PATCH, "pyflakes", trusted_source_and_tools=True)

    def test_missing_selected_source_keeps_gate_inconclusive(self):
        (self.root/"other.py").write_text("c=1\n")
        with patch("coverwhy_quality_runner._capture", return_value=(0, b"")):
            result = run_changed_quality(self.root, ["other.py"], PATCH, "pyflakes", trusted_source_and_tools=True, max_changed_findings=0)
        self.assertEqual(result["status"], "inconclusive")
        self.assertEqual(result["changed_quality_gate"]["status"], "fail")

    def test_native_tool_receipts(self):
        supported = []
        if importlib.util.find_spec("pyflakes") is not None:
            supported.append("pyflakes")
        if (Path(sysconfig.get_path("scripts"))/("ruff.exe" if os.name=="nt" else "ruff")).is_file():
            supported.append("ruff")
        if not supported:
            self.skipTest("separately installed trusted checkers not available")
        # The source is never executed; the repository-style config is not
        # copied or included in the trusted checker environment.
        (self.root/"pyproject.toml").write_text("[tool.ruff.lint]\nignore=['F821']\n")
        (self.root/"pyflakes.py").write_text("raise RuntimeError('repo executable must not import')\n")
        for tool in supported:
            with self.subTest(tool=tool):
                result = run_changed_quality(self.root, ["x.py"], PATCH, tool,
                    trusted_source_and_tools=True, max_changed_findings=0)
                self.assertEqual(result["counts"]["changed"], 1)
                self.assertEqual(result["counts"]["outside_changed_lines"], 1)
                self.assertEqual(result["changed_quality_gate"]["status"], "fail")
                self.assertEqual(result["checker_receipt"]["source_files"], 1)
                self.assertNotIn("missing_new", json.dumps(result))
                good = run_changed_quality(self.root, ["x.py"], PATCH, tool,
                    trusted_source_and_tools=True, max_changed_findings=1)
                self.assertEqual(good["changed_quality_gate"]["status"], "pass")
                self.assertEqual(good["checker_receipt"]["snapshot_sha256"], result["checker_receipt"]["snapshot_sha256"])

    def test_installed_native_cli_receipt_and_gate(self):
        if importlib.util.find_spec("pyflakes") is None:
            self.skipTest("trusted Pyflakes not installed")
        patch_path = self.root/"changes.patch"
        patch_path.write_bytes(PATCH)
        command = [sys.executable, "-m", "coverwhy_quality_runner", str(self.root), str(patch_path), "x.py", "--tool", "pyflakes"]
        root = Path(__file__).resolve().parent
        denied = subprocess.run(command, cwd=root, capture_output=True, check=False)
        self.assertEqual(denied.returncode, 2)
        for budget, expected in ((0, 1), (1, 0)):
            for fmt in ("json", "markdown", "html"):
                r = subprocess.run(command+["--trust-source-and-tools", "--max-changed-findings", str(budget), "--output-format", fmt], cwd=root, capture_output=True, check=False)
                self.assertEqual(r.returncode, expected, r.stderr)
                if fmt == "json":
                    self.assertEqual(json.loads(r.stdout)["checker_receipt"]["tool"], "pyflakes")
                else:
                    self.assertIn(b"Fixed pyflakes checker ran on 1 selected copied files", r.stdout)
                    self.assertNotIn(b"No checker was run", r.stdout)
                self.assertNotIn(b"missing_new", r.stdout)
