# 10 Reproducible 30-Second Before/After Demonstrations (PR #66)

Every demonstration below runs locally against checked-in minimized synthetic fixtures modeled on verified 2025–2026 public GitHub issues. Candidate SHA validated: `0fdf500f90ba37d022b3e162547731153b5a9eee`.

---

### Demo 1: Catch an AWS SDK Tree-Shaking Regression Hidden by Shrinking Total Size
* **Problem:** Total bundle size dropped `-227 KB`, so aggregate size checks passed green—yet `dist/barebones.js` grew `+172%` (`+82,402 B`) because `schemas/schemas_0.js` stopped tree-shaking (`aws/aws-sdk-js-v3#7607`).
* **Command:**
  ```console
  python -m coverwhy_product_preview footprint --format esbuild --show-paths validation/v080_real_world/fixtures/01_aws_sdk_bundle/base.meta.json validation/v080_real_world/fixtures/01_aws_sdk_bundle/head.meta.json
  ```
* **Observed Payoff:** Reports `raw_delta_bytes: -227,378` alongside `dist/barebones.js (+82,402 B)` and pins `node_modules/@aws-sdk/client-ec2/dist-es/schemas/schemas_0.js (+82,402 B)` as the sole growth culprit.

### Demo 2: Separate Your PR's New Ruff Error From a Dirty `main` Branch
* **Problem:** `main` already has pre-existing Ruff violations (`SIM401`, `I001`), turning every PR red (`daniel-ospina/tortoise#5203`).
* **Command:**
  ```console
  python -m coverwhy_product_preview quality --format sarif --show-paths --show-rules --confirm-comparable validation/v080_real_world/fixtures/02_ruff_dirty_baseline/base.sarif.json validation/v080_real_world/fixtures/02_ruff_dirty_baseline/head_new_error_and_shift.sarif.json
  ```
* **Observed Payoff:** Isolates `only_in_candidate: 1` (`F841` in `src/auth.py:42`), marks the `+5`-line shifted `SIM401` conservatively as `ambiguous` instead of falsely blaming the author, and returns `only_in_candidate: 0` on clean PRs.

### Demo 3: Spot a Provider-Upgrade Forced Terraform Replacement Without Leaking Secrets
* **Problem:** Bumping `hashicorp/aws` (`6.28 → 6.31`) with zero HCL edits turns a `no-op` resource into a `delete+create` replacement (`hashicorp/terraform-provider-aws#46402`).
* **Command:**
  ```console
  python -m coverwhy_product_preview terraform compare validation/v080_real_world/fixtures/03_terraform_provider_replace/base.plan.json validation/v080_real_world/fixtures/03_terraform_provider_replace/head.plan.json
  ```
* **Observed Payoff:** Surfaces `newly_destructive: 1` (`no_op → destroy_before_create`, `provider_requires_replacement`, `replacement_path_count: 1`) while completely redacting the embedded `api_token` and resource ARN.

### Demo 4: Triage a Single Saved Terraform Plan Before Apply (Plus Known Limitation)
* **Problem:** AzureRM proposes replacing a resource over a `resourcegroups` vs `resourceGroups` ID casing mismatch (`hashicorp/terraform-provider-azurerm#32031`).
* **Command:**
  ```console
  python -m coverwhy_product_preview terraform inspect validation/v080_real_world/fixtures/04_terraform_case_only_hazard/plan.json
  ```
* **Observed Payoff & Honest Limit:** Immediately flags `managed_destructive_records: 1` (`destroy_before_create`) with zero raw value leakage, while intentionally leaving case-only value inspection to local plan review.

### Demo 5: Stop Nightly Compiler Drift From Masquerading as a Benchmark Regression
* **Problem:** `benchstat` reports `+16.06%` (`p=0.000, n=10`), but the nightly `rustc` toolchain changed between runs (`andymai/elevator-core#889`).
* **Command:**
  ```console
  python -m coverwhy_product_preview statbench --format benchstat --effect-threshold 10 --trust-p-values --alpha 0.05 --environment validation/v080_real_world/fixtures/05_benchmark_env_drift/env_drift.json validation/v080_real_world/fixtures/05_benchmark_env_drift/benchstat.csv
  ```
* **Observed Payoff:** Downgrades both slowdowns to `environment_drift_inconclusive` (`changed_fields: ["toolchain"]`); swapping to `env_same.json` promotes both to `trusted_p_effect_increase_advisory` while ignoring `geomean`.

### Demo 6: Cut Through Cosmetic `uv.lock` Key-Reorder Noise
* **Problem:** Upgrading one transitive package (`multidict 6.7.1 → 6.9.1`) reorders `[options.exclude-newer-package]` keys and bloats the git diff (`NousResearch/hermes-agent#135795`).
* **Command:**
  ```console
  python -m coverwhy_product_preview lock-integrity uv-compare validation/v080_real_world/fixtures/06_uv_lock_reorder_drift/base.uv.lock validation/v080_real_world/fixtures/06_uv_lock_reorder_drift/head.uv.lock
  ```
* **Observed Payoff:** Reports `options_changed: false` and isolates the single semantic package version change (`6.7.1 → 6.9.1`) offline with zero resolver invocation.

### Demo 7: Catch Applied Migration Checksum Drift & Destructive DDL Together
* **Problem:** A historical applied SQL migration's SHA-256 changed (`\n → \r\n`) while a new migration adds `DROP COLUMN` (`openai/codex#23863`, `EziAgric/EziAgric#468`).
* **Command:**
  ```console
  python -m coverwhy_product_preview migrations --squawk-json validation/v080_real_world/fixtures/07_migration_checksum_crlf/squawk.json --show-identifiers validation/v080_real_world/fixtures/07_migration_checksum_crlf/base.json validation/v080_real_world/fixtures/07_migration_checksum_crlf/head.json
  ```
* **Observed Payoff:** Surfaces 4 explicit risks: historical digest mutation, mismatch against the caller-reported applied digest, and the path-bound Squawk `ban-drop-column` finding.

### Demo 8: Refuse a Silent Pass on OpenAPI 3.1 `$ref` Sibling `x-sunset` Removal
* **Problem:** Removing a property with `$ref` + sibling `x-sunset` silently passed older `oasdiff` versions (`oasdiff/oasdiff#1361`).
* **Command:**
  ```console
  python -m coverwhy_product_preview api --show-identifiers validation/v080_real_world/fixtures/08_openapi_ref_sunset/base.openapi.json validation/v080_real_world/fixtures/08_openapi_ref_sunset/head.openapi.json
  ```
* **Observed Payoff:** Refuses to declare the removal compatible, emitting `field_unknown` (`"reference with significant sibling keywords; field compatibility unverified."`) on `POST /orders :: legacyCode`.

### Demo 9: Catch Copyleft License Creep AND a Vanished SBOM Ecosystem in One Pass
* **Problem:** A container build pulls in `GPL-3.0-or-later` (`brother-ql`) while minification makes the entire `npm` React frontend vanish from the SBOM (`strausmann/labelyard#154`).
* **Command:**
  ```console
  python -m coverwhy_product_preview sbom --license-policy validation/v080_real_world/fixtures/09_sbom_copyleft_scope_drop/policy.json --show-identifiers validation/v080_real_world/fixtures/09_sbom_copyleft_scope_drop/base.cdx.json validation/v080_real_world/fixtures/09_sbom_copyleft_scope_drop/head.cdx.json
  ```
* **Observed Payoff:** Flags `listed_deny: 1` (`brother-ql`, `GPL-3.0-or-later`) and simultaneously warns `types_observed_only_in_base: ["npm"]`.

### Demo 10: Catch `.env.example` Key Drift & Immutable Kubernetes `spec.selector` Edits
* **Problem:** `.env.example` drops/renames auth keys (`OpenTranscribe#539`) and a Helm render mutates immutable `Deployment.spec.selector` (`Azure/AKS#5582`).
* **Commands:**
  ```console
  python -m coverwhy_product_preview snapshots dotenv --show-keys validation/v080_real_world/fixtures/10_config_env_and_k8s_drift/base.env.example validation/v080_real_world/fixtures/10_config_env_and_k8s_drift/head.env.example
  python -m coverwhy_product_preview kubernetes compare validation/v080_real_world/fixtures/10_config_env_and_k8s_drift/base.k8s.json validation/v080_real_world/fixtures/10_config_env_and_k8s_drift/head.k8s.json
  ```
* **Observed Payoff:** Dotenv reports 2 removed keys + 1 added key with zero secret value leakage; Kubernetes compare flags `explicit_immutable_candidate_count: 1` (`spec.selector`) before rollout.
