"""Automated regression tests for the CoverWhy v0.8.0 (PR #66) real-world validation packet."""

from __future__ import annotations

import unittest

from validation.v080_real_world import run_validation


class RealWorldV080ValidationTests(unittest.TestCase):
    def test_case_01_aws_sdk_bundle_regression(self) -> None:
        res = run_validation.run_case(
            "CASE-01", "AWS SDK bundle", "footprint", "synthetic", "", run_validation._case_01_aws_bundle
        )
        self.assertTrue(res.passed, res.error)

    def test_case_02_ruff_dirty_baseline(self) -> None:
        res = run_validation.run_case(
            "CASE-02", "Ruff dirty baseline", "quality", "synthetic", "", run_validation._case_02_ruff_dirty_baseline
        )
        self.assertTrue(res.passed, res.error)

    def test_case_03_tfplan_provider_replace_and_privacy(self) -> None:
        res = run_validation.run_case(
            "CASE-03", "TF provider replace", "terraform", "synthetic", "", run_validation._case_03_tfplan_provider_replace
        )
        self.assertTrue(res.passed, res.error)

    def test_case_04_tfplan_case_only_hazard(self) -> None:
        res = run_validation.run_case(
            "CASE-04", "TF case-only hazard", "terraform", "synthetic", "", run_validation._case_04_tfplan_case_only
        )
        self.assertTrue(res.passed, res.error)

    def test_case_05_statbench_environment_drift(self) -> None:
        res = run_validation.run_case(
            "CASE-05", "Statbench env drift", "statbench", "synthetic", "", run_validation._case_05_statbench_env_drift
        )
        self.assertTrue(res.passed, res.error)

    def test_case_06_uv_lock_reorder_and_downgrade(self) -> None:
        res = run_validation.run_case(
            "CASE-06", "uv.lock reorder", "lock-integrity", "synthetic", "", run_validation._case_06_uv_lock_reorder
        )
        self.assertTrue(res.passed, res.error)

    def test_case_07_migrations_checksum_and_squawk(self) -> None:
        res = run_validation.run_case(
            "CASE-07", "Migrations checksum", "migrations", "synthetic", "", run_validation._case_07_migrations_checksum
        )
        self.assertTrue(res.passed, res.error)

    def test_case_08_openapi_ref_sibling_sunset(self) -> None:
        res = run_validation.run_case(
            "CASE-08", "OpenAPI ref sunset", "api", "synthetic", "", run_validation._case_08_openapi_ref_sunset
        )
        self.assertTrue(res.passed, res.error)

    def test_case_09_sbom_copyleft_and_ecosystem_drop(self) -> None:
        res = run_validation.run_case(
            "CASE-09", "SBOM copyleft", "sbom", "synthetic", "", run_validation._case_09_sbom_copyleft_scope
        )
        self.assertTrue(res.passed, res.error)

    def test_case_10_config_dotenv_and_k8s_immutable(self) -> None:
        res = run_validation.run_case(
            "CASE-10", "Config & K8s", "snapshots+kubernetes", "synthetic", "", run_validation._case_10_config_env_and_k8s
        )
        self.assertTrue(res.passed, res.error)

    def test_stress_incomplete_and_malformed_inputs(self) -> None:
        for fn in (
            run_validation._stress_incomplete_migrations,
            run_validation._stress_incomplete_tfplan,
            run_validation._stress_truncated_sarif,
            run_validation._stress_duplicate_keys,
            run_validation._stress_yaml_to_openapi_json,
        ):
            res = run_validation.run_case("STRESS", fn.__name__, "stress", "synthetic", "", fn)
            self.assertTrue(res.passed, res.error)


if __name__ == "__main__":
    unittest.main()
