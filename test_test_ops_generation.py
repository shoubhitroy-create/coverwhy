from __future__ import annotations
import copy,json,subprocess,sys,tempfile,unittest
from pathlib import Path
from coverwhy_test_ops import generation
from coverwhy_test_ops.common import InputError
ROOT=Path(__file__).resolve().parent;P="PRIVATE_GENERATION"
A="a"*64;B="b"*64
CASES={
"property-trial-budget":({"properties":[{"id":P,"minimum_valid_trials":100}],"receipts":[{"property":P,"complete":True,"valid_trials":20,"discarded_trials":80,"failed_trials":1}]},"complete_trial_budget_shortfalls",1),
"generator-discard":({"baseline":{"valid":90,"discarded":10,"complete":True},"candidate":{"valid":20,"discarded":80,"complete":True},"same_generator_scope":True,"maximum_discard_fraction_ppm":200000},"declared_candidate_discard_fraction_exceeded",True),
"counterexample-minimization":({"original":{"input_sha256":A,"bytes":100,"outcome":"failure","failure_fingerprint":P},"minimized":{"input_sha256":B,"bytes":5,"outcome":"pass","failure_fingerprint":None},"same_oracle_context":True},"bytes_removed",95),
"seed-replay":({"planned_seed":P,"attempt_receipts":[{"attempt_id":"a","seed":P,"outcome":"failure","failure_fingerprint":"f"},{"attempt_id":"b","seed":P,"outcome":"pass","failure_fingerprint":None}],"same_oracle_context":True},"mixed_pass_failure_observed",True),
"label-coverage":({"minimum_label_fraction_ppm":[{"label":P,"fraction_ppm":100000}],"total_valid_trials":100,"label_counts":[{"label":P,"count":2}],"complete":True},"labels_with_threshold_shortfall",1),
"seed-schedule":({"required_seeds":[{"seed":P,"minimum_attempts":2}],"observed_seed_receipts":[{"seed":P,"attempt_id":"a","completed":True}]},"seeds_without_completed_attempt_minimum",1),
"boundary-bins":({"declared_bins":[{"lower":0,"upper":0,"minimum":1},{"lower":1,"upper":9,"minimum":1},{"lower":10,"upper":10,"minimum":1}],"observed_values":[0,5,8],"complete":True},"bins_below_declared_minimum",1),
"generated-input-diversity":({"entries":[A,A,B],"complete":True,"minimum_distinct":3},"distinct_input_digests",2),
"model-transition-coverage":({"required_transitions":[{"from":P,"action":"start","to":"running"},{"from":"running","action":"stop","to":"done"}],"observed_transitions":[{"from":P,"action":"start","to":"running"}],"complete":True},"unobserved_required_transitions",1),
"differential-oracle":({"case_receipts":[{"case":P,"reference":{"state":"completed","result_fingerprint":A},"candidate":{"state":"completed","result_fingerprint":B}}],"same_oracle_scope":True},"comparable_result_disagreements",1)
}
def payload(w,d):return {"schema":"coverwhy-test-ops-input-v1","workflow":w,**d}
class GenerationTests(unittest.TestCase):
 def test_each_cli(self):
  for w,(d,key,expected) in CASES.items():
   with self.subTest(w=w),tempfile.TemporaryDirectory() as tmp:
    p=Path(tmp)/"input.json";p.write_text(json.dumps(payload(w,d)),encoding="utf-8");before=p.read_bytes()
    for flag in ("--json",None):
     a=[sys.executable,"-B","-m","coverwhy_test_ops",w,str(p)]+([flag] if flag else [])
     r=subprocess.run(a,cwd=ROOT,capture_output=True,timeout=15);self.assertEqual(r.returncode,0,r.stderr)
     self.assertNotIn(P.encode(),r.stdout+r.stderr);self.assertEqual(p.read_bytes(),before)
     if flag:self.assertEqual(json.loads(r.stdout)["facts"][key],expected)
     else:self.assertIn(b"advisory only",r.stdout)
 def test_bad_shape_each(self):
  for w,(d,*_) in CASES.items():
   with self.subTest(w=w),self.assertRaises(InputError):generation.WORKFLOWS[w]({"schema":"future","workflow":w,**d})
 def test_unknown_scope_withholds_claims(self):
  d=copy.deepcopy(CASES["generator-discard"][0]);d["same_generator_scope"]=False
  self.assertIsNone(generation.generator_discard(payload("generator-discard",d))["facts"]["declared_candidate_discard_fraction_exceeded"])
  d=copy.deepcopy(CASES["differential-oracle"][0]);d["case_receipts"][0]["candidate"]={"state":"timeout","result_fingerprint":None}
  r=generation.differential_oracle(payload("differential-oracle",d));self.assertEqual(r["facts"]["comparable_result_disagreements"],0);self.assertTrue(r["uncertainty_reasons"])
 def test_data_integrity(self):
  d=copy.deepcopy(CASES["boundary-bins"][0]);d["declared_bins"].append({"lower":9,"upper":11,"minimum":1})
  with self.assertRaises(InputError):generation.boundary_bins(payload("boundary-bins",d))
  d=copy.deepcopy(CASES["generated-input-diversity"][0]);d["entries"].append("not digest")
  with self.assertRaises(InputError):generation.generated_input_diversity(payload("generated-input-diversity",d))
if __name__=="__main__":unittest.main()
