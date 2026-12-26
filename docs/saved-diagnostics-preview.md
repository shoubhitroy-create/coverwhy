# Saved developer evidence: one source preview

CoverWhy's diagnostic idea extends beyond coverage percentages: compare two
saved results, explain what observations changed, and inspect supporting
evidence without uploading the reports or pretending to know the cause.

**Try one example:**

```console
python -m coverwhy_diagnostics_preview demo
```

The synthetic code's Ruff report has **one diagnostic before and one after**,
but the individual findings differ. The corresponding synthetic Git patch
also records a source modification and a config modification. That is context,
not proof the config caused the diagnostic change. The fixture was produced
using local Ruff 0.17.8 and Git; only the synthetic absolute filename was made
relative for portability. No tool needs an external account at runtime.

## Six independent developer workflows

| Task | Command | Input |
| --- | --- | --- |
| Explain dependency snapshot drift | `dependencies compare` | npm lockfiles or pinned Python environment snapshots |
| Inspect performance drift | `benchmark --format … --threshold …` | Saved pytest-benchmark or Google Benchmark JSON |
| Inspect potential API compatibility changes | `api` | OpenAPI 3.x JSON contracts |
| Explain changed static-analysis observations | `quality` | Ruff, ESLint or SARIF JSON |
| Explain changes in security scanner observations | `security` | Trivy or OSV-Scanner JSON |
| Inspect change context around surprising results | `changes summarize` or `changes compare` | Saved standard Git unified patches |

Use `python -m coverwhy_diagnostics_preview <command> --help` to see the
supported arguments. Examples are included in `examples/`. Each workflow
uses its own documented comparison semantics and limitations:

- [Dependency changes](dependency-changes.md)
- [Benchmark reports](benchmark-regressions.md)
- [API contracts](api-contracts.md)
- [Static-analysis comparison](ci-quality-comparison.md)
- [Security scanner changes](security-changes.md)
- [Git patch context](change-context.md)

This is an **experimental source checkout**, not a released package or a
single combined gate. Existing CoverWhy coverage and test-result interfaces
are unchanged. The tools do not run tests or scanners, fetch source or
dependencies, create API contracts, patch files, verify causal relationships,
or certify safety. Each parser uses supported input shapes and input bounds.
Default reports minimize identifying details according to each documented
schema. Dependency names and exact version values are now withheld unless
explicitly requested. Do not treat any summary as anonymized: metadata,
counts, labels or identifiers chosen for inspection can still be sensitive.
Review outputs privately before sharing.
