# CoverWhy v0.5.1

Incorporates merged PR #10 (compact streaming Go parser, threshold/decimal fixes, cumulative zip-bomb test gap closure, bug report template), **fixes `coverage.py < 7.13.1` JSON compatibility** (verified on the full 509-file `cj81499/advent-of-code` report), renames the GitHub Action to **`CoverWhy Coverage Diff`** for Marketplace name availability, hardens the PyPI/TestPyPI Trusted Publishing workflow, and publishes three reproducible technical case studies plus onboarding, troubleshooting/FAQ, tester program, and adoption tracker docs.

## Install
- **From tag archive (Python 3.9+, zero runtime dependencies):**
  ```bash
  python3 -m pip install https://github.com/shoubhitroy-create/coverwhy/archive/refs/tags/v0.5.1.zip
  ```
- **GitHub Action (SHA-pin for immutable builds):**
  `uses: shoubhitroy-create/coverwhy@v0.5.1` *(Marketplace name: `CoverWhy Coverage Diff`)*

## Changes since `v0.5.0`
### Bug Fixes & Performance
- **Fixed `coverage.py < 7.13.1` compatibility (`coverwhy.py`, `pydiff.py`, `docs/index.html`):** Upstream `coverage.py < 7.13.1` (fixed in `coveragepy/coveragepy#2105`) did not intersect `executed` with `statements` before writing JSON, causing excluded lines and non-statement lines (module docstrings, PEP 649 bare annotations) to appear in `executed_lines` while omitted from `summary.covered_lines`. Gated strictly on `meta.version < 7.13.1` (including `7.13.1` pre-releases), CoverWhy strips `excluded_lines`, validates `0 <= summary.covered_lines <= len(executed - excluded)`, enforces `num_statements`/`missing_lines`/`excluded_lines`/`totals`, and preserves full strict rejection for `>= 7.13.1` and unversioned reports. Verified exact match on `cj81499/advent-of-code` (`11,249 / 11,819 = 95.18%`, `excluded = 1,155`). `pydiff` emits an explicit `source_warnings` notice when non-statement lines are present.
- **Compact streaming Go parser (PR #10, `bc0939f`):** Reduced 1,000,000-block Go CLI peak RSS from `531.62 MB` to **`92.18 MB` (-82.7%)** and wall time from `15.53 s` to **`10.66 s` (1.46× faster)** with exact output parity.
- Rejected underscore numeric literals (e.g. `80_0`) in `parse_threshold()`, fixed negative sign formatting in `_fixed_decimal()`, added `_LyingZipInfo` zip-bomb test (**9/9 = 100%** mutations killed), and added `.github/ISSUE_TEMPLATE/bug_report.yml`.
- Standardized `summary.py` invalid-input/`OSError` exit code to `2` (matching `coverwhy` and `coverwhy-baseline`) and stripped CR/LF in `_write_outputs()` (PR #13).

### Distribution, Case Studies & Documentation
- Renamed `action.yml` `name:` from `CoverWhy` to **`CoverWhy Coverage Diff`** (GitHub user `coverwhy` already exists; `CoverWhy Coverage Diff` has zero user/org/Marketplace collisions).
- Hardened SHA-pinned `.github/workflows/publish-pypi.yml` and `.github/workflows/tests.yml` (Python `3.9`/`3.12`/`3.13` unit matrix, `ruff`, `mypy`, `twine check --strict`, markdown link check, `node24` action SHAs, `.github/dependabot.yml`, and **TestPyPI/PyPI Trusted Publishing**).
- Added case studies: [`spf13/cast`](docs/case-studies/spf13-cast.md), [`go-opentype/opentype`](docs/case-studies/go-opentype.md), and [`coverage.py < 7.13.1` compatibility](docs/case-studies/python-coverage-compatibility.md).
- Added [`SECURITY.md`](SECURITY.md), [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md), [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md), [`docs/ROADMAP.md`](docs/ROADMAP.md), [`docs/LEARNING_GUIDE.md`](docs/LEARNING_GUIDE.md), [`docs/onboarding.md`](docs/onboarding.md), [`docs/troubleshooting.md`](docs/troubleshooting.md), [`docs/tester-program.md`](docs/tester-program.md), and [`docs/adoption-tracker.md`](docs/adoption-tracker.md).
- Converted relative `README.md` links to absolute GitHub URLs for clean PyPI rendering, added Python `3.13`/`3.14` classifiers in `pyproject.toml`, and added CSP-safe metadata in `docs/index.html`.

## Honest Limitations
- `--diff` supports Python `coverage.py` JSON only (Go profiles are rejected with exit `2`) and measures executable-line coverage only (branch data is flagged, not merged).
- On `coverage.py < 7.13.1` reports containing non-statement lines inside `executed_lines`, `pydiff` matches `summary.covered_lines` for totals and warns that upgrading to `coverage.py >= 7.13.1` is required to exclude those non-statement lines from per-line diff attribution.
- Live GitHub Actions execution of the cached-baseline workflow pair on an external fork PR has not yet been performed.
- PyPI / TestPyPI Trusted Publishing requires maintainer account setup before publishing packages.
- AI-assisted development (Antigravity / Codex) was used and verified across this release.
