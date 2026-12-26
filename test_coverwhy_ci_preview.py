from pathlib import Path
import gzip
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile


ROOT = Path(__file__).resolve().parent


def cli(*args, input=None):
    return subprocess.run([sys.executable, "-m", "coverwhy_ci_preview", *map(str, args)],
                          cwd=ROOT, input=input, capture_output=True, text=True, timeout=15)


class PreviewWorkflowTests(unittest.TestCase):
    def test_example_uses_integrated_safe_default(self):
        out = cli("diagnose", ROOT / "examples/ci-logs/candidate.txt", "--json")
        self.assertEqual(out.returncode, 0, out.stderr)
        r = json.loads(out.stdout)
        self.assertEqual(r["preview_schema_version"], 1)
        self.assertEqual(r["marker_report"]["signals"]["matched_lines"], 3)
        self.assertIn("run_failure", r)
        self.assertIn("locations", r)
        self.assertFalse(r["input"]["partial"])
        self.assertNotIn("demo_plugin", out.stdout)

    def test_retry_example_has_explicit_observations_not_job_verdict(self):
        result = cli("diagnose", ROOT / "examples/ci-logs/retry.txt", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        r = json.loads(result.stdout)["run_failure"]
        self.assertEqual(r["outcome_counts"], {"zero_exit": 1, "nonzero_exit": 1})
        self.assertEqual(r["resource_counts"], {"disk_full": 1})
        a, = r["retry_sequences"]
        self.assertEqual((a["initial_observed"], a["final_observed"]), ("failure_marker", "success_marker"))
        self.assertTrue(r["advisory_only"])

    def test_compressed_and_bom_inputs_agree(self):
        payload = b"Traceback (most recent call last):\n  File \"private.py\", line 3, in example\n    raise ValueError()\nValueError: private-token\nProcess completed with exit code 1.\n"
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            plain = p / "private.log"
            zipped = p / "secret.zip"
            gz = p / "secret.gz"
            utf = p / "secret-utf16.txt"
            plain.write_bytes(payload)
            gz.write_bytes(gzip.compress(payload))
            utf.write_bytes(payload.decode().encode("utf-16"))
            with zipfile.ZipFile(zipped, "w", compression=zipfile.ZIP_DEFLATED) as z:
                z.writestr("hidden/secret.log", payload)
            expected = cli("diagnose", plain, "--json")
            self.assertEqual(expected.returncode, 0, expected.stderr)
            base = json.loads(expected.stdout)
            for name, arguments in (("gzip", [gz]), ("zip", [zipped, "--member", "hidden/secret.log"]),
                                    ("plain", [utf])):
                result = cli("diagnose", *arguments, "--json")
                self.assertEqual(result.returncode, 0, result.stderr)
                r = json.loads(result.stdout)
                self.assertEqual(r["input"]["source_format"], name)
                for section in ("marker_report", "run_failure", "locations"):
                    self.assertEqual(r[section], base[section], section)
                for private in ("private.py", "private-token", "secret.log"):
                    self.assertNotIn(private, result.stdout)
            result = cli("members", zipped)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(json.loads(result.stdout)["private"])
            self.assertEqual(json.loads(result.stdout)["members"][0]["name"], "hidden/secret.log")
            result = cli("diagnose", zipped, "--member", "PRIVATE-UNKNOWN", "--json")
            self.assertEqual(result.returncode, 2)
            self.assertNotIn("PRIVATE-UNKNOWN", result.stderr)
            self.assertFalse(result.stdout)

    def test_partial_tail_cannot_lose_metadata_or_reveal_paths(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "long.log"
            p.write_bytes(b"earlier context\n"*1000 + b"Process completed with exit code 1.\n")
            args = ["diagnose", p, "--tail-bytes", "80"]
            result = cli(*args, "--json")
            self.assertEqual(result.returncode, 0, result.stderr)
            r = json.loads(result.stdout)
            self.assertTrue(r["input"]["partial"])
            self.assertEqual(r["input"]["line_reference"], "retained_window")
            self.assertTrue(r["run_failure"]["known_partial"])
            self.assertIn("relative to the retained window", cli(*args).stdout)
            self.assertEqual(cli(*args, "--classic-json").returncode, 2)
            self.assertEqual(cli(*args, "--show-paths").returncode, 2)

    def test_classic_interchange_and_format(self):
        candidate = ROOT / "examples/ci-logs/candidate.txt"
        base = ROOT / "examples/ci-logs/base.txt"
        original = subprocess.run([sys.executable, "-m", "coverwhy_logs", "diagnose", str(candidate), "--json"],
                                  cwd=ROOT, capture_output=True, text=True, check=True)
        preview = cli("diagnose", candidate, "--classic-json")
        self.assertEqual(json.loads(preview.stdout), json.loads(original.stdout))
        card = cli("format", "card", input=preview.stdout)
        self.assertEqual(card.returncode, 0, card.stderr)
        self.assertNotIn("demo_plugin", card.stdout)
        compared = cli("compare", base, candidate, "--json")
        self.assertEqual(compared.returncode, 0, compared.stderr)
        self.assertFalse(json.loads(compared.stdout)["marker_report"]["comparison"]["scope_verified"])

    def test_actual_multi_job_and_metadata_preview(self):
        base = ROOT / "examples/ci-logs/base.txt"
        head = ROOT / "examples/ci-logs/candidate.txt"
        result = cli("matrix", "compare", "--base-job", f"private_label={base}",
                     "--candidate-job", f"private_label={head}", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        row, = json.loads(result.stdout)["jobs"]
        self.assertEqual(row["presence"], "both_supplied")
        self.assertNotIn("private_label", result.stdout)
        jobs = {"total_count": 1, "jobs": [{
            "id": 1, "name": "private_job_name", "run_id": 5, "run_attempt": 1,
            "workflow_name": "private_workflow", "status": "completed", "conclusion": "success",
            "created_at": "2026-01-01T00:00:00Z", "started_at": "2026-01-01T00:01:00Z",
            "completed_at": "2026-01-01T00:02:00Z", "steps": []
        }]}
        r = cli("jobs", "--format", "github", "-", "--json", input=json.dumps(jobs))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIsInstance(json.loads(r.stdout), dict)
        self.assertNotIn("private_job_name", r.stdout)
        self.assertNotIn("private_workflow", r.stdout)

    def test_other_entrypoints_have_help(self):
        for command in ("matrix", "jobs", "format"):
            r = cli(command, "--help")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(r.stdout.strip())


if __name__ == "__main__":
    unittest.main()
