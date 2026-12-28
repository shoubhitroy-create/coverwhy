"""Cross-family real entrypoint, bounded input and output-quarantine checks."""

from __future__ import annotations

import contextlib
import errno
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from coverwhy_supply_diagnostics import common
from coverwhy_supply_diagnostics.__main__ import FAMILIES, main

ROOT = Path(__file__).resolve().parent
EXAMPLES = ROOT / "examples/supply-diagnostics"


class EntryTests(unittest.TestCase):
    def test_all_ten_actual_source_entrypoints_and_advisory_contract(self):
        self.assertEqual(len(FAMILIES), 10)
        for family in FAMILIES:
            args = [
                sys.executable,
                "-B",
                "-m",
                "coverwhy_supply_diagnostics",
                family,
                str(EXAMPLES / (family + ".json")),
                "--json",
            ]
            p = subprocess.run(
                args, cwd=ROOT, capture_output=True, text=True, check=False
            )
            with self.subTest(family=family):
                self.assertEqual(p.returncode, 0, p.stderr)
                report = json.loads(p.stdout)
                self.assertEqual(report["family"], family)
                self.assertTrue(report["advisory_only"])
                self.assertFalse(report["scope_proven"])
                self.assertTrue(report["no_findings_is_not_a_pass"])
                self.assertGreaterEqual(len(report["counts"]), 10)
                self.assertEqual(
                    set(report["findings"][0]), {"code", "slots", "uncertain"}
                )
                self.assertEqual(p.stderr, "")

    def test_exact_capability_ledger_distinct_families_examples_and_codes(self):
        ledger = json.loads((EXAMPLES / "CAPABILITIES.json").read_text())
        self.assertEqual(ledger["coherent_workflows"], 10)
        self.assertEqual(ledger["distinct_diagnostic_questions"], 100)
        identities = set()
        pairs = set()
        for family in ledger["families"]:
            name = family["family"]
            self.assertEqual(len(family["checks"]), 10)
            report = FAMILIES[name](json.loads((ROOT / family["example"]).read_text()))
            for check in family["checks"]:
                self.assertIn(check["code"], report["counts"])
                self.assertTrue((ROOT / check["example_counterpart_test"]).is_file())
                identities.add(check["id"])
                pairs.add((name, check["code"]))
        self.assertEqual(len(identities), 100)
        self.assertEqual(len(pairs), 100)

    def test_malformed_for_every_family_and_private_canary_withheld(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "PRIVATE_PATH_CANARY.json"
            file.write_text('{"schema":"PRIVATE_CONTENT_CANARY"}')
            for family in FAMILIES:
                p = subprocess.run(
                    [
                        sys.executable,
                        "-B",
                        "-m",
                        "coverwhy_supply_diagnostics",
                        family,
                        str(file),
                        "--json",
                    ],
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                with self.subTest(family=family):
                    self.assertEqual(p.returncode, 2)
                    self.assertEqual(p.stdout, "")
                    self.assertNotIn("PRIVATE_", p.stderr)
                    self.assertNotIn("Traceback", p.stderr)

    def test_invalid_argv_values_are_not_echoed(self):
        commands = [
            ["PRIVATE_ARG_CANARY", "some.json"],
            ["constraints", "some.json", "PRIVATE_ARG_CANARY"],
            ["constraints", "some.json", "--PRIVATE_ARG_CANARY"],
        ]
        for args in commands:
            process = subprocess.run(
                [sys.executable, "-B", "-m", "coverwhy_supply_diagnostics", *args],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            with self.subTest(args=args):
                self.assertEqual(process.returncode, 2)
                self.assertNotIn("PRIVATE_ARG_CANARY", process.stderr)
                self.assertNotIn("Traceback", process.stderr)

    def test_common_bounded_json_and_selected_symlink(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "actual.json"
            for data in (
                b'{"a":1,"a":2}',
                b'{"a":NaN}',
                b'{"a":3.14}',
                b"9007199254740992",
                b"[" * 40 + b"0" + b"]" * 40,
                b"\xff",
            ):
                file.write_bytes(data)
                with (
                    self.subTest(data=data[:16]),
                    self.assertRaises(common.EvidenceError),
                ):
                    common.load(file)
            file.write_text("{}")
            link = Path(directory) / "link.json"
            try:
                link.symlink_to(file)
            except OSError:
                pass
            else:
                with self.assertRaises(common.EvidenceError):
                    common.load(link)
            with (
                patch.object(common, "MAX_BYTES", 1),
                self.assertRaises(common.EvidenceError),
            ):
                common.load(file)

    def test_detail_cap_preserves_exact_counts(self):
        report = common.Report("test")
        for i in range(2010):
            report.add("record", i)
        out = report.output()
        self.assertEqual(out["counts"], {"record": 2010})
        self.assertEqual(len(out["findings"]), 2000)
        self.assertEqual(out["omitted_details"], 10)

    @unittest.skipIf(
        os.name == "nt", "native pipe retained for separate platform verification"
    )
    def test_actual_closed_pipe_quarantined(self):
        p = subprocess.Popen(
            [
                sys.executable,
                "-B",
                "-m",
                "coverwhy_supply_diagnostics",
                "constraints",
                str(EXAMPLES / "constraints.json"),
                "--json",
            ],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        assert p.stdout is not None
        assert p.stderr is not None
        p.stdout.close()
        status = p.wait(timeout=15)
        err = p.stderr.read()
        p.stderr.close()
        self.assertEqual(status, 0, err)
        self.assertNotIn(b"BrokenPipe", err)

    def test_nonpipe_output_error_remains_failure(self):
        args = ["constraints", str(EXAMPLES / "constraints.json"), "--json"]
        failure = OSError(errno.ENOSPC, "simulated")
        stream = Mock(spec=io.TextIOBase)
        stream.fileno.return_value = 1
        stream.isatty.return_value = False
        stream.encoding = "utf-8"
        stream.write.side_effect = failure
        with (
            patch("coverwhy_evidence_io.stdout_is_pipe", return_value=False),
            patch("coverwhy_evidence_io.discard_failed_stdout") as discard,
            patch("sys.stdout", stream),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(main(args), 2)
            discard.assert_called_once()
