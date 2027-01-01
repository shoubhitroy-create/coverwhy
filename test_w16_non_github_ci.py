"""Comprehensive tests for W16 non-GitHub CI integrations.

Covers Woodpecker CI, Drone CI, Concourse CI, Tekton Pipelines, and the shared
`integrations/non-github-kit/` wrapper and local mock runner.

Validation labels:
- Pipeline executions here are `local_mock_runner` (real native toolchains in
  isolated temporary directories), NOT hosted CI runs (`hosted_unverified`).
- YAML syntax checks are `static_yaml_validated` via `ruby -ryaml` and `yq`.
- PowerShell `.ps1` checks are static-only when `pwsh` is unavailable.
"""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Dict, Optional

REPO_ROOT = Path(__file__).resolve().parent
KIT_DIR = REPO_ROOT / "integrations" / "non-github-kit"
WRAPPER_SH = KIT_DIR / "run-coverwhy.sh"
WRAPPER_PS1 = KIT_DIR / "run-coverwhy.ps1"
requires_posix_wrapper = unittest.skipIf(
    os.name == "nt",
    "POSIX Bash wrapper requires POSIX paths; native Windows PowerShell has its own CI tests",
)


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load module {name} from {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


MOCK_CI = _load_module("run_mock_ci", KIT_DIR / "run_mock_ci.py")
GO_JUNIT = _load_module("go_test_to_junit", KIT_DIR / "go_test_to_junit.py")


def _run_wrapper(env_overrides: Dict[str, str], cwd: Optional[Path] = None) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    # Clear inherited CI override variables that could interfere.
    for k in list(env.keys()):
        if k.startswith("CW_") or k in ("NATIVE_EXIT_CODE", "NATIVE_EXIT_FILE", "COVERWHY_BIN", "COVERWHY_CI_BIN", "COVERWHY_TESTS_BIN"):
            del env[k]
    env["COVERWHY_REPO_ROOT"] = str(REPO_ROOT)
    env.update(env_overrides)
    return subprocess.run(
        ["bash", str(WRAPPER_SH)],
        cwd=str(cwd) if cwd else None,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _sample_base_paths(provider: str = "concourse"):
    base_dir = REPO_ROOT / "integrations" / provider / "sample-app" / "baseline"
    if provider == "concourse":
        return base_dir / "cobertura.xml", base_dir / "junit.xml"
    return base_dir / "coverage.out", base_dir / "junit.xml"


class TestNonGithubCIIntegrations(unittest.TestCase):
    @requires_posix_wrapper
    def test_woodpecker_end_to_end_strict_pass(self) -> None:
        res = MOCK_CI.run_provider_pipeline("woodpecker", repo_root=REPO_ROOT, mode="strict")
        self.assertEqual(res["validation_mode"], "local_mock_runner")
        self.assertEqual(res["hosted_status"], "hosted_unverified")
        self.assertEqual(res["stage1_native_exit_code"], 0)
        self.assertEqual(res["stage2_exit_code"], 0, res["stage2_stderr"])
        self.assertEqual(res["ci_report"]["gate_status"], "pass")
        self.assertEqual(res["ci_report"]["diagnostic_status"], "ok")
        self.assertEqual(res["status_json"]["schema"], "coverwhy-provider-status-v1")

    @requires_posix_wrapper
    def test_drone_end_to_end_strict_pass(self) -> None:
        res = MOCK_CI.run_provider_pipeline("drone", repo_root=REPO_ROOT, mode="strict")
        self.assertEqual(res["stage1_native_exit_code"], 0)
        self.assertEqual(res["stage2_exit_code"], 0, res["stage2_stderr"])
        self.assertEqual(res["ci_report"]["gate_status"], "pass")

    @requires_posix_wrapper
    def test_concourse_end_to_end_strict_pass(self) -> None:
        res = MOCK_CI.run_provider_pipeline("concourse", repo_root=REPO_ROOT, mode="strict")
        self.assertEqual(res["stage1_native_exit_code"], 0)
        self.assertEqual(res["stage2_exit_code"], 0, res["stage2_stderr"])
        self.assertEqual(res["ci_report"]["gate_status"], "pass")

    @requires_posix_wrapper
    def test_tekton_end_to_end_strict_pass(self) -> None:
        res = MOCK_CI.run_provider_pipeline("tekton", repo_root=REPO_ROOT, mode="strict")
        self.assertEqual(res["stage1_native_exit_code"], 0)
        self.assertEqual(res["stage2_exit_code"], 0, res["stage2_stderr"])
        self.assertEqual(res["ci_report"]["gate_status"], "pass")

    def test_all_yaml_files_pass_ruby_psych_and_yq(self) -> None:
        missing = [name for name in ("ruby", "yq") if not shutil.which(name)]
        if os.name == "nt" and missing:
            self.skipTest("dual Ruby Psych/yq validation unavailable on Windows: " + ", ".join(missing)
                          + "; native Windows YAML syntax test runs independently")
        self.assertFalse(missing, "POSIX pipeline validation requires both Ruby Psych and yq")
        count = 0
        for provider, rel_paths in MOCK_CI.YAML_FILES.items():
            for rel in rel_paths:
                check = MOCK_CI.validate_yaml_file(REPO_ROOT / rel)
                self.assertTrue(check["ruby_psych_ok"], f"{provider} {rel} ruby: {check['ruby_psych_stderr']}")
                self.assertTrue(check["yq_ok"], f"{provider} {rel} yq: {check['yq_stderr']}")
                self.assertEqual(check["yaml_validation_mode"], "static_yaml_validated")
                self.assertEqual(check["hosted_status"], "hosted_unverified")
                count += 1
        self.assertEqual(count, 8)

    @unittest.skipUnless(os.name == "nt", "native Windows supplemental YAML syntax validation")
    def test_windows_yaml_files_parse_with_pyyaml(self) -> None:
        # The release verification matrix installs PyYAML. Do not label
        # this single-parser syntax check as the dual Ruby/yq validation.
        import yaml
        count = 0
        for paths in MOCK_CI.YAML_FILES.values():
            for relative in paths:
                with self.subTest(path=relative):
                    documents = list(yaml.safe_load_all((REPO_ROOT / relative).read_text(encoding="utf-8")))
                    self.assertTrue(documents)
                    self.assertTrue(all(isinstance(document, dict) and document for document in documents))
                    count += 1
        self.assertEqual(count, 8)

    @unittest.skipUnless(os.name == "nt", "native Windows PowerShell wrapper")
    def test_windows_powershell_native_ci_pass_and_thresholds(self) -> None:
        pwsh = shutil.which("pwsh")
        self.assertIsNotNone(pwsh, "native Windows verification requires PowerShell 7")
        sample = REPO_ROOT / "integrations" / "woodpecker" / "sample-app" / "baseline" / "core"
        # The same retained native coverage/JUnit artifacts exercise the
        # strict/advisory rules in the documented Windows CI engine.
        with tempfile.TemporaryDirectory(prefix="cw café ") as temporary:
            root = Path(temporary)
            source_dir = root / "saved reports"
            source_dir.mkdir()
            cov = source_dir / "coverage.json"
            junit = source_dir / "junit.xml"
            shutil.copyfile(sample / "coverage.json", cov)
            shutil.copyfile(sample / "junit.xml", junit)
            cases = (
                ("strict-pass", "strict", "0", "0", 0, "pass"),
                ("strict-threshold", "strict", "95", "0", 1, "fail"),
                ("advisory-threshold", "advisory", "95", "0", 0, "advisory"),
                ("native-failure", "strict", "0", "17", 17, "native_failed"),
            )
            for name, mode, minimum, native, expected, gate in cases:
                with self.subTest(case=name):
                    out = root / name
                    env = os.environ.copy()
                    for key in list(env):
                        if key.startswith("CW_") or key.startswith("COVERWHY_") or key in ("NATIVE_EXIT_CODE", "NATIVE_EXIT_FILE"):
                            del env[key]
                    env.update({
                        "COVERWHY_REPO_ROOT": str(REPO_ROOT),
                        "COVERWHY_PYTHON": sys.executable,
                        "CW_PROVIDER": "local",
                        "CW_ENGINE": "ci",
                        "CW_REPORT_KIND": "both",
                        "CW_FORMAT": "coverage-py",
                        "CW_MODE": mode,
                        "CW_MIN_COVERAGE": minimum,
                        "CW_BASE_REPORT": str(cov),
                        "CW_HEAD_REPORT": str(cov),
                        "CW_JUNIT_BASE": str(junit),
                        "CW_JUNIT_HEAD": str(junit),
                        "CW_OUT_DIR": str(out),
                        "NATIVE_EXIT_CODE": native,
                    })
                    proc = subprocess.run(
                        [pwsh, "-NoProfile", "-NonInteractive", "-File", str(WRAPPER_PS1)],
                        env=env, cwd=str(root), capture_output=True, text=True,
                        encoding="utf-8", errors="replace", check=False, timeout=60,
                    )
                    self.assertEqual(proc.returncode, expected, proc.stdout + proc.stderr)
                    report = json.loads((out / "ci-report.json").read_text(encoding="utf-8"))
                    status = json.loads((out / "status.json").read_text(encoding="utf-8"))
                    self.assertEqual(status["schema"], "coverwhy-provider-status-v1")
                    self.assertEqual(status["hosted_status"], "hosted_unverified")
                    self.assertEqual(status["effective_exit_code"], expected)
                    self.assertEqual(status["native_exit_code"], int(native))
                    self.assertEqual(report["gate_status"], gate)
                    if minimum == "95":
                        self.assertTrue(report["coverage"]["threshold_failures"])

    @requires_posix_wrapper
    def test_shell_scripts_pass_bash_n_and_exec_bit(self) -> None:
        res = subprocess.run(["bash", "-n", str(WRAPPER_SH)], capture_output=True, text=True, check=False)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(os.access(WRAPPER_SH, os.X_OK))

    def test_powershell_wrapper_static_safety_checks(self) -> None:
        text = WRAPPER_PS1.read_text(encoding="utf-8")
        self.assertIn("Set-StrictMode -Version Latest", text)
        self.assertIn("coverwhy-provider-output-refusal-v1", text)
        self.assertIn(".coverwhy-output-claimed", text)
        self.assertIn("UTF8Encoding]::new($false)", text)
        self.assertNotIn("Invoke-Expression", text)
        self.assertIn("e9fa8fd8c50bc62f0ee829223977741e0d1ae0476a1bc7d386c21da51388c40b", text)

    def test_missing_coverage_report_fails_closed_exit_2(self) -> None:
        res = MOCK_CI.run_provider_pipeline("concourse", repo_root=REPO_ROOT, missing_report=True, mode="strict")
        self.assertEqual(res["stage2_exit_code"], 2)
        self.assertEqual(res["ci_report"]["diagnostic_status"], "missing_artifact")

    def test_empty_coverage_report_fails_closed_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            cov, junit = _sample_base_paths("concourse")
            empty = t / "empty.xml"
            empty.write_bytes(b"")
            out = t / "out"
            res = _run_wrapper(
                {
                    "CW_ENGINE": "ci",
                    "CW_REPORT_KIND": "both",
                    "CW_FORMAT": "cobertura",
                    "CW_MODE": "strict",
                    "CW_BASE_REPORT": str(cov),
                    "CW_HEAD_REPORT": str(empty),
                    "CW_JUNIT_BASE": str(junit),
                    "CW_JUNIT_HEAD": str(junit),
                    "CW_OUT_DIR": str(out),
                }
            )
            self.assertEqual(res.returncode, 2)
            status = json.loads((out / "status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["diagnostic_status"], "missing_artifact")

    def test_empty_artifact_directory_fails_closed_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            cov, _ = _sample_base_paths("concourse")
            empty_dir = t / "empty-dir"
            empty_dir.mkdir()
            out = t / "out"
            res = _run_wrapper(
                {
                    "CW_ENGINE": "ci",
                    "CW_REPORT_KIND": "coverage",
                    "CW_FORMAT": "cobertura",
                    "CW_MODE": "advisory",
                    "CW_BASE_REPORT": str(cov),
                    "CW_HEAD_REPORT": str(empty_dir),
                    "CW_OUT_DIR": str(out),
                }
            )
            self.assertEqual(res.returncode, 2)
            status = json.loads((out / "status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["diagnostic_status"], "missing_artifact")

    def test_stale_output_dir_collision_refuses_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            cov, _ = _sample_base_paths("concourse")
            out = t / "out"
            out.mkdir()
            sentinel = '{"sentinel": "keep-me"}\n'
            (out / "status.json").write_text(sentinel, encoding="utf-8")
            res = _run_wrapper(
                {
                    "CW_ENGINE": "ci",
                    "CW_REPORT_KIND": "coverage",
                    "CW_FORMAT": "cobertura",
                    "CW_MODE": "strict",
                    "CW_BASE_REPORT": str(cov),
                    "CW_HEAD_REPORT": str(cov),
                    "CW_OUT_DIR": str(out),
                }
            )
            self.assertEqual(res.returncode, 2)
            self.assertIn('"schema":"coverwhy-provider-output-refusal-v1"', res.stderr)
            self.assertIn('"status_json_written":false', res.stderr)
            self.assertEqual((out / "status.json").read_text(encoding="utf-8"), sentinel)

    def test_already_claimed_empty_output_dir_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            cov, _ = _sample_base_paths("concourse")
            out = t / "claimed"
            (out / ".coverwhy-output-claimed").mkdir(parents=True)
            res = _run_wrapper(
                {
                    "CW_ENGINE": "ci",
                    "CW_REPORT_KIND": "coverage",
                    "CW_FORMAT": "cobertura",
                    "CW_MODE": "strict",
                    "CW_BASE_REPORT": str(cov),
                    "CW_HEAD_REPORT": str(cov),
                    "CW_OUT_DIR": str(out),
                }
            )
            self.assertEqual(res.returncode, 2)
            self.assertIn('"reason":"output_already_claimed"', res.stderr)
            self.assertFalse((out / "status.json").exists())

    def test_symlink_output_dir_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            cov, _ = _sample_base_paths("concourse")
            real_out = t / "real-out"
            real_out.mkdir()
            link_out = t / "link-out"
            link_out.symlink_to(real_out)
            res = _run_wrapper(
                {
                    "CW_ENGINE": "ci",
                    "CW_REPORT_KIND": "coverage",
                    "CW_FORMAT": "cobertura",
                    "CW_MODE": "strict",
                    "CW_BASE_REPORT": str(cov),
                    "CW_HEAD_REPORT": str(cov),
                    "CW_OUT_DIR": str(link_out),
                }
            )
            self.assertEqual(res.returncode, 2)
            self.assertIn('"reason":"unsafe_output_path"', res.stderr)

    def test_symlink_report_file_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            cov, _ = _sample_base_paths("concourse")
            link_cov = t / "cov-link.xml"
            link_cov.symlink_to(cov)
            out = t / "out"
            res = _run_wrapper(
                {
                    "CW_ENGINE": "ci",
                    "CW_REPORT_KIND": "coverage",
                    "CW_FORMAT": "cobertura",
                    "CW_MODE": "strict",
                    "CW_BASE_REPORT": str(cov),
                    "CW_HEAD_REPORT": str(link_cov),
                    "CW_OUT_DIR": str(out),
                }
            )
            self.assertEqual(res.returncode, 2)
            status = json.loads((out / "status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["diagnostic_status"], "invalid_input")

    @requires_posix_wrapper
    def test_nonzero_native_exit_preserves_precedence_drone_real(self) -> None:
        res = MOCK_CI.run_provider_pipeline("drone", repo_root=REPO_ROOT, fail_native=True, mode="strict")
        self.assertNotEqual(res["stage1_native_exit_code"], 0)
        self.assertEqual(res["stage2_exit_code"], res["stage1_native_exit_code"])
        self.assertEqual(res["status_json"]["native_exit_code"], res["stage1_native_exit_code"])

    def test_native_exit_code_clamp_and_empty_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            cov, _ = _sample_base_paths("concourse")
            # Clamp >255 -> 1
            out1 = t / "out1"
            r1 = _run_wrapper(
                {
                    "CW_ENGINE": "ci",
                    "CW_REPORT_KIND": "coverage",
                    "CW_FORMAT": "cobertura",
                    "CW_MODE": "advisory",
                    "CW_BASE_REPORT": str(cov),
                    "CW_HEAD_REPORT": str(cov),
                    "NATIVE_EXIT_CODE": "999",
                    "CW_OUT_DIR": str(out1),
                }
            )
            self.assertEqual(r1.returncode, 1)
            # Empty NATIVE_EXIT_CODE must NOT mask NATIVE_EXIT_FILE
            exit_file = t / ".native-exit"
            exit_file.write_text("17\n", encoding="utf-8")
            out2 = t / "out2"
            r2 = _run_wrapper(
                {
                    "CW_ENGINE": "ci",
                    "CW_REPORT_KIND": "coverage",
                    "CW_FORMAT": "cobertura",
                    "CW_MODE": "advisory",
                    "CW_BASE_REPORT": str(cov),
                    "CW_HEAD_REPORT": str(cov),
                    "NATIVE_EXIT_CODE": "",
                    "CW_NATIVE_EXIT_FILE": str(exit_file),
                    "CW_OUT_DIR": str(out2),
                }
            )
            self.assertEqual(r2.returncode, 17)

    def test_invalid_native_exit_file_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            cov, _ = _sample_base_paths("concourse")
            bad_exit = t / ".native-exit"
            bad_exit.write_text("1 2\n", encoding="utf-8")
            out = t / "out"
            res = _run_wrapper(
                {
                    "CW_ENGINE": "ci",
                    "CW_REPORT_KIND": "coverage",
                    "CW_FORMAT": "cobertura",
                    "CW_MODE": "advisory",
                    "CW_BASE_REPORT": str(cov),
                    "CW_HEAD_REPORT": str(cov),
                    "CW_NATIVE_EXIT_FILE": str(bad_exit),
                    "CW_OUT_DIR": str(out),
                }
            )
            self.assertEqual(res.returncode, 2)
            status = json.loads((out / "status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["diagnostic_status"], "invalid_input")

    def test_skipped_parallel_shard_woodpecker_fails_strict(self) -> None:
        res = MOCK_CI.run_provider_pipeline("woodpecker", repo_root=REPO_ROOT, skip_shard=True, mode="strict")
        self.assertNotEqual(res["stage2_exit_code"], 0)
        self.assertEqual(res["ci_report"]["gate_status"], "error")
        self.assertEqual(res["ci_report"]["diagnostic_status"], "missing_artifact")

    def test_skipped_parallel_shard_tekton_fails_strict(self) -> None:
        res = MOCK_CI.run_provider_pipeline("tekton", repo_root=REPO_ROOT, skip_shard=True, mode="strict")
        self.assertNotEqual(res["stage2_exit_code"], 0)
        self.assertEqual(res["ci_report"]["diagnostic_status"], "missing_artifact")

    def test_skipped_required_upstream_job_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            cov, _ = _sample_base_paths("concourse")
            out = t / "out"
            res = _run_wrapper(
                {
                    "CW_ENGINE": "ci",
                    "CW_REPORT_KIND": "coverage",
                    "CW_FORMAT": "cobertura",
                    "CW_MODE": "advisory",
                    "CW_JOB_SKIPPED": "true",
                    "CW_BASE_REPORT": str(cov),
                    "CW_HEAD_REPORT": str(cov),
                    "CW_OUT_DIR": str(out),
                }
            )
            self.assertEqual(res.returncode, 2)
            status = json.loads((out / "status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["diagnostic_status"], "skipped_required_job")

    def test_malformed_coverage_reports_fail_closed(self) -> None:
        for provider in ("woodpecker", "drone", "concourse", "tekton"):
            with self.subTest(provider=provider):
                res = MOCK_CI.run_provider_pipeline(
                    provider,
                    repo_root=REPO_ROOT,
                    malformed_coverage=True,
                    mode="strict",
                )
                self.assertEqual(res["stage2_exit_code"], 2, f"{provider}: {res['stage2_stderr']}")

    def test_malformed_junit_xml_fails_closed(self) -> None:
        res = MOCK_CI.run_provider_pipeline("concourse", repo_root=REPO_ROOT, malformed_junit=True, mode="strict")
        self.assertEqual(res["stage2_exit_code"], 2)

    @requires_posix_wrapper
    def test_spaces_and_unicode_paths_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory(prefix="cw-café-") as tmp:
            res = MOCK_CI.run_provider_pipeline(
                "concourse",
                repo_root=REPO_ROOT,
                workspace_dir=Path(tmp),
                use_subdir_name="résumé build dir",
                mode="strict",
            )
            self.assertEqual(res["stage2_exit_code"], 0, res["stage2_stderr"])
            self.assertEqual(res["ci_report"]["gate_status"], "pass")

    def test_windows_style_backslash_and_drive_paths_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            cov, _ = _sample_base_paths("concourse")
            out1 = t / "out1"
            r1 = _run_wrapper(
                {
                    "CW_ENGINE": "ci",
                    "CW_REPORT_KIND": "coverage",
                    "CW_FORMAT": "cobertura",
                    "CW_BASE_REPORT": str(cov),
                    "CW_HEAD_REPORT": "reports\\head.xml",
                    "CW_OUT_DIR": str(out1),
                }
            )
            self.assertEqual(r1.returncode, 2)
            r2 = _run_wrapper(
                {
                    "CW_ENGINE": "ci",
                    "CW_REPORT_KIND": "coverage",
                    "CW_FORMAT": "cobertura",
                    "CW_BASE_REPORT": str(cov),
                    "CW_HEAD_REPORT": str(cov),
                    "CW_OUT_DIR": "C:\\temp\\coverwhy-out",
                }
            )
            self.assertEqual(r2.returncode, 2)
            self.assertIn("coverwhy-provider-output-refusal-v1", r2.stderr)

    def test_normalize_separators_matches_windows_internal_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            base = t / "base.json"
            head = t / "head.json"
            base.write_text(
                json.dumps(
                    {
                        "meta": {"version": "7.17.3"},
                        "files": {
                            "src/pkg/app.py": {
                                "executed_lines": [1, 2, 3],
                                "missing_lines": [4],
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            head.write_text(
                json.dumps(
                    {
                        "meta": {"version": "7.17.3"},
                        "files": {
                            "src\\pkg\\app.py": {
                                "executed_lines": [1, 2, 3, 4],
                                "missing_lines": [],
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            out = t / "out"
            options = {
                "CW_ENGINE": "ci",
                "CW_REPORT_KIND": "coverage",
                "CW_FORMAT": "coverage-py",
                "CW_MODE": "strict",
                "CW_STRICT_SCOPE": "true",
                "CW_NORMALIZE_SEPARATORS": "true",
                "CW_BASE_REPORT": str(base),
                "CW_HEAD_REPORT": str(head),
                "CW_OUT_DIR": str(out),
            }
            if os.name == "nt":
                # These ordinary reports have different native source-label
                # separators, not invalid local filenames. Use the documented
                # native Windows CI wrapper for the positive comparison.
                pwsh = shutil.which("pwsh")
                self.assertIsNotNone(pwsh, "native Windows verification requires PowerShell 7")
                env = os.environ.copy()
                for key in list(env):
                    if key.startswith("CW_") or key.startswith("COVERWHY_") or key in ("NATIVE_EXIT_CODE", "NATIVE_EXIT_FILE"):
                        del env[key]
                env.update(options)
                env.update(CW_PROVIDER="local",
                           COVERWHY_REPO_ROOT=str(REPO_ROOT), COVERWHY_PYTHON=sys.executable,
                           NATIVE_EXIT_CODE="0")
                res = subprocess.run(
                    [pwsh, "-NoProfile", "-NonInteractive", "-File", str(WRAPPER_PS1)],
                    cwd=str(t), env=env, capture_output=True, text=True, encoding="utf-8",
                    errors="replace", check=False, timeout=60,
                )
            else:
                res = _run_wrapper(options)
            self.assertEqual(res.returncode, 0, res.stderr)
            report = json.loads((out / "ci-report.json").read_text(encoding="utf-8"))
            self.assertEqual(report["gate_status"], "pass")
            self.assertFalse(report["coverage"]["scope_changed"])
            groups = report["coverage"]["groups"]
            self.assertEqual(len(groups), 1)
            self.assertEqual((groups[0]["before"], groups[0]["after"]), ([3, 4], [4, 4]))

    def test_invalid_config_values_exit_2(self) -> None:
        cases = [
            {"CW_REPORT_KIND": "bogus"},
            {"CW_MODE": "permissive"},
            {"CW_FORMAT": "unknown-fmt"},
            {"CW_ENGINE": "remote"},
            {"CW_BASELINE_KIND": "magic-api"},
            {"CW_MIN_COVERAGE": "abc"},
            {"CW_MAX_DROP_PP": "-1"},
            {"CW_STRICT_SCOPE": "yes"},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            cov, _ = _sample_base_paths("concourse")
            for idx, extra in enumerate(cases):
                with self.subTest(case=extra):
                    out = t / f"out-{idx}"
                    env = {
                        "CW_REPORT_KIND": "coverage",
                        "CW_FORMAT": "cobertura",
                        "CW_BASE_REPORT": str(cov),
                        "CW_HEAD_REPORT": str(cov),
                        "CW_OUT_DIR": str(out),
                    }
                    env.update(extra)
                    res = _run_wrapper(env)
                    self.assertEqual(res.returncode, 2)
                    status = json.loads((out / "status.json").read_text(encoding="utf-8"))
                    self.assertEqual(status["diagnostic_status"], "invalid_input")

    def test_branch_mismatch_fails_strict(self) -> None:
        res = MOCK_CI.run_provider_pipeline(
            "concourse",
            repo_root=REPO_ROOT,
            branch="feature/other",
            expected_branch="main",
            mode="strict",
        )
        self.assertEqual(res["stage2_exit_code"], 2)
        self.assertEqual(res["ci_report"]["gate_status"], "error")
        self.assertEqual(res["ci_report"]["diagnostic_status"], "mismatch")

    @requires_posix_wrapper
    def test_advisory_vs_strict_policy_failure_and_skip_test(self) -> None:
        # Real Woodpecker core shard covers 13/16 lines (81.25% line / 87.5% combined),
        # so CW_MIN_COVERAGE=95 triggers a genuine strict-mode policy failure (exit 1)
        # while advisory mode completes with exit 0 and records threshold_failures.
        cov_core = REPO_ROOT / "integrations" / "woodpecker" / "sample-app" / "baseline" / "core" / "coverage.json"
        junit_core = REPO_ROOT / "integrations" / "woodpecker" / "sample-app" / "baseline" / "core" / "junit.xml"
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            out_strict = t / "out-strict"
            r_strict = _run_wrapper(
                {
                    "CW_ENGINE": "ci",
                    "CW_REPORT_KIND": "both",
                    "CW_FORMAT": "coverage-py",
                    "CW_MODE": "strict",
                    "CW_BASE_REPORT": str(cov_core),
                    "CW_HEAD_REPORT": str(cov_core),
                    "CW_JUNIT_BASE": str(junit_core),
                    "CW_JUNIT_HEAD": str(junit_core),
                    "CW_MIN_COVERAGE": "95",
                    "CW_OUT_DIR": str(out_strict),
                }
            )
            self.assertEqual(r_strict.returncode, 1, r_strict.stderr)
            rep_strict = json.loads((out_strict / "ci-report.json").read_text(encoding="utf-8"))
            self.assertEqual(rep_strict["gate_status"], "fail")
            self.assertTrue(rep_strict["coverage"]["threshold_failures"])

            out_adv = t / "out-adv"
            r_adv = _run_wrapper(
                {
                    "CW_ENGINE": "ci",
                    "CW_REPORT_KIND": "both",
                    "CW_FORMAT": "coverage-py",
                    "CW_MODE": "advisory",
                    "CW_BASE_REPORT": str(cov_core),
                    "CW_HEAD_REPORT": str(cov_core),
                    "CW_JUNIT_BASE": str(junit_core),
                    "CW_JUNIT_HEAD": str(junit_core),
                    "CW_MIN_COVERAGE": "95",
                    "CW_OUT_DIR": str(out_adv),
                }
            )
            self.assertEqual(r_adv.returncode, 0, r_adv.stderr)
            rep_adv = json.loads((out_adv / "ci-report.json").read_text(encoding="utf-8"))
            self.assertTrue(rep_adv["coverage"]["threshold_failures"])

    @requires_posix_wrapper
    def test_real_skipped_test_recorded_in_junit_diff(self) -> None:
        res = MOCK_CI.run_provider_pipeline(
            "concourse",
            repo_root=REPO_ROOT,
            skip_test=True,
            mode="strict",
        )
        self.assertEqual(res["stage1_native_exit_code"], 0)
        self.assertEqual(res["stage2_exit_code"], 0, res["stage2_stderr"])
        self.assertEqual(res["ci_report"]["junit"]["status"], "compared")
        after_skipped = res["ci_report"]["junit"]["after"]["skipped"]
        self.assertGreaterEqual(after_skipped, 1)

    @requires_posix_wrapper
    def test_workdir_execution_from_outside_checkout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            app_copy = t / "work"
            shutil.copytree(REPO_ROOT / "integrations" / "concourse" / "sample-app", app_copy)
            res = _run_wrapper(
                {
                    "CW_ENGINE": "ci",
                    "CW_WORKDIR": str(app_copy),
                    "CW_REPORT_KIND": "both",
                    "CW_FORMAT": "cobertura",
                    "CW_MODE": "strict",
                    "CW_BASE_REPORT": "baseline/cobertura.xml",
                    "CW_HEAD_REPORT": "baseline/cobertura.xml",
                    "CW_JUNIT_BASE": "baseline/junit.xml",
                    "CW_JUNIT_HEAD": "baseline/junit.xml",
                    "CW_OUT_DIR": "cw-out",
                },
                cwd=Path(tempfile.gettempdir()),
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue((app_copy / "cw-out" / "ci-report.json").exists())

    def test_secret_canaries_never_leaked(self) -> None:
        canaries = {
            "CODECOV_TOKEN": "canary-codecov-9911",
            "CI_JOB_TOKEN": "canary-ci-job-8822",
            "WOODPECKER_TOKEN": "canary-woodpecker-7733",
            "DRONE_TOKEN": "canary-drone-6644",
            "CONCOURSE_TOKEN": "canary-concourse-5555",
            "TEKTON_TOKEN": "canary-tekton-4466",
        }
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            cov, junit = _sample_base_paths("concourse")
            out = t / "out"
            env = {
                "CW_ENGINE": "ci",
                "CW_REPORT_KIND": "both",
                "CW_FORMAT": "cobertura",
                "CW_MODE": "strict",
                "CW_BASE_REPORT": str(cov),
                "CW_HEAD_REPORT": str(cov),
                "CW_JUNIT_BASE": str(junit),
                "CW_JUNIT_HEAD": str(junit),
                "CW_OUT_DIR": str(out),
            }
            env.update(canaries)
            res = _run_wrapper(env)
            self.assertEqual(res.returncode, 0, res.stderr)
            blob = res.stdout + res.stderr
            for f in out.rglob("*"):
                if f.is_file():
                    blob += f.read_text(encoding="utf-8", errors="replace")
            for val in canaries.values():
                self.assertNotIn(val, blob)

    def test_go_test_to_junit_handles_pass_skip_fail(self) -> None:
        stream = "\n".join(
            [
                json.dumps({"Package": "ex/p", "Test": "TestPass", "Action": "pass", "Elapsed": 0.01}),
                json.dumps({"Package": "ex/p", "Test": "TestSkip", "Action": "skip", "Elapsed": 0.0}),
                json.dumps({"Package": "ex/p", "Test": "TestFail", "Action": "output", "Output": "boom\n"}),
                json.dumps({"Package": "ex/p", "Test": "TestFail", "Action": "fail", "Elapsed": 0.02}),
            ]
        )
        xml_out = GO_JUNIT.convert_go_test_json_to_junit(stream)
        self.assertIn('tests="3"', xml_out)
        self.assertIn('failures="1"', xml_out)
        self.assertIn('skipped="1"', xml_out)
        self.assertIn("boom", xml_out)

    @requires_posix_wrapper
    def test_direct_engine_mode_smoke(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            cov, junit = _sample_base_paths("concourse")
            out = t / "out"
            res = _run_wrapper(
                {
                    "CW_ENGINE": "direct",
                    "CW_REPORT_KIND": "both",
                    "CW_FORMAT": "cobertura",
                    "CW_MODE": "strict",
                    "CW_BASE_REPORT": str(cov),
                    "CW_HEAD_REPORT": str(cov),
                    "CW_JUNIT_BASE": str(junit),
                    "CW_JUNIT_HEAD": str(junit),
                    "CW_OUT_DIR": str(out),
                }
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue((out / "coverage.json").exists())
            self.assertTrue((out / "junit.json").exists())
            status = json.loads((out / "status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["diagnostic_status"], "ok")

    def test_committed_baselines_have_no_local_home_paths(self) -> None:
        pattern = re.compile(r"/home/[a-zA-Z0-9_-]+/")
        for provider in MOCK_CI.PROVIDERS:
            base = REPO_ROOT / "integrations" / provider / "sample-app" / "baseline"
            for f in base.rglob("*"):
                if f.is_file():
                    text = f.read_text(encoding="utf-8", errors="replace")
                    self.assertIsNone(pattern.search(text), f"leaked home path in {f}")

    def test_unsupported_cw_provider_points_to_local(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            cov, _ = _sample_base_paths("concourse")
            for idx, prov in enumerate(("woodpecker", "drone", "concourse", "tekton", "unknown-ci")):
                with self.subTest(provider=prov):
                    out = t / f"out-{idx}"
                    res = _run_wrapper(
                        {
                            "CW_PROVIDER": prov,
                            "CW_ENGINE": "ci",
                            "CW_REPORT_KIND": "coverage",
                            "CW_FORMAT": "cobertura",
                            "CW_BASE_REPORT": str(cov),
                            "CW_HEAD_REPORT": str(cov),
                            "CW_OUT_DIR": str(out),
                        }
                    )
                    self.assertEqual(res.returncode, 2)
                    self.assertIn("CW_PROVIDER=local", res.stderr)
                    status = json.loads((out / "status.json").read_text(encoding="utf-8"))
                    self.assertEqual(status["diagnostic_status"], "invalid_input")
                    self.assertTrue(any("CW_PROVIDER=local" in e for e in status["errors"]))

    def test_ci_error_exit_2_is_never_silent(self) -> None:
        # 1) Real coverwhy-ci exit 2 (invalid threshold >100 in strict mode) must not be silent.
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            cov, _ = _sample_base_paths("concourse")
            out1 = t / "out1"
            res1 = _run_wrapper(
                {
                    "CW_PROVIDER": "local",
                    "CW_ENGINE": "ci",
                    "CW_MODE": "strict",
                    "CW_REPORT_KIND": "coverage",
                    "CW_FORMAT": "cobertura",
                    "CW_BASE_REPORT": str(cov),
                    "CW_HEAD_REPORT": str(cov),
                    "CW_MIN_COVERAGE": "101",
                    "CW_OUT_DIR": str(out1),
                }
            )
            self.assertEqual(res1.returncode, 2)
            self.assertIn("ci.stderr.txt", res1.stderr)
            status1 = json.loads((out1 / "status.json").read_text(encoding="utf-8"))
            self.assertEqual(status1["diagnostic_status"], "ci_error")
            self.assertTrue(any("ci.stderr.txt" in e for e in status1["errors"]))

            # 2) When coverwhy-ci writes a stderr message and exits 2, echo the last line.
            stub = t / "stub-coverwhy-ci"
            stub.write_text(
                "#!/usr/bin/env bash\n"
                "echo 'simulated coverwhy-ci failure reason' >&2\n"
                "exit 2\n",
                encoding="utf-8",
            )
            stub.chmod(0o755)
            out2 = t / "out2"
            env2 = {
                "CW_PROVIDER": "local",
                "CW_ENGINE": "ci",
                "CW_MODE": "strict",
                "CW_REPORT_KIND": "coverage",
                "CW_FORMAT": "cobertura",
                "CW_BASE_REPORT": str(cov),
                "CW_HEAD_REPORT": str(cov),
                "CW_OUT_DIR": str(out2),
            }
            env = os.environ.copy()
            for k in list(env.keys()):
                if k.startswith("CW_") or k in ("NATIVE_EXIT_CODE", "NATIVE_EXIT_FILE", "COVERWHY_REPO_ROOT", "COVERWHY_BIN", "COVERWHY_TESTS_BIN"):
                    del env[k]
            env["COVERWHY_CI_BIN"] = str(stub)
            env.update(env2)
            res2 = subprocess.run(["bash", str(WRAPPER_SH)], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(res2.returncode, 2)
            self.assertIn("simulated coverwhy-ci failure reason", res2.stderr)
            status2 = json.loads((out2 / "status.json").read_text(encoding="utf-8"))
            self.assertEqual(status2["diagnostic_status"], "ci_error")
            self.assertTrue(any("simulated coverwhy-ci failure reason" in e for e in status2["errors"]))


if __name__ == "__main__":
    unittest.main()
