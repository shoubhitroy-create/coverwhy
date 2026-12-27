"""Actual telemetry evidence integrity commands and independent expected facts."""
import unittest
from coverwhy_runtime_diagnostics.core import analyze
from runtime_overnight_test_helpers import contract,fixture
class TelemetryIntegrity(unittest.TestCase):
    def test_cardinality(self):
        o=contract(self,"metric-label-cardinality",lambda d:d["after"]["series"].append(dict(d["after"]["series"][0])))
        self.assertEqual(o["metrics"][0]["new_exact_combinations"],2)
        self.assertEqual([x["after_distinct_values"] for x in o["metrics"][0]["dimensions"]],[2,2])
    def test_scrape(self):
        o=contract(self,"scrape-target-coverage",lambda d:d["receipts"][0].update(samples=None))
        self.assertEqual([x["latest_recorded_state"] for x in o["targets"]],["empty_success","failure"])
        d=fixture("scrape-target-coverage");d["data"]["receipts"].pop()
        self.assertEqual(analyze(d)["evidence_status"],"inconclusive")
    def test_sampling(self):
        o=contract(self,"sampling-stage-accounting",lambda d:d["after"]["strata"][0].update(exported=100))
        self.assertEqual(o["strata"][0]["after"]["exported_of_selected_percent"],"70.000000")
        d=fixture("sampling-stage-accounting");d["data"]["after"]["strata"][0]["dropped_after_selection"]=20
        self.assertEqual(analyze(d)["evidence_status"],"inconclusive")
    def test_clock(self):
        o=contract(self,"clock-offset-bound-review",lambda d:d["pairs"].append(dict(d["pairs"][0])))
        self.assertEqual((o["pairs"][0]["second_minus_first_min_usec"],o["pairs"][0]["second_minus_first_max_usec"]),(180,220))
        self.assertEqual(o["pairs"][0]["bound_assessment"],"beyond_tolerance")
        d=fixture("clock-offset-bound-review");d["data"]["tolerance_usec"]=200
        self.assertEqual(analyze(d)["observations"]["pairs"][0]["bound_assessment"],"overlaps_tolerance")
    def test_cadence(self):
        o=contract(self,"sample-cadence-gaps",lambda d:d.update(jitter_ms=50))
        self.assertEqual((o["expected_slots"],o["slots_with_observation"],o["off_grid_observations"],o["unobserved_slot_count"]),(10,7,1,3))
        self.assertEqual(o["additional_observations_in_already_observed_slot"],1)
    def test_alert_timer(self):
        o=contract(self,"alert-pending-timer-evidence",lambda d:d["breaches"][1].update(start_ms=399))
        self.assertEqual((o["firing_before_pending_elapsed"],o["firing_without_declared_breach"],o["eligible_breaches_without_firing_receipt"]),(1,1,1))
        self.assertEqual(o["observed_first_firing_after_pending_ms"]["max"],30)
    def test_exemplars(self):
        o=contract(self,"metric-exemplar-linkage",lambda d:d["spans"].append(dict(d["spans"][0])))
        self.assertEqual(o["exact_span_identity_links"],2)
        d=fixture("metric-exemplar-linkage");d["data"]["exemplars"][0]["at_ms"]=60
        self.assertEqual(analyze(d)["observations"]["linked_time_outside_span"],1)
    def test_context(self):
        o=contract(self,"trace-context-hop-continuity",lambda d:d["hops"][1].update(id=d["hops"][0]["id"]))
        self.assertEqual(o["context_observations"],{"exact_declared_context_match":1,"trace_identity_changed":1})
    def test_resource_identity(self):
        o=contract(self,"telemetry-resource-identity-collision",lambda d:d["identity_keys"].append(d["identity_keys"][0]))
        self.assertEqual(o["resources_in_collision_groups"],2)
        self.assertEqual(o["collision_group_sizes"],[2])
if __name__=="__main__":unittest.main()
