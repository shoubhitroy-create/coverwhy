# W28 Local CI Journey Guide

This walkthrough runs one cohesive, offline, single-use-output local CI journey
using W28's real existing modules without duplicating their logic or introducing
a second PR publisher. It never modifies the source checkout, never contacts a
network host, and refuses existing, non-empty, or symlinked output directories.

> **Platform verification status (honest scope)**
> - **Linux (Ubuntu, Python 3.12, Go 1.24, Git 2.56, coverage.py 7.17, pytest 9.2):** runtime-verified end to end across all 6 scenarios and unittest suite.
> - **macOS:** untested in this environment (`run_journey.sh` uses portable POSIX/Bash 3.2+ syntax and avoids GNU-only flags).
> - **Windows / PowerShell (`run_journey.ps1`):** **static-only on Linux** (`pwsh` is not installed here). Queued for Gemini Windows vetting before claiming Windows runtime verification.
> - **Hosted CI / Codecov Cloud:** not executed; all steps are strictly local and offline.

## Minimum Dependencies & Pinned Inputs

| Dependency | Pinned Minimum | Notes |
|---|---:|---|
| Python | 3.9+ | Orchestrator (`scripts/w28_local_ci_journey.py`) is stdlib-only |
| `coverage.py` | 6.0+ | Branch + line JSON export (`coverage json`) |
| `pytest` | 7.0+ | JUnit XML export (`--junitxml`) |
| Go | 1.20+ | Run with `GOPROXY=off GOSUMDB=off GOTOOLCHAIN=local` |
| Git | 2.25+ | Local commit inside the isolated temp workspace only |

### Unified venv vs isolated `pipx` tools

Recommended setup installs `coverage` and `pytest` in the same Python environment:

```sh
python3 -m pip install coverage pytest
```

If `coverage` and `pytest` were installed via separate `pipx` environments with
matching `major.minor` Python versions (as on this Linux devbox), the orchestrator
detects both shebang interpreters, verifies `coverage` can import `pytest` with
`pytest`'s `site-packages` on `PYTHONPATH`, and records
`"coverage_pytest_mode": "pipx_shared_site_packages"` explicitly in the receipt.
If neither mode works, pre-flight exits `2` with `missing_tool` and install guidance.

## Pinned Inputs

The journey pins its expected inventory in
[`examples/w28-local-ci-journey/expected_inventory.json`](../examples/w28-local-ci-journey/expected_inventory.json):

- `expected_jobs`: `["py-shard-a", "py-shard-b", "go-unit"]`
- `expected_junit_shards`: `["py-shard-a", "py-shard-b"]`
- `settings/python-coverage-settings.txt` and `settings/go-coverage-settings.txt`
  (caller-maintained measurement records hashed into the selected-job manifest)
- `path_fixes`: `[{"from": "example.org/w28journey/", "to": ""}]`
- Self-contained fixture under `examples/w28-local-ci-journey/fixture/`
  (copied into `<out-dir>/workspace`; source checkout is never mutated)

## How It Composes Real W28 Modules

| Step | Real W28 Module / Script Invoked | What It Proves |
|---|---|---|
| Pre-flight | `scripts/w28_local_ci_journey.py` | Minimum tool versions, checkout/workspace sanity, pinned inputs |
| Native run | `coverage`, `pytest`, `go test -coverprofile` | Complementary Python shards (`3/4` each -> `4/4` union, `2/2` branches) + Go statements (`2/3`), retained even on native failure |
| Manifest & review | `examples/selected-job-aggregate/capture.py`, `examples/selected-job-aggregate/review.py` | Explicit expected jobs + bytes + SHA-256; separate line vs statement units; `go` excluded from line-only subset; `go` branches `null` (not `0`) |
| Grouped JUnit | `coverwhy_test_analytics.py --same-scope --group-manifest ...` (`--json` and `--show-shards`) | Caller-declared shard states: `observed`, `missing`, `unavailable`, `duplicate` |
| Strict policy & handoff | `coverwhy_policy.py --config ... --json` | Per-language strict gates pass while mixed `total` / `component:mixed` baselines stay `null` (`inconclusive`). Emits redacted `coverwhy-local-ci-journey-v1` receipt |

### Important W28 Contract Details Discovered During Verification

1. **No parent traversal in grouped JUnit manifests:** `coverwhy_evidence_io.read_selected_bytes`
   rejects `..` path segments. The orchestrator therefore stages JUnit XML copies under
   `<out-dir>/reports/junit-runs/run_0{1,2}/` and writes forward-only relative paths
   inside `junit-group-manifest.json`.
2. **`--show-shards` requires grouped text mode:** `coverwhy_test_analytics.py` rejects
   combining `--show-shards` with `--json`. The orchestrator runs both commands
   separately and saves `test-analytics.json` and `test-analytics-shards.txt`.
3. **Never duplicate `coverwhy_doctor.py`:** For inspecting already-saved reports
   *without* running native tools, invoke `python3 -m coverwhy_doctor <dir>` directly
   (see [`docs/doctor.md`](doctor.md)).

## Setup & Execution Walkthrough

### POSIX (Linux / macOS)

From any directory (including a fresh temp directory outside the checkout):

```sh
OUT="$(mktemp -d)/journey-full-pass"
/path/to/coverwhy/examples/w28-local-ci-journey/run_journey.sh \
  --out-dir "$OUT" \
  --scenario full_pass
```

Inspect `$OUT/receipt.json` (schema `coverwhy-local-ci-journey-v1`),
`$OUT/reports/selected-jobs.json`, `$OUT/reports/selected-job-review.json`,
`$OUT/reports/test-analytics.json`, `$OUT/reports/test-analytics-shards.txt`,
`$OUT/reports/policy.json`, and `$OUT/reports/policy-mixed-baseline.json`.

### PowerShell (Windows — static-only on Linux, pending Gemini Windows vetting)

```powershell
$Out = Join-Path $env:TEMP "w28-journey-full-pass"
C:\path\to\coverwhy\examples\w28-local-ci-journey\run_journey.ps1 `
  -OutDir $Out `
  -Scenario full_pass
```

Ensure `Python`, `Go`, and `Git` are on `PATH` (or pass `-Python`, `-GoCmd`, `-GitCmd`).
Use a fresh `-OutDir` every run; existing or reparse-point directories are refused.

## Supported Scenarios & Actionable Diagnostics

| Scenario | Overall Exit | Diagnostic Code | Key Assertion |
|---|---:|---|---|
| `full_pass` | `0` | _(none)_ | All 3 jobs captured, 2×2 JUnit shards `observed`, strict policy `pass`, mixed baseline `total`/`component:mixed` = `null` (`inconclusive`) |
| `partial_group` | `1` | `partial_shard_group` | `capture.py` exits `2` (no partial aggregate), JUnit marks `run_02` `py-shard-b` as `missing`, policy exits `1` |
| `duplicate_shard` | `1` | `duplicate_shard` | JUnit marks `run_02` `py-shard-b` as `duplicate` of `run_01`, `run_02` state is `partial` |
| `native_failure` | `1` | `native_test_failure` | `pytest` exits `1`, artifacts still retained, coverage policy still exits `0`, **overall exit remains `1`** |
| `wrong_workspace` | `2` | `wrong_workspace` | Pre-flight stops before executing tests with actionable fixture/checkout guidance |
| `missing_tool` | `2` | `missing_tool` | Pre-flight stops before executing tests with install/override guidance |

The `unavailable` shard state from `coverwhy_test_analytics.py` (when a manifest lists a
shard whose XML file is missing on disk, unreadable, or malformed) is also exercised
directly in `test_w28_local_ci_journey.py`.

## Linking the Existing Local PR Review Contract (No Second Publisher)

This journey does **not** create a second PR comment/check publisher. For single-revision
local PR review (changed-line navigation + strict check plan + local Markdown), use
W28's existing contract:

- Reproducer example: [`examples/local-pr-review/README.md`](../examples/local-pr-review/README.md)
  (`python3 -B examples/local-pr-review/reproduce.py --output ./coverwhy-local-review-demo`)
- Input & coordinate contract: [`docs/pr-local-summary.md`](pr-local-summary.md)
  (`python3 -m coverwhy_pr_local_summary --base "$BASE" --head "$HEAD" --native-exit "$NATIVE_EXIT" --policy-exit "$POLICY_EXIT" --policy-report policy.json --policy-sha256 "$POLICY_PIN"`)
- Sharded workflow overview: [`docs/local-sharded-ci-journey.md`](local-sharded-ci-journey.md)
- Grouped JUnit preview: [`docs/local-test-analytics-preview.md`](local-test-analytics-preview.md)
- Policy & mixed-unit semantics: [`docs/coverage-policy.md`](coverage-policy.md)

The `coverwhy-local-ci-journey-v1` receipt redacts home paths, checkout roots,
workspace temp paths, and strips secret-like environment variables before running
subprocesses. It still records repository-relative paths and exact SHA-256 digests;
review receipts locally before sharing.
