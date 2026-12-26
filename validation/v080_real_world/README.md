# CoverWhy v0.8.0 (PR #66) Real-World Product Validation Report

> **Provenance & Scope Statement:** This validation packet evaluates CoverWhy experimental candidate [PR #66](https://github.com/shoubhitroy-create/coverwhy/pull/66) (`feature/v080-30-developer-capabilities`) at exact commit **`0fdf500f90ba37d022b3e162547731153b5a9eee`** on native Windows (`Python 3.13.18` and `Python 3.12.16`). All 10 test cases and 5 adversarial stress tests are **minimized synthetic reproductions** modeled directly on verified 2025–2026 public GitHub issues. No untrusted upstream scripts were executed, no infrastructure was deployed, no private reports were accessed, no core runtime code was modified, and **zero independent user adoption is claimed**.

## Quick Reproduction

```console
python validation/v080_real_world/run_validation.py
python -m unittest test_validation_v080_real_world.py -v
```

---

## 1. Per-Case Comparison vs. Native Tools & Manual Expectations

### Case 01 — AWS SDK v3 esbuild Bundle Regression (`footprint --format esbuild`)
* **Public Issue Modeled:** [`aws/aws-sdk-js-v3#7607`](https://github.com/aws/aws-sdk-js-v3/issues/7607) (minimized synthetic esbuild metafiles in `fixtures/01_aws_sdk_bundle/`).
* **Manual Expected Result:** Total bundle bytes *decrease* by `-227,378 B` (`1,206,496 → 979,118 B`), yet `dist/barebones.js` grows `+82,402 B` (`47,820 → 130,222 B`, `+172.3%`) solely because `node_modules/@aws-sdk/client-ec2/dist-es/schemas/schemas_0.js` stopped tree-shaking.
* **Native Tool Gap:** Aggregate size checks see `-227 KB` and pass green; `esbuild --metafile` outputs raw JSON requiring manual visual inspection to isolate `schemas_0.js`.
* **Observed CoverWhy Result:** Exit `0`. `raw_delta_bytes: -227378`, `raw_file_changes.largest_growth[0]: dist/barebones.js (+82402)`, `module_changes.largest_growth[0]: schemas/schemas_0.js (only_after, +82402)`.
* **Observed Limitations:** Advisory exit `0` only; gzip delta remains `unavailable` unless separate measured manifests are supplied via `--measured-before` / `--measured-after`.

### Case 02 — Pre-Existing Ruff Failures on Dirty `main` (`quality --format sarif`)
* **Public Issue Modeled:** [`daniel-ospina/tortoise#5203`](https://github.com/daniel-ospina/tortoise/issues/5203) (minimized synthetic SARIF 2.1.0 in `fixtures/02_ruff_dirty_baseline/`).
* **Manual Expected Result:** Base `main` has 2 errors (`SIM401:1320`, `I001:1`). PR #1 shifts `SIM401 → 1325` and adds 1 new `F841` (`src/auth.py:42`). PR #2 is clean (same 2 base errors).
* **Native Tool Gap:** `ruff check .` exits non-zero on every PR whenever `main` is dirty, hiding whether the PR author broke anything.
* **Observed CoverWhy Result:** Exit `0`. PR #1: `only_in_candidate: 1` (`F841`), `same_at_location: 1` (`I001`), `ambiguous_groups: 1` (`SIM401`, `unmatched_locations_in_same_file_rule`). PR #2: `only_in_candidate: 0`, `same_at_location: 2`, `ambiguous_groups: 0`.
* **Observed Limitations:** SARIF does not prove complete analyzed file scope (`scope_verified: false`); line-shifted pre-existing findings are conservatively marked `ambiguous` rather than silently matched.

### Case 03 — Terraform Provider-Upgrade Forced Replacement (`terraform compare`)
* **Public Issue Modeled:** [`hashicorp/terraform-provider-aws#46402`](https://github.com/hashicorp/terraform-provider-aws/issues/46402) (minimized synthetic `terraform show -json` plans in `fixtures/03_terraform_provider_replace/`).
* **Manual Expected Result:** `aws_bcmdataexports_export.export["carbon"]` transitions `no-op → delete+create` on `data_query[0].table_configurations` with zero HCL edits; embedded secret `SYNTHETIC_SECRET_TOKEN_DO_NOT_LEAK_9911` must never leak.
* **Observed CoverWhy Result:** Exit `0`. `newly_destructive: 1`, `no_op → destroy_before_create`, `action_reason: provider_requires_replacement`, `replacement_path_count: 1`, `unknown_marker_changed: true`. Secret token and ARN completely withheld.
* **Observed Limitations:** Does not compare `configuration.provider_config` versions to flag provider-upgrade-induced replacements, and withholds `replace_paths` attribute names (`replacement_path_count: 1` only).

### Case 04 — Terraform AzureRM Case-Only ID Replacement Hazard (`terraform inspect`)
* **Public Issue Modeled:** [`hashicorp/terraform-provider-azurerm#32031`](https://github.com/hashicorp/terraform-provider-azurerm/issues/32031) (minimized synthetic plan in `fixtures/04_terraform_case_only_hazard/`).
* **Manual Expected Result:** `delete+create` triggered solely by `resourcegroups` vs `resourceGroups` on `identity_id`.
* **Observed CoverWhy Result:** Exit `0`. `managed_destructive_records: 1`, `destroy_before_create: 1`, `replacement_path_count: 1`.
* **Observed Limitations (Genuine Gap):** Because `coverwhy_tfplan` intentionally never inspects raw `before`/`after` values for privacy, it **cannot** distinguish a case-only cloud ID hazard from a real attribute change.

### Case 05 — Benchmark Compiler Toolchain Drift (`statbench --format benchstat`)
* **Public Issue Modeled:** [`andymai/elevator-core#889`](https://github.com/andymai/elevator-core/issues/889) (minimized synthetic `benchstat` CSV + environment JSONs in `fixtures/05_benchmark_env_drift/`).
* **Manual Expected Result:** `+16.06%` and `+12.40%` (`p=0.000, n=10`) with differing `rustc` nightly toolchains must be classified as environment drift; identical environments should emit increase advisories while ignoring `geomean`.
* **Observed CoverWhy Result:** Exit `0`. With `env_drift.json`: `environment.status: environment_drift`, `changed_fields: ["toolchain"]`, `environment_drift_inconclusive: 2`. With `env_same.json`: `trusted_p_effect_increase_advisory: 2`, `ignored_geomean_rows: 1`.
* **Observed Limitations:** Requires caller-supplied `--environment` JSON; cannot verify unrecorded host load or bimodal sample distributions inside summary CSVs.

### Case 06 — `uv.lock` Cosmetic Key Reordering & Downgrade (`lock-integrity uv-compare`)
* **Public Issue Modeled:** [`NousResearch/hermes-agent#135795`](https://github.com/NousResearch/hermes-agent/issues/135795) (minimized synthetic `uv.lock` pair in `fixtures/06_uv_lock_reorder_drift/`).
* **Manual Expected Result:** Ignore reordered `[options.exclude-newer-package]` keys; isolate 1 semantic version change (`multidict 6.7.1 → 6.9.1`) and detect reversed downgrade (`6.9.1 → 6.7.1`).
* **Observed CoverWhy Result:** Exit `0`. `options_changed: false`, `unique_name_identity_changed: 1` (`6.7.1 → 6.9.1`, and `6.9.1 → 6.7.1` when reversed). Package names withheld by default.
* **Observed Limitations (Two Gaps):** (1) Does not classify version direction (`upgrade` vs `downgrade`); (2) has no `--show-identifiers` opt-in for local review, and parent `aiohttp` also appears under `exact_identity_metadata_changed` because its resolved edge target changed.

### Case 07 — Migration Checksum CRLF Drift + Squawk Hazard (`migrations`)
* **Public Issue Modeled:** [`openai/codex#23863`](https://github.com/openai/codex/issues/23863) and [`EziAgric/EziAgric#468`](https://github.com/EziAgric/EziAgric/issues/468) (minimized synthetic inventory JSONs + Squawk JSON in `fixtures/07_migration_checksum_crlf/`).
* **Manual Expected Result:** Applied migration `0001_logs.sql` changed SHA-256 (`\n → \r\n`); new `0002_drop_col.sql` carries Squawk `ban-drop-column`.
* **Observed CoverWhy Result:** Exit `0`. `finding_counts: {risk: 4, observation: 1}`: emits `historical_digest_changed`, `candidate_differs_from_applied_digest`, `inventory_differs_from_applied_digest`, and path-matched `reported_lint_finding` (`ban-drop-column`, `destructive_change`).
* **Observed Limitations:** Operates on caller-generated inventory JSON rather than raw SQL files, so it cannot distinguish CRLF/LF line-ending drift from semantic SQL edits.

### Case 08 — OpenAPI 3.1 `$ref` Sibling `x-sunset` Removal (`api`)
* **Public Issue Modeled:** [`oasdiff/oasdiff#1361`](https://github.com/oasdiff/oasdiff/issues/1361) (minimized synthetic OpenAPI 3.1 JSON specs in `fixtures/08_openapi_ref_sunset/`).
* **Manual Expected Result:** `legacyCode` (`$ref` + `deprecated: true` + `x-sunset: 2027-06-01`) removed prematurely; `oasdiff v1.35.0` silently dropped `x-sunset` and passed.
* **Observed CoverWhy Result:** Exit `0`. `inconclusive: 1` (`field_unknown` on `POST /orders :: legacyCode`: `"reference with significant sibling keywords; field compatibility unverified."`).
* **Observed Limitations:** Avoids `oasdiff`'s silent false negative, but does not parse `x-sunset` dates against an evaluation date and requires JSON (not YAML).

### Case 09 — SBOM Copyleft Introduction & Vanished Ecosystem (`sbom`)
* **Public Issue Modeled:** [`strausmann/labelyard#154`](https://github.com/strausmann/labelyard/issues/154) (minimized synthetic CycloneDX 1.6 JSONs + license policy in `fixtures/09_sbom_copyleft_scope_drop/`).
* **Manual Expected Result:** `brother-ql` (`GPL-3.0-or-later`) added (denied by policy) while `react` (`pkg:npm/react@19.3.1`) disappears.
* **Observed CoverWhy Result:** Exit `0`. `policy_advisory.listed_deny: 1` (`brother-ql`, `GPL-3.0-or-later`) AND `ecosystem_observation_changes.types_observed_only_in_base: ["npm"]`.
* **Observed Limitations:** Advisory exit `0` only; compound SPDX expressions remain inconclusive by design.

### Case 10 — Dotenv Config Drift & Kubernetes Immutable Selector (`snapshots dotenv` & `kubernetes compare`)
* **Public Issues Modeled:** [`attevon-llc/OpenTranscribe#539`](https://github.com/attevon-llc/OpenTranscribe/issues/539) and [`Azure/AKS#5582`](https://github.com/Azure/AKS/issues/5582) (minimized synthetic fixtures in `fixtures/10_config_env_and_k8s_drift/`).
* **Manual Expected Result:** `.env.example` drops 2 keys, adds 1 key, flips `ENGINE_DIARIZER_BACKEND`, and must redact `DB_PASSWORD`; K8s `Deployment` mutates immutable `spec.selector`.
* **Observed CoverWhy Result:** Exit `0`. `dotenv`: `status: key_drift`, `key_removed: 2`, `key_added: 1`, zero values leaked. `kubernetes`: `explicit_immutable_candidate_count: 1`, `spec.selector: recorded_value_changed`, `image_change: mutable_tag_reference_changed`.
* **Observed Limitations:** `snapshots dotenv` intentionally ignores value changes (so stale default-value pins like `pyannote` vs `native` are not flagged); `kubernetes compare` requires pre-rendered JSON rather than multi-document YAML.

---

## 2. Adversarial Stress & Privacy Matrix

| Stress Case | Input Condition | Observed Exit | Observed Behavior |
| :--- | :--- | :---: | :--- |
| `STRESS-01` | Incomplete migration inventory (`complete: false`) | `0` | `partial: true`, `risk: 0`, `inconclusive: 2` (`inventory_scope_incomplete`, `historical_id_unobserved`). Refuses false deletion claim. |
| `STRESS-02` | Errored/incomplete Terraform plan (`complete: false, errored: true`) | `0` | `status: inconclusive`, `issues: ["producer_declared_incomplete", "producer_declared_error"]`. Refuses false clean pass. |
| `STRESS-03` | Truncated SARIF JSON | `2` | Clean stderr rejection: `report is not valid bounded JSON`. |
| `STRESS-04` | Duplicate JSON keys in Terraform plan | `2` | Clean structured JSON error: `JSON plan contains duplicate object keys`. |
| `STRESS-05` | YAML file passed to JSON-only OpenAPI workflow | `2` | Clean stderr rejection: `malformed UTF-8 JSON or excessively deep structure`. |
| Privacy (Case 03 & 10) | Embedded synthetic secrets (`SYNTHETIC_SECRET_TOKEN_DO_NOT_LEAK_9911`, `SYNTHETIC_ENV_SECRET_4422`) | `0` | Zero occurrences in stdout/JSON output. |
