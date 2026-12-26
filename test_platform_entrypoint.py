"""Integration of the offline launcher, existing commands and packaged assets."""
from __future__ import annotations

import ast
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import coverwhy_platform as platform
from coverwhy_preview_resources import example_path, workbench_path
from coverwhy_workspace.formats import identify


ROOT = Path(__file__).resolve().parent
CANARY = "PRIVATE_PLATFORM_OPTION_31"


class PlatformTests(unittest.TestCase):
    def run_module(self, module: str, *argv: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-m", module, *argv], cwd=ROOT,
                              capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=30, check=False)

    def test_catalog_is_static_and_does_not_discover_or_import_user_data(self) -> None:
        out = io.StringIO()
        with mock.patch.object(platform.importlib, "import_module", side_effect=AssertionError), contextlib.redirect_stdout(out):
            self.assertEqual(platform.main(["catalog", "--json"]), 0)
        data = json.loads(out.getvalue())
        self.assertFalse(data["published_release_claim"])
        self.assertEqual(data["schema"], 1)
        self.assertEqual([row["command"] for row in data["workflows"]], list(platform.WORKFLOWS))
        self.assertEqual(len(data["workflows"]), len(set(row["command"] for row in data["workflows"])))
        self.assertIn("workspace", platform.WORKFLOWS)

    def test_help_and_private_unknown_command(self) -> None:
        for route in platform.WORKFLOWS:
            with self.subTest(route=route):
                self.assertEqual(self.run_module("coverwhy_platform", route, "--help").returncode, 0)
        for argv in ((CANARY,), ("catalog", CANARY), ("demo", CANARY)):
            result = self.run_module("coverwhy_platform", *argv)
            self.assertEqual(result.returncode, 2)
            self.assertNotIn(CANARY, result.stdout + result.stderr)

    def test_saved_coverage_legacy_parity_preserves_gate(self) -> None:
        base, head = str(example_path("base.out")), str(example_path("head.out"))
        for extra, expected in ((["--json"], 0), (["--json", "--min-coverage", "99"], 1)):
            with self.subTest(extra=extra):
                original = self.run_module("coverwhy", base, head, *extra)
                routed = self.run_module("coverwhy_platform", "coverage", base, head, *extra)
                self.assertEqual(original.returncode, expected, original.stderr)
                self.assertEqual(routed.returncode, expected, routed.stderr)
                self.assertEqual(json.loads(original.stdout), json.loads(routed.stdout))

    def test_junit_strict_gate_and_advisory_diagnose_remain_separate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base, head = Path(directory) / "base.xml", Path(directory) / "head.xml"
            base.write_text('<testsuite name="suite" tests="1" failures="0"><testcase name="x" classname="C"/></testsuite>', encoding="utf-8")
            head.write_text('<testsuite name="suite" tests="1" failures="1"><testcase name="x" classname="C"><failure message="example">safe synthetic detail</failure></testcase></testsuite>', encoding="utf-8")
            args = (str(base), str(head), "--comparable", "--fail-on-regression", "--json")
            direct = self.run_module("testhealth", *args)
            routed = self.run_module("coverwhy_platform", "tests", *args)
            self.assertEqual(direct.returncode, 1, direct.stderr)
            self.assertEqual(routed.returncode, 1, routed.stderr)
            self.assertEqual(json.loads(direct.stdout), json.loads(routed.stdout))
            diagnose = self.run_module("coverwhy_platform", "tests", "diagnose", str(head), "--json")
            self.assertEqual(diagnose.returncode, 0, diagnose.stderr)
            self.assertEqual(json.loads(diagnose.stdout)["counts"]["failed"], 1)

    def test_workspace_private_reader_works_with_integrated_junit_engine(self) -> None:
        path = example_path("workspace-kits/python/head/reports/junit.xml")
        data = path.read_bytes()
        # Recognition uses strict bounded bytes, not reopening the checked path.
        with mock.patch("builtins.open", side_effect=AssertionError), mock.patch.object(Path, "open", side_effect=AssertionError):
            self.assertEqual(identify(data), ("junit", "tests", ""))
        report = self.run_module("coverwhy_platform", "tests", "diagnose", str(path), "--json")
        self.assertEqual(report.returncode, 0, report.stderr)
        self.assertEqual(json.loads(report.stdout)["counts"]["tests"], 2)
        # A malformed strict aggregate must not be recognized merely because
        # the broader advisory test diagnosis supports more producer evidence.
        contradictory = b'<testsuite name="x" tests="2"><testcase name="x" classname="C"/></testsuite>'
        with self.assertRaises(ValueError):
            identify(contradictory)

    def test_workspace_pair_remains_advisory_and_source_probe_is_isolated(self) -> None:
        base = str(example_path("workspace-kits/python/base"))
        head = str(example_path("workspace-kits/python/head"))
        response = self.run_module("coverwhy_platform", "workspace", "pair", base, head, "--json")
        self.assertEqual(response.returncode, 0, response.stderr)
        report = json.loads(response.stdout)
        self.assertFalse(report["partial"])
        self.assertEqual(report["kind"], "pair")
        self.assertEqual(len([row for row in report["matches"] if row["status"] == "exact"]), 2)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "coverwhy.py").write_text('raise RuntimeError("FORBIDDEN_USER_PROJECT_IMPORT")', encoding="utf-8")
            (root / "coverage.out").write_bytes(example_path("base.out").read_bytes())
            scan = self.run_module("coverwhy_platform", "workspace", "scan", str(root), "--json")
            self.assertEqual(scan.returncode, 0, scan.stderr)
            self.assertNotIn("FORBIDDEN_USER_PROJECT_IMPORT", scan.stdout + scan.stderr)
            self.assertEqual(len(json.loads(scan.stdout)["reports"]), 1)

    def test_doctor_route_reports_current_evidence_without_comparison(self) -> None:
        result = self.run_module("coverwhy_platform", "doctor", str(example_path("workspace-kits/go/head")), "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        current = json.loads(result.stdout)
        self.assertEqual(current["schema"], "coverwhy-doctor-v1")
        self.assertEqual(current["status"], "current")
        self.assertEqual((current["metrics"]["covered"], current["metrics"]["measured"]), (3, 3))
        self.assertFalse(current["scope_confirmed_by_user"])

    def test_real_ci_doctor_support_report_feeds_explicit_pr_health_adapter(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            report_path = Path(directory) / "support.json"
            response = self.run_module("coverwhy_platform", "ci", "--manifest",
                                       str(example_path("ci-doctor/after.json")), "--before",
                                       str(example_path("ci-doctor/before.json")), "--support")
            self.assertEqual(response.returncode, 0, response.stderr)
            data = json.loads(response.stdout)
            report_path.write_text(json.dumps(data), encoding="utf-8")
            review = self.run_module("coverwhy_platform", "pr-health", "--expect", "ci-doctor",
                                     "--expect", "tests", "--report", "ci-doctor", str(report_path), "--json")
            self.assertEqual(review.returncode, 0, review.stderr)
            summary = json.loads(review.stdout)
            self.assertEqual(summary["schema"], "coverwhy-pr-health-v1")
            self.assertEqual(summary["counts"]["missing"], 1)
            self.assertEqual(summary["counts"]["invalid"], 0)
            self.assertTrue(summary["advisory_only"])
            self.assertFalse(summary["scope_attested_by_user"])

    def test_platform_baseline_is_local_but_existing_network_command_not_removed(self) -> None:
        with mock.patch.object(platform.importlib, "import_module", side_effect=AssertionError):
            result = platform.main(["baseline", "fetch-artifact", CANARY])
        self.assertEqual(result, 2)
        original = self.run_module("baseline", "--help")
        self.assertEqual(original.returncode, 0)
        self.assertIn("fetch-artifact", original.stdout)

    def test_trusted_example_resolution_does_not_escape(self) -> None:
        self.assertTrue(example_path("binary-sizes/before.size.txt").is_file())
        for path in ("", "../a", "/tmp/a", "a/../../b", "a\\b", "C:a"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                example_path(path)

    def test_package_inventory_is_explicit_and_assets_are_not_executable_examples(self) -> None:
        manifest = json.loads((ROOT / "tests/platform_package_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["version"], "0.8.0rc1")
        self.assertEqual(manifest["requires_dist"], [])
        self.assertEqual(manifest["scripts"]["coverwhy"], "coverwhy:main")
        self.assertEqual(manifest["scripts"]["coverwhy-tests"], "testhealth:main")
        self.assertEqual(manifest["scripts"]["coverwhy-baseline"], "baseline:main")
        self.assertEqual(manifest["scripts"]["coverwhy-platform"], "coverwhy_platform:main")
        files = manifest["files"]
        self.assertIn("coverwhy_workspace/formats.py", files)
        self.assertIn("coverwhy_preview_assets/web-quality/LICENSE-Lighthouse.txt", files)
        self.assertIn("coverwhy_preview_assets/package-artifacts/candidate.whl", files)
        self.assertIn("coverwhy_workbench_assets/product-diagnostics-workbench.html", files)
        self.assertNotIn("editor/coverwhy-vscode/package.json", files)
        for installed, source in files.items():
            with self.subTest(source=source):
                path = ROOT / source
                self.assertTrue(path.is_file())
                if source.endswith(".py"):
                    ast.parse(path.read_text(encoding="utf-8"), filename=source, feature_version=(3, 9))
                if installed.startswith("coverwhy_preview_assets/") and not installed.endswith("/__init__.py"):
                    self.assertNotIn(path.suffix, (".py", ".sh", ".go", ".c", ".yml", ".yaml"))

    def test_workbench_is_a_local_path_not_an_automatic_browser_launch(self) -> None:
        result = self.run_module("coverwhy_platform", "workbench", "--path")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(workbench_path().resolve().as_uri(), result.stdout)
        self.assertTrue((workbench_path().parent / "product-workbench" / "workbench.js").is_file())
        self.assertTrue((workbench_path().parent / "index.html").is_file())
        result = self.run_module("coverwhy_platform", "editor", "--path")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(ROOT / "editor" / "coverwhy-vscode"), result.stdout)
        entry = next(row for row in platform.catalog()["workflows"] if row["command"] == "editor")
        self.assertEqual(entry["availability"], "source checkout only")

    def test_source_demo_invokes_real_workflows(self) -> None:
        response = self.run_module("coverwhy_platform", "demo")
        self.assertEqual(response.returncode, 0, response.stderr)
        self.assertIn("covered statements did not increase", response.stdout)
        self.assertIn("Found 2 usable report(s).", response.stdout)
        self.assertIn("Doctor: 3 of 3 recorded statements covered", response.stdout)
        self.assertIn("PR health: 2 review observation rows, 1 expected evidence row missing", response.stdout)
        self.assertIn("Candidate expected inventory matched 7/7 files.", response.stdout)
        self.assertIn("not real-user adoption", response.stdout)


if __name__ == "__main__":
    unittest.main()
