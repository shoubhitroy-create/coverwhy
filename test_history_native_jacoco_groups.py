"""Ordinary grouped JaCoCo history using intact retained native reports."""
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
FIXTURES = ROOT / "tests/fixtures/jacoco-display-aliases"
MAPPING = FIXTURES / "mapping.json"
BASE = FIXTURES / "native-display-groups.xml"
HEAD = FIXTURES / "native-display-groups-head.xml"
EXPANDED = FIXTURES / "native-display-groups-expanded.xml"
ONE = FIXTURES / "native-display-groups-one.xml"
COLLECTION = "java-main"


class NativeJacocoGroupedHistory(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.db = self.work / "history.sqlite"
        self.cli("init", "--db", self.db)
        self.raw_before = {p: hashlib.sha256(p.read_bytes()).hexdigest()
                           for p in (BASE, HEAD, EXPANDED, ONE, MAPPING)}

    def tearDown(self):
        for path, digest in self.raw_before.items():
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest)

    def cli(self, *args, success=True):
        result = subprocess.run([sys.executable, "-B", "-m", "coverwhy_history", *map(str, args)],
                                cwd=ROOT, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0 if success else 2, result.stderr)
        return json.loads(result.stdout) if success else result.stderr

    def key(self, report, mapping=MAPPING):
        return self.cli("jacoco-scope", "--coverage", report, "--jacoco-mapping", mapping,
                        "--collection", COLLECTION)

    def context(self, scope):
        return ["--db", self.db, "--project", "java", "--branch", "main", "--scope", scope]

    def record(self, i, report, scope, mapping=MAPPING, success=True):
        return self.cli("record", *self.context(scope), "--run-id", f"r{i}", "--commit", str(i)*40,
                        "--observed-at", f"2026-01-01T00:00:0{i}Z", "--ci-state", "passed", "--complete",
                        "--reference", "--format", "jacoco-grouped", "--coverage", report,
                        "--jacoco-mapping", mapping, success=success)

    def test_native_same_group_members_history_count_and_denominator(self):
        receipts = [self.key(path) for path in (BASE, HEAD, EXPANDED)]
        scope = receipts[0]["scope"]
        self.assertEqual({r["scope"] for r in receipts}, {scope})
        self.assertEqual({r["mapping_sha256"] for r in receipts}, {
            "03b215625ccdfab1befaef646e1e3aeda419f04f6fe16a32d4fdde11868f7c37"})
        for i, path, receipt, expected in zip(range(1, 4), (BASE, HEAD, EXPANDED), receipts,
                                               ((8, 12), (10, 12), (10, 13))):
            native = ET.parse(path).getroot().find("counter[@type='LINE']")
            covered = int(native.attrib["covered"])
            self.assertEqual((covered, covered + int(native.attrib["missed"])), expected)
            self.assertFalse(receipt["source_identity_verified"])
            self.assertEqual(receipt["coverage"]["files"], 2)
            saved = self.record(i, path, scope)["observation"]["coverage"]
            self.assertEqual((saved["covered"], saved["measured"]), expected)
        trend = self.cli("trend", *self.context(scope))
        rows = trend["rows"]
        self.assertEqual(rows[1]["deltas"]["coverage"]["percentage_points_display"], "16.666667")
        self.assertEqual(rows[2]["deltas"]["coverage"]["measured"], 1)
        self.assertEqual(rows[2]["deltas"]["coverage"]["coverage_fraction_direction"], "down")
        compared = self.cli("compare", *self.context(scope), "--base-run-id", "r1", "--head-run-id", "r3")
        self.assertEqual(compared["deltas"]["coverage"]["measured"], 1)
        self.assertEqual(compared["deltas"]["coverage"]["covered"], 2)
        baseline = self.cli("baseline", *self.context(scope), "--family", "coverage",
                            "--format", "jacoco-grouped", "--before", "2026-01-01T00:00:04Z")
        self.assertEqual(baseline["observation"]["run_id"], "r3")
        merged = exchange.merge_exports([json.dumps(trend).encode()], project="java", branch="main",
                                        scope=scope, flag=None, independent_families=True)
        self.assertEqual(merged["runs"][1]["deltas"]["coverage"]["percentage_points_display"], "16.666667")

    def test_valid_mapping_and_group_memberships_cannot_share_old_scope(self):
        orig = self.key(BASE)
        # Whitespace/order changes of the same mapping need no new series.
        mapping = json.loads(MAPPING.read_text())
        reordered = self.work / "reordered.json"
        reordered.write_text(json.dumps({"schema": mapping["schema"], "groups": list(reversed(mapping["groups"]))}))
        self.assertEqual(self.key(HEAD, reordered)["scope"], orig["scope"])
        renamed = self.work / "renamed.json"
        renamed.write_text(json.dumps({"schema": mapping["schema"], "groups": [
            {**g, "alias": (["billing-new"] + g["alias"][1:] if g["alias"][0] == "billing" else g["alias"])}
            for g in mapping["groups"]]}))
        alternate = self.key(HEAD, renamed)
        self.assertNotEqual(alternate["scope"], orig["scope"])
        self.assertEqual(alternate["coverage"], self.key(HEAD)["coverage"])
        self.assertIn("derive a new scope", self.record(1, HEAD, orig["scope"], renamed, success=False))
        one_mapping = self.work / "one.json"
        one_mapping.write_text(json.dumps({"schema": mapping["schema"],
                                           "groups": [g for g in mapping["groups"] if g["display"][0] == "Billing Core"]}))
        one = self.key(ONE, one_mapping)
        self.assertNotEqual(one["scope"], orig["scope"])
        self.assertEqual((one["coverage"]["covered"], one["coverage"]["measured"]), (5, 6))
        self.assertIn("derive a new scope", self.record(1, ONE, orig["scope"], one_mapping, success=False))
        self.record(1, ONE, one["scope"], one_mapping)
        self.assertEqual(self.cli("trend", *self.context(orig["scope"]))["rows"], [])
        self.assertEqual(len(self.cli("trend", *self.context(one["scope"]))["rows"]), 1)

    def test_exact_history_page_validator_and_unit(self):
        if not shutil.which("node"):
            self.skipTest("Node unavailable for local page validation")
        scope = self.key(BASE)["scope"]
        self.record(1, BASE, scope)
        self.record(2, HEAD, scope)
        trend = self.cli("trend", *self.context(scope))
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
        self.assertEqual(proc.stdout.strip(), "group-qualified reported lines")
