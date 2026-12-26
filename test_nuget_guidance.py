"""NuGet input remains unsupported; only the recovery guidance is specialized."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import coverwhy
import coverwhy_dependencies

ROOT = Path(__file__).resolve().parent
CANARY = "Synthetic.PrivatePackage.Canary"
MANIFESTS = {
    "packages.config": ('<?xml version="1.0" encoding="utf-8"?>\n<packages>'
                        f'<package id="{CANARY}" version="13.0.3" targetFramework="net48" />'
                        '</packages>\n'),
    "packages.lock.json": json.dumps({"version": 1, "dependencies": {"net8.0": {
        CANARY: {"type": "Direct", "requested": "[13.0.3, )", "resolved": "13.0.3", "contentHash": "synthetic"}}}}),
    "Example.csproj": ('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework>'
                       '</PropertyGroup><ItemGroup>' + f'<PackageReference Include="{CANARY}" Version="13.0.3" />'
                       '</ItemGroup></Project>'),
    "Example.nuspec": ('<?xml version="1.0"?><package xmlns="http://schemas.microsoft.com/packaging/2013/05/nuspec.xsd">'
                       f'<metadata><id>{CANARY}</id><version>1.0.0</version><authors>Fixture</authors>'
                       '<description>Controlled example</description></metadata></package>'),
}


class NuGetGuidanceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="coverwhy-nuget-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def put(self, name, content):
        path = self.root / name
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
        return path

    def cli(self, *args):
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"}
        return subprocess.run([sys.executable, "-B", "-m", "coverwhy_platform", *map(str, args)],
                              cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8",
                              timeout=20, check=False)

    @staticmethod
    def native_tool(name):
        return "Get-Package" if name == "packages.config" else "metadata and declared dependencies" if name.endswith(".nuspec") else "dotnet package list --include-transitive --no-restore"

    def test_actual_dependency_cli_refuses_nuget_without_pretending_python_or_npm_input(self):
        for name, content in MANIFESTS.items():
            path = self.put(name, content)
            with self.subTest(name=name):
                result = self.cli("diagnostics", "dependencies", "compare", path, path, "--json")
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertIn("NuGet package inputs are not supported", result.stderr)
                self.assertIn(self.native_tool(name), result.stderr)
                self.assertNotIn("Python snapshot line", result.stderr)
                self.assertNotIn("npm package-lock version", result.stderr)
                self.assertNotIn(CANARY, result.stderr)
                self.assertNotIn(str(path), result.stderr)

    def test_actual_coverage_cli_refuses_nuget_without_python_report_advice(self):
        for name, content in MANIFESTS.items():
            path = self.put(name, content)
            with self.subTest(name=name):
                result = self.cli("coverage", path, path, "--json")
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertIn("NuGet package inputs are unsupported", result.stderr)
                self.assertIn("export a saved Cobertura coverage report", result.stderr)
                self.assertIn(self.native_tool(name), result.stderr)
                self.assertNotIn("'meta' object in coverage.py JSON", result.stderr)
                self.assertNotIn(CANARY, result.stderr)

    def test_actual_doctor_file_json_retains_unavailable_status_and_targeted_next_steps(self):
        for name, content in MANIFESTS.items():
            path = self.put(name, content)
            with self.subTest(name=name):
                result = self.cli("doctor", "--file", path, "--json")
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stderr, "")
                data = json.loads(result.stdout)
                self.assertEqual((data["schema"], data["mode"], data["status"], data["signature"], data["metrics"]),
                                 ("coverwhy-doctor-v1", "file", "unusable", None, {}))
                self.assertFalse(data["scope_confirmed_by_user"])
                self.assertTrue(data["advisory_only"])
                self.assertIn("NuGet package inputs are unsupported", " ".join(data["review_reasons"]))
                self.assertIn(self.native_tool(name), " ".join(data["next_steps"]))
                self.assertNotIn("coverage json", " ".join(data["next_steps"]))
                self.assertNotIn(CANARY, result.stdout)
                self.assertNotIn(str(path), result.stdout)

    def test_valid_coverage_and_python_pins_with_unusual_nuget_filenames_still_work(self):
        # Input acceptance never comes from the name or diagnostic helper.
        valid = (ROOT / "examples/python-head.json").read_bytes()
        oddly_named = self.put("packages.lock.json", valid)
        self.assertEqual(coverwhy.read_profile(oddly_named), coverwhy.read_profile(ROOT / "examples/python-head.json"))
        result = self.cli("doctor", "--file", oddly_named, "--json")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)["status"], "current")
        pin_path = self.put("packages.config", "sample-pkg==1.0\n")
        same = self.put("requirements.txt", "sample-pkg==1.0\n")
        self.assertEqual(coverwhy_dependencies.read_snapshot(str(pin_path)), coverwhy_dependencies.read_snapshot(str(same)))
        good_xml = (ROOT / "tests/scenarios/runner-upgrade/base.cobertura.xml").read_bytes()
        xml_path = self.put("example.csproj", good_xml)
        self.assertEqual(coverwhy.read_profile(xml_path), coverwhy.read_profile(ROOT / "tests/scenarios/runner-upgrade/base.cobertura.xml"))
        result = self.cli("coverage", xml_path, xml_path, "--json")
        self.assertEqual(result.returncode, 0)

    def test_actual_non_nuget_recovery_and_unknown_format_behaviour_retained(self):
        malformed_pin = self.put("requirements.txt", "sample-pkg>=1.0\n")
        dep = self.cli("diagnostics", "dependencies", "compare", malformed_pin, malformed_pin, "--json")
        self.assertEqual(dep.returncode, 2)
        self.assertIn("Python snapshot line 1 is not an explicit name==version pin", dep.stderr)
        not_a_report = self.put("unknown.json", '{"foreign":1}')
        cov = self.cli("coverage", not_a_report, not_a_report, "--json")
        self.assertEqual(cov.returncode, 2)
        self.assertIn("missing or invalid 'meta' object in coverage.py JSON", cov.stderr)
        doc = self.cli("doctor", "--file", not_a_report, "--json")
        self.assertEqual(doc.returncode, 2)
        self.assertIn("Python: export coverage.json with coverage json", " ".join(json.loads(doc.stdout)["next_steps"]))
        renamed = self.put("arbitrary.xml", MANIFESTS["packages.config"])
        self.assertIsNone(coverwhy._nuget_input_kind(renamed, renamed.read_bytes()))
        self.assertIsNone(coverwhy._nuget_input_kind("packages.lock.json", '{"meta":{},"files":{}}'))
        self.assertIsNone(coverwhy._nuget_input_kind("packages.config", "sample-pkg>=1.0"))


if __name__ == "__main__":
    unittest.main()
