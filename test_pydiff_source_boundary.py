"""Static candidate source identity controls; no external/user file is opened."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import pydiff

ROOT = Path(__file__).resolve().parent


class SourceBoundary(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.outside = self.root / "outside"
        self.outside.mkdir()
        self.source = self.outside / "probe.py"
        self.source.write_text("x = 2\n")
        self.candidate = self.root / "candidate"
        self.candidate.mkdir()
        report = json.dumps({"meta": {"format": 3, "version": "7.18.0", "branch_coverage": False},
                             "files": {"probe.py": {"executed_lines": [1], "missing_lines": []}}})
        self.base, self.head, self.diff = (self.root / f for f in ("base.json", "head.json", "change.diff"))
        self.base.write_text(report)
        self.head.write_text(report)
        self.diff.write_text("diff --git a/probe.py b/probe.py\n--- a/probe.py\n+++ b/probe.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n")

    def run_cli(self, source):
        return subprocess.run([sys.executable, str(ROOT / "coverwhy.py"), str(self.base), str(self.head),
                               "--diff", str(self.diff), "--source-root", str(source), "--json"],
                              capture_output=True, text=True)

    def assert_rejected(self, root, message):
        with patch.object(pydiff.os, "open", side_effect=AssertionError("unsafe path opened")):
            with self.assertRaisesRegex(ValueError, message):
                pydiff._read_source_bytes(root, "probe.py")
        result = self.run_cli(root)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn(message, result.stderr)
        self.assertEqual(result.stdout, "")

    def test_regular_source_crlf_bom(self):
        for data in (b"x = 2\n", b"x = 2\r\n", b"\xef\xbb\xbfx = 2\n"):
            with self.subTest(data=data):
                (self.candidate / "probe.py").write_bytes(data)
                result = self.run_cli(self.candidate)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout)["summary"]["changed_line_coverage_pct"], 100.0)

    def test_hardlink_outside_rejected_before_open(self):
        try:
            os.link(self.source, self.candidate / "probe.py")
        except OSError as exc:
            self.skipTest(f"hardlinks unavailable: {exc}")
        self.assert_rejected(self.candidate, "single-link source file")

    def add_symlink(self, link, target, directory=False):
        try:
            link.symlink_to(target, target_is_directory=directory)
        except OSError as exc:
            self.skipTest(f"symlinks unavailable: {exc}")

    def test_leaf_outside_link_rejected_before_open(self):
        self.add_symlink(self.candidate / "probe.py", self.source)
        self.assert_rejected(self.candidate, "outside --source-root")

    def test_root_link_rejected_before_open(self):
        alias = self.root / "alias"
        self.add_symlink(alias, self.outside, directory=True)
        self.assert_rejected(alias, "must not be a symbolic link")

    def test_inside_alias_rejected_before_open(self):
        other = self.candidate / "other.py"
        other.write_text("x = 2\n")
        self.add_symlink(self.candidate / "probe.py", other)
        self.assert_rejected(self.candidate, "symbolic link")

    def test_subdirectory_alias_rejected_before_open(self):
        self.add_symlink(self.candidate / "nested", self.outside, directory=True)
        with patch.object(pydiff.os, "open", side_effect=AssertionError("unsafe path opened")):
            with self.assertRaisesRegex(ValueError, "symbolic link"):
                pydiff._read_source_bytes(self.candidate, "nested/probe.py")

    def test_parent_swap_after_static_check_cannot_read_outside_marker(self):
        nested = self.candidate / "nested"
        nested.mkdir()
        (nested / "probe.py").write_bytes(b"original\n")
        original = pydiff._safe_source_file

        def swapped(root, name):
            found = original(root, name)
            nested.rename(self.candidate / "original-nested")
            self.add_symlink(nested, self.outside, directory=True)
            return found

        with patch.object(pydiff, "_safe_source_file", side_effect=swapped):
            with self.assertRaisesRegex(ValueError, "bounded, unlinked"):
                pydiff._read_source_bytes(self.candidate, "nested/probe.py")

    def test_parent_alias_private_and_oversized_source_fail(self):
        # Use actual lexical root paths, not aliases above the root.
        source_root = self.root.resolve()
        nested = self.candidate / "nested"
        nested.mkdir()
        (nested / "probe.py").write_bytes(b"x = 2\n")
        alias = source_root / "parent-alias"
        self.add_symlink(alias, self.candidate, directory=True)
        private = source_root / ".ssh"
        private.mkdir()
        (private / "probe.py").write_bytes(b"x = 2\n")
        (self.candidate / "probe.py").write_bytes(b"x = 2\n" + b" " * (8 * 1024 * 1024))
        for root in (alias / "nested", private, self.candidate):
            with self.subTest(root=root), self.assertRaisesRegex(ValueError, "bounded, unlinked"):
                pydiff._read_source_bytes(root, "probe.py")

    def test_private_path_rejected_before_any_metadata_probe(self):
        private = self.root / ".ssh"
        private.mkdir()
        (private / "probe.py").write_text("harmless private path control\n")
        with patch.object(Path, "lstat", side_effect=AssertionError("private metadata probed")):
            with self.assertRaisesRegex(ValueError, "bounded, unlinked"):
                pydiff._read_source_bytes(private, "probe.py")

    def test_missing_source_stays_advisory(self):
        self.assertIsNone(pydiff._read_source_bytes(self.candidate, "probe.py"))
        result = self.run_cli(self.candidate)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("source file not found", json.loads(result.stdout)["source_warnings"][0])


if __name__ == "__main__":
    unittest.main()
