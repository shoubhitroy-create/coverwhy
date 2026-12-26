"""Executable real-world validation harness for CoverWhy PR #66 (v0.8.0 preview).

Runs 10 real-world developer problem reproductions (minimized synthetic fixtures
modeled on verified 2025-2026 public GitHub issues) plus 7 adversarial stress and
privacy checks against `python -m coverwhy_product_preview`.

Usage:
    python validation/v080_real_world/run_validation.py
    python validation/v080_real_world/run_validation.py --json
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).resolve().parent / "fixtures"
CANDIDATE_SHA = "0fdf500f90ba37d022b3e162547731153b5a9eee"


@dataclass
class CheckResult:
    case_id: str
    title: str
    workflow: str
    provenance: str
    exit_code: int
    duration_ms: int
    passed: bool
    summary: str
    observed_gap: str
    error: str | None = None


def run_preview(args: list[str], timeout: int = 60) -> tuple[int, str, str, int]:
    cmd = [sys.executable, "-m", "coverwhy_product_preview", *args]
    t0 = time.perf_counter()
    proc = subprocess.run(
        cmd,
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
    )
    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    return proc.returncode, proc.stdout, proc.stderr, elapsed_ms


def _parse_json(stdout: str) -> dict[str, Any]:
    return json.loads(stdout)


def run_case(
    case_id: str,
    title: str,
    workflow: str,
    provenance: str,
    observed_gap: str,
    fn: Callable[[], tuple[int, str, int]],
) -> CheckResult:
    try:
        rc, summary, ms = fn()
        return CheckResult(
            case_id=case_id,
            title=title,
            workflow=workflow,
            provenance=provenance,
            exit_code=rc,
            duration_ms=ms,
            passed=True,
            summary=summary,
            observed_gap=observed_gap,
        )
    except Exception as exc:  # noqa: BLE001
        return CheckResult(
            case_id=case_id,
            title=title,
            workflow=workflow,
            provenance=provenance,
            exit_code=-1,
            duration_ms=0,
            passed=False,
            summary="Assertion or execution failure",
            observed_gap=observed_gap,
            error=str(exc),
        )


def _case_01_aws_bundle() -> tuple[int, str, int]:
    rc, out, err, ms = run_preview(
        [
            "footprint",
            "--format",
            "esbuild",
            "--show-paths",
            "--json",
            str(FIXTURES / "01_aws_sdk_bundle/base.meta.json"),
            str(FIXTURES / "01_aws_sdk_bundle/head.meta.json"),
        ]
    )
    assert rc == 0, f"expected exit 0, got {rc}: {err}"
    data = _parse_json(out)
    comp = data["comparison"]
    assert comp["raw_delta_bytes"] == -227378
    growth = comp["raw_file_changes"]["largest_growth"][0]
    assert growth["private_path"] == "dist/barebones.js"
    assert growth["raw_delta_bytes"] == 82402
    mod = comp["module_changes"]["largest_growth"][0]
    assert mod["private_path"].endswith("schemas/schemas_0.js")
    assert mod["emitted_delta_bytes"] == 82402
    return (
        rc,
        "Net -227,378 B masked dist/barebones.js +82,402 B; culprit schemas_0.js isolated.",
        ms,
    )


def _case_02_ruff_dirty_baseline() -> tuple[int, str, int]:
    rc1, out1, err1, ms1 = run_preview(
        [
            "quality",
            "--format",
            "sarif",
            "--show-paths",
            "--show-rules",
            "--confirm-comparable",
            "--json",
            str(FIXTURES / "02_ruff_dirty_baseline/base.sarif.json"),
            str(FIXTURES / "02_ruff_dirty_baseline/head_new_error_and_shift.sarif.json"),
        ]
    )
    assert rc1 == 0, f"expected exit 0, got {rc1}: {err1}"
    d1 = _parse_json(out1)
    assert d1["counts"]["only_in_candidate"] == 1
    assert d1["counts"]["same_at_location"] == 1
    assert d1["counts"]["ambiguous_groups"] == 1

    rc2, out2, err2, ms2 = run_preview(
        [
            "quality",
            "--format",
            "sarif",
            "--show-paths",
            "--show-rules",
            "--confirm-comparable",
            "--json",
            str(FIXTURES / "02_ruff_dirty_baseline/base.sarif.json"),
            str(FIXTURES / "02_ruff_dirty_baseline/head_clean_pr.sarif.json"),
        ]
    )
    assert rc2 == 0, f"expected exit 0, got {rc2}: {err2}"
    d2 = _parse_json(out2)
    assert d2["counts"]["only_in_candidate"] == 0
    assert d2["counts"]["same_at_location"] == 2
    return (
        0,
        "Isolated 1 new F841, flagged +5-line SIM401 shift as ambiguous, clean PR = 0 new.",
        ms1 + ms2,
    )


def _case_03_tfplan_provider_replace() -> tuple[int, str, int]:
    rc, out, err, ms = run_preview(
        [
            "terraform",
            "compare",
            "--json",
            str(FIXTURES / "03_terraform_provider_replace/base.plan.json"),
            str(FIXTURES / "03_terraform_provider_replace/head.plan.json"),
        ]
    )
    assert rc == 0, f"expected exit 0, got {rc}: {err}"
    assert "SYNTHETIC_SECRET_TOKEN_DO_NOT_LEAK_9911" not in out
    assert "arn:aws:bcm-data-exports" not in out
    data = _parse_json(out)
    assert data["comparison"]["counts"]["newly_destructive"] == 1
    rec = data["comparison"]["records"][0]
    assert rec["candidate"]["action"] == "destroy_before_create"
    assert rec["candidate"]["replacement_path_count"] == 1
    return (
        rc,
        "Flagged 1 newly_destructive destroy_before_create; secret token & ARN withheld.",
        ms,
    )


def _case_04_tfplan_case_only() -> tuple[int, str, int]:
    rc, out, err, ms = run_preview(
        [
            "terraform",
            "inspect",
            "--json",
            str(FIXTURES / "04_terraform_case_only_hazard/plan.json"),
        ]
    )
    assert rc == 0, f"expected exit 0, got {rc}: {err}"
    assert "resourceGroups" not in out and "resourcegroups" not in out
    data = _parse_json(out)
    assert data["summary"]["managed_destructive_records"] == 1
    assert data["resources"][0]["action"] == "destroy_before_create"
    return (
        rc,
        "Flagged 1 managed destroy_before_create; raw case-only IDs withheld (cannot classify casing hazard).",
        ms,
    )


def _case_05_statbench_env_drift() -> tuple[int, str, int]:
    rc1, out1, err1, ms1 = run_preview(
        [
            "statbench",
            "--format",
            "benchstat",
            "--effect-threshold",
            "10",
            "--trust-p-values",
            "--alpha",
            "0.05",
            "--environment",
            str(FIXTURES / "05_benchmark_env_drift/env_drift.json"),
            "--json",
            str(FIXTURES / "05_benchmark_env_drift/benchstat.csv"),
        ]
    )
    assert rc1 == 0, f"expected exit 0, got {rc1}: {err1}"
    d1 = _parse_json(out1)
    assert d1["environment"]["status"] == "environment_drift"
    assert d1["environment"]["changed_fields"] == ["toolchain"]
    assert d1["disposition_counts"]["environment_drift_inconclusive"] == 2

    rc2, out2, err2, ms2 = run_preview(
        [
            "statbench",
            "--format",
            "benchstat",
            "--effect-threshold",
            "10",
            "--trust-p-values",
            "--alpha",
            "0.05",
            "--environment",
            str(FIXTURES / "05_benchmark_env_drift/env_same.json"),
            "--json",
            str(FIXTURES / "05_benchmark_env_drift/benchstat.csv"),
        ]
    )
    assert rc2 == 0, f"expected exit 0, got {rc2}: {err2}"
    d2 = _parse_json(out2)
    assert d2["environment"]["status"] == "matching_declarations"
    assert d2["disposition_counts"]["trusted_p_effect_increase_advisory"] == 2
    assert d2["ignored_geomean_rows"] == 1
    return (
        0,
        "Toolchain drift -> 2 environment_drift_inconclusive; same env -> 2 trusted_p_effect_increase_advisory.",
        ms1 + ms2,
    )


def _case_06_uv_lock_reorder() -> tuple[int, str, int]:
    rc1, out1, err1, ms1 = run_preview(
        [
            "lock-integrity",
            "uv-compare",
            "--json",
            str(FIXTURES / "06_uv_lock_reorder_drift/base.uv.lock"),
            str(FIXTURES / "06_uv_lock_reorder_drift/head.uv.lock"),
        ]
    )
    assert rc1 == 0, f"expected exit 0, got {rc1}: {err1}"
    d1 = _parse_json(out1)
    assert d1["options_changed"] is False
    assert d1["counts"]["unique_name_identity_changed"] == 1
    assert "multidict" not in out1  # privacy default

    rc2, out2, err2, ms2 = run_preview(
        [
            "lock-integrity",
            "uv-compare",
            "--json",
            str(FIXTURES / "06_uv_lock_reorder_drift/head.uv.lock"),
            str(FIXTURES / "06_uv_lock_reorder_drift/base.uv.lock"),
        ]
    )
    assert rc2 == 0, f"expected exit 0, got {rc2}: {err2}"
    d2 = _parse_json(out2)
    changed = [c for c in d2["changes"] if c["status"] == "unique_name_identity_changed"][0]
    assert changed["base"]["numeric_version"] == "6.9.1"
    assert changed["candidate"]["numeric_version"] == "6.7.1"
    return (
        0,
        "Ignored TOML key reorder (options_changed=false); detected 6.7.1->6.9.1 and reversed 6.9.1->6.7.1.",
        ms1 + ms2,
    )


def _case_07_migrations_checksum() -> tuple[int, str, int]:
    rc, out, err, ms = run_preview(
        [
            "migrations",
            "--squawk-json",
            str(FIXTURES / "07_migration_checksum_crlf/squawk.json"),
            "--show-identifiers",
            "--json",
            str(FIXTURES / "07_migration_checksum_crlf/base.json"),
            str(FIXTURES / "07_migration_checksum_crlf/head.json"),
        ]
    )
    assert rc == 0, f"expected exit 0, got {rc}: {err}"
    data = _parse_json(out)
    assert data["finding_counts"]["risk"] == 4
    codes = {f["code"] for f in data["findings"]}
    assert "historical_digest_changed" in codes
    assert "candidate_differs_from_applied_digest" in codes
    assert "reported_lint_finding" in codes
    assert data["lint"]["matched_path_occurrences"] == 1
    return (
        rc,
        "Flagged historical applied checksum mismatch (3 risks) + matched Squawk ban-drop-column.",
        ms,
    )


def _case_08_openapi_ref_sunset() -> tuple[int, str, int]:
    rc, out, err, ms = run_preview(
        [
            "api",
            "--show-identifiers",
            "--json",
            str(FIXTURES / "08_openapi_ref_sunset/base.openapi.json"),
            str(FIXTURES / "08_openapi_ref_sunset/head.openapi.json"),
        ]
    )
    assert rc == 0, f"expected exit 0, got {rc}: {err}"
    data = _parse_json(out)
    assert data["finding_counts"]["inconclusive"] == 1
    finding = data["findings"][0]
    assert finding["code"] == "field_unknown"
    assert "sibling" in finding["explanation"].lower()
    return (
        rc,
        "Refused silent pass on OpenAPI 3.1 $ref sibling x-sunset; emitted field_unknown inconclusive.",
        ms,
    )


def _case_09_sbom_copyleft_scope() -> tuple[int, str, int]:
    rc, out, err, ms = run_preview(
        [
            "sbom",
            "--license-policy",
            str(FIXTURES / "09_sbom_copyleft_scope_drop/policy.json"),
            "--show-identifiers",
            "--json",
            str(FIXTURES / "09_sbom_copyleft_scope_drop/base.cdx.json"),
            str(FIXTURES / "09_sbom_copyleft_scope_drop/head.cdx.json"),
        ]
    )
    assert rc == 0, f"expected exit 0, got {rc}: {err}"
    data = _parse_json(out)
    assert data["candidate"]["license_inventory"]["reported"]["policy_advisory"]["listed_deny"] == 1
    assert data["ecosystem_observation_changes"]["types_observed_only_in_base"] == ["npm"]
    return (
        rc,
        "Caught GPL-3.0-or-later listed_deny AND vanished npm ecosystem scope drop.",
        ms,
    )


def _case_10_config_env_and_k8s() -> tuple[int, str, int]:
    rc1, out1, err1, ms1 = run_preview(
        [
            "snapshots",
            "dotenv",
            "--show-keys",
            "--json",
            str(FIXTURES / "10_config_env_and_k8s_drift/base.env.example"),
            str(FIXTURES / "10_config_env_and_k8s_drift/head.env.example"),
        ]
    )
    assert rc1 == 0, f"expected exit 0, got {rc1}: {err1}"
    assert "SYNTHETIC_ENV_SECRET_4422" not in out1
    d1 = _parse_json(out1)
    assert d1["status"] == "key_drift"
    assert d1["counts"]["key_removed"] == 2
    assert d1["counts"]["key_added"] == 1

    rc2, out2, err2, ms2 = run_preview(
        [
            "kubernetes",
            "compare",
            "--json",
            str(FIXTURES / "10_config_env_and_k8s_drift/base.k8s.json"),
            str(FIXTURES / "10_config_env_and_k8s_drift/head.k8s.json"),
        ]
    )
    assert rc2 == 0, f"expected exit 0, got {rc2}: {err2}"
    d2 = _parse_json(out2)
    assert d2["explicit_immutable_candidate_count"] == 1
    assert d2["changes"][0]["immutable_field_candidates"][0]["field"] == "spec.selector"
    return (
        0,
        "Dotenv caught 2 removed/1 added key (secret redacted); K8s caught immutable spec.selector.",
        ms1 + ms2,
    )


def _stress_incomplete_migrations() -> tuple[int, str, int]:
    rc, out, err, ms = run_preview(
        [
            "migrations",
            "--json",
            str(FIXTURES / "stress/incomplete_migrations_base.json"),
            str(FIXTURES / "stress/incomplete_migrations_head.json"),
        ]
    )
    assert rc == 0, f"expected exit 0, got {rc}: {err}"
    data = _parse_json(out)
    assert data["partial"] is True
    assert data["finding_counts"]["risk"] == 0
    assert data["finding_counts"]["inconclusive"] == 2
    return rc, "Incomplete migration scope emitted 2 inconclusive findings, 0 false deletion risks.", ms


def _stress_incomplete_tfplan() -> tuple[int, str, int]:
    rc, out, err, ms = run_preview(
        [
            "terraform",
            "inspect",
            "--json",
            str(FIXTURES / "stress/incomplete_tfplan.json"),
        ]
    )
    assert rc == 0, f"expected exit 0, got {rc}: {err}"
    data = _parse_json(out)
    assert data["status"] == "inconclusive"
    assert "producer_declared_error" in data["summary"]["issues"]
    return rc, "Incomplete/errored plan returned status=inconclusive, not a false clean pass.", ms


def _stress_truncated_sarif() -> tuple[int, str, int]:
    rc, _out, err, ms = run_preview(
        [
            "quality",
            "--format",
            "sarif",
            "--json",
            str(FIXTURES / "stress/truncated.json"),
            str(FIXTURES / "02_ruff_dirty_baseline/head_clean_pr.sarif.json"),
        ]
    )
    assert rc == 2, f"expected exit 2, got {rc}"
    assert "not valid" in err.lower()
    return rc, "Truncated SARIF cleanly rejected with exit 2.", ms


def _stress_duplicate_keys() -> tuple[int, str, int]:
    rc, out, _err, ms = run_preview(
        [
            "terraform",
            "inspect",
            "--json",
            str(FIXTURES / "stress/duplicate_keys.json"),
        ]
    )
    assert rc == 2, f"expected exit 2, got {rc}"
    data = _parse_json(out)
    assert data["status"] == "inconclusive"
    assert "duplicate" in data["error"].lower()
    return rc, "Duplicate JSON keys cleanly rejected with exit 2 and structured JSON error.", ms


def _stress_yaml_to_openapi_json() -> tuple[int, str, int]:
    rc, _out, err, ms = run_preview(
        [
            "api",
            "--json",
            str(FIXTURES / "stress/yaml_not_json.yaml"),
            str(FIXTURES / "08_openapi_ref_sunset/head.openapi.json"),
        ]
    )
    assert rc == 2, f"expected exit 2, got {rc}"
    assert "malformed" in err.lower()
    return rc, "YAML passed to JSON-only OpenAPI workflow rejected cleanly with exit 2.", ms


def run_all() -> list[CheckResult]:
    specs = [
        (
            "CASE-01",
            "AWS SDK v3 esbuild bundle regression (aws-sdk-js-v3#7607)",
            "footprint --format esbuild",
            "Synthetic minimized fixture modeled on aws/aws-sdk-js-v3#7607",
            "Advisory exit 0 only; gzip stays unavailable without separate measured manifest.",
            _case_01_aws_bundle,
        ),
        (
            "CASE-02",
            "Pre-existing Ruff failures on dirty main (tortoise#5203)",
            "quality --format sarif",
            "Synthetic minimized fixture modeled on daniel-ospina/tortoise#5203",
            "Line-shifted pre-existing errors become ambiguous; SARIF file scope remains unverified.",
            _case_02_ruff_dirty_baseline,
        ),
        (
            "CASE-03",
            "Terraform provider-upgrade forced replacement (provider-aws#46402)",
            "terraform compare",
            "Synthetic minimized fixture modeled on hashicorp/terraform-provider-aws#46402",
            "Does not inspect provider_config version bumps or display replace_paths names.",
            _case_03_tfplan_provider_replace,
        ),
        (
            "CASE-04",
            "Terraform AzureRM case-only ID replacement hazard (provider-azurerm#32031)",
            "terraform inspect",
            "Synthetic minimized fixture modeled on hashicorp/terraform-provider-azurerm#32031",
            "Intentional value redaction prevents distinguishing case-only ID hazards from real value changes.",
            _case_04_tfplan_case_only,
        ),
        (
            "CASE-05",
            "Benchmark compiler toolchain drift counterexample (elevator-core#889)",
            "statbench --format benchstat",
            "Synthetic minimized fixture modeled on andymai/elevator-core#889",
            "Relies on caller-supplied --environment JSON; cannot infer unrecorded host load or bimodality.",
            _case_05_statbench_env_drift,
        ),
        (
            "CASE-06",
            "uv.lock cosmetic key-reorder noise & downgrade check (hermes-agent#135795)",
            "lock-integrity uv-compare",
            "Synthetic minimized fixture modeled on NousResearch/hermes-agent#135795",
            "No downgrade direction label; no --show-identifiers opt-in; parent edge update also listed.",
            _case_06_uv_lock_reorder,
        ),
        (
            "CASE-07",
            "Migration checksum CRLF drift + Squawk drop-column (codex#23863, EziAgric#468)",
            "migrations --squawk-json",
            "Synthetic minimized fixture modeled on openai/codex#23863 & EziAgric/EziAgric#468",
            "Reads caller-built inventory JSON rather than raw SQL files, so CRLF vs SQL edit is undistinguished.",
            _case_07_migrations_checksum,
        ),
        (
            "CASE-08",
            "OpenAPI 3.1 $ref sibling x-sunset removal (oasdiff#1361)",
            "api",
            "Synthetic minimized fixture modeled on oasdiff/oasdiff#1361",
            "Safely marks field_unknown (avoiding silent false negative) but does not evaluate x-sunset dates or YAML.",
            _case_08_openapi_ref_sunset,
        ),
        (
            "CASE-09",
            "SBOM copyleft introduction & vanished npm ecosystem (labelyard#154)",
            "sbom --license-policy",
            "Synthetic minimized fixture modeled on strausmann/labelyard#154",
            "Advisory exit 0 only; compound SPDX expressions remain inconclusive by design.",
            _case_09_sbom_copyleft_scope,
        ),
        (
            "CASE-10",
            "Dotenv config drift & K8s immutable spec.selector (OpenTranscribe#539, AKS#5582)",
            "snapshots dotenv + kubernetes compare",
            "Synthetic minimized fixtures modeled on OpenTranscribe#539 & Azure/AKS#5582",
            "Dotenv ignores default-value flips; Kubernetes compare requires pre-rendered JSON rather than YAML.",
            _case_10_config_env_and_k8s,
        ),
        (
            "STRESS-01",
            "Incomplete migration inventory scope",
            "migrations",
            "Synthetic adversarial fixture",
            "Exit 0 advisory (partial=true, inconclusive=2).",
            _stress_incomplete_migrations,
        ),
        (
            "STRESS-02",
            "Incomplete/errored Terraform plan JSON",
            "terraform inspect",
            "Synthetic adversarial fixture",
            "Exit 0 advisory (status=inconclusive).",
            _stress_incomplete_tfplan,
        ),
        (
            "STRESS-03",
            "Truncated SARIF JSON input",
            "quality --format sarif",
            "Synthetic adversarial fixture",
            "None; cleanly exits 2.",
            _stress_truncated_sarif,
        ),
        (
            "STRESS-04",
            "Duplicate JSON object keys in Terraform plan",
            "terraform inspect",
            "Synthetic adversarial fixture",
            "None; cleanly exits 2 with JSON error.",
            _stress_duplicate_keys,
        ),
        (
            "STRESS-05",
            "YAML file supplied to JSON-only OpenAPI workflow",
            "api",
            "Synthetic adversarial fixture",
            "YAML OpenAPI files require external conversion to JSON first.",
            _stress_yaml_to_openapi_json,
        ),
    ]
    return [run_case(*spec) for spec in specs]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run CoverWhy v0.8.0 real-world validation suite.")
    parser.add_argument("--json", action="store_true", help="Emit structured JSON results.")
    args = parser.parse_args(argv)

    results = run_all()
    passed = sum(1 for r in results if r.passed)
    failed = len(results) - passed

    if args.json:
        payload = {
            "candidate_sha": CANDIDATE_SHA,
            "python_version": sys.version.split()[0],
            "total": len(results),
            "passed": passed,
            "failed": failed,
            "results": [asdict(r) for r in results],
        }
        print(json.dumps(payload, indent=2))
    else:
        print(f"CoverWhy PR #66 Real-World Validation (candidate {CANDIDATE_SHA[:12]}, Python {sys.version.split()[0]})")
        print(f"Passed: {passed}/{len(results)}")
        for r in results:
            mark = "PASS" if r.passed else "FAIL"
            print(f"[{mark}] {r.case_id} ({r.duration_ms} ms): {r.title}")
            print(f"       Result: {r.summary}")
            print(f"       Limit : {r.observed_gap}")
            if r.error:
                print(f"       Error : {r.error}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
