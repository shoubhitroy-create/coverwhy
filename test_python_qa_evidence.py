"""Native CPython importtime and actual normalized warning receipt CLI evidence."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import warnings

ROOT=Path(__file__).resolve().parent
EX=ROOT/"examples/python-qa-evidence"
HEADER=b"import time: self [us] | cumulative | imported package\n"


def invoke(*args: str):
    return subprocess.run([sys.executable,"-B","-m","coverwhy_python_qa_evidence",*args],cwd=ROOT,text=True,capture_output=True,timeout=30)


def receipt(name:str):
    return json.loads((EX/name).read_text())


class PythonQuality(unittest.TestCase):
    def run_pair(self,name:str,first:bytes,second:bytes|None,*args:str,rc:int=0):
        with tempfile.TemporaryDirectory() as d:
            a=Path(d)/"private-qa-first.txt";a.write_bytes(first)
            b=Path(d)/"private-qa-second.txt"
            if second is not None:b.write_bytes(second)
            q=invoke(name,str(a),*([str(b)] if second is not None else []),*args,"--json")
            self.assertEqual(q.returncode,rc,q.stderr)
            self.assertNotIn("private-qa-",q.stdout+q.stderr)
            self.assertNotIn("Traceback",q.stderr)
            return json.loads(q.stdout) if rc==0 else None

    def test_native_import_pair_and_privacy(self):
        a=(EX/"import-before-native.txt").read_bytes();b=(EX/"import-after-native.txt").read_bytes()
        args=("--complete-single-threaded-capture","--same-scope")
        o=self.run_pair("import-startup-cost-evidence",a,b,*args);m=o["metrics"]
        self.assertTrue(m["paired_tree_paths_comparable"])
        self.assertGreater(m["matched_unique_tree_path_records"],0)
        self.assertGreater(m["tree_paths_only_in_second"],0)
        self.assertGreater(m["before_or_single"]["listed_top_level_cumulative_sum_us"],0)
        self.assertNotIn("fractions",json.dumps(o))
        o=self.run_pair("import-startup-cost-evidence",a,b,*args,"--show-module-names")
        self.assertIn("fractions",json.dumps(o))
        o=self.run_pair("import-startup-cost-evidence",a,b,"--complete-single-threaded-capture")
        self.assertIsNone(o["metrics"]["matched_unique_tree_path_records"]);self.assertEqual(o["status"],"needs_evidence")
        q=invoke("import-startup-cost-evidence",str(EX/"import-before-native.txt"),"--complete-single-threaded-capture");self.assertEqual(q.returncode,0);self.assertIn("listed self time",q.stdout)

    def test_actual_native_importtime_on_this_python_version(self):
        # Producer executes only a trusted standard-library import in a
        # disposable isolated interpreter, never a source path from evidence.
        p=subprocess.run([sys.executable,"-I","-S","-X","importtime","-c","import fractions"],capture_output=True,timeout=20)
        self.assertEqual(p.returncode,0)
        o=self.run_pair("import-startup-cost-evidence",p.stderr,None,"--complete-single-threaded-capture")
        self.assertTrue(o["metrics"]["before_or_single"]["supported_complete_tree"])
        self.assertEqual(o["status"],"observations_only")

    def test_explicit_postorder_parent_and_incomplete_tree(self):
        raw=HEADER+b"import time: 2 | 2 |     private_leaf\nimport time: 3 | 5 |   private_child\nimport time: 1 | 6 | private_root\n"
        o=self.run_pair("import-startup-cost-evidence",raw,None,"--complete-single-threaded-capture")
        by_slot={x["record_slot"]:x for x in o["metrics"]["before_or_single"]["largest_self_time_rows"]}
        self.assertEqual((by_slot[1]["linked_parent_slot"],by_slot[2]["linked_parent_slot"],by_slot[3]["linked_parent_slot"]),(2,3,None))
        self.assertNotIn("private_leaf",json.dumps(o))
        for modified in (raw.replace(b"3 | 5 |   private_child",b"3 | 5 |       private_child"),
                         raw.replace(b"1 | 6 | private_root",b"1 | 1 | private_root"),
                         raw[:-len(b"import time: 1 | 6 | private_root\n")],raw+HEADER,
                         raw+b"import time: cached | cached | private_other\n",raw+b"unsupported untrusted private_line\n"):
            o=self.run_pair("import-startup-cost-evidence",modified,None,"--complete-single-threaded-capture")
            self.assertEqual(o["status"],"needs_evidence");self.assertFalse(o["metrics"]["before_or_single"]["supported_complete_tree"])
        self.run_pair("import-startup-cost-evidence",HEADER+b"import time: 6 | 5 | private_wrong\n",None,"--complete-single-threaded-capture",rc=2)

    def test_impossible_combined_child_inclusive_accounting_withholds_tree(self):
        # Two children each fit individually, but both inclusive intervals
        # plus the parent's own time cannot fit the enclosing parent.
        bad=HEADER+b"import time: 100 | 100 |   PRIVATE_A\nimport time: 100 | 100 |   PRIVATE_B\nimport time: 100 | 100 | PRIVATE_PARENT\n"
        o=self.run_pair("import-startup-cost-evidence",bad,None,"--complete-single-threaded-capture")
        snap=o["metrics"]["before_or_single"]
        self.assertEqual(o["status"],"needs_evidence")
        self.assertFalse(snap["supported_complete_tree"])
        self.assertEqual(snap["excessive_parent_inclusive_accounting_rows"],1)
        self.assertIsNone(snap["listed_top_level_cumulative_sum_us"])
        self.assertTrue(all(r["linked_parent_slot"] is None for r in snap["largest_self_time_rows"]))
        o=self.run_pair("import-startup-cost-evidence",bad,bad,"--complete-single-threaded-capture","--same-scope")
        self.assertFalse(o["metrics"]["paired_tree_paths_comparable"])
        self.assertIsNone(o["metrics"]["matched_unique_tree_path_records"])
        # Native displayed per-row microseconds round independently: allow a
        # small residual rather than require exact child/parent equality.
        rounded=HEADER+b"import time: 2 | 2 |   child_a\nimport time: 2 | 2 |   child_b\nimport time: 1 | 4 | parent\n"
        o=self.run_pair("import-startup-cost-evidence",rounded,None,"--complete-single-threaded-capture")
        self.assertTrue(o["metrics"]["before_or_single"]["supported_complete_tree"])

    def test_repeated_paths_and_lossless_sum(self):
        a=HEADER+b"import time: 1 | 1 | private_root\n"*2
        o=self.run_pair("import-startup-cost-evidence",a,a,"--complete-single-threaded-capture","--same-scope")
        self.assertEqual(o["metrics"]["matched_unique_tree_path_records"],0);self.assertEqual(o["metrics"]["ambiguous_repeated_tree_paths"],1);self.assertEqual(o["status"],"needs_evidence")
        raw=HEADER+b"import time: 999999999999 | 999999999999 | root\n"*10001
        o=self.run_pair("import-startup-cost-evidence",raw,None,"--complete-single-threaded-capture")
        self.assertEqual(o["metrics"]["before_or_single"]["listed_self_time_sum_us"],str(999999999999*10001))
        self.assertEqual(len(o["metrics"]["before_or_single"]["largest_self_time_rows"]),100)

    def test_actual_warning_receipt_drift_and_privacy(self):
        a=(EX/"warnings-before-native-receipts.json").read_bytes();b=(EX/"warnings-after-native-receipts.json").read_bytes()
        o=self.run_pair("emitted-warning-drift",a,b,"--same-scope");m=o["metrics"]
        self.assertEqual(o["status"],"review_observations")
        self.assertEqual((m["warning_families_first_observed_in_second"],m["warning_families_only_in_first"],m["common_families_with_different_literal_line_sets"],m["matched_literal_line_keys_with_recorded_count_changes"]),(1,1,1,1))
        self.assertEqual(m["after"]["counts_by_fixed_warning_category"]["DeprecationWarning"],2)
        self.assertNotIn("synthetic private",json.dumps(o));self.assertNotIn("synthetic-private",json.dumps(o));self.assertNotIn("always-single",json.dumps(o))
        q=invoke("emitted-warning-drift",str(EX/"warnings-before-native-receipts.json"),str(EX/"warnings-after-native-receipts.json"),"--same-scope")
        self.assertIn("Line sets changed (identity unverified): 1",q.stdout)

    def test_warning_scope_filter_and_custom_category_actual(self):
        a=receipt("warnings-before-native-receipts.json");b=receipt("warnings-after-native-receipts.json")
        for attr,value in (("capture_policy_alias","different-filter-policy"),("complete",False)):
            changed=dict(b,**{attr:value});o=self.run_pair("emitted-warning-drift",json.dumps(a).encode(),json.dumps(changed).encode(),"--same-scope")
            self.assertEqual(o["status"],"needs_evidence");self.assertIsNone(o["metrics"]["warning_families_first_observed_in_second"])
        o=self.run_pair("emitted-warning-drift",json.dumps(a).encode(),json.dumps(b).encode());self.assertIsNone(o["metrics"]["warning_families_first_observed_in_second"])
        class PrivateCustomWarning(UserWarning):pass
        with warnings.catch_warnings(record=True) as records:
            warnings.simplefilter("always")
            warnings.warn_explicit("private warning payload",PrivateCustomWarning,"private-source",2)
        r=records[0];capture={"schema":"coverwhy-python-warning-capture-v1","capture_policy_alias":"private-policy","complete":True,
                               "records":[{"category":r.category.__module__+"."+r.category.__name__,"source_alias":r.filename,"line":r.lineno,"message":str(r.message)}]}
        o=self.run_pair("emitted-warning-drift",json.dumps(capture).encode(),None)
        self.assertEqual(o["metrics"]["before_or_single"]["counts_by_fixed_warning_category"],{"other_warning_category":1})
        self.assertNotIn("PrivateCustomWarning",json.dumps(o));self.assertNotIn("private warning payload",json.dumps(o))

    def test_warning_invalid_shape_and_input_boundary(self):
        a=receipt("warnings-before-native-receipts.json");a["records"][0]["line"]=0
        self.run_pair("emitted-warning-drift",json.dumps(a).encode(),None,rc=2)
        self.run_pair("emitted-warning-drift",b'{"schema":"one","schema":"two"}',None,rc=2)
        q=invoke("private-qa-command","private-qa-path");self.assertEqual(q.returncode,2);self.assertNotIn("private-qa-",q.stdout+q.stderr)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"source.txt";p.write_bytes(HEADER+b"import time: 1 | 1 | root\n");link=Path(d)/"linked.txt"
            try:link.symlink_to(p)
            except OSError:return
            self.assertEqual(invoke("import-startup-cost-evidence",str(link),"--json").returncode,2)

if __name__=="__main__":unittest.main()
