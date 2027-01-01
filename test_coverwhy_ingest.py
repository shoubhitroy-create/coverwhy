"""Exact local ingress inventory, failure-closed bytes and retry behavior."""
from __future__ import annotations

import copy
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import coverwhy_ingest as ingest

ROOT = Path(__file__).resolve().parent
PY = ROOT/"examples/branch-line-adapters"
GO = ROOT/"examples/walkthrough/go-shrink-jump"


def raw(value):
    return (json.dumps(value, ensure_ascii=True)+"\n").encode()


def report_entry(path, data):
    return {"path":path,"size":len(data),"sha256":sha256(data).hexdigest()}


class IngestTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cw-ingress-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.report_root = self.root/"reports"
        self.report_root.mkdir()
        self.files = {
            "py/head.info":(PY/"head.info").read_bytes(),
            "py/head.json":(PY/"head.json").read_bytes(),
            "go/coverage.out":(GO/"head.out").read_bytes(),
        }
        for path,data in self.files.items():
            self.put(path,data)
        self.manifest = {
            "schema":ingest.MANIFEST_SCHEMA,"project":"sandbox","repository":"example/fixture",
            "branch":"feature/ingress","commit":"a"*40,"run_id":"run-1","scope":"coverage/project",
            "expected_flags":3,
            "flags":{
                "lcov":{"format":"lcov","expected_reports":1,
                        "reports":{"unit":report_entry("py/head.info",self.files["py/head.info"])}},
                "python":{"format":"coverage-py","expected_reports":1,
                          "reports":{"unit":report_entry("py/head.json",self.files["py/head.json"])}},
                "go":{"format":"go","expected_reports":1,
                      "reports":{"unit":report_entry("go/coverage.out",self.files["go/coverage.out"])}},
            },
        }

    def put(self,path,data):
        target=self.report_root/path
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(data)
        return target

    def call(self,manifest=None,previous=None,rc=0,root=None,expected_error=None):
        data=raw(self.manifest if manifest is None else manifest) if not isinstance(manifest,bytes) else manifest
        path=self.root/"inventory.json";path.write_bytes(data)
        args=[sys.executable,"-B","-m","coverwhy_ingest",str(path),"--root",str(root or self.report_root)]
        if previous is not None:
            prior=self.root/"previous.json"
            prior.write_bytes(previous if isinstance(previous,bytes) else raw(previous))
            args += ["--previous-receipt",str(prior)]
        result=subprocess.run(args,cwd=ROOT,capture_output=True,check=False,timeout=20)
        self.assertEqual(result.returncode,rc,result.stderr)
        if rc==2:
            self.assertEqual(result.stdout,b"")
            self.assertNotIn(b"Traceback",result.stderr)
            if expected_error:self.assertIn(expected_error.encode(),result.stderr)
        else:
            self.assertEqual(result.stderr,b"")
            self.assertEqual(json.loads(result.stdout)["schema"],ingest.RECEIPT_SCHEMA)
        return result.stdout

    def api(self,manifest=None,previous=None):
        return ingest.validate_manifest(raw(self.manifest if manifest is None else manifest),
                                        self.report_root,previous_receipt=previous)

    def test_complete_native_inventory_and_immutable_exact_bytes(self):
        result=self.api()
        self.assertTrue(result.complete)
        self.assertEqual(result.attempt,"new")
        self.assertEqual(result.receipt_bytes,self.call())
        self.assertEqual(result.receipt["verified_report_count"],3)
        self.assertEqual(result.receipt["expected_report_count"],3)
        self.assertIs(result.receipt["identity_verified"],False)
        self.assertIs(result.receipt["report_provenance_verified"],False)
        self.assertEqual(dict(result.formats),{"go":"go","lcov":"lcov","python":"coverage-py"})
        for flag,group in self.manifest["flags"].items():
            self.assertEqual(result.reports_by_flag[flag]["unit"],self.files[group["reports"]["unit"]["path"]])
        with self.assertRaises(TypeError):result.reports_by_flag["go"]["unit"]=b"changed"
        with self.assertRaises(TypeError):result.formats["go"]="lcov"
        receipt=result.receipt
        receipt["status"]="changed"
        self.assertEqual(result.receipt["status"],"complete")

    def test_canonical_receipt_stdout_preserves_lf_on_translating_stream(self):
        inventory = self.root / "normal-inventory.json"
        inventory.write_bytes(raw(self.manifest))
        expected = self.api().receipt_bytes
        # Windows' text stdout can translate LF to CRLF. Model only the
        # ordinary text stream conversion, without changing report inputs.
        output = io.BytesIO()
        with io.TextIOWrapper(output, encoding="utf-8", newline="\r\n") as stream:
            with patch.object(sys, "stdout", stream):
                result = ingest.main([str(inventory), "--root", str(self.report_root)])
            stream.flush()
            self.assertEqual(result, 0)
            self.assertEqual(output.getvalue(), expected)

    def test_strict_policy_format_contract_matches_ingress(self):
        # Keep the standalone byte-only contract synchronized without importing
        # the semantic collector at runtime.
        import coverwhy_policy as policy

        self.assertEqual(set(ingest.FORMATS), set(policy.FORMATS))

    def test_extended_native_inventory_preserves_format_identity_and_bytes(self):
        import coverwhy_policy as policy

        fixtures = ROOT / "tests" / "fixtures" / "ingest-native-extensions"
        for flag, fmt, filename in (
            ("c", "gcov-json", "native-gcov.json"),
            ("java", "jacoco-grouped", "native-jacoco-grouped.xml"),
        ):
            data = (fixtures / filename).read_bytes()
            path = f"{flag}/{filename}"
            self.files[path] = data
            self.put(path, data)
            self.manifest["flags"][flag] = {
                "format": fmt,
                "expected_reports": 1,
                "reports": {"unit": report_entry(path, data)},
            }
        self.manifest["expected_flags"] = 5
        result = self.api()
        self.assertTrue(result.complete)
        self.assertEqual(result.receipt["verified_report_count"], 5)
        self.assertEqual(result.receipt_bytes, self.call())
        self.assertEqual(self.api(previous=result.receipt_bytes).receipt_bytes,
                         result.receipt_bytes)
        self.assertEqual(dict(result.formats), {"c": "gcov-json",
            "go": "go", "java": "jacoco-grouped", "lcov": "lcov",
            "python": "coverage-py"})
        # Independently known native outcomes: no unified sum across unlike
        # measurement units; the ingress receipt is byte identity only.
        expected = {"c": (5, 6), "go": (1, 4), "java": (10, 14),
                    "lcov": (3, 4), "python": (3, 4)}
        for flag, fmt in result.formats.items():
            path = self.manifest["flags"][flag]["reports"]["unit"]["path"]
            data = result.reports_by_flag[flag]["unit"]
            self.assertEqual(data, self.files[path])
            files, problems = policy._parse_report(data, fmt)
            self.assertFalse(problems)
            if fmt == "go":
                counts = (sum(weight for rows in files.values()
                              for weight, hit in rows.values() if hit),
                          sum(weight for rows in files.values()
                              for weight, _ in rows.values()))
            else:
                counts = (sum(sum(rows.values()) for rows in files.values()),
                          sum(len(rows) for rows in files.values()))
            self.assertEqual(counts, expected[flag], flag)
        self.assertFalse(result.receipt["identity_verified"])
        self.assertFalse(result.receipt["report_provenance_verified"])

    def test_semantic_canonical_retry_and_scoped_identity(self):
        complete=self.api()
        other=copy.deepcopy(self.manifest)
        other["flags"]=dict(reversed(list(other["flags"].items())))
        other=dict(reversed(list(other.items())))
        retry=self.api(other,complete.receipt_bytes)
        self.assertEqual(retry.attempt,"retry")
        self.assertTrue(retry.complete)
        self.assertEqual(retry.receipt_bytes,complete.receipt_bytes)
        self.assertEqual(self.call(other,complete.receipt_bytes),complete.receipt_bytes)
        # Reusing the same logical ID in distinct flags is valid because
        # identity is the exact (flag,logical_id) pair, not a basename.
        self.assertEqual([(r["flag"],r["id"]) for r in retry.receipt["reports"]],
                         [("go","unit"),("lcov","unit"),("python","unit")])

    def test_partial_arrival_no_bytes_then_resume_exact_inventory(self):
        missing=self.report_root/"py/head.json"
        missing.unlink()
        partial=self.api()
        self.assertFalse(partial.complete)
        self.assertEqual(dict(partial.reports_by_flag),{})
        self.assertEqual(partial.receipt["verified_report_count"],2)
        self.assertEqual(partial.receipt["reports"][-1]["status"],"unavailable_or_unsafe")
        self.assertEqual(self.call(rc=1),partial.receipt_bytes)
        self.put("py/head.json",self.files["py/head.json"])
        resumed=self.api(previous=partial.receipt_bytes)
        self.assertEqual(resumed.attempt,"resume")
        self.assertTrue(resumed.complete)
        self.assertEqual(resumed.receipt_bytes,self.api().receipt_bytes)
        self.assertEqual(self.call(previous=partial.receipt_bytes),resumed.receipt_bytes)

    def test_previous_complete_never_launders_missing_or_wrong_bytes(self):
        prior=self.api().receipt_bytes
        target=self.report_root/"py/head.info"
        data=self.files["py/head.info"]
        target.write_bytes(bytes([data[0]^1])+data[1:])
        mismatch=self.api(previous=prior)
        self.assertFalse(mismatch.complete)
        self.assertEqual(mismatch.attempt,"retry")
        self.assertEqual(mismatch.receipt["reports"][1]["status"],"digest_mismatch")
        self.assertFalse(mismatch.reports_by_flag)
        self.assertEqual(self.call(previous=prior,rc=1),mismatch.receipt_bytes)
        target.write_bytes(data[:-1])
        shorter=self.api(previous=prior)
        self.assertEqual(shorter.receipt["reports"][1]["status"],"size_mismatch")
        self.assertFalse(shorter.reports_by_flag)
        target.write_bytes(data+b"x")
        larger=self.api(previous=prior)
        self.assertEqual(larger.receipt["reports"][1]["status"],"unavailable_or_unsafe")
        self.assertFalse(larger.reports_by_flag)

    def test_scope_or_inventory_conflict_requires_new_run(self):
        prior=self.api().receipt_bytes
        for key,value in (("branch","other"),("run_id","run-2"),("scope","coverage/module"),
                          ("commit","b"*40),("repository","other/repo"),("project","other")):
            with self.subTest(field=key):
                changed=copy.deepcopy(self.manifest)
                changed[key]=value
                self.call(changed,prior,rc=2,expected_error=ingest.CONFLICT)
        changed=copy.deepcopy(self.manifest)
        changed["flags"]["lcov"]["reports"]["unit"]["path"]="py/other.info"
        self.put("py/other.info",self.files["py/head.info"])
        self.call(changed,prior,rc=2,expected_error=ingest.CONFLICT)
        missing=self.report_root/"py/head.json";missing.unlink()
        partial=self.api()
        self.call(changed,partial.receipt_bytes,rc=2,expected_error=ingest.CONFLICT)

    def test_duplicate_groups_reports_paths_and_digests_rejected(self):
        base=copy.deepcopy(self.manifest)
        group=base["flags"]["lcov"]
        # Identical raw byte digest, different file and flag; no double count.
        self.put("py/copied.info",self.files["py/head.info"])
        other=copy.deepcopy(base)
        other["flags"]["copy"]={"format":"lcov","expected_reports":1,
                                "reports":{"copy":report_entry("py/copied.info",self.files["py/head.info"])}}
        other["expected_flags"]=4
        self.call(other,rc=2)
        # Path aliases cannot bypass duplicate identity even with different
        # declared digests; reject before any file is opened.
        for path in ("py/head.info","py/HEAD.INFO"):
            bad=copy.deepcopy(base)
            bad["flags"]["python"]["reports"]["unit"]["path"]=path
            self.call(bad,rc=2)
        bad=copy.deepcopy(base)
        bad["flags"]["LCOV"]=bad["flags"].pop("lcov")
        bad["flags"]["lcov"]=copy.deepcopy(bad["flags"]["python"])
        bad["expected_flags"]=4
        self.call(bad,rc=2)
        bad=copy.deepcopy(base)
        bad["flags"]["lcov"]["reports"]["UNIT"]=copy.deepcopy(group["reports"]["unit"])
        bad["flags"]["lcov"]["expected_reports"]=2
        self.call(bad,rc=2)
        duplicated=raw(base).replace(b'"expected_flags": 3',b'"expected_flags": 3,"expected_flags": 3',1)
        self.assertNotEqual(duplicated,raw(base))
        self.call(duplicated,rc=2)

    def test_incomplete_or_malformed_declared_group_is_not_partial_success(self):
        for key,value in (("expected_flags",True),("expected_flags",4),("expected_flags",0),("flags",[])):
            changed=copy.deepcopy(self.manifest);changed[key]=value
            self.call(changed,rc=2)
        for key,value in (("expected_reports",2),("expected_reports",True),("reports",{}),("format","junit")):
            changed=copy.deepcopy(self.manifest);changed["flags"]["lcov"][key]=value
            self.call(changed,rc=2)

    def test_exact_local_relative_path_and_no_link_bytes(self):
        for path in ("../outside.info","/outside.info","py//head.info","py\\head.info",
                     "py/./head.info","py/-head.info","credentials/head.info",
                     "py/stream:head.info","py/head.info/"):
            changed=copy.deepcopy(self.manifest);changed["flags"]["lcov"]["reports"]["unit"]["path"]=path
            self.call(changed,rc=2)
        target=self.report_root/"py/head.info"
        data=self.files["py/head.info"]
        outside=self.root/"outside.info"
        outside.write_bytes(data)
        target.unlink()
        try:
            target.symlink_to(outside)
        except (OSError,NotImplementedError):
            self.skipTest("symlink unavailable")
        partial=self.api()
        self.assertFalse(partial.complete)
        self.assertFalse(partial.reports_by_flag)
        self.assertEqual(partial.receipt["reports"][1]["status"],"unavailable_or_unsafe")
        self.call(rc=1)
        target.unlink()
        try:
            os.link(outside,target)
        except (OSError,NotImplementedError):
            return
        partial=self.api()
        self.assertFalse(partial.complete)
        self.assertFalse(partial.reports_by_flag)
        self.call(rc=1)

    def test_malformed_prior_receipts_cannot_authorize_retry(self):
        prior=self.api().receipt
        for field,value in (("status","incomplete"),("inventory_sha256","0"*64),
                            ("verified_report_count",False),("expected_report_count",4),
                            ("identity_verified",True)):
            tampered=copy.deepcopy(prior);tampered[field]=value
            self.call(previous=tampered,rc=2)
        tampered=copy.deepcopy(prior)
        tampered["reports"][0]["status"]="digest_mismatch"
        self.call(previous=tampered,rc=2)

    def test_bounded_schema_and_invalid_report_metadata(self):
        for field,value in (("size",False),("size",0),("size",ingest.MAX_REPORT_BYTES+1),
                            ("sha256","A"*64),("sha256",None)):
            changed=copy.deepcopy(self.manifest);changed["flags"]["lcov"]["reports"]["unit"][field]=value
            self.call(changed,rc=2)
        for field,value in (("commit","main"),("project","../unsafe"),("branch","feature//x"),
                            ("repository","https://example/repo"),("run_id","a"*128)):
            changed=copy.deepcopy(self.manifest);changed[field]=value
            self.call(changed,rc=2)
        long_flag=copy.deepcopy(self.manifest)
        long_flag["flags"]["a"*46]=long_flag["flags"].pop("lcov")
        self.call(long_flag,rc=2)
        self.call(b" "*ingest.MAX_MANIFEST+b"{}",rc=2)

    def test_total_budget_and_normalized_alias_refuse_before_report_reads(self):
        oversized=copy.deepcopy(self.manifest)
        for flag in oversized["flags"].values():
            flag["reports"]["unit"]["size"]=ingest.MAX_REPORT_BYTES
        alias=copy.deepcopy(self.manifest)
        alias["flags"]["lcov"]["reports"]["unit"]["path"]="py/é.info"
        alias["flags"]["python"]["reports"]["unit"]["path"]="py/e\u0301.info"
        for malformed in (oversized,alias):
            with patch("coverwhy_ingest.read_selected_bytes",side_effect=AssertionError("no report read")), self.assertRaises(ingest.IngestError):
                self.api(malformed)
            self.call(malformed,rc=2)

    def test_verified_bytes_are_not_semantic_coverage_or_test_authenticity(self):
        malformed=b"not a native coverage report\n"
        self.put("py/head.info",malformed)
        changed=copy.deepcopy(self.manifest)
        changed["flags"]["lcov"]["reports"]["unit"]=report_entry("py/head.info",malformed)
        accepted=self.api(changed)
        self.assertTrue(accepted.complete)
        self.assertEqual(accepted.reports_by_flag["lcov"]["unit"],malformed)
        self.assertNotIn("coverage_percent",accepted.receipt)
        self.assertFalse(accepted.receipt["report_provenance_verified"])
