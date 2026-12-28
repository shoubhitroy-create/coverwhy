"""Independent reviewer regressions and cross-lane catalog boundaries."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from coverwhy_interop_diagnostics.__main__ import WORKFLOWS

ROOT = Path(__file__).resolve().parents[2]


def actual(command, path):
    return subprocess.run([sys.executable,"-B","-m","coverwhy_interop_diagnostics",command,str(path)],
                          cwd=ROOT,capture_output=True,text=True,timeout=20)


class Refinements(unittest.TestCase):
    def test_closed_catalog(self):
        removed={"idempotency-receipts","stream-sequence","watermark-lateness","named-endpoints"}
        self.assertEqual(len(WORKFLOWS),100)
        self.assertFalse(removed&WORKFLOWS.keys())
        self.assertTrue({"coordinate-axis-contract","array-layout","probability-receipt","broadcast-shape"}<=WORKFLOWS.keys())
        files=set()
        for path in (ROOT/"examples"/"interop-diagnostics").glob("batch*/expected.json"):
            manifest=json.loads(path.read_text())
            self.assertEqual(len(manifest),10)
            self.assertFalse(files&manifest.keys())
            files.update(manifest)
        self.assertEqual(files,WORKFLOWS.keys())

    def test_native_avro_name_grammar_regression(self):
        root=ROOT/"examples"/"interop-diagnostics"/"batch1"/"avro-reader-supported.json"
        with tempfile.TemporaryDirectory() as folder:
            target=Path(folder)/"example.json"
            for kind in ("record-name","field-name","namespace"):
                with self.subTest(kind=kind):
                    body=json.loads(root.read_text())
                    for side in ("writer","reader"):
                        schema=body["evidence"][side]
                        if kind=="record-name":schema["name"]="bad-name"
                        elif kind=="field-name":schema["fields"][0]["name"]="bad-field"
                        else:schema["namespace"]="bad..namespace"
                    target.write_text(json.dumps(body))
                    p=actual("avro-reader",target)
                    self.assertEqual(p.returncode,2,p.stdout)
                    self.assertNotIn("bad",p.stderr)
            body=json.loads(root.read_text())
            body["evidence"]["writer"]["name"]="sample._R1"
            body["evidence"]["reader"]["name"]="_R1"
            body["evidence"]["reader"]["namespace"]="sample"
            target.write_text(json.dumps(body))
            p=actual("avro-reader",target)
            self.assertEqual(p.returncode,0,p.stderr)
            self.assertEqual(json.loads(p.stdout)["status"],"observations_only")

    def test_reserved_cors_requested_origin_rejected(self):
        source=ROOT/"examples"/"interop-diagnostics"/"batch2"/"cors-preflight-supported.json"
        body=json.loads(source.read_text())
        row=body["evidence"]["receipts"][0]
        row.update(requested_origin="*",allowed_origin="*",credentials=True,
                   allow_credentials=True,method="GET",allowed_methods=[],
                   requested_headers=[],allowed_headers=[],status=204)
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"example.json"
            path.write_text(json.dumps(body))
            p=actual("cors-preflight",path)
            self.assertEqual(p.returncode,2,p.stdout)
            row["requested_origin"]="https://example.invalid"
            path.write_text(json.dumps(body))
            p=actual("cors-preflight",path)
            self.assertEqual(p.returncode,0,p.stderr)
            report=json.loads(p.stdout)
            self.assertIn("recorded_origin_not_allowed_for_credentials_mode",report["observation_counts"])

    def test_partial_effective_history_uncertain(self):
        root=ROOT/"examples"/"interop-diagnostics"/"batch6"/"effective-dated-join-finding.json"
        body=json.loads(root.read_text())
        with tempfile.TemporaryDirectory() as folder:
            target=Path(folder)/"example.json"
            # Actual prior reporter counterexample: one of two known versions
            # removed, as_of10 observed v1 though remaining v2 covers time10.
            body["complete"]=False
            body["evidence"]["versions"].pop(0)
            target.write_text(json.dumps(body))
            p=actual("effective-dated-join",target)
            self.assertEqual(p.returncode,0,p.stderr)
            report=json.loads(p.stdout)
            self.assertEqual(report["status"],"needs_evidence")
            self.assertEqual(report["review_count"],0)
            self.assertEqual(report["details"][0]["status"],"needs_evidence")
            self.assertEqual(report["details"][0]["code"],"observed_lookup_version_differs_from_effective_dated_contract")
            target.write_bytes(root.read_bytes())
            p=actual("effective-dated-join",target)
            self.assertEqual(p.returncode,0,p.stderr)
            self.assertEqual(json.loads(p.stdout)["status"],"review_observations")


if __name__ == "__main__":
    unittest.main()
