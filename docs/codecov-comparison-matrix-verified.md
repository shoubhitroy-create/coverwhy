# Codecov vs. CoverWhy Comparison Matrix (Verified on `9d5c9333`)

This historical matrix evaluates CoverWhy at exact candidate commit `9d5c9333` (tree `2f9f8053`) against documented Codecov capabilities across all eight requested dimensions. It separates **locally verified** behavior from **hosted/unverified** behavior and makes **zero claims based on test counts**.

## Classification Legend

Every CoverWhy cell uses strictly one of four status labels:

- **`verified`**: Exercised directly in local offline tests or live CLI runs on `9d5c9333` (or referenced fixtures) without credentials or hosted CI execution.
- **`implemented`**: Present in packaged code/modules on `9d5c9333`, but not live-verified on the target hosted service or external platform.
- **`preview`**: Source-only or experimental capability (not in `pyproject.toml` console scripts or `tests/platform_package_manifest.json`, or explicitly labeled experimental/advisory-only).
- **`not supported`**: Absent by design or not implemented in CoverWhy on `9d5c9333`.

The rows and verification labels are frozen at that historical commit, not a current feature inventory or latest test receipt. See the separate later candidate update below.

All Codecov descriptions are **documentation-only** references from official `docs.codecov.com` pages unless explicitly noted; no live Codecov SaaS account or upload benchmark was run in this environment.

---

## 1. Aggregation

| Capability | Codecov (documentation-only) | CoverWhy (`9d5c9333`) | CoverWhy status | Evidence / boundary |
| --- | --- | --- | --- | --- |
| Multi-report merging within one format | Hosted server merges uploads per commit across CI jobs ([Flags](https://docs.codecov.com/docs/flags), [codecov.yml Reference](https://docs.codecov.com/docs/codecovyml-reference)). | Offline single-format shard aggregation via `coverwhy-merge-lines` (`coverwhy_multi_report.py`), `coverwhy-check` (`coverwhy_policy.py`), and `coverwhy-ci` (`coverwhy_ci.py`). | `verified` | Rejects duplicate literal/physical report reuse; checks `expected_reports` count. |
| Cross-format / mixed-unit isolation | Normalizes uploaded formats into Codecov's unified line/partial model ([codecov.yml Reference](https://docs.codecov.com/docs/codecovyml-reference)). | Strictly isolates incompatible units (e.g., Go statements vs. Python/LCOV lines). `coverwhy_policy_metrics.count` refuses blending nonzero evidence from different known format families (`jacoco` and `jacoco-grouped` share one family). | `verified` | Never sums incompatible denominators; Go remains statement-count only. |
| Cohort / equal-population comparison | Handled internally by Codecov SaaS base/head matching ([Status Checks](https://docs.codecov.com/docs/commit-status)). | `coverwhy_job_cohort.py` (`coverwhy-job-cohort-preview-v1`) checks equal `expected_jobs`, repeated report bytes, format/config/scope/population drift. | `preview` | Source-only Python API (no CLI, not in `pyproject.toml`); advisory only, never a gate. |
| Asynchronous fan-in (`after_n_builds`) | `codecov.notify.after_n_builds` waits for `N` uploads across separate jobs ([PR Comments](https://docs.codecov.com/docs/pull-request-comments), [codecov.yml Reference](https://docs.codecov.com/docs/codecovyml-reference)). | Batch single-step evaluation; no hosted listener waiting for decoupled uploads. Missing shards fail closed or report inconclusive. | `not supported` | Requires persistent hosted coordination across independent workflows. |
| C/C++ GNU gcov JSON | Reads gcov outputs via uploader/CLI ([Codecov CLI](https://docs.codecov.com/docs/the-codecov-cli)). | `coverwhy-gcov` (`text` and `json-v2`) and `coverwhy-check` opt-in `gcov-json` format accept GNU gcov intermediate JSON **v2** (GCC 14+). | `implemented` | GCC 13.3.0 on Ubuntu 24.04 emits `format_version: "1"`, which `coverwhy_gcov.py` rejects. |

## 2. Flags, Components, and Carryforward

| Capability | Codecov (documentation-only) | CoverWhy (`9d5c9333`) | CoverWhy status | Evidence / boundary |
| --- | --- | --- | --- | --- |
| Named flags | Upload-time flags with `flags:` and `flag_management:` rules ([Flags](https://docs.codecov.com/docs/flags)). | `coverwhy.json` `flags` + `coverwhy-history init --flags` (v2 DB `flag_runs`). Labels are caller-assigned; no automatic path filtering on flags. | `verified` | Overlapping flags are never summed to estimate total coverage. |
| Components (path subsets) | Virtual path / `flag_regexes` components defined in `codecov.yml` ([Components](https://docs.codecov.com/docs/components)). | `coverwhy.json` `components` (explicit path globs) and `coverwhy.py --component NAME=PREFIX`. `flag_regexes` not supported. | `verified` | `coverwhy_scope_evidence.py` adds explicit exact-path components (`preview`, source-only). |
| Current-job scope observation | Hosted per-flag and per-component breakdown ([Flags](https://docs.codecov.com/docs/flags), [Components](https://docs.codecov.com/docs/components)). | `coverwhy_scope_evidence.py` (`coverwhy-scope-evidence-preview-v1`) reports `project`, `flags`, `components`, overlaps, and caller `native_exits`. | `preview` | Source-only CLI (not in `pyproject.toml`); exits `0` even if a test job failed; never gates. |
| Carryforward (passing gates with old runs) | `carryforward: true` reuses prior commit coverage for skipped flags ([Carryforward Flags](https://docs.codecov.com/docs/github-6-carryforward-flags)). | `coverwhy-history flag-evidence --reference-max-age-seconds N` shows prior runs strictly as `historical_reference_only`. `aggregate_current_coverage` stays `null`. | `not supported` | By design: stale coverage never satisfies a current CI gate (`coverwhy-migrate` warns stricter). |
| Path fixing | Built-in provider regexes plus `fixes:` glob/regex remaps ([Path Fixing](https://docs.codecov.com/docs/fixing-paths), [Path Regexp](https://docs.codecov.com/docs/path-regexp)). | Explicit flags only (`--normalize-separators`, `--head-report-root`, `--project-prefix`, literal prefix `path_fixes` in `coverwhy.json`). | `verified` | Regexes, wildcards, and `::add/` prefixes are refused rather than guessed. |

## 3. Checks (PR Status, Native Failure Precedence, Patch Gates)

| Capability | Codecov (documentation-only) | CoverWhy (`9d5c9333`) | CoverWhy status | Evidence / boundary |
| --- | --- | --- | --- | --- |
| Project coverage gates | `coverage.status.project` (`target: auto` or `%`, `threshold`, `removed_code_behavior`) ([Status Checks](https://docs.codecov.com/docs/commit-status)). | `coverwhy --min-coverage` / `--max-drop-pp` / `--strict-scope` and `coverwhy-check` (`coverwhy_policy.py`) using exact `Fraction` math. | `verified` | `removed_code_behavior: adjust_base` is not replicated; `coverwhy-migrate` refuses it. |
| Patch (changed-line) gates | `coverage.status.patch` on PR diff across supported languages ([Status Checks](https://docs.codecov.com/docs/commit-status)). | `coverwhy --diff PATCH --min-changed-coverage PCT` (Python JSON, LCOV, Cobertura, explicit JaCoCo/Clover) and `coverwhy-check` patch gates (incl. C/C++ multiline header attribution). | `verified` | Go statement-level changed-line patch diff is `not supported`; patch `target: auto` refused. |
| Branch & function/method gates | Reported in coverage summary and configurable via parser settings ([codecov.yml Reference](https://docs.codecov.com/docs/codecovyml-reference)). | `branches` (LCOV, coverage.py JSON, Cobertura, JaCoCo incl. `jacoco-grouped`) and `functions` (LCOV, JaCoCo incl. `jacoco-grouped`, `gcov-json`). | `verified` | Go profiles provide neither; `gcov-json` branch metrics unsupported (empty array ambiguity). |
| Native test failure precedence | Configurable via `if_ci_failed` per status ([Status Checks](https://docs.codecov.com/docs/commit-status)). | `coverwhy-ci` preserves `--native-exit-code` / `--native-test-status` separately from coverage result; `coverwhy-check` does not see CI state. | `implemented` | Native CI job must remain authoritative; `if_ci_failed` is not translated. |
| Hosted PR commit statuses & comments | Posts GitHub/GitLab/Bitbucket statuses, PR comments, and Checks annotations ([PR Comments](https://docs.codecov.com/docs/pull-request-comments), [GitHub Checks](https://docs.codecov.com/docs/github-checks)). | Emits bounded, escaped Markdown/JSON locally (`summary.py`, `coverwhy_annotations.py`). No hosted bot, API client, or live PR comment publisher. | `not supported` | Use native CI job summaries or your own read-only PR reporter consuming JSON/Markdown. |

## 4. Dashboards and History

| Capability | Codecov (documentation-only) | CoverWhy (`9d5c9333`) | CoverWhy status | Evidence / boundary |
| --- | --- | --- | --- | --- |
| Local durable aggregate history | Hosted database across commits and branches ([Flags](https://docs.codecov.com/docs/flags), [Components](https://docs.codecov.com/docs/components)). | `coverwhy-history` (SQLite rollback-journal, mode `0600`, exclusive lease): `init`, `record`, `trend`, `audit-trend`, `baseline`, `flag-evidence`. | `verified` | Formats limited to `go`, `coverage-py`, `lcov`, `cobertura`; no raw report storage or PII. |
| Explicit endpoint comparison | Hosted commit-range comparison UI ([Status Checks](https://docs.codecov.com/docs/commit-status)). | `coverwhy-history compare` (`coverwhy-history-endpoint-comparison-v1`, new in `9d5c9333`). Reports exact deltas and `intervening_record_count`. | `verified` | Exits `0` even for `missing_endpoint`, `ambiguous_time`, `reverse_time_order`; inspect JSON `status`. |
| Offline static trend viewer | Hosted web dashboards with dynamic charts and org views. | Static `docs/history.html` reads exported v1 `trend` JSON (up to 1,000 rows / 8 MiB) locally with zero server or storage. | `implemented` | Does not yet consume `coverwhy-history-endpoint-comparison-v1` or v2 flag exports. |
| Hosted cross-repo dashboards & dynamic JS UI | Full SaaS web app with org/team rollups, SSO, trends, and interactive diffs. | No server, database service, auth layer, or dynamic hosted web app. | `not supported` | Out of scope for offline CLI design. |

## 5. Analytics (Grouped JUnit, Flaky / Health)

| Capability | Codecov (documentation-only) | CoverWhy (`9d5c9333`) | CoverWhy status | Evidence / boundary |
| --- | --- | --- | --- | --- |
| Single-run JUnit diagnosis & two-run diff | JUnit upload via `codecovcli` / `test-results-action` ([Test Analytics](https://docs.codecov.com/docs/test-analytics)). | `coverwhy-tests` (`diagnose`, `compare`, strict two-file diff with `--fail-on-regression`, `--fail-on-missing`, `--fail-on-skip`, `--fail-on-slowdown`). | `verified` | Checks declared totals consistency; flags unknown completeness. |
| Playwright multi-project JUnit identity | Handled in hosted test results ingestion ([Test Analytics](https://docs.codecov.com/docs/test-analytics)). | `coverwhy-tests --suite-hostname-is-project` (new in `9d5c9333`) keeps flat `<testsuite hostname="...">` projects distinct. | `verified` | Strict two-file mode and `testhealth.read_report` only; not in grouped analytics or history. |
| Grouped JUnit analytics & run windows | Hosted shard aggregation and historical run charts ([Test Analytics](https://docs.codecov.com/docs/test-analytics)). | `coverwhy_test_analytics.py` (local JUnit windows) and `coverwhy_run_window.py` (`coverwhy-run-window-result-v1`, SHA-256 pinned manifest). | `preview` | Source-only experimental commands (not in `pyproject.toml`); advisory only, never a verdict. |
| Fleet-wide flaky-rate database & quarantine | Hosted cross-branch failure rates, run times, and flaky detection ([Test Analytics](https://docs.codecov.com/docs/test-analytics)). | Local transition history (`coverwhy-tests history`) only; no cross-repo or fleet flaky-test database. | `not supported` | Requires persistent hosted telemetry storage. |

## 6. Integrations (11 CI Providers)

> **Hosted verification honesty:** No live hosted CI provider runner (GitHub, GitLab, CircleCI, Azure, Jenkins, Buildkite, Bitbucket, Woodpecker, Drone, Concourse, Tekton) was executed in this offline environment. `coverwhy_ci.py` supports 7 named CI providers plus `local` (8 choices total excluding `auto`).

| CI Provider | Codecov (documentation-only) | CoverWhy (`9d5c9333`) `--provider` ID | CoverWhy status | Notes / evidence boundary |
| --- | --- | --- | --- | --- |
| GitHub Actions | Official action / CLI ([Codecov CLI](https://docs.codecov.com/docs/the-codecov-cli), [Codecov Uploader](https://docs.codecov.com/docs/codecov-uploader)). | `github-actions` | `implemented` | Example templates exist under `examples/workflows/`; **hosted unverified** in this run. |
| GitLab CI | Supported via uploader/CLI ([Codecov CLI](https://docs.codecov.com/docs/the-codecov-cli)). | `gitlab-ci` | `implemented` | Named provider in `coverwhy_ci.py`; **hosted unverified**. |
| CircleCI | Supported via orb/CLI ([Codecov CLI](https://docs.codecov.com/docs/the-codecov-cli)). | `circleci` | `implemented` | Named provider in `coverwhy_ci.py`; **hosted unverified**. |
| Azure Pipelines | Supported via uploader/CLI ([Codecov CLI](https://docs.codecov.com/docs/the-codecov-cli)). | `azure-devops` | `implemented` | Named provider in `coverwhy_ci.py`; **hosted unverified**. |
| Jenkins | Supported via uploader/CLI ([Codecov CLI](https://docs.codecov.com/docs/the-codecov-cli)). | `jenkins` | `implemented` | Named provider in `coverwhy_ci.py`; **hosted unverified**. |
| Buildkite | Supported via uploader/CLI ([Codecov CLI](https://docs.codecov.com/docs/the-codecov-cli)). | `buildkite` | `implemented` | Named provider in `coverwhy_ci.py`; **hosted unverified**. |
| Bitbucket Pipelines | Supported via uploader/CLI ([Codecov CLI](https://docs.codecov.com/docs/the-codecov-cli)). | `bitbucket-pipelines` | `implemented` | Named provider in `coverwhy_ci.py`; **hosted unverified**. |
| Woodpecker CI | Generic CLI upload with manual overrides ([Codecov CLI](https://docs.codecov.com/docs/the-codecov-cli)). | *(none; use `local` + explicit flags)* | `not supported` | No native `--provider woodpecker` ID yet (tracked in [`docs/bulk-interface-requests.md`](bulk-interface-requests.md)). |
| Drone CI | Generic CLI upload with manual overrides ([Codecov CLI](https://docs.codecov.com/docs/the-codecov-cli)). | *(none; use `local` + explicit flags)* | `not supported` | No native `--provider drone` ID yet (tracked in [`docs/bulk-interface-requests.md`](bulk-interface-requests.md)). |
| Concourse CI | Generic CLI upload with manual overrides ([Codecov CLI](https://docs.codecov.com/docs/the-codecov-cli)). | *(none; use `local` + explicit flags)* | `not supported` | No native `--provider concourse` ID yet (tracked in [`docs/bulk-interface-requests.md`](bulk-interface-requests.md)). |
| Tekton | Generic CLI upload with manual overrides ([Codecov CLI](https://docs.codecov.com/docs/the-codecov-cli)). | *(none; use `local` + explicit flags)* | `not supported` | No native `--provider tekton` ID yet (tracked in [`docs/bulk-interface-requests.md`](bulk-interface-requests.md)). |

*(Editor integration note: `editor/coverwhy-vscode` is a source-only preview owned outside this doc lane; see [`editor/coverwhy-vscode/README.md`](../editor/coverwhy-vscode/README.md).)*

## 7. Resource Requirements

| Aspect | Codecov (documentation-only) | CoverWhy (`9d5c9333`) | CoverWhy status | Notes / bounds |
| --- | --- | --- | --- | --- |
| Runtime dependencies | CLI/uploader binary; Self-Hosted requires servers, DB, and OAuth/App setup ([Codecov CLI](https://docs.codecov.com/docs/the-codecov-cli), [Codecov Uploader](https://docs.codecov.com/docs/codecov-uploader)). | **Zero** third-party Python runtime dependencies; stdlib only (`requires-python = ">=3.9"`). | `verified` | No Node/Docker/server daemon required to run CLI tools. |
| Memory / input bounds | Managed by SaaS or Self-Hosted cluster sizing (not locally measured). | Bounded in-process limits: `coverwhy.MAX_REPORT_BYTES = 32 MiB`, `coverwhy_policy`: 64 reports/flag & 8 MiB source, `coverwhy_history`: 32 MiB report / 1,000 rows / 10,000 ref scan, `coverwhy_ci`: 128 files / 200 MiB total / 1 MiB manifest / 100x zip ratio. | `implemented` | Refuses unbounded inputs rather than exhausting runner RAM. |
| Performance comparison | Not measured (no SaaS credentials or network benchmarking). | `coverwhy.py` `_diff_entries` uses hoisted integer ratios and sorts only changed rows (`9d5c9333`). | `verified` | No Codecov latency comparison claimed. |
| Storage footprint | Hosted object/DB retention managed by Codecov. | Ephemeral local files unless you opt into `history.sqlite` (aggregate counts only; no raw reports or source lines stored). | `verified` | User controls backup and retention. |

## 8. Local-Only Operation

| Aspect | Codecov (documentation-only) | CoverWhy (`9d5c9333`) | CoverWhy status | Evidence / boundary |
| --- | --- | --- | --- | --- |
| Zero account / zero upload token | Cloud SaaS requires account and `CODECOV_TOKEN` except select tokenless public-repo setups ([Codecov Tokens](https://docs.codecov.com/docs/codecov-tokens)). | No account, no token, no telemetry, no outbound network calls. | `verified` | Runs completely offline in air-gapped environments and untrusted fork PRs. |
| Dry-run config migration | Not applicable (native config format). | `coverwhy-migrate` reads one local file offline, sends nothing, and never overwrites unless `--write` targets a new file. | `verified` | Reports unsupported keys explicitly with YAML paths. |
| Untrusted fork PR safety | Token/secret scoping considerations apply to uploads ([Codecov Tokens](https://docs.codecov.com/docs/codecov-tokens)). | Works with `contents: read`, zero secrets, zero write permissions; escapes `##[` and ANSI/control characters in outputs. | `implemented` | **Hosted fork-PR execution unverified** in this offline run. |
| Local IDE inspection | Codecov browser extension / hosted UI ([GitHub Checks](https://docs.codecov.com/docs/github-checks)). | `editor/coverwhy-vscode` reads explicitly selected local JSON diagnostics or invokes local CLI/source checkout. | `preview` | Source-only experimental extension; see [`docs/bulk-interface-requests.md`](bulk-interface-requests.md) IR-5 for `pyenv` shim UX. |

## Later private candidate update (pinned `bfbd9bc`)

This update records source and reviewed package inventory changes after the
historical matrix; it does not upgrade any historical cell to a newly
verified hosted capability.

- Exact `bfbd9bc473c2e19dbb4245abb25a07938da0cb69` contains 21 console
  launchers, 130 Python modules and 580 manifest files. Nine additional
  packaged candidate commands cover portfolios, JaCoCo group aliases and
  local PR review. They are not the published v0.8.0 release.
- GCC 13 format v1 has the explicit advisory `json-v1` option (line-instance
  and taken-arc observations only). Strict policy and history GCOV JSON
  remain native v2; its history metric is reported physical source lines.
  Neither is a general Codecov scoring equivalence claim.
- Native local history supports explicit `gcov-json` plus the prior formats.
  Selected endpoints and portfolio cohorts retain withheld deltas when
  evidence is not comparable.
- Project-scoped portfolio windows now offer explicit Playwright
  suite-hostname-as-project identity handling. These are caller-declared
  project labels, not cross-project or execution independence verification.
- Hosted checks, managed test analytics, production collaboration and
  deployment remain unverified. The original documented Codecov
  capabilities were not exercised live.
