"""Independently computed service reliability facts and actual CLI checks."""
import unittest
from coverwhy_runtime_diagnostics.core import analyze
from runtime_overnight_test_helpers import contract, fixture

class ServiceReliability(unittest.TestCase):
    def test_availability(self):
        o=contract(self,"availability-intervals",lambda d:d["segments"][1].update(start_ms=399))
        self.assertEqual((o["up_ms"],o["down_ms"],o["full_window_up_percent"]),(900,100,"90.000000"))
        d=fixture("availability-intervals");d["data"]["segments"].pop(1)
        r=analyze(d);self.assertEqual(r["observations"]["unobserved_ms"],100)
        self.assertIsNone(r["observations"]["full_window_up_percent"])
        self.assertEqual(r["evidence_status"],"inconclusive")

    def test_request_error_budget(self):
        o=contract(self,"request-error-budget",lambda d:d.update(objective_ppm=1000001))
        self.assertEqual(o["observed_known_good_percent"],"98.000000")
        self.assertEqual(o["observed_budget_consumption_percent"],"200.000000")
        self.assertEqual(o["observed_burn_multiple"],"2.000000")
        self.assertTrue(o["over_observed_budget"])
        d=fixture("request-error-budget");d["data"]["segments"][0]["unknown"]=1
        self.assertIsNone(analyze(d)["observations"]["over_observed_budget"])

    def test_retry_amplification(self):
        o=contract(self,"request-retry-amplification",lambda d:d["operations"][0]["attempts"][1].update(ordinal=1))
        self.assertEqual((o["logical_operations"],o["listed_attempts"],o["observed_extra_attempts_on_complete_operations"]),(3,6,3))
        self.assertEqual((o["eventual_success_after_multiple_attempts"],o["terminal_failure_after_multiple_attempts"]),(1,1))
        d=fixture("request-retry-amplification");d["data"]["operations"][0]["attempts"][1]["ordinal"]=3
        self.assertEqual(analyze(d)["observations"]["unresolved_operations"],1)



    def test_breaker(self):
        o=contract(self,"circuit-breaker-dwell",lambda d:d["transitions"][1].update(at_ms=100))
        self.assertEqual(o["state_duration_ms"],{"closed":150,"open":750,"half_open":100,"unknown":0})
        self.assertEqual(o["half_open_to_open"],1)
        d=fixture("circuit-breaker-dwell");d["data"]["initial"]="unknown"
        r=analyze(d);self.assertEqual(r["observations"]["state_duration_ms"]["unknown"],100)

    def test_cache_overlap(self):
        o=contract(self,"cache-miss-overlap",lambda d:d["fetches"][1].update(end_ms=5))
        self.assertEqual(o["keys_with_overlapping_fetches"],1)
        detail=o["repeated_fetch_keys"][0]
        self.assertEqual((detail["max_observed_concurrent_fetches"],detail["summed_fetch_ms"],detail["union_fetch_ms"]),(2,220,140))
        d=fixture("cache-miss-overlap");d["same_scope"]=False
        self.assertIsNone(analyze(d)["observations"]["keys_with_overlapping_fetches"])

    def test_pool(self):
        o=contract(self,"connection-pool-acquire",lambda d:d["requests"][2].update(acquired_ms=200))
        self.assertEqual((o["peak_recorded_borrowed"],o["observed_timeout_count"]),(2,1))
        self.assertEqual(o["completed_acquire_wait_ms"]["p95"],50)
        self.assertEqual(o["timed_out_wait_ms"]["max"],300)
        d=fixture("connection-pool-acquire");d["data"]["capacity"]=1
        self.assertTrue(analyze(d)["observations"]["recorded_peak_exceeds_declared_capacity"])

    def test_rate_limit(self):
        o=contract(self,"rate-limit-window-accounting",lambda d:d["windows"][1].update(start_ms=499))
        self.assertEqual(o["listed_over_budget_windows"],1)
        self.assertEqual(o["windows"][0]["rate_limited"],7)
        d=fixture("rate-limit-window-accounting");d["data"]["windows"][0]["unknown"]=1
        self.assertTrue(analyze(d)["observations"]["windows"][0]["admissions_exceed_limit"])
        d["data"]["windows"][0]["admitted"]=10
        self.assertIsNone(analyze(d)["observations"]["windows"][0]["admissions_exceed_limit"])

    def test_deadlines(self):
        o=contract(self,"deadline-propagation",lambda d:d["operations"][1].update(finished_ms=50))
        self.assertEqual((o["observed_finished_after_deadline"],o["child_deadlines_later_than_parent"]),(1,1))
        self.assertEqual(o["missing_parents"],0)
        d=fixture("deadline-propagation");a,b=d["data"]["operations"];a["parent"]=b["id"]
        r=analyze(d);self.assertEqual(r["observations"]["cycle_members"],2)
        self.assertEqual(r["evidence_status"],"inconclusive")

if __name__=="__main__":unittest.main()
