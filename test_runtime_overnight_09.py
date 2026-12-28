import unittest
from coverwhy_runtime_diagnostics.core import analyze
from runtime_overnight_test_helpers import fixture,contract
class NetworkRuntime(unittest.TestCase):
    def test_flow(self):
        o=contract(self,"tcp-flow-congestion-gauges",lambda d:d["after"]["flows"][0].update(srtt_usec=-1))
        self.assertEqual(o["flows"][0]["cwnd_change_segments"],-40)
        self.assertEqual(o["flows"][0]["retransmitted_delta"],6)
    def test_listener(self):
        o=contract(self,"listener-accept-queue-headroom",lambda d:d["after"]["listeners"][0].update(configured_backlog=-1))
        self.assertEqual(o["listeners"][0]["after"]["headroom"],5)
    def test_udp(self):
        o=contract(self,"udp-buffer-error-observations",lambda d:d["after"].update(snmp="Udp: InErrors\nUdp: 1\n"))
        self.assertEqual(o["counter_deltas"]["RcvbufErrors"],3)
        self.assertEqual(o["counter_deltas"]["InErrors"],4)
    def test_softnet(self):
        o=contract(self,"softnet-receive-budget",lambda d:d["after"].update(softnet_stat="xyz 1 2"))
        self.assertEqual(o["rows"][0]["dropped_delta"],4)
        self.assertEqual(o["rows"][0]["time_squeeze_delta"],7)
        d=fixture("softnet-receive-budget");d["data"]["after"]["softnet_stat"]=d["data"]["after"]["softnet_stat"].splitlines()[0]
        self.assertIsNone(analyze(d)["observations"]["rows"][0]["processed_delta"])
    def test_conntrack(self):
        o=contract(self,"conntrack-insertion-pressure",lambda d:d["after"].update(max=0))
        self.assertEqual(o["after_headroom"],1)
        self.assertEqual(o["event_deltas"]["early_drop"],2)
    def test_ports(self):
        o=contract(self,"ephemeral-port-observed-occupancy",lambda d:d["reserved_ports"].append(10000))
        self.assertEqual(o["observed_distinct_unreserved_count"],2)
        self.assertEqual(o["observed_unreserved_share_percent"],"50.000000")
        self.assertEqual(o["unobserved_unreserved_numbers"],2)
    def test_ipfrag(self):
        o=contract(self,"ip-fragment-reassembly-events",lambda d:d["after"].update(snmp="Ip: FragCreates\nIp: 1\n"))
        self.assertEqual(o["counter_deltas"]["ReasmFails"],2)
        self.assertEqual(o["counter_deltas"]["FragCreates"],10)
    def test_carrier(self):
        o=contract(self,"link-carrier-transition-events",lambda d:d["after"]["links"][0].update(duplex="invalid"))
        self.assertEqual(o["links"][0]["carrier_down_delta"],3)
        self.assertTrue(o["links"][0]["speed_changed"])
    def test_tls(self):
        o=contract(self,"tls-resumption-observations",lambda d:d["handshakes"][0].update(resumption_attempted=False))
        self.assertEqual(o["counts"]["resumed_success"],1)
        self.assertEqual(o["resumed_share_of_known_successful_resumption_attempts_percent"],"50.000000")
    def test_peer(self):
        o=contract(self,"explicit-veth-peer-accounting",lambda d:d["pairs"].append(dict(d["pairs"][0])))
        self.assertEqual(o["peer_pairs"][0]["first_to_second_accounting_difference"],10)
        self.assertEqual(o["peer_pairs"][0]["second_to_first_accounting_difference"],20)
if __name__=="__main__":unittest.main()
