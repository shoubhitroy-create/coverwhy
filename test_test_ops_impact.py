from __future__ import annotations
import copy,json,subprocess,sys,tempfile,unittest
from pathlib import Path
from coverwhy_test_ops import impact
from coverwhy_test_ops.common import InputError
ROOT=Path(__file__).resolve().parent;P="PRIVATE_IMPACT"
LINKS=[{"symbol":P,"test":"t1"},{"symbol":P,"test":"t2"},{"symbol":"s2","test":"t2"}]
CASES={
"changed-symbol-impact":({"changed_symbols":[P],"test_bindings":LINKS,"same_mapping_revision":True},"possibly_impacted_distinct_test_ids",2),
"changed-symbol-selection-gaps":({"changed_symbols":[P,"s2"],"test_bindings":LINKS,"selected_tests":["t1"],"same_mapping_revision":True,"selection_complete":True},"omitted_linked_test_ids",1),
"unmapped-changed-symbols":({"changed_symbols":[P,"s3","s4"],"mapping_scope_symbols":[P,"s2","s3"],"test_bindings":LINKS,"mapping_complete":True},"in_scope_changed_symbols_without_declared_tests",1),
"mapping-revision":({"required_source_revision":"s2","required_test_revision":"t2","mapping_receipts":[{"mapping":P,"source_revision":"s1","test_revision":"t2"}]},"different_recorded_revision",1),
"impact-witness-plan":({"changed_symbols":[P,"s2"],"test_inventory":["t1","t2"],"test_bindings":LINKS,"maximum_tests":1,"same_mapping_revision":True},"symbols_with_proposed_witness",2),
"test-order-contract":({"precedence":[{"before":P,"after":"t2"}],"observed_order":["t2",P],"complete":True},"observed_order_violations",1),
"order-permutation-outcomes":({"baseline":[{"test":P,"outcome":"passed"},{"test":"t2","outcome":"passed"}],"candidate":[{"test":"t2","outcome":"passed"},{"test":P,"outcome":"failed"}],"same_execution_context":True},"outcomes_changed_under_recorded_permutation",1),
"prerequisite-readiness":({"requirements":[{"test":P,"prerequisite":"db_ready"}],"prerequisite_receipts":[{"id":"db_ready","state":"success","completed_ms":10}],"test_launches":[{"test":P,"started_ms":5}],"same_clock":True},"prerequisite_completed_after_launch",1),
"exclusive-resource-overlap":({"exclusive_resources":[P],"interval_receipts":[{"resource":P,"test":"a","start_ms":0,"end_ms":10},{"resource":P,"test":"b","start_ms":5,"end_ms":15}],"same_clock":True},"overlapping_receipts",1),
"test-isolation-partition":({"concurrent_batches":[[P,"t2"]],"incompatible_test_pairs":[[P,"t2"]]},"pairs_assigned_concurrently",1),
}
def payload(w,d):return {"schema":"coverwhy-test-ops-input-v1","workflow":w,**d}
class ImpactTests(unittest.TestCase):
 def test_all_cli(self):
  for w,(d,k,v) in CASES.items():
   with self.subTest(w=w),tempfile.TemporaryDirectory() as tmp:
    p=Path(tmp)/"input.json";p.write_text(json.dumps(payload(w,d)),encoding="utf-8");before=p.read_bytes()
    for flag in ("--json",None):
     args=[sys.executable,"-B","-m","coverwhy_test_ops",w,str(p)]+([flag] if flag else [])
     r=subprocess.run(args,cwd=ROOT,capture_output=True,timeout=15);self.assertEqual(r.returncode,0,r.stderr)
     self.assertNotIn(P.encode(),r.stdout+r.stderr);self.assertEqual(p.read_bytes(),before)
     if flag:self.assertEqual(json.loads(r.stdout)["facts"][k],v)
     else:self.assertIn(b"advisory only",r.stdout)
 def test_bad_schema_each(self):
  for w,(d,*_) in CASES.items():
   with self.subTest(w=w),self.assertRaises(InputError):impact.WORKFLOWS[w]({"schema":"bad","workflow":w,**d})
 def test_unverified_context_and_nonoverlap(self):
  d=copy.deepcopy(CASES["changed-symbol-selection-gaps"][0]);d["same_mapping_revision"]=False
  self.assertIsNone(impact.changed_symbol_selection_gaps(payload("changed-symbol-selection-gaps",d))["facts"]["omitted_linked_test_ids"])
  d=copy.deepcopy(CASES["exclusive-resource-overlap"][0]);d["interval_receipts"][1]["start_ms"]=10
  self.assertEqual(impact.exclusive_resource_overlap(payload("exclusive-resource-overlap",d))["facts"]["overlapping_receipts"],0)
  d["same_clock"]=False
  self.assertIsNone(impact.exclusive_resource_overlap(payload("exclusive-resource-overlap",d))["facts"]["overlapping_receipts"])
 def test_greedy_witness_and_duplicate_binding(self):
  d=copy.deepcopy(CASES["impact-witness-plan"][0]);r=impact.impact_witness_plan(payload("impact-witness-plan",d))
  self.assertEqual(r["detail_slots"]["proposed_test_inventory_slots"],[2])
  d["test_bindings"].append(d["test_bindings"][0])
  with self.assertRaises(InputError):impact.impact_witness_plan(payload("impact-witness-plan",d))
if __name__=="__main__":unittest.main()
