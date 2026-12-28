"""Cross-platform source-CLI, counterexample and input boundary checks."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from typing import Any

import coverwhy_native_runtime as native

ROOT = Path(__file__).parent
EXAMPLES = ROOT / "examples" / "native-runtime"
CANARY = b"PRIVATE_CANARY"


class NativeRuntimeCLI(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="test-native-runtime-")
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def write(self, data: bytes, name: str = "PRIVATE_CANARY_selected.txt") -> Path:
        path = self.root / name
        path.write_bytes(data)
        return path

    def cli(self, route: str, evidence: Path, *args: str, expected: int = 0) -> dict[str, Any]:
        result = subprocess.run([sys.executable, "-B", "-m", "coverwhy_native_runtime", route,
                                 str(evidence), *args], cwd=ROOT, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, expected, (result.stdout[:400], result.stderr[:400]))
        self.assertNotIn(CANARY, result.stdout + result.stderr)
        self.assertNotIn(b"Traceback", result.stdout + result.stderr)
        if expected:
            self.assertEqual(result.stdout, b"")
            return {}
        report = json.loads(result.stdout)
        self.assertTrue(report["advisory_only"])
        self.assertEqual(report["schema"], "coverwhy-native-runtime-v1")
        self.assertEqual(report["workflow"], route)
        self.assertIs(type(report["advisory_only"]), bool)
        self.assertIn(report["evidence"], {"observed", "inconclusive"})
        return report

    def test_signals(self) -> None:
        route = "signal-delivery-evidence"
        raw = (EXAMPLES / "status.txt").read_bytes()
        report = self.cli(route, EXAMPLES / "status.txt")
        self.assertEqual(report["private_pending_blocked_here"], [10])
        self.assertEqual(report["shared_pending_blocked_here"], [10])
        clean = raw.replace(b"0000000000000200", b"0000000000000000")
        self.assertEqual(self.cli(route, self.write(clean))["private_pending_blocked_here"], [])
        unknown = raw.replace(b"SigBlk:\t0000000000000200\n", b"")
        report = self.cli(route, self.write(unknown))
        self.assertEqual(report["evidence"], "inconclusive")
        self.assertIsNone(report["private_pending_blocked_here"])
        self.cli(route, self.write(raw + b"SigBlk: 0\n"), expected=2)
        self.cli(route, self.write(raw.replace(b"SigPnd:\t0000000000000200", b"SigPnd: z")), expected=2)

    def test_capabilities(self) -> None:
        route = "effective-capability-contract"
        raw = (EXAMPLES / "status.txt").read_bytes()
        r = self.cli(route, EXAMPLES / "status.txt", "--required-bit", "0", "--required-bit", "1")
        self.assertEqual(r["required_bits_absent_from_effective"], [1])
        self.assertEqual(r["required_bits_present_in_effective"], [0])
        self.assertEqual(self.cli(route, EXAMPLES / "status.txt", "--required-bit", "0")["required_bits_absent_from_effective"], [])
        unknown = raw.replace(b"CapEff:\t0000000000000001\n", b"")
        r = self.cli(route, self.write(unknown), "--required-bit", "0")
        self.assertEqual(r["evidence"], "inconclusive")
        self.assertIsNone(r["required_bits_absent_from_effective"])
        inconsistent = raw.replace(b"CapEff:\t0000000000000001", b"CapEff: 2")
        r = self.cli(route, self.write(inconsistent), "--required-bit", "0")
        self.assertTrue(r["mask_inconsistency"])
        self.assertIsNone(r["required_bits_present_in_effective"])
        self.cli(route, self.write(raw + b"CapEff: 1\n"), "--required-bit", "0", expected=2)
        self.cli(route, EXAMPLES / "status.txt", "--required-bit", "64", expected=2)

    def test_mounts(self) -> None:
        route = "mount-visibility-topology"
        raw = (EXAMPLES / "mountinfo.txt").read_bytes()
        args = ("--literal-path", "/PRIVATE_CANARY_MOUNT", "--complete-capture")
        r = self.cli(route, EXAMPLES / "mountinfo.txt", *args)
        self.assertEqual(r["repeated_literal_mountpoint_count"], 1)
        self.assertEqual(r["repeated_mountpoint_rows"][0]["same_literal_parent_links"], 1)
        self.assertEqual(r["selected_literal_path"]["matching_literal_mountpoint_records"], 2)
        self.assertEqual(r["non_self_parent_ids_outside_snapshot"], 1)
        r = self.cli(route, self.write(b"\n".join(raw.splitlines()[:2]) + b"\n"), *args)
        self.assertEqual(r["repeated_literal_mountpoint_count"], 0)
        self.assertEqual(self.cli(route, EXAMPLES / "mountinfo.txt")["evidence"], "inconclusive")
        self.cli(route, self.write(raw + raw.splitlines()[0] + b"\n"), expected=2)
        self.cli(route, self.write(raw.replace(b"/PRIVATE_CANARY_MOUNT", b"/PRIVATE_CANARY\\042MOUNT")), expected=2)
        cyclic = raw.replace(b"10 9 ", b"10 12 ")
        r = self.cli(route, self.write(cyclic), "--complete-capture")
        self.assertEqual(r["observed_parent_cycles"], 1)
        self.assertEqual(r["evidence"], "inconclusive")

    def test_core(self) -> None:
        route = "core-collection-restrictions"
        raw = (EXAMPLES / "limits.txt").read_bytes()
        pattern = EXAMPLES / "core-pattern.txt"
        r = self.cli(route, EXAMPLES / "limits.txt", "--pattern-file", str(pattern))
        self.assertTrue(r["zero_soft_core_limit_for_file_pattern"])
        self.assertFalse(r["zero_soft_file_size_limit_for_file_pattern"])
        clean = raw.replace(b"0                    unlimited", b"unlimited            unlimited")
        r = self.cli(route, self.write(clean), "--pattern-file", str(pattern))
        self.assertFalse(r["zero_soft_core_limit_for_file_pattern"])
        self.assertTrue(r["core_soft_limit_unlimited"])
        pipe = self.write(b"|/PRIVATE_CANARY_HANDLER %p\n", "pattern.txt")
        r = self.cli(route, EXAMPLES / "limits.txt", "--pattern-file", str(pipe))
        self.assertIsNone(r["zero_soft_core_limit_for_file_pattern"])
        missing = raw.splitlines()[1] + b"\n"
        r = self.cli(route, self.write(missing), "--pattern-file", str(pattern))
        self.assertEqual(r["evidence"], "inconclusive")
        self.assertIsNone(r["core_soft_limit_unlimited"])
        malformed = self.write(b"a\nb\n", "pattern.txt")
        self.cli(route, EXAMPLES / "limits.txt", "--pattern-file", str(malformed), expected=2)

    def test_aperture(self) -> None:
        route = "virtual-address-aperture"
        args = ("--window", "0x1000", "0x5000", "--requested-bytes", "0x1800")
        r = self.cli(route, EXAMPLES / "maps.txt", *args, "--complete-capture")
        self.assertEqual(r["observed_mapped_bytes"], 8192)
        self.assertEqual(r["unmapped_in_complete_list_bytes"], 8192)
        self.assertEqual(r["largest_gap_in_complete_list_bytes"], 4096)
        self.assertFalse(r["requested_size_fits_observed_gap"])
        r = self.cli(route, EXAMPLES / "maps.txt", "--window", "0x1000", "0x5000",
                     "--requested-bytes", "4096", "--complete-capture")
        self.assertTrue(r["requested_size_fits_observed_gap"])
        r = self.cli(route, EXAMPLES / "maps.txt", *args)
        self.assertIsNone(r["requested_size_fits_observed_gap"])
        raw = (EXAMPLES / "maps.txt").read_bytes()
        self.cli(route, self.write(raw.replace(b"00004000", b"00002500")), *args, expected=2)

    def test_sqlite(self) -> None:
        route = "sqlite-wal-checkpoint-progress"
        r = self.cli(route, EXAMPLES / "wal.json")
        self.assertTrue(r["remaining_frames_observed"])
        self.assertEqual(r["frames_not_recorded_checkpointed"], 5)
        r = self.cli(route, self.write(b'{"busy":0,"log":6,"checkpointed":6}'))
        self.assertFalse(r["remaining_frames_observed"])
        r = self.cli(route, self.write(b'[{"busy":0,"log":-1,"checkpointed":-1}]'))
        self.assertEqual(r["evidence"], "inconclusive")
        self.assertIsNone(r["frames_not_recorded_checkpointed"])
        for raw in (b'{"busy":0,"log":1,"checkpointed":2}',
                    b'{"busy":true,"log":1,"checkpointed":1}',
                    b'{"busy":0,"busy":1,"log":1,"checkpointed":1}',
                    b'{"busy":0,"log":1.0,"checkpointed":1}'):
            self.cli(route, self.write(raw), expected=2)

    def test_open_lookup(self) -> None:
        route = "open-lookup-attempts"
        r = self.cli(route, EXAMPLES / "open.trace", "--complete-capture")
        self.assertEqual(r["evidence"], "observed")
        self.assertEqual(r["failure_categories"], {"EACCES": 1, "ENOENT": 1})
        self.assertEqual(r["candidate_rows"][0]["successes_after_earlier_failures_same_recorded_spelling"], 1)
        self.assertEqual(r["unresolved_dirfd_relative_calls"], 1)
        r = self.cli(route, self.write(b'open("/PRIVATE_CANARY", O_RDONLY) = 3\n'), "--complete-capture")
        self.assertEqual(r["failed_open_calls"], 0)
        self.assertEqual(self.cli(route, EXAMPLES / "open.trace")["evidence"], "inconclusive")
        r = self.cli(route, self.write(b'openat(AT_FDCWD, "PRIVATE_CANARY"..., O_RDONLY) = 3\n'), "--complete-capture")
        self.assertEqual(r["evidence"], "inconclusive")
        self.assertEqual(r["unsupported_records"], 1)
        self.assertEqual(r["supported_call_records"], 0)

    def test_short_io(self) -> None:
        route = "positive-short-io"
        r = self.cli(route, EXAMPLES / "io.trace", "--complete-capture")
        self.assertEqual(r["evidence"], "observed")
        self.assertEqual(r["per_operation"]["write"]["positive_short_calls"], 1)
        self.assertEqual(r["per_operation"]["write"]["returned_bytes_in_positive_short_calls"], 4)
        self.assertEqual(r["per_operation"]["read"]["zero_return_calls"], 1)
        r = self.cli(route, self.write(b'write(3, "x", 1) = 1\n'), "--complete-capture")
        self.assertEqual(r["per_operation"]["write"]["positive_short_calls"], 0)
        self.assertEqual(self.cli(route, EXAMPLES / "io.trace")["evidence"], "inconclusive")
        r = self.cli(route, self.write(b'1 write(3, <unfinished ...>\n2 <... write resumed>) = 1\n'), "--complete-capture")
        self.assertEqual(r["unsupported_records"], 2)
        self.assertEqual(r["evidence"], "inconclusive")
        self.cli(route, self.write(b'write(3, "x", 1) = 2\n'), "--complete-capture", expected=2)
        large = (b'write(3, "x", 9007199254740991) = 1\n'
                 b'write(3, "x", 9007199254740990) = 1\n')
        r = self.cli(route, self.write(large), "--complete-capture")
        self.assertEqual(r["per_operation"]["write"]["requested_bytes_in_positive_short_calls"], "18014398509481981")
        self.assertEqual(r["per_operation"]["write"]["returned_bytes_in_positive_short_calls"], 2)

    def test_child_wait(self) -> None:
        route = "child-wait-terminal-evidence"
        raw = (EXAMPLES / "wait.trace").read_bytes()
        r = self.cli(route, EXAMPLES / "wait.trace", "--complete-capture")
        self.assertEqual(r["evidence"], "observed")
        self.assertEqual(r["zero_exit_parent_groups_with_recorded_failed_child_wait"], 1)
        clean = raw.replace(b"WEXITSTATUS(s) == 7", b"WEXITSTATUS(s) == 0")
        self.assertEqual(self.cli(route, self.write(clean), "--complete-capture")["zero_exit_parent_groups_with_recorded_failed_child_wait"], 0)
        r = self.cli(route, self.write(raw.splitlines()[1] + b"\n"), "--complete-capture")
        self.assertEqual(r["parent_rows"][0]["observed_parent_terminal_category"], "unknown_or_ambiguous")
        self.assertEqual(r["evidence"], "inconclusive")
        self.assertEqual(r["parent_groups_without_unambiguous_later_terminal"], 1)
        inverted = b"\n".join([raw.splitlines()[2], raw.splitlines()[1]]) + b"\n"
        r = self.cli(route, self.write(inverted), "--complete-capture")
        self.assertEqual(r["parent_rows"][0]["observed_parent_terminal_category"], "unknown_or_ambiguous")
        unknown_wait = b"1 wait4(2, NULL, 0, NULL) = 2\n1 +++ exited with 0 +++\n"
        r = self.cli(route, self.write(unknown_wait), "--complete-capture")
        self.assertEqual(r["unknown_positive_wait_status_records"], 1)
        self.assertEqual(r["evidence"], "inconclusive")
        self.cli(route, self.write(raw.replace(b"WEXITSTATUS(s) == 7", b"WEXITSTATUS(s) == 999")), expected=2)
        signaled = b"1 wait4(2, [{WIFSIGNALED(s) && WTERMSIG(s) == SIGTERM}], 0, NULL) = 2\n1 +++ exited with 0 +++\n"
        r = self.cli(route, self.write(signaled), "--complete-capture")
        self.assertEqual(r["parent_rows"][0]["signaled_child_waits"], 1)
        self.assertEqual(r["zero_exit_parent_groups_with_recorded_failed_child_wait"], 1)
        mixed = raw.replace(b"101 +++ exited", b"+++ exited")
        r = self.cli(route, self.write(mixed), "--complete-capture")
        self.assertTrue(r["mixed_pid_prefixes"])
        self.assertIsNone(r["zero_exit_parent_groups_with_recorded_failed_child_wait"])
        self.assertEqual(r["evidence"], "inconclusive")

    def test_rename_sync(self) -> None:
        route = "rename-sync-order-evidence"
        raw = (EXAMPLES / "sync.trace").read_bytes()
        r = self.cli(route, EXAMPLES / "sync.trace", "--complete-capture")
        self.assertEqual(r["evidence"], "observed")
        self.assertEqual(r["successful_renames_with_both_observations"], 1)
        mixed = raw.replace(b"101 ", b"") + b"102 fsync(3</OTHER>) = 0\n"
        r = self.cli(route, self.write(mixed), "--complete-capture")
        self.assertEqual(r["evidence"], "inconclusive")
        self.assertTrue(r["mixed_pid_prefixes"])
        self.assertEqual(r["successful_rename_calls"], 1)
        for key in ("successful_renames_with_prior_annotated_source_sync",
                    "successful_renames_with_later_annotated_parent_fsync",
                    "successful_renames_with_both_observations"):
            self.assertIsNone(r[key])
        for key in ("earlier_successful_sync_with_source_annotation",
                    "later_successful_fsync_parent_annotation_count",
                    "all_literal_parents_have_later_fsync"):
            self.assertIsNone(r["rename_rows"][0][key])
        missing = raw.splitlines()[1] + b"\n"
        r = self.cli(route, self.write(missing), "--complete-capture")
        self.assertFalse(r["rename_rows"][0]["earlier_successful_sync_with_source_annotation"])
        self.assertFalse(r["rename_rows"][0]["all_literal_parents_have_later_fsync"])
        r = self.cli(route, self.write(missing))
        self.assertIsNone(r["rename_rows"][0]["earlier_successful_sync_with_source_annotation"])
        self.assertIsNone(r["rename_rows"][0]["all_literal_parents_have_later_fsync"])
        cross = raw.replace(b'"/PRIVATE_CANARY_DIR/final"', b'"/OTHER/final"')
        r = self.cli(route, self.write(cross), "--complete-capture")
        self.assertEqual(r["rename_rows"][0]["distinct_literal_parent_directories"], 2)
        self.assertFalse(r["rename_rows"][0]["all_literal_parents_have_later_fsync"])
        repeat = b"\n".join([*raw.splitlines()[:2], raw.splitlines()[1], raw.splitlines()[2]]) + b"\n"
        r = self.cli(route, self.write(repeat), "--complete-capture")
        self.assertEqual(r["successful_renames_with_prior_annotated_source_sync"], 1)
        self.cli(route, self.write(raw.replace(b"= 0", b"= 1")), expected=2)
        r = self.cli(route, self.write(raw.splitlines()[0] + b"\n"), "--complete-capture")
        self.assertEqual(r["evidence"], "inconclusive")

    def test_lossless_projection(self) -> None:
        self.assertEqual(native.lossless({"n": (1 << 64) - 1, "v": [True, False, 2**53-1, 2**53]}),
                         {"n": "18446744073709551615", "v": [True, False, 2**53-1, "9007199254740992"]})
        route = "virtual-address-aperture"
        r = self.cli(route, EXAMPLES / "maps.txt", "--window", "0", "0xffffffffffffffff",
                     "--requested-bytes", "0xffffffffffffffff", "--complete-capture")
        self.assertEqual(r["aperture_bytes"], "18446744073709551615")
        self.assertEqual(r["requested_contiguous_bytes"], "18446744073709551615")
        self.assertIs(r["requested_size_fits_observed_gap"], False)

    def test_fixed_boundary(self) -> None:
        route = "signal-delivery-evidence"
        self.cli(route, self.write(b"\0"), expected=2)
        self.cli(route, self.write(b"A" * (native.LIMIT + 1)), expected=2)
        self.cli(route, self.write(b"x" * (native.LINE_LIMIT + 1)), expected=2)
        self.cli(route, self.root / "PRIVATE_CANARY_nonexistent", expected=2)
        if os.name == "posix":
            selected = self.write(b"SigPnd:0\n")
            linked = self.root / "PRIVATE_CANARY_linked"
            os.link(selected, linked)
            self.cli(route, linked, expected=2)
        result = subprocess.run([sys.executable, "-B", "-m", "coverwhy_native_runtime", "PRIVATE_CANARY_BAD"],
                                cwd=ROOT, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 2)
        self.assertNotIn(CANARY, result.stdout + result.stderr)

    def test_closed_stdout(self) -> None:
        child = subprocess.Popen([sys.executable, "-B", "-m", "coverwhy_native_runtime",
                                  "signal-delivery-evidence", str(EXAMPLES / "status.txt")],
                                 cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert child.stdout is not None and child.stderr is not None
        child.stdout.close()
        child.stdout = None
        status = child.wait(timeout=10)
        stderr = child.stderr.read()
        child.stderr.close()
        self.assertEqual(status, 0)
        self.assertNotIn(b"Traceback", stderr)


if __name__ == "__main__":
    unittest.main()
