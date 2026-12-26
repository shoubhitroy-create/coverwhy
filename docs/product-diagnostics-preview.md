# Compare saved developer evidence: source preview

The common thread of CoverWhy is understanding **what changed in evidence you
already have** before guessing the cause. These standalone comparison tools
use explicitly supplied local files, recognized producer formats, conservative
matching and transparent uncertainty. They are not test runners, scanners,
deployment tools, universal observability systems or safety gates.

Try the second synthetic demo from this checkout:

```console
python -m coverwhy_product_preview demo
```

A local Linux C rebuild yielded unchanged text/data, increased BSS, and an
increased reported symbol size. The tool presents those saved numbers
separately rather than claiming that the binary's file size or running memory
grew by the same amount. The original Ruff/Git context example remains:

```console
python -m coverwhy_product_preview report-demo
python -m coverwhy_product_preview --help
```

## Independent developer workflows

See the [30 developer use cases](diagnostic-use-cases.md), grouped across
18 workflow families without counting formats or flags as separate products.

The first six remain available unchanged; see [saved diagnostics preview](saved-diagnostics-preview.md).
Choose the particular report you already have. The seven next workflows
are:

| Task | Command under `python -m coverwhy_product_preview` | Saved input / guide |
| --- | --- | --- |
| Understand infrastructure plan changes | `terraform inspect` / `terraform compare` | [Terraform/OpenTofu plan JSON](tfplan-triage.md) |
| Investigate bundle or artifact footprint growth | `footprint --format esbuild` / `--format manifest` | [esbuild metafiles / measured file manifest](footprint-regressions.md) |
| Compare database migration evidence | `migrations` | [migration inventories / optional saved Squawk report](migration-safety.md) |
| Explain snapshot or environment-template changes | `snapshots json` / `snapshots dotenv` | [JSON / dotenv key snapshots](ci-snapshot-comparison.md) |
| Inspect software supply-chain inventory drift | `sbom` | [CycloneDX or SPDX JSON](sbom-changes.md) |
| Investigate binary section, symbol or container-layer size changes | `binary sections` / `symbols` / `oci` | [GNU reports / OCI image manifests](binary-artifact-sizes.md) |
| Inspect Kubernetes rendered manifest changes | `kubernetes compare` | [saved rendered JSON](kube-manifest-changes.md) |

Additional specialized evidence workflows preserve their own stricter semantics:

| Task | Command | Guide |
| --- | --- | --- |
| Review type-checker error debt and missing/failed checker evidence | `typecheck --format mypy` or `pyright` | [type-checker reports](ci-typecheck-debt.md) |
| Review repeated-run performance measurements and declared environment drift | `statbench --format hyperfine` or `benchstat` | [repeated benchmark evidence](repeated-benchmark-evidence.md) |
| Consolidate or compare external API/protobuf checker observations | `contracts summarize` or `contracts compare` | [oasdiff and Buf contract reports](contract-reports.md) |
| Validate recorded lock/manifest/graph consistency and dependency relationships | `lock-integrity npm-check`, `uv-compare`, `cargo-compare`, `uv-graph`, `cargo-graph` | [lock integrity](lock-integrity.md) |
| Select meaningful scanner observations for human review, honoring explicitly scoped and expiring exceptions | `security-policy` | [security review policy](security-review-policy.md) |

Run the saved mypy 2.5 example with its actual exit codes (before 0,
after 1): `python -m coverwhy_product_preview typecheck examples/typecheck-preview/before.jsonl examples/typecheck-preview/after.jsonl --format mypy --base-exit-code 0 --candidate-exit-code 1`.
This is synthetic source evidence from an actual local checker run.

Each command has its own `--help`. Python 3.9+ supports the JSON and text
commands; `lock-integrity` TOML workflows require Python 3.11+ for its
standard-library TOML reader. No additional runtime dependency is installed.
The schemas are documented separately;
one comparison's private identifier slots are not global identities.
Report findings from each source independently: a manifest change doesn't
prove a deployment failed, a package listing doesn't prove a vulnerability,
a static change doesn't prove test behavior, and an explicit measurement
change isn't a complete causal explanation.

Everything in this source preview works **without runtime dependencies or
network requests**. It neither discovers reports automatically nor alters the
separate workspace discovery contract. No new package script registration or
existing coverage/JUnit CLI change is included. Output formatting options and
budgets support these workflows; they are not additional products. Saved
inputs and reports may contain or reveal sensitive context. Default minimized
reports do not constitute anonymization or a guarantee that all metadata is
private. Keep originals and reports private; use each module's documented
opt-in identifier options only when useful. Every policy or comparison result
is advisory; unsupported input, incomplete scope and unmatched evidence stay
distinct rather than implying a pass.
