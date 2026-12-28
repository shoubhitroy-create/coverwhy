"""Closed supply text projection and actual standalone CLI smoke."""

from __future__ import annotations

import ast
import hashlib
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from coverwhy_supply_evidence_next import text_report
from test_supply_evidence_next import CANARY, FIX, ROOT


def command(
    *args: str, as_json: bool = False, cwd: Path = ROOT
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "cp1252:strict"
    return subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "coverwhy_supply_evidence_next",
            *args,
            *(["--json"] if as_json else []),
        ],
        cwd=cwd,
        text=True,
        capture_output=True,
        encoding="ascii",
        env=env,
        timeout=20,
        check=False,
    )


def examples() -> list[tuple[str, list[str], str]]:
    graph = ["oci-graph", str(FIX / "oci-index.json"), "--platform", "linux/amd64"]
    for name in ("oci-manifest.json", "oci-config.json", "oci-base.tar", "oci-top.tar"):
        path = FIX / name
        graph.extend(
            [
                "--blob",
                "sha256:"
                + hashlib.sha256(path.read_bytes()).hexdigest()
                + "="
                + str(path),
            ]
        )
    return [
        (
            "checksums",
            [
                "checksums",
                str(FIX / "SHA256SUMS"),
                "--file",
                "demo-artifact.bin=" + str(FIX / "demo-artifact.bin"),
                "--file",
                "demo-second.bin=" + str(FIX / "demo-second.bin"),
            ],
            "Exact SHA-256 matches: 2 out of 2",
        ),
        (
            "lfs",
            [
                "lfs",
                str(FIX / "example.lfs"),
                "--object",
                str(FIX / "demo-artifact.bin"),
            ],
            "Selected bytes match the supplied pointer's recorded SHA-256 and size.",
        ),
        (
            "depfiles",
            [
                "depfiles",
                str(FIX / "dep-after.d"),
                "--before",
                str(FIX / "dep-before.d"),
                "--changed",
                "include/second.h",
                "--same-scope",
            ],
            "Candidate target records: 1",
        ),
        (
            "gitlinks",
            [
                "gitlinks",
                str(FIX / "git-after.stage"),
                str(FIX / "git-after.config"),
                "--before-index",
                str(FIX / "git-before.stage"),
                "--before-config",
                str(FIX / "git-before.config"),
                "--complete-scope",
            ],
            "Stage-zero gitlinks: 2",
        ),
        (
            "elf-dynamic",
            [
                "elf-dynamic",
                str(FIX / "elf-before.txt"),
                str(FIX / "elf-after.txt"),
                "--same-scope",
            ],
            "NEEDED entry occurrences (before -> candidate): 0 -> 2",
        ),
        (
            "pip-receipts",
            [
                "pip-receipts",
                str(FIX / "pip-install-1.0.0.json"),
                str(FIX / "pip-inspect-1.0.1.json"),
                "--same-scope",
                "--fresh-target",
            ],
            "Planned and inspected package version text differs.",
        ),
        (
            "node-exports",
            [
                "node-exports",
                str(FIX / "node-before.json"),
                str(FIX / "node-after.json"),
                "--subpath",
                "./feature",
                "--conditions",
                "node,import",
                "--same-scope",
            ],
            "Literal target recorded -> Explicit null mapping",
        ),
        ("oci-graph", graph, "Explicitly selected blobs: 4"),
        (
            "oci-overlay",
            [
                "oci-overlay",
                "--layer",
                str(FIX / "oci-base.tar"),
                "--layer",
                str(FIX / "oci-top.tar"),
                "--require-file",
                "app/replaced",
                "--same-scope",
            ],
            "A selected required file is masked by recorded whiteout evidence.",
        ),
        (
            "source-map",
            [
                "source-map",
                str(FIX / "source-after.map.json"),
                "--generated",
                str(FIX / "source-after.js"),
                "--source",
                "1=" + str(FIX / "source-after.ts"),
                "--lookup",
                "0:0",
            ],
            "Lookup slot 1 at zero-based 0:0",
        ),
        (
            "jar",
            [
                "jar",
                str(FIX / "jar-after.jar"),
                "--before",
                str(FIX / "jar-before.jar"),
                "--release",
                "8",
                "--release",
                "11",
                "--entry",
                "banner.txt",
                "--same-scope",
            ],
            "Declared Java 8:",
        ),
        (
            "jpms",
            [
                "jpms",
                str(FIX / "jpms-before.txt"),
                str(FIX / "jpms-after.txt"),
                "--access",
                "fixture.api=java.logging",
                "--same-scope",
            ],
            "Unqualified declaration -> Qualified for other consumers",
        ),
        (
            "pkg-config",
            [
                "pkg-config",
                str(FIX / "pkg-config-before.json"),
                str(FIX / "pkg-config-after.json"),
                "--same-scope",
            ],
            "Static link flag tokens (before -> candidate): 5 -> 2",
        ),
        (
            "link-map",
            [
                "link-map",
                str(FIX / "link-before.map"),
                str(FIX / "link-after.map"),
                "--same-scope",
            ],
            "Archive inclusion records (before -> candidate): 1 -> 2",
        ),
    ]


class TextProjection(unittest.TestCase):
    def test_every_native_route_actual_text_and_ascii_console(self):
        forbidden = (
            str(ROOT),
            "demo-artifact.bin",
            "include/second.h",
            "example/module",
            "libm.so.6",
            "coverwhy_native_fixture",
            "cw-native-fixture",
            "sha256:",
            "app/replaced",
            "fixture.ts",
            "banner.txt",
            "fixture.api",
            "java.logging",
            "/fixture/lib",
            "libsupport.a",
            "support.o",
        )
        for mode, args, expected in examples():
            with self.subTest(mode=mode):
                p = command(*args)
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertIn(expected, p.stdout)
                self.assertIn("No findings is not a pass", p.stdout)
                self.assertIn("Inconclusive observation records:", p.stdout)
                for item in forbidden:
                    self.assertNotIn(item, p.stdout + p.stderr)
                # JSON preserves complete stable exact structured output.
                raw = command(*args, as_json=True)
                self.assertEqual(raw.returncode, 0, raw.stderr)
                obj = json.loads(raw.stdout)
                self.assertEqual(obj["mode"], mode)
                self.assertTrue(obj["advisory_only"])
                self.assertEqual(text_report.render(obj) + "\n", p.stdout)

    def test_explicit_positive_invalid_and_absent_matches_not_pass(self):
        valid = command(
            "checksums",
            str(FIX / "SHA256SUMS"),
            "--file",
            "demo-artifact.bin=" + str(FIX / "demo-damaged.bin"),
        )
        self.assertEqual(valid.returncode, 0, valid.stderr)
        self.assertIn("Exact SHA-256 matches: 0 out of 1", valid.stdout)
        self.assertIn(
            "Digest mismatches: 1; unselected manifest entries: 1", valid.stdout
        )
        good = command(
            "lfs", str(FIX / "example.lfs"), "--object", str(FIX / "example.lfs")
        )
        self.assertIn("Materialized-content match is not established.", good.stdout)
        self.assertIn("still an LFS pointer", good.stdout)
        bad = command(
            "lfs", str(FIX / "example.lfs"), "--object", str(FIX / "demo-damaged.bin")
        )
        self.assertIn("Selected bytes do not match the supplied pointer", bad.stdout)

    def test_forged_report_names_values_codes_and_slots_never_rendered(self):
        canary = CANARY + "\nsecond-line-raw"
        forged = {
            "mode": "node-exports",
            "counts": {
                canary: 4,
                "literal_export_target_changed_under_same_conditions": canary,
            },
            "inconclusive_records": canary,
            "scope_attested_by_caller": canary,
            "queries": [
                {
                    "subpath_slot": canary,
                    "condition_slot": -1,
                    "before_status": canary,
                    "candidate_status": canary,
                }
            ]
            * 40,
            "findings": [
                {"code": canary, "slots": [canary], "uncertain": canary},
                {
                    "code": "literal_export_target_changed_under_same_conditions",
                    "slots": [canary],
                },
            ],
            "omitted_details": canary,
        }
        text = text_report.render(forged)
        self.assertNotIn(CANARY, text)
        self.assertNotIn("second-line-raw", text)
        self.assertIn("Unsupported observation categories omitted: 1", text)
        self.assertIn("Some supported observation counts are not established: 1", text)
        self.assertIn("Additional query rows not displayed: 24", text)
        self.assertNotIn(CANARY, text_report.render({"mode": canary}))

    def test_known_all_internal_reason_constants_have_readable_labels(self):
        package = ROOT / "coverwhy_supply_evidence_next"
        for path in package.glob("*.py"):
            if path.name == "text_report.py":
                continue
            for call in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if (
                    not isinstance(call, ast.Call)
                    or not isinstance(call.func, ast.Attribute)
                    or call.func.attr != "add"
                    or not call.args
                ):
                    continue
                value = call.args[0]
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    self.assertIn(value.value, text_report.REASONS)
        for mode in ("archive_inclusion", "as_needed_inclusion", "discarded_section"):
            for key in (
                f"{mode}_record_section_unavailable_on_one_or_both_sides",
                f"prior_{mode}_record_not_observed_in_candidate",
                f"candidate_{mode}_record_newly_observed",
            ):
                self.assertIn(key, text_report.REASONS)
        for mode in ("export", "reflection_open"):
            for change in ("newly_declared", "no_longer_declared"):
                self.assertIn(
                    f"selected_consumer_{mode}_grant_{change}", text_report.REASONS
                )

    def test_fixed_details_and_unknown_values_are_bounded(self):
        code = "target_records_dependency_on_selected_changed_input"
        report = {
            "mode": "depfiles",
            "counts": {code: 20000},
            "findings": [
                {"code": code, "slots": [i], "uncertain": False} for i in range(2000)
            ],
            "omitted_details": 18000,
            "candidate_targets": 20000,
            "candidate_dependency_edges": 20000,
            "inconclusive_records": 0,
        }
        text = text_report.render(report)
        self.assertIn("Additional recorded details not displayed: 19,988", text)
        self.assertEqual(text.count("  Candidate target record "), 12)
        self.assertLess(len(text), 10000)


if __name__ == "__main__":
    unittest.main()
