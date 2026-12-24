# Changelog

All notable changes to CoverWhy are documented in this file.

## [Unreleased]

### Added
- Optional `coverwhy-tests` CLI/API for comparing compatible JUnit XML test reports without coverage. Verified with pytest, Node's built-in JUnit reporter, Maven Surefire and the Go JUnit exporter; see [test-health documentation](docs/test-health.md). No test-health browser, Jest/Vitest, Gradle or .NET compatibility claim.

### Fixed
- Cached-baseline save templates explicitly upload only the manifest and coverage report, including files under the hidden bundle directory (issue #16).
- REST artifact fetching now requires the manifest run ID to match GitHub’s workflow-run ID; missing or malformed provenance fails closed.
- Source-aware Python diff preserves exact legacy coverage.py counts and withholds ambiguous executed-line identities instead of reporting false 100% changed-line coverage.
- REST archives must contain exactly the manifest and format-specific report; malformed, extra, unsafe and wrong-format bundles are rejected without promoting unverified data.
- Cached-baseline config identity schema v2 preserves meaningful whitespace and uses full config hashes. Old v1 bundles require regeneration using matching producer/consumer pins; existing coverage CLI/API are unchanged.

## [0.5.1] - 2026-12-23

### Added
- Three reproducible technical case studies: [`docs/case-studies/spf13-cast.md`](docs/case-studies/spf13-cast.md), [`docs/case-studies/go-opentype.md`](docs/case-studies/go-opentype.md), and [`docs/case-studies/python-coverage-compatibility.md`](docs/case-studies/python-coverage-compatibility.md).
- Onboarding & adoption docs: [`docs/onboarding.md`](docs/onboarding.md), [`docs/troubleshooting.md`](docs/troubleshooting.md), [`docs/tester-program.md`](docs/tester-program.md), and [`docs/adoption-tracker.md`](docs/adoption-tracker.md).
- SHA-pinned TestPyPI and PyPI Trusted Publishing (OIDC) workflow (`.github/workflows/publish-pypi.yml`, `pypa/gh-action-pypi-publish@v1.14.3`), hardened to restrict production publishes to non-draft/non-prerelease `refs/tags/v*` tags, verify tag==version match and `--no-deps` wheel install, drop unnecessary permissions on publish jobs, and enforce timeouts.
- Structured GitHub bug report template (`.github/ISSUE_TEMPLATE/bug_report.yml`, PR #10).
- Python `3.13` and `3.14` package classifiers in `pyproject.toml`, and CSP-safe SEO/Open Graph `<meta>` tags in `docs/index.html`.
- Governance, contributor & maintainer docs (PR #12): [`SECURITY.md`](SECURITY.md), [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md), expanded [`CONTRIBUTING.md`](CONTRIBUTING.md), [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md), [`docs/ROADMAP.md`](docs/ROADMAP.md), [`docs/LEARNING_GUIDE.md`](docs/LEARNING_GUIDE.md), and `.github/dependabot.yml`.

### Changed & Fixed
- **Fixed `coverage.py < 7.13.1` JSON compatibility** (`coverwhy.py`, `pydiff.py`, `docs/index.html`) — `coverage.py < 7.13.1` (fixed upstream in `coveragepy/coveragepy#2105`) did not intersect `analysis.executed` with `statements` before emitting JSON, so excluded lines and non-statement lines (module docstrings, PEP 649 bare annotations) could appear in `executed_lines` while omitted from `summary.covered_lines`. Gated strictly on `meta.version < 7.13.1` (including `7.13.1` pre-releases), CoverWhy now strips `excluded_lines`, validates `0 <= summary.covered_lines <= len(executed - excluded)`, enforces `num_statements`, `missing_lines`, `excluded_lines`, and `totals`, and keeps strict rejection for `>= 7.13.1` and unversioned reports. Verified exact match on the full 509-file `cj81499/advent-of-code` JSON report (`11,249 / 11,819 = 95.18%`, `excluded = 1,155`). `pydiff.py` reuses the shared helpers, preserves exact totals via `covered_counts`, and emits an explicit `source_warnings` entry when non-statement lines cannot be separated.
- **Standardized `summary.py` error exit code (`2`) & sanitized `GITHUB_OUTPUT`** (`summary.py`, PR #13): invalid `COVER_*` env vars, bad formats, missing inputs, and `OSError` now print to `stderr` and exit `2` (matching `coverwhy` and `coverwhy-baseline`), while policy failures stay on exit `1`; `_write_outputs()` strips `\r`/`\n` characters.
- **CI matrix & `node24` SHA-pinned upgrades** (`.github/workflows/tests.yml`, `.github/workflows/publish-pypi.yml`, PR #12): runs unit tests across Python `3.9` (`ubuntu-24.04`), `3.12`, and `3.13`, plus `ruff`, `mypy`, markdown relative link checks, `python -m build`, and `twine check --strict`.
- Compact per-file packed-key Go parser and streaming `read_profile()` (`coverwhy.py`, PR #10): reduced 1,000,000-block Go CLI peak RSS from `531.62 MB` to **`92.18 MB` (-82.7%)** and wall time from `15.53 s` to **`10.66 s` (1.46x faster)** with exact output parity.
- Renamed GitHub Action metadata `name:` from `CoverWhy` to **`CoverWhy Coverage Diff`** (`action.yml`) to avoid colliding with the existing GitHub user account `coverwhy` on GitHub Marketplace.
- Rejected underscore numeric literals (e.g., `80_0`) in `parse_threshold()` and fixed negative sign formatting in `_fixed_decimal()` (PR #10).
- Added `_LyingZipInfo` spoofed-header cumulative zip-bomb regression test in `test_baseline.py` (**9/9 = 100%** mutations killed, PR #10).
- Converted relative `README.md` links to absolute GitHub URLs for clean PyPI rendering.

### Known Limitations
- `--diff` supports Python `coverage.py` JSON only (executable lines only; branch data is flagged, not merged). On `coverage.py < 7.13.1` reports with non-statement lines in `executed_lines`, `pydiff` uses `summary.covered_lines` for totals and emits a warning recommending `coverage.py >= 7.13.1` for exact per-line attribution.
- Live GitHub Actions execution of the cached-baseline workflow pair on an external fork PR has not yet been performed.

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
