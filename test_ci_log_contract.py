"""Consumer-level contract for the offline CLI using the documented example files."""
import json
from pathlib import Path
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parent
EXAMPLES = ROOT / "examples" / "ci-logs"


def run_cli(*args):
    proc = subprocess.run([sys.executable, "-m", "coverwhy_logs", *map(str, args), "--json"],
                          cwd=ROOT, capture_output=True, text=True, timeout=15)
    if proc.returncode:
        raise AssertionError(f"CLI exited {proc.returncode}: {proc.stderr}")
    return json.loads(proc.stdout)


class TestSavedLogExample(unittest.TestCase):
    def test_diagnosis_ties_fixed_observations_to_example_lines(self):
        report = run_cli("diagnose", EXAMPLES / "candidate.txt")
        self.assertEqual((report["schema_version"], report["advisory_only"]), (1, True))
        signals = report["signals"]
        self.assertEqual(report["line_count"], 6)
        self.assertEqual([signals[x] for x in ("matched_lines", "unmatched_lines", "uninspected_lines")],
                         [3, 3, 0])
        by_sig = {r["signature"]: r for r in signals["clusters"]}
        self.assertEqual(by_sig["python.missing_module"]["line_numbers"], [3])
        self.assertEqual(by_sig["pytest.failed"]["line_numbers"], [4, 5])
        obs, = report["timing"]["observations"]
        self.assertEqual((obs["start_line"], obs["end_line"], obs["elapsed_us"]),
                         (1, 6, 8_250_000))
        for private in ("demo_plugin", "test_demo.py", str(EXAMPLES)):
            self.assertNotIn(private, json.dumps(report))

    def test_swapping_the_same_pair_reverses_deltas_not_facts(self):
        a, b = EXAMPLES / "base.txt", EXAMPLES / "candidate.txt"
        forward = run_cli("compare", a, b)["comparison"]
        backward = run_cli("compare", b, a)["comparison"]
        self.assertFalse(forward["scope_verified"])
        by_sig = {r["signature"]: r for r in forward["changes"]}
        self.assertEqual({k: (r["base_count"], r["candidate_count"], r["status"])
                          for k, r in by_sig.items()},
                         {"pytest.failed": (1, 2, "count_increased"),
                          "python.missing_module": (0, 1, "only_in_candidate")})
        self.assertEqual({r["signature"] for r in backward["changes"]}, set(by_sig))
        for row in backward["changes"]:
            other = by_sig[row["signature"]]
            self.assertEqual(row["delta"], -other["delta"])
            self.assertEqual(row["base_line_numbers"], other["candidate_line_numbers"])


if __name__ == "__main__":
    unittest.main()
