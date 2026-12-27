import unittest
from coverwhy_runtime_diagnostics.core import analyze
from runtime_overnight_test_helpers import contract,fixture
class ReplacementRuntime(unittest.TestCase):
    def test_unlinked(self):
        o=contract(self,"open-deleted-file-backing",lambda d:d["descriptors"][1].update(descriptor_id=d["descriptors"][0]["descriptor_id"]))
        self.assertEqual(o["matching_open_unlinked_inodes"],1)
        self.assertEqual(o["deduplicated_known_allocated_bytes"],20*512)
        d=fixture("open-deleted-file-backing");d["data"]["descriptors"][1]["allocated_blocks_512"]=21
        self.assertEqual(analyze(d)["evidence_status"],"inconclusive")
    def test_descriptor_lifetime(self):
        o=contract(self,"descriptor-lifetime-kind-retention",lambda d:d["after"]["descriptors"].append(dict(d["after"]["descriptors"][0])))
        self.assertEqual(o["stable_lifetime_matches"],1)
        self.assertEqual(o["retained_same_kind"],{"socket":1})
        d=fixture("descriptor-lifetime-kind-retention");d["data"]["after"]["process_epoch"]="private-new"
        self.assertIsNone(analyze(d)["observations"]["stable_lifetime_matches"])
    def test_wait_cycles(self):
        o=contract(self,"runtime-wait-for-cycles",lambda d:d["wait_edges"].append(dict(d["wait_edges"][0])))
        self.assertEqual(o["observed_wait_cycle_groups"],[[1,2]])
        self.assertEqual(o["actors_in_observed_wait_cycles"],2)
        d=fixture("runtime-wait-for-cycles");d["data"]["wait_edges"][0]["holder"]="private-absent"
        self.assertEqual(analyze(d)["evidence_status"],"inconclusive")
    def test_priority(self):
        o=contract(self,"priority-inversion-observation",lambda d:d["waits"][0].update(held_start_ms=500))
        self.assertEqual(o["waits"][0]["recorded_overlap_ms"],200)
        self.assertTrue(o["waits"][0]["higher_priority_waiter_during_lower_priority_hold"])
    def test_residency(self):
        o=contract(self,"cpu-frequency-residency",lambda d:d["after"]["policies"][0].update(time_in_state="1000000 1\n1000000 2"))
        self.assertEqual(o["policies"][0]["weighted_recorded_frequency_khz"],"1700000.000000")
    def test_numa_mapping(self):
        o=contract(self,"process-numa-resident-placement",lambda d:d["after"]["mappings"][0].update(page_size_bytes=4000))
        self.assertEqual(o["mappings"][0]["outside_preferred_byte_change"],20*4096)
    def test_oom_victims(self):
        o=contract(self,"oom-victim-record-linkage",lambda d:d["oom_events"].append(dict(d["oom_events"][0])))
        self.assertEqual(o["victim_link_observations"],{"linked_matching_termination_observation":2})
        d=fixture("oom-victim-record-linkage");d["data"]["process_receipts"][1]["terminal_evidence"]="other_exit"
        self.assertEqual(analyze(d)["evidence_status"],"inconclusive")
    def test_coherence(self):
        o=contract(self,"cacheline-ownership-transfer-observations",lambda d:d["after"]["lines"][0].update(remote_hitm_samples=110))
        self.assertTrue(o["cacheline_groups"][0]["multiple_object_remote_hitm_observed_after"])
        self.assertEqual(o["cacheline_groups"][0]["after"]["remote_hitm_sample_percent"],"20.000000")
    def test_loadavg(self):
        o=contract(self,"linux-load-pressure-interpretation",lambda d:d["after"].update(loadavg="NaN 2 3 1/3 10"))
        self.assertEqual(o["after"]["load_average_1_per_cpu"],"2.000000")
        self.assertEqual(o["after"]["recorded_procs_blocked"],10)
    def test_ksm(self):
        o=contract(self,"ksm-page-sharing-accounting",lambda d:d["after"].update(pages_sharing=-1))
        self.assertEqual(o["nominal_byte_change"],100*4096)
        self.assertEqual(o["full_scan_counter_delta"],1)
if __name__=="__main__":unittest.main()
