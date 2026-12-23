# CoverWhy v0.4.0 — Draft Release Notes (Hold for Review)

**Status:** Draft prepared on `feat/python-coverage-json` — **not merged or published yet**.

## Highlights

CoverWhy now explains **both Go coverprofiles and Python `coverage.py` JSON reports** with zero runtime dependencies, zero external services, and strict metric-unit honesty.

### Python `coverage.py` JSON Support (Executable Lines)
- Added `--format {auto,go,coverage-py}` across CLI, shared library (`Profile`, `parse_go`, `parse_coverage_py_json`, `read_profile`), GitHub Action (`format` input), and offline browser UI.
- Labels units explicitly (**Go `statements`** vs **Python `executable lines`**) and rejects mixed Go/Python comparisons (exit `2`).
- Tracks **`excluded_lines`** (`# pragma: no cover`) per file and package — including diffs where only excluded counts shifted.
- Detects `meta.branch_coverage: true` and warns that v1 measures executable-line coverage only (never conflates combined line+branch `percent_covered`).
- Strict RFC 8259 JSON validation: rejects empty/invalid JSON, `NaN`/`Infinity` constants, duplicate object keys (Python & JS), unsupported `meta.format` versions (supports 2, 3, and legacy 5.x/6.x), duplicate/overlapping line lists, and `summary`/`totals` mismatches.
- Preserves **100% Go JSON backward compatibility** with `v0.3.0`.

### Better Explanations & Interactive Demo
- Added factual accounting verdict line (`explain_delta`) in CLI text, static HTML exports, GitHub Action `$GITHUB_STEP_SUMMARY`, and browser UI (e.g., *"No new executable lines covered (5 -> 5); total measured executable lines dropped by 8 (14 -> 6)."* vs *"Real coverage gain: ..."*).
- Format-aware scope hints (Go: build tags/package filters; Python: `--source`/`--omit`/exclusions).
- Actionable hints when XML (Cobertura) or LCOV files are accidentally passed.
- Interactive 5-scenario demo in `docs/index.html`: Go deleted file vs Go real test, Python deleted file (`coverage.py 7.18.0`), Python `# pragma: no cover`, and Python real test.
- Directory comparisons now display `head_only_totals` for newly added modules/reports in CLI text and HTML exports.

### Correctness Fixes Included (from `review/coverage-correctness-20261223`, `ee4ab3e`)
- Single-profile reports retain zero-statement / empty files (e.g. `__init__.py`) as `N/A` instead of crashing or showing `NaN`.
- Browser UI clears stale reports while reading or after an error.
- Multi-module workflow example discovers baseline and candidate modules independently (including repos without a root `go.mod`).
- Directory `--min-coverage` checks newly added candidate modules and fails cleanly when no applicable profiles exist.

### Adoption & Docs
- **5-minute GitHub Action Quickstart:** `docs/quickstart.md` (Go & Python, SHA-pinned, `contents: read`, fork-PR safe).
- **Offline Local Integration Guide:** `docs/integration-guide.md` (worktrees, `relative_files = true`, troubleshooting).
- **Real `coverage.py 7.18.0` fixtures & workflow:** `examples/python-base.json`, `examples/python-head.json`, `examples/python-pull-request.yml`.

## Known Limitations
- Python support measures **executable-line coverage only** in v1 (branch coverage is flagged, not scored).
- Directory comparison is CLI-only (GitHub Action accepts individual report files).
- No JavaScript/Java/XML/LCOV formats yet.

## Post-Merge Steps (After Approval)
1. Merge `review/coverage-correctness-20261223` and `feat/python-coverage-json` into `main`.
2. Replace `<V0_4_0_COMMIT_SHA>` / `<COMMIT_SHA>` placeholders in `docs/quickstart.md`, `examples/python-pull-request.yml`, and `README.md` with the final `main` commit SHA (or tag `@v0.4.0`).
3. Tag & publish `v0.4.0` on GitHub.
