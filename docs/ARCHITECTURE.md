# CoverWhy Architecture

The original coverage and test-report core is a small zero-dependency
Python 3.9+ engine and offline page, illustrated below. The separate
integrated product preview adds a fixed launcher, explicit saved-evidence
schemas and local interfaces without changing the core gate contracts.
Its larger module and asset inventory, layered dependency boundary,
experimental support and future release acceptance are documented in
[the support and release contract](product-support-and-release.md)
and [local platform guide](product-platform-preview.md). The
core diagram and responsibility table describe the original engine,
not an exhaustive inventory of every preview module.

```mermaid
flowchart LR
    Go["Go coverprofile (.out/.cov)"] --> CW["coverwhy.py<br/>parse, normalize, exclude,<br/>Fraction accounting &amp; thresholds"]
    Py["Python coverage.py JSON (.json)"] --> CW
    Py --> PD["pydiff.py<br/>Git diff parser, renames,<br/>AST multiline mapping"]
    Patch["Git unified diff (--diff)"] --> PD
    Src["Candidate head source (--source-root)"] --> PD
    CW --> Out["CLI text / JSON / CSP HTML"]
    PD --> Out
    CW --> SUM["summary.py (action.yml)<br/>python3 -I · escaped $GITHUB_STEP_SUMMARY"]
    CW --> BL["baseline.py (coverwhy-baseline)<br/>SHA-256 manifest, provenance,<br/>safe zip extraction"]
    Go --> UI["docs/index.html<br/>offline browser parity port (CSP)"]
    Py --> UI
```

## Module Responsibilities

| File | Responsibility | Key Entry Points |
| --- | --- | --- |
| `coverwhy.py` | Go coverprofile streaming parser (packed integer keys/values), strict Python `coverage.py` JSON parser (incl. `< 7.13.1` compat), path normalization, glob exclusion, weighted `impact_pp`, exact `Fraction` thresholds, directory compare, text/JSON/CSP-HTML output. | `parse()`, `parse_coverage_py_json()`, `compare()`, `inspect_profile()`, `evaluate_thresholds()`, `main()` |
| `pydiff.py` | Strict Git unified diff parser (renames, copies, quoted octal paths, hunk validation), line-mapper, optional `--source-root` AST/tokenize multiline continuation mapping, honest `null` changed-line % when unmapped. | `parse_coverage_py_lines()`, `parse_git_diff()`, `compare_python_diff()`, `render_python_diff_html()` |
| `baseline.py` | `coverwhy-baseline` CLI for fork-safe cached baselines: config hashing, immutable SHA-256 manifest creation & verification, freshness/skew checks, zip-slip/cumulative zip-bomb/symlink/special-mode guards, cross-origin redirect auth stripping. | `compute_config_hash()`, `create_baseline_manifest()`, `verify_baseline()`, `_safe_extract_bundle_zip()`, `fetch_github_artifact()`, `main()` |
| `lcov.py` | LCOV tracefile line records. | `parse_lcov()` |
| `cobertura.py` | Cobertura XML line records, no DTD or entities. | `parse_cobertura()` |
| `diagnose.py` | Plain-language diagnosis from counts and optional JUnit results; advisory only. | `diagnose()`, `render_text()` |
| `testhealth.py` | `coverwhy-tests`: bounded JUnit XML parser and comparison of test records (experimental). | `read_report()`, `compare_reports()`, `main()` |
| `coverwhy_triage.py` | Tolerant JUnit reader, error signatures, and the results for one run, two runs, several runs, and tests with coverage. Pure functions; problems in a report become notes. | `read_run()`, `diagnose_run()`, `compare_runs()`, `history()`, `combine()` |
| `coverwhy_tests_cli.py` | `coverwhy-tests diagnose`, `compare`, `history`, `changes`, `demo`; text and escaped Markdown. | `render()`, `main()` |
| `coverwhy_samples.py` | Invented reports for `demo`; the page builds the same ones. | `failures()`, `vanished()`, `coverage()`, `runs()` |
| `summary.py` | GitHub Action composite wrapper invoked via `python3 -I` with all inputs passed through `env:`. Produces bounded (`MAX_ROWS=30`, `MAX_PATH=200`), `html.escape()`'d Markdown tables for `$GITHUB_STEP_SUMMARY`. | `_cell()`, `_write_outputs()`, `main()` |
| `docs/index.html` | Single-file offline browser port with exact CLI parity (10 MiB input cap, zero external requests, `textContent` DOM helper, CSP `default-src 'none'`). | `parseCoveragePyJson()`, `compareProfiles()`, `buildStaticHtml()`, `diagnoseRun()`, `compareRuns()`, `combineChanges()` |

## Core Invariants

1. **Zero runtime dependencies** — Python 3.9+ standard library only in every runtime module.
2. **No silent metric mixing** — Go statement coverage and Python executable-line coverage are tagged separately (`format` / `unit`) and rejected with exit `2` when mixed; `branch_coverage: true` is flagged rather than blended into executable lines.
3. **Exact accounting & thresholds** — `sum(row["impact_pp"]) == delta_pp` (computed in exact `Fraction` arithmetic before rounding to float at output); thresholds never round before comparison.
4. **Honest uncertainty** — count-only verdicts state line/statement identity is unknown without source/diff data; `--diff` sets `changed_line_coverage_pct = None` whenever any changed line is unmapped.
5. **Untrusted input safety** — strict RFC 8259 JSON (no duplicate keys, no `NaN`/`Infinity`), `html.escape(..., quote=True)` + strict CSP on HTML exports, `env:` variable passing in workflows, and streamed byte limits in `baseline.py`.
6. **Stable schema & exit codes** — default `compare()` JSON keys (`before`, `after`, `delta_pp`, `scope_changed`, `files`) stay stable. CLI exit codes: `0` pass, `1` threshold/`--strict-scope` failure, `2` invalid input or incompatible metrics.
