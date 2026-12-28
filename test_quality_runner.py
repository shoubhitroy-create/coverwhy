"""Opt-in checker runner tests; native tests only require separately installed tools."""
from __future__ import annotations

import builtins
import importlib.metadata
import importlib.util
import json
import os
import subprocess
from pathlib import Path
import sys
import sysconfig
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from coverwhy_quality import QualityError
from coverwhy_quality_runner import _FLAKE8_LAUNCHER, _PYCODESTYLE_LAUNCHER, _capture, _command, run_changed_quality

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


class Flake8RunnerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()

    @staticmethod
    def patch(path, old, new):
        import difflib
        return (f"diff --git a/{path} b/{path}\n" + "".join(difflib.unified_diff(
            old.splitlines(keepends=True), new.splitlines(keepends=True),
            fromfile=f"a/{path}", tofile=f"b/{path}"))).encode()

    def require_native_flake8(self):
        expected = {"flake8": "7.3.0", "mccabe": "0.7.0", "pycodestyle": "2.14.0", "pyflakes": "3.4.0"}
        try:
            if any(importlib.metadata.version(p) != v for p, v in expected.items()):
                self.skipTest("audited native Flake8 tool versions not installed")
        except importlib.metadata.PackageNotFoundError:
            self.skipTest("separately installed audited Flake8 tools not available")
        # This acceptance test expects an otherwise stock installation. An
        # installed external plugin is intentionally refused by the product.
        entries = [(dist.metadata["Name"], item.group) for dist in importlib.metadata.distributions()
                   for item in dist.entry_points if item.group.startswith("flake8.")]
        if len(entries) != 8 or any(name not in {"flake8", "mccabe"} for name, _ in entries):
            self.skipTest("isolated audited tool environment required")

    def test_fixed_flake8_command_isolated_and_no_arbitrary_plugins(self):
        command = _command("flake8", "x.py")
        self.assertEqual(command, [sys.executable, "-I", "-B", "-c", _FLAKE8_LAUNCHER, "x.py"])
        self.assertIn('"--isolated"', command[-2])
        self.assertIn('"--jobs=1"', command[-2])
        self.assertIn('"--disable-noqa"', command[-2])
        self.assertIn('"--exclude="', command[-2])
        for group in ("flake8.extension", "flake8.report"):
            for provider in ("untrusted", "flake8"):
                dist = SimpleNamespace(metadata={"Name": provider}, entry_points=(SimpleNamespace(
                    group=group, name="X01", value="no_plugin_import:Forbidden"),))
                imported = []
                original_import = builtins.__import__

                def guarded_import(name, *args, _imported=imported, _original=original_import, **kwargs):
                    if name == "flake8" or name.startswith("flake8."):
                        _imported.append(name)
                        raise AssertionError("plugin metadata should be rejected before import")
                    return _original(name, *args, **kwargs)

                with self.subTest(group=group, provider=provider), patch("importlib.metadata.distributions", return_value=[dist]),                         patch("builtins.__import__", side_effect=guarded_import), self.assertRaises(SystemExit) as stopped:
                    exec(_FLAKE8_LAUNCHER, {})
                self.assertEqual(stopped.exception.code, 2)
                self.assertEqual(imported, [])

    def test_native_flake8_exact_scope_config_noqa_and_cli_outputs(self):
        self.require_native_flake8()
        filename = "CVS/example.py"  # Flake8 default exclude must not suppress this explicit file.
        target = self.root / filename
        target.parent.mkdir()
        source = "# flake8: noqa\na = 1\nb = missing_new  # noqa: F821\nc = missing_old\nraise RuntimeError('source must not execute')\n"
        target.write_text(source, encoding="utf-8")
        before = source.replace("b = missing_new  # noqa: F821", "b = 2")
        change = self.patch(filename, before, source)
        # Not copied into the checker snapshot. No local plugin or config is run.
        local_config = "[flake8]\nignore = F821\n[flake8:local-plugins]\nextension = X=local_plugin:Forbidden\npaths = .\n"
        for name in ("setup.cfg", "tox.ini", ".flake8"):
            (self.root / name).write_text(local_config, encoding="utf-8")
        (self.root / "local_plugin.py").write_text("raise RuntimeError('plugin must not import')\n", encoding="utf-8")
        (self.root / "flake8.py").write_text("raise RuntimeError('source shadow must not import')\n", encoding="utf-8")
        patch_path = self.root / "changes.patch"
        patch_path.write_bytes(change)
        for budget, expected in ((0, 1), (1, 0)):
            result = run_changed_quality(self.root, [filename], change, "flake8",
                trusted_source_and_tools=True, max_changed_findings=budget)
            self.assertEqual(result["counts"]["changed"], 1)
            self.assertEqual(result["counts"]["outside_changed_lines"], 1)
            self.assertEqual(result["changed_quality_gate"]["status"], "fail" if expected else "pass")
            self.assertIn("Flake8 7.3.0", result["checker_receipt"]["rules"])
            self.assertNotIn("missing_new", json.dumps(result))
            for fmt in ("json", "markdown", "html"):
                command = [sys.executable, "-B", "-m", "coverwhy_quality_runner", str(self.root), str(patch_path), filename,
                           "--tool", "flake8", "--trust-source-and-tools", "--max-changed-findings", str(budget), "--output-format", fmt]
                checked = subprocess.run(command, cwd=Path(__file__).resolve().parent, capture_output=True)
                self.assertEqual(checked.returncode, expected, checked.stderr)
                self.assertNotIn(b"missing_new", checked.stdout)
                if fmt != "json":
                    self.assertIn(b"Fixed flake8 checker ran on 1 selected copied files", checked.stdout)
                    self.assertNotIn(b"No checker was run", checked.stdout)
        command = [sys.executable, "-B", "-m", "coverwhy_quality_runner", str(self.root), str(patch_path), filename, "--tool", "flake8"]
        denied = subprocess.run(command, cwd=Path(__file__).resolve().parent, capture_output=True)
        self.assertEqual(denied.returncode, 2)

    def test_native_flake8_additional_style_and_complexity_rules(self):
        self.require_native_flake8()
        sample = "a=1\n"
        (self.root / "style.py").write_text(sample, encoding="utf-8")
        change = self.patch("style.py", "a = 1\n", sample)
        flake8 = run_changed_quality(self.root, ["style.py"], change, "flake8",
            trusted_source_and_tools=True, show_identifiers=True, max_changed_findings=0)
        pyflakes = run_changed_quality(self.root, ["style.py"], change, "pyflakes",
            trusted_source_and_tools=True, max_changed_findings=0)
        self.assertEqual(flake8["changed_quality_gate"]["status"], "fail")
        self.assertIn("E225", {row["rule"] for row in flake8["rows"]})
        self.assertEqual(pyflakes["changed_quality_gate"]["status"], "pass")
        body = "".join(f"    if x == {i}:\n        return {i}\n" for i in range(11)) + "    return -1\n"
        new = "def choose(x):\n" + body
        (self.root / "complexity.py").write_text(new, encoding="utf-8")
        result = run_changed_quality(self.root, ["complexity.py"], self.patch("complexity.py", "def before(x):\n" + body, new),
            "flake8", trusted_source_and_tools=True, show_identifiers=True, max_changed_findings=0)
        self.assertEqual(result["changed_quality_gate"]["status"], "fail")
        self.assertEqual(result["counts"]["changed"], 1)
        self.assertIn("C901", {row["rule"] for row in result["rows"]})

    def test_native_flake8_saved_report_writer_preserves_failure_and_rejects_unknown_tool(self):
        self.require_native_flake8()
        filename = "writer.py"
        old = "value = 1\n"
        new = old + "warning = withheld_source_marker\n"
        (self.root / filename).write_text(new, encoding="utf-8")
        patch_path = self.root / "writer.patch"
        patch_path.write_bytes(self.patch(filename, old, new))
        cwd = Path(__file__).resolve().parent
        native = subprocess.run([sys.executable, "-B", "-m", "coverwhy_quality_runner", str(self.root),
            str(patch_path), filename, "--tool", "flake8", "--trust-source-and-tools", "--show-identifiers",
            "--max-changed-findings", "0", "--output-format", "json"], cwd=cwd, capture_output=True)
        self.assertEqual(native.returncode, 1, native.stderr)
        report = json.loads(native.stdout)
        self.assertEqual(report["checker_receipt"]["tool"], "flake8")
        self.assertEqual(report["changed_quality_gate"]["status"], "fail")
        self.assertEqual(report["counts"]["changed"], 1)
        self.assertNotIn(b"withheld_source_marker", native.stdout)
        saved = self.root / "saved.json"
        saved.write_bytes(native.stdout)
        targets = {name: self.root / ("review." + suffix) for name, suffix in
                   (("json", "json"), ("markdown", "md"), ("html", "html"), ("annotations", "txt"))}
        flags = [flag for name, path in targets.items() for flag in ("--" + name, str(path))]
        writer = subprocess.run([sys.executable, "-B", "-m", "coverwhy_report_writer", str(saved), *flags,
            "--patch", str(patch_path), "--source-root", str(self.root), "--analyzer-exit-code", "1"],
            cwd=cwd, capture_output=True)
        self.assertEqual(writer.returncode, 1, writer.stderr)
        self.assertEqual(json.loads(targets["json"].read_bytes()), report)
        for kind in ("markdown", "html"):
            self.assertIn(b"Fixed flake8 checker ran", targets[kind].read_bytes())
        self.assertIn(b"::warning file=writer.py,line=2", targets["annotations"].read_bytes())
        for target in targets.values():
            self.assertNotIn(b"withheld_source_marker", target.read_bytes())
        report["checker_receipt"]["tool"] = "unrecognized-checker"
        invalid = self.root / "invalid.json"
        invalid.write_text(json.dumps(report), encoding="utf-8")
        refused = self.root / "refused.json"
        unknown = subprocess.run([sys.executable, "-B", "-m", "coverwhy_report_writer", str(invalid),
            "--json", str(refused)],cwd=cwd,capture_output=True)
        self.assertEqual(unknown.returncode,2,unknown.stderr)
        self.assertFalse(refused.exists())

    def test_native_flake8_syntax_error_never_certifies_clean_scope(self):
        self.require_native_flake8()
        source = "def malformed(:\n    pass\n"
        (self.root / "bad.py").write_text(source, encoding="utf-8")
        result = run_changed_quality(self.root, ["bad.py"], self.patch("bad.py", "def malformed():\n    pass\n", source),
            "flake8", trusted_source_and_tools=True, show_identifiers=True, max_changed_findings=50)
        self.assertEqual(result["changed_quality_gate"]["status"], "fail")
        self.assertFalse(result["report_complete"])
        self.assertIn("E999", {row["rule"] for row in result["rows"]})


class PycodestyleRunnerTests(unittest.TestCase):
    setUp = Flake8RunnerTests.setUp
    patch = staticmethod(Flake8RunnerTests.patch)

    def require_native(self):
        try:
            if importlib.metadata.version("pycodestyle") != "2.14.0":
                self.skipTest("audited native Pycodestyle not installed")
        except importlib.metadata.PackageNotFoundError:
            self.skipTest("native Pycodestyle not installed")

    def test_fixed_pycodestyle_launcher_rejects_external_entrypoint_before_import(self):
        cmd = _command("pycodestyle", "x.py")
        self.assertEqual(cmd, [sys.executable, "-I", "-B", "-c", _PYCODESTYLE_LAUNCHER, "x.py"])
        self.assertIn("pycodestyle.read_config = lambda", cmd[-2])
        self.assertIn("pycodestyle.noqa = lambda", cmd[-2])
        for group, name in (("pycodestyle.extension", "X01"), ("console_scripts", "pycodestyle")):
            dist = SimpleNamespace(metadata={"Name": "untrusted"}, entry_points=(SimpleNamespace(
                group=group, name=name, value="no_plugin_import:Forbidden"),))
            imported = []
            original_import = builtins.__import__

            def guarded_import(module, *args, _imported=imported, _original=original_import, **kwargs):
                if module == "pycodestyle":
                    _imported.append(module)
                    raise AssertionError("plugin metadata must be rejected before checker import")
                return _original(module, *args, **kwargs)

            with self.subTest(group=group), patch("importlib.metadata.distributions", return_value=[dist]), patch(
                    "builtins.__import__", side_effect=guarded_import), self.assertRaises(SystemExit) as stopped:
                exec(_PYCODESTYLE_LAUNCHER, {})
            self.assertEqual(stopped.exception.code, 2)
            self.assertEqual(imported, [])

    def test_native_pycodestyle_config_noqa_exact_scope_and_saved_writer(self):
        self.require_native()
        filename = "CVS/example.py"
        target = self.root / filename
        target.parent.mkdir()
        unchanged = "raise RuntimeError('source must not execute')\n"
        marker = "withheld_source_marker" * 5
        before = "a = 1\n" + unchanged
        after = before + f"b = '{marker}'  # noqa: E501\n"
        target.write_text(after, encoding="utf-8")
        for name in ("setup.cfg", "tox.ini", ".pep8"):
            (self.root / name).write_text("[pycodestyle]\nignore = E501\n", encoding="utf-8")
        (self.root / "pycodestyle.py").write_text("raise RuntimeError('shadow must not import')\n")
        patch_path = self.root / "changes.patch"
        patch_path.write_bytes(self.patch(filename, before, after))
        for budget, expected in ((0, 1), (1, 0)):
            for fmt in ("json", "markdown", "html"):
                command = [sys.executable, "-B", "-m", "coverwhy_quality_runner", str(self.root),
                           str(patch_path), filename, "--tool", "pycodestyle", "--trust-source-and-tools",
                           "--max-changed-findings", str(budget), "--output-format", fmt, "--show-identifiers"]
                native = subprocess.run(command, cwd=Path(__file__).resolve().parent, capture_output=True)
                self.assertEqual(native.returncode, expected, native.stderr)
                self.assertNotIn(marker.encode(), native.stdout)
                if fmt == "json":
                    report = json.loads(native.stdout)
                    self.assertEqual(report["counts"]["changed"], 1)
                    self.assertEqual(report["rows"][0]["rule"], "E501")
                    self.assertEqual(report["checker_receipt"]["tool"], "pycodestyle")
                    if expected:
                        failed_json = native.stdout
                else:
                    self.assertIn(b"Fixed pycodestyle checker ran on 1 selected copied files", native.stdout)
                    self.assertNotIn(b"No checker was run", native.stdout)
        saved = self.root / "saved.json"
        saved.write_bytes(failed_json)
        outputs = {ext: self.root / ("result." + suffix) for ext, suffix in
                   (("json", "json"), ("markdown", "md"), ("html", "html"), ("annotations", "txt"))}
        flags = [flag for ext, path in outputs.items() for flag in ("--" + ext, str(path))]
        writer = subprocess.run([sys.executable, "-B", "-m", "coverwhy_report_writer", str(saved), *flags,
            "--patch", str(patch_path), "--source-root", str(self.root), "--analyzer-exit-code", "1"],
            cwd=Path(__file__).resolve().parent, capture_output=True)
        self.assertEqual(writer.returncode, 1, writer.stderr)
        self.assertIn(b"Fixed pycodestyle checker ran", outputs["markdown"].read_bytes())
        self.assertIn(b"::warning file=CVS/example.py,line=3", outputs["annotations"].read_bytes())
        for output in outputs.values():
            self.assertNotIn(marker.encode(), output.read_bytes())

    def test_native_syntax_and_wrong_scope_do_not_certify_clean(self):
        self.require_native()
        text = "x =\n"
        (self.root / "bad.py").write_text(text, encoding="utf-8")
        with self.assertRaises(QualityError):
            run_changed_quality(self.root, ["bad.py"], self.patch("bad.py", "x = 1\n", text),
                "pycodestyle", trusted_source_and_tools=True, max_changed_findings=50)
        (self.root / "clean.py").write_text("x = 1\n")
        gate = run_changed_quality(self.root, ["clean.py"], self.patch("bad.py", "x = 1\n", text),
            "pycodestyle", trusted_source_and_tools=True, max_changed_findings=50)
        self.assertEqual(gate["changed_quality_gate"]["status"], "fail")
        self.assertEqual(gate["status"], "inconclusive")
