from __future__ import annotations
import copy,json,subprocess,sys,tempfile,unittest
from pathlib import Path
from coverwhy_test_ops import assurance
from coverwhy_test_ops.common import InputError
ROOT=Path(__file__).resolve().parent;P="PRIVATE_ASSURANCE";A="a"*64;B="b"*64
CASES={
"harness-controls":({"controls":[{"id":P,"expected":"fail"}],"receipts":[{"id":P,"observed":"pass"}],"same_harness_context":True},"negative_controls_reported_pass",1),
"fault-detection":({"planned_fault_scenarios":[{"scenario":P,"expected_detector":"check"}],"fault_receipts":[{"scenario":P,"injection_state":"recorded_injected","detector":"check","detector_outcome":"not_detected"}]},"recorded_injected_but_not_detected",1),
"fault-restoration":({"required_restorations":[{"resource":P,"baseline_sha256":A}],"state_receipts":[{"resource":P,"after_fault_sha256":B,"after_restore_sha256":B}],"same_resource_scope":True},"observed_residual_digest_mismatch",1),
"metamorphic-relation":({"case_receipts":[{"case":P,"relation":"exact_delta","original":10,"transformed":12,"required_delta":3}],"same_oracle_context":True},"observed_relation_violations",1),
"zero-failure-confidence":({"trials":300,"observed_failures":0,"failure_probability_upper_ppm":10000,"confidence_ppm":950000,"iid_assumption_attested":True,"complete":True},"zero_failure_bound_condition_met",True),
"reporter-consistency":({"expected_reporters":["one","two"],"reporter_receipts":[{"reporter":"one","complete":True,"outcomes":[{"test":P,"outcome":"passed"}]},{"reporter":"two","complete":True,"outcomes":[{"test":P,"outcome":"failed"}]}],"same_invocation_scope":True},"test_identities_with_disagreeing_reporters",1),
"failure-artifact-completeness":({"failed_tests":[P],"required_evidence_kinds":["log","screenshot"],"artifact_receipts":[{"test":P,"kind":"log","status":"available","artifact_id":"artifact1"}]},"missing_evidence_kind_slots",1),
"reproduction-recipe":({"required_fields":["seed","toolchain","revision"],"failed_tests":[P],"recipe_receipts":[{"test":P,"recorded_fields":["seed"]}]},"incomplete_reproduction_recipe",1),
"failure-owner-routes":({"failed_tests":[P,"other"],"ownership_bindings":[{"test":"other","owner":"a"},{"test":"other","owner":"b"}]},"unassigned_failures",1),
"known-failure-disposition":({"known_failure_bindings":[{"test":P,"issue":"bug"}],"issue_status_receipts":[{"issue":"bug","state":"closed"}],"test_results":[{"test":P,"outcome":"failed"}],"same_revision_scope":True},"closed_issue_with_recorded_adverse_test",1),
}
def payload(w,d):return {"schema":"coverwhy-test-ops-input-v1","workflow":w,**d}
class AssuranceTests(unittest.TestCase):
 def test_all_cli(self):
  for w,(d,k,v) in CASES.items():
   with self.subTest(w=w),tempfile.TemporaryDirectory() as tmp:
    p=Path(tmp)/"input.json";p.write_text(json.dumps(payload(w,d)),encoding="utf-8");before=p.read_bytes()
    for flag in ("--json",None):
     args=[sys.executable,"-B","-m","coverwhy_test_ops",w,str(p)]+([flag] if flag else [])
     r=subprocess.run(args,cwd=ROOT,capture_output=True,timeout=15);self.assertEqual(r.returncode,0,r.stderr)
     self.assertNotIn(P.encode(),r.stdout+r.stderr);self.assertEqual(before,p.read_bytes())
     if flag:self.assertEqual(json.loads(r.stdout)["facts"][k],v)
     else:self.assertIn(b"advisory only",r.stdout)
 def test_bad_schema_each(self):
  for w,(d,*_) in CASES.items():
   with self.subTest(w=w),self.assertRaises(InputError):assurance.WORKFLOWS[w]({"schema":"future","workflow":w,**d})
 def test_exact_confidence_boundary_and_nonapplicability(self):
  d=copy.deepcopy(CASES["zero-failure-confidence"][0]);d["trials"]=298
  self.assertFalse(assurance.zero_failure_confidence(payload("zero-failure-confidence",d))["facts"]["zero_failure_bound_condition_met"])
  d["trials"]=299;self.assertTrue(assurance.zero_failure_confidence(payload("zero-failure-confidence",d))["facts"]["zero_failure_bound_condition_met"])
  d["iid_assumption_attested"]=False;self.assertIsNone(assurance.zero_failure_confidence(payload("zero-failure-confidence",d))["facts"]["zero_failure_bound_condition_met"])
  d["iid_assumption_attested"]=True;d["observed_failures"]=1;self.assertIsNone(assurance.zero_failure_confidence(payload("zero-failure-confidence",d))["facts"]["zero_failure_bound_condition_met"])
 def test_negative_controls_not_misrepresented(self):
  d=copy.deepcopy(CASES["fault-detection"][0]);d["fault_receipts"][0]["injection_state"]="not_injected"
  r=assurance.fault_detection(payload("fault-detection",d));self.assertEqual(r["facts"]["recorded_injected_but_not_detected"],0);self.assertTrue(r["uncertainty_reasons"])
  d=copy.deepcopy(CASES["harness-controls"][0]);d["same_harness_context"]=False
  self.assertIsNone(assurance.harness_controls(payload("harness-controls",d))["facts"]["negative_controls_reported_pass"])
if __name__=="__main__":unittest.main()
