"""Explicit CLI correctness/uncertainty/privacy tests for saved event witnesses."""
from __future__ import annotations

import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from typing import Any

ROOT = Path(__file__).parent
EXAMPLES = ROOT/"examples"/"native-runtime-events"
CANARY = b"PRIVATE_CANARY"


def event(wd: int, mask: int, cookie: int, name: bytes = b"", order: str = "<") -> bytes:
    data = name+b"\0" if name else b""
    data += b"\0"*((-len(data))%16)
    return struct.pack(order+"iIII", wd,mask,cookie,len(data))+data


class NativeEventsCLI(unittest.TestCase):
    def setUp(self) -> None:
        t = tempfile.TemporaryDirectory(prefix="runtime-events-test-")
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)

    def write(self, value: bytes, name: str = "PRIVATE_CANARY_input") -> Path:
        path=self.root/name
        path.write_bytes(value)
        return path

    def cli(self, route: str, evidence: Path, *args: str, rc: int = 0) -> dict[str, Any]:
        p = subprocess.run([sys.executable,"-B","-m","coverwhy_native_runtime_events",
                            route,str(evidence),*args],cwd=ROOT,capture_output=True,timeout=10)
        self.assertEqual(p.returncode,rc,(p.stdout[:300],p.stderr[:300]))
        self.assertNotIn(CANARY,p.stdout+p.stderr)
        self.assertNotIn(b"Traceback",p.stdout+p.stderr)
        if rc:
            self.assertEqual(p.stdout,b"")
            return {}
        report=json.loads(p.stdout)
        self.assertIs(report["advisory_only"],True)
        self.assertEqual(report["workflow"],route)
        return report

    def test_inotify_stream(self) -> None:
        route="native-inotify-event-stream"
        flags=("--byte-order","little","--complete-stream")
        a=event(2,0x40,23,b"PRIVATE_CANARY_old")
        b=event(3,0x80,23,b"PRIVATE_CANARY_new")
        overflow=event(-1,0x4000,0)
        r=self.cli(route,self.write(a+b),*flags)
        self.assertEqual(r["evidence"],"observed")
        self.assertEqual(r["exact_ordered_single_from_to_cookie_groups"],1)
        r=self.cli(route,EXAMPLES/"inotify-le.bin",*flags)
        self.assertEqual(r["evidence"],"inconclusive")
        self.assertTrue(r["capture_has_observed_overflow"])
        self.assertEqual(r["exact_ordered_single_from_to_cookie_groups"],1)
        r=self.cli(route,self.write(a+overflow+b),*flags)
        self.assertEqual(r["exact_ordered_single_from_to_cookie_groups"],0)
        self.assertEqual(r["cookie_groups_with_only_one_observed_move_record"],2)
        r=self.cli(route,self.write(b+a),*flags)
        self.assertEqual(r["ambiguous_or_reversed_cookie_groups"],1)
        self.assertEqual(r["evidence"],"inconclusive")
        r=self.cli(route,self.write(a+a+b),*flags)
        self.assertEqual(r["ambiguous_or_reversed_cookie_groups"],1)
        r=self.cli(route,self.write(a+b),"--byte-order","little")
        self.assertIsNone(r["exact_ordered_single_from_to_cookie_groups"])
        self.assertEqual(r["evidence"],"inconclusive")
        r=self.cli(route,self.write(a+event(3,0x10000000,23)+b),*flags)
        self.assertIsNone(r["exact_ordered_single_from_to_cookie_groups"])
        self.assertEqual(r["unsupported_mask_records"],1)
        self.assertEqual(r["ambiguous_or_reversed_cookie_groups"],1)
        r=self.cli(route,self.write(event(2,0x8000,0)),*flags)
        self.assertEqual(r["observed_event_bit_record_counts"]["ignored_watch"],1)
        r=self.cli(route,self.write(event(2,0x40,23,b"a",">")+event(3,0x80,23,b"b",">")),
                   "--byte-order","big","--complete-stream")
        self.assertEqual(r["exact_ordered_single_from_to_cookie_groups"],1)
        r=self.cli(route,self.write(event(2,0x40000100,0,b"PRIVATE_CANARY_dir")),*flags)
        self.assertEqual(r["observed_event_bit_record_counts"],{"create":1,"directory":1})
        for raw in (a[:-1],event(2,0x4000,0),event(2,0x40000000,0),event(2,0xC0,5),event(2,0x100,5),struct.pack("<iIII",2,1,0,4)+b"x\0y\0"):
            self.cli(route,self.write(raw),*flags,rc=2)

    def test_terminal_group(self) -> None:
        route="native-terminal-job-control"
        r=self.cli(route,EXAMPLES/"tasks.txt")
        self.assertEqual(r["evidence"],"observed")
        self.assertEqual(r["terminal_group_record_counts"]["foreground_group_recorded"],1)
        self.assertEqual(r["terminal_group_record_counts"]["background_group_recorded"],1)
        self.assertEqual(r["terminal_group_record_counts"]["no_controlling_terminal_reported"],1)
        r=self.cli(route,self.write(b"2 (PRIVATE_CANARY) S 1 2 2 0 2\n"))
        self.assertEqual(r["evidence"],"inconclusive")
        r=self.cli(route,self.write(b"2 (PRIVATE_CANARY) S 1 2 2 123 -1\n"))
        self.assertEqual(r["evidence"],"inconclusive")
        r=self.cli(route,self.write(b"2 (PRIVATE_CANARY name with ) inside) S 1 2 2 -2147483648 2\n"))
        self.assertEqual(r["terminal_group_record_counts"]["foreground_group_recorded"],1)
        for raw in (b"2 (PRIVATE_CANARY) S 1 2 2 0\n",b"2 (PRIVATE_CANARY) S 1 2 2 0 -1 XYZ\n",
                    b"2 (PRIVATE_CANARY) S 1 2 2 0 -1\n2 (PRIVATE_CANARY) S 1 2 2 0 -1\n",
                    b"2 (PRIVATE_CANARY) S 1 2 2 2147483648 2\n"):
            self.cli(route,self.write(raw),rc=2)

    def test_argv_boundaries(self) -> None:
        route="native-argv-boundary-contract"
        flags=("--expected-json",str(EXAMPLES/"expected.json"),"--complete-cmdline")
        r=self.cli(route,EXAMPLES/"cmdline.bin",*flags)
        self.assertFalse(r["exact_vector_match"])
        self.assertTrue(r["middle_observed_tokens_one_space_join_equals_expected_single"])
        self.assertEqual(r["net_observed_argument_count_excess"],1)
        self.assertEqual(r["observed_complete_empty_argument_records"],1)
        r=self.cli(route,self.write(b"PRIVATE_CANARY_program\0alpha beta\0\0"),*flags)
        self.assertTrue(r["exact_vector_match"])
        r=self.cli(route,self.write(b"PRIVATE_CANARY_program\0\"alpha beta\"\0\0"),*flags)
        self.assertEqual(r["aligned_literal_quote_wrapper_observations"],1)
        r=self.cli(route,self.write(b"PRIVATE_CANARY_program\0alpha beta"),*flags)
        self.assertEqual(r["evidence"],"inconclusive")
        self.assertIsNone(r["exact_vector_match"])
        r=self.cli(route,EXAMPLES/"cmdline.bin","--expected-json",str(EXAMPLES/"expected.json"))
        self.assertIsNone(r["mismatched_aligned_position_count"])
        r=self.cli(route,self.write(b""),*flags)
        self.assertIsNone(r["exact_vector_match"])
        self.cli(route,self.write(b"\0"*10001),*flags,rc=2)
        self.cli(route,self.write(b"x"*65537),*flags,rc=2)
        malformed=self.write(b'["PRIVATE_CANARY",null]',"expected")
        self.cli(route,EXAMPLES/"cmdline.bin","--expected-json",str(malformed),rc=2)
        malformed=self.write(b'["PRIVATE_CANARY\\u0000"]',"expected")
        self.cli(route,EXAMPLES/"cmdline.bin","--expected-json",str(malformed),rc=2)
        malformed=self.write(b'["\\ud800"]',"expected")
        self.cli(route,EXAMPLES/"cmdline.bin","--expected-json",str(malformed),rc=2)

    def test_closed_stdout(self) -> None:
        p=subprocess.Popen([sys.executable,"-B","-m","coverwhy_native_runtime_events",
                            "native-terminal-job-control",str(EXAMPLES/"tasks.txt")],
                           cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        assert p.stdout is not None and p.stderr is not None
        p.stdout.close()
        p.stdout=None
        self.assertEqual(p.wait(timeout=10),0)
        err=p.stderr.read()
        p.stderr.close()
        self.assertNotIn(b"Traceback",err)


if __name__=="__main__":
    unittest.main()
