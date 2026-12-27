"""Replay each later batch's independent supported/finding CLI fixtures."""
from __future__ import annotations
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


def run(command, path):
    return subprocess.run([sys.executable,"-B","-m","coverwhy_interop_diagnostics",command,str(path)],
                          cwd=ROOT,capture_output=True,text=True,timeout=20)


class LaterBatchFixtureTests(unittest.TestCase):
    def test_exact_workflows_and_per_workflow_malformed_control(self):
        base = ROOT/"examples"/"interop-diagnostics"
        batches = sorted(p for p in base.glob("batch*") if p.name != "batch1")
        requested = os.environ.get("INTEROP_TEST_BATCH")
        if requested:
            batches = [p for p in batches if p.name == requested]
        self.assertTrue(batches)
        observed = set()
        with tempfile.TemporaryDirectory() as d:
            invalid = Path(d)/"report.json"
            for batch in batches:
                expected = json.loads((batch/"expected.json").read_text())
                self.assertEqual(len(expected),10)
                self.assertFalse(observed & expected.keys())
                observed.update(expected)
                for command, codes in expected.items():
                    for mode in ("supported","finding"):
                        with self.subTest(batch=batch.name,command=command,mode=mode):
                            path = batch/(command+"-"+mode+".json")
                            before = path.read_bytes()
                            reply = run(command,path)
                            self.assertEqual(reply.returncode,0,reply.stderr)
                            data = json.loads(reply.stdout)
                            self.assertTrue(data["advisory_only"])
                            self.assertEqual(data["status"],"observations_only" if mode=="supported" else "review_observations")
                            self.assertEqual(sorted(data["observation_counts"]),[] if mode=="supported" else codes)
                            self.assertNotIn("PRIVATE_INTEROP_CANARY",reply.stdout+reply.stderr)
                            self.assertEqual(path.read_bytes(),before)
                    envelope = json.loads((batch/(command+"-supported.json")).read_text())
                    envelope["evidence"]["unrecognized_private_field"] = "PRIVATE_INTEROP_CANARY"
                    invalid.write_text(json.dumps(envelope))
                    reply=run(command,invalid)
                    self.assertEqual(reply.returncode,2,reply.stderr)
                    self.assertEqual(reply.stdout,"")
                    self.assertNotIn("PRIVATE_INTEROP_CANARY",reply.stderr)
                    self.assertNotIn("Traceback",reply.stderr)


if __name__ == "__main__":
    unittest.main()
