import unittest
from coverwhy_runtime_diagnostics.core import analyze
from runtime_overnight_test_helpers import contract,fixture
class LanguageRuntime(unittest.TestCase):
    def test_elu(self):
        o=contract(self,"event-loop-utilization",lambda d:d["after"].update(active_usec=-1))
        self.assertEqual(o["active_of_recorded_loop_percent"],"75.000000")
        d=fixture("event-loop-utilization");d["data"]["after"]["active_usec"]=10
        self.assertIsNone(analyze(d)["observations"]["active_usec_delta"])
    def test_gc_frag(self):
        o=contract(self,"managed-gc-fragmentation",lambda d:d["after"].update(fragmented_bytes=1001))
        self.assertEqual(o["fragmented_byte_change"],250)
        self.assertEqual(o["after"]["fragmented_of_heap_percent"],"30.000000")
    def test_python_gc(self):
        o=contract(self,"python-gc-collection-yield",lambda d:d["after"]["generations"].append(dict(d["after"]["generations"][0])))
        self.assertEqual(o["generations"][0]["collected_per_collection"],"15.000000")
        self.assertEqual(o["generations"][0]["counter_deltas"]["uncollectable"],3)
    def test_go_heap(self):
        o=contract(self,"go-heap-release-accounting",lambda d:d["after"].update(heap_sys=1001))
        self.assertEqual(o["observed_byte_changes"]["idle_not_released"],300)
        self.assertEqual(o["observed_byte_changes"]["heap_alloc"],0)
    def test_safepoint(self):
        o=contract(self,"jvm-safepoint-phase-cost",lambda d:d["events"][0].update(sync_ns=90))
        self.assertEqual(o["sync_share_of_summed_recorded_ns_percent"],"40.000000")
        self.assertEqual(o["operation_share_of_summed_recorded_ns_percent"],"50.000000")
    def test_jit_deopt(self):
        o=contract(self,"jit-deoptimization-observations",lambda d:d["after"]["events"][1].update(event_id=d["after"]["events"][0]["event_id"]))
        self.assertEqual(o["methods"][0]["observed_count_change"],1)
        self.assertEqual(o["methods_with_multiple_deoptimizations_after"],1)
    def test_jit_cache(self):
        o=contract(self,"jit-code-cache-pressure",lambda d:d["after"]["segments"][0].update(used=101))
        self.assertEqual(o["segments"][0]["after"]["reserved_headroom"],2)
        self.assertEqual(o["compiler_disabled_event_delta"],2)
    def test_classloader(self):
        o=contract(self,"classloader-runtime-retention",lambda d:d["after"]["loaders"].append(dict(d["after"]["loaders"][0])))
        self.assertEqual(o["recorded_unloaded_class_delta"],3)
        self.assertEqual([x["presence"] for x in o["loaders"]],["both","older_only","newer_only"])
    def test_handles(self):
        o=contract(self,"event-loop-referenced-handles",lambda d:d["handles"][1].update(reference="unsupported"))
        self.assertEqual(o["referenced_handles_after_declared_completion"],2)
    def test_hardware(self):
        o=contract(self,"hardware-counter-event-ratios",lambda d:d["after"]["events"][0].update(running_ns=1001))
        r={x["metric"]:x for x in o["event_ratios"]}
        self.assertEqual((r["ipc"]["before"],r["ipc"]["after"]),("2.000000","1.000000"))
        d=fixture("hardware-counter-event-ratios");d["data"]["after"]["events"][0]["running_ns"]=500
        self.assertIsNone(analyze(d)["observations"]["event_ratios"][0]["after"])
if __name__=="__main__":unittest.main()
