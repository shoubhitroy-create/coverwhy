"""Fast tests for scripts/reproduce_ci_matrix.py."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
SCRIPT = REPO_ROOT / "scripts" / "reproduce_ci_matrix.py"


class ReproduceCIMatrixTests(unittest.TestCase):
    def test_script_exists_and_runs_json(self) -> None:
        self.assertTrue(SCRIPT.is_file(), f"missing {SCRIPT}")
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--json"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=f"stderr={proc.stderr}\nstdout={proc.stdout}")
        data = json.loads(proc.stdout)

        self.assertEqual(data["schema"], "coverwhy-repro-matrix-v1")
        self.assertFalse(data["network_used"])
        self.assertEqual(data["counts"]["fail"], 0)
        self.assertEqual(len(data["scenarios"]), 10)
        self.assertEqual(
            data["counts"]["pass"] + data["counts"]["fail"] + data["counts"]["skip"],
            10,
        )

        # Ensure every scenario has explicit source & timing fields.
        valid_sources = {"native", "fixture", "mixed", "n/a"}
        valid_statuses = {"pass", "fail", "skip"}
        for s in data["scenarios"]:
            self.assertIn(s["status"], valid_statuses)
            self.assertIn(s["source"], valid_sources)
            self.assertGreaterEqual(s["duration_ms"], 0.0)
            self.assertTrue(s["summary"])

        # LCOV and Cobertura are never misrepresented as native when no JS/JVM/.NET runner is invoked.
        self.assertEqual(data["format_sources"]["lcov"], "fixture")
        self.assertEqual(data["format_sources"]["cobertura"], "fixture")

        # Go and Python scenarios must report native when their toolchains were detected.
        by_id = {s["id"]: s for s in data["scenarios"]}
        if data["toolchains"]["go"] is not None:
            self.assertEqual(by_id[1]["source"], "native")
            self.assertEqual(by_id[1]["status"], "pass")
        if data["toolchains"]["coverage"] and data["toolchains"]["pytest"]:
            self.assertEqual(by_id[2]["source"], "native")
            self.assertEqual(by_id[2]["status"], "pass")
        if data["toolchains"]["git"] is not None:
            self.assertEqual(by_id[9]["source"], "native")
            self.assertEqual(by_id[9]["status"], "pass")

        # Scenario 4 must skip honestly until coverwhy_ci.py is integrated.
        if not (REPO_ROOT / "coverwhy_ci.py").is_file():
            self.assertEqual(by_id[4]["status"], "skip")
            self.assertIn("awaits ci-core integration", by_id[4]["summary"])

    def test_human_output_renders_summary(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        import reproduce_ci_matrix as rcm

        sample = {
            "schema": "coverwhy-repro-matrix-v1",
            "toolchains": {
                "python": {"version": "Python 3.12"},
                "git": None,
                "go": None,
                "coverage": None,
                "pytest": None,
            },
            "format_sources": {"go": "fixture", "lcov": "fixture"},
            "scenarios": [
                {
                    "id": 1,
                    "name": "example",
                    "status": "pass",
                    "source": "fixture",
                    "duration_ms": 1.2,
                    "summary": "ok",
                }
            ],
            "counts": {"pass": 1, "fail": 0, "skip": 0},
            "total_duration_ms": 1.2,
        }
        text = rcm.render_human(sample)
        self.assertIn("[PASS] #01 example", text)
        self.assertIn("source=fixture", text)
        self.assertIn("pass=1 fail=0 skip=0", text)


if __name__ == "__main__":
    unittest.main()
