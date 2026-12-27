from __future__ import annotations
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from coverwhy_test_ops import collection
from coverwhy_test_ops.common import InputError, parse
ROOT=Path(__file__).resolve().parent
CANARY="PRIVATE_TEST_CANARY_01"
AXES=[{"axis":"platform","values":["win","linux"]},{"axis":"python","values":["39","312"]},{"axis":"mode","values":["debug","release"]}]
PLAN=[{"id":"s1","tests":[CANARY,"test_b"]},{"id":"s2","tests":["test_c"]}]
CASES={
 "collection-diff":({"baseline":{"complete":True,"tests":[CANARY,"test_b"]},"candidate":{"complete":True,"tests":["test_b","test_c"]},"same_collection_scope":True},"baseline_only",1,"collection_decreased"),
 "inventory-contract":({"required":[CANARY,"test_b"],"permitted_optional":["test_c"],"observed":{"complete":True,"tests":["test_b","other"]}},"required_not_observed",1,"required_test_not_collected"),
 "shard-plan":({"inventory":[CANARY,"test_b","test_c"],"shards":[{"id":"s1","tests":[CANARY]},{"id":"s2","tests":[CANARY,"other"]}]},"overlap_identities",1,"test_assigned_to_multiple_shards"),
 "shard-selection":({"plan":PLAN,"receipts":[{"id":"s1","complete":True,"tests":[CANARY,"test_c"]}],"same_invocation_scope":True},"confirmed_complete_omissions",1,"complete_shard_omitted_assigned_test"),
 "parameter-matrix":({"axes":AXES,"observed_cells":[["win","39","debug"]],"complete":True},"missing_cells",7,"parameter_combinations_missing"),
 "pairwise-matrix":({"axes":AXES,"observed_cells":[["win","39","debug"],["linux","312","release"]],"complete":True},"missing_pairs",6,"pairwise_interactions_missing"),
 "selection-policy":({"test_inventory":[{"id":CANARY,"labels":["critical"]},{"id":"test_b","labels":["slow"]}],"selected":["test_b"],"required_labels":["critical"],"excluded_labels":["slow"],"complete":True},"excluded_selected",1,"excluded_label_test_selected"),
 "collector-health":({"expected_collectors":["one","two","three"],"receipts":[{"id":"one","status":"error","collected":5},{"id":"two","status":"completed","collected":0}]},"reported_errors",1,"collector_reported_error"),
 "identity-migration":({"baseline":{"complete":True,"tests":[CANARY,"old_b"]},"candidate":{"complete":True,"tests":["new_a","new_b"]},"rename_map":[{"old":CANARY,"new":"new_a"},{"old":"old_b","new":"new_a"}]},"conflicting_mapping_rows",2,"rename_map_conflicts_or_unbound"),
 "shard-balance":({"plan":PLAN,"historical_durations_ms":[{"id":CANARY,"ms":50},{"id":"test_b","ms":20},{"id":"test_c","ms":10}],"same_measurement_context":True},"historical_load_spread_ms",60,None),
}
def payload(workflow, obj):
    return {"schema":"coverwhy-test-ops-input-v1","workflow":workflow,**obj}
class TestCollection(unittest.TestCase):
    def test_all_actual_command_paths_and_privacy(self):
        for workflow,(data,key,wanted,reason) in CASES.items():
            with self.subTest(workflow=workflow), tempfile.TemporaryDirectory() as tmp:
                path=Path(tmp)/"input.json";path.write_text(json.dumps(payload(workflow,data)),encoding="utf-8")
                before=path.read_bytes()
                p=subprocess.run([sys.executable,"-B","-m","coverwhy_test_ops",workflow,str(path),"--json"],cwd=ROOT,capture_output=True,timeout=15)
                self.assertEqual(p.returncode,0,p.stderr)
                self.assertNotIn(CANARY.encode(),p.stdout+p.stderr)
                report=json.loads(p.stdout)
                self.assertEqual(report["facts"][key],wanted)
                self.assertTrue(report["advisory_only"])
                if reason:self.assertIn(reason,report["review_reasons"])
                self.assertEqual(path.read_bytes(),before)
                plain=subprocess.run([sys.executable,"-B","-m","coverwhy_test_ops",workflow,str(path)],cwd=ROOT,capture_output=True,timeout=15)
                self.assertEqual(plain.returncode,0)
                self.assertIn(b"advisory only",plain.stdout)
                self.assertNotIn(CANARY.encode(),plain.stdout+plain.stderr)
    def test_collection_plain_wording_preserves_schema_for_equal_and_lower_totals(self):
        for candidate in (["test_b", "test_c"], ["test_b"]):
            data=payload("collection-diff", {"baseline":{"complete":True,"tests":[CANARY,"test_b"]},
                         "candidate":{"complete":True,"tests":candidate},"same_collection_scope":True})
            with self.subTest(candidate_count=len(candidate)), tempfile.TemporaryDirectory() as tmp:
                path=Path(tmp)/"collection.json";path.write_text(json.dumps(data),encoding="utf-8")
                command=[sys.executable,"-B","-m","coverwhy_platform","test-ops","collection-diff",str(path)]
                plain=subprocess.run(command,cwd=ROOT,capture_output=True,timeout=15)
                self.assertEqual(plain.returncode,0,plain.stderr)
                self.assertIn(b"previously listed tests absent from candidate collection",plain.stdout)
                self.assertNotIn(b"collection decreased",plain.stdout)
                self.assertIn(f"candidate listed: {len(candidate)}".encode(),plain.stdout)
                structured=subprocess.run(command+["--json"],cwd=ROOT,capture_output=True,timeout=15)
                self.assertEqual(structured.returncode,0,structured.stderr)
                report=json.loads(structured.stdout)
                self.assertEqual(report["review_reasons"],["collection_decreased"])
                self.assertEqual(report["facts"]["baseline_only"],1)
                self.assertEqual(report["facts"]["candidate_listed"],len(candidate))
                self.assertNotIn(CANARY.encode(),plain.stdout+plain.stderr+structured.stdout+structured.stderr)
    def test_bad_shape_each_workflow(self):
        for workflow,(data,*_) in CASES.items():
            with self.subTest(workflow=workflow):
                bad=payload(workflow,data);bad["schema"]="future"
                with self.assertRaises(InputError):collection.WORKFLOWS[workflow](bad)
    def test_partial_evidence_withholds_omission_claims(self):
        for workflow,key,_prefix in (("collection-diff","same_collection_scope",None),("parameter-matrix","complete",None),("pairwise-matrix","complete",None),("shard-balance","same_measurement_context",None)):
            data=copy.deepcopy(CASES[workflow][0]);data[key]=False
            r=collection.WORKFLOWS[workflow](payload(workflow,data))
            self.assertFalse(r["review_reasons"])
            self.assertTrue(r["uncertainty_reasons"])
            if workflow=="shard-balance": self.assertIsNone(r["facts"]["historical_load_spread_ms"])
        data=copy.deepcopy(CASES["shard-selection"][0]);data["receipts"][0]["complete"]=False
        self.assertEqual(collection.shard_selection(payload("shard-selection",data))["facts"]["confirmed_complete_omissions"],0)
    def test_shard_selection_unverified_invocation_is_not_misassignment(self):
        data={"plan":[{"id":"old","tests":[CANARY]}],
              "receipts":[{"id":"other","complete":True,"tests":["new_test"]}],
              "same_invocation_scope":False}
        r=collection.shard_selection(payload("shard-selection",data))
        self.assertIsNone(r["facts"]["observed_outside_assignment"])
        self.assertIsNone(r["facts"]["unexpected_shards"])
        self.assertIsNone(r["facts"]["missing_receipts"])
        self.assertFalse(r["review_reasons"])
        self.assertTrue(r["uncertainty_reasons"])
    def test_collection_contract_adversarial_inputs(self):
        for raw in (b'{"x":1,"x":2}',b'{"x":NaN}',b'{"x":1.5}',b'{"x":999999999999999999999999}'):
            with self.assertRaises(InputError):parse(raw)
        for workflow,edit in (("shard-plan",lambda x:x["inventory"].append(CANARY)),("inventory-contract",lambda x:x["permitted_optional"].append(CANARY)),("parameter-matrix",lambda x:x["observed_cells"].append(["bad","39","debug"])),("collector-health",lambda x:x["receipts"].append(x["receipts"][0]))):
            data=copy.deepcopy(CASES[workflow][0]);edit(data)
            with self.assertRaises(InputError):collection.WORKFLOWS[workflow](payload(workflow,data))
    def test_matched_rename_not_guessed(self):
        data={"baseline":{"complete":True,"tests":[CANARY]},"candidate":{"complete":True,"tests":["replacement"]},"rename_map":[{"old":CANARY,"new":"replacement"}]}
        r=collection.identity_migration(payload("identity-migration",data))
        self.assertEqual(r["facts"]["validated_one_to_one"],1)
        self.assertFalse(r["review_reasons"])
    def test_cli_error_hides_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/CANARY;path.write_text("bad",encoding="utf-8")
            p=subprocess.run([sys.executable,"-B","-m","coverwhy_test_ops","collection-diff",str(path),"--json"],cwd=ROOT,capture_output=True)
            self.assertEqual(p.returncode,2)
            self.assertNotIn(CANARY.encode(),p.stdout+p.stderr)

if __name__=="__main__":unittest.main()
