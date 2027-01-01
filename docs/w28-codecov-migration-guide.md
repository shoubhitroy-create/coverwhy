# W28 Codecov Migration Parity Guide

Offline review guide accompanying [`scripts/w28_codecov_migration_report.py`](../scripts/w28_codecov_migration_report.py),
which wraps W28's real [`coverwhy_codecov_migrate.py`](../coverwhy_codecov_migrate.py) without duplicating its YAML parser or translation math.

- **Exact W28 base commit:** `fb2c6e3788c119117f8b5e444c951c9f649eb993`
- **Exact W28 tree:** `9a77c0a196d1d009ab3b551687aea9950de73572`
- **Policy / snapshot schema:** `coverwhy.json` schema `v1`, snapshot schema `v2`
- **Report schema:** `coverwhy-codecov-migration-report-v1`
- **Scope:** Local-only, offline, stdlib-only, dry-run by default. No hosted API writes, no PR comments, no account or token required. **Not** a claim of Codecov SaaS parity or release readiness.

> Related W28 docs: [`docs/codecov-migration.md`](codecov-migration.md), [`docs/coverage-policy.md`](coverage-policy.md), [`docs/migration-from-codecov.md`](migration-from-codecov.md), [`docs/pr-local-summary.md`](pr-local-summary.md), [`examples/local-pr-review/README.md`](../examples/local-pr-review/README.md).

---

## Quick Start (Dry-Run First)

```bash
python3 scripts/w28_codecov_migration_report.py \
  tests/fixtures/w28-migration/codecov-enterprise.yml \
  --flag-report backend=lcov:backend.info \
  --flag-report integration=lcov:int-*.info \
  --expected-reports integration=2
```

- **Dry-run by default:** prints bounded, escaped Markdown to stdout and writes zero files.
- **Machine-readable output:** add `--json` for deterministic `coverwhy-codecov-migration-report-v1` JSON (`sort_keys=True`, `ensure_ascii=True`, `allow_nan=False`).
- **Opt-in review bundle:** add `--out-dir NEW_DIR` to write `migration-report.json`, `migration-report.md`, `before-codecov.redacted.json`, `suggested-coverwhy.json` (or `no-suggested-config.txt` when nothing runnable is emitted), and `sha256sums.txt`. Existing paths and symlinks are strictly refused (`O_CREAT | O_EXCL | O_NOFOLLOW`). Input files are verified unmutated by SHA-256.

| Exit | Meaning |
|---:|---|
| `0` | Underlying `coverwhy_codecov_migrate` exited `0` (only `note` diagnostics). |
| `1` | Underlying `coverwhy_codecov_migrate` exited `1` (`unsupported` / `approximate` findings, or nothing runnable). |
| `2` | Unusable input, symlink/collision refusal, invalid CLI flags, or fatal error. |

---

## Official Codecov Docs Reference Matrix (All 10 Contract URLs)

Status labels follow `00-SHARED-ENGINEERING-CONTRACT.md`:
`existing verified`, `new actual local verification`, `simulated only`, `real hosted unverified`, `unsupported`, or `blocked`.

| Topic | Official Codecov Documentation | Actual W28 CoverWhy Behavior | Parity Status | Disposition |
|---|---|---|---|---|
| **Quick start** | https://docs.codecov.com/docs/quick-start | Offline CLI (`coverwhy-check`, `coverwhy-migrate`) plus `scripts/w28_codecov_migration_report.py` wrapper; zero account or token. | `new actual local verification` | `translated_stricter` |
| **Commit status** | https://docs.codecov.com/docs/commit-status | Numeric `project.min` / `patch.min` and `project.max_drop_pp` (when `removed_code_behavior` is `off`, `removals_only`, or `fully_covered_patch`). Drops `threshold` slack on fixed targets (stricter). Refuses `target: auto` with default `adjust_base`, patch `target: auto`, `coverage.status.changes`, `branches`, `only_pulls`, `base`, and `if_ci_failed`. | `existing verified` | `manual_review_semantic_diff` |
| **Pull request comments** | https://docs.codecov.com/docs/pull-request-comments | No hosted PR comment bot (`comment`, `slack_app`, `github_checks`, `coverage.notify` refused). Local-only Markdown lives in [`coverwhy_pr_local_summary.py`](../coverwhy_pr_local_summary.py) and [`examples/local-pr-review/`](../examples/local-pr-review/README.md). | `unsupported` | `unsupported_hosted_only` |
| **Merging reports** | https://docs.codecov.com/docs/merging-reports | Single-step batch validation using explicit `expected_reports` (replaces hosted `after_n_builds` fan-in). Rejects duplicate physical report paths across shards/flags. Never sums Go statement counts with line-based counts. | `existing verified` | `manual_review_semantic_diff` |
| **Flags** | https://docs.codecov.com/docs/flags | Per-flag `format`, `reports`, `expected_reports`, and gates in `coverwhy.json`. Refuses non-trivial flag `paths`, `joined: false`, subset flag combinations, and conflicting legacy `flags` vs modern `flag_management` settings. | `existing verified` | `manual_review_semantic_diff` |
| **Components** | https://docs.codecov.com/docs/components | Path-based `components` with optional exact `flags` restriction in `coverwhy_policy.py`. Refuses `flag_regexes` and components without `paths`. | `existing verified` | `translated_stricter` |
| **Carryforward flags** | https://docs.codecov.com/docs/carryforward-flags | `carryforward: true` retains prior baseline evidence **as `STALE` / `historical_reference_only` only**. Carried data **never** satisfies a project or patch gate, and produces an incomplete snapshot ineligible as a baseline. | `existing verified` | `manual_review_semantic_diff` |
| **Test analytics** | https://docs.codecov.com/docs/test-analytics | No hosted cross-branch flaky-test rate service. Local offline JUnit XML triage is available via `coverwhy-tests` (`coverwhy_triage.py` / `coverwhy_test_analytics.py`). | `unsupported` | `unsupported_hosted_only` |
| **Organization analytics** | https://docs.codecov.com/docs/organization-analytics | No hosted org-wide dashboard or SaaS metrics backend. | `unsupported` | `unsupported_hosted_only` |
| **Supported report formats** | https://docs.codecov.com/docs/supported-report-formats | `coverwhy_policy.FORMATS`: `go`, `coverage-py`, `lcov`, `cobertura`, `jacoco`, `gcov-json`, `jacoco-grouped`. Line gates require explicit partial-line alignment (`partials_as_hits: true` or `--assert-no-partials`); Go numeric gates are never auto-emitted from Codecov line targets. | `existing verified` | `manual_review_semantic_diff` |

---

## Disposition Vocabulary

Every finding produced by `scripts/w28_codecov_migration_report.py` is classified into exactly one of five dispositions across 12 categories (`flags`, `components`, `project_status`, `patch_status`, `ignore`, `fixes`, `carryforward`, `after_n_builds`, `comment`, `codecov`, `test_analytics`, `org_analytics`):

| Disposition | Meaning |
|---|---|
| `translated_exact` | Direct equal rule in `coverwhy.json` (or exact `note` diagnostic from `coverwhy_codecov_migrate`). |
| `translated_stricter` | CoverWhy enforces a stricter rule than Codecov (e.g., drops `threshold` slack below a fixed target, never passes missing reports, never rounds up). |
| `manual_review_semantic_diff` | Behavior differs materially (e.g., **`carryforward`**, `after_n_builds`, `target: auto` + `adjust_base`, `coverage.status.changes`, `disable_default_path_fixes`, `flag_regexes`, partial-line accounting, Go statements vs lines). Human review required before enabling blocking CI gates. |
| `unsupported_hosted_only` | Hosted/SaaS-only capability with no offline CoverWhy equivalent (`comment`, `slack_app`, `github_checks`, `coverage.notify`, `coverage.range`, `test_analytics`, `org_analytics`, `codecov.max_report_age`, `codecov.strict_yaml_branch`). |
| `rejected_unsafe` | Unsafe or secret value never copied (`codecov.token` — redacted as `[REDACTED]` and flagged for rotation — or unsafe/traversal patterns). |

---

## Carryforward Semantic Difference (Critical Trap)

Do **not** treat `carryforward: true` in `coverwhy.json` as equivalent to Codecov carryforward:

| Dimension | Codecov `carryforward: true` | CoverWhy W28 `carryforward: true` |
|---|---|---|
| Missing flag on current commit | Reuses prior commit coverage from the hosted backend | Marks flag **`STALE`** under `historical_reference_only` |
| Gate satisfaction | Carried coverage can allow statuses to pass | **Never** contributes to current project or patch scores or passes a gate |
| Snapshot completeness | Continues carrying forward across decoupled runs | Resulting run/snapshot is **`complete: false`** and **refused** as a future complete baseline |
| Limit semantics | Hosted history / path-filtered workflow retention | `max_carried_runs` (default `5`) bounds recorded carry steps only — not elapsed wall-clock time or authenticated CI runs |
| Recommended action | Optional for decoupled CI | Re-run every gated flag on gated commits, or explicitly expect `inconclusive` when skipped |

This difference is directly exercised by `test_control_carryforward_semantic_trap_stale_not_fresh_green` in [`test_w28_codecov_migration_report.py`](../test_w28_codecov_migration_report.py).

---

## Mixed-Unit Baseline `null` Semantics (Go + Line Formats)

In W28 [`coverwhy_policy.py`](../coverwhy_policy.py) (line 1535):

```python
baseline=_percent(old_covered, old_total) if old_unit is not None else None
```

Go profiles report **statements**; `coverage-py`, `lcov`, `cobertura`, `jacoco`, `jacoco-grouped`, and `gcov-json` report **lines**. CoverWhy **never** adds statements and lines together. When a total or component combines Go with a line format:

- `unit` is `None` (`null` in JSON),
- `percent` is `None` (`null` in JSON),
- `max_drop_pp` receives `baseline: null` and evaluates as `inconclusive`.

Configure thresholds on **compatible per-flag or per-component scopes** instead. Verified natively by `test_control_mixed_go_python_baseline_null_and_never_summed`.

---

## PR & Output Workflow Mapping (Local-Only Contract)

CoverWhy does not invent a hosted PR publisher. Every Codecov PR/CI output maps to an existing local W28 contract:

| Codecov Output Feature | Existing W28 Local Target | Contract Doc | Key Invariant |
|---|---|---|---|
| `commit_status` | [`coverwhy_policy.py`](../coverwhy_policy.py) (`coverwhy-check`) | [`docs/coverage-policy.md`](coverage-policy.md) | Offline exact-count policy JSON with pinned baseline snapshots (`--baseline`, `--expect-baseline-commit`, `--expect-baseline-sha256`). |
| `pull_request_comments` | [`coverwhy_pr_local_summary.py`](../coverwhy_pr_local_summary.py) & [`examples/local-pr-review/`](../examples/local-pr-review/README.md) | [`docs/pr-local-summary.md`](pr-local-summary.md) | Local Markdown joining strict policy exit, native test exit, optional pinned coverage/JUnit comparisons, and opt-in `--patch-git-root` line navigation. Never posts to a forge or executes report text. |
| `after_n_builds` / shard fan-in | [`coverwhy_ci.py`](../coverwhy_ci.py) (`coverwhy-ci-report-v1`) + `expected_reports` | [`docs/migration-from-codecov.md`](migration-from-codecov.md) | Missing expected shards fail closed (`missing_artifact` / `inconclusive`); passing coverage **never** masks a failing native test exit code. |
| `github_checks` / `slack_app` / `notify` | None (local artifacts only) | [`examples/local-pr-review/README.md`](../examples/local-pr-review/README.md) | Zero external notifications, annotations, or SaaS calls. |

---

## Human Review Checklist Before Adopting a Suggested `coverwhy.json`

- [ ] **Complete report inventory:** Every report previously uploaded to Codecov is passed via `--flag-report NAME=FORMAT:PATH` (omitting an upload silently narrows scope).
- [ ] **Explicit shard counts:** Every glob pattern has an accurate `--expected-reports NAME=COUNT` (replaces Codecov `after_n_builds`).
- [ ] **Partial-line check:** Only use `--assert-no-partials` after independently verifying reports contain no branch data (`coverwhy_codecov_migrate` does not verify that assertion).
- [ ] **Carryforward expectation:** Teams agree that absent `carryforward: true` flags are `STALE` / `inconclusive`, never fresh green.
- [ ] **Mixed-language separation:** Go statement gates and Python/LCOV/Cobertura/JaCoCo/gcov line gates live on compatible flags/components (mixed total baseline remains `null`).
- [ ] **Refused gates reviewed:** Explicitly inspect every omitted `target: auto` (`adjust_base`), patch `target: auto`, `coverage.status.changes`, `flag_regexes`, or subset-flag rule.
- [ ] **Ignore and path fixes checked:** Confirm literal `ignore` globs and `path_fixes` map paths cleanly relative to `source_root` (no hidden built-in Codecov regexes).
- [ ] **Secret rotation:** If `codecov.token` was present in `codecov.yml` and shared/committed, rotate it — CoverWhy needs zero upload tokens.
- [ ] **Native test failure preserved:** CI passes `--native-exit` to `coverwhy_pr_local_summary.py` (or `--native-exit-code` to `coverwhy_ci.py`) so failing tests never show green.
- [ ] **Baseline pinning:** Capture baseline snapshots with `--advisory --save-snapshot`, confirm `"complete": true`, and pass `--expect-baseline-commit` and `--expect-baseline-sha256` on PR checks.

---

## Known Limits & Unverified Items

- Real hosted Codecov SaaS execution was **not** performed; all Codecov semantics come from official documentation cited above and W28's `docs/codecov-migration.md`.
- SHA-256 digests in `--out-dir/sha256sums.txt` and `input.sha256` verify exact local file bytes only; they do **not** prove authenticity, freshness, or complete test execution.
- Only the strict YAML subset accepted by `coverwhy_codecov_migrate.load_source()` (or JSON) is supported.
