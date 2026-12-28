"""CLI and independent semantic controls for ten later-wave evidence tasks."""
from __future__ import annotations

import copy
import itertools
import json
import math
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

from coverwhy_test_quality_later import mathematical, visual
from coverwhy_test_quality_later.core import InputError, Report

ROOT = Path(__file__).resolve().parent
EX = ROOT / "examples/test-quality-later"


def fixture(name: str, variant: str = "supported"):
    return json.loads((EX / f"{name}-{variant}.json").read_text())


def invoke(*args: str):
    return subprocess.run([sys.executable, "-B", "-m", "coverwhy_test_quality_later", *args],
                          cwd=ROOT, capture_output=True, text=True, timeout=30)


def chunk(tag: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body) & 0xffffffff)


def png(width: int, height: int, packed: bytes, *, color: int = 2, extras: bytes = b"", compressed: bytes | None = None) -> bytes:
    return (visual.PNG + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, color, 0, 0, 0)) + extras
            + chunk(b"IDAT", zlib.compress(packed) if compressed is None else compressed) + chunk(b"IEND", b""))


class LaterQuality(unittest.TestCase):
    def call(self, name: str, data: dict, expected_rc: int = 0):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "private-evidence-canary.json"
            p.write_text(json.dumps(data))
            proc = invoke(name, str(p), "--json")
            self.assertEqual(proc.returncode, expected_rc, proc.stderr)
            self.assertNotIn("private-", proc.stdout + proc.stderr)
            return json.loads(proc.stdout) if expected_rc == 0 else None

    def native(self, name: str, source: str, *, complete: bool = True):
        p = invoke(name, str(EX / source), "--json", *( ["--complete"] if complete else []))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("private-", p.stdout + p.stderr)
        self.assertNotIn("private_sample", p.stdout + p.stderr)
        self.assertNotIn("0x1", p.stdout + p.stderr)
        return json.loads(p.stdout)

    def test_all_json_positive_adverse_actual_cli(self):
        expected = {"geometry-constraints": 2, "layout-shift-sources": 1, "approx-assertion": 2,
                    "decision-influence": 2, "register-history": 1, "transaction-conflict-schedule": 1}
        for name, reviews in expected.items():
            with self.subTest(name=name):
                supported = self.call(name, fixture(name))
                self.assertEqual(supported["status"], "observations_only")
                adverse = self.call(name, fixture(name, "finding"))
                self.assertEqual(adverse["review_count"], reviews)
                for field in ("same_scope", "complete"):
                    partial = fixture(name)
                    partial[field] = False
                    self.assertEqual(self.call(name, partial)["status"], "needs_evidence")
                bad = fixture(name)
                bad["data"]["private-unused"] = "private-value"
                self.call(name, bad, 2)
                plain = invoke(name, str(EX / (name + "-supported.json")))
                self.assertEqual(plain.returncode, 0)
                self.assertIn("observations_only", plain.stdout)
                self.assertIn("advisory only", plain.stdout)

    def test_screenshot_native_png_and_scope(self):
        base, changed, equal = (str(EX / f"pixels-{n}.png") for n in ("base", "changed", "equal-rgba"))
        def run(candidate: str, same: bool):
            p = invoke("screenshot-diff", base, candidate, "--json", *(["--same-scope"] if same else []))
            self.assertEqual(p.returncode, 0, p.stderr)
            return json.loads(p.stdout)
        a = run(changed, True)
        self.assertEqual(a["metrics"]["changed_pixels"], 2)
        self.assertEqual(a["metrics"]["changed_bounding_box_xyxy_exclusive"], [2, 1, 6, 5])
        self.assertEqual(a["metrics"]["maximum_sample_delta"], 6)
        self.assertEqual(a["metrics"]["total_comparable_pixels"], 48)
        self.assertEqual(run(equal, True)["metrics"]["changed_pixels"], 0)
        self.assertIsNone(run(changed, False)["metrics"]["changed_pixels"])
        plain = invoke("screenshot-diff", base, changed, "--same-scope")
        self.assertIn("Changed pixel samples: 2", plain.stdout)

    def test_apng_is_not_a_static_screenshot(self):
        # Real two-frame Pillow-produced APNGs: identical first, different
        # second frame. The static comparator must reject both, not say equal.
        for name in ("animation-base.png", "animation-changed.png"):
            with self.assertRaises(InputError):
                visual.decode_png((EX / name).read_bytes())
        proc = invoke("screenshot-diff", str(EX / "animation-base.png"),
                      str(EX / "animation-changed.png"), "--same-scope", "--json")
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")

    def test_png_filters_and_bad_chunks(self):
        # Independently calculate filters for two 2x1 RGB rows.
        a, b = bytes([10, 20, 30, 15, 25, 35]), bytes([19, 29, 39, 22, 32, 42])
        for kind in range(5):
            packed = b"\x00" + a + bytes([kind])
            def predictor(i, kind=kind):
                left = b[i-3] if i >= 3 else 0
                up = a[i]
                upperleft = a[i-3] if i >= 3 else 0
                q = left + up - upperleft
                paeth = min((left, up, upperleft), key=lambda candidate, q=q: abs(q-candidate))
                return (0, left, up, (left+up)//2, paeth)[kind]
            packed += bytes((v - predictor(i)) & 255 for i,v in enumerate(b))
            self.assertEqual(visual.decode_png(png(2, 2, packed)), (2, 2, 3, a+b))
        good = png(1, 1, b"\0\1\2\3")
        bad = [good[:-1], good + b"trailing", png(5000, 5000, b""), png(1, 1, b"\0"*100000),
               png(1, 1, b"\5\0\0\0"), png(1, 1, b"\0\1\2\3", extras=chunk(b"PLTE", b"\0\0\0")),
               png(1, 1, b"", compressed=zlib.compress(b"\0\1\2\3")+zlib.compress(b"\0\0\0\0"))]
        corrupted = bytearray(good);corrupted[-1] ^= 1;bad.append(bytes(corrupted))
        for blob in bad:
            with self.assertRaises(InputError):visual.decode_png(blob)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "private-bad.png";p.write_bytes(bad[2]);proc = invoke("screenshot-diff", str(EX / "pixels-base.png"), str(p), "--same-scope", "--json")
            self.assertEqual(proc.returncode, 2);self.assertNotIn("private-bad", proc.stderr)
            p.write_bytes(good);proc = invoke("screenshot-diff", str(EX / "pixels-base.png"), str(p), "--same-scope", "--json")
            self.assertEqual(json.loads(proc.stdout)["status"], "needs_evidence")

    def test_native_asan_lifetime_and_incomplete(self):
        o = self.native("invalid-memory-access-evidence", "asan-native-redacted.txt")
        a = o["metrics"]["records"][0]
        self.assertTrue(a["supported_structure_complete"] and a["free_section_observed"] and a["allocation_section_observed"])
        self.assertEqual((a["reported_category"], a["access_kind"], a["access_size_bytes"]), ("heap_use_after_free", "read", 4))
        self.assertEqual(self.native("invalid-memory-access-evidence", "no-sanitizer-evidence.txt")["status"], "needs_evidence")
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"asansample.txt";p.write_text("==5==ERROR: AddressSanitizer: heap-use-after-free on address 0x1\nREAD of size 0 at 0x1\n")
            out = json.loads(invoke("invalid-memory-access-evidence",str(p),"--complete","--json").stdout)
            self.assertFalse(out["metrics"]["records"][0]["supported_structure_complete"])
            self.assertGreater(out["uncertainty_count"],0)

    def test_native_race_and_synthetic_go(self):
        for source, expected in (("tsan-native-redacted.txt",("write","write")),("go-race-synthetic.txt",("write","read"))):
            o = self.native("data-race-evidence",source)
            row = o["metrics"]["records"][0]
            self.assertTrue(row["conflicting_access_categories_observed"])
            self.assertEqual((row["current_access_kind"],row["previous_access_kind"]),expected)
        self.assertEqual(self.native("data-race-evidence","no-sanitizer-evidence.txt")["status"],"needs_evidence")
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"race.txt";p.write_text("WARNING: DATA RACE\n")
            self.assertEqual(json.loads(invoke("data-race-evidence",str(p),"--complete","--json").stdout)["status"],"needs_evidence")
            p.write_text("==================\nWARNING: DATA RACE\nRead at 0x1 by goroutine 2:\nPrevious read at 0x1 by goroutine 1:\n==================\n")
            self.assertFalse(json.loads(invoke("data-race-evidence",str(p),"--complete","--json").stdout)["metrics"]["records"][0]["conflicting_access_categories_observed"])

    def test_lsan_accounting_no_false_clear(self):
        o = self.native("leak-accounting-evidence","lsan-synthetic.txt")
        a = o["metrics"]["records"][0]
        self.assertEqual((a["reconciled_leaked_bytes"],a["reconciled_leaked_objects"]),(128,3))
        self.assertEqual((a["listed_direct_bytes"],a["listed_indirect_bytes"]),(96,32))
        self.assertEqual(self.native("leak-accounting-evidence","no-sanitizer-evidence.txt")["status"],"needs_evidence")
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"leak.txt";p.write_text((EX/"lsan-synthetic.txt").read_text().replace("128 byte(s) leaked","129 byte(s) leaked"))
            o=json.loads(invoke("leak-accounting-evidence",str(p),"--complete","--json").stdout);self.assertIsNone(o["metrics"]["records"][0]["reconciled_leaked_bytes"])
            self.assertGreater(o["uncertainty_count"],0)
            p.write_text((EX/"lsan-synthetic.txt").read_text().replace("96 byte(s)","9999999999999999 byte(s)"))
            self.assertEqual(invoke("leak-accounting-evidence",str(p),"--complete","--json").returncode,2)

    def test_geometry_scope_and_layout_duplicate_sources(self):
        a=fixture("geometry-constraints","finding");a["same_scope"]=False
        o=self.call("geometry-constraints",a);self.assertEqual(o["review_count"],0)
        a=fixture("geometry-constraints");a["data"]["inside_constraints"][0][0]="private-absent";self.assertEqual(self.call("geometry-constraints",a)["status"],"needs_evidence")
        b=fixture("layout-shift-sources","finding");o=self.call("layout-shift-sources",b)
        self.assertEqual(o["metrics"]["non_recent_input_listed_shift_value_sum_millionths"],70000)
        self.assertEqual(sum(row["associated_entry_value_sum_millionths"] for row in o["metrics"]["source_slots"]),90000)
        self.assertEqual(o["metrics"]["recent_input_entries_excluded"],1)
        b["same_scope"]=False;self.assertIsNone(self.call("layout-shift-sources",b)["metrics"]["source_slots"])
        b["data"]["entries"][0]["sources"].append(copy.deepcopy(b["data"]["entries"][0]["sources"][0]));self.call("layout-shift-sources",b,2)

    def test_binary64_boundaries(self):
        examples=(0.0,-0.0,math.ldexp(1.0,-1074),1.0,-1.0,float.fromhex('0x1.fffffffffffffp+1023'))
        for x in examples:self.assertEqual(mathematical.binary64(x.hex()),x)
        self.assertEqual(mathematical._rank(-0.0),mathematical._rank(0.0))
        self.assertEqual(mathematical._rank(math.ldexp(1.0,-1074))-mathematical._rank(-math.ldexp(1.0,-1074)),2)
        d=fixture("approx-assertion");row=d["data"]["receipts"][0];row.update(expected_hex="nan",actual_hex="nan",declared_rule="finite_ulp");o=self.call("approx-assertion",d);self.assertIsNone(o["metrics"]["records"][0]["selected_rule_satisfied"])
        row.update(expected_hex="inf",actual_hex="inf",declared_rule="exact_abs_relative");self.assertTrue(self.call("approx-assertion",d)["metrics"]["records"][0]["selected_rule_satisfied"])
        row.update(expected_hex="0x1.1000000000000000000000p+999999");self.call("approx-assertion",d,2)

    def test_decision_pairs_and_ambiguous_vector(self):
        d=fixture("decision-influence");o=self.call("decision-influence",d);self.assertEqual(o["metrics"]["conditions_with_observed_unique_cause_pair"],2)
        self.assertEqual([v["observed_unique_cause_pair_count"] for v in o["metrics"]["condition_slots"]],[1,1])
        d["data"]["observations"].append({"conditions":[True,True],"decision":False});o=self.call("decision-influence",d)
        self.assertEqual(o["review_count"],0);self.assertEqual(o["metrics"]["conflicting_decisions_for_same_literal_vector"],1)

    def test_register_search_against_independent_permutations(self):
        rng=random.Random(26)
        for _ in range(80):
            rows=[]
            for i in range(5):
                a=rng.randrange(5);rows.append({"id":str(i),"kind":rng.choice(["read","write"]),"start":a,"end":a+rng.randrange(4),"value":rng.choice(["a","b"])})
            def valid(order, rows=rows):
                ranks={i:p for p,i in enumerate(order)}
                if any(ranks[i]>ranks[j] for i,a in enumerate(rows) for j,b in enumerate(rows) if a["end"]<b["start"]):return False
                value="a"
                for i in order:
                    a=rows[i]
                    if a["kind"]=="read" and a["value"]!=value:return False
                    if a["kind"]=="write":value=a["value"]
                return True
            possible=any(valid(p) for p in itertools.permutations(range(len(rows))))
            r=Report("register-history",True,True);mathematical.register_history({"initial_value":"a","operations":rows},r)
            witness=r.metrics["witness_operation_slots"]
            self.assertEqual(witness is not None,possible)
            if witness is not None:self.assertTrue(valid([i-1 for i in witness]))
        d=fixture("register-history","finding");d["data"]["operations"][0]["end"]=None;self.assertEqual(self.call("register-history",d)["status"],"needs_evidence")

    def test_conflict_graph_read_read_and_write_cycles(self):
        d=fixture("transaction-conflict-schedule","finding");o=self.call("transaction-conflict-schedule",d);self.assertEqual(o["metrics"]["directed_conflict_edges"],2)
        self.assertEqual(o["metrics"]["bounded_model_result"],"conflict_graph_contains_cycle")
        for row in d["data"]["operations"]:row["kind"]="read"
        o=self.call("transaction-conflict-schedule",d);self.assertEqual(o["metrics"]["directed_conflict_edges"],0)
        self.assertEqual(o["metrics"]["one_serial_order_slots"],[1,2])

    def test_input_boundary_and_malformed_json(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"safe.json";p.write_text('{"schema":"one","schema":"two"}')
            q=invoke("decision-influence",str(p),"--json");self.assertEqual(q.returncode,2);self.assertNotIn(str(p),q.stderr)
            other=Path(d)/"linked.json"
            try:other.symlink_to(p)
            except OSError:return
            self.assertEqual(invoke("decision-influence",str(other),"--json").returncode,2)
        q=invoke("private-workflow-canary","private-path-canary");self.assertEqual(q.returncode,2);self.assertNotIn("private-",q.stderr)

if __name__=="__main__":unittest.main()
