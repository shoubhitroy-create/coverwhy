import unittest
from coverwhy_runtime_diagnostics.core import analyze
from runtime_overnight_test_helpers import contract,fixture
class WorkloadEvidence(unittest.TestCase):
    def test_activity(self):
        o=contract(self,"accelerator-activity-overlap",lambda d:d["activities"][1].update(end_ms=200))
        r=o["devices"][0]
        self.assertEqual((r["compute_copy_overlap_ms"],r["recorded_activity_union_ms"],r["uncovered_capture_ms"]),(200,500,500))
    def test_transfer(self):
        o=contract(self,"host-device-transfer-accounting",lambda d:d["transfers"][0].update(duration_usec=0))
        self.assertEqual([r["bytes_per_summed_transfer_usec"] for r in o["directions"]],["20.000000","10.000000"])
    def test_fallback(self):
        o=contract(self,"execution-device-fallback",lambda d:d["operations"][0].update(actual_device="other-invalid"))
        self.assertEqual(o["observed_known_device_mismatches"],1)
    def test_launch(self):
        o=contract(self,"accelerator-launch-fence-delay",lambda d:d["operations"][0].update(device_end_ms=50))
        self.assertEqual(o["recorded_submit_to_device_start_ms"]["max"],100)
        self.assertEqual(o["recorded_device_interval_ms"]["sum"],350)
        self.assertEqual(o["device_end_to_fence_observation_ms"]["sum"],70)
    def test_omission(self):
        o=contract(self,"load-schedule-latency-bias",lambda d:d["requests"][1].update(actual_start_ms=5))
        self.assertEqual(o["actual_start_to_complete_ms"]["p95"],20)
        self.assertEqual(o["scheduled_start_to_complete_ms"]["p95"],210)
        d=fixture("load-schedule-latency-bias");d["data"]["requests"][1].update(actual_start_ms=None,completed_ms=None,state="not_started")
        self.assertEqual(analyze(d)["observations"]["not_started_receipts"],1)
    def test_inflight(self):
        o=contract(self,"inflight-time-area-reconciliation",lambda d:d["occupancy"][1].update(start_ms=199))
        self.assertEqual(o["unreconciled_request_ms"],0)
        self.assertEqual(o["observed_time_weighted_mean_active"],"0.700000")
        d=fixture("inflight-time-area-reconciliation");d["data"]["active_at_start"]=1
        self.assertIsNone(analyze(d)["observations"]["unreconciled_request_ms"])
    def test_cold(self):
        o=contract(self,"explicit-cold-start-cost",lambda d:d["invocations"][0].update(startup_included_usec=6000))
        self.assertEqual(o["elapsed_usec_by_regime"]["cold"]["max"],5000)
        self.assertEqual(o["cold_included_startup_usec"]["max"],4000)
    def test_efficiency(self):
        o=contract(self,"cpu-work-unit-efficiency",lambda d:d["after"].update(cpu_usec=-1))
        self.assertEqual(o["observed_cpu_usec_per_completed_unit_change"],"-25.000000")
        d=fixture("cpu-work-unit-efficiency");d["data"]["after"]["unit_identity"]="private-other"
        self.assertIsNone(analyze(d)["observations"]["observed_cpu_usec_per_completed_unit_change"])
    def test_barrier(self):
        o=contract(self,"worker-barrier-straggler-evidence",lambda d:d["receipts"][1].update(finish_ms=900))
        self.assertEqual(o["first_to_last_finish_ms"],300)
        self.assertEqual(o["workers"][0]["completion_to_barrier_ms"],400)
    def test_batch(self):
        o=contract(self,"batch-formation-filling",lambda d:d["batches"][0].update(capacity=1))
        self.assertEqual(o["batches"][0]["fill_percent"],"50.000000")
        self.assertEqual(o["batches"][0]["formation_wait_ms"]["max"],300)
if __name__=="__main__":unittest.main()
