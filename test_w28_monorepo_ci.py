"""Formal verification suite for W28 mixed-language monorepo CI integration.

Exercises real offline native tools (Python coverage.py/pytest, Go, Node v22,
GCC/g++ + gcov JSON v1 or v2, javac/java), real W28 coverwhy_gcov.py and
examples/selected-job-aggregate/{capture.py,review.py} handoffs, honest offline
JaCoCo refusal, missing shards, native failure preservation, atomic output dir
refusal, CI YAML validation, and path/secret hygiene.
"""
from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

REPO_ROOT = Path(__file__).resolve().parent
EXAMPLE_DIR = REPO_ROOT / "examples" / "w28-monorepo-ci"
RUNNER_PY = EXAMPLE_DIR / "run_monorepo.py"

sys.path.insert(0, str(EXAMPLE_DIR))
import run_monorepo as runner  # noqa: E402


def _copy_monorepo(dest: Path) -> Path:
    target = dest / "monorepo"
    shutil.copytree(EXAMPLE_DIR, target)
    return target


def _run_cli(
    workdir: Path,
    output_dir: Path,
    *extra_args: str,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [
            sys.executable,
            str(workdir / "run_monorepo.py"),
            "--workdir",
            str(workdir),
            "--output-dir",
            str(output_dir),
            "--repo-root",
            str(REPO_ROOT),
            "--commit",
            "fb2c6e37",
            "--base-ref",
            "main",
            *extra_args,
        ],
        cwd=str(workdir.parent),
        env=env,
        text=True,
        capture_output=True,
        check=False,
        timeout=180,
    )


class W28MonorepoCITests(unittest.TestCase):
    _shared_tmp: tempfile.TemporaryDirectory[str]
    _clean_root: Path
    _clean_workdir: Path
    _clean_out: Path
    _clean_proc: subprocess.CompletedProcess[str]
    _clean_summary: dict

    @classmethod
    def setUpClass(cls) -> None:
        cls._shared_tmp = tempfile.TemporaryDirectory(prefix="w28-monorepo-test-")
        cls._clean_root = Path(cls._shared_tmp.name)
        cls._clean_workdir = _copy_monorepo(cls._clean_root)
        cls._clean_out = cls._clean_root / "clean-out"
        cls._clean_proc = _run_cli(
            cls._clean_workdir,
            cls._clean_out,
            extra_env={
                "GH_TOKEN": "ghp_TESTSECRETVALUE1234567890",
                "OPENAI_API_KEY": "sk-TESTSECRETVALUE1234567890",
            },
        )
        summary_path = cls._clean_out / "summary.json"
        if not summary_path.is_file():
            raise AssertionError(
                f"clean run did not produce summary.json (rc={cls._clean_proc.returncode}): "
                f"stdout={cls._clean_proc.stdout} stderr={cls._clean_proc.stderr}"
            )
        cls._clean_summary = json.loads(summary_path.read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls) -> None:
        cls._shared_tmp.cleanup()

    def test_01_clean_monorepo_exit_codes(self) -> None:
        self.assertEqual(self._clean_proc.returncode, 0, self._clean_proc.stderr)
        self.assertEqual(self._clean_summary["schema"], "coverwhy-w28-monorepo-run-v1")
        self.assertEqual(self._clean_summary["native_test_exit"], 0)
        self.assertEqual(self._clean_summary["coverage_gate_exit"], 0)
        self.assertEqual(self._clean_summary["effective_exit"], 0)
        self.assertEqual(self._clean_summary["missing_required_jobs"], [])
        self.assertEqual(self._clean_summary["unavailable_required_jobs"], [])
        self.assertIsNone(self._clean_summary["mixed_combined_percent"])

    def test_02_python_service_coverage_and_junit(self) -> None:
        job = self._clean_summary["jobs"]["py-pricing"]
        self.assertEqual(job["status"], "collected")
        self.assertEqual(job["native_test_exit"], 0)
        self.assertEqual(job["format"], "coverage-py")
        cov_file = self._clean_out / job["coverage_report"]
        self.assertTrue(cov_file.is_file())
        data = json.loads(cov_file.read_text(encoding="utf-8"))
        self.assertIn("pricing.py", data["files"])
        if shutil.which("pytest"):
            self.assertEqual(job["junit_status"], "generated")
            junit_file = self._clean_out / job["junit_report"]
            self.assertGreater(junit_file.stat().st_size, 0)

    def test_03_go_service_offline_coverprofile_and_events(self) -> None:
        job = self._clean_summary["jobs"]["go-ledger"]
        self.assertEqual(job["status"], "collected")
        self.assertEqual(job["unit"], "statements")
        self.assertEqual(job["native_test_exit"], 0)
        cov_file = self._clean_out / job["coverage_report"]
        text = cov_file.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("mode: set\n"))
        self.assertIn("example.org/w28monorepo/goledger/ledger.go", text)
        events = self._clean_out / job["test_events_report"]
        self.assertGreater(events.stat().st_size, 0)

    def test_04_node_service_lcov_and_junit_zero_npm(self) -> None:
        job = self._clean_summary["jobs"]["node-billing"]
        self.assertEqual(job["status"], "collected")
        self.assertEqual(job["format"], "lcov")
        self.assertEqual(job["native_test_exit"], 0)
        lcov = (self._clean_out / job["coverage_report"]).read_text(encoding="utf-8")
        self.assertIn("SF:services/node-billing/billing.js\n", lcov)
        self.assertNotIn("billing.test.js", lcov)
        junit = self._clean_out / job["junit_report"]
        self.assertIn("<testsuites", junit.read_text(encoding="utf-8"))

    def test_05_native_c_gcno_gcda_gcov_text(self) -> None:
        job = self._clean_summary["jobs"]["native-calc"]
        self.assertEqual(job["status"], "collected")
        self.assertTrue(job["gcno_present"])
        self.assertTrue(job["gcda_present"])
        self.assertEqual(job["coverwhy_gcov_exit"], 0)
        self.assertEqual(job["coverwhy_gcov_baseline_mode"], "self_observation_no_external_base")
        summary = job["coverwhy_gcov_summary"]
        self.assertEqual(summary["schema"], "coverwhy-gcov-text-advisory-v1")
        self.assertEqual(summary["status"], "observed_only")
        self.assertFalse(summary["native_summary_parity_established"])
        self.assertEqual(summary["after"], [5, 6])

    def test_06_native_c_gcov_json_version_and_counts_honestly_reported(self) -> None:
        job = self._clean_summary["jobs"]["native-calc"]
        raw_json = self._clean_out / "artifacts" / "native-calc" / "calc.gcov.json"
        self.assertTrue(raw_json.is_file())
        parsed = json.loads(raw_json.read_text(encoding="utf-8"))
        version = parsed["format_version"]
        # GCC releases differ; test the producer's actual native dialect.
        # An unknown version must be reviewed, not silently skipped.
        self.assertIn(version, ("1", "2"))
        self.assertEqual(job["gcov_json_format_version"], version)
        expected_compat = (
            "compatible_json_v2" if version == "2" else "unsupported_json_v1_requires_v2"
        )
        self.assertEqual(job["gcov_json_w28_compat"], expected_compat)

        def compare(fmt: str) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                [sys.executable, str(REPO_ROOT / "coverwhy_gcov.py"),
                 "--format", fmt, "--base", str(raw_json), "--head", str(raw_json)],
                cwd=str(REPO_ROOT), text=True, capture_output=True, check=False, timeout=30,
            )

        # Independently tally the native line-instance records. This simple
        # fixture has no repeated physical source-line identities.
        lines = [line for file in parsed["files"] for line in file["lines"]]
        observed = [sum(line["count"] > 0 for line in lines), len(lines)]
        self.assertEqual(observed, [5, 6])
        proc = compare("json-v" + version)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(result["schema"], f"coverwhy-gcov-json-v{version}-advisory-v1")
        self.assertEqual(result["status"], "observed_only")
        self.assertEqual(result["before"], observed)
        self.assertEqual(result["after"], observed)
        self.assertFalse(result["report_completeness_verified"])
        if version == "1":
            # Native v1 is advisory-only and must never be accepted as v2.
            wrong = compare("json-v2")
            self.assertEqual(wrong.returncode, 2)
            self.assertIn("version 2", wrong.stderr)
            self.assertFalse(result["policy_gate_supported"])

    def test_07_native_cpp_optional_gcov(self) -> None:
        job = self._clean_summary["jobs"]["native-calc-cpp"]
        self.assertEqual(job["status"], "collected")
        self.assertEqual(job["native_test_exit"], 0)
        self.assertEqual(job["coverwhy_gcov_exit"], 0)
        self.assertTrue((self._clean_out / job["coverage_report"]).is_file())

    def test_08_java_offline_refusal_no_fake_report(self) -> None:
        job = self._clean_summary["jobs"]["java-tax"]
        self.assertEqual(job["native_test_exit"], 0)
        self.assertEqual(job["status"], "unavailable_offline_coverage_tool")
        self.assertIsNone(job["coverage_report"])
        self.assertIsNone(job["coverage_export_exit"])
        self.assertEqual(job["jacoco_agent_jars_found"], 0)
        java_art = self._clean_out / "artifacts" / "java-tax"
        fake_xmls = list(java_art.rglob("*.xml"))
        self.assertEqual(fake_xmls, [])

    def test_09_java_required_fails_coverage_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wd = _copy_monorepo(root)
            out = root / "out"
            proc = _run_cli(wd, out, "--expect-job", "java-tax", "--skip-optional")
            self.assertEqual(proc.returncode, 2)
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["native_test_exit"], 0)
            self.assertEqual(summary["coverage_gate_exit"], 2)
            self.assertEqual(summary["effective_exit"], 2)
            self.assertEqual(summary["unavailable_required_jobs"], ["java-tax"])
            self.assertIsNone(summary["jobs"]["java-tax"]["coverage_report"])

    def test_10_jacoco_detector_ignores_gradle_plugin_adapter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p / "gradle-jacoco-8.8.jar").write_bytes(b"adapter")
            found = runner._detect_jacoco_runtime_jars([p])
            self.assertEqual(found, {"agent_jars": [], "cli_jars": []})
            (p / "org.jacoco.agent-0.8.12.jar").write_bytes(b"agent")
            (p / "org.jacoco.cli-0.8.12.jar").write_bytes(b"cli")
            found2 = runner._detect_jacoco_runtime_jars([p])
            self.assertEqual(len(found2["agent_jars"]), 1)
            self.assertEqual(len(found2["cli_jars"]), 1)

    def test_11_selected_job_aggregate_real_handoff_separate_units(self) -> None:
        agg = self._clean_summary["selected_job_aggregate"]
        self.assertEqual(agg["status"], "observed")
        self.assertEqual(agg["capture_exit"], 0)
        self.assertEqual(agg["review_exit"], 0)
        self.assertEqual(agg["schema"], "coverwhy-job-aggregate-preview-v1")
        self.assertEqual(
            agg["units_by_format"],
            {"coverage-py": "lines", "go": "statements", "lcov": "lines"},
        )
        self.assertEqual(agg["excluded_statement_flags"], ["go-ledger"])
        self.assertFalse(agg["all_selected_flags_are_line_formats"])
        self.assertIsNone(agg["mixed_combined_percent"])
        self.assertTrue((self._clean_out / "selected-jobs.json").is_file())
        self.assertTrue((self._clean_out / "selected-jobs-review.json").is_file())

    def test_12_gcov_external_base_comparison(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wd = _copy_monorepo(root)
            head_gcov = self._clean_out / "artifacts" / "native-calc" / "build-c" / "calc.c.gcov"
            base_gcov = root / "base-calc.c.gcov"
            # Flip one executed line to unexecuted to exercise a real 4/6 -> 5/6 delta.
            text = head_gcov.read_text(encoding="utf-8")
            modified = text.replace("        1:    8:", "    #####:    8:", 1)
            self.assertNotEqual(text, modified)
            base_gcov.write_text(modified, encoding="utf-8")
            out = root / "out"
            proc = _run_cli(
                wd,
                out,
                "--expect-job",
                "native-calc",
                "--skip-optional",
                "--gcov-base-report",
                str(base_gcov),
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            job = json.loads((out / "summary.json").read_text(encoding="utf-8"))["jobs"]["native-calc"]
            self.assertEqual(job["coverwhy_gcov_baseline_mode"], "external_base")
            self.assertEqual(job["coverwhy_gcov_summary"]["before"], [4, 6])
            self.assertEqual(job["coverwhy_gcov_summary"]["after"], [5, 6])

    def test_13_native_failure_python_preserves_exit_and_artifact(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wd = _copy_monorepo(root)
            out = root / "out"
            proc = _run_cli(
                wd,
                out,
                "--expect-job",
                "py-pricing",
                "--skip-optional",
                extra_env={"COVERWHY_MONOREPO_FAIL_JOB": "py-pricing"},
            )
            self.assertEqual(proc.returncode, 1)
            s = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(s["native_test_exit"], 1)
            self.assertEqual(s["coverage_gate_exit"], 0)
            self.assertEqual(s["effective_exit"], 1)
            self.assertEqual(s["jobs"]["py-pricing"]["status"], "collected")
            self.assertTrue((out / s["jobs"]["py-pricing"]["coverage_report"]).is_file())

    def test_14_native_failure_go_preserves_exit_and_artifact(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wd = _copy_monorepo(root)
            out = root / "out"
            proc = _run_cli(
                wd,
                out,
                "--expect-job",
                "go-ledger",
                "--skip-optional",
                extra_env={"COVERWHY_MONOREPO_FAIL_JOB": "go-ledger"},
            )
            self.assertEqual(proc.returncode, 1)
            s = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(s["native_test_exit"], 1)
            self.assertEqual(s["coverage_gate_exit"], 0)
            self.assertEqual(s["effective_exit"], 1)
            self.assertTrue((out / s["jobs"]["go-ledger"]["coverage_report"]).is_file())

    def test_15_native_failure_native_c_preserves_exit_and_gcov(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wd = _copy_monorepo(root)
            out = root / "out"
            proc = _run_cli(
                wd,
                out,
                "--expect-job",
                "native-calc",
                "--skip-optional",
                extra_env={"COVERWHY_MONOREPO_FAIL_JOB": "native-calc"},
            )
            self.assertEqual(proc.returncode, 1)
            s = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(s["native_test_exit"], 1)
            self.assertEqual(s["coverage_gate_exit"], 0)
            self.assertEqual(s["effective_exit"], 1)
            self.assertTrue((out / s["jobs"]["native-calc"]["coverage_report"]).is_file())

    def test_16_missing_required_shard_returns_exit_2_not_zero_percent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wd = _copy_monorepo(root)
            out = root / "out"
            proc = _run_cli(wd, out, "--omit-job", "node-billing", "--skip-optional")
            self.assertEqual(proc.returncode, 2)
            s = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(s["missing_required_jobs"], ["node-billing"])
            self.assertEqual(s["coverage_gate_exit"], 2)
            self.assertEqual(s["effective_exit"], 2)
            self.assertEqual(s["selected_job_aggregate"]["status"], "incomplete_inventory")
            self.assertIsNone(s["mixed_combined_percent"])
            self.assertNotIn("node-billing", s["jobs"])

    def test_17_unknown_expected_job_returns_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wd = _copy_monorepo(root)
            out = root / "out"
            proc = _run_cli(wd, out, "--expect-job", "ghost-shard", "--skip-optional")
            self.assertEqual(proc.returncode, 2)
            s = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(s["missing_required_jobs"], ["ghost-shard"])
            self.assertEqual(s["coverage_gate_exit"], 2)

    def test_18_output_dir_collision_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wd = _copy_monorepo(root)
            existing = root / "existing"
            existing.mkdir()
            sentinel = existing / "keep.txt"
            sentinel.write_text("untouched", encoding="utf-8")
            proc = _run_cli(wd, existing, "--expect-job", "native-calc", "--skip-optional")
            self.assertEqual(proc.returncode, 2)
            self.assertIn("already exists or is a symlink", proc.stderr)
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "untouched")

    def test_19_output_dir_symlink_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wd = _copy_monorepo(root)
            target = root / "real-target"
            target.mkdir()
            link = root / "link-out"
            link.symlink_to(target)
            proc = _run_cli(wd, link, "--expect-job", "native-calc", "--skip-optional")
            self.assertEqual(proc.returncode, 2)
            self.assertIn("already exists or is a symlink", proc.stderr)
            self.assertEqual(list(target.iterdir()), [])

    def test_20_native_shell_wrapper_syntax_and_execution(self) -> None:
        if os.name != "nt":
            sh_path = EXAMPLE_DIR / "run_monorepo.sh"
            syntax = subprocess.run(["bash", "-n", str(sh_path)], text=True,
                                    capture_output=True, check=False)
            self.assertEqual(syntax.returncode, 0, syntax.stderr)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wd = _copy_monorepo(root)
            out = root / "shell-out"
            args = ["--workdir", str(wd), "--output-dir", str(out),
                    "--repo-root", str(REPO_ROOT), "--expect-job", "native-calc", "--skip-optional"]
            env = dict(os.environ, PYTHON_BIN=sys.executable)
            if os.name == "nt":
                pwsh = shutil.which("pwsh")
                self.assertIsNotNone(pwsh, "native Windows wrapper requires PowerShell")
                # Pass the known argument array as data, not shell syntax.
                env.update(COVERWHY_TEST_PS1=str(wd / "run_monorepo.ps1"),
                           COVERWHY_TEST_RUNNER_ARGS=json.dumps(args))
                cmd = [pwsh, "-NoProfile", "-NonInteractive", "-Command",
                       "$runnerArgs = ConvertFrom-Json $env:COVERWHY_TEST_RUNNER_ARGS; "
                       "& $env:COVERWHY_TEST_PS1 -RunnerArgs $runnerArgs; exit $LASTEXITCODE"]
            else:
                cmd = ["bash", str(wd / "run_monorepo.sh"), *args]
            proc = subprocess.run(
                cmd, cwd=str(root), env=env, text=True, capture_output=True,
                check=False, timeout=120,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["coverage_gate_exit"], 0)
            self.assertEqual(summary["native_test_exit"], 0)
            job = summary["jobs"]["native-calc"]
            self.assertEqual(job["coverage_export_exit"], 0)
            self.assertEqual(job["coverwhy_gcov_summary"]["after"], [5, 6])

    def test_20b_native_subprocess_environment(self) -> None:
        env = runner._safe_env()
        if os.name == "nt":
            self.assertEqual(env["SYSTEMROOT"], os.environ["SYSTEMROOT"])
        proc = subprocess.run([sys.executable, "-c", "print('native interpreter ready')"],
                              env=env, text=True, capture_output=True, check=False, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "native interpreter ready")

    def test_21_powershell_wrapper_static_contract(self) -> None:
        ps1 = (EXAMPLE_DIR / "run_monorepo.ps1").read_text(encoding="utf-8")
        self.assertIn("static_only", ps1)
        self.assertIn("untested_offline", ps1)
        self.assertIn("run_monorepo.py", ps1)
        self.assertIn("exit $LASTEXITCODE", ps1)

    def test_22_ci_yaml_templates_valid_and_honestly_labeled(self) -> None:
        ci_dir = EXAMPLE_DIR / "ci"
        expected = {
            "github-actions-monorepo.yml": "if: always()",
            "gitlab-monorepo.yml": "when: always",
            "circleci-monorepo.yml": "when: always",
            "azure-monorepo.yml": "condition: succeededOrFailed()",
        }
        verified_shas: set[str] = set()
        for src in list((REPO_ROOT / "examples" / "workflows").glob("*.yml")) + list(
            (REPO_ROOT / ".github" / "workflows").glob("*.yml")
        ):
            verified_shas.update(re.findall(r"@[0-9a-f]{40}", src.read_text(encoding="utf-8")))

        for filename, marker in expected.items():
            path = ci_dir / filename
            self.assertTrue(path.is_file(), filename)
            raw = path.read_text(encoding="utf-8")
            self.assertIn("static_yaml_validated", raw)
            self.assertIn("hosted_unverified", raw)
            self.assertIn(marker, raw)
            # Different yq distributions default to YAML or JSON output.
            # Validate parsed structure directly with the test dependency.
            import yaml

            parsed_yaml = yaml.safe_load(raw)
            self.assertIsInstance(parsed_yaml, dict, filename)
            self.assertTrue(parsed_yaml, filename)
            if filename == "github-actions-monorepo.yml":
                self.assertIn("contents: read", raw)
                self.assertNotIn("pull_request_target", raw)
                found_shas = set(re.findall(r"@[0-9a-f]{40}", raw))
                self.assertTrue(found_shas)
                self.assertTrue(found_shas.issubset(verified_shas), f"unverified SHAs: {found_shas - verified_shas}")
            if filename == "circleci-monorepo.yml":
                jobs = parsed_yaml["jobs"]
                self.assertIsInstance(jobs, dict)
                self.assertTrue(jobs)
                for job_name, job_cfg in jobs.items():
                    for step in job_cfg.get("steps", []):
                        if isinstance(step, dict) and "store_artifacts" in step:
                            self.assertNotIn(
                                "when",
                                step["store_artifacts"],
                                f"CircleCI store_artifacts in {job_name} must not have 'when'",
                            )
            if filename == "gitlab-monorepo.yml":
                self.assertIn("coverage json -o ../../artifacts/py-pricing/coverage.json || true", raw)
                self.assertIn("(cd artifacts/native-calc/build-c && gcov calc.o) || true", raw)

    def test_23_java_pom_xml_valid_and_existing_fixtures_present(self) -> None:
        pom = EXAMPLE_DIR / "services" / "java-tax" / "pom.xml"
        ET.parse(str(pom))
        # Ensure we referenced existing repo fixtures instead of duplicating them.
        self.assertEqual(list((EXAMPLE_DIR / "services" / "java-tax").rglob("*.jacocoxml")), [])
        for rel in (
            "tests/fixtures/branch-evidence/jacoco.jacocoxml",
            "tests/fixtures/function-evidence/reports/jacoco.jacocoxml",
            "tests/fixtures/function-evidence/reports/jacoco-nodebug.jacocoxml",
            "tests/fixtures/cobertura/producers/jacoco-cover2cover.xml",
            "examples/java-line-adapters/base/jacoco.xml",
            "examples/java-line-adapters/head/jacoco.xml",
        ):
            self.assertTrue((REPO_ROOT / rel).is_file(), rel)

    def test_24_no_leaked_home_paths_or_secrets(self) -> None:
        home_str = str(Path.home())
        for path in [
            self._clean_out / "summary.json",
            self._clean_out / "summary.md",
            *list((self._clean_out / "artifacts").rglob("*.log")),
        ]:
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("ghp_TESTSECRETVALUE1234567890", text, str(path))
            self.assertNotIn("sk-TESTSECRETVALUE1234567890", text, str(path))
            if len(home_str) > 1:
                self.assertNotIn(home_str, text, str(path))
        scrubbed = runner._scrub_text(f"{home_str}/foo token=ghp_ABCDEFGHIJKLMNOPQRST", ())
        self.assertNotIn(home_str, scrubbed)
        self.assertIn("<redacted>", scrubbed)

    def test_25_python_39_ast_compatibility(self) -> None:
        for py in (
            RUNNER_PY,
            EXAMPLE_DIR / "services" / "py-pricing" / "pricing.py",
            EXAMPLE_DIR / "services" / "py-pricing" / "test_pricing.py",
            Path(__file__).resolve(),
        ):
            ast.parse(py.read_text(encoding="utf-8"), filename=str(py), feature_version=(3, 9))


if __name__ == "__main__":
    unittest.main()
