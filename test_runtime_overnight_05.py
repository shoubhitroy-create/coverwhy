"""Ten native-text subset controls and actual source invocation checks."""
import unittest
from coverwhy_runtime_diagnostics.core import analyze
from runtime_overnight_test_helpers import fixture,contract

class KernelDetail(unittest.TestCase):
    def test_irq(self):
        o=contract(self,"interrupt-cpu-concentration",lambda d:d["after"].update(interrupts="CPU0 CPU1\n10: 100\n"))
        self.assertEqual(o["interrupts"][0]["largest_cpu_share_percent"],"90.000000")
        d=fixture("interrupt-cpu-concentration");d["data"]["after"]["interrupts"]=d["data"]["after"]["interrupts"].replace("CPU0 CPU1","CPU1 CPU0")
        self.assertIsNone(analyze(d)["observations"]["interrupts"][0]["recorded_delta_count"])

    def test_tcp(self):
        o=contract(self,"tcp-retransmission-observations",lambda d:d["after"].update(snmp="Tcp: OutSegs\nTcp: 2\n"))
        self.assertEqual(o["retransmitted_per_recorded_out_segment_percent"],"10.000000")

    def test_listener(self):
        o=contract(self,"tcp-listen-queue-events",lambda d:d["after"].update(netstat="TcpExt: ListenDrops\nTcpExt: 3\n"))
        self.assertEqual(o["counter_deltas"]["ListenOverflows"],7)
        self.assertEqual(o["counter_deltas"]["ListenDrops"],7)

    def test_sockstat(self):
        o=contract(self,"tcp-socket-state-accounting",lambda d:d.update(page_size_bytes=3000))
        self.assertEqual(o["observed_gauge_changes"]["tw"],25)
        self.assertEqual(o["socket_memory_after_bytes"],30*4096)

    def test_slab(self):
        o=contract(self,"kernel-slab-object-capacity",lambda d:d["after"].update(slabinfo=d["after"]["slabinfo"].replace("64 256","300 256")))
        self.assertEqual(o["slab_caches"][0]["backing_byte_change"],3*4096)
        self.assertEqual(o["slab_caches"][0]["after_inactive_object_slots"],192)

    def test_buddy(self):
        o=contract(self,"buddy-high-order-availability",lambda d:d.update(requested_order=100))
        r=o["zones"][0]
        self.assertGreater(r["after"]["free_bytes"],r["before"]["free_bytes"])
        self.assertEqual(r["after"]["reported_blocks_at_or_above_order"],0)
        self.assertEqual(r["before"]["reported_blocks_at_or_above_order"],9)

    def test_numa(self):
        o=contract(self,"numa-allocation-locality",lambda d:d["after"]["nodes"][0].update(numastat="numa_hit 1"))
        self.assertEqual(o["nodes"][0]["other_node_share_percent"],"50.000000")

    def test_cgroup_io(self):
        o=contract(self,"cgroup-io-limit-observations",lambda d:d["after"].update(io_max="8:0 rbps=1\n"))
        r=o["devices"][0]
        self.assertIs(r["observed_rate_above_finite_limit"]["rbps"],True)
        self.assertIs(r["observed_rate_above_finite_limit"]["riops"],False)
        self.assertIsNone(r["observed_rate_above_finite_limit"]["wbps"])

    def test_process_cpu(self):
        o=contract(self,"process-self-child-cpu",lambda d:d["after"].update(stat="11 (name) S"))
        self.assertEqual(o["self_cpu_milliseconds"],"500.000000")
        self.assertEqual(o["waited_children_cpu_milliseconds"],"150.000000")
        self.assertEqual(o["self_average_cpu_cores"],"0.500000")
        d=fixture("process-self-child-cpu");d["data"]["after"]["stat"]=d["data"]["after"]["stat"].replace(" 100\n"," 200\n")
        self.assertIsNone(analyze(d)["observations"]["self_cpu_milliseconds"])

    def test_process_io(self):
        o=contract(self,"process-logical-storage-io",lambda d:d["after"].update(io=d["after"]["io"]+"rchar: 1\n"))
        self.assertEqual(o["storage_read_to_logical_read_percent"],"10.000000")
        self.assertEqual(o["logical_read_bytes_per_syscall"],"100.000000")

if __name__=="__main__":unittest.main()
