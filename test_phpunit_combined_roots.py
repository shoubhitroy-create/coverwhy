"""PHPUnit-style absolute paths must be comparable in the combined CLI."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent


class PHPUnitRoots(unittest.TestCase):
    def test_combined_root_options_use_same_test_matcher_as_compare(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, prefix, outcome, changed in (
                ("base", "/build/old", "", "testRemoved"),
                ("head", "/build/new", '<failure message="controlled"/>', "testAdded"),
            ):
                (root / (name + ".xml")).write_text(
                    f'<testsuites><testsuite name="HealthTest" tests="2" '
                    f'failures="{int(bool(outcome))}" errors="0" skipped="0">'
                    f'<testcase classname="HealthTest" name="testRegression" '
                    f'file="{prefix}/HealthTest.php">{outcome}</testcase>'
                    f'<testcase classname="HealthTest" name="{changed}" '
                    f'file="{prefix}/HealthTest.php"/></testsuite></testsuites>',
                    encoding="utf-8",
                )
                (root / (name + ".out")).write_text(
                    "mode: set\nx.go:1.1,1.2 1 1\n", encoding="utf-8"
                )

            def invoke(*args):
                return subprocess.run(
                    [sys.executable, "-B", "-m", "testhealth", *args],
                    cwd=HERE, capture_output=True, text=True,
                )

            reports = [str(root / "base.xml"), str(root / "head.xml")]
            coverage = [str(root / "base.out"), str(root / "head.out")]
            roots = ["--base-file-root", "/build/old", "--head-file-root", "/build/new"]
            compare = invoke("compare", *reports, *roots, "--json")
            combined = invoke("changes", "--tests", *reports, "--coverage", *coverage, *roots, "--json")
            self.assertEqual((compare.returncode, combined.returncode), (0, 0))
            result = json.loads(combined.stdout)
            self.assertEqual(result["tests"], json.loads(compare.stdout))
            self.assertEqual(len(result["tests"]["outcomes"]["newly_failing"]), 1)
            self.assertEqual(len(result["tests"]["scope"]["missing"]), 1)
            self.assertEqual(len(result["tests"]["scope"]["added"]), 1)
            self.assertNotEqual(result["tests"], json.loads(invoke("changes", "--tests", *reports, "--json").stdout)["tests"])

            invalid = invoke("changes", "--coverage", *coverage, *roots, "--json")
            self.assertEqual(invalid.returncode, 2)
            self.assertIn("apply only with --tests", invalid.stderr)
