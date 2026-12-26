# Diagnostic use-case map

This source preview addresses 30 distinct developer problems across 18
saved-evidence workflow families. The count identifies tasks rather than
producer formats, output modes, flags, test counts, or separate products.
These are diagnostic observations, not independently verified adoption,
proof of root cause, complete risk assessment, or gate decisions.

All commands below run under `python -m coverwhy_product_preview`; the
individual modules and their supported inputs are also documented in
[the preview guide](product-diagnostics-preview.md). In each case the user
supplies the selected evidence files. No report is fetched, no tests or
scanners are run, and no package, repository, database, cluster, registry or
infrastructure is changed by the diagnostic.

| # | Developer task | Workflow | Evidence and limit |
| --- | --- | --- | --- |
| 1 | See changed pinned dependency versions and locations | dependencies | Native npm v2/v3 and pip-generated samples; a moved location is not a guessed version match. |
| 2 | Detect changed duplicate installations and dependency declaration scopes | dependencies | Nested-copy and root runtime/dev-declaration tests; workspace declarations are not double-counted as installed copies. |
| 3 | Notice recorded source/integrity/link changes despite a stable version | dependencies | Same-version metadata regressions; an equal hash does not prove provenance. |
| 4 | Identify observed benchmark timing regression candidates | benchmark | Native benchmark examples and unit/threshold arithmetic; incompatible timers or explicit environment drift remain inconclusive. |
| 5 | Review potential API breakage from changed request/response declarations | api | Native synthetic FastAPI contracts and directional schema tests; unsupported schema/reference semantics remain unknown. |
| 6 | Distinguish new lint observations from an already dirty baseline | quality | Actual Ruff output and dirty-baseline fixture; location-shift ambiguity cannot establish newly introduced debt. |
| 7 | Explain changes in already-recorded vulnerability scanner findings | security | Trivy/OSV producer-shaped fixtures and identity tests; scanner scope loss is not remediation. |
| 8 | Inspect surrounding Git patch facts when another result is surprising | changes | Native Git patch/numstat comparisons; counts are patch records, not executable lines or cause. |
| 9 | Identify destructive infrastructure action changes even at equal aggregate counts | terraform | Synthetic JSON plan scenarios; incomplete plans cannot establish absence of risk. |
| 10 | Identify frontend size changes hidden by equal net totals | footprint | Recorded esbuild/file-manifest samples and offsetting contribution tests; partial scope cannot establish budget satisfaction. |
| 11 | Separate JSON structural/value drift from user-declared volatile scalar fields | snapshots | Exact numeric/boolean and mask-boundary tests; removed masks stay structural changes, arrays compare positionally. |
| 12 | Find missing/new dotenv assignment keys between templates | snapshots | Quoting, multiline and duplicate-key tests; value changes are not treated as missing keys. |
| 13 | Detect changed, moved or unobserved historical/applied migration entries | migrations | Explicit inventory/digest/checksum fixtures; partial inventory is not a confirmed deletion. |
| 14 | Find missing ranks or early inserts in an explicitly ordered migration sequence | migrations | Rank and append-boundary tests with exact representable numeric limits; no order inferred from names. |
| 15 | Associate saved SQL migration hazard findings with exact candidate inventory IDs | migrations | Public producer-shaped Squawk example and exact association tests; no SQL execution or database safety guarantee. |
| 16 | Detect recorded SBOM component drift beyond lockfile intent | sbom | Published-schema and synthetic PURL cases; unidentified identity or missing ecosystem coverage makes absence inconclusive. |
| 17 | Review recorded license evidence and explicit license policy observations | sbom | License-ID and missing/compound evidence tests; no legal compliance conclusion. |
| 18 | Identify changes in explicit recorded SBOM outgoing relationships | sbom | Graph-edge and missing/empty/inverse relationship fixtures; no inferred resolution or reachability. |
| 19 | Investigate compiled size growth in reported text/data/BSS and listed symbol sizes | binary | Native Linux C rebuild with GNU size/nm, not executable execution; symbol overlap and BSS are not on-disk bytes. |
| 20 | Identify container layer-digest churn and compressed descriptor evidence | binary | Official OCI schema fixture plus synthetic comparison; repeated/unknown layers and config remain separate, not network transfer estimates. |
| 21 | Inspect potential immutable Kubernetes object changes before rollout | kubernetes | Synthetic selector, StatefulSet and Service evidence; ambiguous namespace aliases remain unknown, not confirmed identity or rollout behavior. |
| 22 | Compare declared Kubernetes CPU/memory/storage resource requests and limits | kubernetes | Exact quantity and role tests; missing quantities are not zero or actual scheduler results. |
| 23 | Inspect mutable tag and digest-pinning changes in rendered workload images | kubernetes | Tag/digest fixtures; digest syntax does not certify provenance or safety. |
| 24 | Detect changes in explicit rendered pod/container security settings and inheritance | kubernetes | Inheritance, false-vs-absent fixtures; not effective runtime privilege proof. |
| 25 | Diagnose type-error debt and missing/failed checker information | typecheck | Actual mypy 2.5 output; Pyright fixture-tested; empty unknown/checker failure cannot establish a clean check. |
| 26 | Assess the adequacy of repeated-run timing/statistical evidence | statbench | Native benchstat and hyperfine exports; insufficient samples, unknown p-values and environment drift remain inconclusive; no p-value computation. |
| 27 | Determine a declared minimum candidate SemVer bump from existing compatibility-check evidence | contracts | Published oasdiff/Buf shapes and policy tests; warnings or unknowns need review, existing break observations are not waived. |
| 28 | Find differences between explicit project manifest declarations and corresponding saved lock roots | lock-integrity | Native npm fixtures; missing optional records are separate from asserted stale locks. |
| 29 | Inspect direct/transitive recorded dependency reachability from explicit roots | lock-integrity | Native uv and synthetic Cargo metadata; missing/ambiguous roots and optional contexts are incomplete, not resolver results. |
| 30 | Maintain exact, time-bounded local exceptions for existing scanner observations | security-policy | Active/expired/unmatched/ambiguous suppression fixtures; only changes the advisory review queue, never underlying scan state. |

## Verification boundaries

Actual local producer evidence includes npm/uv/pip, pytest-benchmark,
Google Benchmark, benchstat/hyperfine, FastAPI, Ruff/mypy, Git and GNU
Binutils. Other supported formats have published producer-shaped or
synthetic fixtures, not all native tool runs. Terraform/OpenTofu and
Kubernetes examples are synthetic; no provider calls, cluster deployment
or real-world outage reproduction occurred. Cargo TOML workflows require
Python 3.11+ and the other supported source-preview JSON/text workflows
use Python 3.9+. A full comparison never establishes tester participation,
adoption, production readiness, or complete scope.

The tools withhold identifying details according to their particular
schemas. Counts, bounded numeric values, categories and tool-specific safe
metadata may still reveal project context. Explicit identifier options
are for private inspection. Review reports before sharing: even minimized
output is not guaranteed anonymous. Invalid input, incomplete observations,
unverified comparability and numeric changes have different meanings.
