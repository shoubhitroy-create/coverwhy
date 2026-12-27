# Functional comparison: diff-cover and CoverWhy

This engineering inventory compares the documented upstream [diff-cover README](https://github.com/Bachmann1234/diff_cover/blob/main/README.rst) and [changelog](https://github.com/Bachmann1234/diff_cover/blob/main/CHANGELOG) with the CoverWhy preview code inspected on 27 Dec 2026 (base `824fcba827db96a568955993a50c634af3d913f1` plus isolated, unmerged changed-line work). The upstream documentation is not a black-box test of every version. CoverWhy production v0.7.2 must not be represented as implementing the preview lanes. Independent adoption, maturity, supported-platform evidence and CI deployment are not inferred from feature lists.

| Capability | diff-cover / diff-quality documented behavior | CoverWhy verified state or in-flight work | Objective gap |
|---|---|---|---|
| Candidate changed-line metric and patch coverage threshold | Compares candidate report with Git change and can fail a minimum patch score | Existing Python two-report `--diff` identifies changed covered, missed, excluded, unmapped and non-code; ordinary `--min-coverage` is overall candidate threshold. Separate Python changed-line threshold is in-flight, not part of the base. | Test precise threshold pass/fail and no-data behavior through the installed CLI, distinct from overall minimum. |
| Native coverage input | Cobertura, Clover, JaCoCo XML and LCOV | Base supports Python JSON source-aware diff; Go statement, Python JSON, LCOV and Cobertura count-only comparison. Candidate LCOV/Cobertura line evidence is an isolated in-flight lane, not yet complete CLI integration. Clover/JaCoCo changed-line support absent from base. | Verify real native fixtures for each dialect, same-name classes, path roots and malformed totals; native line metric only until branch/function support independently validated. |
| Merge reports | Multiple reports can contribute a covered line if any includes a hit | No equivalent verified general candidate report OR merge in base changed-line path. CI artifact handling is not proof of OR semantics. | Test overlap, conflicting executable lines, absent shards, duplicates, incompatible producers, mismatched roots and exact merged counts. Preserve explicit partial evidence; do not let missing coverage fabricate a pass. |
| Select comparison branch / Git patch file | Configurable comparison reference or explicit patch; default diverged-branch comparison | Explicit patch for Python `--diff`. The shell can independently generate a `..` or `...` patch but CoverWhy does not currently provide Git branch selection as native coverage CLI UX. | Explicit reference selection and caller-visible revision IDs; verify two/three-dot differences with real DAG fixtures and fail on missing/moving refs. |
| Working tree/staged/unstaged/untracked | Configurable inclusion of staged, unstaged and untracked changes | A saved explicit patch can represent chosen Git diff scopes, but CoverWhy has no verified equivalent automatic composite selection in the base changed-line command. | Native read-only Git selection mode with explicit controls and integration tests against temporary repositories, renamed/untracked files, intent-to-add and dirty index. |
| Markdown, JSON, HTML and console output | Native reports and HTML source highlighting; can list uncovered lines | Base Python diff produces console, JSON, and HTML. This standalone Markdown renderer adds evidence-first PR summary, including existing mapped loss and measurement erosion. Candidate-only multiformat report projection remains advisory; core is separate. HTML source snippets/highlights across all formats not proven. | Installed output and CLI integration tests for all supported report types; exact line identities, escaped markup, deterministic bounded rendering, zero untrusted source execution; HTML highlighting only where source is verified. |
| Source mapping | Java source-root resolution, branch-aware optional coverage; multiline workaround for XML reports | Python source-aware mapping and deliberate unresolved lineage, no false attribution of short-circuit continuation. Candidate LCOV/Cobertura source matching is in-flight. Go statements are not executable-line coverage. | Real Java duplicate source names and source roots; explicit branch semantics on native Cobertura branch records; preserve unknown when line mapping isn't proven. |
| Coverage scopes and paths | Exclusions apply to coverage and violations; inclusion documented for diff-quality only; quality-report root option | Base Python diff accepts explicit `--exclude` and separator normalization, source root for Python continuations; no verified generalized include or root/filter policies for all candidate formats. | Test same relative and absolute paths, Windows separators, case, conflict aliases, exclusion and inclusion precedence, all-excluded behavior. |
| Numeric score presentation | Configurable integer or two-decimal display and minimum threshold | Overall thresholds use exact fractions; source-aware percentage is nullable for missing mappings. Renderer exposes exact counts and never rounds an actual miss to 100%; changed-line gate needs independent installed verification. | Check 1/3 versus 33.34 threshold, rounded near-100 false pass, blank and malformed threshold, no measured lines, unresolved/opaque scope, separate overall/patch gates. |
| Changed-line violations | diff-quality integrates Python/Java quality tools and existing violation reports, supports threshold and configurable invocation | CoverWhy preview has advisory report/source diagnostics, but not an equivalent validated changed-line lint violation gate or tool-wrapper contract in the base. | Implement a saved violation adapter first (e.g. Ruff/Flake8, Checkstyle XML), exact file/line join with patch, severity policy and missing inputs; no shell execution in report ingestion. Add optional native invocation only with explicit safe command handling, if useful. |
| Convenience options | Quiet mode, TOML configuration, whitespace-ignore, external HTML stylesheet | Explicit patch may already encode whitespace policy provided by user; native equivalents not established for all these options. | Config precedence and strict validation; round-trip Git whitespace options; bounded rendering, quiet failure behavior, no unsafe config hooks or external style loading by default. |
| What changed across revisions | Candidate patch result focuses on changed scope | Two-report Python diff additionally records existing mapped coverage loss/gain, deleted measured code, newly/previously measured lines and incomplete identity evidence. This does not imply superiority for all workflows. | Native real-project replays and source-reviewed fixtures proving this distinction, plus independent developer usability feedback. |

## Phased acceptance backlog

1. **Correctness gate first:** independently verify the isolated Python threshold and candidate LCOV/Cobertura line classification, then integrate with the actual installed command without weakening unknown/unmeasured results. Reuse the exact-fraction oracle and controlled dual-report examples. No deployment until native job evidence.
2. **Formats, roots and merges:** genuine native Clover/JaCoCo examples and alias adversaries; validated OR union only across admissibly comparable report scopes; explicit branch metric policy, separate from executable-line metric. Require no false 100% on empty, partial or opaque input. Test zero, one, two and duplicate report inputs against independent set arithmetic.
3. **Git UX and report equivalence:** read-only bounded Git reference and staged/unstaged/untracked selection, verified two- and three-dot semantics in a branch DAG; deterministic console/JSON/Markdown/HTML and source-safe highlighting, exact before/after test oracles. Never silently broaden or shrink the patch. Keep JSON full fidelity even where summary output is truncated.
4. **Violation analysis:** saved quality-tool outputs first, exact patch intersection, duplicate/uncertain records and policy failure distinct from unavailable report. Only add native tool execution with an explicit command contract and tests. Do not claim a general linter replacement.
5. **Operational quality:** test configuration precedence, explicit filters, whitespace policy, quiet mode, Python-supported platform builds, offline packaging, hostile input and arbitrary path handling. Seek independent developer review on actual changed-line workflows before saying the product is preferable or more mature.

The acceptance bar is reproducible behavior and honest uncertainty, not matching option count or claiming a universal score. Existing project tests and current gates stay enabled while these isolated changes are reviewed.

## Integrated preview updates (not a release)

The table above records the starting engineering inventory. Subsequent isolated
reviewed changes now make these explicit preview workflows available:

- `coverwhy` compares two reports with a separate exact changed-line threshold;
  `coverwhy-diff` accepts candidate-only line or branch evidence with an explicit
  Git patch or read-only native Git selection. A missing or incomplete report is
  not a passing threshold and no baseline is invented.
- Native changed-line formats: coverage.py JSON, LCOV, Cobertura, JaCoCo XML,
  and OpenClover XML. Go statement profiles remain a different metric. Branch
  evidence is explicit and independent of line coverage. Only identifiable
  coverage.py and LCOV branches can be OR-merged with matching caller receipts;
  aggregate branch counts cannot be treated as distinct outcomes.
- `coverwhy-merge-lines` and candidate-only shard inputs union admissibly
  comparable line measurements. Line OR requires exact compatible measured
  identities and caller-attested common revision/configuration. Branch OR
  separately binds report bytes to supplied SHA, revision, configuration and
  producer attestations. Neither independently authenticates provenance.
- Native Git selection records explicit immutable revisions and mutable scope;
  path filters are visible, no-applicable changes are not silently promoted to
  passes, and linked/private source evidence is not read through a bypass.
- `python -m coverwhy_changed_quality` intersects supported saved checker
  findings with candidate patch lines and an explicitly attested analysis scope.
  `python -m coverwhy_quality_runner` optionally invokes only supported fixed
  tools with explicit trusted-source/tool consent. The quality-union API is
  available in Python, but no multi-checker merge CLI is claimed here.
- `python -m coverwhy_diff_review_summary` provides evidence-bound Markdown
  review summaries. The explicit `coverwhy_annotations` module projects
  advisory verified locations as JSON or GitHub workflow annotation syntax;
  it does not publish comments. Supported reporting commands provide inert
  HTML rather than trusting arbitrary checker messages or external styles.

The remaining comparison gaps include configuration-file/quiet-mode convenience,
whitespace and multiline policies, general arbitrary checker integration,
source highlighting beyond verified bounded locations, complete cross-platform
real-producer and editor validation, and independent developer evaluation. No
claim of universal superiority or complete diff-cover compatibility follows
from these narrower verified behaviors.
