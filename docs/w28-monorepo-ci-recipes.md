# W28 Mixed-Language Monorepo CI Recipes

This document describes the strictly additive mixed-language monorepo example in
[`examples/w28-monorepo-ci/`](../examples/w28-monorepo-ci/), built against exact
CoverWhy W28 (`fb2c6e3788c119117f8b5e444c951c9f649eb993`).

It complements existing single-language templates in
[`examples/workflows/`](../examples/workflows/) and does not duplicate them or
modify any existing CoverWhy runtime file.

## 1. Language & Coverage Support Matrix

| Language / Service | Native Command (Offline) | Report Format | W28 Consumer | Observed Metric | Verification Status |
| --- | --- | --- | --- | --- | --- |
| Python (`services/py-pricing`) | `coverage run --branch --include=pricing.py -m unittest ...` + `coverage json` (+ optional `pytest --junitxml`) | `coverage-py` + JUnit XML | `examples/selected-job-aggregate/{capture.py,review.py}` | `lines` (`8/9`, `88.88%`) + `branches` (`5/6`, `83.33%`) | Real local execution |
| Go (`services/go-ledger`) | `GOPROXY=off GOSUMDB=off GOTOOLCHAIN=local go test -count=1 -coverprofile=coverage.out -json .` | `go` + JSONL test events | `examples/selected-job-aggregate/{capture.py,review.py}` | `statements` (`5/6`, `83.33%`) — excluded from line subset | Real local execution |
| JS/TS (`services/node-billing`) | `node --test --experimental-test-coverage --test-coverage-exclude=*.test.js --test-reporter=lcov ... --test-reporter=junit ...` | `lcov` + JUnit XML | `examples/selected-job-aggregate/{capture.py,review.py}` | `lines` (`8/12`, `66.66%`) + `functions` (`1/1`, `100.00%`); branches withheld (`null`) | Real local execution |
| C (`services/native-calc`) | `gcc --coverage -O0` + `./test_calc` + `gcov calc.o` | `gcov-text` (`.gcno`/`.gcda` -> `.gcov`) | `coverwhy_gcov.py --format text` | observed physical source-line rows (`5/6`, `status: observed_only`) | Real local execution |
| C++ (`services/native-calc`) | `g++ --coverage -O0` + `./test_cpp_bonus` + `gcov cpp_bonus.o` | `gcov-text` | `coverwhy_gcov.py --format text` | observed physical source-line rows (`status: observed_only`) | Real local execution (optional job) |
| Java (`services/java-tax`) | `javac` / `java` 21; Maven `pom.xml` / Gradle `build.gradle` recipes | `jacoco` | `coverwhy_policy.py` / `coverwhy_line_aggregate.py` (when real XML exists) | `unavailable_offline_coverage_tool` (`coverage_report: null`) | Plain Java tests run; JaCoCo recipe `hosted_unverified` |

## 2. C/C++ GCC 13.3 vs GCC 14+ Finding

On Linux with GCC/gcov `13.3.0`:

- **Plain text `.gcov` mode (`coverwhy_gcov.py --format text`)**: works cleanly
  out of the box for both C (`calc.c.gcov`) and C++ (`cpp_bonus.cpp.gcov`),
  emitting `coverwhy-gcov-text-advisory-v1` with `status: observed_only` and
  `native_summary_parity_established: false`.
- **Intermediate JSON mode (`gcov -j -b -c -t`)**: GCC `13.3.0` emits
  `"format_version": "1"`, whereas W28's `coverwhy_gcov.py --format json-v2` and
  `coverwhy_policy.py` (`format: gcov-json`) strictly require GCC 14+'s
  `"format_version": "2"`. `run_monorepo.py` probes and records this honestly as
  `unsupported_json_v1_requires_v2` rather than rewriting the version field.

## 3. Java / JaCoCo Offline Honesty & Existing Fixtures

This offline environment provides `javac`/`java` 21 and Gradle's plugin adapter
(`gradle-jacoco-8.8.jar`), but **no** JaCoCo runtime jars (`org.jacoco.agent`,
`org.jacoco.cli`, `org.jacoco.core`, `org.jacoco.report`) and no `~/.m2` cache.

- `run_monorepo.py` explicitly excludes `gradle-jacoco-*.jar` from its runtime
  jar check and refuses to fabricate JaCoCo XML reports.
- If a caller adds `--expect-job java-tax` offline, `coverage_gate_exit` returns
  `2` (`unavailable_required_jobs: ["java-tax"]`).
- For offline parser verification, reuse existing repository fixtures (no
  `tests/fixtures/jacoco/` directory exists):
  - `tests/fixtures/branch-evidence/jacoco.jacocoxml`
  - `tests/fixtures/function-evidence/reports/jacoco.jacocoxml`
  - `tests/fixtures/function-evidence/reports/jacoco-nodebug.jacocoxml`
  - `examples/java-line-adapters/{base,head}/jacoco.xml`
  - `examples/jacoco-module-lines/`
  - `tests/fixtures/cobertura/producers/jacoco-cover2cover.xml` (for published `v0.8.0` Action, which accepts Cobertura only)

## 4. Portable Runner Contract (`run_monorepo.py`)

`examples/w28-monorepo-ci/run_monorepo.py` is stdlib-only and Python 3.9+
compatible:

- **Atomic single-use output**: `--output-dir` refuses any existing file,
  directory, or symlink via `os.path.lexists` + `os.mkdir(..., 0o700)`.
- **Explicit inventory**: required jobs come from `monorepo-plan.json` (or
  repeated `--expect-job`). Missing or omitted jobs are never treated as `0%`;
  they appear in `missing_required_jobs` and set `coverage_gate_exit=2`.
- **Distinct exit semantics**:
  - `native_test_exit`: first non-zero native test exit across required jobs (or `0`).
  - `coverage_gate_exit`: `2` if any required job is missing, unavailable, or fails capture/review; else `0`.
  - `effective_exit`: `native_test_exit` when non-zero, otherwise `coverage_gate_exit`.
  - A passing coverage observation **never** masks a failed native test job.
- **Artifact retention on failure**: coverage export steps still run and retain
  reports even when a native test exits non-zero (verified via
  `COVERWHY_MONOREPO_FAIL_JOB`).
- **Incompatible unit preservation**: invokes W28's real
  `examples/selected-job-aggregate/{capture.py,review.py}` and preserves
  `mixed_combined_percent: null`, excluding Go statements (`go-ledger`) from the
  line-only subset and reporting `gcov-text` separately via `coverwhy_gcov.py`.
- **Path & secret hygiene**: subprocesses use an allowlisted non-secret env; logs
  and summaries scrub `$HOME`, temporary workdir/output prefixes, and token-like
  strings.

## 5. Multi-Provider Monorepo CI Templates

All four templates under `examples/w28-monorepo-ci/ci/` are labeled
`static_yaml_validated` / `hosted_unverified` (validated locally with
`ruby -ryaml` and `yq`; `actionlint`, `shellcheck`, `yamllint`, `gitlab-ci-lint`,
`circleci`, and `pwsh` are unavailable offline):

- [`github-actions-monorepo.yml`](../examples/w28-monorepo-ci/ci/github-actions-monorepo.yml):
  `pull_request` trigger only, `permissions: { contents: read }`,
  `persist-credentials: false`, ONLY full 40-char commit SHAs already present
  in `examples/workflows/` and `.github/workflows/`, `if: always()` upload &
  native exit propagation, expected shard verification.
- [`gitlab-monorepo.yml`](../examples/w28-monorepo-ci/ci/gitlab-monorepo.yml):
  `artifacts: { when: always }`, `needs` DAG, explicit required shard checks.
- [`circleci-monorepo.yml`](../examples/w28-monorepo-ci/ci/circleci-monorepo.yml):
  `persist_to_workspace` / `attach_workspace`, `when: always` artifact storage,
  explicit required shard checks.
- [`azure-monorepo.yml`](../examples/w28-monorepo-ci/ci/azure-monorepo.yml):
  `PublishBuildArtifacts@1` with `condition: succeededOrFailed()`, downstream
  review stage with `condition: succeededOrFailed()`, explicit shard checks.

## 6. Known Limitations

- No hosted CI run on GitHub Actions, GitLab, CircleCI, or Azure DevOps.
- No Windows or macOS execution (`run_monorepo.ps1` is static-only / untested offline).
- `coverwhy_gcov.py` text mode emits `observed_only` advisory data and does not
  establish native gcov stdout summary parity or provenance.
- `run_monorepo.py` self-observes `calc.c.gcov` unless `--gcov-base-report` is
  supplied; it labels that explicitly as `self_observation_no_external_base`.
- No blended cross-language percentage is computed.
