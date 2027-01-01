"""Actual native artifact pipeline, typed redaction and fail-closed CLI controls."""
from __future__ import annotations

import copy
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path

import coverwhy_ingest as ingress
import coverwhy_local_evaluation as evaluation

ROOT=Path(__file__).resolve().parent
PY=ROOT/"examples/branch-line-adapters"
JAVA=ROOT/"examples/java-line-adapters"
GO=ROOT/"examples/walkthrough/go-shrink-jump"
CANARY="ACCOUNT_CANARY_72451"


def raw(data):
    return (json.dumps(data,ensure_ascii=True)+"\n").encode()


def entry(path,data):
    return {"path":path,"size":len(data),"sha256":sha256(data).hexdigest()}


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(prefix="cw-local-eval-")
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve()
        self.reports=self.root/"reports"
        self.source=self.root/"source"
        self.reports.mkdir()
        self.source.mkdir()
        shutil.copy2(PY/"app.py",self.source/"app.py")
        shutil.copytree(JAVA/"candidate/src",self.source/"src")
        shutil.copy2(GO/"calc.go",self.source/"calc.go")
        shutil.copy2(GO/"calc_test.go",self.source/"calc_test.go")
        (self.source/"go.mod").write_text("module example.com/walkthrough\n\ngo 1.22\n",encoding="utf-8")
        self.files={
            "coverage-py":(PY/"head.json").read_bytes(),
            "lcov":(PY/"head.info").read_bytes(),
            "cobertura":(PY/"head.xml").read_bytes(),
            "jacoco":(JAVA/"head/jacoco.xml").read_bytes(),
            "go":(GO/"head.out").read_bytes(),
        }
        self.paths={}
        for fmt,content in self.files.items():
            path=CANARY+"-"+fmt+".report"
            (self.reports/path).write_bytes(content)
            self.paths[fmt]=path
        self.mapping={"schema":evaluation.CONFIG_SCHEMA,"path_fixes":[{"from":"fixtures/","to":"src/fixtures/"},
                      {"from":"other/","to":"src/other/"}],"ignore":[],"normalize_separators":False}

    def manifest(self,*formats):
        if not formats:formats=("coverage-py","jacoco","go")
        return {"schema":ingress.MANIFEST_SCHEMA,"project":CANARY,"repository":"example/"+CANARY,
                "branch":"feature/"+CANARY,"commit":"a"*40,"run_id":"run-"+CANARY,"scope":"coverage/"+CANARY,
                "expected_flags":len(formats),"flags":{
                    ("flag-"+fmt+"-"+CANARY):{"format":fmt,"expected_reports":1,
                    "reports":{"id-"+CANARY:entry(self.paths[fmt],self.files[fmt])}} for fmt in formats}}

    def run_cli(self,manifest=None,*,native=0,mapping=None,previous=None,receipt_out=None,
                source_root=None,report_root=None,rc=0,extra=()):
        manifest=self.manifest() if manifest is None else manifest
        path=self.root/"manifest.json"
        path.write_bytes(manifest if isinstance(manifest,bytes) else raw(manifest))
        mapping=self.mapping if mapping is None else mapping
        config=self.root/"mapping.json"
        config.write_bytes(mapping if isinstance(mapping,bytes) else raw(mapping))
        args=[sys.executable,"-B","-m","coverwhy_local_evaluation",str(path),
              "--report-root",str(report_root or self.reports),"--source-root",str(source_root or self.source),
              "--native-exit",str(native),"--mapping-config",str(config),*extra]
        if previous is not None:
            args += ["--previous-receipt",str(previous)]
        if receipt_out is not None:
            args += ["--receipt-out",str(receipt_out)]
        result=subprocess.run(args,cwd=ROOT,capture_output=True,check=False,timeout=30)
        self.assertEqual(result.returncode,rc,result.stdout+result.stderr)
        self.assertEqual(result.stderr,b"")
        self.assertNotIn(CANARY.encode(),result.stdout)
        self.assertNotIn(str(self.root).encode(),result.stdout)
        self.assertNotIn(b"src/fixtures/A.java",result.stdout)
        self.assertNotIn(b"app.py",result.stdout)
        self.assertNotIn(b"partial_lines",result.stdout)
        body=json.loads(result.stdout)
        self.assertEqual(body["schema"],evaluation.SCHEMA)
        self.assertEqual(body["exit_code"],rc)
        self.assertIs(body["policy_evaluated"],False)
        self.assertIsNone(body["gate_verdict"])
        self.assertIs(body["identity_verified"],False)
        self.assertIs(body["report_provenance_verified"],False)
        self.assertIs(body["network_verified"],False)
        return body

    def test_native_disjoint_line_and_statement_measurements_redacted(self):
        def snapshot():
            return {str(p):sha256(p.read_bytes()).hexdigest() for folder in (self.source,self.reports)
                    for p in folder.rglob("*") if p.is_file()}
        before=snapshot()
        body=self.run_cli()
        self.assertEqual(before,snapshot())
        self.assertEqual(body["evidence_status"],"measurement_available")
        self.assertEqual(body["status"],"measurement_available")
        self.assertRegex(body["workspace_id"],r"^workspace-[a-f0-9]{64}$")
        self.assertRegex(body["request_id"],r"^request-[a-f0-9]{64}$")
        self.assertRegex(body["mapping_config_sha256"],r"^[a-f0-9]{64}$")
        self.assertEqual(body["ingress"]["verified_report_count"],3)
        evidence=body["measurement"]
        for fmt,covered,measured,unit in (("coverage-py",3,4,"lines"),("jacoco",6,12,"lines"),("go",1,4,"statements")):
            item=evidence["by_format"][fmt]
            self.assertEqual((item["covered"],item["measured"],item["unit"]),(covered,measured,unit))
            self.assertEqual(item["flag_count"],1)
            self.assertNotIn("flags",item)
        subset=evidence["line_subset"]
        self.assertEqual(subset["native"],{"covered":9,"measured":16,"percent":"56.25","status":"observed"})
        self.assertEqual(subset["excluded_statement_flag_count"],1)
        self.assertFalse(subset["all_selected_flags_are_line_formats"])
        self.assertIsNone(subset["experimental"]["percent"])
        self.assertEqual(subset["experimental"]["status"],"inconclusive")
        self.assertNotIn("files",subset)
        self.assertEqual(body["private_receipt_output"],"not_requested")
        self.assertFalse((self.root/"receipt.json").exists())

    def test_native_lcov_cobertura_and_go_only_scope_metrics(self):
        lcov=self.run_cli(self.manifest("lcov"))["measurement"]["line_subset"]
        self.assertEqual(lcov["native"]["percent"],"75.00")
        self.assertEqual(lcov["experimental"],{"hit":2,"partial":1,"miss":1,"unknown":0,
                                               "status":"observed","percent":"50.00"})
        cobertura=self.run_cli(self.manifest("cobertura"))["measurement"]["line_subset"]
        self.assertEqual(cobertura["native"]["percent"],"75.00")
        self.assertEqual(cobertura["experimental"]["unknown"],3)
        self.assertIsNone(cobertura["experimental"]["percent"])
        go=self.run_cli(self.manifest("go"))["measurement"]
        self.assertEqual(go["by_format"]["go"]["percent"],"25.00")
        self.assertEqual(go["line_subset"]["native"]["status"],"not_applicable")
        self.assertIsNone(go["line_subset"]["native"]["percent"])

    def test_same_source_incompatible_formats_withhold_common_metric(self):
        body=self.run_cli(self.manifest("lcov","coverage-py"),rc=1)
        self.assertEqual(body["evidence_status"],"partial_metrics")
        self.assertEqual(body["measurement"]["by_format"]["lcov"]["percent"],"75.00")
        self.assertEqual(body["measurement"]["by_format"]["coverage-py"]["percent"],"75.00")
        subset=body["measurement"]["line_subset"]
        self.assertEqual(subset["native"],{"covered":None,"measured":None,"percent":None,"status":"inconclusive"})
        self.assertEqual(subset["experimental"],{"hit":None,"partial":None,"miss":None,"unknown":None,
                                                "percent":None,"status":"inconclusive"})
        self.assertEqual(body["issues"]["same_source_multiple_line_formats"],1)

    def test_deterministic_request_and_workspace_scope_ids(self):
        manifest=self.manifest("lcov")
        first=self.run_cli(manifest)
        changed=dict(reversed(list(manifest.items())))
        same=self.run_cli(changed,mapping=dict(reversed(list(self.mapping.items()))))
        self.assertEqual(first,same)
        run=copy.deepcopy(manifest);run["run_id"]="different"
        new_run=self.run_cli(run)
        self.assertEqual(first["workspace_id"],new_run["workspace_id"])
        self.assertNotEqual(first["request_id"],new_run["request_id"])
        branch=copy.deepcopy(manifest);branch["branch"]="other/branch"
        new_branch=self.run_cli(branch)
        self.assertNotEqual(first["workspace_id"],new_branch["workspace_id"])
        changed_config=copy.deepcopy(self.mapping);changed_config["normalize_separators"]=True
        config_result=self.run_cli(manifest,mapping=changed_config)
        self.assertEqual(first["workspace_id"],config_result["workspace_id"])
        self.assertNotEqual(first["request_id"],config_result["request_id"])
        native_failed=self.run_cli(manifest,native=17,rc=17)
        self.assertEqual(first["workspace_id"],native_failed["workspace_id"])
        self.assertNotEqual(first["request_id"],native_failed["request_id"])

    def test_private_exact_receipt_and_idempotent_retry(self):
        manifest=self.manifest("lcov")
        original=self.root/"initial-receipt.json"
        first=self.run_cli(manifest,receipt_out=original)
        prior=original.read_bytes()
        expected=ingress.validate_manifest(raw(manifest),self.reports).receipt_bytes
        self.assertEqual(prior,expected)
        self.assertEqual(first["ingress"]["receipt_sha256"],sha256(expected).hexdigest())
        self.assertEqual(first["private_receipt_output"],"written")
        second=self.root/"retry-receipt.json"
        changed=dict(reversed(list(manifest.items())))
        retry=self.run_cli(changed,previous=original,receipt_out=second)
        self.assertEqual(first,retry)
        self.assertEqual(second.read_bytes(),expected)
        self.assertEqual(original.read_bytes(),prior)

    def test_missing_report_withholds_all_measurement_and_resumes(self):
        manifest=self.manifest()
        missing=self.reports/self.paths["coverage-py"]
        missing.unlink()
        partial_path=self.root/"partial-receipt.json"
        partial=self.run_cli(manifest,receipt_out=partial_path,rc=1)
        self.assertEqual(partial["evidence_status"],"incomplete_inventory")
        self.assertEqual(partial["ingress"]["verified_report_count"],2)
        self.assertEqual(partial["ingress"]["expected_report_count"],3)
        self.assertIsNone(partial["measurement"])
        self.assertEqual(json.loads(partial_path.read_bytes())["status"],"incomplete")
        missing.write_bytes(self.files["coverage-py"])
        resumed=self.run_cli(manifest,previous=partial_path)
        self.assertEqual(resumed["request_id"],partial["request_id"])
        self.assertEqual(resumed["workspace_id"],partial["workspace_id"])
        self.assertEqual(resumed["evidence_status"],"measurement_available")
        self.assertEqual(resumed["ingress"]["verified_report_count"],3)

    def test_native_failure_has_precedence_over_measurements_or_invalid_inventory(self):
        manifest=self.manifest("lcov")
        complete=self.run_cli(manifest,native=17,rc=17)
        self.assertEqual(complete["status"],"native_failed")
        self.assertEqual(complete["evidence_status"],"measurement_available")
        self.assertIsNotNone(complete["measurement"])
        target=self.reports/self.paths["lcov"]
        target.unlink()
        partial=self.run_cli(manifest,native=17,rc=17)
        self.assertEqual(partial["status"],"native_failed")
        self.assertEqual(partial["evidence_status"],"incomplete_inventory")
        self.assertIsNone(partial["measurement"])
        broken=copy.deepcopy(manifest);broken["expected_flags"]=2
        invalid=self.run_cli(broken,native=17,rc=17)
        self.assertEqual(invalid["status"],"native_failed")
        self.assertEqual(invalid["evidence_status"],"invalid_inventory")
        self.assertIsNone(invalid["request_id"])

    def test_digest_valid_malformed_native_input_withholds_entire_aggregate(self):
        manifest=self.manifest()
        malformed=b"bad native coverage "+CANARY.encode()+b"\n"
        (self.reports/self.paths["coverage-py"]).write_bytes(malformed)
        manifest["flags"]["flag-coverage-py-"+CANARY]["reports"]["id-"+CANARY]=entry(self.paths["coverage-py"],malformed)
        valid=self.run_cli(manifest,rc=1)
        self.assertEqual(valid["ingress"]["status"],"complete")
        self.assertEqual(valid["ingress"]["verified_report_count"],3)
        self.assertEqual(valid["evidence_status"],"aggregate_inconclusive")
        self.assertIsNone(valid["measurement"])
        self.assertGreater(valid["issues"]["strict_flag_evidence_incomplete"],0)

    def test_manifest_and_prior_conflict_do_not_emit_private_receipt(self):
        manifest=self.manifest("lcov")
        invalid=copy.deepcopy(manifest)
        invalid["expected_flags"]=2
        receipt=self.root/"must-not-exist.json"
        body=self.run_cli(invalid,receipt_out=receipt,rc=2)
        self.assertEqual(body["evidence_status"],"invalid_inventory")
        self.assertIsNone(body["request_id"])
        self.assertFalse(receipt.exists())
        duplicate=raw(manifest).replace(b'"expected_flags": 1',b'"expected_flags": 1,"expected_flags": 1',1)
        self.assertNotEqual(duplicate,raw(manifest))
        self.assertEqual(self.run_cli(duplicate,receipt_out=receipt,rc=2)["evidence_status"],"invalid_inventory")
        self.assertFalse(receipt.exists())
        previous=self.root/"previous.json"
        self.run_cli(manifest,receipt_out=previous)
        manifest["branch"]="another"
        conflict=self.run_cli(manifest,previous=previous,receipt_out=receipt,rc=2)
        self.assertEqual(conflict["evidence_status"],"inventory_conflict")
        self.assertFalse(receipt.exists())

    def test_mapping_and_output_refusal_no_overwrite_or_input_root_write(self):
        manifest=self.manifest("lcov")
        bad=copy.deepcopy(self.mapping);bad["threshold"]=100
        self.assertEqual(self.run_cli(manifest,mapping=bad,rc=2)["evidence_status"],"invalid_request")
        receipt=self.root/"existing.json"
        receipt.write_bytes(b"existing")
        body=self.run_cli(manifest,receipt_out=receipt,rc=2)
        self.assertEqual(body["evidence_status"],"receipt_output_failed")
        self.assertIsNone(body["measurement"])
        self.assertEqual(receipt.read_bytes(),b"existing")
        for folder in (self.source,self.reports):
            path=folder/"not-written.json"
            self.assertEqual(self.run_cli(manifest,receipt_out=path,rc=2)["evidence_status"],"receipt_output_failed")
            self.assertFalse(path.exists())
        refused=self.run_cli(manifest,native=3,receipt_out=receipt,rc=3)
        self.assertEqual(refused["status"],"native_failed")
        self.assertEqual(refused["evidence_status"],"receipt_output_failed")
        self.assertEqual(receipt.read_bytes(),b"existing")
        linked=self.root/"linked.json"
        try:
            linked.symlink_to(receipt)
        except (OSError,NotImplementedError):
            return
        self.assertEqual(self.run_cli(manifest,receipt_out=linked,rc=2)["evidence_status"],"receipt_output_failed")
        self.assertEqual(receipt.read_bytes(),b"existing")
        self.assertTrue(linked.is_symlink())

    def test_over_limit_aggregate_refused_despite_verified_ingress(self):
        # Ingress deliberately has a broader bounded inventory than aggregate.
        manifest=self.manifest("lcov")
        manifest["flags"]={}
        for i in range(17):
            path=f"extra-{i}.info"
            data=self.files["lcov"]+f"# distinct fixture {i}\n".encode()
            (self.reports/path).write_bytes(data)
            manifest["flags"][f"flag-{i}"]={"format":"lcov","expected_reports":1,
                                           "reports":{"report":entry(path,data)}}
        manifest["expected_flags"]=17
        body=self.run_cli(manifest,rc=2)
        self.assertEqual(body["ingress"]["verified_report_count"],17)
        self.assertEqual(body["evidence_status"],"aggregate_unavailable")
        self.assertIsNone(body["measurement"])

    def test_invalid_native_exit_and_linked_root_withheld(self):
        manifest=self.manifest("lcov")
        for native in ("no",True,-1,256):
            with self.subTest(native=native):
                body=self.run_cli(manifest,native=native,rc=2)
                self.assertEqual(body["evidence_status"],"invalid_request")
                self.assertIsNone(body["native_exit"])
        alias=self.root/"linked-source"
        try:
            alias.symlink_to(self.source,target_is_directory=True)
        except (OSError,NotImplementedError):
            return
        failed=self.run_cli(manifest,source_root=alias,rc=2)
        self.assertEqual(failed["evidence_status"],"invalid_request")
        self.assertIsNone(failed["measurement"])
