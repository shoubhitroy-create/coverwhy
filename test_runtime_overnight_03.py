"""Actual saved runtime entrypoints, exact interval and accounting evidence."""
import unittest
from coverwhy_runtime_diagnostics.core import analyze
from runtime_overnight_test_helpers import contract, fixture

class ExecutionRuntime(unittest.TestCase):
    def test_gc_pause(self):
        o=contract(self,"gc-pause-observed-time",lambda d:d["events"][1].update(end_ms=50))
        self.assertEqual(o["observed_pause_union_ms"],90)
        self.assertEqual(o["pause_duration_ms"]["sum"],110)
        self.assertEqual(o["observed_pause_wall_percent"],"9.000000")
        self.assertEqual(o["concurrent_gc_union_ms"],200)

    def test_gc_retained(self):
        o=contract(self,"post-gc-retention-trend",lambda d:d["collections"][1].update(used_after_bytes=1200))
        self.assertEqual((o["first_to_last_used_byte_change"],o["consecutive_full_captures_increasing"]),(80,2))
        d=fixture("post-gc-retention-trend");d["data"]["collections"][1]["capacity_bytes"]=1500
        self.assertIsNone(analyze(d)["observations"]["first_to_last_used_byte_change"])


    def test_locks(self):
        o=contract(self,"lock-wait-contention",lambda d:d["requests"][2].update(acquired_ms=60))
        self.assertEqual(o["locks"][0]["completed_wait_ms"]["p95"],90)
        self.assertFalse(o["locks"][0]["exclusive_holder_overlap_observed"])
        d=fixture("lock-wait-contention");d["data"]["requests"][1]["acquired_ms"]=90
        r=analyze(d);self.assertTrue(r["observations"]["locks"][0]["exclusive_holder_overlap_observed"])
        self.assertEqual(r["evidence_status"],"inconclusive")

    def test_thread_state(self):
        o=contract(self,"thread-wait-state-drift",lambda d:d["after"]["threads"][1].update(id=d["after"]["threads"][0]["id"]))
        self.assertEqual(o["matched_threads"],3)
        self.assertEqual(len(o["observed_transitions"]),2)
        d=fixture("thread-wait-state-drift");d["data"]["after"]["threads"][1]["id"]="private-new"
        self.assertEqual(analyze(d)["observations"]["newer_only"],1)

    def test_context_switch(self):
        o=contract(self,"process-context-switch-mix",lambda d:d["after"].update(status="voluntary_ctxt_switches: 4\n"))
        self.assertEqual(o["involuntary_share_percent"],"40.000000")
        self.assertEqual(o["switches_per_second"],"100.000000")
        d=fixture("process-context-switch-mix");d["data"]["after"]["status"]=d["data"]["after"]["status"].replace("160","1")
        self.assertIsNone(analyze(d)["observations"]["voluntary_delta"])

    def test_pids(self):
        o=contract(self,"cgroup-task-limit-events",lambda d:d["after"].update(pids_events="max -1"))
        self.assertEqual((o["after_headroom"],o["listed_limit_event_delta"]),(5,6))

    def test_syscall(self):
        o=contract(self,"syscall-error-accounting",lambda d:d["after"]["syscalls"][0].update(errors=101))
        self.assertEqual(o["syscalls_with_changed_error_fraction"],2)
        self.assertEqual(o["syscalls"][0]["observed_error_share_direction"],"higher")

    def test_rss(self):
        o=contract(self,"process-memory-accounting",lambda d:d["after"].update(smaps_rollup=d["after"]["smaps_rollup"].replace("Pss: 120","Pss: 400")))
        self.assertEqual(o["observed_byte_changes"]["rss_bytes"],100*1024)
        self.assertEqual(o["observed_byte_changes"]["private_resident_bytes"],10*1024)

    def test_async(self):
        o=contract(self,"async-task-lifecycle",lambda d:d["tasks"][0].update(parent=d["tasks"][0]["id"]))
        self.assertEqual((o["non_detached_child_outliving_parent"],o["explicit_unfinished_at_capture_end"]),(1,1))
        d=fixture("async-task-lifecycle");d["data"]["tasks"][0]["parent"]=d["data"]["tasks"][1]["id"]
        self.assertEqual(analyze(d)["observations"]["cycle_members"],2)

if __name__=="__main__":unittest.main()
