# Functional comparison: diff-cover and CoverWhy (preview)

This inventory compares the upstream [diff-cover README](https://github.com/Bachmann1234/diff_cover/blob/main/README.rst) and [changelog](https://github.com/Bachmann1234/diff_cover/blob/main/CHANGELOG) with CoverWhy's integrated changed-line preview. Where available, controlled native-report examples were also checked against the installed upstream diff-cover 12.0.0. This is a feature and behavior comparison, not a claim of complete flag compatibility, general superiority, independent adoption, or readiness for a release. These experimental capabilities are present in v0.8.0; published v0.7.2 did not contain them.

| Workflow | CoverWhy preview | Remaining difference or limitation |
|---|---|---|
| Candidate-only changed coverage and patch threshold | `coverwhy-diff`: one candidate report, exact changed-line threshold, explicit Git scope, verified candidate text, no baseline invented. | Incomplete or unknown evidence fails requested gates rather than becoming 100%. |
| Native report formats | coverage.py JSON, LCOV, Cobertura, JaCoCo XML and OpenClover XML. | Different producer measurement policies remain explicit. Go statements are not executable lines. |
| Merge reports | Admissible line OR over exact compatible scopes; explicit JaCoCo module prefixes and receipt-bound union in the candidate command; exact LCOV/coverage.py branch identity OR with hash-bound caller receipts. | No cross-format or aggregate branch OR. Missing evidence is not replaced by hits; receipt hashes bind bytes, not provenance. |
| Git selection | Saved patch, explicit committed or merge-base references, staged/unstaged/working tree, coherent merge-base staged/working tree net patch and opt-in bounded untracked inclusion. | No unsafe union of incompatible mutable coordinate systems, no automatic untracked/private files. |
| Output | Console, machine-readable JSON, Markdown, default inert HTML and advisory annotation projection; candidate CLI can create multiple bounded outputs in one run without clobbering. Opt-in local browser ordinary-line highlighting requires exact immutable Git source and browser-selected matching bytes; raw code is not embedded. An explicitly requested local interactive terminal can show verified ordinary-line misses and nearby hunk context. | No automatic remote comment publication, external stylesheet export (upstream optionally writes a separate CSS file), raw unverified source snippets or portable embedded source code. Full-branch and JaCoCo module metrics cannot use the unverified interactive projection. |
| Branch semantics | Ordinary changed-line coverage, separate changed branch outcomes and fully-covered changed lines as separate explicit metrics in the same candidate command. | Aggregate branch counts cannot acquire identities; exact score equivalence across producer dialects is not asserted. |
| Path scope and roots | Explicit include/exclude, lexical report roots, Java module prefix mappings, source hunk verification. | No suffix guessing, case folding, cross-root ambiguity or sensitive source alias bypass. |
| Native numeric and no-data gates | Exact fraction threshold; no pass solely because a displayed rounded score appears to satisfy it; explicit narrow immutable Git N/A policy, including source-proved single-report Python comment/blank additions with exact head-blob verification. | N/A is a distinct null-score outcome, not 100%. Missing report evidence remains incomplete. |
| Changed-line quality | Saved Ruff/ESLint/SARIF and other verified checker dialects, exact patch overlap, count/clean-line budgets, explicit quality-union CLI with complete per-tool receipts. | No arbitrary checker commands or plugins. Fixed isolated native Ruff/Pyflakes and audited stock Flake8/Pycodestyle runners are opt-in and distinct from saved reports. A clean score requires complete per-tool scope. |
| Convenience | Bounded typed JSON candidate policy (CLI wins), candidate and paired quiet mode, explicit filters, machine-readable output. | Configuration and outputs not uniform across every specialized CLI; no unsafe interpolation, automatic whitespace omission or minimum-change bypass. |
| Explanation across revisions | Paired coverage can explain misleading denominator change, measurement erosion and mapped line loss/gain. | Controlled native examples are not a substitute for independent real-project trials. |

## Migration quickstart

Use a locally reviewed and installed preview distribution. These examples assume a candidate report and checkout belonging to the intended revision. Literal source matches do not prove report provenance.

```sh
# Standard patch floor using the explicitly selected native report format
coverwhy-diff head.info --format lcov --git-root . --git-mode merge-base \
  --git-base main --git-head HEAD --source-root . --min-changed-coverage 90

# Multiple outputs; paths must not exist beforehand
coverwhy-diff head.info --format lcov --diff change.patch --source-root . \
  --min-changed-coverage 90 --json-file result.json \
  --markdown-file result.md --html-file result.html --annotations-file result.txt

# Compatible same-format shards, with caller attestation
coverwhy-diff unit.info integration.info --format lcov --diff change.patch \
  --source-root . --same-revision-and-config --min-changed-coverage 90
```

For full branch-complete line semantics, request `--min-fully-covered-changed-lines PCT` in the candidate command (the [standalone route](fully-covered-changed-lines.md) is retained). Java same-basename reports with distinct module roots require the explicit `--jacoco-module-receipts` and `--attest-module-receipts` contract; see [JaCoCo module lines](jacoco-module-lines.md). Optional offline ordinary-line source highlighting and both unified routes are described in [candidate-only review](candidate-only-diff.md). Run fixed native lint tools explicitly under the [trusted runner contract](quality-runner-preview.md) or ingest saved reports; use [changed quality](changed-quality-preview.md), [additional checker adapters](changed-quality-extra-adapters.md), and [quality union](quality-union.md) for the per-tool completeness contract. See [scope selection](diff-scope-selection.md), [changed-line gate](changed-line-gate.md), and [review summary](diff-review-summary.md) for details.

Use `--config-file policy.json` for the typed candidate threshold/filter policy (CLI flags take precedence); `--quiet` keeps errors and gate failures visible. These are not upstream TOML/implicit whitespace semantics. Output paths must be outside an explicitly selected native Git worktree.

Exit 0 for a requested gate means its declared evidence policy is met (or an explicitly permitted N/A outcome); exit 1 indicates a failed or incomplete gate and exit 2 indicates invalid or unsupported input. Advisory output can be inconclusive even with exit 0, so retaining the actual CLI exit status and not converting lack of evidence into pass matters.

## Controlled comparisons and release boundaries

- A candidate change with one of three executable lines covered can fail the patch floor even when overall coverage is 101 of 103. The two thresholds remain separate.
- Compatible line shards use exact set arithmetic. A missing shard or inconsistent measurement universe is deliberately incomplete; it cannot turn an unchanged report into a passing coverage claim.
- [Fully covered changed lines](fully-covered-changed-lines.md) records native JaCoCo, OpenClover, LCOV and Cobertura comparisons including actual diff-cover 12.0.0 behavior. Ordinary line, branch outcome and full-line metrics are not interchangeable. Only the controlled native Cobertura fixture demonstrates the same branch-flag metric in both tools.
- Remaining risks include complete native platform verification, interactive editor and broader source-highlighting platform usability, broader report dialect coverage and remaining restricted route UX, human review and real external use. These are separate from local functionality. Do not claim universal replacement, full diff-quality plugin compatibility or a blanket pass based on the inventory.

The acceptance bar is reproducible installed behavior and honest uncertainty, not matching option count. Preserve existing overall coverage and integrity gates.
