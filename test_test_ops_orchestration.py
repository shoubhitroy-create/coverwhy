from __future__ import annotations
import copy,json,subprocess,sys,tempfile,unittest
from pathlib import Path
from coverwhy_test_ops import orchestration
from coverwhy_test_ops.common import InputError
ROOT=Path(__file__).resolve().parent;P="PRIVATE_ORCHESTRATION"
def counts(p=0,f=0):return {"passed":p,"failed":f,"error":0,"skipped":0,"unknown":0}
def cov(shard,m,c):return {"shard":shard,"complete":True,"units":{"measured":m,"covered":c}}
RECEIPTS=[cov("one",[P,"u2"],[P]),cov("two",["u2","u3"],["u2"])]
CASES={
"junit-shard-rollup":({"expected_shards":["one","two"],"shard_totals":[{"shard":"one","complete":True,"counts":counts(2,0)},{"shard":"two","complete":True,"counts":counts(0,1)}],"aggregate_totals":counts(3,0),"nonoverlap_attested":True},"aggregate_reconciled",False),
"test-shard-collision":({"shards":[{"id":"one","complete":True,"outcomes":[{"test":P,"outcome":"passed"}]},{"id":"two","complete":True,"outcomes":[{"test":P,"outcome":"failed"}]}],"identity_scope_comparable":True},"collisions_with_disagreeing_outcomes",1),
"coverage-shard-union":({"expected_shards":["one","two"],"receipts":RECEIPTS,"aggregate_units":{"measured":[P,"u2","u3"],"covered":["u2"]},"same_unit_identity_scope":True},"verified_scope_difference_counts",{"measured_missing_in_aggregate":0,"measured_extra_in_aggregate":0,"covered_missing_in_aggregate":1,"covered_extra_in_aggregate":0}),
"coverage-shard-contribution":({"expected_shards":["one","two"],"receipts":RECEIPTS,"same_unit_identity_scope":True},"shards_with_uniquely_covered_units",2),
"runner-exit-contract":({"runner_exit_code":0,"test_outcomes":counts(1,1),"report_complete":True,"zero_exit_requires_no_adverse":True},"zero_exit_policy_conflict",True),
"selected-execution-accounting":({"selected_tests":[P,"test2"],"test_outcomes":[{"test":P,"outcome":"passed"}],"complete_execution_receipt":True},"selected_without_outcome",1),
"shard-intervals":({"intervals":[{"shard":"a","start_ms":0,"end_ms":10},{"shard":"b","start_ms":5,"end_ms":20}],"same_clock":True,"complete":True},"observed_simultaneously_active_ms",5),
"fixture-cleanup":({"events":[{"resource":P,"event":"acquire"},{"resource":"b","event":"acquire"},{"resource":"b","event":"release"}],"complete":True},"resources_without_observed_release",1),
"fixture-scope":({"fixture_policy":[{"fixture":P,"scope":"test"}],"fixture_uses":[{"fixture":P,"instance":"a","test":"t1","suite":"s1","session":"s"},{"fixture":P,"instance":"a","test":"t2","suite":"s1","session":"s"}],"complete":True},"instances_reused_across_declared_scope",1),
"setup-teardown-outcomes":({"phase_receipts":[{"test":P,"phase":"setup","outcome":"passed"},{"test":P,"phase":"body","outcome":"passed"},{"test":P,"phase":"teardown","outcome":"error"}],"required_phases":["setup","body","teardown"]},"passed_body_with_adverse_teardown",1),
}
def payload(w,v):return {"schema":"coverwhy-test-ops-input-v1","workflow":w,**v}
class OrchestrationTests(unittest.TestCase):
 def test_every_cli(self):
  for w,(data,key,want) in CASES.items():
   with self.subTest(w=w),tempfile.TemporaryDirectory() as tmp:
    p=Path(tmp)/"input.json";p.write_text(json.dumps(payload(w,data)),encoding="utf-8");before=p.read_bytes()
    for flag in ("--json",None):
     args=[sys.executable,"-B","-m","coverwhy_test_ops",w,str(p)]+([flag] if flag else [])
     r=subprocess.run(args,cwd=ROOT,capture_output=True,timeout=15);self.assertEqual(r.returncode,0,r.stderr)
     self.assertNotIn(P.encode(),r.stdout+r.stderr);self.assertEqual(before,p.read_bytes())
     if flag:self.assertEqual(json.loads(r.stdout)["facts"][key],want)
     else:self.assertIn(b"advisory only",r.stdout)
 def test_negative_each(self):
  for w,(data,*_) in CASES.items():
   with self.subTest(w=w):
    with self.assertRaises(InputError):orchestration.WORKFLOWS[w]({"schema":"wrong","workflow":w,**data})
 def test_incomplete_multi_shard_union_and_coverage_contribution(self):
  for w,key in (("coverage-shard-union","verified_scope_difference_counts"),("coverage-shard-contribution","shards_with_uniquely_covered_units")):
   data=copy.deepcopy(CASES[w][0]);data["receipts"].pop()
   r=orchestration.WORKFLOWS[w](payload(w,data));self.assertIsNone(r["facts"][key]);self.assertTrue(r["uncertainty_reasons"])
  data=copy.deepcopy(CASES["junit-shard-rollup"][0]);data["nonoverlap_attested"]=False
  self.assertIsNone(orchestration.junit_shard_rollup(payload("junit-shard-rollup",data))["facts"]["aggregate_reconciled"])
 def test_unverified_unit_identity_withholds_union(self):
  data={"expected_shards":["one","two"],"receipts":[cov("one",[P],[P]),cov("two",[P],[P])],
        "aggregate_units":{"measured":[P],"covered":[P]},"same_unit_identity_scope":False}
  r=orchestration.coverage_shard_union(payload("coverage-shard-union",data))
  self.assertIsNone(r["facts"]["observed_union_measured"])
  self.assertIsNone(r["facts"]["observed_union_covered"])
  self.assertTrue(r["uncertainty_reasons"])
 def test_large_interval_sum_exact_json_bound(self):
  # 9,007 * 10^12 is safe; one more interval exceeds the exact JSON
  # integer range of common interoperating JS consumers.
  intervals=[{"shard":str(i),"start_ms":0,"end_ms":10**12} for i in range(9007)]
  data={"intervals":intervals,"same_clock":True,"complete":True}
  self.assertEqual(orchestration.shard_intervals(payload("shard-intervals",data))["facts"]["summed_shard_elapsed_ms"],9007*10**12)
  intervals.append({"shard":"overflow","start_ms":0,"end_ms":10**12})
  with self.assertRaises(InputError):orchestration.shard_intervals(payload("shard-intervals",data))
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp)/"overflow.json";p.write_text(json.dumps(payload("shard-intervals",data)),encoding="utf-8")
   proc=subprocess.run([sys.executable,"-B","-m","coverwhy_test_ops","shard-intervals",str(p),"--json"],cwd=ROOT,capture_output=True,timeout=15)
   self.assertEqual(proc.returncode,2);self.assertEqual(proc.stdout,b"")
 def test_collision_with_unknown_outcome_is_not_disagreement(self):
  d=copy.deepcopy(CASES["test-shard-collision"][0]);d["shards"][1]["outcomes"][0]["outcome"]="unknown"
  r=orchestration.test_shard_collision(payload("test-shard-collision",d))
  self.assertEqual(r["facts"]["cross_shard_collisions"],1)
  self.assertEqual(r["facts"]["collisions_with_disagreeing_outcomes"],0)
  self.assertEqual(r["facts"]["collisions_with_unverified_outcomes"],1)
  self.assertTrue(r["uncertainty_reasons"])
 def test_fixture_instance_context_includes_enclosing_session_and_suite(self):
  d={"fixture_policy":[{"fixture":P,"scope":"test"}],
     "fixture_uses":[{"fixture":P,"instance":"same","test":"t","suite":"s","session":"session1"},
                     {"fixture":P,"instance":"same","test":"t","suite":"s","session":"session2"}],"complete":True}
  r=orchestration.fixture_scope(payload("fixture-scope",d))
  self.assertEqual(r["facts"]["instances_reused_across_declared_scope"],1)
  d["fixture_uses"][1]["session"]="session1"
  self.assertEqual(orchestration.fixture_scope(payload("fixture-scope",d))["facts"]["instances_reused_across_declared_scope"],0)
  d["fixture_uses"][1]["suite"]="other"
  self.assertEqual(orchestration.fixture_scope(payload("fixture-scope",d))["facts"]["instances_reused_across_declared_scope"],1)
  d["fixture_policy"][0]["scope"]="suite"
  self.assertEqual(orchestration.fixture_scope(payload("fixture-scope",d))["facts"]["instances_reused_across_declared_scope"],1)
 def test_untrusted_bounds(self):
  data=copy.deepcopy(CASES["coverage-shard-union"][0]);data["receipts"][0]["units"]["covered"].append("illegal")
  with self.assertRaises(InputError):orchestration.coverage_shard_union(payload("coverage-shard-union",data))
  data=copy.deepcopy(CASES["shard-intervals"][0]);data["intervals"][0]["end_ms"]=-1
  with self.assertRaises(InputError):orchestration.shard_intervals(payload("shard-intervals",data))
if __name__=="__main__":unittest.main()
