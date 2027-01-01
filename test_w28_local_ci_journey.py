"""Formal test suite for the W28 local CI journey (Workstream D).

Exercises all 6 scenarios against W28's real modules:
  - examples/selected-job-aggregate/{capture.py,review.py}
  - coverwhy_test_analytics.py (--group-manifest, --same-scope, --json, --show-shards)
  - coverwhy_policy.py (--config, --json, --save-snapshot, --baseline)

Verifies POSIX run_journey.sh from a fresh temp dir outside the checkout,
performs static checks on run_journey.ps1 and parses it if pwsh is installed,
verifies mixed Go statement + Python line baseline stays null, covers all
four grouped JUnit shard states (observed, missing, unavailable, duplicate),
checks zero source mutation, single-use output collisions, redaction, zero
network imports, and linking-not-duplicating local-pr-review / coverwhy_doctor.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent
SCRIPT = REPO_ROOT / "scripts" / "w28_local_ci_journey.py"
EXAMPLE_DIR = REPO_ROOT / "examples" / "w28-local-ci-journey"
FIXTURE_DIR = EXAMPLE_DIR / "fixture"
INVENTORY_PATH = EXAMPLE_DIR / "expected_inventory.json"
RUN_SH = EXAMPLE_DIR / "run_journey.sh"
RUN_PS1 = EXAMPLE_DIR / "run_journey.ps1"
GUIDE_MD = REPO_ROOT / "docs" / "w28-local-ci-journey-guide.md"
EXAMPLE_README = EXAMPLE_DIR / "README.md"

sys.path.insert(0, str(REPO_ROOT / "scripts"))
import w28_local_ci_journey as journey  # noqa: E402


def _tree_hashes(root: Path) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            rel = path.relative_to(root).as_posix()
            hashes[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return hashes


def _run_script(*args: str, cwd: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT), *args],
        cwd=str(cwd),
        env=env if env is not None else os.environ.copy(),
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
    )


class TestW28LocalCIJourney(unittest.TestCase):
    _tmpdir: tempfile.TemporaryDirectory[str]
    _base: Path
    _fixture_before: dict[str, str]
    _runs: dict[str, tuple[subprocess.CompletedProcess[str], Path, dict]]

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="w28-journey-test-")
        cls._base = Path(cls._tmpdir.name)
        cls._fixture_before = _tree_hashes(EXAMPLE_DIR)
        cls._runs = {}
        outside = cls._base / "outside-cwd"
        outside.mkdir()
        env = os.environ.copy()
        env["FAKE_API_TOKEN"] = "w28-secret-token-should-never-leak"
        env["CLOUD_SECRET_KEY"] = "w28-secret-key-should-never-leak"

        for scenario in ("full_pass", "partial_group", "duplicate_shard", "native_failure"):
            out_dir = cls._base / scenario
            proc = _run_script("--scenario", scenario, "--out-dir", str(out_dir), cwd=outside, env=env)
            receipt = json.loads((out_dir / "receipt.json").read_text(encoding="utf-8"))
            cls._runs[scenario] = (proc, out_dir, receipt)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmpdir.cleanup()

    # --- Full pass end-to-end & W28 module delegation ---

    def test_01_full_pass_exit_and_schema(self) -> None:
        proc, _out_dir, receipt = self._runs["full_pass"]
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertEqual(receipt["schema"], "coverwhy-local-ci-journey-v1")
        self.assertEqual(receipt["status"], "passed")
        self.assertEqual(receipt["exits"]["native_test_exit"], 0)
        self.assertEqual(receipt["exits"]["selected_job_capture_exit"], 0)
        self.assertEqual(receipt["exits"]["selected_job_review_exit"], 0)
        self.assertEqual(receipt["exits"]["test_analytics_exit"], 0)
        self.assertEqual(receipt["exits"]["coverage_gate_exit"], 0)
        self.assertEqual(receipt["exits"]["overall_exit"], 0)
        self.assertFalse(receipt["network_used"])
        self.assertFalse(receipt["source_checkout_mutated"])

    def test_02_full_pass_invokes_real_w28_modules(self) -> None:
        _proc, out_dir, receipt = self._runs["full_pass"]
        self.assertEqual(
            receipt["w28_modules_invoked"],
            [
                "examples/selected-job-aggregate/capture.py",
                "examples/selected-job-aggregate/review.py",
                "coverwhy_test_analytics.py",
                "coverwhy_policy.py",
            ],
        )
        for rel in (
            "reports/selected-jobs.json",
            "reports/selected-job-review.json",
            "reports/test-analytics.json",
            "reports/test-analytics-shards.txt",
            "reports/policy.json",
            "reports/policy-mixed-baseline.json",
        ):
            self.assertTrue((out_dir / rel).is_file(), f"missing expected output {rel}")

    def test_03_selected_job_manifest_hashes_and_separate_units(self) -> None:
        _proc, out_dir, receipt = self._runs["full_pass"]
        manifest = json.loads((out_dir / "reports/selected-jobs.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["schema_version"], 1)
        self.assertEqual(manifest["expected_jobs"], ["py-shard-a", "py-shard-b", "go-unit"])
        for name in manifest["expected_jobs"]:
            self.assertRegex(manifest["jobs"][name]["sha256"], r"^[0-9a-f]{64}$")
            self.assertRegex(manifest["jobs"][name]["configuration"], r"^[0-9a-f]{64}$")
        agg = receipt["steps"]["selected_job_aggregate"]
        self.assertEqual(agg["by_format"]["coverage-py"]["unit"], "lines")
        self.assertEqual((agg["by_format"]["coverage-py"]["covered"], agg["by_format"]["coverage-py"]["measured"]), (4, 4))
        self.assertEqual(agg["python_branches"]["covered"], 2)
        self.assertEqual(agg["python_branches"]["measured"], 2)
        self.assertEqual(agg["by_format"]["go"]["unit"], "statements")
        self.assertEqual((agg["by_format"]["go"]["covered"], agg["by_format"]["go"]["measured"]), (2, 3))
        self.assertEqual(agg["excluded_statement_flags"], ["go-unit"])
        self.assertFalse(agg["go_branches_available"])

    def test_04_mixed_go_python_policy_and_baseline_stay_null(self) -> None:
        _proc, out_dir, receipt = self._runs["full_pass"]
        pol = receipt["steps"]["coverage_policy"]
        self.assertEqual(pol["verdict"], "pass")
        self.assertEqual(pol["total_scope"]["status"], "mixed_units")
        self.assertIsNone(pol["total_scope"]["unit"])
        self.assertIsNone(pol["total_scope"]["covered"])
        self.assertIsNone(pol["total_scope"]["measured"])
        self.assertIsNone(pol["total_scope"]["percent"])

        mixed = receipt["steps"]["mixed_baseline_check"]
        self.assertEqual(mixed["exit_code"], 1)
        self.assertEqual(mixed["total_status"], "mixed_units")
        self.assertIsNone(mixed["total_percent"])
        self.assertIsNone(mixed["mixed_component_percent"])
        for scope in ("total", "component:mixed"):
            self.assertEqual(mixed["max_drop_checks"][scope]["status"], "inconclusive")
            self.assertIsNone(mixed["max_drop_checks"][scope]["baseline"])
            self.assertIsNone(mixed["max_drop_checks"][scope]["actual"])
        for scope in ("flag:go", "flag:python", "component:go", "component:python"):
            self.assertEqual(mixed["max_drop_checks"][scope]["status"], "pass")

        raw_mixed = json.loads((out_dir / "reports/policy-mixed-baseline.json").read_text(encoding="utf-8"))
        self.assertIsNone(raw_mixed["scopes"]["total"]["percent"])
        self.assertIsNone(raw_mixed["scopes"]["component:mixed"]["percent"])

    def test_05_grouped_junit_full_pass_all_observed(self) -> None:
        _proc, out_dir, receipt = self._runs["full_pass"]
        ta = receipt["steps"]["grouped_junit_analytics"]
        self.assertEqual(ta["schema"], "coverwhy-local-test-shards-v1")
        self.assertEqual(ta["status"], "observations")
        self.assertEqual(ta["run_counts"]["observed"], 2)
        for run in ta["runs"]:
            self.assertEqual(run["state"], "observed")
            self.assertEqual(run["shards"], {"py-shard-a": "observed", "py-shard-b": "observed"})
        shards_txt = (out_dir / "reports/test-analytics-shards.txt").read_text(encoding="utf-8")
        self.assertIn('Run 1 shard "py-shard-a": observed', shards_txt)
        self.assertIn('Run 2 shard "py-shard-b": observed', shards_txt)

    def test_06_grouped_junit_manifest_has_no_parent_traversal(self) -> None:
        _proc, out_dir, _receipt = self._runs["full_pass"]
        manifest = json.loads((out_dir / "reports/junit-group-manifest.json").read_text(encoding="utf-8"))
        for run in manifest["runs"]:
            for rel_path in run.values():
                self.assertNotIn("..", Path(rel_path).parts)
                self.assertFalse(Path(rel_path).is_absolute())

    # --- Failure & partial scenarios ---

    def test_07_partial_group_refuses_partial_aggregate_and_marks_missing(self) -> None:
        proc, out_dir, receipt = self._runs["partial_group"]
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(receipt["status"], "partial_group")
        self.assertEqual(receipt["exits"]["selected_job_capture_exit"], 2)
        self.assertIsNone(receipt["exits"]["selected_job_review_exit"])
        self.assertEqual(receipt["exits"]["coverage_gate_exit"], 1)
        self.assertFalse((out_dir / "reports/selected-jobs.json").exists())
        ta = receipt["steps"]["grouped_junit_analytics"]
        self.assertEqual(ta["runs"][1]["state"], "partial")
        self.assertIn("missing_shard", ta["runs"][1]["issues"])
        self.assertEqual(ta["runs"][1]["shards"]["py-shard-b"], "missing")
        self.assertEqual(ta["runs"][1]["shards"]["py-shard-a"], "observed")
        shards_txt = (out_dir / "reports/test-analytics-shards.txt").read_text(encoding="utf-8")
        self.assertIn('Run 2 shard "py-shard-b": missing', shards_txt)
        self.assertIn("partial_shard_group", [d["code"] for d in receipt["diagnostics"]])

    def test_08_duplicate_shard_detected_by_real_test_analytics(self) -> None:
        proc, out_dir, receipt = self._runs["duplicate_shard"]
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(receipt["status"], "duplicate_shard")
        ta = receipt["steps"]["grouped_junit_analytics"]
        self.assertEqual(ta["runs"][1]["state"], "partial")
        self.assertIn("same_report_bytes", ta["runs"][1]["issues"])
        self.assertEqual(ta["runs"][1]["shards"]["py-shard-b"], "duplicate")
        self.assertEqual(ta["runs"][1]["shards"]["py-shard-a"], "observed")
        ta_raw = json.loads((out_dir / "reports/test-analytics.json").read_text(encoding="utf-8"))
        self.assertIsNotNone(ta_raw["runs"][1]["shards"]["py-shard-b"]["duplicate_of"])
        shards_txt = (out_dir / "reports/test-analytics-shards.txt").read_text(encoding="utf-8")
        self.assertIn('Run 2 shard "py-shard-b": duplicate', shards_txt)

    def test_09_native_failure_retains_artifacts_and_never_masked_by_coverage(self) -> None:
        proc, out_dir, receipt = self._runs["native_failure"]
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(receipt["status"], "native_failed")
        self.assertEqual(receipt["exits"]["native_test_exit"], 1)
        self.assertEqual(receipt["exits"]["coverage_gate_exit"], 0)
        self.assertEqual(receipt["exits"]["selected_job_capture_exit"], 0)
        self.assertEqual(receipt["exits"]["overall_exit"], 1)
        retained = receipt["steps"]["native_execution"]["artifacts_retained"]
        self.assertEqual(retained, {"py-shard-a": True, "py-shard-b": True, "go-unit": True})
        self.assertTrue((out_dir / "workspace/artifacts/py-shard-a/coverage.json").is_file())
        self.assertTrue((out_dir / "workspace/artifacts/py-shard-a/junit.xml").is_file())
        ta_raw = json.loads((out_dir / "reports/test-analytics.json").read_text(encoding="utf-8"))
        self.assertEqual(ta_raw["runs"][1]["shards"]["py-shard-a"]["recorded"]["outcomes"]["failure"], 1)
        self.assertIn("native_test_failure", [d["code"] for d in receipt["diagnostics"]])

    def test_10_grouped_junit_unavailable_shard_state_direct(self) -> None:
        """Directly exercise W28's 'unavailable' shard state on a corrupt XML report."""
        _proc, full_dir, _receipt = self._runs["full_pass"]
        with tempfile.TemporaryDirectory(prefix="w28-unavail-") as tmp:
            root = Path(tmp)
            (root / "r1").mkdir()
            (root / "r2").mkdir()
            shutil.copyfile(full_dir / "reports/junit-runs/run_01/py-shard-a.xml", root / "r1/a.xml")
            shutil.copyfile(full_dir / "reports/junit-runs/run_01/py-shard-b.xml", root / "r1/b.xml")
            shutil.copyfile(full_dir / "reports/junit-runs/run_02/py-shard-a.xml", root / "r2/a.xml")
            (root / "r2/b.xml").write_text("<not-valid-xml", encoding="utf-8")
            manifest = root / "runs.json"
            manifest.write_text(
                json.dumps(
                    {
                        "expected_shards": ["py-shard-a", "py-shard-b"],
                        "runs": [
                            {"py-shard-a": "r1/a.xml", "py-shard-b": "r1/b.xml"},
                            {"py-shard-a": "r2/a.xml", "py-shard-b": "r2/b.xml"},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            env = {**os.environ, "PYTHONPATH": str(REPO_ROOT), "PYTHONDONTWRITEBYTECODE": "1"}
            res = subprocess.run(
                [sys.executable, "-B", "-m", "coverwhy_test_analytics", "--same-scope", "--group-manifest", str(manifest), "--json"],
                cwd=str(REPO_ROOT),
                env=env,
                capture_output=True,
                text=True,
                check=False,
                timeout=60,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            doc = json.loads(res.stdout)
            self.assertEqual(doc["runs"][1]["shards"]["py-shard-b"]["state"], "unavailable")
            self.assertEqual(doc["runs"][1]["state"], "partial")

    def test_11_wrong_workspace_scenario_and_diagnostic(self) -> None:
        out_dir = self._base / "wrong_workspace"
        proc = _run_script("--scenario", "wrong_workspace", "--out-dir", str(out_dir), cwd=self._base)
        self.assertEqual(proc.returncode, 2)
        receipt = json.loads((out_dir / "receipt.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["status"], "preflight_failed")
        self.assertEqual(receipt["diagnostics"][0]["code"], "wrong_workspace")
        self.assertTrue(receipt["diagnostics"][0]["hint"])

    def test_12_missing_tool_scenario_and_diagnostic(self) -> None:
        out_dir = self._base / "missing_tool"
        proc = _run_script("--scenario", "missing_tool", "--out-dir", str(out_dir), cwd=self._base)
        self.assertEqual(proc.returncode, 2)
        receipt = json.loads((out_dir / "receipt.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["status"], "preflight_failed")
        self.assertEqual(receipt["diagnostics"][0]["code"], "missing_tool")
        self.assertIn("go", receipt["diagnostics"][0]["message"].lower())

    def test_13_real_missing_go_binary_diagnostic(self) -> None:
        out_dir = self._base / "real_missing_go"
        proc = _run_script("--out-dir", str(out_dir), "--go-cmd", "/nonexistent/go-binary", cwd=self._base)
        self.assertEqual(proc.returncode, 2)
        receipt = json.loads((out_dir / "receipt.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["diagnostics"][0]["code"], "missing_tool")

    def test_14_real_wrong_fixture_dir_diagnostic(self) -> None:
        empty_dir = self._base / "empty_fixture"
        empty_dir.mkdir()
        out_dir = self._base / "real_wrong_ws"
        proc = _run_script("--out-dir", str(out_dir), "--fixture-dir", str(empty_dir), cwd=self._base)
        self.assertEqual(proc.returncode, 2)
        receipt = json.loads((out_dir / "receipt.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["diagnostics"][0]["code"], "wrong_workspace")
        self.assertIn("pyapp/calc.py", receipt["diagnostics"][0]["message"])

    def test_15_real_missing_inventory_diagnostic(self) -> None:
        out_dir = self._base / "real_missing_inv"
        proc = _run_script("--out-dir", str(out_dir), "--inventory", str(self._base / "missing.json"), cwd=self._base)
        self.assertEqual(proc.returncode, 2)
        receipt = json.loads((out_dir / "receipt.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["diagnostics"][0]["code"], "missing_report")

    def test_16_real_wrong_repo_root_diagnostic(self) -> None:
        fake_root = self._base / "fake_repo"
        fake_root.mkdir()
        out_dir = self._base / "real_wrong_repo"
        proc = _run_script("--out-dir", str(out_dir), "--repo-root", str(fake_root), cwd=self._base)
        self.assertEqual(proc.returncode, 2)
        receipt = json.loads((out_dir / "receipt.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["diagnostics"][0]["code"], "wrong_workspace")

    # --- Output safety, redaction, zero mutation, zero network ---

    def test_17_refuses_existing_nonempty_dir_and_file(self) -> None:
        existing_dir = self._base / "existing_nonempty"
        existing_dir.mkdir()
        (existing_dir / "keep.txt").write_text("do not delete", encoding="utf-8")
        proc_dir = _run_script("--out-dir", str(existing_dir), cwd=self._base)
        self.assertEqual(proc_dir.returncode, 2)
        self.assertIn("output_dir_exists", proc_dir.stderr)
        self.assertEqual((existing_dir / "keep.txt").read_text(encoding="utf-8"), "do not delete")

        existing_file = self._base / "existing_file"
        existing_file.write_text("sentinel", encoding="utf-8")
        proc_file = _run_script("--out-dir", str(existing_file), cwd=self._base)
        self.assertEqual(proc_file.returncode, 2)
        self.assertIn("output_dir_exists", proc_file.stderr)
        self.assertEqual(existing_file.read_text(encoding="utf-8"), "sentinel")

    def test_18_refuses_symlink_out_dir(self) -> None:
        target = self._base / "sym_target"
        target.mkdir()
        link = self._base / "sym_link"
        link.symlink_to(target)
        proc = _run_script("--out-dir", str(link), cwd=self._base)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("output_dir_symlink", proc.stderr)

    def test_19_refuses_missing_parent_dir(self) -> None:
        out_dir = self._base / "no-such-parent" / "child"
        proc = _run_script("--out-dir", str(out_dir), cwd=self._base)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("output_parent_missing", proc.stderr)

    def test_20_zero_source_mutation_across_all_scenarios(self) -> None:
        after = _tree_hashes(EXAMPLE_DIR)
        self.assertEqual(self._fixture_before, after)

    def test_21_redaction_no_home_or_secrets_in_receipts(self) -> None:
        home = str(Path.home())
        for scenario, (proc, out_dir, _receipt) in self._runs.items():
            raw = (out_dir / "receipt.json").read_text(encoding="utf-8")
            for blob in (raw, proc.stdout):
                if home and home != "/":
                    self.assertNotIn(home, blob, f"home path leaked in {scenario}")
                self.assertNotIn("w28-secret-token-should-never-leak", blob, f"token leaked in {scenario}")
                self.assertNotIn("w28-secret-key-should-never-leak", blob, f"secret key leaked in {scenario}")
                self.assertNotIn(str(self._base), blob, f"temp dir leaked in {scenario}")

    def test_22_orchestrator_has_no_network_imports_and_py39_ast(self) -> None:
        source = SCRIPT.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(SCRIPT), feature_version=(3, 9))
        forbidden = {"urllib", "http", "socket", "requests", "ssl", "ftplib", "smtplib"}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertNotIn(alias.name.split(".")[0], forbidden)
            elif isinstance(node, ast.ImportFrom) and node.module:
                self.assertNotIn(node.module.split(".")[0], forbidden)

    # --- Wrappers, docs & contract linking ---

    def test_23_native_shell_wrapper_from_fresh_outside_dir(self) -> None:
        fresh = self._base / "shell-outside"
        fresh.mkdir()
        out_dir = fresh / "journey-out"
        env = dict(os.environ, PYTHON_BIN=sys.executable)
        if os.name == "nt":
            # This is the native Windows wrapper, not a WSL/Git Bash shim.
            pwsh = shutil.which("pwsh")
            self.assertIsNotNone(pwsh, "native Windows wrapper requires PowerShell")
            cmd = [pwsh, "-NoProfile", "-NonInteractive", "-File", str(RUN_PS1),
                   "-OutDir", str(out_dir), "-Scenario", "full_pass",
                   "-Python", sys.executable]
        else:
            bash_syntax = subprocess.run(["bash", "-n", str(RUN_SH)], capture_output=True,
                                         text=True, check=False)
            self.assertEqual(bash_syntax.returncode, 0, bash_syntax.stderr)
            cmd = ["bash", str(RUN_SH), "--out-dir", str(out_dir), "--scenario", "full_pass"]
        res = subprocess.run(
            cmd,
            cwd=str(fresh),
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=180,
        )
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        receipt = json.loads((out_dir / "receipt.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["status"], "passed")
        self.assertEqual(receipt["exits"]["overall_exit"], 0)

    def test_24_powershell_wrapper_static_contract(self) -> None:
        # PowerShell availability on the test host does not establish that the
        # wrapper has been runtime-verified on a native Windows host.
        text = RUN_PS1.read_text(encoding="utf-8")
        self.assertIn("STATIC-ONLY ON LINUX", text)
        self.assertIn("Gemini Windows vetting", text)
        self.assertIn("Set-StrictMode -Version Latest", text)
        self.assertIn("$ErrorActionPreference = 'Stop'", text)
        self.assertIn("[CmdletBinding()]", text)
        self.assertIn("param(", text)
        self.assertIn("GOPROXY = 'off'", text)
        self.assertIn("ReparsePoint", text)
        self.assertEqual(text.count("{"), text.count("}"))
        self.assertEqual(text.count("("), text.count(")"))
        self.assertNotIn("set -euo pipefail", text)
        self.assertNotIn("#!/usr/bin/env bash", text)
        for scenario in journey.SCENARIOS:
            self.assertIn(f"'{scenario}'", text)

    def test_24b_powershell_wrapper_parses_when_pwsh_available(self) -> None:
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("PowerShell parser unavailable; static contract is tested separately")
        env = dict(os.environ, COVERWHY_PWSH_SOURCE=str(RUN_PS1))
        parsed = subprocess.run(
            [pwsh, "-NoProfile", "-NonInteractive", "-Command",
             "$tokens = $null; $errors = $null; "
             "[void][System.Management.Automation.Language.Parser]::ParseFile("
             "$env:COVERWHY_PWSH_SOURCE, [ref]$tokens, [ref]$errors); "
             "if (@($errors).Count -gt 0) { $errors | Out-String | Write-Output; exit 1 }"],
            env=env, capture_output=True, text=True, check=False, timeout=30,
        )
        self.assertEqual(parsed.returncode, 0, parsed.stderr + parsed.stdout)

    def test_25_links_not_duplicates_local_pr_review_and_doctor(self) -> None:
        _proc, _out_dir, receipt = self._runs["full_pass"]
        contracts = receipt["related_w28_contracts"]
        self.assertEqual(contracts["local_pr_review"]["example"], "examples/local-pr-review/README.md")
        self.assertEqual(contracts["local_pr_review"]["doc"], "docs/pr-local-summary.md")
        self.assertEqual(contracts["local_pr_review"]["module"], "coverwhy_pr_local_summary")
        self.assertEqual(contracts["saved_report_doctor"]["module"], "coverwhy_doctor")
        # Confirm no second PR publisher or doctor clone exists in our added script.
        script_text = SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("def post_comment", script_text)
        self.assertNotIn("pulls/", script_text)
        self.assertNotIn("def _junit", script_text)

        guide = GUIDE_MD.read_text(encoding="utf-8")
        readme = EXAMPLE_README.read_text(encoding="utf-8")
        for doc in (guide, readme):
            self.assertIn("local-pr-review/README.md", doc)
            self.assertIn("pr-local-summary.md", doc)
            self.assertIn("doctor.md", doc)
            self.assertIn("static-only on linux", doc.lower())
        self.assertIn("macOS", guide)
        self.assertIn("untested", guide.lower())
        # Verify internal markdown links resolve inside repo.
        for md_path in (GUIDE_MD, EXAMPLE_README):
            for match in re.finditer(r"\[[^\]]+\]\(([^)#]+)\)", md_path.read_text(encoding="utf-8")):
                target = match.group(1)
                if "://" not in target:
                    self.assertTrue((md_path.parent / target).exists(), f"broken link {target} in {md_path}")

    def test_26_version_comparison_helper(self) -> None:
        self.assertTrue(journey.version_at_least("3.12.16", "3.9"))
        self.assertTrue(journey.version_at_least("1.20", "1.20.0"))
        self.assertFalse(journey.version_at_least("1.19.9", "1.20"))
        self.assertEqual(journey.parse_version("go1.24.3"), (1, 24, 3))


if __name__ == "__main__":
    unittest.main()
