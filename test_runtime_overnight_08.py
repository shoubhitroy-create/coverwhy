import unittest
from coverwhy_runtime_diagnostics.core import analyze
from runtime_overnight_test_helpers import contract,fixture
class AdvancedSystem(unittest.TestCase):
    def test_thermal(self):
        o=contract(self,"thermal-frequency-events",lambda d:d["after"]["cpus"][0].update(temperature_millicelsius=400000))
        self.assertEqual(o["cpus"][0]["throttle_event_delta"],3)
        self.assertEqual(o["cpus"][0]["after"]["frequency_khz"],1500000)
    def test_energy(self):
        o=contract(self,"energy-counter-wrap",lambda d:d["after"].update(energy_uj=d["counter_modulus_uj"]))
        self.assertEqual(o["observed_energy_delta_uj"],300000)
        self.assertEqual(o["mean_power_watts"],"0.300000")
        d=fixture("energy-counter-wrap");d["data"]["increment_less_than_modulus"]=False
        self.assertIsNone(analyze(d)["observations"]["observed_energy_delta_uj"])
    def test_hierarchy(self):
        o=contract(self,"cgroup-ancestor-memory-headroom",lambda d:d["root_to_leaf"].append(dict(d["root_to_leaf"][0])))
        self.assertEqual(o["smallest_remaining_finite_limit_bytes"],50)
        self.assertTrue(o["ancestor_more_restrictive_than_leaf"])
    def test_placement(self):
        o=contract(self,"cpu-placement-entitlement",lambda d:d.update(requested="0-9,5"))
        self.assertEqual(o["usable_effective_online_count"],3)
        self.assertEqual(o["requested_not_usable_count"],3)
        self.assertTrue(o["quota_less_than_usable_cpu_count"])
    def test_dirty(self):
        o=contract(self,"dirty-writeback-accounting",lambda d:d["after"].update(vmstat="nr_dirtied 0"))
        self.assertEqual(o["dirty_gauge_change_bytes"],4000)
        self.assertEqual(o["written_counter_bytes"],40*4096)
    def test_zram(self):
        o=contract(self,"zram-compression-backing",lambda d:d["after"].update(mm_stat="2000 1200 1000 0 1000 10 20"))
        self.assertEqual(o["after"]["original_to_compressed_payload_multiple"],"4.000000")
        self.assertEqual(o["after"]["original_to_actual_memory_multiple"],"2.000000")
    def test_hugepool(self):
        o=contract(self,"hugetlb-pool-availability",lambda d:d.update(reserved_pages=60))
        self.assertEqual(o["unreserved_page_shortfall"],5)
        self.assertEqual(o["unreserved_free_bytes"],10*2097152)
    def test_thp(self):
        o=contract(self,"transparent-hugepage-fallbacks",lambda d:d["after"].update(vmstat="thp_fault_alloc 1"))
        self.assertEqual(o["fault_fallback_share_percent"],"50.000000")
        self.assertEqual(o["collapse_failure_share_percent"],"50.000000")
    def test_schedstat(self):
        o=contract(self,"process-runqueue-wait-accounting",lambda d:d["after"].update(schedstat="1 2"))
        self.assertEqual(o["wait_share_of_run_and_queue_time_percent"],"75.000000")
        self.assertEqual(o["wait_ns_per_recorded_timeslice"],"1000.000000")
    def test_zombie(self):
        o=contract(self,"zombie-process-parent-observations",lambda d:d["after"]["processes"].append(dict(d["after"]["processes"][0])))
        self.assertEqual(o["newly_zombie_observed"],1)
        self.assertEqual(o["parent_zombie_counts"][0]["zombie_records"],1)
if __name__=="__main__":unittest.main()
