"""Adversarial filesystem and output checks on disposable, local inputs."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from coverwhy_workspace import safeio
from coverwhy_workspace.__main__ import render
from coverwhy_workspace.plan import quote
from coverwhy_workspace.scan import Limits, Scan

GO = b"mode: set\nexample/x.go:3.2,4.2 2 1\n"
HERE = Path(__file__).resolve().parent


class WorkspaceScan(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()

    def put(self, name, data=GO):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_reports_only(self):
        for x in (
            "credentials.json",
            ".git/coverage.out",
            "node_modules/coverage.out",
            ".ssh/id_rsa",
            ".env",
            "package.json",
            "settings.xml",
            "user-token.xml",
            "appsettings.Production.json",
            "accessTokens.json",
            "firebase-adminsdk-key.json",
            "api-key.json",
            "secrets/result.xml",
            "kubeconfig.json",
            ".cache/results.xml",
            "terraform.tfvars.json",
        ):
            self.put(x)
        for i in range(75):
            self.put(f"a{i}.json")
        self.put("z/coverage.out")
        with patch.object(
            safeio.Directory, "read", autospec=True, return_value=GO
        ) as read:
            scan = Scan().run(self.root)
            self.assertEqual(read.call_count, 1)
            self.assertEqual(read.call_args.args[1], "coverage.out")
        self.assertFalse(scan["partial"])
        self.assertEqual([r["path"] for r in scan["reports"]], ["z/coverage.out"])
        self.assertEqual(
            len(Scan().run(self.root, ["node_modules/coverage.out"])["reports"]), 1
        )
        with self.assertRaises(ValueError):
            Scan().run(self.root / "secrets")
        with self.assertRaises(ValueError):
            Scan().run(self.root, ["credentials.json"])

    def test_fresh_reports_and_exclusive_output(self):
        with safeio.directory(self.root) as folder:
            for index in range(12):
                name = f"coverage{index}.out"
                self.put(name)
                self.assertEqual(folder.read(name, folder.stat(name), len(GO)), GO)
            folder.create("first.cw.json", b"original")
            with self.assertRaises(OSError):
                folder.create("first.cw.json", b"replacement")
            self.assertEqual((self.root / "first.cw.json").read_bytes(), b"original")

    def test_tight_limits_and_unrelated_data(self):
        self.put("a/coverage.out")
        self.put("coverage.xml", b"<project/>")
        self.put("coverage.json", b'{"name":"abc"}')
        self.put("empty.cov", b"")
        self.put("large.cov", b" " * 100)
        result = Scan(Limits(depth=0, size=64)).run(self.root)
        self.assertFalse(result["reports"])
        self.assertTrue(result["partial"])
        self.assertEqual(result["omitted"]["unrecognized or invalid"], 2)
        with patch.object(safeio.Directory, "read", side_effect=AssertionError):
            self.assertTrue(Scan(Limits(entries=2)).run(self.root)["partial"])
            self.assertTrue(Scan(Limits(seconds=0)).run(self.root)["partial"])
        self.assertTrue(Scan(Limits(probes=1)).run(self.root)["partial"])

    def test_changed_before_and_during_read(self):
        p = self.put("coverage.out")
        with safeio.directory(self.root) as folder:
            info = folder.stat(p.name)
            p.write_bytes(GO + GO)
            with self.assertRaises((OSError, ValueError)):
                folder.read(p.name, info, 1024)
            before = folder.stat(p.name)
            with (
                patch.object(folder, "stat", return_value=info),
                self.assertRaises(OSError),
            ):
                folder.read(p.name, before, 1024)

    @unittest.skipUnless(os.name == "posix", "POSIX files and links")
    def test_links_fifo_swaps(self):
        p = self.put("coverage.out")
        os.mkfifo(self.root / "pipe.cov")
        (self.root / "loop").symlink_to(self.root, target_is_directory=True)
        (self.root / "test.xml").symlink_to(p)
        os.link(p, self.root / "alias.cov")
        with patch.object(safeio.Directory, "read", side_effect=AssertionError):
            self.assertEqual(Scan().run(self.root)["reports"], [])
        with self.assertRaises(OSError):
            Scan().run(self.root / "loop")
        self.put("swap.cov")
        with safeio.directory(self.root) as folder:
            before = folder.stat("swap.cov")
            (self.root / "swap.cov").replace(self.root / "old.cov")
            (self.root / "swap.cov").symlink_to(p)
            with self.assertRaises(OSError):
                folder.read("swap.cov", before, 1024)

    def test_hostile_and_portable_paths(self):
        for name in (
            "CONOUT$",
            "com1.log",
            "A\nB",
            "nul .xml",
            "../x",
            "##[warning]x",
            "control\x1b.xml",
            "x\u202ey",
            "file:stream",
            "x<script>",
        ):
            self.assertFalse(safeio.allowed(name), name)
        for path in ("//host/share", r"\\host\share", "::warning::", "<script>"):
            with self.assertRaises(ValueError):
                safeio.validate_root(path)
        self.put("Δ/coverage.out")
        report = Scan().run(self.root)
        self.assertEqual(
            json.loads(render(report, True))["reports"][0]["path"], "Δ/coverage.out"
        )
        with patch("coverwhy_workspace.plan.os.name", "nt"):
            self.assertNotIn("calc", quote(["coverwhy", "’ ; calc ; ‘"]))
            self.assertEqual(quote(["x", "it's"]), "& 'x' 'it''s'")

    def test_timeout_and_ignored_workspace_code(self):
        self.put("coverage.out")
        self.put("coverwhy.py", b"raise RuntimeError('never import')\n")
        with patch(
            "coverwhy_workspace.scan.probe",
            side_effect=subprocess.TimeoutExpired("x", 1),
        ):
            self.assertTrue(Scan().run(self.root)["partial"])
        self.assertTrue(Scan().run(self.root)["reports"])

    def test_static_ci_and_selected_config(self):
        self.put(".github/workflows/check.yml", b"run: pytest --cov --cov-report=xml\n")
        self.put("package.json", b'{"scripts":{"test":"jest --coverage"}}')
        self.assertEqual(
            Scan(configs=True).run(self.root)["configs"][0]["outputs"], ["cobertura"]
        )
        configs = Scan(configs=True).run(self.root, ["package.json"])["configs"]
        self.assertEqual(configs[0]["commands"], ["jest"])

    @unittest.skipUnless(os.name == "posix", "POSIX command examples")
    def test_golden_transcripts(self):
        for kit in sorted((HERE / "examples/workspace-kits").glob("*/expected.txt")):
            root = kit.parent.relative_to(HERE).as_posix()
            text = ""
            for args in (
                ["scan", root + "/head"],
                ["pair", root + "/base", root + "/head"],
            ):
                text += subprocess.check_output(
                    [sys.executable, "-B", "-m", "coverwhy_workspace", *args],
                    cwd=HERE,
                    encoding="utf-8",
                )
            self.assertEqual(text, kit.read_text(encoding="utf-8"))

    @unittest.skipUnless(os.name == "posix", "replace an open path on POSIX")
    def test_replaced_by_link_during_validation(self):
        path = self.put("coverage.out")

        def substitute(data, timeout):
            path.rename(self.root / "old")
            path.symlink_to(self.root / "old")
            return ("go", "statements", "set")

        with patch("coverwhy_workspace.scan.probe", side_effect=substitute):
            result = Scan().run(self.root)
        self.assertTrue(result["partial"])
        self.assertEqual(result["reports"], [])

    def test_recheck_after_other_snapshot(self):
        path = self.put("coverage.out")
        scanner = Scan()
        with patch(
            "coverwhy_workspace.scan.probe", return_value=("go", "statements", "set")
        ):
            scanner.run(self.root)
        path.rename(self.root / "retired")
        self.put("coverage.out")
        with self.assertRaises(OSError):
            scanner.recheck(self.root)

    @unittest.skipUnless(os.name == "posix", "rename an open directory on POSIX")
    def test_forbidden_ancestor_identity_survives_rename(self):
        before = self.root / "base"
        after = self.root / "renamed"
        (before / "export").mkdir(parents=True)
        with safeio.directory(before) as source:
            before.rename(after)
            (before / "export").mkdir(parents=True)
            with self.assertRaises(ValueError):
                with safeio.directory(after / "export", forbidden=os.fstat(source.fd)):
                    self.fail("renamed input accepted as a destination")

    def test_append_during_probe_is_a_partial_scan(self):
        path = self.put("coverage.out")

        def append(data, timeout):
            with path.open("ab") as stream:
                stream.write(b"extra bytes")
            return ("go", "statements", "set")

        with patch("coverwhy_workspace.scan.probe", side_effect=append):
            result = Scan().run(self.root)
        self.assertTrue(result["partial"])
        self.assertEqual(result["reports"], [])
