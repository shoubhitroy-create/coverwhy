from __future__ import annotations
import copy,json,subprocess,sys,tempfile,unittest
from pathlib import Path
from coverwhy_test_ops import retries
from coverwhy_test_ops.common import InputError
ROOT=Path(__file__).resolve().parent
P="PRIVATE_RETRY_TEST"
def attempt(i,s,ms=10):return {"test":P,"attempt":i,"outcome":s,"elapsed_ms":ms}
Q=[{"test":P,"active":True,"expires":"2026-01-01"}]
CASES={
"retry-recovered":({"attempts":[attempt(1,"failed"),attempt(2,"passed")],"complete_invocation":True,"same_test_scope":True},"first_failure_then_terminal_pass",1),
"retry-limit":({"attempts":[attempt(1,"failed"),attempt(2,"failed"),attempt(3,"passed")],"maximum_attempts":2},"tests_exceeding_attempt_limit",1),
"retry-trigger":({"attempts":[attempt(1,"passed"),attempt(2,"passed")],"retryable_outcomes":["failed","error"]},"retry_trigger_violations",1),
"retry-receipt-integrity":({"declared_attempt_counts":[{"test":P,"count":3}],"attempts":[attempt(1,"failed"),attempt(1,"failed"),attempt(3,"passed")]},"missing_declared_attempts",1),
"retry-overhead":({"attempts":[attempt(1,"failed",20),attempt(2,"passed",15)],"complete_invocation":True,"same_duration_context":True},"recorded_retry_duration_sum_ms",15),
"quarantine-observations":({"quarantine":Q,"observations":[{"test":P,"outcome":"failed"}],"complete":True},"adverse_quarantine_observations",1),
"quarantine-expiry":({"quarantine":Q,"as_of":"2026-01-02"},"active_expired_quarantines",1),
"quarantine-exit":({"quarantine":Q,"latest_runs":[{"complete":True,"outcomes":[{"test":P,"outcome":"passed"}]},{"complete":True,"outcomes":[{"test":P,"outcome":"passed"}]}],"required_consecutive_passes":2,"same_execution_scope":True},"reported_consecutive_pass_condition_met",1),
"quarantine-lane-overlap":({"quarantine":Q,"required_normal_lane":[P],"diagnostic_lane":[]},"active_quarantine_in_required_normal_lane",1),
"expected-failure-contract":({"expected_failures":[P],"outcomes":[{"test":P,"outcome":"xpass"}],"complete":True},"declared_expected_failure_reported_pass",1),
}
def payload(w,data):return {"schema":"coverwhy-test-ops-input-v1","workflow":w,**data}
class RetryTests(unittest.TestCase):
 def test_cli_all(self):
  for w,(data,key,want) in CASES.items():
   with self.subTest(w=w),tempfile.TemporaryDirectory() as tmp:
    p=Path(tmp)/"input.json";p.write_text(json.dumps(payload(w,data)),encoding="utf-8");before=p.read_bytes()
    for flag in ("--json",None):
     args=[sys.executable,"-B","-m","coverwhy_test_ops",w,str(p)]+([flag] if flag else [])
     r=subprocess.run(args,cwd=ROOT,capture_output=True,timeout=15)
     self.assertEqual(r.returncode,0,r.stderr);self.assertNotIn(P.encode(),r.stdout+r.stderr)
     if flag:self.assertEqual(json.loads(r.stdout)["facts"][key],want)
     else:self.assertIn(b"advisory only",r.stdout)
     self.assertEqual(p.read_bytes(),before)
 def test_negative_each(self):
  for w,(data,*_) in CASES.items():
   with self.subTest(w=w):
    bad=payload(w,data);bad["unexpected"]=1
    with self.assertRaises(InputError):retries.WORKFLOWS[w](bad)
 def test_partial_sequence_and_missing_duration(self):
  data=copy.deepcopy(CASES["retry-recovered"][0]);data["complete_invocation"]=False
  r=retries.retry_recovered(payload("retry-recovered",data))
  self.assertEqual(r["facts"]["first_failure_then_terminal_pass"],0);self.assertTrue(r["uncertainty_reasons"])
  data=copy.deepcopy(CASES["retry-overhead"][0]);data["attempts"][1]["elapsed_ms"]=None
  self.assertIsNone(retries.retry_overhead(payload("retry-overhead",data))["facts"]["recorded_retry_duration_sum_ms"])
  data=copy.deepcopy(CASES["quarantine-exit"][0]);data["latest_runs"][1]["complete"]=False
  self.assertEqual(retries.quarantine_exit(payload("quarantine-exit",data))["facts"]["reported_consecutive_pass_condition_met"],0)
 def test_duplicate_attempt_rejects_non_integrity_mode(self):
  data=copy.deepcopy(CASES["retry-recovered"][0]);data["attempts"].append(attempt(1,"passed"))
  with self.assertRaises(InputError):retries.retry_recovered(payload("retry-recovered",data))
if __name__=="__main__":unittest.main()
