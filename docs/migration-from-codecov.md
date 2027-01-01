# Migrating or Coexisting with Codecov

CoverWhy is an offline, zero-account coverage and JUnit comparison tool. It is **not** a drop-in SaaS replacement for Codecov. This guide describes a staged coexistence-first rollout, an honest feature parity table grounded in official Codecov documentation, a CI failure troubleshooting matrix, and the contract that new CI provider adapters must follow.

> **Version note:** Statements marked **v0.8.0** apply to the published `coverwhy==0.8.0` package and `action.yml`. Statements marked **platform candidate** refer to work-in-progress platform modules (such as `coverwhy_ci.py`, `examples/workflows/`, and `integrations/`).

---

## Staged Coexistence and Migration Path

Never rip out working branch protection or Codecov status checks on day one. Run CoverWhy beside Codecov first, verify baseline consistency and shard completeness, and only tighten gates once false positives are understood.

### Stage 0: Shadow Observation (Zero Behavior Change)

- **Keep untouched:** existing Codecov uploader/CLI step, `codecov.yml`, PR comments, status checks, and branch-protection required checks.
- **Add:** a read-only CoverWhy step consuming the **already-generated** coverage and JUnit XML files produced by your existing test command.
- **Verify:**
  - Paths and format detection match expectations (`go`, `coverage-py`, `lcov`, `cobertura`; `jacoco`/`clover` are explicit `--diff` only).
  - Baseline retrieval or comparison succeeds without silent fallback.
  - Reports are not accidentally duplicated or missing shards.
- **Example local/CI command (v0.8.0):**
  ```bash
  coverwhy base.out head.out --explain --by-package --json > coverwhy-diff.json
  coverwhy-tests base-junit.xml head-junit.xml --json > coverwhy-tests.json
  ```

### Stage 1: Read-Only Advisory Stage

- **Permissions:** `pull_request` only (never `pull_request_target` for untrusted code), `contents: read` only, **zero write tokens**, **zero upload secrets** on PR jobs.
- **Outputs:** write bounded, escaped Markdown to the CI job summary (`summary.py` on GitHub Actions) and retain raw coverage reports, JUnit XML, and CoverWhy JSON outputs as job artifacts even on test failure (`if: always()` / `when: always`).
- **Exit behavior:** do **not** fail PRs on coverage drops yet; **do** preserve non-zero exit codes when the native test runner itself fails. (On v0.8.0 `action.yml`, omit `min-coverage`, `max-drop-pp`, and `strict-scope` for advisory summaries; in the platform candidate, use explicit advisory mode plus native exit-code propagation.)
- **Exit criteria to leave Stage 1:**
  1. Zero unexplained `scope_changed` alerts over a representative window of PRs (e.g., 2–4 weeks).
  2. All parallel shards accounted for with consistent naming and distinct bytes (`python3 -m coverwhy_workspace pair BASE_DIR HEAD_DIR --json`).
  3. Baseline manifest verification (`baseline.py verify`) consistently matches commit SHA, repository, format, and config hash.
  4. Team agrees on which checks stay advisory vs which become required.

### Stage 2: Strict Gates (After Baseline & Shard Verification)

- **Enable strict checks only when** baseline consistency and shard completeness are verified:
  - `coverwhy --strict-scope` (exits `1` when file/profile lists differ, catching silently dropped shards or renamed scopes).
  - Explicit exact-decimal thresholds (`--min-coverage`, `--max-drop-pp`, or `--min-changed-coverage` with `--diff`).
  - `baseline.py verify` with explicit `--expected-commit`, `--expected-repo`, `--expected-format`, `--expected-config-hash`, and `--max-age-days` (exits `1` on mismatch/stale, `2` on corrupt/missing).
  - `coverwhy-tests` comparison checks if desired (`--fail-on-regression`, `--fail-on-skip`, `--comparable`).
- **Decommission Codecov only if** your team no longer depends on non-equivalent hosted capabilities listed in the parity table below (cross-commit history dashboards, carryforward orchestration across decoupled workflows, hosted PR comments, VS Code/browser extensions, bundle analysis, or SaaS status checks). Many teams keep both permanently: CoverWhy for fork-safe deterministic local/CI explanations, and Codecov for hosted trend views.

---

## Feature Parity: Codecov vs CoverWhy

Every Codecov behavior below is cited from official Codecov documentation. "Partial / Different" means CoverWhy addresses a narrower offline problem and must **not** be treated as a 1:1 substitute.

| Capability | Documented Codecov Behavior | CoverWhy Status (v0.8.0 + platform candidate) | Equivalent? |
| --- | --- | --- | --- |
| **Flags** | Upload-time `-F flagname` labels merged per flag (`^[\\w\\.\\-]{1,45}$`), configured via `flag_management:` or `flags:`, with historical flag trends and per-flag PR comments/statuses. ([Flags](https://docs.codecov.com/docs/flags)) | **Different.** No hosted flag registry or flag-trend database. Use separate report paths, directory pairs (`coverwhy base_dir/ head_dir/`), or `coverwhy_workspace pair` with explicit expected report lists. | **No** (no hosted flag lifecycle) |
| **Components** | Virtual path/flag-regex filters defined solely in `codecov.yml` under `component_management:` (no upload-time tag required), with component statuses and component history analytics. ([Components](https://docs.codecov.com/docs/components), [codecov.yml Reference](https://docs.codecov.com/docs/codecovyml-reference)) | **Different.** CoverWhy groups by file and package (`--by-package`) and filters via `--exclude` / `--diff-include` / `--diff-exclude`. No declarative multi-component config engine or component history. | **No** |
| **Carryforward flags** | `carryforward: true` retains previous commit coverage for flags not re-run on the current commit (e.g., path-filtered workflows). Requires an initial full upload of all flags. ([Carryforward Flags](https://docs.codecov.com/docs/github-6-carryforward-flags), [Flags](https://docs.codecov.com/docs/flags)) | **Not supported.** CoverWhy never synthesizes missing coverage by silently carrying forward prior commits; a missing shard is surfaced as `scope_changed` or `missing_artifact`. | **No** (requires server-side state across decoupled workflows) |
| **Partial runs / `after_n_builds`** | `codecov.notify.after_n_builds` (and per-flag `after_n_builds`) delays PR comments/statuses until `N` uploads arrive; `manual_trigger: true` waits for CLI `send-notifications`. ([PR Comments](https://docs.codecov.com/docs/pull-request-comments), [codecov.yml Reference](https://docs.codecov.com/docs/codecovyml-reference)) | **Different.** CoverWhy compares a complete snapshot pair in one step (no server waiting for async uploads). Missing reports are caught explicitly by `--strict-scope` or manifest `expected_reports` (platform candidate `coverwhy_ci.py`). | **No** (different execution model: single-step batch vs hosted fan-in) |
| **Patch coverage gates** | `coverage.status.patch` measures lines adjusted in the PR diff (or single commit) against `target` / `threshold`, with `if_ci_failed`, `if_not_found`, and `informational`. ([Status Checks](https://docs.codecov.com/docs/commit-status)) | **Partial.** `--diff PATCH --min-changed-coverage PCT` measures changed lines for Python `coverage.py` JSON, LCOV, Cobertura, and explicit `--format jacoco`/`clover` (Go changed-line patch diff is **not** supported; Go mode is statement-count only). | **Partial** (non-Go formats with explicit patch) |
| **Project coverage gates** | `coverage.status.project` compares overall (or flag/path-scoped) coverage against `target: auto` (base commit) or a fixed `%`, with `threshold` allowance and `removed_code_behavior`. ([Status Checks](https://docs.codecov.com/docs/commit-status)) | **Equivalent for single-format snapshots.** `--min-coverage PCT`, `--max-drop-pp PP`, and `--strict-scope` enforce exact-decimal gates and fail closed on incomplete evidence. Does not mix incompatible formats (e.g., Go statements vs Python lines). | **Partial / Close** (single-format offline gate; no hosted `removed_code_behavior` config tree) |
| **Unexpected coverage changes** | `coverage.status.changes` flags coverage changes outside the commit/PR diff as a dedicated commit status. ([Status Checks](https://docs.codecov.com/docs/commit-status)) | **Different / Complementary.** CoverWhy's core `--explain` diagnosis highlights denominator shifts, removed/added files (`scope_changed`), excluded-line changes (`excluded_lines`), and net-count movement without requiring a server. It does not post a separate SaaS `changes` status check. | **Partial** (strong diagnosis, no separate SaaS status context) |
| **Historic trend comparisons** | Hosted dashboards, graphs, flag analytics, and component analytics backfilled across commit trees over time. ([Flags](https://docs.codecov.com/docs/flags), [Components](https://docs.codecov.com/docs/components)) | **Not supported as a hosted dashboard.** CoverWhy compares two reports (or runs `coverwhy-tests history` over local JUnit XML files you supply). There is no central cross-commit coverage database. | **No** (server/DB out of scope for offline CLI) |
| **PR comments & Checks annotations** | Hosted PR comments with configurable `layout`, `behavior`, `require_changes`, and GitHub Checks patch annotations (note: Codecov documents that GitHub Annotations are being deprecated due to GitHub API limitations and recommends its browser extension). ([PR Comments](https://docs.codecov.com/docs/pull-request-comments), [GitHub Checks](https://docs.codecov.com/docs/github-checks)) | **Different.** Writes bounded, escaped Markdown to the CI job summary (`summary.py` on GitHub Actions) and static HTML/JSON artifacts. `coverwhy_annotations.py` emits offline annotation projections, not live GitHub App comments or persistent API annotations. | **No** (no hosted PR bot or persistent line overlay) |
| **Test analytics / JUnit diffs** | JUnit XML upload via `codecov/test-results-action@v5` or `codecovcli do-upload --report-type test_results` (requires `CODECOV_TOKEN`); provides historical failure rates, run times, and flaky-test detection on PR comments. ([Test Analytics](https://docs.codecov.com/docs/test-analytics)) | **Partial / Complementary.** `coverwhy-tests` parses JUnit XML offline: single-run error grouping (`diagnose`), two-run regression/missing-test diffs (`compare`), and local multi-file history (`history`). No hosted cross-branch flaky-rate database. | **Partial** (strong offline triage; no hosted fleet analytics) |
| **Path fixing** | Built-in provider regexes strip CI path prefixes automatically; `fixes:` in `codecov.yml` applies glob/regex remaps; disable via `disable_default_path_fixes: true`. ([Path Fixing](https://docs.codecov.com/docs/fixing-paths), [codecov.yml Reference](https://docs.codecov.com/docs/codecovyml-reference)) | **Explicit, minimal.** `--normalize-separators`, `--head-report-root`, `--project-prefix` (JaCoCo), and `testhealth.py --base-file-root`/`--head-file-root`. Does **not** silently apply dozens of hidden CI regexes. | **Different** (explicit flags over hidden defaults) |
| **Self-hosting / offline / zero-account** | Cloud SaaS by default; Self-Hosted deployment available separately (`--enterprise-url`), requiring server infrastructure, OAuth/GitHub App setup, and `CODECOV_TOKEN` (except select tokenless public-repo setups). ([Codecov CLI](https://docs.codecov.com/docs/the-codecov-cli), [Codecov Uploader](https://docs.codecov.com/docs/codecov-uploader), [Codecov Tokens](https://docs.codecov.com/docs/codecov-tokens)) | **Native core design.** Zero external services, zero account, zero runtime Python dependencies (stdlib only), zero upload tokens, works fully air-gapped and inside untrusted fork PRs. | **Yes (CoverWhy core strength)** |

---

## Scenario Troubleshooting Matrix

| Scenario | Symptom | Cause | Safe CoverWhy Action / Mitigation |
| --- | --- | --- | --- |
| **No report generated** | Missing coverage or JUnit file when CoverWhy runs | Test command exited early, wrote to a different path, or skipped coverage collection | Ensure the report-saving/analysis step runs with `if: always()` / `when: always`. Treat missing expected reports as exit `2` (`missing_artifact`), never as a silent pass. |
| **Expired artifact** | `baseline.py verify` fails with `status: stale` (exit `1`) or CI artifact download returns 404 | Retained baseline exceeded `--max-age-days` (default `14`) or host artifact retention expired | Do **not** silently fall back to `"latest"`. Regenerate the baseline on the exact target commit SHA or explicitly opt into a fallback job measuring `base.sha`. |
| **Shallow clone** | `git merge-base` fails or diff scope misses base commits | CI checked out with `fetch-depth: 1` (verify with `git rev-parse --is-shallow-repository` returning `true`) | Fetch sufficient history for the comparison base (e.g., `fetch-depth: 0` or fetch exact base SHA). In platform candidate `coverwhy_ci.py`, mark `baseline_status: shallow_clone` rather than guessing. |
| **Renamed file** | `scope_changed: true` with one removed file and one added file (often inflating `%` if the old file had uncovered lines) | File move changes path identity in raw coverage profiles | Review `coverwhy --explain` output. With `--diff` on supported formats, pass `--detect-renames`. Do not silence `--strict-scope` until the move is confirmed intentional. |
| **CI retry** | Multiple run attempts write overlapping artifacts or slightly different timings | Re-running a failed job increments `run_attempt` without changing `commit_sha` | Record `run_id` and `run_attempt` in baseline manifests (`baseline.py create --run-id ... --run-attempt ...`). Compare against a verified immutable bundle, never an overwritten mutable path. |
| **Cancelled run** | Partial reports exist or coverage step never ran | Job hit timeout or manual cancellation mid-suite | Propagate `native-test-status=cancelled` and preserve a non-zero exit code. Never create or cache a baseline from a cancelled run (`baseline.py create` requires `--test-status passed`). |
| **Partial shard** | Headline coverage `%` **increases** while covered lines and total tests **decrease** | One matrix shard failed, was skipped, or failed to upload its artifact | Require `--strict-scope` and/or explicit expected shard lists (`expected_reports` in `coverwhy_ci.py`). Run `python3 -m coverwhy_workspace pair BASE HEAD --json` to flag unmatched/ambiguous shards and duplicate bytes. |
| **Test-runner upgrade** | Line/statement totals shift across unchanged source files | Runner/coverage version changed how empty modules, docstrings, or exclusions are counted (e.g., `coverage.py < 7.13.1` vs `>= 7.13.1`; see [formats.md](formats.md)) | Include runner/toolchain version in `baseline.py --toolchain` so `config_hash` changes automatically and invalidates old incomparable baselines (`mismatch`). |
| **Fork PR** | No secrets available, write tokens restricted, untrusted PR code | Security boundary on public repositories (see [Codecov Tokens](https://docs.codecov.com/docs/codecov-tokens)) | Run CoverWhy with `pull_request` + `contents: read` only, zero secrets, and zero write permissions. Pass reports from the test job as artifacts into a trusted workflow or read-only summary step; never execute untrusted PR code with privileged tokens. |

---

## Provider Integration Contract

New CI provider adapters (CircleCI, Buildkite, GitLab CI, Jenkins, Azure DevOps, Bitbucket Pipelines, or custom runners) **must** call CoverWhy's CLI directly rather than reimplementing parsing, deduplication, or threshold math in Bash/YAML/PowerShell.

### 1. Required Inputs
- **Coverage inputs:** Explicit file path(s) or directory paths for `head` (and `base` for diff mode). Reject empty paths, directory traversal (`..`), and pass paths safely after `--` (or resolved absolute paths) so option-like filenames (e.g., `-evil.info`) cannot be interpreted as flags.
- **Test inputs (optional, kept separate):** Explicit JUnit XML file/directory for `head` (and optional `base`). Do **not** mix JUnit XML into coverage arguments.
- **Format:** `auto`, `go`, `coverage-py`, `lcov`, or `cobertura` (`jacoco`/`clover` only with explicit `--diff`). Never sum or compare across incompatible `(format, unit, mode)` groups.
- **Mode:** Explicit `advisory` (report only) or `strict`/`gate` (enforce thresholds/scope/missing-artifact checks).
- **Native test outcome:** Capture the test runner's raw exit code (`native_exit_code`) and status (`passed`, `failed`, `cancelled`, `timed_out`, `skipped`, `unknown`) **before** invoking CoverWhy.

### 2. Exit Code Contract & Native Failure Preservation
- `0` — Success (advisory report generated, or strict gate passed) **AND** native test job exited `0` (not failed/cancelled/timed out).
- `1` — Coverage/test gate failed (threshold violation, `--strict-scope` mismatch, or `baseline.py verify` mismatch/stale) in strict/gate mode.
- `2` — Input, usage, missing required artifact, corrupt report/manifest, symlink/traversal rejection, or fatal runtime error.
- **Critical invariant (never violate):** **A passing coverage check MUST NEVER overwrite or mask a failed, cancelled, or timed-out native test job.** If `native_exit_code != 0` (or native status is `failed`, `cancelled`, or `timed_out`), still generate the diagnostic summary if artifacts exist, then exit non-zero (`native_exit_code` if non-zero, otherwise `1`).

### 3. Artifact Expectations
- Run artifact capture and CoverWhy analysis inside `always()` / `post { always }` / equivalent cleanup hooks so failing runs still leave evidence.
- Retain coverage reports, JUnit XML, and CoverWhy's JSON/Markdown outputs as separate artifacts with explicit names.
- Never silently substitute `"latest"` when a pinned baseline for the target commit SHA is missing or expired; emit `missing_artifact` / exit `2` in strict mode or run an explicit fallback measurement of `base.sha`.
- Never cache or publish a baseline from a failing, cancelled, or partial run.

### 4. Output Contract (JSON & Markdown)
- **JSON:** Stable, UTF-8/ASCII-safe, deterministic (`sort_keys=True`, `allow_nan=False`). Note that the current v0.8.0 CLIs emit tool-specific JSON outputs; the platform candidate `coverwhy_ci.py` adds schema `"coverwhy-ci-report-v1"` recording `native_exit_code`, `native_test_status`, `diagnostic_status`, `gate_status`, and `effective_exit_code`.
- **Markdown:** Bounded row/message lengths; escape HTML, Markdown formatting characters (`\|[]`*_~`), bare URLs, CR/LF/control chars, and CI workflow command prefixes (`##[`, `::`).

### 5. Security Rules
- **Pin installs:** Never run unpinned `pip install coverwhy` in CI. Pin exact version and SHA-256 hash (`coverwhy==0.8.0 --hash=sha256:e9fa8fd8c50bc62f0ee829223977741e0d1ae0476a1bc7d386c21da51388c40b`) with `--only-binary=:all: --require-hashes --no-deps`.
- **No secrets / no write tokens:** Do not require `CODECOV_TOKEN`, PATs, or write permissions for offline comparison.
- **No `eval` or shell interpolation of untrusted metadata:** Pass filenames, branch names, and PR fields through environment variables or argv arrays (`--`), never interpolated directly into shell strings.
- **No leaking environment secrets:** Provider auto-detection must read only an explicit allowlist of non-secret CI variables (commit SHA, repo slug, branch, run ID/attempt, workflow name).
- **Honest provenance:** A SHA-256 digest detects byte modification relative to a manifest; it does **not** prove run authenticity or shard completeness on its own.
