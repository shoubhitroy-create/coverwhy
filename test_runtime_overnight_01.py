"""Actual source-entry and independent arithmetic/unknown controls for batch 1."""
from __future__ import annotations
import copy
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from coverwhy_runtime_diagnostics.core import analyze, catalog, InputError, parse_json, read_saved, main

ROOT=Path(__file__).resolve().parent
EXAMPLES=ROOT/"examples/runtime-diagnostics"
BATCH=("cgroup-cpu-throttling","cgroup-memory-events","linux-pressure-stall",
       "linux-disk-activity","linux-network-interface-errors","process-fd-pressure",
       "linux-memory-headroom","linux-vm-reclaim-paging","linux-cpu-tick-mix",
       "filesystem-block-inode-pressure")

def evidence(name):
    return json.loads((EXAMPLES/(name+".json")).read_text(encoding="utf-8"))

def run(name,path):
    return subprocess.run([sys.executable,"-B","-m","coverwhy_runtime_diagnostics",name,str(path)],cwd=ROOT,
                          text=True,capture_output=True,timeout=20)

class NativeResources(unittest.TestCase):
    def observations(self,name):
        r=analyze(evidence(name));self.assertEqual(r["evidence_status"],"listed_observations")
        return r["observations"]

    def test_cpu_throttle(self):
        o=self.observations(BATCH[0])
        self.assertEqual((o["throttled_period_percent"],o["average_cpu_cores_used"],o["quota_cpu_cores"]),
                         ("60.000000","0.450000","0.500000"))
        self.assertEqual(o["observed_deltas"]["throttled_usec"],59000)
        d=evidence(BATCH[0]);d["data"]["after"]["cpu_max"]="max 100000"
        r=analyze(d);self.assertEqual(r["evidence_status"],"inconclusive")
        self.assertIsNone(r["observations"]["throttled_period_percent"])

    def test_memory_events(self):
        o=self.observations(BATCH[1]);self.assertEqual(o["current_bytes_before"],o["current_bytes_after"])
        self.assertEqual(o["event_deltas"]["high"],22);self.assertEqual(o["event_deltas"]["oom_kill"],1)
        self.assertEqual(o["headroom_to_max_after_bytes"],100)
        d=evidence(BATCH[1]);d["data"]["after"]["memory_events"]=d["data"]["before"]["memory_events"].replace("high 1","high 0")
        self.assertIsNone(analyze(d)["observations"]["event_deltas"]["high"])

    def test_psi(self):
        o=self.observations(BATCH[2]);p={r["resource_pressure"]:r for r in o["pressure"]}
        self.assertEqual(p["memory_some"]["stall_percent"],"30.000000")
        self.assertEqual(p["memory_full"]["stall_percent"],"20.000000")
        d=evidence(BATCH[2]);d["data"]["after"]["memory"]=d["data"]["after"]["memory"].replace("total=201000","total=901000")
        r=analyze(d);self.assertEqual(r["evidence_status"],"inconclusive")
        self.assertIsNone(next(x for x in r["observations"]["pressure"] if x["resource_pressure"]=="memory_some")["stall_percent"])

    def test_disk_activity(self):
        r=self.observations(BATCH[3])["devices"][0]
        self.assertEqual((r["read_ops"],r["read_bytes"],r["mean_read_ms_per_completed"],r["write_bytes"]),
                         (5,40*512,"4.000000",20*512))
        self.assertEqual((r["io_busy_percent"],r["weighted_io_ms"],r["in_flight_after"]),("5.000000",180,2))
        d=evidence(BATCH[3]);d["data"]["after"]["diskstats"]=d["data"]["after"]["diskstats"].replace("8 0","8 1")
        self.assertEqual(analyze(d)["evidence_status"],"inconclusive")

    def test_network_interface(self):
        r=self.observations(BATCH[4])["interfaces"][0]
        self.assertEqual((r["deltas"]["receive_drops"],r["deltas"]["transmit_drops"]), (2,1))
        self.assertEqual(r["receive_drop_to_observed_packet_percent"],"20.000000")
        d=evidence(BATCH[4]);d["data"]["after"]["net_dev"]=d["data"]["before"]["net_dev"].replace("100 10","90 9")
        self.assertIsNone(analyze(d)["observations"]["interfaces"][0]["deltas"]["receive_bytes"])

    def test_fd(self):
        o=self.observations(BATCH[5]);self.assertEqual(o["observed_open_change"],200)
        self.assertEqual(o["after_headroom_to_soft"],24)
        d=evidence(BATCH[5]);d["data"]["after"]["open_fd_count"]=None
        self.assertEqual(analyze(d)["evidence_status"],"inconclusive")

    def test_host_memory(self):
        o=self.observations(BATCH[6]);self.assertEqual(o["available_byte_change"],-8000*1024)
        self.assertEqual(o["swap_used_byte_change"],500*1024)
        self.assertEqual(o["after"]["available_percent"],"10.000000")
        d=evidence(BATCH[6]);d["data"]["after"]["meminfo"]=d["data"]["after"]["meminfo"].replace("10000 kB","12000 kB")
        self.assertIsNone(analyze(d)["observations"]["available_byte_change"])

    def test_vm_paging(self):
        o=self.observations(BATCH[7]);self.assertEqual(o["swap_in_observed_bytes"],30*4096)
        self.assertEqual(o["reclaim_scan_pages"],200);self.assertEqual(o["steal_to_scan_percent"],"50.000000")
        self.assertEqual(o["event_deltas"]["pgmajfault"],30)
        d=evidence(BATCH[7]);d["data"]["page_size_bytes"]=3000
        with self.assertRaises(InputError):analyze(d)

    def test_cpu_mix_guest_not_double_counted(self):
        o=self.observations(BATCH[8]);r=next(x for x in o["cpus"] if x["aggregate"])
        self.assertEqual(r["total_ticks"],100)
        self.assertEqual(r["user_non_guest_percent"],"40.000000")
        self.assertEqual(r["guest_percent"],"10.000000")
        self.assertEqual(r["iowait_percent"],"5.000000")

    def test_filesystem_headroom(self):
        o=self.observations(BATCH[9]);r=o["filesystems"][0]
        self.assertEqual(r["available_inode_change"],-74)
        self.assertEqual(r["after"]["caller_available_inodes"],1)
        self.assertEqual(r["after"]["caller_available_bytes"],350*4096)
        self.assertEqual(r["after"]["free_not_available_bytes"],50*4096)

    def test_entrypoints_privacy_and_partial(self):
        self.assertTrue(set(BATCH)<={x["workflow"] for x in catalog()})
        for name in BATCH:
            with self.subTest(workflow=name):
                original=evidence(name)
                p=run(name,EXAMPLES/(name+".json"))
                self.assertEqual(p.returncode,0,p.stderr)
                self.assertEqual(json.loads(p.stdout),analyze(original))
                self.assertNotIn("private-",p.stdout)
                partial=copy.deepcopy(original);partial["complete"]=False
                self.assertEqual(analyze(partial)["evidence_status"],"inconclusive")
                partial["complete"]=True;partial["same_scope"]=False
                self.assertEqual(analyze(partial)["evidence_status"],"inconclusive")

    def test_each_workflow_rejects_invalid_evidence_in_actual_cli(self):
        mutators={
            BATCH[0]:lambda d:d["after"].update(cpu_stat=d["after"]["cpu_stat"]+"nr_periods 20\n"),
            BATCH[1]:lambda d:d["after"].update(memory_events="oom_kill 1"),
            BATCH[2]:lambda d:d["after"].update(memory="some avg10=999 avg60=0 avg300=0 total=1"),
            BATCH[3]:lambda d:d["after"].update(diskstats=d["after"]["diskstats"]*2),
            BATCH[4]:lambda d:d["after"].update(net_dev="private-canary: 1 2 3"),
            BATCH[5]:lambda d:d["after"].update(soft_limit=4000),
            BATCH[6]:lambda d:d["after"].update(meminfo=d["after"]["meminfo"].replace("1000 kB\nSwapTotal","20000 kB\nSwapTotal")),
            BATCH[7]:lambda d:d.update(page_size_bytes=3000),
            BATCH[8]:lambda d:d["after"].update(proc_stat="cpu 1 2 3"),
            BATCH[9]:lambda d:d["after"]["filesystems"][0].update(inodes_available=999),
        }
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"private-path-canary.json"
            for name,mut in mutators.items():
                with self.subTest(workflow=name):
                    d=evidence(name);mut(d["data"])
                    with self.assertRaises(InputError):analyze(d)
                    path.write_text(json.dumps(d),encoding="utf-8")
                    p=run(name,path)
                    self.assertEqual(p.returncode,2,p.stdout)
                    self.assertEqual(p.stdout,"")
                    self.assertNotIn("private-",p.stderr)

    def test_boundary_strict(self):
        for raw in (b'{"x":1,"x":2}',b'{"x":NaN}',b'{"x":1.0}',b'{"x":9007199254740992}',
                    b'['*25+b']'*25,b'{' , b'\xff'):
            with self.subTest(raw=raw[:40]),self.assertRaises(InputError):parse_json(raw)
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp);p=d/"file";p.write_bytes(b"{}")
            self.assertEqual(read_saved(str(p)),b"{}")
            try:(d/"link").symlink_to(p)
            except OSError:return
            with self.assertRaises(InputError):read_saved(str(d/"link"))

    def test_output_error_not_misreported(self):
        out=mock.Mock(spec=io.TextIOBase);out.isatty.return_value=False;out.fileno.return_value=1;out.encoding='utf-8'
        out.write.side_effect=OSError(28,"private-canary")
        # Quarantine mocked stdout without touching process descriptors.
        with mock.patch("sys.stdout",out),mock.patch("coverwhy_evidence_io.discard_failed_stdout"),mock.patch("sys.stderr",io.StringIO()) as err:
            self.assertEqual(main(["catalog"]),2)
            self.assertNotIn("private-canary",err.getvalue())

if __name__=="__main__":unittest.main()
