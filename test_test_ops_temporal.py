from __future__ import annotations
import copy,json,subprocess,sys,tempfile,unittest
from pathlib import Path
from coverwhy_test_ops import temporal,testdata
from coverwhy_test_ops.common import InputError
ROOT=Path(__file__).resolve().parent;P="PRIVATE_TEMPORAL"
CASES={
"synchronization-barrier":({"expected_participants":[P,"worker2"],"arrival_receipts":[{"participant":P,"arrived_ms":1},{"participant":"worker2","arrived_ms":10}],"release_ms":5,"same_clock":True,"complete":True},"required_arrivals_after_release",1),
"virtual-timer-schedule":({"scheduled_timers":[{"timer":P,"due_tick":10}],"timer_receipts":[{"timer":P,"fired_tick":4,"cancelled_tick":2}],"final_virtual_tick":20,"same_virtual_clock":True,"drain_due_attested":True,"complete":True},"recorded_early_fires",1),
"cancellation-effects":({"cancel_receipts":[{"operation":P,"cancelled_ms":5}],"effect_receipts":[{"operation":P,"effect":"callback","observed_ms":6,"cleanup":False},{"operation":P,"effect":"cleanup","observed_ms":7,"cleanup":True}],"permitted_cleanup_kinds":["cleanup"],"same_clock":True,"complete":True},"prohibited_effects_observed_after_cancellation",1),
"teardown-finalization-order":({"registration_order":[P,"second","third"],"finalization_receipts":[{"resource":P,"outcome":"completed"},{"resource":"third","outcome":"completed"},{"resource":"second","outcome":"completed"}],"complete":True},"recorded_finalization_order_violations",2),
"polling-stability":({"poll_receipts":[{"observed_ms":1,"state":"satisfied"},{"observed_ms":2,"state":"unsatisfied"},{"observed_ms":3,"state":"satisfied"}],"deadline_ms":10,"required_consecutive_satisfied":2,"declared_completion":{"state":"success","completed_ms":3},"same_clock":True,"complete":True},"declared_success_before_stability",True),
}
def payload(w,d):return {"schema":"coverwhy-test-ops-input-v1","workflow":w,**d}
class TemporalTests(unittest.TestCase):
 def test_cli_all(self):
  for w,(d,k,v) in CASES.items():
   with self.subTest(w=w),tempfile.TemporaryDirectory() as tmp:
    p=Path(tmp)/"input.json";p.write_text(json.dumps(payload(w,d)),encoding="utf-8");before=p.read_bytes()
    for flag in ("--json",None):
     args=[sys.executable,"-B","-m","coverwhy_test_ops",w,str(p)]+([flag] if flag else [])
     r=subprocess.run(args,cwd=ROOT,capture_output=True,timeout=15);self.assertEqual(r.returncode,0,r.stderr)
     self.assertNotIn(P.encode(),r.stdout+r.stderr);self.assertEqual(p.read_bytes(),before)
     if flag:self.assertEqual(json.loads(r.stdout)["facts"][k],v)
     else:self.assertIn(b"advisory only",r.stdout)
 def test_invalid_each(self):
  for w,(d,*_) in CASES.items():
   with self.subTest(w=w),self.assertRaises(InputError):temporal.WORKFLOWS[w]({"schema":"wrong","workflow":w,**d})
 def test_unknown_incomplete_controls(self):
  d=copy.deepcopy(CASES["synchronization-barrier"][0]);d["arrival_receipts"].pop();d["complete"]=False
  self.assertFalse(temporal.synchronization_barrier(payload("synchronization-barrier",d))["facts"]["recorded_release_before_required_arrivals"])
  d=copy.deepcopy(CASES["virtual-timer-schedule"][0]);d["same_virtual_clock"]=False
  self.assertIsNone(temporal.virtual_timer_schedule(payload("virtual-timer-schedule",d))["facts"]["recorded_early_fires"])
  d=copy.deepcopy(CASES["cancellation-effects"][0]);d["same_clock"]=False
  self.assertIsNone(temporal.cancellation_effects(payload("cancellation-effects",d))["facts"]["prohibited_effects_observed_after_cancellation"])
  d=copy.deepcopy(CASES["polling-stability"][0]);d["poll_receipts"][0]["state"]="unknown"
  self.assertIsNone(temporal.polling_stability(payload("polling-stability",d))["facts"]["declared_success_before_stability"])
 def test_quarantined_routes_not_registered(self):
  from coverwhy_test_ops.__main__ import WORKFLOWS
  self.assertEqual(len(WORKFLOWS),100)
  self.assertFalse(testdata.QUARANTINED & WORKFLOWS.keys())
  for w in testdata.QUARANTINED:
   p=subprocess.run([sys.executable,"-B","-m","coverwhy_test_ops",w,"not_used.json"],cwd=ROOT,capture_output=True)
   self.assertEqual(p.returncode,2)
if __name__=="__main__":unittest.main()
