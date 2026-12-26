from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest

from log_run_failure import analyze_run_failure, MAX_RECORDS, MAX_ATTEMPTS, MAX_RETRY_GROUPS


def report(*lines, **kwargs):
    return analyze_run_failure(list(lines), **kwargs)


WIN_CONTEXT = ["##[group]Operating System", "Microsoft Windows Server 2022", "10.0.20348", "##[endgroup]"]


class FailureEvidenceTests(unittest.TestCase):
    def test_process_exit_counts_and_physical_refs(self):
        r = report("not an exit", "2026-12-26T00:01:01.123Z ##[error]Process completed with exit code 1.",
                   "Process completed with exit code 0.", "ERROR: Job failed: exit code 42",
                   "##[error]PowerShell exited with code '1'.", "Exit status: 0",
                   "Command exited with non-zero status 2", "##[error]Bash exited with code '3'.")
        self.assertEqual(r["outcome_counts"], {"nonzero_exit": 5, "zero_exit": 2})
        self.assertEqual([x["line"] for x in r["outcome_records"]], list(range(2, 9)))
        self.assertEqual(r["outcome_evidence"], "multiple_outcome_types")

    def test_signed_and_overlarge_codes_are_handled(self):
        r = report("Process completed with exit code 4294967295.", "Process completed with exit code -2147483648.",
                   "Process completed with exit code 4294967296.", "Process completed with exit code -2147483649.",
                   "Command exited with non-zero status 0", "ERROR: Job failed: exit code 0")
        self.assertEqual([x["code"] for x in r["outcome_records"]], [4294967295, -2147483648])

    def test_numeric_exit_never_becomes_a_signal_or_resource_verdict(self):
        r = report(*(f"Process completed with exit code {n}." for n in (124, 130, 137, 143, -9)))
        self.assertEqual(r["outcome_counts"], {"nonzero_exit": 5})
        self.assertEqual(r["resource_counts"], {})
        self.assertTrue(all("signal_number" not in row for row in r["outcome_records"]))

    def test_explicit_signal_evidence(self):
        r = report("Command terminated by signal 9", "Command terminated by signal 25",
                   "Command terminated by signal 0", "Command terminated by signal 999",
                   "bash: line 1: 123 Terminated              private task")
        self.assertEqual(r["outcome_counts"], {"signal_termination": 3})
        a, b, c = r["outcome_records"]
        self.assertEqual(a["common_unix_name"], "SIGKILL")
        self.assertIsNone(b["common_unix_name"])
        self.assertEqual(c["signal_name"], "SIGTERM")
        self.assertEqual(r["resource_counts"], {})
        self.assertNotIn("private task", json.dumps(r))

    def test_windows_codes_only_with_explicit_context(self):
        messages = ["##[error]PowerShell exited with code '-1073741819'.",
                    "Process completed with exit code 0xC0000005.", "Process completed with exit code 3221225477."]
        bare = report(*messages)
        self.assertFalse(any("possible_windows_status" in x for x in bare["outcome_records"]))
        windows = report(*WIN_CONTEXT, *messages)
        for x in windows["outcome_records"]:
            self.assertEqual(x["possible_windows_status"], "STATUS_ACCESS_VIOLATION")
            self.assertEqual(x["windows_context_lines"], [4])
        mixed = report(*WIN_CONTEXT, *messages, "##[group]Operating System", "Ubuntu", "##[endgroup]")
        self.assertFalse(any("possible_windows_status" in x for x in mixed["outcome_records"]))
        self.assertNotIn("Microsoft", json.dumps(windows))

    def test_windows_context_is_not_inferred_from_path_or_late_header(self):
        r = report("C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
                   "Process completed with exit code -1073741819.", *WIN_CONTEXT,
                   "Process completed with exit code -1073741819.")
        self.assertNotIn("possible_windows_status", r["outcome_records"][0])
        self.assertIn("possible_windows_status", r["outcome_records"][1])

    def test_timeout_cancellation_success_are_distinct(self):
        r = report("##[error]The job has exceeded the maximum execution time of 30m0s",
                   "ERROR: Job failed: execution took longer than 1h20m30s",
                   "Error: The operation was canceled.", "Process completed with exit code 0.", "Job succeeded")
        self.assertEqual(r["outcome_counts"], {"timeout": 2, "cancellation": 1, "zero_exit": 1, "job_success_marker": 1})
        self.assertEqual(r["outcome_evidence"], "multiple_outcome_types")
        self.assertTrue(r["advisory_only"])

    def test_no_observation_not_a_pass(self):
        r = report("all tests passed", "time limits set", "OOM protection enabled", "echo Process completed with exit code 1")
        self.assertEqual(r["outcome_evidence"], "none")
        self.assertFalse(r["outcome_records"])

    def test_explicit_resource_markers_are_separate(self):
        r = report("OSError: [Errno 28] No space left on device: PRIVATE_DIRECTORY",
                   "npm error code ENOSPC", "Reason: OOMKilled", "MemoryError: SECRET",
                   "[ 123.456] Out of memory: Killed process 123 (private-name)",
                   "Process completed with exit code 137.")
        self.assertEqual(r["resource_counts"], {"disk_full": 2, "oom_kill_marker": 2, "memory_allocation_failure": 1})
        self.assertEqual(r["outcome_counts"], {"nonzero_exit": 1})
        self.assertEqual([x["line"] for x in r["resource_records"]], [1, 2, 3, 4, 5])
        self.assertFalse(any(x in json.dumps(r) for x in ("PRIVATE_DIRECTORY", "private-name", "SECRET")))

    def test_retry_initial_failure_final_success(self):
        r = report("##[group]Attempt 1", "Process completed with exit code 1.",
                   "##[warning]Attempt 1 failed. Reason: private input", "##[endgroup]",
                   "##[group]Attempt 2", "##[group]Nested output", "Process completed with exit code 0.",
                   "##[endgroup]", "Command completed after 2 attempt(s).", "##[endgroup]")
        a, = r["retry_sequences"]
        self.assertEqual((a["initial_observed"], a["final_observed"], a["status"]),
                         ("failure_marker", "success_marker", "observed_final"))
        self.assertEqual(a["attempts"][1]["end_line"], 10)
        self.assertNotIn("private input", json.dumps(r))

    def test_retry_final_failure_outside_group(self):
        r = report("##[group]Attempt 1", "Attempt 1 failed. Reason: status 1", "##[endgroup]",
                   "##[group]Attempt 2", "##[endgroup]", "##[error]Final attempt failed. Hidden data")
        seq, = r["retry_sequences"]
        self.assertEqual((seq["initial_observed"], seq["final_observed"]), ("failure_marker", "failure_marker"))
        self.assertEqual(seq["attempts"][1]["outcome_line"], 6)

    def test_nonadjacent_final_marker_is_not_linked(self):
        r = report("##[group]Attempt 1", "##[endgroup]", "unrelated",
                   "##[error]Final attempt failed. unrelated error")
        self.assertEqual(r["retry_sequences"][0]["final_observed"], "unknown")

    def test_no_final_retry_claim_from_partial_or_inconsistent_sequences(self):
        for lines in (
            ["##[group]Attempt 2", "Command completed after 2 attempt(s).", "##[endgroup]"],
            ["##[group]Attempt 1", "Command completed after 2 attempt(s).", "##[endgroup]"],
            ["##[group]Attempt 1", "Command completed after 1 attempt(s)."],
            ["##[group]Attempt 1", "Attempt 1 failed. Reason: failure", "Command completed after 1 attempt(s).", "##[endgroup]"],
            ["##[group]Attempt 1", "Attempt 1 failed. Reason: failure", "##[endgroup]",
             "##[group]Attempt 3", "Command completed after 3 attempt(s).", "##[endgroup]"],
        ):
            with self.subTest(lines=lines):
                r = report(*lines, partial=True)
                self.assertTrue(r["known_partial"])
                self.assertTrue(all(s["final_observed"] == "unknown" for s in r["retry_sequences"]))

    def test_bounded_records_and_sequence_omissions(self):
        r = report(*(["Process completed with exit code 1."] * (MAX_RECORDS + 10)))
        self.assertEqual(len(r["outcome_records"]), MAX_RECORDS)
        self.assertEqual(r["omitted_outcome_records"], 10)
        seq = ["##[group]Attempt 1", "Command completed after 1 attempt(s).", "##[endgroup]"]
        r = report(*(seq * (MAX_RETRY_GROUPS + 2)))
        self.assertEqual(len(r["retry_sequences"]), MAX_RETRY_GROUPS)
        self.assertEqual(r["omitted_retry_sequences"], 2)

    def test_attempt_list_and_deep_groups_bounded(self):
        lines = []
        for i in range(1, MAX_ATTEMPTS + 3):
            lines.extend([f"##[group]Attempt {i}", f"Attempt {i} failed. Reason: status", "##[endgroup]"])
        self.assertEqual(len(report(*lines)["retry_sequences"][0]["attempts"]), MAX_ATTEMPTS)
        r = report("##[group]Attempt 1", *(["##[group]sub"] * 70), *(["##[endgroup]"] * 70),
                   "Command completed after 1 attempt(s).", "##[endgroup]")
        self.assertEqual(r["retry_sequences"][0]["final_observed"], "unknown")

    def test_long_line_and_explicit_partial(self):
        r = report("x" * 4097, "Process completed with exit code 0.")
        self.assertEqual(r["uninspected_lines"], 1)
        self.assertTrue(r["known_partial"])
        self.assertTrue(report("ok", partial=True)["known_partial"])

    def test_real_local_shell_signal(self):
        # Harmless child terminates itself: the surrounding shell emits the
        # real record. Windows and environments without bash skip this smoke.
        import shutil
        if shutil.which("bash") is None or not sys.platform.startswith("linux"):
            self.skipTest("Bash unavailable")
        result = subprocess.run(["bash", "-c", "bash -c 'kill -KILL $$' & wait $!; :"],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0)
        r = report(*result.stderr.splitlines())
        self.assertEqual(r["outcome_counts"], {"signal_termination": 1}, result.stderr)

    def test_cli_does_not_return_original_path_or_raw_log(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "PRIVATE_NAME.txt"
            p.write_text("not a secret to share\nProcess completed with exit code 1.\n", encoding="utf-8")
            cmd = [sys.executable, "-m", "log_run_failure", str(p), "--json"]
            output = subprocess.run(cmd, capture_output=True, text=True, check=True)
            self.assertEqual(json.loads(output.stdout)["outcome_counts"], {"nonzero_exit": 1})
            self.assertNotIn("PRIVATE_NAME", output.stdout)
            self.assertNotIn("not a secret to share", output.stdout)
            p.write_bytes(b"\xff")
            fail = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(fail.returncode, 2)
            self.assertNotIn("PRIVATE_NAME", fail.stderr)
            self.assertFalse(fail.stdout)


if __name__ == "__main__":
    unittest.main()
