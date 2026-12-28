"""Independent audit regressions: scope uncertainty, tied ancestor headroom, and pruned routes."""
import copy
import json
import subprocess
import sys
import unittest
from coverwhy_runtime_diagnostics.core import analyze,catalog,InputError
from runtime_overnight_test_helpers import fixture,EXAMPLES,ROOT,invoke

PRUNED={"idempotency-replay-consistency","queue-conservation","scheduler-start-lateness","message-delivery-duplicates",
        "stream-sequence-coverage","leader-lease-overlap","dead-letter-backlog-age","fanout-branch-completion",
        "weighted-backend-distribution","alert-notification-receipts"}

class AuditControls(unittest.TestCase):
    def test_equal_ancestor_headroom_is_tie(self):
        d=fixture("cgroup-ancestor-memory-headroom")
        # Independent reviewer exact: parent 950/1000; child 100/150, equal remaining 50.
        d["data"]["root_to_leaf"][1]["max_bytes"]=150
        o=analyze(d)["observations"]
        self.assertEqual(o["tightest_recorded_slots"],[1,2])
        self.assertIsNone(o["tightest_recorded_ancestor_slot"])
        self.assertIs(o["ancestor_more_restrictive_than_leaf"],False)
    def test_ancestor_strict_and_unbounded(self):
        d=fixture("cgroup-ancestor-memory-headroom")
        self.assertIs(analyze(d)["observations"]["ancestor_more_restrictive_than_leaf"],True)
        d["data"]["root_to_leaf"][1]["max_bytes"]="max"
        self.assertIs(analyze(d)["observations"]["ancestor_more_restrictive_than_leaf"],True)
        d["data"]["root_to_leaf"][0]["max_bytes"]="max"
        self.assertIs(analyze(d)["observations"]["ancestor_more_restrictive_than_leaf"],False)
        d["same_scope"]=False
        self.assertIsNone(analyze(d)["observations"]["ancestor_more_restrictive_than_leaf"])
    def test_identity_scope(self):
        fields={
            "metric-exemplar-linkage":"exact_span_identity_links",
            "trace-context-hop-continuity":"context_observations",
            "telemetry-resource-identity-collision":"resources_in_collision_groups",
            "scrape-target-coverage":"targets",
            "worker-barrier-straggler-evidence":"missing_workers",
            "zombie-process-parent-observations":"parent_zombie_counts",
            "open-deleted-file-backing":"deduplicated_known_allocated_bytes",
            "runtime-wait-for-cycles":"observed_wait_cycle_groups",
            "oom-victim-record-linkage":"victim_link_observations",
            "descriptor-lifetime-kind-retention":"stable_lifetime_matches",
            "request-retry-amplification":"observed_extra_attempts_on_complete_operations",
        }
        for name,key in fields.items():
            with self.subTest(name=name):
                d=fixture(name);d["same_scope"]=False
                r=analyze(d)
                self.assertEqual(r["evidence_status"],"inconclusive")
                self.assertEqual(r["identity_matching_basis"],"scope_unverified_literal_key_spelling_only")
                self.assertIsNone(r["observations"][key])
    def test_q_scope(self):
        d=fixture("quorum-observation");d["same_scope"]=False
        r=analyze(d);self.assertIsNone(r["observations"]["configurations"][0]["observed_eligible"])
        self.assertIsNone(r["observations"]["all_required_observed_eligible_majorities"])
    def test_catalog_pruned_examples_and_routes(self):
        ids={r["workflow"] for r in catalog()}
        self.assertEqual(len(ids),100);self.assertFalse(ids&PRUNED)
        manifest=json.loads((EXAMPLES/"manifest.json").read_text())
        self.assertEqual({r["workflow"] for r in manifest["workflows"]},ids)
        self.assertEqual(manifest["count"],100)
        self.assertEqual({p.stem for p in EXAMPLES.glob("*.json") if p.name!="manifest.json"},ids)
        for name in PRUNED:
            p=invoke(name,EXAMPLES/"cgroup-cpu-throttling.json")
            self.assertEqual(p.returncode,2)
            self.assertFalse(p.stdout)
    def test_malformed_nested_values_and_private_canary(self):
        def walk(value,path=()):
            if isinstance(value,dict):
                for k,v in value.items():yield from walk(v,path+(k,))
            elif isinstance(value,list):
                for k,v in enumerate(value):yield from walk(v,path+(k,))
            else:yield path
        checked=0
        for name in sorted(r["workflow"] for r in catalog()):
            d=fixture(name)
            for path in walk(d["data"],("data",)):
                for marker in (None,False,{},[],"private-fuzz-canary",-1):
                    value=copy.deepcopy(d);cur=value
                    for key in path[:-1]:cur=cur[key]
                    cur[path[-1]]=marker;checked+=1
                    try:
                        report=analyze(value)
                    except InputError:continue
                    self.assertNotIn("private-fuzz-canary",json.dumps(report))
        self.assertGreater(checked,5000)
    def test_large_wait_graph_and_lossless_bytes(self):
        # 8,000 actor chain with a single last-pair cycle, no recursive DFS.
        d=fixture("runtime-wait-for-cycles");ids=["private-node-"+str(i) for i in range(8000)]
        d["data"]={"actors":ids,"wait_edges":[{"waiter":a,"holder":b} for a,b in zip(ids,ids[1:])]+[{"waiter":ids[-1],"holder":ids[-2]}]}
        self.assertEqual(analyze(d)["observations"]["actors_in_observed_wait_cycles"],2)
        d=fixture("open-deleted-file-backing");d["data"]["descriptors"]=d["data"]["descriptors"][:1]
        d["data"]["descriptors"][0]["allocated_blocks_512"]=(1<<53)-1
        self.assertEqual(analyze(d)["observations"]["deduplicated_known_allocated_bytes"],str(((1<<53)-1)*512))
    def test_irq_tie_shows_no_unique_largest_cpu(self):
        d=fixture("interrupt-cpu-concentration")
        d["data"]["after"]["interrupts"]=d["data"]["after"]["interrupts"].replace("190 110","150 150")
        row=analyze(d)["observations"]["interrupts"][0]
        self.assertEqual(row["largest_cpu_slots"],[1,2])
        self.assertIsNone(row["largest_cpu_slot"])
        self.assertEqual(row["largest_cpu_share_percent"],"50.000000")
    def test_cold_start_missing_breakdown_is_inconclusive(self):
        d=fixture("explicit-cold-start-cost");d["data"]["invocations"][0]["startup_included_usec"]=None
        r=analyze(d);self.assertEqual(r["evidence_status"],"inconclusive")
        self.assertEqual(r["observations"]["cold_with_missing_startup_breakdown"],1)
    def test_actual_pipe_close(self):
        p=subprocess.Popen([sys.executable,"-B","-m","coverwhy_runtime_diagnostics","catalog"],cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        assert p.stdout is not None
        p.stdout.close();p.stdout=None
        _,err=p.communicate(timeout=20)
        self.assertEqual(p.returncode,0,err)
        self.assertNotIn(b"Traceback",err)
if __name__=="__main__":unittest.main()
