# Historical local verification summary (`7ead8c4`)

This historical summary records local verification reported for the reconciled Wave 4 + platform candidate. It is pinned to that earlier revision and is not release verification for a later commit, package, or hosted deployment. The original private logs are not part of the public distribution.

- **Commit under test:** `7ead8c46f89a41f2d50c14dcb77f201dd99e38ca` (`7ead8c4`)
- **Declared package version (`pyproject.toml`):** `0.8.0` (reconciled candidate is unreleased; not published to PyPI, GitHub Marketplace, or external registries)
- **Execution environment:** Linux x86_64 VM (no external network requests made by browser suites; `reproduce_ci_matrix.py --json` reports `"network_used": false`)

---

## Toolchain Versions Reported

| Tool | Observed Version |
| --- | --- |
| Python | `Python 3.12.16` |
| Playwright (Python) | `1.65.2` |
| Chromium | `Google Chrome for Testing 159.0.8154.6` |
| `gcc` | `gcc (Ubuntu 13.3.0-6ubuntu2~24.04.1) 13.3.0` |
| `g++` | `g++ (Ubuntu 13.3.0-6ubuntu2~24.04.1) 13.3.0` |
| `go` | `go version go1.24.3 linux/amd64` |
| `coverage` | `Coverage.py, version 7.17.3 with C extension` |
| `pytest` | `pytest 9.2.0` |
| `git` | `git version 2.56.1` |
| `pwsh` (PowerShell) | **Not installed** |

---

## 1. Real Chromium Browser Suites (7 / 7 Passed)

All 7 suites ran against the reported local Chromium executable with `PYTHONPATH=.` and zero external network requests.

- `browser.py`, `browser_first_use.py`, `browser_file_evidence.py`, `browser_history.py`, `browser_tests_parity.py`, and `browser_tests_view.py` were invoked with a caller-selected local Chromium executable via `COVERWHY_CHROME`.
- `browser_product_workbench.py` was invoked with an explicit Chromium browser/executable selection.

| Suite | Exit | Elapsed (s) | Pass Summary / Counts | Historical receipt label |
| --- | ---: | ---: | --- | --- |
| `tests/browser.py` | `0` | `42.57` | Passed: 100 Go + 100 Python parity pairs, 360px mobile, single-profile N/A, mixed-metric rejection, duplicate-key detection, branch notice, XSS HTML export, stale-upload guard, presets, LCOV/Cobertura fixtures, diagnosis parity, 84 fuzzing cases, LCOV detection, 40 repeated saves, release labels, next steps, drag & drop, keyboard, no network | `browser_browser.log` |
| `tests/browser_first_use.py` | `0` | `3.70` | Passed: first-use, touch, keyboard, upload recovery, and LCOV path hints at 320px and 390px; no network | `browser_first_use.log` |
| `tests/browser_file_evidence.py` | `0` | `5.47` | Passed: all checks (synthetic fixtures only, local `.source-overlay` drilldown, Go/Cobertura count-only, zero external requests) | `browser_file_evidence.log` |
| `tests/browser_history.py` | `0` | `15.29` | Passed (7 `PASS` sections): real CLI percentage/count split & denominator warning, gaps/incomplete/unattested/unit/timestamp ambiguity, truncated timestamp boundary, positive/negative half-ties & signed direction at rounded zero, bounded chronological pagination & keyboard focus, malformed/incompatible/inconsistent/oversized imports & clear, desktop view with zero HTTP(S) requests and empty browser storage | `browser_history.log` |
| `tests/browser_product_workbench.py` | `0` | `3.05` | Passed: native Chromium file input/drop, preview/download, keyboard, mobile (390x844), no external requests | `browser_product_workbench.log` |
| `tests/browser_tests_parity.py` | `0` | `24.64` | Passed: page and CLI agree on `1185 diagnose`, `365 errors`, `533 compare`, `22 files`, `175 combine` | `browser_tests_parity.log` |
| `tests/browser_tests_view.py` | `0` | `38.54` | Passed: test-report views at 320px and 1100px (incl. two 60,000-failure stress renders: `8.3 s` / `9.8 s`, `595 elements`), no network | `browser_tests_view.log` |

**Totals:** `7` suites ran, `7` passed, `0` failed, `0` skipped, `133.26 s` cumulative wall time.

---

## 2. Native Producer & Offline Integration Controls

| Check | Command | Exit | Wall (s) | Unittest / Harness (s) | Pass | Fail | Skip | Historical receipt label |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| GNU gcov text + JSON v2 (raw & gzip) | `python3 -m unittest test_gcov_json_v2 test_gcov_text -v` | `0` | `9.91` | `9.366` | `19` | `0` | `2` | `native_gcov.log` |
| Go `GOCOVERDIR` native trial | `PATH="$TMPBIN:$PATH" python3 tests/go_integration_trial_native.py` *(see note)* | `0` | `1.88` | `1.396` | `7` | `0` | `0` | `native_go_trial.log` |
| Offline CI reproduction matrix | `python3 scripts/reproduce_ci_matrix.py --json` | `0` | `7.45` | `6.373` (`6372.84 ms`) | `10` | `0` | `0` | `reproduce_ci_matrix.json` |
| Non-GitHub CI provider templates (offline/local) | `python3 -m unittest test_integrations -v` | `0` | `20.50` | `20.030` | `15` | `0` | `1` | `integrations_local.log` |

> **Note on `go_integration_trial_native.py`:** `coverwhy` is not installed globally in this VM. The test ran with a temporary executable shim on `PATH` (deleted immediately on exit, zero global install) invoking the checked-out CoverWhy module via Python using the checkout on `PYTHONPATH`, paired with the system `go version go1.24.3 linux/amd64`.

### Exact Skips Recorded (No Silent Passes)

1. `native_gcov.log` — `test_native_gcc_branch_taken_summary_not_branches_executed`: skipped (`exact native summaries pinned to GNU GCC 14.2.0`; VM has GCC `13.3.0`).
2. `native_gcov.log` — `test_native_gxx_templates_not_physical_line_percentage`: skipped (`exact native summaries pinned to GNU GCC 14.2.0`; VM has GCC `13.3.0`).
3. `integrations_local.log` — `test_jenkins_powershell_runtime`: skipped (`pwsh not installed in sandbox; Jenkins PowerShell runtime untested`).

### `reproduce_ci_matrix.py --json` Source Breakdown (`"network_used": false`)

- **`source: "native"` (3 scenarios):**
  - `#01 go_native_compare_and_baseline` — `go version go1.24.3 linux/amd64` (`1748.02 ms`, `pass`)
  - `#02 python_native_cov_and_junit` — `Coverage.py, version 7.17.3 with C extension` + `pytest 9.2.0` (`1970.60 ms`, `pass`)
  - `#09 shallow_clone_detection` — `git version 2.56.1` (`109.13 ms`, `pass`)
- **`source: "fixture"` (7 scenarios):**
  - `#03 missing_shard_detection` (`345.27 ms`, `pass`)
  - `#04 native_failure_preserved_under_passing_coverage` (`388.02 ms`, `pass` — `coverwhy_ci.py` preserved non-zero exit `1` under passing coverage)
  - `#05 duplicate_and_identical_reports` (`841.15 ms`, `pass`)
  - `#06 wrong_source_sha_rejected` (`361.43 ms`, `pass`)
  - `#07 stale_baseline_rejected` (`319.45 ms`, `pass`)
  - `#08 zip_path_traversal_rejected` (`2.03 ms`, `pass`)
  - `#10 renamed_scope_and_summary_sanitization` (`278.70 ms`, `pass`)
- **`format_sources`:** `go=native`, `coverage-py=native`, `junit=native`, `lcov=fixture`, `cobertura=fixture`.

---

## 3. Offline / Local vs Hosted Provider Separation

| Surface | Status in This Receipt | Details |
| --- | --- | --- |
| Offline Chromium browser UIs (7 suites) | **Verified (local, no network)** | Playwright `1.65.2` + Chrome for Testing `159.0.8154.6`, synthetic fixtures & real CLI parity |
| Native Go `go test -coverprofile` & `GOCOVERDIR` | **Verified (local native)** | `go version go1.24.3 linux/amd64` (matrix #1 + 7/7 `go_integration_trial_native.py`) |
| Native Python `coverage.py` + `pytest --junitxml` | **Verified (local native)** | `Coverage.py 7.17.3` + `pytest 9.2.0` (matrix #2) |
| Native GNU `gcov` (Ubuntu GCC `13.3.0`) | **Verified (local native, 2 skips)** | 19/21 passed; 2 GCC `14.2.0`-pinned summary tests skipped |
| LCOV & Cobertura parsing in CI matrix | **Fixture only** | No native JS/JVM/.NET coverage runner invoked by `reproduce_ci_matrix.py` |
| `integrations/` (CircleCI, Buildkite, GitLab CI, Jenkins, Azure DevOps, Bitbucket) | **Offline/local only (15/16, 1 skip)** | Static & local bash/CLI contract tests only; Jenkins PowerShell skipped (`pwsh` absent). **Zero hosted provider runs executed.** |
| Hosted GitHub Actions (`examples/workflows/`, `action.yml`) | **Not run in this receipt** | Hosted runner execution not performed in this offline VM |
| Windows / macOS / PowerShell (`pwsh`) runtimes | **Not run in this receipt** | Linux x86_64 VM without `pwsh` |
| Package/registry/catalog publication | **Not performed** | `7ead8c4` is an unreleased candidate; `pyproject.toml` remains `0.8.0` |
