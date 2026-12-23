# HANDOFF — Python `coverage.py` JSON Support

## Branch & Base

- **Repository:** `https://github.com/shoubhitroy-create/coverwhy`
- **Feature branch:** `feat/python-coverage-json`
- **Verified base:** `origin/review/coverage-correctness-20261223` (`ee4ab3e895e74d5a96746e1cda637f1742352a05`, CI run `51345285340`)
- **`main` at start (untouched):** `025280ccfa6357d0bfce32b8f032ce2af0e984c0` (`v0.3.0`)
- **Commit SHA on branch:** see `git rev-parse HEAD` (recorded in PR / final summary; kept out of self-referential commit).

## What Was Built

1. **Input-format adapter & explicit metric units (`coverwhy.py`):**
   - Added `Profile(files, format, unit, excluded, branch_data_present)` (`NamedTuple`, Python 3.9+ stdlib only, zero runtime dependencies).
   - Preserved `parse(lines)`, `read(path)`, and Go JSON output schema identically for backward compatibility (`compare()` and `inspect_profile()` omit `format`/`unit` for Go profiles; Python `coverage-py` reports always include `"format": "coverage-py"`, `"unit": "executable lines"`, and excluded-line counts).
   - Added `parse_go()`, `parse_coverage_py_json()`, `detect_format(text, path=None)`, `parse_profile()`, and `read_profile()`.
   - Explicit incompatible-metric rejection: comparing Go (`statements`) against Python (`executable lines`) raises `ValueError("incompatible coverage metrics: ...")` and exits `2` in CLI, directory comparison, GitHub Action, and browser UI.
   - Strict `coverage.py` JSON validation: rejects empty/invalid JSON, duplicate JSON object keys (`object_pairs_hook`), unsupported `meta.format` (supports `2` and `3`, plus legacy 5.x/6.x JSON with `meta.version` or `meta.branch_coverage`), non-printable paths, missing/invalid/duplicate/overlapping line lists (`executed_lines`, `missing_lines`, `excluded_lines`), and `summary`/`totals` mismatches against line arrays.
   - Preserves zero-measurable-line files (e.g. `__init__.py`) as `pct: None` (`N/A`), matching `ee4ab3e`.
   - Tracks `excluded_lines` (`# pragma: no cover`) per file and package in both single-profile and comparison reports (including diffs where only excluded counts shifted).
   - Detects `meta.branch_coverage: true` and explicitly notes that v1 measures **executable-line coverage only** (never compares combined line+branch `percent_covered`).
   - Directory compare (`compare_dirs`) now scans `*.out`, `*.cov`, and `*.json`, preserves `head_only_totals` threshold gating for newly added profiles (`ee4ab3e`), and rejects format mismatches per matched profile.
   - Added `--format {auto,go,coverage-py}` CLI flag.

2. **GitHub Action (`action.yml`, `summary.py`):**
   - Added optional `format` input (`default: 'auto'`).
   - Displays metric units (`statements` vs `executable lines`), excluded-line counts/deltas, and branch-data notice while retaining `html.escape()`, `<code>` cells, 30-row cap, 200-char path limit, and `contents: read` fork safety.

3. **Offline browser UI (`docs/index.html`):**
   - Added `parseCoveragePyJson()`, `checkNoDuplicateJsonKeys()`, `detectFormat()`, `parseProfile()`, `compareProfiles()`, and `inspectProfileData()` while keeping `parse()`, `compare()`, and `inspectProfile()` backward-compatible.
   - Added **Report format** selector (`Auto-detect`, `Go coverprofile`, `Python coverage.py JSON`) and **Python example** button.
   - Labels units explicitly, tracks excluded lines, displays branch-data notice, rejects mixed Go/Python reports, and preserves `ee4ab3e`'s stale-upload guard (`state.mode = "reading"` / `"read-error"`).
   - Strict CSP preserved (`default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'`).

4. **Real fixtures, workflow example & docs:**
   - Generated real `coverage.py 7.18.0` fixtures: `examples/python-base.json` (5/14, 35.71%) and `examples/python-head.json` (5/6, 83.33% — +47.619 pp with zero new lines executed because `app/db.py` disappeared).
   - Added `examples/python-pull-request.yml`: safe `pull_request` workflow (`contents: read`, `persist-credentials: false`, SHA-pinned `actions/checkout@v4.2.2` and `actions/setup-python@v5.4.0`, zero secrets or hosted coverage services). Placeholder `<COMMIT_SHA>` must be replaced with the reviewed commit/release SHA once merged.
   - Updated `README.md`, `CHANGELOG.md`, `pyproject.toml`, and `.github/workflows/tests.yml`.

5. **Tests:**
   - Added `test_python_coverage.py` (13 test methods covering real fixtures, live `coverage.py` generation for misleading deletion / real increase / excluded lines / branch notice / `__init__.py`, legacy meta, malformed/duplicate-key/overlap/mismatch JSON, mixed-metric rejection, separator normalization & collisions, `--exclude`, exact `Fraction` thresholds, directory compare + new-module threshold gate, XSS/CSP HTML, Action parity, and 1,000 randomized Python package accounting pairs).
   - Extended `tests/browser.py` (Python example, real JSON download parity, single-profile `N/A`, mixed-metric rejection, duplicate JSON key detection, branch notice, XSS HTML export, stale-upload guard, 100 Go + 100 Python randomized parity pairs, 360px mobile viewport).

## Changed Files

- `coverwhy.py`
- `summary.py`
- `action.yml`
- `docs/index.html`
- `examples/python-base.json` *(new)*
- `examples/python-head.json` *(new)*
- `examples/python-pull-request.yml` *(new)*
- `test_python_coverage.py` *(new)*
- `tests/browser.py`
- `.github/workflows/tests.yml`
- `README.md`
- `CHANGELOG.md`
- `pyproject.toml`
- `HANDOFF.md` *(new)*

## Known Limitations (v1)

- **Executable-line coverage only** for Python `coverage.py` JSON (branch coverage is detected and flagged with a notice, not scored or compared).
- **Single-format pair comparison** only (mixing Go statements and Python executable lines is intentionally rejected).
- **Directory comparison** is CLI-only (GitHub Action accepts individual report files, not directories).
- **No JS/Java/lcov/Cobertura formats** (intentionally out of scope for this task).
- **Style check note:** `ruff check --select=F,B,W` passes with zero issues; `E501` line-length hints exist in test/source files where long strings are kept readable.
- **No release tag bumped yet:** `pyproject.toml` and `coverwhy.py` remain at `0.3.0` on this feature branch until review/merge (e.g., `v0.4.0`).

## Verification Commands

- Bare stdlib: `python3 -m unittest -v` (37 passed, 1 skipped: `test_live_coverage_py_generation_end_to_end` when `coverage.py` is absent)
- With `coverage.py 7.18.0`: `/path/to/venv/bin/python -m unittest -v` (**38/38 passed, 0 skipped**)
- Python 3.9 AST check on `coverwhy.py` and `summary.py`
- `ruff check --select=F,B,W coverwhy.py summary.py test_python_coverage.py`
- `mypy coverwhy.py summary.py`
- `PYTHONPATH=. python3 tests/browser.py` (100 Go + 100 Python parity pairs, Chromium 360px)
- Hosted GitHub Actions `Test` workflow on branch `feat/python-coverage-json`

## What Remains (For Review / Next Release)

1. Review the PR against `review/coverage-correctness-20261223` (or rebase onto `main` after `review/coverage-correctness-20261223` merges).
2. Decide version bump (`v0.4.0`) and update `examples/python-pull-request.yml` `<COMMIT_SHA>` (and `README.md` install URL) once merged/tagged.
3. Optional follow-up: Python branch-coverage metric as an explicit separate mode (`--metric branches`) if real users request it.
