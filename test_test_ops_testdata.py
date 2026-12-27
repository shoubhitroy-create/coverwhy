from __future__ import annotations
import copy,json,subprocess,sys,tempfile,unittest
from pathlib import Path
from coverwhy_test_ops import testdata
from coverwhy_test_ops.common import InputError
ROOT=Path(__file__).resolve().parent;P="PRIVATE_TEST_DATA";A="a"*64;B="b"*64
CASES={
"dataset-split-leakage":({"partitions":[{"partition":P,"input_digests":[A,B]},{"partition":"holdout","input_digests":[A]}],"same_digest_definition":True},"input_digests_in_multiple_partitions",1),
"group-split-leakage":({"partition_records":[{"partition":"train","group":P},{"partition":"holdout","group":P}],"group_identity_scope_confirmed":True},"group_ids_crossing_partition_boundaries",1),
"temporal-split-leakage":({"boundary_date":"2026-01-01","records":[{"partition":"training","event_date":"2026-01-02"},{"partition":"held_out","event_date":"2025-12-30"}],"date_semantics_comparable":True},"training_on_or_after_holdout_boundary",1),
"oracle-label-conflict":({"labeled_inputs":[{"input_sha256":A,"expected_label":P},{"input_sha256":A,"expected_label":"different"}],"same_label_definition":True},"input_digests_with_contradictory_labels",1),
"fixture-references":({"parent_keys":[P],"child_references":[{"child":"c1","parent":P},{"child":"c2","parent":"missing"}],"parent_inventory_complete":True},"references_without_listed_parent",1),
"fixture-relationship-cardinality":({"parent_keys":[P],"child_references":[{"child":"c1","parent":P},{"child":"c2","parent":P}],"minimum_children":1,"maximum_children":1,"complete":True},"parents_above_maximum",1),
"fixture-reconciliation":({"group_totals":[{"group":P,"expected_minor_units":100}],"component_rows":[{"row":"r1","group":P,"minor_units":20},{"row":"r2","group":P,"minor_units":70}],"complete":True},"groups_with_reconciliation_difference",1),
"forbidden-fixture-fields":({"forbidden_fields":[P],"fixture_schema_inventory":[{"fixture":"f1","fields":[P,"allowed"]}],"complete":True},"schemas_with_forbidden_field_names",1),
"redaction-linkability":({"sensitive_value_digests":[A],"exported_value_digests":[A,B],"same_digest_definition":True},"shared_exact_digests",1),
"duplicate-test-templates":({"test_templates":[{"test":P,"template_sha256":A},{"test":"other","template_sha256":A}],"same_fingerprint_definition":True},"shared_exact_template_groups",1),
}
def payload(w,d):return {"schema":"coverwhy-test-ops-input-v1","workflow":w,**d}
class TestdataTests(unittest.TestCase):
 def test_all_cli(self):
  for w,(d,k,v) in CASES.items():
   if w in testdata.QUARANTINED:continue
   with self.subTest(w=w),tempfile.TemporaryDirectory() as tmp:
    p=Path(tmp)/"input.json";p.write_text(json.dumps(payload(w,d)),encoding="utf-8");before=p.read_bytes()
    for flag in ("--json",None):
     args=[sys.executable,"-B","-m","coverwhy_test_ops",w,str(p)]+([flag] if flag else [])
     r=subprocess.run(args,cwd=ROOT,capture_output=True,timeout=15);self.assertEqual(r.returncode,0,r.stderr)
     self.assertNotIn(P.encode(),r.stdout+r.stderr);self.assertNotIn(A.encode(),r.stdout+r.stderr);self.assertEqual(before,p.read_bytes())
     if flag:self.assertEqual(json.loads(r.stdout)["facts"][k],v)
     else:self.assertIn(b"advisory only",r.stdout)
 def test_invalid_each(self):
  for w,(d,*_) in CASES.items():
   with self.subTest(w=w),self.assertRaises(InputError):testdata.WORKFLOWS[w]({"schema":"wrong","workflow":w,**d})
 def test_unknown_does_not_establish_leakage_or_reconciliation(self):
  d=copy.deepcopy(CASES["dataset-split-leakage"][0]);d["same_digest_definition"]=False
  r=testdata.dataset_split_leakage(payload("dataset-split-leakage",d));self.assertIsNone(r["facts"]["input_digests_in_multiple_partitions"]);self.assertFalse(r["review_reasons"])
  d=copy.deepcopy(CASES["fixture-reconciliation"][0]);d["complete"]=False
  self.assertIsNone(testdata.fixture_reconciliation(payload("fixture-reconciliation",d))["facts"]["groups_with_reconciliation_difference"])
 def test_date_and_duplicate_checks(self):
  d=copy.deepcopy(CASES["temporal-split-leakage"][0]);d["boundary_date"]="20260101"
  with self.assertRaises(InputError):testdata.temporal_split_leakage(payload("temporal-split-leakage",d))
  d=copy.deepcopy(CASES["fixture-references"][0]);d["child_references"].append(d["child_references"][0])
  with self.assertRaises(InputError):testdata.fixture_references(payload("fixture-references",d))
if __name__=="__main__":unittest.main()
