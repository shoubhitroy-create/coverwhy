"""Saved distributed runtime evidence: actual CLI and numeric/ambiguity checks."""
import unittest
from coverwhy_runtime_diagnostics.core import analyze
from runtime_overnight_test_helpers import contract,fixture

class Streams(unittest.TestCase):
    def test_offsets(self):
        o=contract(self,"consumer-offset-lag",lambda d:d["after"]["partitions"][0].update(committed_next=155))
        p=o["partitions"][0]
        self.assertEqual((p["before"]["offset_distance_to_end"],p["after"]["offset_distance_to_end"],p["observed_offset_distance_change"]),(10,50,40))
        d=fixture("consumer-offset-lag");d["data"]["after"]["partitions"][0]["epoch"]="private-new"
        self.assertIsNone(analyze(d)["observations"]["partitions"][0]["observed_offset_distance_change"])



    def test_replication(self):
        o=contract(self,"replication-stage-distance",lambda d:d["followers"].append(dict(d["followers"][0])))
        x=o["followers"][0]
        self.assertEqual((x["leader_to_receive_distance"],x["receive_to_durable_distance"],x["durable_to_apply_distance"]),(20,30,50))
        d=fixture("replication-stage-distance");d["data"]["followers"][0]["applied"]=990
        r=analyze(d);self.assertEqual(r["evidence_status"],"inconclusive")
        self.assertIsNone(r["observations"]["followers"][0]["total_leader_to_apply_distance"])

    def test_quorum(self):
        o=contract(self,"quorum-observation",lambda d:d["required_configurations"][0].append(d["required_configurations"][0][0]))
        self.assertEqual([r["observed_majority_arithmetic"] for r in o["configurations"]],["observed_eligible_majority","observed_majority_unavailable"])
        self.assertFalse(o["all_required_observed_eligible_majorities"])
        d=fixture("quorum-observation");d["data"]["observations"].pop()
        self.assertIsNone(analyze(d)["observations"]["all_required_observed_eligible_majorities"])





    def test_watermark(self):
        o=contract(self,"event-watermark-lateness",lambda d:d["events"][1].update(id=d["events"][0]["id"]))
        self.assertEqual(o["partitions"][0]["events_before_watermark"],1)
        self.assertEqual(o["partitions"][0]["observed_ingest_delay_ms"]["max"],200)
        d=fixture("event-watermark-lateness");d["data"]["events"][0]["ingest_ms"]=50
        self.assertEqual(analyze(d)["observations"]["partitions"][0]["negative_ingest_delay_count"],1)

if __name__=="__main__":unittest.main()
