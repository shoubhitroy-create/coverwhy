"""Exercise the real CLI, safe-open layer and formats on controlled snapshots."""

import hashlib
import io
import json
import os
from pathlib import Path
import shlex
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from coverwhy_workspace.__main__ import main
from coverwhy_workspace.formats import identify
from coverwhy_workspace.safeio import Directory


def go(hits=1, mode="count"):
    return f"mode: {mode}\nmod/p.go:1.1,2.3 1 {hits}\n".encode()


def junit(name):
    return f'<testsuite name="unit"><testcase classname="C" name="{name}"/></testsuite>'.encode()


class WorkspacePlanTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        # Resolve system-provided aliases such as /var on macOS, before introducing
        # our own symlinks. Do not let the caller's temp directory affect the test.
        self.root = Path(folder.name).resolve()
        self.base = self.root / "base"
        self.head = self.root / "head"
        self.base.mkdir()
        self.head.mkdir()
        self.inventory = self.root / "before.cw.json"
        # Only replace the subprocess boundary. All real report validators run.
        probe = patch(
            "coverwhy_workspace.scan.probe", lambda data, timeout: identify(data)
        )
        probe.start()
        self.addCleanup(probe.stop)

    def invoke(self, *args, code=0, human=False):
        stdout, stderr = io.StringIO(), io.StringIO()
        argv = [str(arg) for arg in args]
        if not human:
            argv.append("--json")
        with redirect_stdout(stdout), redirect_stderr(stderr):
            status = main(argv)
        out, err = stdout.getvalue(), stderr.getvalue()
        self.assertEqual(status, code, out + err)
        if code == 2:
            self.assertEqual(out, "")
            self.assertIn("error", json.loads(err))
            return err
        self.assertEqual(err, "")
        return out if human else json.loads(out)

    def snapshots(self, name="coverage.out"):
        for root, hits in ((self.base, 1), (self.head, 0)):
            report = root / name
            report.parent.mkdir(parents=True, exist_ok=True)
            report.write_bytes(go(hits))

    def pair(self, *flags, **kwargs):
        return self.invoke("pair", self.base, self.head, *flags, **kwargs)

    def manifest(self, *flags, **kwargs):
        return self.invoke(
            "manifest", self.base, "--output", self.inventory, *flags, **kwargs
        )

    def test_portable_sha256_and_unknowns(self):
        self.snapshots("mod/coverage.out")
        self.manifest()
        raw = self.inventory.read_bytes()
        self.assertNotIn(str(self.root).encode(), raw)
        data = json.loads(raw)
        self.assertEqual(
            data["run"], dict(label=None, commit=None, tool=None, config_id=None)
        )
        self.assertEqual(
            data["reports"],
            [
                {
                    "path": "mod/coverage.out",
                    "format": "go",
                    "unit": "statements",
                    "mode": "count",
                    "size": len(go()),
                    "sha256": hashlib.sha256(go()).hexdigest(),
                }
            ],
        )
        # Relocation must not depend on the original absolute report root.
        self.base = self.base.rename(self.root / "other checkout")
        (match,) = self.pair("--base-manifest", self.inventory)["matches"]
        self.assertEqual(match["status"], "exact")
        self.assertTrue(match["argv"])

    def test_same_size_content_change_blocks_comparison(self):
        self.snapshots()
        self.manifest()
        (self.base / "coverage.out").write_bytes(go(2))
        result = self.pair("--base-manifest", self.inventory, code=1)
        self.assertIn("SHA-256", str(result["warnings"]))
        (match,) = result["matches"]
        self.assertEqual(match["status"], "blocked")
        self.assertIsNone(match["argv"])

    def test_declared_producer_drift(self):
        self.snapshots()
        second = self.root / "after.cw.json"
        self.manifest(
            "--config-id",
            "linux",
            "--tool",
            "Go 1.23",
            "--label",
            "first",
            "--commit",
            "a" * 40,
        )
        self.invoke(
            "manifest",
            self.head,
            "--output",
            second,
            "--tool",
            "Go 1.24",
            "--config-id",
            "windows",
            "--commit",
            "b" * 40,
        )
        data = self.pair(
            "--base-manifest", self.inventory, "--head-manifest", second, code=1
        )
        self.assertEqual(data["runs"][0]["label"], "first")
        self.assertEqual(data["runs"][1]["commit"], "b" * 40)
        self.assertIn("tool", str(data["warnings"]))
        self.assertIn("config", str(data["warnings"]))
        self.assertIsNone(data["matches"][0]["argv"])

    def test_inventory_is_evidence_never_a_source_of_paths(self):
        self.snapshots()
        self.manifest()
        content = json.loads(self.inventory.read_bytes())
        content["reports"][0]["path"] = "../UNTRUSTED.xml"
        self.inventory.write_text(json.dumps(content), encoding="utf-8")
        result = self.pair("--base-manifest", self.inventory, code=1)
        self.assertNotIn("UNTRUSTED", json.dumps(result))
        self.assertIsNone(result["matches"][0]["argv"])
        for raw in (
            '{"schema":1,"schema":1}',
            "[]",
            '{"kind":"inventory"}',
            "[" * 2000,
        ):
            self.inventory.write_text(raw, encoding="utf-8")
            self.pair("--base-manifest", self.inventory, code=2)

    def test_new_destination_required_outside_scanned_tree(self):
        self.snapshots()
        for destination in (
            self.base / "coverage.out",
            self.base / "extra.cw.json",
            self.head / ".." / "base" / "extra.cw.json",
        ):
            self.invoke("manifest", self.base, "--output", destination, code=2)
        self.assertEqual((self.base / "coverage.out").read_bytes(), go())
        self.assertFalse((self.base / "extra.cw.json").exists())
        self.inventory.write_bytes(b"kept")
        self.manifest(code=2)
        self.assertEqual(self.inventory.read_bytes(), b"kept")

    def test_linked_destination_or_ancestor(self):
        target = self.root / "nonexistent.cw.json"
        alias = self.root / "alias"
        try:
            self.inventory.symlink_to(target)
            alias.symlink_to(self.head, target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"Symlinks unavailable: {exc}")
        self.manifest(code=2)
        self.assertFalse(target.exists())
        self.invoke("manifest", self.base, "--output", alias / "new.cw.json", code=2)
        self.assertFalse((self.head / "new.cw.json").exists())
        target.write_bytes(b"{}")
        self.pair("--base-manifest", self.inventory, code=2)

    def test_reject_user_supplied_meta_injection(self):
        for flag, value in (
            ("--commit", "not-a-full-id"),
            ("--label", "::warning::X"),
            ("--tool", "EXAMPLE\nend"),
            ("--config-id", "../EXAMPLE"),
        ):
            error = self.manifest(flag, value, code=2)
            self.assertNotIn(value, error)
            self.assertFalse(self.inventory.exists())

    def test_moved_reports_and_duplicate_contents_suppress_commands(self):
        (self.base / "one").mkdir()
        (self.head / "two").mkdir()
        (self.base / "one" / "coverage.out").write_bytes(go())
        (self.head / "two" / "coverage.out").write_bytes(go(0))
        (match,) = self.pair()["matches"]
        self.assertEqual(match["status"], "plausible")
        self.assertIsNone(match["argv"])
        self.snapshots("one/coverage.out")
        matches = self.pair()["matches"]
        self.assertEqual(matches[0]["status"], "ambiguous")
        self.assertEqual(matches[1]["status"], "unmatched")
        self.assertTrue(all(m["argv"] is None for m in matches))

    def test_incompatible_units_go_modes_and_missing_reports(self):
        self.snapshots()
        (self.head / "coverage.out").write_bytes(go(0, mode="set"))
        (self.base / "results.xml").write_bytes(junit("x"))
        (self.head / "results.xml").write_bytes(b"SF:lib.js\nDA:1,1\nend_of_record\n")
        (self.base / "coverage.info").write_bytes(b"SF:f.js\nDA:2,1\nend_of_record\n")
        matches = self.pair()["matches"]
        by_name = {m["base"]: m for m in matches}
        for name in ("coverage.out", "results.xml"):
            self.assertEqual(by_name[name]["status"], "incompatible")
        self.assertIsNone(by_name["coverage.info"]["head"])
        self.assertTrue(all(m["argv"] is None for m in matches))

    def test_same_snapshot_and_identical_bytes(self):
        self.snapshots()
        self.invoke("pair", self.base, self.head / ".." / "base", code=2)
        (self.head / "coverage.out").write_bytes(go())
        (match,) = self.pair()["matches"]
        self.assertIn("identical", match["reason"])
        self.assertIsNone(match["argv"])

    def test_duplicate_only_is_one_explicit_file_and_no_traversal(self):
        path = "node_modules/module/custom.out"
        self.snapshots(path)
        self.assertEqual(self.pair()["matches"], [])
        explicit = self.pair("--only", path, "--only", path)
        (match,) = explicit["matches"]
        self.assertEqual(match["base"], path)
        for unsafe in (
            "/abs.out",
            "../head/custom.out",
            r"C:\tools\x.out",
            ".git/custom.out",
        ):
            self.pair("--only", unsafe, code=2)

    def test_only_path_missing_on_one_side(self):
        (self.head / "module").mkdir()
        (self.head / "module/custom.out").write_bytes(go())
        result = self.pair("--only", "module/custom.out")
        (match,) = result["matches"]
        self.assertEqual(match["status"], "unmatched")
        self.assertIsNone(match["base"])
        self.assertEqual(match["head"], "module/custom.out")
        self.assertIsNone(match["argv"])

    def test_substitution_after_directory_listing_aborts_inventory(self):
        self.snapshots()
        replacement = self.root / "replacement"
        replacement.write_bytes(go(2))
        original_read = Directory.read

        def swap(folder, name, before, limit):
            replacement.replace(self.base / name)
            return original_read(folder, name, before, limit)

        with patch.object(Directory, "read", swap):
            self.manifest(code=2)
        self.assertFalse(self.inventory.exists())

    def test_limit_reached_blocks_even_exact_matches(self):
        self.snapshots()
        self.snapshots("second.cov")
        result = self.pair("--max-probes", "1", code=1)
        self.assertTrue(result["partial"])
        self.assertIsNone(result["matches"][0]["argv"])
        self.manifest("--max-probes", "1", code=2)
        self.assertFalse(self.inventory.exists())

    def test_shell_quoting_and_safe_output(self):
        self.snapshots("café & it's $(echo BAD)/coverage.out")
        for folder, name in ((self.base, "success"), (self.head, "failure")):
            (folder / "##[warning]coverage.out").write_bytes(go(3))
            (folder / "junit.xml").write_bytes(junit(name))
        plan = self.pair()
        self.assertEqual(
            [m["argv"][0] for m in plan["matches"]], ["coverwhy", "coverwhy-tests"]
        )
        self.assertNotIn("##[", str(plan))
        rendered = self.pair(human=True)
        self.assertNotIn("##[", rendered)
        commands = [
            line.strip() for line in rendered.splitlines() if line.startswith("  ")
        ]
        for text, match in zip(commands, plan["matches"]):
            expected = [
                match["argv"][0],
                "--",
                str(self.base / match["base"]),
                str(self.head / match["head"]),
            ]
            self.assertEqual(match["argv"], expected)
            if os.name == "nt":
                self.assertEqual(
                    text,
                    "& "
                    + " ".join("'" + arg.replace("'", "''") + "'" for arg in expected),
                )
            else:
                self.assertEqual(shlex.split(text), expected)
        self.assertEqual(len(commands), 2)
