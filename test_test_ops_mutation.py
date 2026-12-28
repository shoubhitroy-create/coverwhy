from __future__ import annotations
import copy,json,subprocess,sys,tempfile,unittest
from pathlib import Path
from coverwhy_test_ops import mutation
from coverwhy_test_ops.common import InputError
ROOT=Path(__file__).resolve().parent
P="PRIVATE_MUTANT_ID"
def m(n=P,s="killed",f="source",op="arithmetic"):return {"id":n,"file":f,"operator":op,"status":s}
def campaign(*ms, complete=True):return {"complete":complete,"mutants":list(ms)}
CASES={
"mutation-score":({"campaign":campaign(m(),m("b","survived"),m("c","timeout"))},"recorded_score_denominator",2),
"mutation-inventory-diff":({"baseline":campaign(m()),"candidate":campaign(m("b")),"same_mutation_scope":True},"candidate_only",1),
"mutation-regression":({"baseline":campaign(m()),"candidate":campaign(m(s="survived")),"same_mutation_scope":True},"observed_killed_to_not_killed",1),
"mutation-execution":({"planned_mutants":[P,"b"],"campaign":campaign(m(s="timeout"))},"missing",1),
"mutation-waivers":({"campaign":campaign(m(s="equivalent")),"waivers":[{"id":P,"kind":"equivalent","approved":True,"expires":"2026-01-01"}],"as_of":"2026-01-02"},"missing_invalid_or_expired_approval",1),
"mutation-killer-evidence":({"campaign":campaign(m()),"executed_tests":["t1"],"killer_records":[{"mutant":P,"tests":["other"]}],"receipts_complete":True},"contradictory_killer_records",1),
"mutation-changed-files":({"changed_files":["source","missed"],"captured_files":["source"],"campaign":campaign(m()),"same_revision":True},"changed_files_not_captured",1),
"mutation-reproducibility":({"campaigns":[campaign(m()),campaign(m(s="survived"))],"same_execution_context":True},"outcome_disagreements",1),
"mutation-sampling":({"population":[m(),m("b",op="return")],"sampled_ids":[P]},"operator_groups_not_sampled",1),
"mutation-unique-kills":({"tests":["t1","t2"],"campaign":campaign(m(),m("b")),"killer_records":[{"mutant":P,"tests":["t1"]},{"mutant":"b","tests":["t1","t2"]}],"complete_killer_evidence":True},"tests_with_unique_recorded_kills",1),
}
def payload(w,data):return {"schema":"coverwhy-test-ops-input-v1","workflow":w,**data}
class MutationTests(unittest.TestCase):
 def test_cli_all(self):
  for w,(data,k,v) in CASES.items():
   with self.subTest(workflow=w),tempfile.TemporaryDirectory() as tmp:
    p=Path(tmp)/"input.json";p.write_text(json.dumps(payload(w,data)),encoding="utf-8")
    before=p.read_bytes()
    for flag in ("--json",None):
     a=[sys.executable,"-B","-m","coverwhy_test_ops",w,str(p)]+([flag] if flag else [])
     r=subprocess.run(a,cwd=ROOT,capture_output=True,timeout=15)
     self.assertEqual(r.returncode,0,r.stderr);self.assertNotIn(P.encode(),r.stdout+r.stderr)
     if flag:self.assertEqual(json.loads(r.stdout)["facts"][k],v)
     else:self.assertIn(b"advisory only",r.stdout)
     self.assertEqual(p.read_bytes(),before)
 def test_negative_each(self):
  for w,(data,*_) in CASES.items():
   with self.subTest(w=w):
    bad=payload(w,data);bad["unplanned"]=True
    with self.assertRaises(InputError):mutation.WORKFLOWS[w](bad)
 def test_unknown_scope_and_mutant_identity(self):
  data=copy.deepcopy(CASES["mutation-regression"][0]);data["same_mutation_scope"]=False
  self.assertEqual(mutation.mutation_regression(payload("mutation-regression",data))["facts"]["observed_killed_to_not_killed"],0)
  data=copy.deepcopy(CASES["mutation-unique-kills"][0]);data["complete_killer_evidence"]=False
  self.assertIsNone(mutation.mutation_unique_kills(payload("mutation-unique-kills",data))["facts"]["tests_with_unique_recorded_kills"])
  data=copy.deepcopy(CASES["mutation-score"][0]);data["campaign"]["mutants"].append(m())
  with self.assertRaises(InputError):mutation.mutation_score(payload("mutation-score",data))
 def test_explicit_date_and_no_score_claim(self):
  data=copy.deepcopy(CASES["mutation-waivers"][0]);data["as_of"]="20260102"
  with self.assertRaises(InputError):mutation.mutation_waivers(payload("mutation-waivers",data))
  r=mutation.mutation_score(payload("mutation-score",{"campaign":campaign(m(s="error"))}))
  self.assertEqual(r["facts"]["recorded_score_denominator"],0);self.assertFalse(r["facts"]["score_scope_complete"])
if __name__=="__main__":unittest.main()
