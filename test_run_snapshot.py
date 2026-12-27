"""Disposable-tree tests for exact selected-report preservation (POSIX preview)."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import coverwhy_run_snapshot as snap

HERE = Path(__file__).parent
GO_BASE = (HERE / "examples/base.out").read_bytes()
GO_HEAD = (HERE / "examples/head.out").read_bytes()
PY_BASE = (HERE / "examples/python-base.json").read_bytes()
JUNIT = (HERE / "examples/diagnosis-demos/03-missing-ci-shard/reports/both.junit.xml").read_bytes()
COBERTURA = (HERE / "examples/diagnosis-demos/03-missing-ci-shard/reports/source-both.cobertura.xml").read_bytes()
LCOV = (HERE / "examples/diagnosis-demos/01-coverage-tool-upgrade/reports/base.lcov.info").read_bytes()
CANARY = "LOCAL_PRIVATE_PROJECT_CANARY"


@unittest.skipUnless(os.name == "posix", "POSIX anchored-write preview")
class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.top = Path(self.temp.name)
        self.root = self.top / CANARY
        self.root.mkdir()
        self.dest = self.top / "prior-run"
        self.write("module/baseline.out", GO_BASE)

    def write(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def plan(self, paths=("module/baseline.out",), dest=None):
        return snap.preserve(self.root, dest or self.dest, paths)

    def create(self, paths=("module/baseline.out",), dest=None):
        chosen = dest or self.dest
        token = self.plan(paths, chosen)["confirmation"]
        return snap.preserve(self.root, chosen, paths, token)

    def cli(self, *args):
        return subprocess.run([sys.executable, "-B", "-m", "coverwhy_run_snapshot", *map(str, args)],
                              cwd=HERE, capture_output=True, check=False)

    def raw_manifest(self):
        return json.loads((self.dest / "manifest.json").read_bytes())

    def rewrite_manifest(self, doc):
        raw = snap._canonical(doc)
        (self.dest / "manifest.json").write_bytes(raw)
        (self.dest / "complete.json").write_bytes(snap._canonical({
            "schema": snap.MARKER, "manifest_sha256": hashlib.sha256(raw).hexdigest()}))

    def test_multi_format_preservation_and_real_compare_after_overwrite(self):
        reports = {
            "module/baseline.out": GO_BASE,
            "module/coverage.json": PY_BASE,
            "java/results.xml": JUNIT,
            "dotnet/coverage.xml": COBERTURA,
            "web/lcov.info": LCOV,
        }
        for path, data in reports.items():
            self.write(path, data)
        planned = self.plan(list(reports))
        self.assertEqual(planned["report_count"], 5)
        self.assertFalse(self.dest.exists())
        self.assertEqual({r["format"] for r in planned["reports"]}, {
            "go", "coverage-py", "junit", "cobertura", "lcov"})
        result = snap.preserve(self.root, self.dest, reports, planned["confirmation"])
        self.assertEqual(result["status"], "preserved")
        self.assertEqual(result["run_completeness"], "unverified")
        for path, original in reports.items():
            self.assertEqual((self.dest / "reports" / path).read_bytes(), original)
        self.write("module/baseline.out", GO_HEAD)
        self.write("module/coverage.json", b"overwritten")
        self.assertEqual(snap.verify(self.dest)["status"], "verified")
        comparison = subprocess.run([sys.executable, "-B", "-m", "coverwhy",
                                     str(self.dest / "reports/module/baseline.out"),
                                     str(self.root / "module/baseline.out"), "--explain"],
                                    cwd=HERE, capture_output=True, check=False)
        self.assertEqual(comparison.returncode, 0, comparison.stderr)
        self.assertIn(b"less code was measured", comparison.stdout)
        self.assertEqual((self.dest / "reports/module/baseline.out").read_bytes(), GO_BASE)
        self.write("java/results.xml", (HERE / "examples/diagnosis-demos/03-missing-ci-shard/reports/only-a.junit.xml").read_bytes())
        junit = subprocess.run([sys.executable, "-B", "-m", "coverwhy_tests_cli", "compare",
                                str(self.dest / "reports/java/results.xml"),
                                str(self.root / "java/results.xml")],
                               cwd=HERE, capture_output=True, check=False)
        self.assertEqual(junit.returncode, 0, junit.stderr)
        self.assertIn(b"missing", junit.stdout.lower())

    def test_actual_cli_plan_create_verify_private_output(self):
        self.write("module/" + CANARY + ".out", GO_BASE)
        path = "module/" + CANARY + ".out"
        command = [self.root, self.dest, "--report", path, "--json"]
        p = self.cli("plan", *command)
        self.assertEqual(p.returncode, 0, p.stderr)
        token = json.loads(p.stdout)["confirmation"]
        c = self.cli("create", *command, "--confirm", token)
        v = self.cli("verify", self.dest, "--json")
        for proc in (p, c, v):
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertNotIn(CANARY.encode(), proc.stdout + proc.stderr)
            self.assertNotIn(str(self.top).encode(), proc.stdout + proc.stderr)
            self.assertNotIn(b"safe to merge", proc.stdout.lower())
        self.assertEqual(json.loads(v.stdout)["status"], "verified")
        local = self.raw_manifest()
        self.assertEqual(local["reports"][0]["path"], path)
        self.assertEqual(local["reports"][0]["sha256"], hashlib.sha256(GO_BASE).hexdigest())

    def test_plan_mutated_bytes_refused_without_side_effect(self):
        token = self.plan()["confirmation"]
        self.write("module/baseline.out", GO_HEAD)
        with self.assertRaises(ValueError):
            snap.preserve(self.root, self.dest, ["module/baseline.out"], token)
        self.assertFalse(self.dest.exists())

    def test_same_bytes_replaced_identity_refused(self):
        token = self.plan()["confirmation"]
        before = self.root / "module/baseline.out"
        replacement = before.with_name("new.out")
        replacement.write_bytes(GO_BASE)
        os.replace(replacement, before)
        with self.assertRaises(ValueError):
            snap.preserve(self.root, self.dest, ["module/baseline.out"], token)
        self.assertFalse(self.dest.exists())

    def test_confirmation_binds_destination_and_selected_names(self):
        self.write("module/second.out", GO_BASE)
        token = self.plan()["confirmation"]
        for path, dest in [("module/second.out", self.dest),
                           ("module/baseline.out", self.top / "other")]:
            with self.assertRaises(ValueError):
                snap.preserve(self.root, dest, [path], token)
            self.assertFalse(dest.exists())

    def test_same_content_distinct_shards_not_collapsed(self):
        self.write("module/second.out", GO_BASE)
        out = self.create(["module/second.out", "module/baseline.out"])
        self.assertEqual(out["report_count"], 2)
        self.assertEqual(snap.verify(self.dest)["report_count"], 2)

    def test_repeated_duplicate_and_case_alias_paths_rejected(self):
        self.write("Module/second.out", GO_BASE)
        for paths in [["module/baseline.out"] * 2,
                      ["module/baseline.out", "Module/second.out"]]:
            with self.assertRaises(ValueError):
                self.plan(paths)
        self.assertFalse(self.dest.exists())

    def test_selection_bounds_and_private_path_policy(self):
        for paths in [[], [".." + "/outside.out"], ["/etc/coverage.out"],
                      ["module//baseline.out"], [".git/report.out"],
                      ["private-key.out"], ["x.out"] * (snap.MAX_REPORTS + 1)]:
            with self.subTest(paths=paths), self.assertRaises(ValueError):
                self.plan(paths)
        self.assertFalse(self.dest.exists())

    def test_unsupported_report_safely_rejected(self):
        self.write("package.json", b'{"name":"example"}')
        self.write("bad.json", b'{"not_coverage":true}')
        self.write("partial.xml", b"<testsuite>")
        for path in ["package.json", "bad.json", "partial.xml"]:
            proc = self.cli("plan", self.root, self.dest, "--report", path)
            self.assertEqual(proc.returncode, 2)
            self.assertNotIn(path.encode(), proc.stderr)
            self.assertFalse(self.dest.exists())

    def test_limits_reject_before_output(self):
        self.write("module/second.out", GO_BASE)
        with patch.object(snap, "MAX_FILE", len(GO_BASE) - 1), self.assertRaises(ValueError):
            self.plan()
        with patch.object(snap, "MAX_TOTAL", len(GO_BASE) + 1), self.assertRaises(ValueError):
            self.plan(["module/baseline.out", "module/second.out"])
        with patch.object(snap, "MAX_TREE_ENTRIES", 4), self.assertRaises(ValueError):
            self.plan()
        self.assertFalse(self.dest.exists())

    def test_existing_destination_untouched_and_inside_destination_rejected(self):
        self.dest.mkdir()
        sentinel = self.dest / "sentinel"
        sentinel.write_bytes(b"preserve me")
        with self.assertRaises(ValueError):
            self.plan()
        self.assertEqual(list(self.dest.iterdir()), [sentinel])
        self.assertEqual(sentinel.read_bytes(), b"preserve me")
        with self.assertRaises(ValueError):
            self.plan(dest=self.root / "inside")
        self.assertFalse((self.root / "inside").exists())

    def test_existing_destination_created_after_plan_untouched(self):
        token = self.plan()["confirmation"]
        self.dest.mkdir()
        sentinel = self.dest / "sentinel"
        sentinel.write_bytes(b"unchanged")
        with self.assertRaises(ValueError):
            snap.preserve(self.root, self.dest, ["module/baseline.out"], token)
        self.assertEqual(sentinel.read_bytes(), b"unchanged")
        self.assertEqual(len(list(self.dest.iterdir())), 1)

    def test_destination_symlink_ancestor_and_link_target_rejected(self):
        other = self.top / "other"
        other.mkdir()
        alias = self.top / "alias"
        alias.symlink_to(other, target_is_directory=True)
        dangling = self.top / "dangling"
        dangling.symlink_to(self.top / "not-created", target_is_directory=True)
        for dest in [alias / "new", alias, dangling]:
            with self.assertRaises((OSError, ValueError)):
                self.plan(dest=dest)
        self.assertFalse((other / "new").exists())
        self.assertFalse((self.top / "not-created").exists())

    def test_root_and_ancestor_links_rejected(self):
        alias = self.top / "alias"
        alias.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises((OSError, ValueError)):
            snap.preserve(alias, self.dest, ["module/baseline.out"])
        (self.root / "linked").symlink_to(self.root / "module", target_is_directory=True)
        with self.assertRaises((OSError, ValueError)):
            self.plan(["linked/baseline.out"])
        self.assertFalse(self.dest.exists())

    def test_selected_link_hardlink_fifo_refused(self):
        origin = self.root / "module/baseline.out"
        (self.root / "link.out").symlink_to(origin)
        os.link(origin, self.root / "hard.out")
        os.mkfifo(self.root / "fifo.out")
        for path in ["link.out", "hard.out", "fifo.out"]:
            with self.assertRaises((OSError, ValueError)):
                self.plan([path])
        self.assertFalse(self.dest.exists())

    def test_group_writable_destination_parent_rejected(self):
        parent = self.top / "shared-dir"
        parent.mkdir()
        parent.chmod(0o770)
        with self.assertRaises(ValueError):
            self.plan(dest=parent / "snapshot")
        self.assertFalse((parent / "snapshot").exists())

    def test_private_output_permissions(self):
        self.create()
        for path in [self.dest, *self.dest.rglob("*")]:
            self.assertEqual(path.stat().st_mode & 0o077, 0)
        (self.dest / "reports/module/baseline.out").chmod(0o644)
        with self.assertRaises(ValueError):
            snap.verify(self.dest)

    def test_partial_write_never_creates_completion_marker(self):
        token = self.plan()["confirmation"]
        real_write = os.write
        calls = []
        def broken(fd, data):
            calls.append(len(data))
            if len(calls) == 1:
                return real_write(fd, data[:2])
            raise OSError("simulated no space")
        with patch.object(snap.os, "write", side_effect=broken), self.assertRaises(OSError):
            snap.preserve(self.root, self.dest, ["module/baseline.out"], token)
        self.assertTrue(self.dest.is_dir())
        self.assertFalse((self.dest / "complete.json").exists())
        self.assertEqual((self.dest / "reports/module/baseline.out").read_bytes(), GO_BASE[:2])
        with self.assertRaises(ValueError):
            snap.verify(self.dest)
        with self.assertRaises(ValueError):
            self.plan()

    def test_partial_completion_marker_fails_verification(self):
        token = self.plan()["confirmation"]
        real = snap._write
        def break_marker(parent, name, data):
            if name == "complete.json":
                fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                             0o600, dir_fd=parent.fd)
                try:
                    os.write(fd, data[:5])
                finally:
                    os.close(fd)
                raise OSError("simulated interrupted marker write")
            real(parent, name, data)
        with patch.object(snap, "_write", side_effect=break_marker), self.assertRaises(OSError):
            snap.preserve(self.root, self.dest, ["module/baseline.out"], token)
        self.assertTrue((self.dest / "complete.json").exists())
        with self.assertRaises(ValueError):
            snap.verify(self.dest)

    def test_mutation_during_creation_detected_before_marker(self):
        token = self.plan()["confirmation"]
        real = snap._write
        def mutate(parent, name, data):
            real(parent, name, data)
            if name == "manifest.json":
                self.write("module/baseline.out", GO_HEAD)
        with patch.object(snap, "_write", side_effect=mutate), self.assertRaises(ValueError):
            snap.preserve(self.root, self.dest, ["module/baseline.out"], token)
        self.assertFalse((self.dest / "complete.json").exists())
        with self.assertRaises(ValueError):
            snap.verify(self.dest)

    def test_directory_replacement_detected_before_marker(self):
        token = self.plan()["confirmation"]
        real = snap._write
        moved = self.top / "moved"
        def mutate(parent, name, data):
            real(parent, name, data)
            if name == "manifest.json":
                self.dest.rename(moved)
                self.dest.mkdir(mode=0o700)
                (self.dest / "sentinel").write_bytes(b"do not touch")
        with patch.object(snap, "_write", side_effect=mutate), self.assertRaises((ValueError, OSError)):
            snap.preserve(self.root, self.dest, ["module/baseline.out"], token)
        self.assertEqual((self.dest / "sentinel").read_bytes(), b"do not touch")
        self.assertFalse((moved / "complete.json").exists())

    def test_exclusive_file_collision_never_overwrites(self):
        token = self.plan()["confirmation"]
        real = snap._write
        def collision(parent, name, data):
            if name == "baseline.out":
                fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                             0o600, dir_fd=parent.fd)
                try:
                    os.write(fd, b"collision sentinel")
                finally:
                    os.close(fd)
            real(parent, name, data)
        with patch.object(snap, "_write", side_effect=collision), self.assertRaises(FileExistsError):
            snap.preserve(self.root, self.dest, ["module/baseline.out"], token)
        self.assertEqual((self.dest / "reports/module/baseline.out").read_bytes(), b"collision sentinel")
        self.assertFalse((self.dest / "complete.json").exists())

    def test_verify_rejects_modified_extra_missing_or_linked_file(self):
        self.create()
        file = self.dest / "reports/module/baseline.out"
        original = file.read_bytes()
        file.write_bytes(GO_HEAD)
        with self.assertRaises((OSError, ValueError)):
            snap.verify(self.dest)
        file.write_bytes(original)
        self.assertEqual(snap.verify(self.dest)["status"], "verified")
        extra = file.with_name("extra.out")
        extra.write_bytes(original)
        with self.assertRaises(ValueError):
            snap.verify(self.dest)
        extra.unlink()
        file.unlink()
        with self.assertRaises(ValueError):
            snap.verify(self.dest)
        file.symlink_to(self.root / "module/baseline.out")
        with self.assertRaises((OSError, ValueError)):
            snap.verify(self.dest)

    def test_mutate_earlier_preserved_file_during_later_verification(self):
        self.write("module/second.out", GO_BASE)
        self.create(["module/baseline.out", "module/second.out"])
        first = self.dest / "reports/module/baseline.out"
        real = snap.formats.identify
        count = 0
        def mutate(data):
            nonlocal count
            count += 1
            if count == 2:
                first.write_bytes(GO_HEAD)
            return real(data)
        with patch.object(snap.formats, "identify", side_effect=mutate), self.assertRaises((OSError, ValueError)):
            snap.verify(self.dest)

    def test_marker_tamper_and_incomplete_marker_refused(self):
        self.create()
        marker = self.dest / "complete.json"
        original = marker.read_bytes()
        marker.write_bytes(original[:10])
        with self.assertRaises(ValueError):
            snap.verify(self.dest)
        marker.write_bytes(original)
        self.assertEqual(snap.verify(self.dest)["status"], "verified")
        marker.unlink()
        with self.assertRaises(ValueError):
            snap.verify(self.dest)

    def test_forged_manifest_prefix_missing_report_not_accepted(self):
        self.create()
        doc = self.raw_manifest()
        forged = dict(doc["reports"][0])
        forged["slot"] = 2
        forged["path"] += "/missing.out"
        doc["reports"].append(forged)
        doc["total_bytes"] += forged["bytes"]
        self.rewrite_manifest(doc)
        with self.assertRaises(ValueError):
            snap.verify(self.dest)

    def test_forged_manifest_wrong_signature_and_scope_refused(self):
        self.create()
        doc = self.raw_manifest()
        doc["reports"][0].update(format="lcov", unit="lines", mode="")
        self.rewrite_manifest(doc)
        with self.assertRaises(ValueError):
            snap.verify(self.dest)
        doc["run_completeness"] = "complete"
        self.rewrite_manifest(doc)
        with self.assertRaises(ValueError):
            snap.verify(self.dest)

    def test_no_implicit_selection_or_copy(self):
        private = self.write("module/other.out", b"unrecognized private data")
        self.create()
        self.assertTrue(private.exists())
        self.assertFalse((self.dest / "reports/module/other.out").exists())

    def test_unsupported_platform_explicit_failure_before_writes(self):
        with patch.object(snap.os, "name", "nt"), self.assertRaises(ValueError):
            self.plan()
        self.assertFalse(self.dest.exists())

    def test_destination_parent_replacement_after_plan(self):
        parent = self.top / "parent"
        parent.mkdir()
        dest = parent / "new"
        token = self.plan(dest=dest)["confirmation"]
        parent.rename(self.top / "old-parent")
        parent.mkdir()
        with self.assertRaises(ValueError):
            snap.preserve(self.root, dest, ["module/baseline.out"], token)
        self.assertFalse(dest.exists())

    def test_user_argv_error_does_not_echo_paths(self):
        proc = self.cli("plan", self.root, self.dest, "--report", "wrong.out", "--" + CANARY)
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn(CANARY.encode(), proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
