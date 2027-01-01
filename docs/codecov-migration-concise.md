# Codecov to CoverWhy: Concise Migration Guide

The five-step walkthrough and measured timings below are a historical record of side-by-side migration from Codecov to CoverWhy on candidate baseline `9d5c9333` (tree `2f9f8053`). All CoverWhy commands run offline with zero account, upload token, network access, or runtime Python dependencies.

> **Release boundary:** Published `v0.8.0` includes the core `coverwhy`, `coverwhy-tests`, `coverwhy-diff`, and `coverwhy-baseline` examples; this is not an exhaustive package inventory. `coverwhy-migrate`, `coverwhy-check`, `coverwhy-ci`, `coverwhy-history`, `coverwhy-gcov`, `coverwhy-tests --suite-hostname-is-project`, and `coverwhy-history compare` are unreleased candidate capabilities in `9d5c9333`. `coverwhy_job_cohort.py`, `coverwhy_run_window.py`, and `coverwhy_scope_evidence.py` are source-only previews (not packaged in `pyproject.toml`). See [`docs/codecov-migration.md`](codecov-migration.md) for the full translator specification and [`docs/coverage-policy.md`](coverage-policy.md) for policy schema rules.

## 1. Supported Config Mappings (`coverwhy-migrate`)

`coverwhy-migrate` (module `coverwhy_codecov_migrate.py`) performs a dry-run, offline translation of a strict YAML subset of `codecov.yml` (or equivalent JSON) into a suggested `coverwhy.json` (schema version `1`). It never writes unless `--write FILE` is passed and never overwrites an existing file.

| `codecov.yml` setting | CoverWhy mapping (`coverwhy.json`) | Notes / exit behavior |
| --- | --- | --- |
| `coverage.status.project.<name>.target: <N>%` | `min: "<N>"` (total, flag, or component scope) | Exact rational comparison (`Fraction`). `threshold` below a fixed `target` is omitted as stricter (`approximate`, exit `1`). |
| `coverage.status.project.<name>.target: auto` with `removed_code_behavior: off \| false \| removals_only \| fully_covered_patch` | `max_drop_pp: "<threshold or 0>"` | Compared against `--baseline SNAPSHOT`. `removals_only` / `fully_covered_patch` are stricter (`approximate`, exit `1`). |
| `coverage.status.patch.<name>.target: <N>%` | `patch.min: "<N>"` | Fixed numeric target only; patch `target: auto` is refused. |
| `flags.<name>` and `flag_management.*` | `flags.<name>` (`format`, `reports`, optional `expected_reports`) | Requires `--flag-report NAME=FORMAT:PATH` per flag; globs require `--expected-reports NAME=COUNT`. Duplicate literal report paths exit `2`. |
| `component_management.individual_components.*` | `components.<component_id>.paths` + statuses | Requires valid `component_id` and explicit `paths`; `flag_regexes` refused. |
| `ignore` | `ignore` | Supported glob list only; unsupported patterns block numeric gate emission. |
| `fixes` | `path_fixes: [{"from": ..., "to": ...}]` | Quoted literal `'dir/::other/'` or `'dir/::'` prefixes only; overlapping prefixes, regexes, and `::add/` refused. |
| `parsers.lcov.partials_as_hits: true` / `parsers.cobertura.partials_as_hits: true` | Unlocks line-gate translation | Or pass `--assert-no-partials` when you attest reports contain no branch data. |
| `coverage.precision` / `coverage.round: down` | `note` diagnostic only | CoverWhy compares exact integer counts and displays two decimals; never rounds up. |
| `informational: true` / status `off` (`false`) | No gate emitted (`note`) | Documented explicitly so reviewers see disabled checks. |

Exit codes for `coverwhy-migrate`:

- `0`: fully translated (only `note` diagnostics; `coverwhy.json` is safe to review).
- `1`: `unsupported` or `approximate` (stricter) items, or nothing runnable (`config: null` if any required flag report is missing or blocking statuses exist with none translatable).
- `2`: unusable input YAML/JSON, duplicate literal `--flag-report` path, invalid CLI arguments, or `--write` destination already exists.

## 2. Unsupported Semantics (Run Side-by-Side or Keep Native CI)

Do not assume a translated config reproduces these Codecov behaviors:

- **`carryforward: true`**: Marked `approximate` (stricter). CoverWhy never substitutes an older commit's coverage to pass a current gate. Use `coverwhy-history flag-evidence --reference-max-age-seconds N` to view an intentionally omitted flag's prior run strictly as `historical_reference_only`.
- **Default `target: auto` rules**: `coverage.status.project` with default `removed_code_behavior: adjust_base` and `coverage.status.patch` with default `target: auto` are refused. Set `removed_code_behavior: off` or a numeric patch target explicitly.
- **Implied `default` status**: If `coverage.status.project` or `patch` omits `default`, CoverWhy treats Codecov's implied `default` as unsupported unless you write `default: off` or declare it explicitly.
- **Go numeric gates**: `coverwhy-migrate` never emits numeric gates for Go because CoverWhy scores Go statements rather than Codecov's lines-with-partials metric.
- **Hosted SaaS & notifications**: `comment`, `slack_app`, `github_checks`, `coverage.notify`, `codecov.notify`, hosted PR comments, org-wide dashboards, RBAC/team policies, and dynamic JavaScript web UI features are not supported. `codecov.token` is never copied (rotate it if the YAML was shared).
- **Filter & lifecycle keys**: `coverage.status.changes`, `coverage.range`, `branches`, `only_pulls`, `if_ci_failed`, `base`, `name_prefix`, `flag_regexes`, subset-of-flags statuses, `flags` combined with `paths`, `joined: false`, `codecov.max_report_age`, `codecov.require_ci_to_pass`, `codecov.disable_default_path_fixes`, `codecov.strict_yaml_branch`, and `parsers.gcov` / `parsers.javascript` are not translated.
- **Native failure precedence**: `coverwhy-check` does not inspect test runner exit codes. Keep native CI test jobs authoritative so a coverage check never masks a failed, skipped, or canceled test suite.

## 3. Timed 5-Minute First-Usable-Result Walkthrough

Run this end-to-end walkthrough from an empty scratch directory on a local project checkout. Set `COVERWHY_ROOT` to your trusted `9d5c9333` checkout directory (never modify your existing `codecov.yml` or CI config).

> **Measured timing provenance:** Verified sequentially by `test_bulk_migration_walkthrough.py` on Ubuntu 24.04 (`Linux 6.18.65`, 4 CPU cores, offline, synthetic 4-line LCOV / 2-test JUnit fixtures — CLI execution only, excluding human reading or native test suite runtime): **2.65 s total on Python 3.12.16** (step-1 `0.16 s`, step-2 `0.16 s`, step-3 `0.19 s`, step-4 `0.15 s`, step-5 `1.99 s`) and **2.23 s total on Python 3.10.22** (step-1 `0.25 s`, step-2 `0.18 s`, step-3 `0.28 s`, step-4 `0.12 s`, step-5 `1.40 s`). See `test_bulk_migration_walkthrough.py` for the automated runner that extracts and executes every fenced block below verbatim.

Prerequisites assumed in the scratch working directory:
- `codecov.yml` (minimal project threshold with `parsers.lcov.partials_as_hits: true`, `project.default.target: 70%`, `patch.default: off`)
- `base.info` and `head.info` (comparable LCOV reports for `app.js`)
- `base-junit.xml` and `head-junit.xml` (comparable JUnit XML reports)

### Step 1 — Dry-run translate `codecov.yml` and save `coverwhy.json` (expected exit `0`)

<!-- walkthrough:step-1 -->
```sh
python3 "$COVERWHY_ROOT/coverwhy_codecov_migrate.py" codecov.yml \
  --flag-report unit=lcov:head.info \
  --write coverwhy.json \
  --json > migrate.json
```

Expected: exits `0`, writes `coverwhy.json` with `schema_version: 1` and `flags.unit`, and records `"exit_code": 0` in `migrate.json`.

### Step 2 — Compare two LCOV reports with explanation (expected exit `0`)

<!-- walkthrough:step-2 -->
```sh
python3 "$COVERWHY_ROOT/coverwhy.py" base.info head.info --explain --json > compare.json
```

Expected: exits `0`, emits structured coverage delta JSON showing exact before/after covered and total counts (including any denominator shift) with `coverwhy.py`'s `9d5c9333` integer-ratio `_diff_entries` fast path.

### Step 3 — Evaluate `coverwhy.json` and save a baseline snapshot (expected exit `0`)

<!-- walkthrough:step-3 -->
```sh
python3 "$COVERWHY_ROOT/coverwhy_policy.py" \
  --config coverwhy.json \
  --root . \
  --save-snapshot baseline.snap.json \
  --commit 1111111111111111111111111111111111111111 \
  --json > policy.json
```

Expected: exits `0`, writes `baseline.snap.json`, and prints gate pass/fail/inconclusive outcomes in `policy.json`. Use `--baseline baseline.snap.json` on subsequent commits.

### Step 4 — Compare two JUnit reports for test regressions (expected exit `0`)

<!-- walkthrough:step-4 -->
```sh
python3 "$COVERWHY_ROOT/testhealth.py" base-junit.xml head-junit.xml --comparable --json > tests.json
```

Expected: exits `0` when no regression gate fails (add `--fail-on-regression` to exit `1` on regressions). For Playwright multi-project JUnit XML where project labels live in flat `<testsuite hostname="...">`, add `--suite-hostname-is-project` (see [`docs/test-health-playwright-projects.md`](test-health-playwright-projects.md)).

### Step 5 — Record runs in local SQLite history and run endpoint `compare` (expected exit `0`)

<!-- walkthrough:step-5 -->
```sh
python3 "$COVERWHY_ROOT/coverwhy_history.py" init --db history.sqlite
python3 "$COVERWHY_ROOT/coverwhy_history.py" record --db history.sqlite \
  --project demo --branch main --scope unit-linux --run-id run-1 \
  --commit 1111111111111111111111111111111111111111 \
  --observed-at 2026-01-01T00:00:00Z --ci-state passed --complete --reference \
  --coverage base.info --tests base-junit.xml > rec1.json
python3 "$COVERWHY_ROOT/coverwhy_history.py" record --db history.sqlite \
  --project demo --branch main --scope unit-linux --run-id run-2 \
  --commit 2222222222222222222222222222222222222222 \
  --observed-at 2026-01-02T00:00:00Z --ci-state passed --complete \
  --coverage head.info --tests head-junit.xml > rec2.json
python3 "$COVERWHY_ROOT/coverwhy_history.py" trend --db history.sqlite \
  --project demo --branch main --scope unit-linux > trend.json
python3 "$COVERWHY_ROOT/coverwhy_history.py" compare --db history.sqlite \
  --project demo --branch main --scope unit-linux \
  --base-run-id run-1 --head-run-id run-2 > endpoint-compare.json
```

Expected: all five commands exit `0`. `endpoint-compare.json` uses schema `coverwhy-history-endpoint-comparison-v1`.

> **Important caller check (`9d5c9333`):** `coverwhy-history compare` exits **`0`** even when `"status"` is `"missing_endpoint"`, `"ambiguous_time"`, or `"reverse_time_order"`. Automation must inspect `result["status"]` and `result["deltas"]` rather than relying on exit code alone.

## 4. Rollback Procedure (Zero Impact on Codecov or Native CI)

Because CoverWhy runs strictly offline as an additive step and never modifies `codecov.yml`, source files, or native test runners, rolling back leaves Codecov and CI intact:

1. **Remove the CoverWhy CI step/job** from your CI workflow file (keep native test, coverage generation, and Codecov upload steps untouched).
2. **Delete CoverWhy-only artifacts** if no longer wanted:
   ```sh
   rm -f coverwhy.json baseline.snap.json history.sqlite history.sqlite-journal .coverwhy-history.lock
   ```
   Do **not** delete your native coverage reports, JUnit XML, `codecov.yml`, or `CODECOV_TOKEN` secret.
3. **Uninstall optional local tooling** (if installed into a dedicated venv):
   ```sh
   pip uninstall -y coverwhy
   # or remove the dedicated venv directory (e.g., rm -rf .venv-coverwhy)
   ```
4. **Confirm existing configs are byte-identical** against your previous commit (`git diff -- codecov.yml .github/workflows/` or your CI provider's pipeline file — should show zero changes to Codecov or native test steps).

## 5. Historical `9d5c9333` Capability Notes

- `coverwhy.py`: `_diff_entries` computes integer ratios once and sorts only changed rows (deterministic tie-break by key name); CLI and JSON schema unchanged.
- `coverwhy_history.py`: adds `compare` subcommand (`coverwhy-history-endpoint-comparison-v1`). Supported formats remain `go`, `coverage-py`, `lcov`, `cobertura`. See [`docs/local-history.md`](local-history.md).
- `testhealth.py`: adds `--suite-hostname-is-project` for strict two-file comparison only.
- Source-only previews (not in `pyproject.toml`): `coverwhy_job_cohort.py` (Python API only), `coverwhy_run_window.py`, and `coverwhy_scope_evidence.py`. All three are advisory/observation-only and never act as CI merge gates.


## 6. Later private candidate update (pinned `bfbd9bc`)

The historical commands and timing receipts above remain pinned to
`9d5c9333`; they are not measured on this later candidate. At exact
`bfbd9bc473c2e19dbb4245abb25a07938da0cb69`, the reviewed package has **21
console launchers, 130 Python modules and 580 manifest files**. The nine
additional launchers cover portfolio coverage/trend, tests/timing, combined
review/preparation, JaCoCo group aliases and local PR preview/summary. All
remain unreleased candidate capabilities, not additions to published
`v0.8.0`.

- Native history now accepts explicit `gcov-json` (v2 reported physical
  source lines), separately from LCOV, Cobertura, coverage.py and Go.
  History endpoint status and individual delta availability still require
  inspection; a successful query does not establish a passing gate.
- `coverwhy-gcov --format json-v1` is now an explicit **advisory** older
  GCC export reader for reported line instances and taken arc counts.
  It does not establish branch/function identities or provide strict
  gate evidence. Strict GCOV policy/history remains the separate v2 dialect.
- Project-scoped portfolio windows can explicitly opt into Playwright
  suite-hostname-as-project labels; these are caller assertions, not verified
  machine identities or cross-project equivalence.
- The underlying job-cohort, run-window and scope-evidence previews remain
  source-only. No live CI provider or hosted Codecov testing was performed for
  this historical walkthrough or inferred from the later package metadata.

Use the current matching checkout and its reviewed package manifest for
deployment planning; the historic timings should not be described as current
benchmarks.
