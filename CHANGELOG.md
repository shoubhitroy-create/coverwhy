# Changelog

All notable changes to CoverWhy are documented in this file.

## [0.5.1] - 2026-12-23

### Added
- Reproducible `spf13/cast` technical case study ([`docs/case-studies/spf13-cast.md`](docs/case-studies/spf13-cast.md)) and 5-minute tester onboarding guide ([`docs/onboarding.md`](docs/onboarding.md)).
- SHA-pinned TestPyPI and PyPI Trusted Publishing (OIDC) workflow (`.github/workflows/publish-pypi.yml`, `pypa/gh-action-pypi-publish@v1.14.3`).
- Structured GitHub bug report template (`.github/ISSUE_TEMPLATE/bug_report.yml`, PR #10).
- Python `3.13` and `3.14` package classifiers in `pyproject.toml`.

### Changed & Fixed
- Compact per-file packed-key Go parser and streaming `read_profile()` (`coverwhy.py`, PR #10): reduced 1,000,000-block Go CLI peak RSS from `531.62 MB` to **`92.18 MB` (-82.7%)** and wall time from `15.53 s` to **`10.66 s` (1.46x faster)** with exact output parity.
- Renamed GitHub Action metadata `name:` from `CoverWhy` to **`CoverWhy Coverage Diff`** (`action.yml`) to avoid colliding with the existing GitHub user account `coverwhy` on GitHub Marketplace.
- Rejected underscore numeric literals (e.g., `80_0`) in `parse_threshold()` and fixed negative sign formatting in `_fixed_decimal()` (PR #10).
- Added `_LyingZipInfo` spoofed-header cumulative zip-bomb regression test in `test_baseline.py` (**9/9 = 100%** mutations killed, PR #10).
- Converted relative `README.md` links to absolute GitHub URLs for clean PyPI rendering.

### Known Limitation Discovered (v0.5.1)
- Real-world testing against `cj81499/advent-of-code` (`coverage.py 7.12.0`, Python `3.15.2`, `branch_coverage: true`) revealed that `coverage.py` can emit module docstrings and executed `def ...: # pragma: no cover` headers inside `executed_lines` while excluding them from `summary.covered_lines`. CoverWhy rejects these cleanly with exit `2` rather than miscounting; support is queued for a follow-up PR.

## [0.5.0] - 2026-12-23

### Added
- Optional source-aware Python coverage diff (`pydiff.py`, `--diff PATCH`, `--source-root DIR`) distinguishing changed covered/missed/excluded/unmapped lines, existing mapped newly covered/lost/exclusion transitions, deleted lines, Git renames/copies, line shifts, and AST multiline continuations while withholding percentages whenever any changed line is unmapped.
- Optional cached-baseline manifest & verifier (`baseline.py`, `coverwhy-baseline` CLI) with immutable SHA-256 manifests, exact commit/tree/repo/branch/format/unit/metric/config-hash verification, cross-origin redirect auth stripping, zip-slip/cumulative zip-bomb/duplicate-member/symlink-overwrite guards, fork-origin `head_repository_id` checks, server timestamp freshness checks, pagination limits, and copyable SHA-pinned Go/Python workflows (`examples/cached-baseline-*.yml`, `docs/cached-baseline.md`).
- Reproducible six-repository real-world local validation harness and report (`scripts/validate_real_world.py`, `docs/validation-report.md`; pinned to `v0.4.0` baseline commit `246fec22`).

### Fixed
- Count-only verdicts (`explain_delta` / `explainDelta`) now report NET counts and warn that line/statement identity is unknown without source/diff data.
- Directory mode skips unrelated valid JSON files (e.g. `package.json`) with warnings on `stderr` while still failing on malformed coverage reports or missing expected profiles.
- Exact threshold failures display sufficient decimal precision to show why a check failed (e.g. `79.996%` vs `80.000%` for `19999/25000`).
- Closed stdout pipes (`BrokenPipeError`) no longer emit tracebacks and preserve exact coverage/scope exit codes.
- All four cached-baseline workflow examples pass GitHub context values through `env:` instead of raw shell interpolation, clean `.coverwhy-baseline` before cache restore, hash `go.sum`/Python lockfiles when present, pin `coverage`/`pytest` versions consistently, isolate candidate venv in `$RUNNER_TEMP/head-venv`, and pin to merged PR #7 commit `b2ebc74b6dec2207cf8a2832799b47e2697eaeec`.
- Final `baseline.py` audit hardening: refuse cross-origin pagination `Link` URLs, strip `Authorization` on cross-origin direct `archive_download_url` fetches, require server-side `created_at` when `max_age_days` is enabled, and reject non-regular Unix zip member modes (e.g. FIFOs/devices) in addition to symlinks.

### Limitations
- `--diff` supports Python `coverage.py` JSON only (Go block/statement profiles are rejected with exit `2`) and measures executable-line coverage only.
- `--min-coverage` / `--max-drop-pp` gate overall coverage, not changed-line coverage.
- Live GitHub Actions execution of the cached-baseline workflow pair on an external fork PR has not yet been performed (verified locally and via mocked HTTP API tests).

## [0.4.0] - 2026-12-23

### Added
- Python `coverage.py` JSON support (`--format auto|go|coverage-py`, CLI, shared library, GitHub Action, and offline browser UI) using executable-line coverage with explicit unit labeling and excluded-line tracking.
- Reject incompatible comparisons between Go statement profiles and Python executable-line JSON reports.
- Factual accounting verdict (`explain_delta`) in CLI text, static HTML exports, GitHub Action job summary, and browser UI explaining real coverage gains vs dropped/excluded code.
- Format-aware scope hints (`--source`/`--omit`/exclusions for Python vs build tags/package filters for Go) and actionable error messages for XML/LCOV inputs.
- Interactive 5-scenario demo in `docs/index.html` contrasting misleading jumps (Go deleted file, Python deleted file, Python `# pragma: no cover`) with real coverage gains (Go and Python new tests).
- 5-minute Go & Python GitHub Action quickstart (`docs/quickstart.md`), reproducible offline integration guide (`docs/integration-guide.md`), real `coverage.py 7.18.0` fixtures (`examples/python-base.json`, `examples/python-head.json`), and safe `pull_request` workflow (`examples/python-pull-request.yml`).
- Strict RFC 8259 JSON validation: reject `NaN`/`Infinity` constants, duplicate JSON keys (Python & JS), malformed/overlapping line lists, unsupported format versions, and `summary`/`totals` mismatches against line arrays.
- Directory comparisons now display `head_only_totals` for newly added modules/profiles in CLI text and HTML exports.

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
