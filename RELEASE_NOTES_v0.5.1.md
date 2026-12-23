# CoverWhy v0.5.1

Incorporates merged PR #10 (compact streaming Go parser, threshold/decimal fixes, cumulative zip-bomb test gap closure, bug report template), renames the GitHub Action to **`CoverWhy Coverage Diff`** for Marketplace name availability, prepares PyPI/TestPyPI Trusted Publishing, and publishes the reproducible `spf13/cast` case study and 5-minute onboarding guide.

## Install
- **From tag archive (Python 3.9+, zero runtime dependencies):**
  ```bash
  python3 -m pip install https://github.com/shoubhitroy-create/coverwhy/archive/refs/tags/v0.5.1.zip
  ```
- **GitHub Action (SHA-pin for immutable builds):**
  `uses: shoubhitroy-create/coverwhy@v0.5.1` *(Marketplace name: `CoverWhy Coverage Diff`)*

## Changes since `v0.5.0`
### Performance & Fixes (PR #10, `bc0939f`)
- Replaced the flat 5-tuple dict in `coverwhy.parse()` with per-file dicts using packed integer block keys (tuple fallback for coordinates `>= 65536`) and packed `(size << 1) | seen` values, and streamed Go coverprofiles line-by-line in `read_profile()`.
  - Measured on **1,000,000 Go blocks (55.92 MB/side):** CLI dropped from `15.53 s` / `531.62 MB` peak RSS (`v0.5.0`) to **`10.66 s` / `92.18 MB` peak RSS (-82.7% RAM, 1.46x faster)** with exact output parity.
- Rejected underscore numeric literals (e.g. `80_0`) in `parse_threshold()`.
- Fixed negative sign handling in `_fixed_decimal()` (`-1` at precision 2 now formats as `"-0.01"` instead of `"-1.99"`).
- Added a `_LyingZipInfo` streaming zip-bomb regression test in `test_baseline.py` (**9/9 = 100%** mutations killed).
- Added `.github/ISSUE_TEMPLATE/bug_report.yml` for structured tester feedback.

### Distribution & Documentation
- Renamed `action.yml` `name:` from `CoverWhy` to **`CoverWhy Coverage Diff`** (GitHub user `coverwhy` already exists; `CoverWhy Coverage Diff` has zero user/org/Marketplace collisions).
- Added SHA-pinned `.github/workflows/publish-pypi.yml` for **TestPyPI and PyPI Trusted Publishing (OIDC)** (`pypa/gh-action-pypi-publish@v1.14.3`).
- Converted relative `README.md` links to absolute GitHub URLs for clean PyPI rendering, and added Python `3.13`/`3.14` classifiers in `pyproject.toml`.
- Published reproducible [`docs/case-studies/spf13-cast.md`](docs/case-studies/spf13-cast.md) and [`docs/onboarding.md`](docs/onboarding.md).

## Honest Limitations
- `--diff` supports Python `coverage.py` JSON only (Go profiles are rejected with exit `2`) and measures executable-line coverage only.
- Real-world testing on `cj81499/advent-of-code` (`coverage.py 7.12.0`, Python `3.15.2`, `branch_coverage: true`) revealed that `coverage.py` can emit module docstrings and executed `def ...: # pragma: no cover` headers inside `executed_lines` while excluding them from `summary.covered_lines`. CoverWhy rejects these cleanly with exit `2` rather than miscounting; support is queued for a follow-up PR.
- Live GitHub Actions execution of the cached-baseline workflow pair on an external fork PR has not yet been performed.
- PyPI / TestPyPI Trusted Publishing requires maintainer account setup before publishing packages.
- AI-assisted development (Antigravity / Codex) was used and reviewed across this release.
