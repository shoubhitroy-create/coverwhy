#!/usr/bin/env python3
"""Local mock CI runner for Woodpecker, Drone, Concourse, and Tekton.

Validation mode: local_mock_runner (NOT hosted CI execution).
YAML configs are parsed and checked statically with `ruby -ryaml` and `yq`.
Stdlib-only and Python 3.9 compatible.
"""
import argparse
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

PROVIDERS = ("woodpecker", "drone", "concourse", "tekton")

YAML_FILES: Dict[str, Tuple[str, ...]] = {
    "woodpecker": ("integrations/woodpecker/.woodpecker.yml",),
    "drone": ("integrations/drone/.drone.yml",),
    "concourse": (
        "integrations/concourse/pipeline.yml",
        "integrations/concourse/tasks/run-tests.yml",
        "integrations/concourse/tasks/coverwhy-check.yml",
    ),
    "tekton": (
        "integrations/tekton/pipeline.yaml",
        "integrations/tekton/tasks/run-node-tests.yaml",
        "integrations/tekton/tasks/coverwhy-check.yaml",
    ),
}

UNAVAILABLE_TOOLS = (
    "actionlint",
    "woodpecker-cli",
    "drone",
    "fly",
    "tkn",
    "pwsh",
    "shellcheck",
    "yamllint",
)


def repo_root_default() -> Path:
    return Path(__file__).resolve().parents[2]


def validate_yaml_file(yaml_path: Path) -> Dict[str, object]:
    """Validate YAML syntax using both `ruby -ryaml` and `yq`."""
    ruby_cmd = [
        "ruby",
        "-ryaml",
        "-e",
        "YAML.safe_load_file(ARGV[0], aliases: true); puts 'ok'",
        str(yaml_path),
    ]
    ruby_res = subprocess.run(ruby_cmd, capture_output=True, text=True, check=False)
    yq_cmd = ["yq", ".", str(yaml_path)]
    yq_res = subprocess.run(yq_cmd, capture_output=True, text=True, check=False)
    return {
        "file": str(yaml_path.name),
        "ruby_psych_ok": ruby_res.returncode == 0,
        "ruby_psych_stderr": ruby_res.stderr.strip(),
        "yq_ok": yq_res.returncode == 0,
        "yq_stderr": yq_res.stderr.strip(),
        "yaml_validation_mode": "static_yaml_validated",
        "hosted_status": "hosted_unverified",
    }


def detect_tool_matrix() -> Dict[str, str]:
    """Record which validation tools are installed vs unavailable."""
    available: Dict[str, str] = {}
    for tool in ("python3", "coverage", "pytest", "go", "node", "ruby", "yq", "jq", "ruff", "bash"):
        path = shutil.which(tool)
        available[tool] = path if path else "unavailable"
    for tool in UNAVAILABLE_TOOLS:
        path = shutil.which(tool)
        available[tool] = path if path else "unavailable"
    return available


def _write_manifest(path: Path, branch: str, expected: List[Dict[str, object]], reports: List[Dict[str, object]]) -> None:
    payload = {
        "schema": "coverwhy-ci-manifest-v1",
        "provider": "local",
        "branch": branch,
        "expected_reports": expected,
        "reports": reports,
    }
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _stage1_woodpecker(
    app_dir: Path,
    art_dir: Path,
    env_extra: Dict[str, str],
    skip_shard: bool,
) -> Tuple[int, List[Dict[str, object]], List[Dict[str, object]]]:
    env = os.environ.copy()
    env.update(env_extra)
    env["PYTHONPATH"] = "."

    core_dir = art_dir / "core"
    core_dir.mkdir(parents=True, exist_ok=True)
    cov_res = subprocess.run(
        ["coverage", "run", "--data-file=.coverage.core", "--source=.", "-m", "unittest", "test_ledger"],
        cwd=app_dir,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    subprocess.run(
        ["coverage", "json", "--data-file=.coverage.core", "-o", str(core_dir / "coverage.json")],
        cwd=app_dir,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    jt_res = subprocess.run(
        ["pytest", "-q", f"--junitxml={core_dir / 'junit.xml'}", "test_ledger.py"],
        cwd=app_dir,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    native_rc = jt_res.returncode if jt_res.returncode != 0 else cov_res.returncode

    expected: List[Dict[str, object]] = [
        {"name": "core/coverage.json", "kind": "coverage", "format": "coverage-py", "required": True},
        {"name": "extra/coverage.json", "kind": "coverage", "format": "coverage-py", "required": True},
        {"name": "core/junit.xml", "kind": "junit", "required": True},
        {"name": "extra/junit.xml", "kind": "junit", "required": True},
    ]
    reports: List[Dict[str, object]] = [
        {"name": "core/coverage.json", "path": "core/coverage.json", "kind": "coverage", "format": "coverage-py"},
        {"name": "core/junit.xml", "path": "core/junit.xml", "kind": "junit"},
    ]

    if not skip_shard:
        extra_dir = art_dir / "extra"
        extra_dir.mkdir(parents=True, exist_ok=True)
        cov2 = subprocess.run(
            ["coverage", "run", "--data-file=.coverage.extra", "--source=.", "-m", "unittest", "test_ledger_extra"],
            cwd=app_dir,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        subprocess.run(
            ["coverage", "json", "--data-file=.coverage.extra", "-o", str(extra_dir / "coverage.json")],
            cwd=app_dir,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        jt2 = subprocess.run(
            ["pytest", "-q", f"--junitxml={extra_dir / 'junit.xml'}", "test_ledger_extra.py"],
            cwd=app_dir,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        if native_rc == 0:
            native_rc = jt2.returncode if jt2.returncode != 0 else cov2.returncode
        reports.extend(
            [
                {"name": "extra/coverage.json", "path": "extra/coverage.json", "kind": "coverage", "format": "coverage-py"},
                {"name": "extra/junit.xml", "path": "extra/junit.xml", "kind": "junit"},
            ]
        )

    return native_rc, expected, reports


def _stage1_drone(
    repo_root: Path,
    app_dir: Path,
    art_dir: Path,
    env_extra: Dict[str, str],
) -> Tuple[int, List[Dict[str, object]], List[Dict[str, object]]]:
    art_dir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update(env_extra)
    cov_path = art_dir / "coverage.out"
    jsonl_path = art_dir / "go-test.jsonl"
    junit_path = art_dir / "junit.xml"
    go_res = subprocess.run(
        ["go", "test", "-json", "-covermode=atomic", f"-coverprofile={cov_path}", "./..."],
        cwd=app_dir,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    jsonl_path.write_text(go_res.stdout, encoding="utf-8")
    subprocess.run(
        [
            "python3",
            str(repo_root / "integrations/non-github-kit/go_test_to_junit.py"),
            "--input",
            str(jsonl_path),
            "--output",
            str(junit_path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    expected = [
        {"name": "coverage.out", "kind": "coverage", "format": "go", "required": True},
        {"name": "junit.xml", "kind": "junit", "required": True},
    ]
    reports: List[Dict[str, object]] = [
        {"name": "coverage.out", "path": "coverage.out", "kind": "coverage", "format": "go"},
        {"name": "junit.xml", "path": "junit.xml", "kind": "junit"},
    ]
    return go_res.returncode, expected, reports


def _stage1_concourse(
    app_dir: Path,
    art_dir: Path,
    env_extra: Dict[str, str],
) -> Tuple[int, List[Dict[str, object]], List[Dict[str, object]]]:
    art_dir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update(env_extra)
    env["PYTHONPATH"] = "."
    cov_res = subprocess.run(
        ["coverage", "run", "--data-file=.coverage", "--source=.", "-m", "unittest", "test_billing"],
        cwd=app_dir,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    subprocess.run(
        ["coverage", "xml", "--data-file=.coverage", "-o", str(art_dir / "cobertura.xml")],
        cwd=app_dir,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    jt_res = subprocess.run(
        ["pytest", "-q", f"--junitxml={art_dir / 'junit.xml'}", "test_billing.py"],
        cwd=app_dir,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    native_rc = jt_res.returncode if jt_res.returncode != 0 else cov_res.returncode
    expected = [
        {"name": "cobertura.xml", "kind": "coverage", "format": "cobertura", "required": True},
        {"name": "junit.xml", "kind": "junit", "required": True},
    ]
    reports: List[Dict[str, object]] = [
        {"name": "cobertura.xml", "path": "cobertura.xml", "kind": "coverage", "format": "cobertura"},
        {"name": "junit.xml", "path": "junit.xml", "kind": "junit"},
    ]
    return native_rc, expected, reports


def _stage1_tekton(
    app_dir: Path,
    art_dir: Path,
    env_extra: Dict[str, str],
    skip_shard: bool,
) -> Tuple[int, List[Dict[str, object]], List[Dict[str, object]]]:
    env = os.environ.copy()
    env.update(env_extra)
    s1 = art_dir / "pricing"
    s1.mkdir(parents=True, exist_ok=True)
    r1 = subprocess.run(
        [
            "node",
            "--test",
            "--experimental-test-coverage",
            "--test-coverage-exclude=**/*.test.js",
            "--test-reporter=lcov",
            f"--test-reporter-destination={s1 / 'lcov.info'}",
            "--test-reporter=junit",
            f"--test-reporter-destination={s1 / 'junit.xml'}",
            "pricing.test.js",
        ],
        cwd=app_dir,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    native_rc = r1.returncode
    expected: List[Dict[str, object]] = [
        {"name": "pricing/lcov.info", "kind": "coverage", "format": "lcov", "required": True},
        {"name": "extra/lcov.info", "kind": "coverage", "format": "lcov", "required": True},
        {"name": "pricing/junit.xml", "kind": "junit", "required": True},
        {"name": "extra/junit.xml", "kind": "junit", "required": True},
    ]
    reports: List[Dict[str, object]] = [
        {"name": "pricing/lcov.info", "path": "pricing/lcov.info", "kind": "coverage", "format": "lcov"},
        {"name": "pricing/junit.xml", "path": "pricing/junit.xml", "kind": "junit"},
    ]
    if not skip_shard:
        s2 = art_dir / "extra"
        s2.mkdir(parents=True, exist_ok=True)
        r2 = subprocess.run(
            [
                "node",
                "--test",
                "--experimental-test-coverage",
                "--test-coverage-exclude=**/*.test.js",
                "--test-reporter=lcov",
                f"--test-reporter-destination={s2 / 'lcov.info'}",
                "--test-reporter=junit",
                f"--test-reporter-destination={s2 / 'junit.xml'}",
                "pricing_shard2.test.js",
            ],
            cwd=app_dir,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        if native_rc == 0:
            native_rc = r2.returncode
        reports.extend(
            [
                {"name": "extra/lcov.info", "path": "extra/lcov.info", "kind": "coverage", "format": "lcov"},
                {"name": "extra/junit.xml", "path": "extra/junit.xml", "kind": "junit"},
            ]
        )
    return native_rc, expected, reports


def run_provider_pipeline(
    provider: str,
    *,
    repo_root: Optional[Path] = None,
    workspace_dir: Optional[Path] = None,
    out_dir: Optional[Path] = None,
    mode: str = "strict",
    fail_native: bool = False,
    skip_test: bool = False,
    skip_shard: bool = False,
    missing_report: bool = False,
    empty_report: bool = False,
    malformed_coverage: bool = False,
    malformed_junit: bool = False,
    branch: str = "main",
    expected_branch: str = "main",
    extra_env: Optional[Dict[str, str]] = None,
    use_subdir_name: str = "workspace",
) -> Dict[str, object]:
    """Run Stage 1 -> Stage 2 locally for a single provider and return receipt."""
    if provider not in PROVIDERS:
        raise ValueError(f"unsupported provider: {provider}")
    root = repo_root or repo_root_default()
    sample_src = root / "integrations" / provider / "sample-app"
    wrapper = root / "integrations" / "non-github-kit" / "run-coverwhy.sh"
    base_manifest = sample_src / "baseline" / "manifest.json"

    yaml_checks = [validate_yaml_file(root / rel) for rel in YAML_FILES[provider]]

    tmp_obj = None
    if workspace_dir is None:
        tmp_obj = tempfile.TemporaryDirectory(prefix=f"cw-mock-{provider}-")
        ws_parent = Path(tmp_obj.name)
    else:
        ws_parent = workspace_dir
        ws_parent.mkdir(parents=True, exist_ok=True)

    try:
        ws = ws_parent / use_subdir_name
        app_dir = ws / "sample-app"
        art_dir = ws / "artifacts"
        shutil.copytree(sample_src, app_dir)

        env_s1: Dict[str, str] = {}
        if fail_native:
            env_s1["CW_SAMPLE_FAIL_NATIVE"] = "1"
        if skip_test:
            env_s1["CW_SAMPLE_SKIP"] = "1"

        if provider == "woodpecker":
            native_rc, expected, reports = _stage1_woodpecker(app_dir, art_dir, env_s1, skip_shard)
            cov_fmt = "coverage-py"
            cov_target = art_dir / "core" / "coverage.json"
            junit_target = art_dir / "core" / "junit.xml"
        elif provider == "drone":
            native_rc, expected, reports = _stage1_drone(root, app_dir, art_dir, env_s1)
            cov_fmt = "go"
            cov_target = art_dir / "coverage.out"
            junit_target = art_dir / "junit.xml"
        elif provider == "concourse":
            native_rc, expected, reports = _stage1_concourse(app_dir, art_dir, env_s1)
            cov_fmt = "cobertura"
            cov_target = art_dir / "cobertura.xml"
            junit_target = art_dir / "junit.xml"
        else:
            native_rc, expected, reports = _stage1_tekton(app_dir, art_dir, env_s1, skip_shard)
            cov_fmt = "lcov"
            cov_target = art_dir / "pricing" / "lcov.info"
            junit_target = art_dir / "pricing" / "junit.xml"

        if missing_report and cov_target.exists():
            cov_target.unlink()
        if empty_report:
            cov_target.write_bytes(b"")
        if malformed_coverage:
            if cov_fmt == "coverage-py":
                cov_target.write_text("{not valid json", encoding="utf-8")
            elif cov_fmt == "cobertura":
                cov_target.write_text("<coverage><unclosed>", encoding="utf-8")
            elif cov_fmt == "go":
                cov_target.write_text("not a go coverprofile\n", encoding="utf-8")
            else:
                cov_target.write_text("GARBAGE:not-lcov\n", encoding="utf-8")
        if malformed_junit:
            junit_target.write_text("<testsuites><broken", encoding="utf-8")

        head_manifest = art_dir / "manifest.json"
        _write_manifest(head_manifest, branch=branch, expected=expected, reports=reports)

        native_exit_file = art_dir / ".native-exit"
        native_exit_file.write_text(f"{native_rc}\n", encoding="utf-8")

        resolved_out = out_dir if out_dir is not None else (ws / "coverwhy-out")
        s2_env = os.environ.copy()
        s2_env.update(
            {
                "COVERWHY_REPO_ROOT": str(root),
                "CW_PROVIDER": "local",
                "CW_ENGINE": "ci",
                "CW_REPORT_KIND": "both",
                "CW_FORMAT": cov_fmt,
                "CW_MODE": mode,
                "CW_STRICT_SCOPE": "true",
                "CW_NORMALIZE_SEPARATORS": "true",
                "CW_BASELINE_KIND": "explicit-user",
                "CW_BASE_MANIFEST": str(base_manifest),
                "CW_HEAD_MANIFEST": str(head_manifest),
                "CW_MAX_DROP_PP": "0",
                "CW_BRANCH": branch,
                "CW_EXPECTED_BRANCH": expected_branch,
                "CW_NATIVE_EXIT_FILE": str(native_exit_file),
                "CW_OUT_DIR": str(resolved_out),
            }
        )
        if extra_env:
            s2_env.update(extra_env)

        s2_res = subprocess.run(
            ["bash", str(wrapper)],
            env=s2_env,
            capture_output=True,
            text=True,
            check=False,
        )

        status_data = None
        ci_report_data = None
        status_path = resolved_out / "status.json"
        ci_report_path = resolved_out / "ci-report.json"
        if status_path.exists():
            status_data = json.loads(status_path.read_text(encoding="utf-8"))
        if ci_report_path.exists():
            ci_report_data = json.loads(ci_report_path.read_text(encoding="utf-8"))

        return {
            "provider": provider,
            "validation_mode": "local_mock_runner",
            "yaml_validation_mode": "static_yaml_validated",
            "hosted_status": "hosted_unverified",
            "yaml_checks": yaml_checks,
            "stage1_native_exit_code": native_rc,
            "stage2_exit_code": s2_res.returncode,
            "stage2_stdout": s2_res.stdout,
            "stage2_stderr": s2_res.stderr,
            "status_json": status_data,
            "ci_report": ci_report_data,
            "out_dir": str(resolved_out),
        }
    finally:
        if tmp_obj is not None:
            tmp_obj.cleanup()


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Local mock CI runner for CoverWhy W16 integrations.")
    parser.add_argument(
        "--provider",
        choices=("all",) + PROVIDERS,
        default="all",
        help="CI provider pipeline to execute locally.",
    )
    parser.add_argument("--mode", choices=("advisory", "strict"), default="strict")
    parser.add_argument("--receipt-out", help="Optional path to write JSON summary receipt.")
    args = parser.parse_args(argv)

    targets = PROVIDERS if args.provider == "all" else (args.provider,)
    results = []
    for p in targets:
        res = run_provider_pipeline(p, mode=args.mode)
        results.append(res)
        ci_report = res["ci_report"]
        gate = ci_report.get("gate_status", "n/a") if isinstance(ci_report, dict) else "n/a"
        print(
            f"[{res['validation_mode']}] {p}: stage1_rc={res['stage1_native_exit_code']} "
            f"stage2_rc={res['stage2_exit_code']} "
            f"gate={gate} "
            f"hosted={res['hosted_status']}"
        )

    payload = {
        "schema": "coverwhy-w16-mock-ci-receipts-v1",
        "validation_mode": "local_mock_runner",
        "yaml_validation_mode": "static_yaml_validated",
        "hosted_status": "hosted_unverified",
        "tools": detect_tool_matrix(),
        "runs": results,
    }
    if args.receipt_out:
        out_path = Path(args.receipt_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    return 0 if all(r["stage2_exit_code"] == 0 for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
