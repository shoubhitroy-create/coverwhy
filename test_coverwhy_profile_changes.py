"""Regression, privacy, and actual controlled exporter checks."""
from __future__ import annotations

import errno
import importlib.util
from fractions import Fraction
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import coverwhy_profile_changes as profiles


ROOT = Path(__file__).resolve().parent
CANARY = "PRIVATE_CANARY_PROFILE_SOURCE"


def folded(rows: str, metric: str = "samples", **kwargs: object) -> profiles.Profile:
    return profiles.parse_folded(rows.encode("utf-8"), metric, **kwargs)  # type: ignore[arg-type]


def json_profile(metric: str, rows: list[dict[str, object]], complete: bool = True) -> bytes:
    return json.dumps({"schema": profiles.SCHEMA, "metric": metric, "complete": complete, "stacks": rows}).encode()


def row(frames: list[str], weight: int) -> dict[str, object]:
    return {"frames": frames, "weight": weight}


def catalog(report: dict) -> dict[str, str]:
    return {entry["frame_id"]: entry["frame"] for entry in report["frame_catalog"]}


class ParsingTests(unittest.TestCase):
    def test_folded_aggregates_exact_duplicate_stacks(self) -> None:
        profile = folded("root;decode frame 2\r\nroot;decode frame\t3\nroot;other 1\n")
        self.assertEqual(profile.total, 6)
        self.assertEqual(profile.rows, 3)
        self.assertEqual(profile.stacks, {("root", "decode frame"): 5, ("root", "other"): 1})

    def test_non_ascii_names_and_internal_space(self) -> None:
        self.assertEqual(folded("røøt;東京 worker 9\n").stacks, {("røøt", "東京 worker"): 9})

    def test_missing_metric_for_text_and_invalid_metric(self) -> None:
        for metric in (None, "ms", "wall-time"):
            with self.subTest(metric=metric), self.assertRaises(profiles.ProfileInputError):
                profiles.parse_profile(b"root 1\n", metric)

    def test_invalid_records_rejected_without_raw_content(self) -> None:
        bad = [b"", b"root 1", b"root 0\n", b"root -1\n", b"root 1.0\n", b"root +1\n",
               b"root 1e4\n", b"root 1 \n", b"root; 1\n", b";root 1\n",
               b"root;;x 1\n", b"root; x 1\n", b" root 1\n", b"root \n", b"root 1\n\n",
               b"root 10000000000000000\n", b"root 9007199254740992\n",
               b"root\tinterior 1\n", b"root\rinterior 1\n", b"root\x00 1\n", b"\xff 1\n",
               f"{CANARY}\n".encode(), b"x" + b" " * 65000 + b"x\n",
               "root;\u202eunsafe 1\n".encode(), "root;\u2028unsafe 1\n".encode()]
        for index, data in enumerate(bad):
            with self.subTest(index=index), self.assertRaises(profiles.ProfileInputError) as caught:
                profiles.parse_folded(data, "samples")
            self.assertNotIn(CANARY, str(caught.exception))

    def test_total_exact_safe_limit_and_overflow(self) -> None:
        maximum = profiles.MAX_WEIGHT
        self.assertEqual(folded(f"root {maximum}\n").total, maximum)
        for text in (f"root {maximum}\nroot 1\n", f"root {maximum}\nother 1\n"):
            with self.assertRaises(profiles.ProfileInputError):
                folded(text)

    def test_size_depth_name_row_and_unique_limits(self) -> None:
        with mock.patch.object(profiles, "MAX_BYTES", 10), self.assertRaises(profiles.ProfileInputError):
            folded("123456789 1\n")
        with mock.patch.object(profiles, "MAX_DEPTH", 2), self.assertRaises(profiles.ProfileInputError):
            folded("a;b;c 1\n")
        with mock.patch.object(profiles, "MAX_FRAME_BYTES", 4), self.assertRaises(profiles.ProfileInputError):
            folded("ééé 1\n")
        with mock.patch.object(profiles, "MAX_ROWS", 1), self.assertRaises(profiles.ProfileInputError):
            folded("a 1\nb 1\n")
        with mock.patch.object(profiles, "MAX_STACKS", 1), self.assertRaises(profiles.ProfileInputError):
            folded("a 1\nb 1\n")
        with mock.patch.object(profiles, "MAX_UNIQUE_FRAMES", 2), self.assertRaises(profiles.ProfileInputError):
            folded("a;b 1\na;c 1\n")
        with mock.patch.object(profiles, "MAX_FRAME_OCCURRENCES", 3), self.assertRaises(profiles.ProfileInputError):
            folded("a;b 1\na;b 1\n")
        with mock.patch.object(profiles, "MAX_LINE_BYTES", 3), self.assertRaises(profiles.ProfileInputError):
            folded("abc 1\n")

    def test_json_requires_exact_schema_and_metric(self) -> None:
        encoded = json_profile("retained-bytes", [row(["root", "x;y"], 32)])
        result = profiles.parse_profile(encoded)
        self.assertEqual(result.metric, "retained-bytes")
        self.assertEqual(result.stacks, {("root", "x;y"): 32})
        with self.assertRaises(profiles.ProfileInputError):
            profiles.parse_profile(encoded, "allocated-bytes")
        self.assertFalse(profiles.parse_profile(encoded, partial=True).complete)

    def test_json_rejects_ambiguous_noninteger_and_hostile_inputs(self) -> None:
        valid = json_profile("samples", [row(["x"], 1)])
        bad = [
            b"{}", b"[]", valid.replace(b'"complete": true', b'"complete": 1'),
            valid.replace(b'"weight": 1', b'"weight": true'), valid.replace(b'"weight": 1', b'"weight": 1.0'),
            valid.replace(b'"weight": 1', b'"weight": NaN'),
            valid.replace(b'"weight": 1', b'"weight": -1'),
            valid.replace(b'"weight": 1', b'"weight": 0'),
            valid.replace(b'"weight": 1', b'"weight": 1, "weight": 2'),
            valid.replace(b'"weight": 1', b'"weight": 99999999999999999999999999999'),
            valid.replace(b'"x"', b'"\\ud800"'), valid.replace(b'"x"', b'null'),
            valid.replace(b'["x"]', b'[]'), valid.replace(b'"metric": "samples"', b'"metric": []'),
            valid.replace(b'"metric": "samples"', b'"metric": "raw-pstats"'),
            valid.replace(b'"stacks":', b'"secret": "PRIVATE_CANARY_PROFILE_SOURCE", "stacks":'),
            b"{" + b'"x":[' * 10 + b"0" + b"]" * 10 + b"}",
            b"{" + b'[' * 50000,
        ]
        for index, data in enumerate(bad):
            with self.subTest(index=index), self.assertRaises(profiles.ProfileInputError) as caught:
                profiles.parse_json_profile(data)
            self.assertNotIn(CANARY, str(caught.exception))
        with mock.patch.object(profiles, "MAX_JSON_TOKENS", 10), self.assertRaises(profiles.ProfileInputError):
            profiles.parse_json_profile(valid)

    def test_explicit_json_empty_profile_and_text_not_empty(self) -> None:
        result = profiles.parse_profile(json_profile("retained-bytes", []))
        self.assertEqual(result.total, 0)
        self.assertTrue(result.complete)
        with self.assertRaises(profiles.ProfileInputError):
            profiles.parse_folded(b"", "retained-bytes")

    def test_file_safety_no_link_directory_or_remote(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            good = root / "valid.folded"
            good.write_bytes(b"root 1\n")
            self.assertEqual(profiles.read_saved(str(good)), b"root 1\n")
            for name in (str(root), str(root / CANARY), "https://example.invalid/profile",
                         r"\\server\share\file", "-", ""):
                with self.subTest(name=name), self.assertRaises(profiles.ProfileInputError) as caught:
                    profiles.read_saved(name)
                self.assertNotIn(CANARY, str(caught.exception))
            # Windows developer mode is not always enabled; simulate the
            # lstat link result in addition to the native link when supported.
            link = root / "link"
            try:
                link.symlink_to(good)
            except OSError:
                import stat
                fake = mock.Mock(st_mode=stat.S_IFLNK, st_file_attributes=0)
                with mock.patch.object(profiles.os, "lstat", return_value=fake), self.assertRaises(profiles.ProfileInputError):
                    profiles.read_saved(str(link))
            else:
                with self.assertRaises(profiles.ProfileInputError):
                    profiles.read_saved(str(link))


class CompareTests(unittest.TestCase):
    def test_same_scope_not_attested_by_equal_names(self) -> None:
        report = profiles.compare_profiles(folded("a 10\n"), folded("a 20\n"),
                                           total_increase_percent="1", stack_share_increase_pp="0")
        self.assertEqual(report["comparison_scope"], "inconclusive")
        self.assertEqual(report["advisory"]["status"], "inconclusive")
        self.assertEqual(report["total_weight_delta"], 10)
        self.assertFalse(report["advisory"]["gate"])

    def test_differing_sample_counts_normalize_share(self) -> None:
        report = profiles.compare_profiles(folded("a 10\nb 30\n"), folded("a 20\nb 60\n"),
                                           attest_comparable_scope=True, stack_share_increase_pp="1")
        self.assertEqual(report["total_weight_delta"], 40)
        self.assertEqual(report["hot_stack_growth"], [])
        self.assertEqual(len(report["stack_weight_growth"]), 2)
        self.assertEqual(report["advisory"]["status"], "within_selected_threshold")
        self.assertEqual(report["advisory"]["max_stack_share_increase_pp"]["observed_change"], "0.000000")

    def test_total_samples_never_regression_by_count(self) -> None:
        report = profiles.compare_profiles(folded("a 10\n"), folded("a 30\n"),
                                           attest_comparable_scope=True, total_increase_percent="1")
        self.assertEqual(report["advisory"]["total_increase_percent"]["status"], "not_applicable")
        self.assertEqual(report["advisory"]["status"], "inconclusive")

    def test_recursive_frame_inclusive_once_and_self_leaf(self) -> None:
        base = folded("root;recur;recur;leaf 2\nroot;recur 3\nroot;other 5\n")
        head = folded("root;recur;recur;leaf 6\nroot;recur 4\nroot;other 2\n")
        report = profiles.compare_profiles(base, head, show_frames=True)
        names = catalog(report)
        entries = {names[r["frame_id"]]: r for r in report["frame_changes"]}
        self.assertEqual(entries["root"]["inclusive"]["baseline_weight"], 10)
        self.assertEqual(entries["root"]["self"]["baseline_weight"], 0)
        self.assertEqual(entries["recur"]["inclusive"]["baseline_weight"], 5)
        self.assertEqual(entries["recur"]["inclusive"]["candidate_weight"], 10)
        self.assertEqual(entries["recur"]["self"]["baseline_weight"], 3)
        self.assertEqual(entries["recur"]["self"]["candidate_weight"], 4)
        self.assertEqual(entries["leaf"]["self"]["weight_delta"], 4)

    def test_exact_ordered_stack_new_absent_and_rank_share(self) -> None:
        base = folded("r;a;x 50\nr;b;x 30\nr;c 20\n")
        head = folded("r;a;x 60\nr;b;x 40\nr;x;c 100\n")
        report = profiles.compare_profiles(base, head, show_frames=True)
        names = catalog(report)
        self.assertEqual(report["stack_summary"]["newly_observed"], 1)
        self.assertEqual(report["stack_summary"]["no_longer_observed"], 1)
        self.assertEqual(report["stack_summary"]["paired"], 2)
        hot = report["hot_stack_growth"][0]
        self.assertEqual([names[x] for x in hot["frames_root_to_leaf"]], ["r", "x", "c"])
        self.assertEqual(hot["share_delta_pp"], "50.000000")
        self.assertEqual(hot["observation"], "newly_observed")

    def test_cpu_timing_and_all_memory_metrics_independent(self) -> None:
        for metric in ("cpu-time-ns", "allocated-bytes", "allocated-count", "retained-bytes", "retained-count"):
            with self.subTest(metric=metric):
                report = profiles.compare_profiles(folded("r;a 20\n", metric), folded("r;a 30\n", metric),
                                                   attest_comparable_scope=True, total_increase_percent="40")
                self.assertEqual(report["metric"], metric)
                self.assertEqual(report["total_weight_change_percent"], "50.000000")
                self.assertEqual(report["advisory"]["status"], "review_requested")
                self.assertFalse(report["advisory"]["gate"])
        with self.assertRaises(profiles.ProfileInputError):
            profiles.compare_profiles(folded("a 1\n", "allocated-bytes"), folded("a 1\n", "retained-bytes"))

    def test_partial_json_or_flag_never_advisory_pass(self) -> None:
        complete = folded("r 10\n", "allocated-bytes")
        partial_json = profiles.parse_profile(json_profile("allocated-bytes", [row(["r"], 1)], False))
        partial_text = folded("r 1\n", "allocated-bytes", partial=True)
        for other in (partial_json, partial_text):
            with self.subTest(format=other.source_format):
                report = profiles.compare_profiles(complete, other, attest_comparable_scope=True,
                                                   total_increase_percent="10")
                self.assertEqual(report["comparison_scope"], "inconclusive")
                self.assertEqual(report["advisory"]["status"], "inconclusive")
                self.assertFalse(report["candidate"]["declared_complete"])

    def test_empty_total_denominator_requires_inconclusive_share(self) -> None:
        base = profiles.parse_profile(json_profile("retained-bytes", []))
        head = folded("r 1\n", "retained-bytes")
        report = profiles.compare_profiles(base, head, attest_comparable_scope=True,
                                           total_increase_percent="1", stack_share_increase_pp="1")
        self.assertIsNone(report["total_weight_change_percent"])
        self.assertFalse(report["shares_defined_for_both"])
        self.assertEqual(report["advisory"]["status"], "inconclusive")
        self.assertEqual(report["stack_summary"]["growth_basis"], "observed_weight_delta_only")
        self.assertIsNone(report["hot_stack_growth"][0]["share_delta_pp"])

    def test_exact_threshold_not_rounded_number(self) -> None:
        base = folded("r;a 1\nr;b 2\n", "cpu-time-ns")
        candidate = folded("r;a 2\nr;b 1\n", "cpu-time-ns")
        report = profiles.compare_profiles(base, candidate, attest_comparable_scope=True,
                                           stack_share_increase_pp="33.333333")
        self.assertEqual(report["hot_stack_growth"][0]["share_delta_pp"], "33.333333")
        self.assertEqual(report["advisory"]["status"], "review_requested")
        equal = profiles.compare_profiles(folded("a 50\nb 50\n"), folded("a 60\nb 40\n"),
                                          attest_comparable_scope=True, stack_share_increase_pp="10")
        self.assertEqual(equal["advisory"]["status"], "within_selected_threshold")

    def test_zero_threshold_checks_even_tiny_change(self) -> None:
        n = 4_000_000_000_000_000
        base = folded(f"a {n}\nb {n}\n")
        head = folded(f"a {n+1}\nb {n-1}\n")
        report = profiles.compare_profiles(base, head, attest_comparable_scope=True, stack_share_increase_pp="0")
        self.assertEqual(report["hot_stack_growth"][0]["share_delta_pp"], "0.000000")
        self.assertEqual(report["advisory"]["status"], "review_requested")

    def test_invalid_options_and_detail_cap(self) -> None:
        base, head = folded("a 1\n"), folded("b 1\n")
        for args in ({"top": 0}, {"top": 101}, {"top": True},
                     {"total_increase_percent": "1000001"}, {"stack_share_increase_pp": "100.1"},
                     {"stack_share_increase_pp": "NaN"}, {"stack_share_increase_pp": "-1"},
                     {"stack_share_increase_pp": "1e2"}, {"stack_share_increase_pp": "0.0000001"}):
            with self.subTest(args=args), self.assertRaises(profiles.ProfileInputError):
                profiles.compare_profiles(base, head, **args)
        report = profiles.compare_profiles(base, head, top=1)
        self.assertEqual(len(report["stack_changes"]), 1)
        self.assertEqual(report["stack_summary"]["detail_rows_omitted"], 1)
        self.assertEqual(report["frame_summary"]["detail_rows_omitted"], 1)

    def test_stable_aliases_and_privacy_by_default(self) -> None:
        base = folded(f"{CANARY};leaf 2\n{CANARY};other 3\n")
        second = folded(f"{CANARY};other 3\n{CANARY};leaf 2\n")
        head = folded(f"{CANARY};leaf 5\nnew 1\n")
        report = profiles.compare_profiles(base, head)
        self.assertEqual(report, profiles.compare_profiles(second, head))
        self.assertNotIn(CANARY, json.dumps(report))
        self.assertNotIn(CANARY, profiles.render_text(report))
        optin = profiles.compare_profiles(base, head, show_frames=True)
        self.assertIn(CANARY, json.dumps(optin))
        self.assertIn(CANARY, profiles.render_text(optin))
        self.assertNotEqual(optin["frame_catalog"], [])

    def test_independent_seeded_frame_math_oracle(self) -> None:
        rng = random.Random(7295)
        for _ in range(120):
            def make() -> profiles.Profile:
                text = "".join(";".join(rng.choices("abcd", k=rng.randint(1, 6))) + f" {rng.randint(1, 100)}\n"
                               for _ in range(25))
                return folded(text)
            base, head = make(), make()
            result = profiles.compare_profiles(base, head, show_frames=True)
            names = catalog(result)
            for r in result["frame_changes"]:
                name = names[r["frame_id"]]
                for label, snapshot in (("baseline", base), ("candidate", head)):
                    self_weight = sum(w for k, w in snapshot.stacks.items() if k[-1] == name)
                    incl_weight = sum(w for k, w in snapshot.stacks.items() if name in k)
                    self.assertEqual(r["self"][label + "_weight"], self_weight)
                    self.assertEqual(r["inclusive"][label + "_weight"], incl_weight)
                    self.assertLessEqual(incl_weight, snapshot.total)
            exact = [100 * (Fraction(head.stacks.get(k, 0), head.total) -
                            Fraction(base.stacks.get(k, 0), base.total))
                     for k in base.stacks.keys() | head.stacks.keys()]
            observed = result["advisory"]["max_stack_share_increase_pp"]["observed_change"]
            self.assertAlmostEqual(float(observed), float(max(Fraction(0), *exact)), places=5)


class ControlledClockTests(unittest.TestCase):
    def setUp(self) -> None:
        spec = importlib.util.spec_from_file_location(
            "controlled_profile_producer", ROOT / "examples/profile-changes/generate_controlled.py"
        )
        assert spec is not None and spec.loader is not None
        self.producer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.producer)

    def test_coarse_clock_doubles_until_actual_positive_elapsed_time(self) -> None:
        work = mock.Mock()
        with mock.patch.object(self.producer.time, "thread_time_ns", side_effect=[100, 100, 100, 116]):
            self.assertEqual(self.producer._measure_cpu(work, 3), 16)
        self.assertEqual(work.call_args_list, [mock.call(3), mock.call(6), mock.call(12)])

    def test_nonadvancing_clock_fails_at_explicit_bound_without_fabrication(self) -> None:
        work = mock.Mock()
        with mock.patch.object(self.producer, "MAX_CPU_ATTEMPTS", 4), mock.patch.object(
            self.producer.time, "thread_time_ns", return_value=100
        ), self.assertRaises(RuntimeError):
            self.producer._measure_cpu(work, 3)
        self.assertEqual(work.call_args_list, [mock.call(3), mock.call(6), mock.call(12), mock.call(24)])

    def test_backwards_clock_is_not_positive_evidence(self) -> None:
        with mock.patch.object(self.producer.time, "thread_time_ns", side_effect=[100, 99]), self.assertRaises(RuntimeError):
            self.producer._measure_cpu(mock.Mock(), 3)


class CliTests(unittest.TestCase):
    def run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-m", "coverwhy_profile_changes", *args], cwd=ROOT,
                              text=True, capture_output=True, timeout=15, check=False)

    def test_cli_real_example_and_not_a_gate(self) -> None:
        directory = ROOT / "examples/profile-changes"
        response = self.run_cli(str(directory / "base.folded"), str(directory / "candidate.folded"),
                                "--metric", "samples", "--attest-comparable-scope",
                                "--stack-share-increase-pp", "10", "--json")
        self.assertEqual(response.returncode, 0, response.stderr)
        report = json.loads(response.stdout)
        self.assertEqual(report["advisory"]["status"], "review_requested")
        self.assertEqual(report["baseline"]["total_recorded_weight"], 100)
        self.assertEqual(report["candidate"]["total_recorded_weight"], 200)
        self.assertNotIn('"request"', response.stdout)
        self.assertFalse(report["advisory"]["gate"])

    def test_invalid_cli_does_not_echo_private_argument_or_contents(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            invalid = Path(directory) / CANARY
            invalid.write_text(f"{CANARY}\n", encoding="utf-8")
            for args in ((str(invalid), str(invalid), "--metric", "samples", "--json"),
                         (str(invalid), str(invalid), "--metric", CANARY),
                         (str(invalid), str(invalid), CANARY),
                         (str(invalid), str(invalid), "--top", CANARY)):
                with self.subTest(args=args):
                    response = self.run_cli(*args)
                    self.assertEqual(response.returncode, 2)
                    self.assertNotIn(CANARY, response.stdout + response.stderr)
                    self.assertNotIn("Traceback (most recent call last)", response.stderr)

    def test_native_closed_pipe_exits_cleanly(self) -> None:
        directory = ROOT / "examples/profile-changes"
        with subprocess.Popen(
            [sys.executable, "-m", "coverwhy_profile_changes", str(directory / "base.folded"),
             str(directory / "candidate.folded"), "--metric", "samples", "--json"],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        ) as proc:
            assert proc.stdout is not None
            proc.stdout.close()
            proc.stdout = None
            _, err = proc.communicate(timeout=15)
            self.assertEqual(proc.returncode, 0, err)
            self.assertNotIn(b"Traceback (most recent call last)", err)

    def test_classify_windows_pipe_error_only_for_pipe(self) -> None:
        with mock.patch.object(profiles.os, "name", "nt"):
            self.assertTrue(profiles._broken_stdout_error(OSError(errno.EINVAL, "synthetic"), True))
            self.assertFalse(profiles._broken_stdout_error(OSError(errno.EINVAL, "synthetic"), False))
            self.assertFalse(profiles._broken_stdout_error(OSError(errno.ENOSPC, "synthetic"), True))

    def test_actual_controlled_cpu_and_tracemalloc_exports(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            out = Path(temporary) / "fresh"
            producer = subprocess.run(
                [sys.executable, str(ROOT / "examples/profile-changes/generate_controlled.py"), str(out)],
                cwd=ROOT, text=True, capture_output=True, timeout=30, check=False,
            )
            self.assertEqual(producer.returncode, 0, producer.stderr)
            for prefix, metric in (("cpu", "cpu-time-ns"), ("retained", "retained-bytes")):
                with self.subTest(prefix=prefix):
                    base = out / f"{prefix}-before.json"
                    head = out / f"{prefix}-after.json"
                    response = self.run_cli(str(base), str(head), "--attest-comparable-scope", "--json")
                    self.assertEqual(response.returncode, 0, response.stderr)
                    result = json.loads(response.stdout)
                    self.assertEqual(result["metric"], metric)
                    for name, path in (("baseline", base), ("candidate", head)):
                        rows = json.loads(path.read_text(encoding="utf-8"))["stacks"]
                        self.assertGreater(result[name]["total_recorded_weight"], 0)
                        self.assertEqual(result[name]["total_recorded_weight"], sum(r["weight"] for r in rows))
                    self.assertGreater(result["stack_summary"]["paired"], 0)
                    self.assertNotIn("generate_controlled.py", response.stdout)
                    if prefix == "retained":
                        self.assertGreater(result["total_weight_delta"], 0)
            repeated = subprocess.run(
                [sys.executable, str(ROOT / "examples/profile-changes/generate_controlled.py"), str(out)],
                cwd=ROOT, capture_output=True, timeout=15, check=False,
            )
            self.assertNotEqual(repeated.returncode, 0, "producer should never overwrite existing directory")
