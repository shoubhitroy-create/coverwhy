"""Malformed preview arguments must not echo explicitly typed private paths."""
from __future__ import annotations
import json
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CANARY = "PRIVATE_CANARY_A17"
CASES = (
    ("terraform", ["inspect", "examples/tfplan/base.json", CANARY + "/path"]),
    ("kubernetes", ["compare", "examples/kube-changes/base.json", "examples/kube-changes/candidate.json",
                    CANARY + "/path"]),
    ("footprint", ["--format", CANARY, "examples/footprint/esbuild-before.json"]),
)
MODULES = {"terraform": "coverwhy_tfplan", "kubernetes": "coverwhy_kube_changes", "footprint": "coverwhy_footprint"}


class CliErrorPrivacyTests(unittest.TestCase):
    def execute(self, args: list[str]) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run([sys.executable, "-m", *args], cwd=HERE, capture_output=True, check=False, timeout=15)

    def test_standalone_errors_hide_argument_values(self) -> None:
        for name, args in CASES:
            with self.subTest(name=name):
                result = self.execute([MODULES[name], *args])
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertNotIn(CANARY.encode(), result.stdout + result.stderr)
                self.assertIn(b"invalid arguments; see --help", result.stderr)

    def test_product_preview_errors_hide_argument_values(self) -> None:
        for name, args in CASES:
            with self.subTest(name=name):
                result = self.execute(["coverwhy_product_preview", name, *args])
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertNotIn(CANARY.encode(), result.stdout + result.stderr)

    def test_help_and_supported_invocation_preserved(self) -> None:
        valid = {
            "terraform": ["inspect", "examples/tfplan/base.json", "--json"],
            "kubernetes": ["compare", "examples/kube-changes/base.json", "examples/kube-changes/candidate.json", "--json"],
            "footprint": ["--format", "esbuild", "examples/footprint/esbuild-before.json", "--json"],
        }
        for name, args in valid.items():
            with self.subTest(name=name):
                help_ = self.execute(["coverwhy_product_preview", name, "--help"])
                self.assertEqual(help_.returncode, 0, help_.stderr)
                self.assertIn(b"usage:", help_.stdout)
                result = self.execute(["coverwhy_product_preview", name, *args])
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIsInstance(json.loads(result.stdout), dict)


if __name__ == "__main__":
    unittest.main()
