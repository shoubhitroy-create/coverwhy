from pathlib import Path
import json
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parent


def cli(*args):
    return subprocess.run([sys.executable, "-m", "coverwhy_diagnostics_preview", *map(str, args)],
                          cwd=ROOT, capture_output=True, text=True, timeout=20)


class PreviewTests(unittest.TestCase):
    def test_demo_preserves_scope_and_privacy(self):
        run = cli("demo")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("base 1, candidate 1", run.stdout)
        self.assertIn("Only in candidate: 1; only in base: 1", run.stdout)
        self.assertIn("2 file sections", run.stdout)
        self.assertIn("not a verified cause", run.stdout)
        self.assertNotIn("app/main.py", run.stdout)
        self.assertNotIn("missing_name", run.stdout)

    def test_six_real_command_routes_and_example_json(self):
        cases = [
            ("dependencies", "compare", "examples/dependencies/base.package-lock.json", "examples/dependencies/candidate.package-lock.json"),
            ("dependencies", "compare", "examples/dependencies/base.requirements.txt", "examples/dependencies/candidate.requirements.txt"),
            ("benchmark", "--format", "pytest-benchmark", "--threshold", "10", "examples/benchmarks/pytest-before.json", "examples/benchmarks/pytest-after.json"),
            ("benchmark", "--format", "google-benchmark", "--threshold", "10", "examples/benchmarks/google-before.json", "examples/benchmarks/google-after.json"),
            ("api", "examples/api-contracts/base.json", "examples/api-contracts/candidate.json"),
            ("quality", "examples/diagnostic-context/ruff-before.json", "examples/diagnostic-context/ruff-after.json", "--format", "ruff"),
            ("security", "examples/security-changes/trivy-before.json", "examples/security-changes/trivy-after.json", "--format", "trivy"),
            ("security", "examples/security-changes/osv-before.json", "examples/security-changes/osv-after.json", "--format", "osv"),
            ("changes", "compare", "examples/change-context/previous.patch", "examples/change-context/candidate.patch"),
        ]
        for args in cases:
            with self.subTest(args=args):
                run = cli(*args, "--json")
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertIsInstance(json.loads(run.stdout), dict)

    def test_help_for_each_tool(self):
        help_output = cli("--help")
        self.assertEqual(help_output.returncode, 0)
        for command in ("dependencies", "benchmark", "api", "quality", "security", "changes"):
            self.assertIn(command, help_output.stdout)
            self.assertEqual(cli(command, "--help").returncode, 0)


if __name__ == "__main__":
    unittest.main()
