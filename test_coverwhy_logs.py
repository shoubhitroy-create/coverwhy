"""Full-process, offline checks for the source-checkout CI log interface."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CLI = [sys.executable, "-m", "coverwhy_logs"]


class TestLogsCli(unittest.TestCase):
    def run_cli(self, *args: str, data: bytes = b"") -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(CLI + list(args), cwd=HERE, input=data, capture_output=True,
                              timeout=15, check=False)

    def test_help_and_usage(self) -> None:
        help_ = self.run_cli("--help")
        self.assertEqual(help_.returncode, 0)
        self.assertIn(b"compare", help_.stdout)
        invalid = self.run_cli("diagnose")
        self.assertEqual(invalid.returncode, 2)
        self.assertNotIn(b"Traceback", invalid.stderr)

    def test_observations_and_numbers(self) -> None:
        data = (b"ordinary line\nFAILED a.py::test_secret\n"
                b"AssertionError: project specific info\nFAILED b.py::test_another\n")
        proc = self.run_cli("diagnose", "-", "--json", data=data)
        self.assertEqual((proc.returncode, proc.stderr), (0, b""))
        result = json.loads(proc.stdout)
        self.assertEqual(result["schema_version"], 1)
        self.assertIs(result["advisory_only"], True)
        self.assertEqual(result["line_count"], 4)
        self.assertEqual(result["signals"]["matched_lines"], 3)
        groups = {x["signature"]: x for x in result["signals"]["clusters"]}
        self.assertEqual(groups["pytest.failed"]["line_numbers"], [2, 4])
        self.assertEqual(groups["pytest.failed"]["count"], 2)
        self.assertIn("not the job outcome", result["interpretation"])

    def test_no_markers_is_not_a_pass(self) -> None:
        result = self.run_cli("diagnose", "-", data=b"Ordinary output.")
        self.assertEqual(result.returncode, 0)
        self.assertIn(b"does not mean the job passed", result.stdout)
        self.assertIn(b"Missing timing is not zero time", result.stdout)

    def test_privacy_even_when_normal_redaction_might_not_know_a_secret(self) -> None:
        sentinel = "privateCustomerProjectCanary917"
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            filename = folder / (sentinel + ".log")
            # Neither the filename, unlabelled arbitrary string, package, runner title,
            # nor strings that resemble shell commands should appear or be evaluated.
            never = folder / "never-created"
            text = (f"{sentinel}\nModuleNotFoundError: No module named '{sentinel}'\n"
                    f"2026-02-01T00:00:00Z ##[group]{sentinel}\n$ touch {never}\n"
                    f"2026-02-01T00:00:02Z ##[endgroup]\n")
            filename.write_text(text, encoding="utf-8")
            for fmt in ([], ["--json"]):
                for args in (["diagnose", str(filename)], ["compare", str(filename), str(filename)]):
                    proc = self.run_cli(*args, *fmt)
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    for private in (sentinel, str(never), str(filename), str(folder)):
                        self.assertNotIn(private.encode(), proc.stdout + proc.stderr)
                    self.assertFalse(never.exists())
            self.assertEqual(filename.read_text(encoding="utf-8"), text)

    def test_compare_and_stdin_either_side(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "job.log"
            file.write_text("ordinary\n", encoding="utf-8")
            data = b"ordinary\nFAILED test_example.py::test_customer\n"
            for direction in (("only_in_candidate", str(file), "-"), ("only_in_base", "-", str(file))):
                status, left, right = direction
                proc = self.run_cli("compare", left, right, "--json", data=data)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                result = json.loads(proc.stdout)
                comp = result["comparison"]
                self.assertIs(comp["scope_verified"], False)
                self.assertEqual(comp["counts"][status], 1)
                self.assertEqual(comp["changes"][0]["status"], status)
                key = ("candidate" if right == "-" else "base") + "_line_numbers"
                self.assertEqual(comp["changes"][0][key], [2])
                self.assertIn("not to confirmed", result["comparison_note"])
            human = self.run_cli("compare", str(file), "-", data=data)
            self.assertIn(b"only in candidate", human.stdout)
            self.assertIn(b"candidate lines: 2", human.stdout)

    def test_input_errors_private_and_no_partial_report(self) -> None:
        hidden = "PRIVATE-PATH-shoubhit"
        with tempfile.TemporaryDirectory() as tmp:
            absent = str(Path(tmp) / hidden)
            for args, data in [
                (["diagnose", absent], b""), (["diagnose", "-"], b""),
                (["diagnose", "-"], b" \t\n"), (["diagnose", "-"], b"\xff"),
                (["compare", "-", "-"], b"one\n"), (["compare", "-", absent], b"one\n"),
            ]:
                proc = self.run_cli(*args, "--json", data=data)
                self.assertEqual(proc.returncode, 2)
                self.assertFalse(proc.stdout)
                self.assertTrue(proc.stderr.startswith(b"coverwhy-logs: "))
                self.assertNotIn(b"Traceback", proc.stderr)
                self.assertNotIn(hidden.encode(), proc.stderr)

    def test_classification_limits_not_silent(self) -> None:
        long_line = b"x" * 5000 + b"\n"
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "job.log"
            file.write_text("ordinary\n", encoding="utf-8")
            res = self.run_cli("compare", str(file), "-", "--json", data=long_line)
            self.assertEqual(res.returncode, 0, res.stderr)
            result = json.loads(res.stdout)
            self.assertIs(result["comparison"]["partial"], True)
            self.assertEqual(result["candidate_uninspected_lines"], 1)

    def test_durations_are_separate_and_names_withheld(self) -> None:
        data = (b"2026-01-01T01:23:00Z ##[group]some_private_stage_name\n"
                b"2026-01-01T01:23:05Z ##[endgroup]\n[INFO] Total time: 1.5 s\n")
        proc = self.run_cli("diagnose", "-", "--json", data=data)
        timing = json.loads(proc.stdout)["timing"]
        self.assertEqual(timing["status"], "available")
        vals = {x["source"]: (x["start_line"], x["end_line"], x["elapsed_us"])
                for x in timing["observations"]}
        self.assertEqual(vals["github_log_group"], (1, 2, 5_000_000))
        self.assertEqual(vals["maven_reported_total"], (3, 3, 1_500_000))
        self.assertNotIn(b"some_private_stage_name", proc.stdout)

    @unittest.skipUnless(os.name == "posix", "closed pipe simulation uses a POSIX pipe")
    def test_broken_pipe_no_traceback(self) -> None:
        read, write = os.pipe()
        os.close(read)
        try:
            result = subprocess.run(CLI + ["diagnose", "-", "--json"], cwd=HERE,
                                    input=b"hello\n", stdout=write, stderr=subprocess.PIPE,
                                    check=False, timeout=15)
        finally:
            os.close(write)
        self.assertEqual((result.returncode, result.stderr), (0, b""))


if __name__ == "__main__":
    unittest.main()
