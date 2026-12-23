# Changelog

All notable changes to CoverWhy are documented in this file.

## Unreleased

### Added
- Python `coverage.py` JSON support (`--format auto|go|coverage-py`, CLI, shared library, GitHub Action, and offline browser UI) using executable-line coverage with explicit unit labeling and excluded-line tracking.
- Reject incompatible comparisons between Go statement profiles and Python executable-line JSON reports.
- Real `coverage.py 7.18.0` example fixtures (`examples/python-base.json`, `examples/python-head.json`) and a safe `pull_request` workflow (`examples/python-pull-request.yml`).
- Strict JSON validation: reject duplicate JSON keys, malformed/overlapping line lists, unsupported format versions, and `summary`/`totals` mismatches against line arrays.

### Fixed
- Single-profile reports retain zero-statement files and packages as N/A instead of crashing or showing NaN.
- The browser no longer displays stale results when a selected profile is rejected or still being read.
- The multi-module workflow example discovers baseline and candidate modules independently, including repositories without a root module.
- Directory coverage gates no longer silently pass newly added under-covered profiles or thresholds that have no applicable measurements. JSON includes the statement totals for added profiles.

## [0.3.0] - 2026-12-23

### Added
- Single-profile inspection mode (`coverwhy profile.out`) showing total, per-package, and per-file coverage sorted lowest first.
- Statement-weighted per-package deltas (`--by-package`) with exact additive `impact_pp` summing to `delta_pp`.
- Multi-module directory comparison (`coverwhy base_dir/ head_dir/`) scanning `*.out` and `*.cov` recursively and flagging `missing_in_head` and `missing_in_base`.
- Repeatable `--exclude GLOB` filtering to exclude generated files or mocks before scoring (exits 2 if nothing measurable remains).
- Exact Python `Fraction`-based `--min-coverage PCT` (0..100) and `--max-drop-pp PP` (>=0) threshold gates.
- Standalone, `html.escape()`'d, CSP-locked HTML report export (`--html report.html`) with no scripts.
- `--version` flag (`coverwhy --version`).
- GitHub Action parity: optional `base` for single-profile mode, `normalize-separators`, `by-package`, `exclude`, `min-coverage`, `max-drop-pp`; new outputs `before-pct`, `after-pct`, `threshold-failed`; bounded escaped Markdown tables (max 30 rows, 200-char paths); Marketplace `branding`.
- Browser UI upgrades: drag-and-drop upload zones, single-profile mode, optional separator normalization with collision detection, exclude glob input, `By file` / `By package` toggle, path search, `Scope only` and `Regressions only` filters, KPI cards, and static HTML export.
- `CONTRIBUTING.md`, `CHANGELOG.md`, and `examples/multi-module.yml`.

### Fixed
- Guard empty profile dicts in `totals()` and `compare()` with `ValueError("no measurable statements")`.

## [0.2.0] - 2026-12-23

### Added
- GitHub Composite Action (`action.yml` + `summary.py`) with bounded, escaped job summaries and `delta-pp` / `scope-changed` outputs.
- Offline browser UI (`docs/index.html`) with strict CSP and JSON download.
- Optional `--normalize-separators` flag with collision detection (contributed by @limeefun in #2, closing #1).
- `pyproject.toml` packaging for `pip install` and example PR workflow.

## [0.1.0] - 2026-12-23

### Added
- Zero-dependency Python CLI (`coverwhy.py`) explaining Go statement-coverage deltas by file with exact duplicate-block deduplication, scope-change detection, `--json`, and `--strict-scope`.
