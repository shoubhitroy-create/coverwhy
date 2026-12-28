"""Tests for explicit, local matrix triage; no accounts, network or packages."""
from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
import stat
from types import SimpleNamespace
from unittest.mock import patch

import log_matrix
from log_matrix import MatrixInputError, compare_jobs, summarize_jobs

FAIL = "FAILED tests/test_private.py::test_example"
MOD = "ModuleNotFoundError: No module named 'private_package'"
DNS = "npm error code ENOTFOUND"


class MatrixTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.seq = 0

    def write(self, *records, raw=None, filename=None):
        self.seq += 1
        path = self.root / (filename or f"private-file-{self.seq}.txt")
        path.write_bytes(raw if raw is not None else ("\n".join(records) + "\n").encode("utf-8"))
        return str(path)

    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-B", "-m", "log_matrix", *args],
                              text=True, capture_output=True, timeout=10)

    def test_batch_counts_line_refs_and_support(self):
        one = self.write("start", MOD, FAIL, FAIL, FAIL)
        two = self.write("start", FAIL, DNS)
        three = self.write("finished")
        report = summarize_jobs({"a": one, "b": two, "c": three})
        m = report["matrix"]
        self.assertEqual(m["supplied_jobs"], 3)
        self.assertEqual(m["jobs"][0]["earliest_marker"],
                         {"signature": "python.missing_module", "category": "dependency", "line": 2})
        self.assertIsNone(m["jobs"][2]["earliest_marker"])
        self.assertEqual(m["jobs"][0]["markers"][0]["line_numbers"], [3, 4, 5])
        common = m["common_markers"]
        self.assertEqual(len(common), 1)
        self.assertEqual((common[0]["signature"], common[0]["observed_in_jobs"], common[0]["matching_lines"]),
                         ("pytest.failed", 2, 4))
        self.assertEqual(common[0]["evidence"][1], dict(slot="job-2", count=1, line_numbers=[2]))
        self.assertEqual({r["signature"] for r in m["single_job_markers"]}, {"python.missing_module", "npm.dns"})
        self.assertEqual(m["top_repeated_markers"], common)
        self.assertEqual(m["categories"][0]["category"], "test")
        self.assertEqual(m["categories"][0]["support"], "multiple_jobs")
        self.assertFalse(report["scope_verified"])
        self.assertTrue(report["advisory_only"])

    def test_same_category_across_different_families(self):
        report = summarize_jobs({"a": self.write(FAIL), "b": self.write("--- FAIL: TestExample (0.00s)")})["matrix"]
        self.assertEqual(report["common_markers"], [])
        self.assertEqual(len(report["single_job_markers"]), 2)
        self.assertEqual(report["categories"][0]["observed_in_jobs"], 2)
        self.assertTrue(report["categories"][0]["observed_in_every_supplied_job"])

    def test_explicit_group_proportion_not_raw_count(self):
        jobs = {"l1": self.write(FAIL), "l2": self.write("ok"),
                "w1": self.write(FAIL), "w2": self.write(FAIL),
                "w3": self.write("ok"), "w4": self.write("ok"),
                "m1": self.write(MOD), "u1": self.write(DNS)}
        groups = {j: j[0] for j in jobs if j != "u1"}
        m = summarize_jobs(jobs, groups)["matrix"]
        self.assertEqual(m["ungrouped_jobs"], 1)
        found = {r["signature"]: r["groups"] for r in m["group_observation_differences"]}
        self.assertEqual(found["pytest.failed"],
                         [dict(group="group-1", observed_in_jobs=1, supplied_jobs=2),
                          dict(group="group-2", observed_in_jobs=2, supplied_jobs=4),
                          dict(group="group-3", observed_in_jobs=0, supplied_jobs=1)])
        self.assertNotIn("npm.dns", found)    # ungrouped not guessed as another platform
        equal = summarize_jobs({j: jobs[j] for j in ("l1", "l2", "w1", "w2", "w3", "w4")},
                               {j: groups[j] for j in ("l1", "l2", "w1", "w2", "w3", "w4")})["matrix"]
        self.assertEqual(equal["group_observation_differences"], [])
        self.assertEqual(equal["category_group_observation_differences"], [])

    def test_compare_exact_job_ids_and_missing_maps(self):
        left = {"old": self.write(FAIL), "both": self.write(MOD, FAIL, FAIL)}
        right = {"new": self.write(FAIL), "both": self.write(FAIL)}
        report = compare_jobs(left, right, {"both": "linux", "new": "windows"})
        self.assertEqual([(r["slot"], r["presence"]) for r in report["jobs"]],
                         [("job-1", "only_in_base_map"), ("job-2", "both_supplied"),
                          ("job-3", "only_in_candidate_map")])
        self.assertEqual([r["slot"] for r in report["candidate"]["jobs"]], ["job-2", "job-3"])
        deltas = {r["signature"]: r["status"] for r in report["jobs"][1]["comparison"]["changes"]}
        self.assertEqual(deltas, {"python.missing_module": "only_in_base", "pytest.failed": "count_decreased"})
        changes = report["jobs"][1]["comparison"]["changes"]
        self.assertEqual(changes[0]["base_line_numbers"], [1])
        self.assertEqual(changes[0]["candidate_line_numbers"], [])
        self.assertNotIn("comparison", report["jobs"][0])
        self.assertIn("unknown", report["job_map_note"])

    def test_privacy_labels_opt_in_only_and_paths_never(self):
        path = self.write(FAIL, MOD, "password=very-private", filename="private-input.txt")
        report = summarize_jobs({"company_secret": path}, {"company_secret": "private_group"})
        encoded = json.dumps(report)
        for secret in ("company_secret", "private_group", "private-input", "private_package",
                       "test_private", "very-private", str(self.root)):
            self.assertNotIn(secret, encoded)
        exposed = json.dumps(summarize_jobs({"company_secret": path}, {"company_secret": "private_group"},
                                           show_labels=True))
        self.assertIn("company_secret", exposed)
        self.assertIn("private_group", exposed)
        self.assertNotIn("private-input", exposed)
        self.assertNotIn("test_private", exposed)

    def test_partial_log_does_not_certify_absence(self):
        report = summarize_jobs({"first": self.write("x" * 5_000), "second": self.write(FAIL)})
        self.assertTrue(report["matrix"]["partial"])
        self.assertTrue(report["matrix"]["jobs"][0]["partial"])
        self.assertEqual(report["matrix"]["jobs"][0]["uninspected_lines"], 1)
        self.assertIn("not proof", " ".join(report["evidence_limits"]))
        self.assertEqual(report["matrix"]["single_job_markers"][0]["supplied_jobs"], 2)

    def test_identical_file_reused_across_snapshots_allowed_not_across_jobs(self):
        path = self.write(FAIL)
        self.assertEqual(compare_jobs({"a": path}, {"a": path})["jobs"][0]["comparison"]["counts"]["same_count"], 1)
        with self.assertRaisesRegex(MatrixInputError, "same physical file"):
            summarize_jobs({"a": path, "b": path})

    def test_symlink_hardlink_and_directory_rejected(self):
        path = self.write(FAIL)
        alias = self.root / "alias"
        try:
            os.link(path, alias)
        except OSError:
            self.skipTest("hard links unavailable")
        with self.assertRaisesRegex(MatrixInputError, "same physical"):
            summarize_jobs({"a": path, "b": str(alias)})
        with self.assertRaisesRegex(MatrixInputError, "regular file"):
            summarize_jobs({"a": str(self.root)})
        link = self.root / "symlink"
        try:
            link.symlink_to(path)
        except OSError:
            self.skipTest("symbolic links unavailable")
        with self.assertRaisesRegex(MatrixInputError, "regular file"):
            summarize_jobs({"a": str(link)})

    def test_invalid_or_unreadable_logs_not_treated_as_missing_job(self):
        valid = self.write(FAIL)
        for bad in ("no-such-private.txt", self.write(raw=b"\xff"), self.write(raw=b"x\0"), self.write("  ")):
            with self.subTest(bad=bad), self.assertRaises(MatrixInputError) as e:
                compare_jobs({"a": valid}, {"a": bad})
            self.assertNotIn(bad, str(e.exception))
            self.assertIn("candidate job-1", str(e.exception))

    def test_bad_manifests_and_remote_paths_are_rejected(self):
        path = self.write(FAIL)
        for jobs in ({}, {"a\nSECRET": path}, {"a": "https://private.example/log"},
                     {"a": "//network/share"}, {"a": "\\\\?\\GLOBALROOT\\device"}, {"a": "-"},
                     {"a": "bad\0path"}, {"a": None}):
            with self.subTest(jobs=jobs), self.assertRaises(MatrixInputError):
                summarize_jobs(jobs)
        for groups in ({"b": "linux"}, {"a": "bad label"}, {"a": "linux", "b": "windows"}):
            with self.assertRaises(MatrixInputError):
                summarize_jobs({"a": path}, groups)
        bad = self.run_cli("summarize", "--job", f"a={path}", "--job", f"a={path}")
        self.assertEqual(bad.returncode, 2)
        self.assertNotIn(path, bad.stderr)
        bad = self.run_cli("summarize", "--job", f"a={path}", "--private-marker")
        self.assertEqual(bad.returncode, 2)
        self.assertNotIn("private-marker", bad.stderr)
        abbreviated = self.run_cli("summarize", "--job", f"a={path}", "--show-label")
        self.assertEqual(abbreviated.returncode, 2)
        self.assertNotIn(path, abbreviated.stderr)

    def test_caps_apply_to_combined_maps_and_actual_lines(self):
        a, b = self.write(FAIL), self.write(FAIL)
        with patch.object(log_matrix, "MAX_FILES", 1), self.assertRaisesRegex(MatrixInputError, "at most 1"):
            compare_jobs({"a": a}, {"a": b})
        with patch.object(log_matrix, "MAX_TOTAL_BYTES", os.stat(a).st_size + os.stat(b).st_size - 1):
            with self.assertRaisesRegex(MatrixInputError, "combined byte"):
                summarize_jobs({"a": a, "b": b})
        with patch.object(log_matrix, "MAX_TOTAL_LINES", 1):
            with self.assertRaisesRegex(MatrixInputError, "combined line"):
                compare_jobs({"a": a}, {"a": b})
        with patch.object(log_matrix, "MAX_TOTAL_BYTES", os.stat(a).st_size):
            self.assertEqual(summarize_jobs({"a": a})["matrix"]["supplied_jobs"], 1)
        # Reader itself is capped irrespective of a prior size estimate.
        with patch.object(log_matrix, "MAX_TOTAL_BYTES", 1):
            with log_matrix._BudgetReader(os.open(a, os.O_RDONLY), log_matrix._Budget()) as stream:
                with self.assertRaisesRegex(MatrixInputError, "combined byte"):
                    stream.readline()

    def test_read_mutation_fails_closed(self):
        a = self.write(FAIL)
        original = log_matrix._read

        def alter(stream):
            lines = original(stream)
            if os.name == "nt":
                # The native locked descriptor prevents write sharing for the
                # read itself; attempted modification must fail, not occur.
                with self.assertRaises(OSError):
                    with open(a, "ab") as handle:
                        handle.write(b"more\n")
            else:
                with open(a, "ab") as handle:
                    handle.write(b"more\n")
            return lines

        with patch.object(log_matrix, "_read", alter):
            if os.name == "nt":
                report = summarize_jobs({"a": a})
                self.assertEqual(report["matrix"]["jobs"][0]["matched_lines"], 1)
                self.assertEqual(Path(a).read_bytes(), (FAIL + "\n").encode("utf-8"))
            else:
                with self.assertRaisesRegex(MatrixInputError, "changed during"):
                    summarize_jobs({"a": a})

    def test_windows_path_and_handle_timestamps_have_separate_domains(self):
        path = self.write(FAIL)
        expected = os.lstat(path)
        opened = self._metadata(expected, st_mtime_ns=expected.st_mtime_ns + 100,
                                st_ctime_ns=expected.st_ctime_ns + 200)
        # Simulate the exact Windows API discrepancy on every interpreter.
        # The real Windows branch and native share mode are exercised by the
        # ordinary test files and write-mutation test on the hosted job.
        def simulated_lock(name, directory):
            self.assertEqual(name, path)
            self.assertFalse(directory)
            return os.open(name, os.O_RDONLY | getattr(os, "O_BINARY", 0))

        self.assertFalse(log_matrix._stable_file(expected, opened))
        with patch.object(log_matrix, "_WINDOWS_IO", True), \
                patch("coverwhy_workspace.safeio._windows_lock", side_effect=simulated_lock) as lock, \
                patch.object(log_matrix, "_stat", side_effect=[expected, expected]) as named, \
                patch.object(log_matrix.os, "fstat", side_effect=[opened, opened]) as handle:
            result = log_matrix._read_job(path, expected, log_matrix._Budget())
        self.assertEqual(result["matched_lines"], 1)
        self.assertEqual((lock.call_count, named.call_count, handle.call_count), (1, 2, 2))

    @staticmethod
    def _metadata(info, **changes):
        fields = {name: getattr(info, name) for name in
                  ("st_mode", "st_dev", "st_ino", "st_size", "st_nlink", "st_mtime_ns", "st_ctime_ns")}
        fields["st_file_attributes"] = getattr(info, "st_file_attributes", 0)
        fields.update(changes)
        return SimpleNamespace(**fields)

    def test_windows_lock_and_metadata_checks_fail_closed(self):
        path = self.write(FAIL)
        first = os.lstat(path)
        opened = self._metadata(first, st_mtime_ns=first.st_mtime_ns + 100)
        # Equal-size replacements, changed identity/size/link count, reparse
        # points, and same-API timestamps still fail despite the permitted
        # cross-API timestamp discrepancy.
        cases = [
            ("opening", self._metadata(opened, st_ino=opened.st_ino + 1), opened, first, first),
            ("opening", self._metadata(opened, st_size=opened.st_size + 1), opened, first, first),
            ("opening", self._metadata(opened, st_nlink=opened.st_nlink + 1), opened, first, first),
            ("opening", self._metadata(opened, st_mode=stat.S_IFDIR), opened, first, first),
            ("opening", self._metadata(opened, st_file_attributes=0x400), opened, first, first),
            ("opening", opened, opened, self._metadata(first, st_mtime_ns=first.st_mtime_ns + 1), first),
            ("during", opened, self._metadata(opened, st_ctime_ns=opened.st_ctime_ns + 1), first, first),
            ("during", opened, opened, first, self._metadata(first, st_ino=first.st_ino + 1)),
            ("during", opened, opened, first, self._metadata(first, st_nlink=first.st_nlink + 1)),
        ]
        for i, (phase, start_handle, end_handle, start_path, end_path) in enumerate(cases):
            with self.subTest(case=i), patch.object(log_matrix, "_WINDOWS_IO", True), \
                    patch("coverwhy_workspace.safeio._windows_lock", side_effect=lambda name, directory:
                          os.open(name, os.O_RDONLY | getattr(os, "O_BINARY", 0))), \
                    patch.object(log_matrix, "_stat", side_effect=[start_path, end_path]), \
                    patch.object(log_matrix.os, "fstat", side_effect=[start_handle, end_handle]), \
                    self.assertRaisesRegex(MatrixInputError, f"changed {('while ' if phase == 'opening' else '') + phase}"):
                log_matrix._read_job(path, first, log_matrix._Budget())

        with patch.object(log_matrix, "_WINDOWS_IO", True), \
                patch("coverwhy_workspace.safeio._windows_lock", side_effect=PermissionError), \
                self.assertRaisesRegex(MatrixInputError, "cannot read file"):
            summarize_jobs({"a": path})

    def test_cli_real_unittest_runner_and_no_producer_identity_leak(self):
        # Native unittest generates its real text; no simulated exit flags.
        script = "import unittest\nclass Case(unittest.TestCase):\n def test_private(self): self.assertTrue(%s)\nunittest.main()\n"
        left = subprocess.run([sys.executable, "-B", "-c", script % "False"], capture_output=True, timeout=5)
        right = subprocess.run([sys.executable, "-B", "-c", script % "True"], capture_output=True, timeout=5)
        self.assertEqual(left.returncode, 1)
        self.assertEqual(right.returncode, 0)
        before = self.write(raw=left.stderr)
        after = self.write(raw=right.stderr)
        proc = self.run_cli("compare", "--base-job", "unit=" + before, "--candidate-job", "unit=" + after, "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(proc.stdout)
        changes = result["jobs"][0]["comparison"]["changes"]
        self.assertIn("python.unittest_failure", {r["signature"] for r in changes})
        self.assertTrue(all(r["status"] == "only_in_base" for r in changes))
        self.assertFalse(result["scope_verified"])
        self.assertNotIn("test_private", proc.stdout)
        self.assertNotIn(before, proc.stdout)

    def test_cli_text_and_json_labels_and_equal_sign_in_path(self):
        path = self.write(FAIL, filename="value=private.txt")
        command = ("summarize", "--job", "ci-private=" + path, "--group", "ci-private=linux-private")
        for more in ((), ("--json",)):
            proc = self.run_cli(*command, *more)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("pytest.failed", proc.stdout)
            self.assertNotIn("private", proc.stdout)
            shown = self.run_cli(*command, "--show-labels", *more)
            self.assertIn("ci-private", shown.stdout)
            self.assertIn("linux-private", shown.stdout)
            self.assertNotIn(path, shown.stdout)

    def test_many_jobs_count_conservation_and_deterministic_output(self):
        rnd = random.Random(42)
        counts = [rnd.randint(1, 20) for _ in range(24)]
        jobs = {f"j{i}": self.write(*([FAIL] * n)) for i, n in enumerate(counts)}
        result = summarize_jobs(jobs)
        self.assertEqual(result, summarize_jobs(jobs))
        m = result["matrix"]
        self.assertEqual(m["common_markers"][0]["matching_lines"], sum(counts))
        self.assertEqual(m["common_markers"][0]["observed_in_jobs"], len(counts))
        self.assertEqual([r["matched_lines"] for r in m["jobs"]], counts)


if __name__ == "__main__":
    unittest.main()
