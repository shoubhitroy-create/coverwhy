"""Explicit external checker capture safety tests with self-authored fixtures."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from coverwhy_external_adapter import (
    ExternalAdapterError, _platform_supported, run_trusted_external,
)


@unittest.skipUnless(_platform_supported(), "requires supported POSIX process group ownership")
class ExternalAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="cw-adapter-test-")
        self.addCleanup(self.temp.cleanup)
        # Resolve only the fresh test directory, never a caller-selected path.
        self.root = Path(self.temp.name).resolve()
        self.source = self.root / "project"
        self.source.mkdir()
        (self.source / "unit.py").write_bytes(b"result = 3\n")
        self.executable = self.root / "checker"

    def script(self, code):
        self.executable.write_bytes(f"#!{Path(sys.executable).resolve()} -I\n".encode() + code.encode("utf-8"))
        self.executable.chmod(0o700)
        return hashlib.sha256(self.executable.read_bytes()).hexdigest()

    def invoke(self, expected, args=(), paths=("unit.py",), **kwargs):
        return run_trusted_external(self.executable, expected, args, paths, self.source,
                                    attest_execution=True, **kwargs)

    def test_literal_argv_copied_executable_and_sources_minimal_environment(self):
        code = """
import json, os, pathlib, sys
p = pathlib.Path(sys.argv[-1])
print(json.dumps({"args":sys.argv[1:], "source":p.read_text(),
                  "credential_present":"CANARY_EXTERNAL_TOKEN" in os.environ,
                  "path":os.environ.get("PATH"),
                  "cwd":str(pathlib.Path.cwd()), "exe":sys.argv[0]}))
"""
        digest = self.script(code)
        value = "literal ; echo nope $(bad) & < >"
        with patch.dict(os.environ, {"CANARY_EXTERNAL_TOKEN": "secret-canary",
                                     "PATH": "/untrusted/path", "PYTHONPATH": "/untrusted/modules"}):
            result = self.invoke(digest, [value])
        raw = json.loads(result.stdout)
        self.assertEqual(raw["args"], [value, "./unit.py"])
        self.assertEqual(raw["source"], "result = 3\n")
        self.assertFalse(raw["credential_present"])
        self.assertEqual(raw["path"], "")
        self.assertNotEqual(raw["cwd"], str(self.source))
        self.assertNotEqual(raw["exe"], str(self.executable))
        receipt = result.receipt
        self.assertEqual(receipt["executable_sha256"], digest)
        self.assertEqual(receipt["stdout_sha256"], hashlib.sha256(result.stdout).hexdigest())
        self.assertEqual(receipt["source_files"], [{"path": "unit.py", "sha256": hashlib.sha256(b"result = 3\n").hexdigest(), "bytes": 11}])
        self.assertEqual(receipt["isolation"], "copied_sources_not_os_sandbox")
        self.assertFalse(receipt["report_provenance_verified"])
        self.assertNotIn(value, json.dumps(receipt))
        self.assertNotIn(str(self.executable), json.dumps(receipt))
        self.assertEqual((self.source / "unit.py").read_bytes(), b"result = 3\n")
        self.assertFalse(Path(raw["cwd"]).exists())

    def test_sha_and_attestation_preflight_no_launch(self):
        marker = self.root / "would-have-run"
        digest = self.script("import sys,pathlib\npathlib.Path(sys.argv[1]).write_text('run')\nprint('{}')\n")
        with self.assertRaisesRegex(ExternalAdapterError, "SHA-256 mismatch"):
            self.invoke("0" * 64, [str(marker)])
        self.assertFalse(marker.exists())
        with self.assertRaisesRegex(ExternalAdapterError, "attest"):
            run_trusted_external(self.executable, digest, [str(marker)], ["unit.py"], self.source)
        self.assertFalse(marker.exists())
        with self.assertRaisesRegex(ExternalAdapterError, "absolute"):
            run_trusted_external(Path("checker"), digest, [], ["unit.py"], self.source, attest_execution=True)

    def test_unsupported_platform_rejects_before_launch(self):
        digest = self.script("raise RuntimeError('not launched')\n")
        with patch("coverwhy_external_adapter._platform_supported", return_value=False):
            with self.assertRaisesRegex(ExternalAdapterError, "saved report"):
                self.invoke(digest)

    def test_rejects_invalid_scope_paths_aliases_and_argv_before_launch(self):
        digest = self.script("raise RuntimeError('not launched')\n")
        for paths in (["../unit.py"], ["/unit.py"], ["a\\b"], ["unit.py", "Unit.py"],
                      ["caf\u00e9/file.py", "cafe\u0301/other.py"], ["one", "one/two"],
                      ["one/two", "one"], ["unit.py", "unit.py"], [".git/config"], []):
            with self.subTest(paths=paths), self.assertRaises(ExternalAdapterError):
                self.invoke(digest, paths=paths)
        for args in (["bad\x00arg"], ["bad\narg"], ["x" * 4097], ["x"] * 129, "not a sequence of tokens"):
            with self.subTest(args_type=type(args)), self.assertRaises(ExternalAdapterError):
                self.invoke(digest, args=args)

    def test_rejects_linked_executable_and_linked_source(self):
        digest = self.script("print('{}')\n")
        alias = self.root / "alias"
        alias.symlink_to(self.executable)
        with self.assertRaises(ExternalAdapterError):
            run_trusted_external(alias, digest, [], ["unit.py"], self.source, attest_execution=True)
        link = self.source / "linked.py"
        link.symlink_to(self.source / "unit.py")
        with self.assertRaises(ExternalAdapterError):
            self.invoke(digest, paths=[link.name])
        hard = self.source / "hard.py"
        os.link(self.source / "unit.py", hard)
        with self.assertRaises(ExternalAdapterError):
            self.invoke(digest, paths=[hard.name])
        linked_root = self.root / "linked-root"
        linked_root.symlink_to(self.source, target_is_directory=True)
        with self.assertRaises(ExternalAdapterError):
            run_trusted_external(self.executable, digest, [], ["unit.py"], linked_root, attest_execution=True)

    def test_source_mutation_and_extra_output_file_rejected(self):
        digest = self.script("import pathlib,sys\np=pathlib.Path(sys.argv[-1]);p.chmod(0o600);p.write_text('mutated')\nprint('{}')\n")
        with self.assertRaisesRegex(ExternalAdapterError, "source snapshot changed"):
            self.invoke(digest)
        self.assertEqual((self.source / "unit.py").read_bytes(), b"result = 3\n")
        digest = self.script("import pathlib\npathlib.Path('unexpected').write_text('extra')\nprint('{}')\n")
        with self.assertRaisesRegex(ExternalAdapterError, "source inventory"):
            self.invoke(digest)

    def test_stdout_and_stderr_bounds_and_no_raw_stderr(self):
        digest = self.script("import os\nos.write(1,b'x'*4096)\n")
        with patch("coverwhy_external_adapter.MAX_STDOUT_BYTES", 128), self.assertRaisesRegex(ExternalAdapterError, "output limit"):
            self.invoke(digest)
        digest = self.script("import sys\nsys.stderr.write('redaction-canary')\nprint('{}')\n")
        with self.assertRaisesRegex(ExternalAdapterError, "stderr") as raised:
            self.invoke(digest)
        self.assertNotIn("redaction-canary", str(raised.exception))
        digest = self.script("import os\nos.write(2,b'x'*4096)\nprint('{}')\n")
        with patch("coverwhy_external_adapter.MAX_STDERR_BYTES", 128), self.assertRaisesRegex(ExternalAdapterError, "output limit"):
            self.invoke(digest)

    def test_exit_status_and_empty_output(self):
        digest = self.script("print('{}')\nraise SystemExit(1)\n")
        self.assertEqual(self.invoke(digest).receipt["exit_code"], 1)
        digest = self.script("print('{}')\nraise SystemExit(2)\n")
        with self.assertRaisesRegex(ExternalAdapterError, "expected status"):
            self.invoke(digest)
        digest = self.script("pass\n")
        with self.assertRaisesRegex(ExternalAdapterError, "no diagnostic report"):
            self.invoke(digest)

    def test_native_adapter_timeout_kills_ordinary_descendant_group(self):
        marker = self.root / "heartbeat"
        digest = self.script("""
import os, pathlib, sys, time
if os.fork() == 0:
    with pathlib.Path(sys.argv[1]).open('ab', buffering=0) as marker:
        while True:
            marker.write(b'x')
            time.sleep(.03)
else:
    while True:
        time.sleep(.03)
""")
        with self.assertRaisesRegex(ExternalAdapterError, "time limit"):
            self.invoke(digest, [str(marker)], timeout_seconds=1)
        self.assertTrue(marker.exists())
        size = marker.stat().st_size
        self.assertGreater(size, 0)
        time.sleep(.2)
        self.assertEqual(marker.stat().st_size, size)

    def test_native_adapter_descendant_output_after_exit_fails_closed(self):
        marker = self.root / "heartbeat-after-exit"
        digest = self.script("""
import os, pathlib, sys, time
if os.fork() == 0:
    with pathlib.Path(sys.argv[1]).open('ab', buffering=0) as marker:
        while True:
            marker.write(b'x')
            time.sleep(.03)
else:
    time.sleep(.15)
    print('{}', flush=True)
""")
        with self.assertRaisesRegex(ExternalAdapterError, "open descendant output pipes"):
            self.invoke(digest, [str(marker)], timeout_seconds=2)
        self.assertTrue(marker.exists())
        size = marker.stat().st_size
        time.sleep(.2)
        self.assertEqual(marker.stat().st_size, size)

    def test_source_byte_limits_and_real_script_shebang(self):
        digest = self.script("print('{}')\n")
        with patch("coverwhy_external_adapter.MAX_FILE_BYTES", 4), self.assertRaises(ExternalAdapterError):
            self.invoke(digest)
        with patch("coverwhy_external_adapter.MAX_SOURCE_BYTES", 4), self.assertRaisesRegex(ExternalAdapterError, "aggregate"):
            self.invoke(digest)
        self.executable.write_bytes(b"#!/usr/bin/env python3\nprint('{}')\n")
        digest = hashlib.sha256(self.executable.read_bytes()).hexdigest()
        with self.assertRaisesRegex(ExternalAdapterError, "interpreter discovery"):
            self.invoke(digest)

    def test_digest_pinned_copy_not_original_path_after_preflight(self):
        from coverwhy_external_adapter import _verified_executable
        digest = self.script("print('{}')\n")
        def verified_then_replaced(executable, expected):
            data = _verified_executable(executable, expected)
            executable.write_text("#!/bin/sh\nexit 71\n", encoding="utf-8")
            return data
        with patch("coverwhy_external_adapter._verified_executable", verified_then_replaced):
            result = self.invoke(digest)
        self.assertEqual(result.stdout, b"{}\n")
        self.assertEqual(result.receipt["executable_sha256"], digest)

    def test_original_source_mutation_is_detected_not_claimed_prevented(self):
        digest = self.script("import pathlib,sys\npathlib.Path(sys.argv[1]).write_text('changed outside copy')\nprint('{}')\n")
        with self.assertRaisesRegex(ExternalAdapterError, "source snapshot changed"):
            self.invoke(digest, [str(self.source / "unit.py")])
        # Explicitly trusted code has caller privileges. The check detects
        # this mutation but does not claim OS enforcement or undo the action.
        self.assertEqual((self.source / "unit.py").read_text(), "changed outside copy")

    def test_leading_hyphen_source_is_literal_relative_argument(self):
        (self.source / "-flag.py").write_bytes(b"x = 1\n")
        digest = self.script("import json,sys\nprint(json.dumps(sys.argv[1:]))\n")
        self.assertEqual(json.loads(self.invoke(digest, paths=["-flag.py"]).stdout), ["./-flag.py"])


if __name__ == "__main__":
    unittest.main()
