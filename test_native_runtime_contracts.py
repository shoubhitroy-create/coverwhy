"""Source CLI controls for additional native receipt workflows."""
from __future__ import annotations

import json
import random
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from typing import Any

import coverwhy_native_runtime_contracts as contracts

ROOT = Path(__file__).parent
EXAMPLES = ROOT / "examples" / "native-runtime-contracts"
CANARY = b"PRIVATE_CANARY"


class NativeContractsCLI(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory(prefix="test-native-contracts-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def write(self, value: bytes, name: str = "PRIVATE_CANARY_evidence") -> Path:
        path = self.root / name
        path.write_bytes(value)
        return path

    def cli(self, route: str, evidence: Path, *args: str, rc: int = 0) -> dict[str, Any]:
        result = subprocess.run([sys.executable, "-B", "-m", "coverwhy_native_runtime_contracts",
                                 route, str(evidence), *args], cwd=ROOT, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, rc, (result.stdout[:400], result.stderr[:400]))
        self.assertNotIn(CANARY, result.stdout + result.stderr)
        self.assertNotIn(b"Traceback", result.stdout + result.stderr)
        if rc:
            self.assertEqual(result.stdout, b"")
            return {}
        report = json.loads(result.stdout)
        self.assertIs(report["advisory_only"], True)
        self.assertEqual(report["workflow"], route)
        self.assertIn(report["evidence"], {"observed", "inconclusive"})
        return report

    def test_fd_modes(self) -> None:
        route = "native-fd-mode-contract"
        raw = (EXAMPLES/"fdinfo.txt").read_bytes()
        r = self.cli(route, EXAMPLES/"fdinfo.txt", "--asm-generic-abi", "--access", "write_only",
                     "--append", "yes", "--nonblocking", "yes", "--close-on-exec", "yes")
        self.assertEqual(r["evidence"], "observed")
        self.assertEqual(r["mismatching_expectation_count"], 1)
        self.assertTrue(r["observed_settings"]["append"])
        self.assertFalse(r["observed_settings"]["nonblocking"])
        self.assertEqual(r["recorded_position_value"], 123)
        r = self.cli(route, EXAMPLES/"fdinfo.txt", "--asm-generic-abi", "--append", "yes", "--nonblocking", "no")
        self.assertEqual(r["mismatching_expectation_count"], 0)
        r = self.cli(route, EXAMPLES/"fdinfo.txt", "--append", "yes")
        self.assertEqual(r["evidence"], "inconclusive")
        self.assertIsNone(r["contract_rows"][0]["matches"])
        r = self.cli(route, self.write(b"pos: 0\n"), "--asm-generic-abi", "--append", "yes")
        self.assertEqual(r["evidence"], "inconclusive")
        self.assertIsNone(r["mismatching_expectation_count"])
        r = self.cli(route, self.write(b"flags: 010000000\n"), "--asm-generic-abi", "--access", "path_only")
        self.assertEqual(r["mismatching_expectation_count"], 0)
        r = self.cli(route, self.write(b"flags: 0\npos: 18446744073709551615\n"), "--asm-generic-abi", "--append", "no")
        self.assertEqual(r["recorded_position_value"], "18446744073709551615")
        self.cli(route, self.write(raw + b"flags: 0\n"), "--asm-generic-abi", "--append", "yes", rc=2)
        self.cli(route, self.write(raw.replace(b"02102001", b"98")), "--asm-generic-abi", "--append", "yes", rc=2)

    def test_epoll_interest(self) -> None:
        route = "native-epoll-interest-contract"
        raw = (EXAMPLES/"epoll.txt").read_bytes()
        args = ("--target-fd", "7", "--require", "read", "--require", "write")
        r = self.cli(route, EXAMPLES/"epoll.txt", *args, "--complete-epoll-capture")
        self.assertEqual(r["evidence"], "observed")
        self.assertEqual(r["mismatching_expectation_count"], 1)
        self.assertTrue(r["required_interest_rows"][0]["observed"])
        r = self.cli(route, EXAMPLES/"epoll.txt", "--target-fd", "7", "--require", "edge_triggered",
                     "--forbid", "one_shot", "--complete-epoll-capture")
        self.assertEqual(r["mismatching_expectation_count"], 0)
        r = self.cli(route, EXAMPLES/"epoll.txt", *args)
        self.assertIsNone(r["mismatching_expectation_count"])
        self.assertEqual(r["evidence"], "inconclusive")
        duplicate = raw + raw.splitlines()[-1] + b"\n"
        r = self.cli(route, self.write(duplicate), *args, "--complete-epoll-capture")
        self.assertEqual(r["matching_literal_target_records"], 2)
        self.assertEqual(r["evidence"], "inconclusive")
        self.assertIsNone(r["required_interest_rows"][0]["observed"])
        r = self.cli(route, EXAMPLES/"epoll.txt", "--target-fd", "8", "--require", "read", "--complete-epoll-capture")
        self.assertTrue(r["selected_target_spelling_absent"])
        self.assertIsNone(r["mismatching_expectation_count"])
        r = self.cli(route, self.write(raw + b"tfd: PRIVATE_CANARY malformed\n"), *args, "--complete-epoll-capture")
        self.assertEqual(r["unsupported_records"], 1)
        self.assertIsNone(r["mismatching_expectation_count"])
        self.cli(route, self.write(raw + b"flags: 0\n"), *args, rc=2)

    def test_namespace_membership(self) -> None:
        route = "native-namespace-membership"
        a, b = EXAMPLES/"namespaces-a.txt", EXAMPLES/"namespaces-b.txt"
        r = self.cli(route, a, str(b), "--same-boot-overlap")
        self.assertEqual(r["evidence"], "observed")
        self.assertEqual(r["same_recorded_namespace_kinds"], ["mnt", "pid_for_children"])
        self.assertEqual(r["different_recorded_namespace_kinds"], ["net"])
        r = self.cli(route, a, str(a), "--same-boot-overlap")
        self.assertEqual(r["different_recorded_namespace_kinds"], [])
        r = self.cli(route, a, str(b))
        self.assertIsNone(r["same_recorded_namespace_kinds"])
        self.assertIsNone(r["different_recorded_namespace_kinds"])
        self.assertEqual(r["evidence"], "inconclusive")
        r = self.cli(route, a, str(self.write(b"mnt\tmnt:[123456789]\n")), "--same-boot-overlap")
        self.assertEqual(r["evidence"], "inconclusive")
        self.assertEqual(r["only_in_first_kind_records"], ["net", "pid_for_children"])
        self.cli(route, a, str(self.write(b"mnt\tnet:[1]\n")), rc=2)
        self.cli(route, a, str(self.write(b"mnt\tmnt:[1]\nmnt\tmnt:[2]\n")), rc=2)
        self.cli(route, a, str(self.write(b"mnt\tmnt:[18446744073709551616]\n")), rc=2)

    def test_namespace_mapping(self) -> None:
        route = "native-namespace-id-range-translation"
        args = ("--map-kind", "uid", "--direction", "inside_to_recorded_outside")
        r = self.cli(route, EXAMPLES/"id-map.txt", *args, "--id", "999", "--id", "1000", "--complete-map")
        self.assertEqual([x["mapped_in_observed_records"] for x in r["query_rows"]], [True, False])
        self.assertNotIn("translated_id", r["query_rows"][0])
        r = self.cli(route, EXAMPLES/"id-map.txt", *args, "--id", "999", "--show-numeric-translation", "--complete-map")
        self.assertEqual(r["query_rows"][0]["translated_id"], 100999)
        r = self.cli(route, EXAMPLES/"id-map.txt", *args, "--id", "1000")
        self.assertIsNone(r["query_rows"][0]["mapped_in_observed_records"])
        r = self.cli(route, EXAMPLES/"id-map.txt", "--map-kind", "gid", "--direction", "recorded_outside_to_inside",
                     "--id", "102999", "--show-numeric-translation", "--complete-map")
        self.assertEqual(r["query_rows"][0]["translated_id"], 2999)
        r = self.cli(route, self.write(b"0 0 4294967295\n"), *args, "--id", "4294967294",
                     "--show-numeric-translation", "--complete-map")
        self.assertEqual(r["query_rows"][0]["translated_id"], 4294967294)
        self.cli(route, self.write(b"0 0 100\n50 200 100\n"), *args, "--id", "0", rc=2)
        self.cli(route, self.write(b"0 0 100\n200 50 100\n"), *args, "--id", "0", rc=2)
        self.cli(route, self.write(b"4294967294 0 2\n"), *args, "--id", "0", rc=2)
        self.cli(route, EXAMPLES/"id-map.txt", *args, "--id", "4294967295", rc=2)
        r = self.cli(route, self.write(b""), *args, "--id", "0", "--complete-map")
        self.assertFalse(r["query_rows"][0]["mapped_in_observed_records"])

    def test_sqlite_integrity(self) -> None:
        route = "native-sqlite-structural-integrity"
        args = ("--method", "integrity_check")
        r = self.cli(route, EXAMPLES/"sqlite-integrity.json", *args, "--complete-result")
        self.assertEqual(r["recorded_result_category"], "recorded_issue_rows")
        self.assertEqual(r["other_recorded_result_rows"], 1)
        ok = self.write(b'[{"integrity_check":"ok"}]')
        r = self.cli(route, ok, *args, "--complete-result")
        self.assertEqual(r["recorded_result_category"], "recorded_ok")
        r = self.cli(route, ok, *args)
        self.assertEqual(r["recorded_result_category"], "inconclusive")
        r = self.cli(route, self.write(b'[{"integrity_check":"ok"},{"integrity_check":"PRIVATE_CANARY_error"}]'), *args, "--complete-result")
        self.assertEqual(r["recorded_result_category"], "inconclusive")
        self.assertEqual(r["evidence"], "inconclusive")
        r = self.cli(route, self.write(b'[]'), *args, "--complete-result")
        self.assertEqual(r["evidence"], "inconclusive")
        self.cli(route, self.write(b'[{"integrity_check":false}]'), *args, rc=2)
        self.cli(route, self.write(b'[{"integrity_check":"ok","integrity_check":"PRIVATE_CANARY"}]'), *args, rc=2)
        self.cli(route, ok, "--method", "quick_check", rc=2)

    def test_chain_verification(self) -> None:
        route = "native-openssl-chain-verification"
        r = self.cli(route, EXAMPLES/"verify.txt", "--recorded-exit-code", "2", "--single-complete-verification")
        self.assertEqual(r["evidence"], "observed")
        self.assertEqual(r["result_category"], "recorded_verifier_error")
        self.assertEqual(r["chain_related_error_records"], 1)
        self.assertEqual(r["error_rows"][0]["recorded_error_code"], 20)
        success = self.write(b"/PRIVATE_CANARY_leaf.pem: OK\n")
        r = self.cli(route, success, "--recorded-exit-code", "0", "--single-complete-verification")
        self.assertEqual(r["result_category"], "recorded_ok")
        r = self.cli(route, success, "--recorded-exit-code", "0")
        self.assertEqual(r["evidence"], "inconclusive")
        r = self.cli(route, success, "--recorded-exit-code", "2", "--single-complete-verification")
        self.assertEqual(r["result_category"], "inconclusive")
        r = self.cli(route, self.write(success.read_bytes() + (EXAMPLES/"verify.txt").read_bytes()),
                     "--recorded-exit-code", "0", "--single-complete-verification")
        self.assertEqual(r["result_category"], "inconclusive")
        self.cli(route, self.write(b"error 0 at 0 depth lookup: PRIVATE_CANARY\n"),
                 "--recorded-exit-code", "2", rc=2)
        self.cli(route, success, "--recorded-exit-code", "256", rc=2)

    def test_mapping_exact_range_property(self) -> None:
        rng = random.Random(1729)
        for _ in range(100):
            forward: dict[int, int] = {}
            raw = []
            a, b = rng.randrange(5), rng.randrange(5)
            for _index in range(rng.randrange(1, 8)):
                count = rng.randrange(1, 8)
                raw.append(f"{a} {b} {count}")
                forward.update({a+i: b+i for i in range(count)})
                a += count + rng.randrange(1, 8)
                b += count + rng.randrange(1, 8)
            data = ("\n".join(reversed(raw))+"\n").encode()
            for direction, known in (("inside_to_recorded_outside", forward),
                                     ("recorded_outside_to_inside", {b:a for a,b in forward.items()})):
                selected = list(range(max(known)+2))[:100]
                report = contracts.namespace_map(data, "uid", direction, selected, True, True)
                for query in report["query_rows"]:
                    self.assertEqual(query["translated_id"], known.get(query["query_id"]))

    def test_input_boundary(self) -> None:
        route = "native-namespace-membership"
        self.cli(route, self.write(b"a" * (4*1024*1024+1)), str(EXAMPLES/"namespaces-b.txt"), rc=2)
        self.cli(route, self.root/"PRIVATE_CANARY_missing", str(EXAMPLES/"namespaces-b.txt"), rc=2)
        result = subprocess.run([sys.executable, "-B", "-m", "coverwhy_native_runtime_contracts", "PRIVATE_CANARY"],
                                cwd=ROOT, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 2)
        self.assertNotIn(CANARY, result.stdout+result.stderr)

    def test_closed_stdout(self) -> None:
        p = subprocess.Popen([sys.executable, "-B", "-m", "coverwhy_native_runtime_contracts",
                              "native-fd-mode-contract", str(EXAMPLES/"fdinfo.txt"), "--append", "yes"],
                             cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert p.stdout is not None and p.stderr is not None
        p.stdout.close()
        p.stdout = None
        rc = p.wait(timeout=10)
        stderr = p.stderr.read()
        p.stderr.close()
        self.assertEqual(rc, 0)
        self.assertNotIn(b"Traceback", stderr)


if __name__ == "__main__":
    unittest.main()
