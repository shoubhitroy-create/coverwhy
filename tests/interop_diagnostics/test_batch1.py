"""Execute every supported and adverse batch-one fixture through actual CLI."""
from __future__ import annotations
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "examples" / "interop-diagnostics" / "batch1"


def invoke(workflow, path):
    return subprocess.run([sys.executable, "-B", "-m", "coverwhy_interop_diagnostics", workflow, str(path)],
                          cwd=ROOT, capture_output=True, text=True, timeout=20)


class InteropBatch1(unittest.TestCase):
    def test_ten_actual_cli_supported_and_finding_fixtures(self):
        expected = json.loads((EXAMPLES / "expected.json").read_text())
        self.assertEqual(len(expected), 10)
        for workflow, codes in expected.items():
            for mode in ("supported", "finding"):
                with self.subTest(workflow=workflow, mode=mode):
                    path = EXAMPLES / (workflow + "-" + mode + ".json")
                    before = path.read_bytes()
                    reply = invoke(workflow, path)
                    self.assertEqual(reply.returncode, 0, reply.stderr)
                    data = json.loads(reply.stdout)
                    self.assertTrue(data["advisory_only"])
                    self.assertEqual(data["status"], "observations_only" if mode == "supported" else "review_observations")
                    self.assertEqual(sorted(data["observation_counts"]), [] if mode == "supported" else codes)
                    self.assertNotIn("PRIVATE_INTEROP_CANARY", reply.stdout + reply.stderr)
                    self.assertEqual(path.read_bytes(), before)

    def test_missing_partial_not_confident_and_malformed_not_accepted(self):
        with tempfile.TemporaryDirectory() as d:
            raw = json.loads((EXAMPLES / "event-router-finding.json").read_text())
            path = Path(d) / "diagnostic.json"
            raw["complete"] = False
            path.write_text(json.dumps(raw))
            p = invoke("event-router", path)
            self.assertEqual(p.returncode, 0)
            report = json.loads(p.stdout)
            statuses = {row["code"]: row["status"] for row in report["details"]}
            self.assertEqual(statuses["event_discriminator_no_declared_handler"], "needs_evidence")
            self.assertEqual(statuses["event_discriminator_multiple_declarations"], "review")
            self.assertGreater(report["uncertainty_count"], 0)
            for malicious in (
                '{"schema_version":1,"schema_version":2}',
                '{"x":1e999999999}',
                "[" * 300 + "]" * 300,
                "{}",
                json.dumps({"schema_version":1,"workflow":"fixed-layout","complete":True,"evidence":{"frame_bytes":True,"fields":[]}}),
                json.dumps({"schema_version":1,"workflow":"xml-namespace","complete":True,
                            "evidence":{"xml":'<!DOCTYPE a [<!ENTITY x SYSTEM "file:///PRIVATE_INTEROP_CANARY">]><a>&x;</a>',
                                        "expected_path":["a"]}}),
            ):
                path.write_text(malicious)
                name = "xml-namespace" if "DOCTYPE" in malicious else "fixed-layout"
                p = invoke(name, path)
                self.assertEqual(p.returncode, 2, p.stderr)
                self.assertEqual(p.stdout, "")
                self.assertNotIn("PRIVATE_INTEROP_CANARY", p.stderr)
                self.assertNotIn("Traceback", p.stderr)

    def test_invalid_subsets_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / "diagnostic.json"
            cases = {
                "avro-reader": [("writer", "fields", 0, "type")],
                "protobuf-tags": [("before", "fields", 0, "number")],
                "graphql-selections": [("server_fields", 0, "arguments")],
                "registry-identity": [("source_registry", 0, "fingerprint")],
            }
            values = {"avro-reader":["int","null"],"protobuf-tags":19000,
                      "graphql-selections":[],"registry-identity":"bad"}
            for command, locations in cases.items():
                with self.subTest(workflow=command):
                    report=json.loads((EXAMPLES/(command+"-supported.json")).read_text())
                    for loc in locations:
                        at=report["evidence"]
                        for k in loc[:-1]:
                            at=at[k]
                        at[loc[-1]]=values[command]
                    dest.write_text(json.dumps(report))
                    reply=invoke(command,dest)
                    self.assertEqual(reply.returncode,2,reply.stderr)
                    self.assertNotIn("Traceback",reply.stderr)


if __name__ == "__main__":
    unittest.main()
