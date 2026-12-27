from __future__ import annotations
import copy,json,subprocess,sys,tempfile,unittest
from pathlib import Path
from coverwhy_test_ops import requirements
from coverwhy_test_ops.common import InputError
ROOT=Path(__file__).resolve().parent
P="PRIVATE_REQ_CANARY"
def edge(a=P,b="test1",key="requirement"):return {key:a,"test":b}
CASES={
"requirement-trace":({"requirements":[P,"second"],"tests":["test1"],"links":[edge()]},"unlinked_requirements",1),
"requirement-execution":({"requirements":[P],"required_test_links":[edge(),edge(b="test2")],"outcomes":[{"id":"test1","outcome":"failed"}],"complete":False,"same_revision":True},"linked_adverse_outcome",1),
"unlinked-tests":({"tests":["test1","test2","test3"],"requirements":[P],"links":[edge()],"explicit_unlinked_allowance":["test2"]},"unexplained_unlinked_tests",1),
"requirement-change-plan":({"changed_requirements":[P],"links":[edge(),edge(b="test2")],"planned_tests":["test1"],"same_revision":True},"linked_tests_not_planned",1),
"acceptance-criteria":({"criteria":[{"id":"criterion1","requirement":P},{"id":"criterion2","requirement":P}],"test_links":[edge("criterion1","test1","criterion")],"outcomes":[{"id":"test1","outcome":"passed"}],"same_revision":True},"criteria_without_test_links",1),
"verification-methods":({"requirements":[{"id":P,"required_methods":["automatic","manual"]}],"method_receipts":[{"requirement":P,"method":"automatic","outcome":"recorded_evidence"}]},"missing_required_method_slots",1),
"risk-test-plan":({"risks":[{"id":P,"severity":"critical"}],"links":[edge(P,"test1","risk")],"planned_tests":["test1"],"minimum_distinct_tests":{"critical":2,"high":1,"medium":1,"low":0}},"critical_gaps",1),
"requirement-revision-receipts":({"required_versions":[{"id":P,"revision":"r2"}],"verification_receipts":[{"requirement":P,"revision":"r1","receipt_id":"receipt1"}]},"requirements_only_stale_or_missing",1),
"traceability-drift":({"baseline_links":[edge()],"candidate_links":[edge(b="test2")],"same_traceability_scope":True},"requirements_with_both_removed_and_added_links",1),
"retired-requirement-links":({"requirements":[{"id":P,"state":"active"},{"id":"retired","state":"retired"}],"tests":[{"id":"test1","state":"disabled"},{"id":"test2","state":"active"}],"links":[edge(),edge("retired","test2")]},"active_requirements_linked_to_disabled_or_retired_tests",1),
}
def payload(w,obj):return {"schema":"coverwhy-test-ops-input-v1","workflow":w,**obj}
class RequirementTests(unittest.TestCase):
 def test_each_cli(self):
  for w,(data,k,v) in CASES.items():
   with self.subTest(w=w),tempfile.TemporaryDirectory() as tmp:
    p=Path(tmp)/"input.json";p.write_text(json.dumps(payload(w,data)),encoding="utf-8");before=p.read_bytes()
    for flag in ("--json",None):
     args=[sys.executable,"-B","-m","coverwhy_test_ops",w,str(p)]+([flag] if flag else [])
     r=subprocess.run(args,cwd=ROOT,capture_output=True,timeout=15)
     self.assertEqual(r.returncode,0,r.stderr);self.assertNotIn(P.encode(),r.stdout+r.stderr)
     if flag:self.assertEqual(json.loads(r.stdout)["facts"][k],v)
     else:self.assertIn(b"advisory only",r.stdout)
     self.assertEqual(before,p.read_bytes())
 def test_bad_shape_each(self):
  for w,(data,*_) in CASES.items():
   with self.subTest(w=w):
    bad=payload(w,data);bad["workflow"]="wrong"
    with self.assertRaises(InputError):requirements.WORKFLOWS[w](bad)
 def test_uncertainty_does_not_pass(self):
  data=copy.deepcopy(CASES["requirement-execution"][0]);data["outcomes"]=[{"id":"test1","outcome":"passed"},{"id":"test2","outcome":"passed"}]
  r=requirements.requirement_execution(payload("requirement-execution",data))
  self.assertEqual(r["facts"]["all_declared_tests_reported_passed"],0);self.assertTrue(r["uncertainty_reasons"])
  data["complete"]=True;self.assertEqual(requirements.requirement_execution(payload("requirement-execution",data))["facts"]["all_declared_tests_reported_passed"],1)
 def test_duplicate_mapping_and_receipt_rejected(self):
  data=copy.deepcopy(CASES["requirement-trace"][0]);data["links"]*=2
  with self.assertRaises(InputError):requirements.requirement_trace(payload("requirement-trace",data))
  data=copy.deepcopy(CASES["requirement-revision-receipts"][0]);data["verification_receipts"]*=2
  with self.assertRaises(InputError):requirements.requirement_revision_receipts(payload("requirement-revision-receipts",data))
if __name__=="__main__":unittest.main()
