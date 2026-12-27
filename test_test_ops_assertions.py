from __future__ import annotations
import copy,json,subprocess,sys,tempfile,unittest
from pathlib import Path
from coverwhy_test_ops import assertions
from coverwhy_test_ops.common import InputError
ROOT=Path(__file__).resolve().parent;P="PRIVATE_ASSERTION";A="a"*64;B="b"*64
CASES={
"assertion-plan":({"expected_assertions":[{"test":P,"assertion":"a"},{"test":P,"assertion":"b"}],"assertion_receipts":[{"test":P,"assertion":"a"}],"complete":True},"unobserved_expected_assertions",1),
"assertion-outcome-conflict":({"test_results":[{"test":P,"outcome":"passed"}],"assertion_results":[{"test":P,"assertion":"a","outcome":"failed"}],"failure_must_fail_test":True},"passing_tests_with_failed_assertion_policy_conflict",1),
"expected-exception":({"expectations":[{"case":P,"exception_type":"ValueError"}],"receipts":[{"case":P,"state":"thrown","exception_type":"RuntimeError"}]},"wrong_recorded_exception_type",1),
"mock-call-counts":({"expected_calls":[{"operation":P,"minimum":1,"maximum":1}],"observed_calls":[P,P],"complete":True},"operations_above_maximum",1),
"mock-call-sequence":({"required_order":[P,"commit"],"observed_order":["commit",P],"complete":True},"required_order_observed",False),
"stub-use":({"declared_stubs":[P],"response_receipts":[{"stub":P,"source":"fallback"}],"complete":True},"fallback_response_receipts",1),
"real-dependency-calls":({"isolated_tests":[P],"allowed_real_dependencies":[],"call_receipts":[{"test":P,"dependency":"service","kind":"real"}],"complete":True},"unexpected_real_dependency_calls",1),
"side-effect-policy":({"allowed_effects":[{"test":P,"kind":"filesystem_write","target":"tmp"}],"recorded_effects":[{"test":P,"kind":"database_write","target":"db"}],"complete":True},"recorded_unallowed_effects",1),
"fixture-immutability":({"declared_immutable_fixtures":[P],"digest_receipts":[{"fixture":P,"before_sha256":A,"after_sha256":B}],"same_fixture_scope":True},"recorded_digest_changes",1),
"snapshot-approval-receipts":({"updated_snapshots":[{"snapshot":P,"old_sha256":A,"new_sha256":B}],"review_receipts":[{"snapshot":P,"reviewed_sha256":A,"decision":"recorded_accepted"}]},"review_receipt_for_different_digest",1),
}
def payload(w,d):return {"schema":"coverwhy-test-ops-input-v1","workflow":w,**d}
class AssertionTests(unittest.TestCase):
 def test_cli_all(self):
  for w,(d,k,v) in CASES.items():
   with self.subTest(w=w),tempfile.TemporaryDirectory() as tmp:
    p=Path(tmp)/"input.json";p.write_text(json.dumps(payload(w,d)),encoding="utf-8");before=p.read_bytes()
    for flag in ("--json",None):
     a=[sys.executable,"-B","-m","coverwhy_test_ops",w,str(p)]+([flag] if flag else [])
     r=subprocess.run(a,cwd=ROOT,capture_output=True,timeout=15);self.assertEqual(r.returncode,0,r.stderr)
     self.assertNotIn(P.encode(),r.stdout+r.stderr);self.assertEqual(p.read_bytes(),before)
     if flag:self.assertEqual(json.loads(r.stdout)["facts"][k],v)
     else:self.assertIn(b"advisory only",r.stdout)
 def test_bad_schema_all(self):
  for w,(d,*_) in CASES.items():
   with self.subTest(w=w),self.assertRaises(InputError):assertions.WORKFLOWS[w]({"schema":"unknown","workflow":w,**d})
 def test_unknown_and_invalid_evidence(self):
  d=copy.deepcopy(CASES["mock-call-counts"][0]);d["complete"]=False;d["observed_calls"]=[]
  self.assertIsNone(assertions.mock_call_counts(payload("mock-call-counts",d))["facts"]["operations_below_minimum"])
  d=copy.deepcopy(CASES["fixture-immutability"][0]);d["same_fixture_scope"]=False
  self.assertIsNone(assertions.fixture_immutability(payload("fixture-immutability",d))["facts"]["recorded_digest_changes"])
  d=copy.deepcopy(CASES["expected-exception"][0]);d["receipts"][0]["exception_type"]=None
  with self.assertRaises(InputError):assertions.expected_exception(payload("expected-exception",d))
 def test_sequence_not_call_count(self):
  d={"required_order":["a","b"],"observed_order":["a","noise","b"],"complete":True}
  self.assertTrue(assertions.mock_call_sequence(payload("mock-call-sequence",d))["facts"]["required_order_observed"])
if __name__=="__main__":unittest.main()
