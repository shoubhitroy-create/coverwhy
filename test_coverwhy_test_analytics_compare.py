"""Actual CLI controls for complete saved local test-analytics window exports."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from xml.etree import ElementTree as ET

import coverwhy_test_analytics as analytics
import coverwhy_test_analytics_compare as comparator

ROOT = Path(__file__).resolve().parent


class WindowComparisonTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cw-window-test-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.counter = 0

    def write(self, text, suffix=".json"):
        self.counter += 1
        target = self.root / f"evidence-{self.counter}{suffix}"
        target.write_text(text)
        return target

    def report(self, specs, package="", partial=False):
        root = ET.Element("testsuites", {"name": "controlled-project", "id": str(self.counter+1)})
        suite = ET.SubElement(root,"testsuite",{"name":"unit","package":package,"tests":str(len(specs)+int(partial))})
        for name, outcome, duration in specs:
            case = ET.SubElement(suite,"testcase",{"classname":"module","name":name,"time":str(duration)})
            if outcome == "retry":
                ET.SubElement(case,"flakyFailure")
            elif outcome in ("failure","error","skipped"):
                ET.SubElement(case,outcome)
            elif outcome == "unknown":
                case.set("status","unknown")
        return self.write(ET.tostring(root,encoding="unicode"),".xml")

    def window(self, reports, limit=100):
        return self.write(json.dumps(analytics.analyze(reports,same_scope=True,limit=limit),sort_keys=True))

    def repeated(self, specs, count=3, package=""):
        return [self.report(specs,package=package) for _ in range(count)]

    def cli(self, a, b, expected=0, limit=100, flags=True, trajectory=False):
        argv=[sys.executable,"-B","-m","coverwhy_test_analytics_compare","--json","--limit",str(limit)]
        if flags:
            argv.extend(["--same-scope","--disjoint-windows"])
        if trajectory:
            argv.append("--outcome-trajectory")
        p=subprocess.run([*argv,str(a),str(b)],check=False,cwd=ROOT,env={**os.environ,"PYTHONDONTWRITEBYTECODE":"1"},capture_output=True,text=True,timeout=15)
        self.assertEqual(p.returncode,expected,p.stdout+p.stderr)
        self.assertNotIn(str(self.root),p.stdout+p.stderr)
        if not flags:
            self.assertFalse(p.stdout)
            return None
        self.assertEqual(p.stderr,"")
        d=json.loads(p.stdout)
        self.assertEqual(d["schema"],comparator.TRAJECTORY_SCHEMA if trajectory else comparator.SCHEMA)
        self.assertTrue(d["advisory_only"])
        return d

    def test_separated_slower_faster_and_p95_matched_denominator(self):
        old=self.window([self.report([("slow","passed",i),("fast","passed",21-i),("gap","failure" if i==2 else "passed",1)]) for i in range(1,21)])
        new=self.window([self.report([("slow","passed",20+i),("fast","passed",f"0.{i:02d}"),("gap","passed",1)]) for i in range(1,21)])
        d=self.cli(old,new);s=d["summary"]
        self.assertEqual((s["exact_matched_identities"],s["matched_timing_eligible_denominator"],s["slower_candidates"],s["faster_candidates"],s["inconclusive_evidence_gap"]),(3,2,1,1,1))
        self.assertEqual(s["matched_known_outcome_observations"],{"baseline":{"adverse":1,"known":60},"candidate":{"adverse":0,"known":60}})
        rows={r["identity"]["name"]:r for r in d["matched_tests"]}
        self.assertEqual(rows["slow"]["timing"]["p50_delta_seconds"],"20")
        self.assertEqual(rows["slow"]["timing"]["p95_delta_seconds"],"20")
        self.assertIsNone(rows["gap"]["timing"]["p50_delta_seconds"])
        self.assertFalse(d["scope_and_window_order_verified"])
        self.assertFalse(d["independent_executions_verified"])

    def test_exact_cohorts_one_sided_names_and_unchanged_slot_order_independence(self):
        a=self.window(self.repeated([("a-old","passed",1),("z-common","passed",1)]))
        b=self.window(self.repeated([("z-common","passed",1),("zz-new","passed",2)]))
        d=self.cli(a,b);s=d["summary"]
        self.assertEqual(d["status"],"observed_comparison_with_exclusions")
        self.assertEqual((s["baseline_identities"],s["candidate_identities"],s["exact_matched_identities"],s["baseline_only_identities"],s["candidate_only_identities"]),(2,2,1,1,1))
        self.assertEqual(s["matched_timing_eligible_denominator"],1)
        common=d["matched_tests"][0]
        self.assertEqual(common["identity"]["name"],"z-common")
        self.assertNotEqual(common["baseline"]["identity_slot_in_input"],common["candidate"]["identity_slot_in_input"])
        self.assertEqual(common["timing"]["status"],"no_separated_shift")
        self.assertEqual({r["cohort"] for r in d["one_sided_tests"]},{"baseline_only","candidate_only"})
        limited=self.cli(a,b,limit=1)
        self.assertEqual(limited["summary"],s)
        self.assertEqual(limited["omitted_one_sided_rows"],1)

    def test_missing_identity_gap_excludes_only_affected_matched_test(self):
        a=self.window([self.report([("stable","passed",1),("gap","passed",1)]),self.report([("stable","passed",1)]),
                       self.report([("stable","passed",1),("gap","passed",1)])])
        b=self.window(self.repeated([("stable","passed",2),("gap","passed",3)]))
        d=self.cli(a,b);s=d["summary"]
        self.assertEqual((s["matched_timing_eligible_denominator"],s["slower_candidates"],s["inconclusive_evidence_gap"]),(1,1,1))
        r=next(r for r in d["matched_tests"] if r["identity"]["name"]=="gap")
        self.assertEqual(r["baseline"]["state_counts"]["missing"],1)
        self.assertIsNone(r["timing"]["p50_delta_seconds"])

    def test_retry_unknown_and_copied_reports_remain_exclusions_not_timing_samples(self):
        first=self.report([("stable","passed",1),("challenge","passed",1)])
        old=self.window([first,self.report([("stable","passed",1),("challenge","retry",1)]),first,
                         self.report([("stable","passed",1),("challenge","unknown",1)])])
        new=self.window(self.repeated([("stable","passed",2),("challenge","passed",3)]))
        d=self.cli(old,new);s=d["summary"]
        self.assertEqual(d["baseline"]["run_counts"]["duplicate"],1)
        self.assertEqual((s["matched_timing_eligible_denominator"],s["inconclusive_evidence_gap"]),(1,1))
        row=next(r for r in d["matched_tests"] if r["identity"]["name"]=="challenge")
        self.assertEqual(row["baseline"]["state_counts"]["retry"],1)
        self.assertEqual(row["baseline"]["state_counts"]["unknown"],1)
        self.assertEqual(row["baseline"]["known_pass_or_adverse_records"],1)
        self.assertEqual(row["timing"]["status"],"inconclusive_evidence_gap")

    def test_sparse_positive_samples_do_not_yield_regression_claim(self):
        a=self.window(self.repeated([("small","passed",1)],count=2))
        b=self.window(self.repeated([("small","passed",3)],count=2))
        d=self.cli(a,b,expected=2)
        self.assertEqual(d["status"],"timing_evidence_unavailable")
        self.assertEqual(d["summary"]["insufficient_samples"],1)
        self.assertEqual(d["summary"]["matched_timing_eligible_denominator"],0)
        self.assertIsNone(d["matched_tests"][0]["timing"]["p50_delta_seconds"])

    def test_partial_or_unavailable_whole_report_blocks_all_window_comparison(self):
        complete=self.repeated([("x","passed",1)])
        new=self.window(self.repeated([("x","passed",3)]))
        for extra in (self.root/"no-file.xml",self.report([("x","passed",9)],partial=True)):
            with self.subTest(extra=extra.name):
                old=self.window([*complete,extra]);d=self.cli(old,new,expected=2)
                self.assertEqual(d["status"],"window_comparison_blocked")
                self.assertIn("partial_or_unavailable_report_slots",d["blockers"])
                self.assertEqual(d["summary"]["not_compared_due_to_window_blockers"],1)
                self.assertIsNone(d["summary"]["matched_known_outcome_observations"])
                self.assertFalse(d["matched_tests"])

    def test_same_test_display_name_in_different_suite_packages_not_paired(self):
        a=self.window(self.repeated([("same","passed",1)],package="team-a"))
        b=self.window(self.repeated([("same","passed",3)],package="team-b"))
        d=self.cli(a,b,expected=2)
        self.assertIn("no_exact_matched_test_identities",d["blockers"])
        self.assertEqual(d["summary"]["exact_matched_identities"],0)
        self.assertEqual(d["summary"]["baseline_only_identities"],1)
        self.assertEqual(d["summary"]["candidate_only_identities"],1)

    def test_equal_semantic_exports_cannot_prove_disjoint_window_evidence(self):
        a=self.window(self.repeated([("x","passed",1)]))
        cosmetic=json.loads(a.read_text())
        cosmetic["display_limit_per_table"]=99  # same complete cohort, cosmetic limit only
        b=self.write(json.dumps(cosmetic,indent=2))
        d=self.cli(a,b,expected=2)
        self.assertEqual(d["blockers"],["identical_export_projection"])
        self.assertFalse(d["matched_tests"])

    def test_incomplete_or_clipped_identity_tables_are_rejected(self):
        b=self.window(self.repeated([("x","passed",3)]))
        a=self.window(self.repeated([("x","passed",1),("y","passed",1)]),limit=1)
        self.assertEqual(self.cli(a,b,expected=2)["reason"],"truncated_cohort_evidence")
        a=self.window(self.repeated([("n"*200,"passed",1)]))
        self.assertEqual(self.cli(a,b,expected=2)["reason"],"truncated_identity_evidence")

    def test_malformed_json_duplicates_counts_booleans_and_invalid_percentiles_rejected(self):
        a=self.window(self.repeated([("x","passed",1)])); b=self.window(self.repeated([("x","passed",3)])); valid=json.loads(a.read_text())
        duplicate=self.write(a.read_text().replace('"schema":', '"schema": "tampered", "schema":',1))
        self.assertEqual(self.cli(duplicate,b,expected=2)["reason"],"invalid_or_ambiguous_export")
        mutations=[]
        d=copy.deepcopy(valid);d["tests"][0]["state_counts"]["passed"]=4;mutations.append(d)
        d=copy.deepcopy(valid);d["tests"][0]["known_pass_or_adverse_observations"]=True;mutations.append(d)
        d=copy.deepcopy(valid);d["tests"][0]["duration_distribution"]["p95_seconds"]="1";mutations.append(d)
        d=copy.deepcopy(valid);d["tests"][0]["duration_distribution"]["p50_seconds"]="3";mutations.append(d)
        for invalid in mutations:
            self.assertEqual(self.cli(self.write(json.dumps(invalid)),b,expected=2)["reason"],"invalid_or_ambiguous_export")

    def test_ambiguous_identity_rows_or_inconsistent_suite_and_run_projection_rejected(self):
        a=self.window(self.repeated([("x","passed",1),("y","passed",2)])); b=self.window(self.repeated([("x","passed",3)])); valid=json.loads(a.read_text()); invalids=[]
        d=copy.deepcopy(valid);d["tests"][1]["identity_slot"]=d["tests"][0]["identity_slot"];invalids.append(d)
        d=copy.deepcopy(valid);d["tests"][1]["display_identity"]=copy.deepcopy(d["tests"][0]["display_identity"]);invalids.append(d)
        d=copy.deepcopy(valid);d["suites"][0]["test_identity_run_slot_counts"]["passed"]+=1;invalids.append(d)
        d=copy.deepcopy(valid);d["runs"][0]["recorded"]["outcomes"]["passed"]-=1;invalids.append(d)
        for invalid in invalids:
            self.assertEqual(self.cli(self.write(json.dumps(invalid)),b,expected=2)["reason"],"invalid_or_ambiguous_export")

    def test_trajectory_retains_order_and_gaps_without_changing_comparison(self):
        first=self.report([("anchor","passed",1),("subject","passed",1)])
        old=self.window([first,self.report([("anchor","passed",1),("subject","failure",1)]),first,
                         self.report([("anchor","passed",1),("subject","retry",1)]),
                         self.report([("anchor","passed",1)])])
        new=self.window([self.report([("anchor","passed",2),("subject","unknown",1)]),
                         self.report([("anchor","passed",2),("subject","skipped",1)]),
                         self.report([("anchor","passed",2),("subject","passed",1)])])
        default=self.cli(old,new)
        extended=self.cli(old,new,trajectory=True)
        self.assertEqual(default["summary"],extended["summary"])
        self.assertEqual(default["status"],extended["status"])
        self.assertEqual(default["baseline"],extended["baseline"])
        d=next(r for r in extended["matched_tests"] if r["identity"]["name"]=="subject")
        self.assertEqual(d["baseline"]["states_in_supplied_run_order"],
                         ["passed","failure","duplicate","retry:unknown","missing"])
        self.assertEqual(d["candidate"]["states_in_supplied_run_order"],["unknown","skipped","passed"])
        self.assertEqual(d["baseline"]["known_pass_or_adverse_records"],2)
        self.assertEqual(d["candidate"]["known_pass_or_adverse_records"],1)
        self.assertEqual(d["timing"]["status"],"inconclusive_evidence_gap")
        self.assertNotIn("file",d["identity"])
        self.assertNotIn("states_in_supplied_run_order",default["matched_tests"][0]["baseline"])
        self.assertGreater(d["comparison_identity_slot"],0)

    def test_trajectory_path_omission_preserves_distinct_exact_identities(self):
        def source_report(names):
            root=ET.Element("testsuite",{"name":"unit","tests":str(len(names)),"id":str(self.counter+1)})
            for file,seconds in names:
                ET.SubElement(root,"testcase",{"classname":"same","name":"same","file":file,"time":str(seconds)})
            return self.write(ET.tostring(root,encoding="unicode"),".xml")
        hidden="/sensitive/personal/filename"
        old=self.window([source_report([(hidden+"1",1),(hidden+"2",1),(hidden+"3",1)]) for _ in range(3)])
        new=self.window([source_report([(hidden+"2",2),(hidden+"3",2),(hidden+"4",2)]) for _ in range(3)])
        default=self.cli(old,new)
        d=self.cli(old,new,trajectory=True)
        self.assertEqual(d["summary"],default["summary"])
        self.assertEqual((d["summary"]["exact_matched_identities"],d["summary"]["baseline_only_identities"],
                          d["summary"]["candidate_only_identities"]),(2,1,1))
        self.assertNotIn(hidden,json.dumps(d))
        rows=d["matched_tests"]+d["one_sided_tests"]
        self.assertEqual(len({r["comparison_identity_slot"] for r in rows}),4)
        self.assertEqual(len({json.dumps(r["identity"],sort_keys=True) for r in rows}),1)
        self.assertEqual({r["cohort"] for r in d["one_sided_tests"]},{"baseline_only","candidate_only"})
        for row in d["one_sided_tests"]:
            self.assertEqual(row["observations"]["states_in_supplied_run_order"],["passed"]*3)
            self.assertNotIn("baseline",row)
            self.assertNotIn("candidate",row)
        limited=self.cli(old,new,limit=1,trajectory=True)
        self.assertEqual(limited["summary"],d["summary"])
        self.assertEqual(limited["omitted_matched_rows"],1)
        self.assertEqual(limited["omitted_one_sided_rows"],1)

    def test_trajectory_does_not_bypass_blockers_or_trusted_input_shape(self):
        old=self.window([self.report([("x","passed",1)]),self.report([("x","passed",1)]),
                         self.report([("x","passed",1)],partial=True)])
        new=self.window(self.repeated([("x","passed",3)]))
        d=self.cli(old,new,expected=2,trajectory=True)
        self.assertEqual(d["status"],"window_comparison_blocked")
        self.assertFalse(d["matched_tests"])
        self.assertFalse(d["one_sided_tests"])
        self.assertIsNone(d["summary"]["matched_known_outcome_observations"])
        bad=json.loads(new.read_text())
        bad["tests"][0]["states_in_supplied_run_order"][0]="failure"
        invalid=self.cli(new,self.write(json.dumps(bad)),expected=2,trajectory=True)
        self.assertEqual(invalid["status"],"input_rejected")
        self.assertEqual(invalid["reason"],"invalid_or_ambiguous_export")
        args=[sys.executable,"-B","-m","coverwhy_test_analytics_compare","--same-scope","--disjoint-windows",
              "--outcome-trajectory",str(old),str(new)]
        p=subprocess.run(args,check=False,cwd=ROOT,capture_output=True,text=True,timeout=15)
        self.assertEqual(p.returncode,2)
        self.assertFalse(p.stdout)

    def test_native_saved_exports_scope_required_and_no_cross_runner_identity_guess(self):
        fixtures=ROOT/"tests/fixtures/junit"
        a=self.window([fixtures/"pytest.base.junit",fixtures/"pytest.head.junit"])
        b=self.window([fixtures/"node.base.junit",fixtures/"node.head.junit"])
        # Deliberately supply a false scope assertion as negative control;
        # the adapter still must not match unrelated runner identity labels.
        d=self.cli(a,b,expected=2)
        self.assertIn("no_exact_matched_test_identities",d["blockers"])
        self.assertEqual(d["summary"]["exact_matched_identities"],0)
        self.assertEqual(d["baseline"]["run_counts"]["observed"],2)
        self.assertEqual(d["candidate"]["run_counts"]["observed"],2)
        self.cli(a,b,expected=2,flags=False)


if __name__ == "__main__":
    unittest.main()
