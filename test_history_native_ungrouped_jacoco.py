"""Ordinary ungrouped native JaCoCo history from retained Java report receipts."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

import coverwhy_history_exchange as exchange

ROOT = Path(__file__).resolve().parent
FIXTURE = ROOT / "tests/service-native"
BASE = FIXTURE / "out/base/java/jacoco.xml"
HEAD = FIXTURE / "out/head/java/jacoco.xml"
GROUPS = ROOT / "tests/fixtures/jacoco-display-aliases"
CTX = ["--project", "java", "--branch", "main", "--scope", "native-java"]


class NativeUngroupedJacocoHistory(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.db = self.work / "history.sqlite"
        self.cli("init", "--db", self.db)

    def cli(self, *args):
        proc = subprocess.run([sys.executable, "-B", "-m", "coverwhy_history", *map(str, args)],
                              cwd=ROOT, capture_output=True, text=True, timeout=20)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def record(self, number, report, *, fmt="jacoco", complete=True):
        return self.cli("record", "--db", self.db, *CTX, "--run-id", f"r{number}",
                        "--commit", str(number)*40, "--observed-at", f"2026-01-01T00:00:0{number}Z",
                        "--ci-state", "passed", *(["--complete", "--reference"] if complete else []),
                        "--format", fmt, "--coverage", report)

    def test_native_counts_reference_compare_and_exchange(self):
        manifest = json.loads((FIXTURE / "manifest.json").read_text())
        self.assertIn("0.8.16", manifest["versions"]["pinned-java"])
        for i, report, expected in ((1, BASE, (5, 7)), (2, HEAD, (9, 11))):
            raw = report.read_bytes()
            key = report.relative_to(FIXTURE).as_posix()
            self.assertEqual(hashlib.sha256(raw).hexdigest(), manifest["files"][key]["sha256"])
            native = ET.fromstring(raw).find("counter[@type='LINE']")
            self.assertEqual((int(native.attrib["covered"]),
                              int(native.attrib["covered"]) + int(native.attrib["missed"])), expected)
            row = self.record(i, report)["observation"]["coverage"]
            self.assertEqual((row["covered"], row["measured"], row["files"], row["format"], row["state"]),
                             (*expected, 1, "jacoco", "observed"))
            self.assertEqual(report.read_bytes(), raw)
        trend = self.cli("trend", "--db", self.db, *CTX)
        self.assertEqual(trend["rows"][1]["deltas"]["coverage"]["percentage_points_display"], "10.389610")
        compare = self.cli("compare", "--db", self.db, *CTX, "--base-run-id", "r1", "--head-run-id", "r2")
        self.assertEqual((compare["deltas"]["coverage"]["covered"], compare["deltas"]["coverage"]["measured"]),
                         (4, 4))
        reference = self.cli("baseline", "--db", self.db, *CTX, "--family", "coverage",
                             "--format", "jacoco", "--before", "2026-01-01T00:00:03Z")
        self.assertEqual(reference["observation"]["run_id"], "r2")
        merged = exchange.merge_exports([json.dumps(trend).encode()], project="java", branch="main",
                                        scope="native-java", flag=None, independent_families=True)
        self.assertEqual(merged["runs"][1]["deltas"]["coverage"]["percentage_points_display"], "10.389610")

    def test_native_grouped_report_not_an_ungrouped_observed_score(self):
        report = GROUPS / "native-display-groups-one.xml"
        # An intact report with one named group has distinct logical group
        # scope. The existing ungrouped parser records unresolved identity.
        saved = self.record(1, report, complete=False)["observation"]["coverage"]
        self.assertEqual(saved["state"], "incomplete")
        self.assertNotIn("percentage_display", saved)

    def test_format_changes_are_not_compared(self):
        self.record(1, BASE)
        lcov = self.work / "java.info"
        lcov.write_text("SF:Invoice.java\nDA:1,1\nDA:2,0\nLF:2\nLH:1\nend_of_record\n")
        self.record(2, lcov, fmt="lcov")
        trend = self.cli("trend", "--db", self.db, *CTX)
        self.assertEqual(trend["rows"][1]["deltas"]["coverage"], {"status": "incompatible_coverage_format"})

    def test_page_validator_handles_exact_native_export_and_unit(self):
        if not shutil.which("node"):
            self.skipTest("Node unavailable for local page validation")
        self.record(1, BASE)
        self.record(2, HEAD)
        trend = self.cli("trend", "--db", self.db, *CTX)
        page = (ROOT / "docs/history.html").read_text().split("<script>", 1)[1]
        script = page.split("function el(", 1)[0] + next(line for line in page.splitlines()
                                                        if line.startswith("const unit="))
        script += """
const fs=require('fs');
const report=JSON.parse(fs.readFileSync(0,'utf8'));
validate(report);
console.log(unit(report.rows[1].coverage.format));
"""
        proc = subprocess.run(["node", "-e", script], input=json.dumps(trend), text=True,
                              capture_output=True, timeout=20)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "JaCoCo reported source lines")
