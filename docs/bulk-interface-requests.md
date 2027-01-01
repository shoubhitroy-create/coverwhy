# Historical interface notes (Exact Base `9d5c9333`)

Historical interface notes discovered during documentation and local tests of the `9d5c9333` candidate. They identify the affected modules, observed gaps, proposed interfaces and acceptance criteria at that revision. They are not a current backlog or release claim; the later pinned status sections record subsequent changes.

---

## IR-1 · Native `coverwhy-ci --provider` IDs for Woodpecker, Drone, Concourse, and Tekton

- **Affected module(s):** (`coverwhy_ci.py`)
- **Current state on `9d5c9333`:** `PROVIDERS` in `coverwhy_ci.py` (lines 86–95) defines exactly 8 IDs: `github-actions`, `circleci`, `buildkite`, `gitlab-ci`, `jenkins`, `azure-devops`, `bitbucket-pipelines`, `local` (plus `auto`). Woodpecker, Drone, Concourse, and Tekton are absent and currently must fall back to `--provider local` with manual overrides.
- **Requested interface:** Add `woodpecker`, `drone`, `concourse`, and `tekton` to `PROVIDERS`, with read-only environment-variable metadata readers (commit SHA, run/pipeline ID, repository, branch, workflow/pipeline name) matching the existing provider table structure and bounded `MAX_ENV_VALUE_LEN` sanitization.
- **Acceptance criteria:**
  - `coverwhy-ci --provider` choices include all four new IDs.
  - Auto-detection activates only on unambiguous provider-specific env vars and never trusts secrets or calls network APIs.
  - Unit tests cover env-var parsing, truncation/control-char escaping, and missing-field fallback (`unknown`).
- **Non-goal:** Do not add webhook listeners, PR comment publishers, or hosted API clients.

---

## IR-2 · `coverwhy_gcov.py` GCC 13 `json-v1` Handling vs. GCC 14 `json-v2`

- **Affected module(s):** (`coverwhy_gcov.py`)
- **Current state on `9d5c9333`:** `coverwhy_gcov.py` line 337 enforces `root.get("format_version") != "2"` and line 446 offers `--format {text,json-v2}`. On Ubuntu 24.04 with `gcc (Ubuntu 13.3.0-6ubuntu2~24.04.1) 13.3.0`, running `gcov -j -t <gcno>` emits `{"format_version": "1", "gcc_version": "13.3.0", ...}` — which `coverwhy_gcov.py` currently refuses outright.
- **Requested interface:** Either:
  1. Add an explicit opt-in `--format json-v1` parser (schema-distinct from `gcov-json-v2`, clearly preserving version provenance and rejecting unknown versions), **or**
  2. Emit an actionable error message naming the detected `format_version`, installed `gcc_version`, and recommending `--format text` (or GCC 14+ for `json-v2`).
- **Acceptance criteria:**
  - `json-v1` and `json-v2` are never silently mixed in a single comparison.
  - Ubuntu 24.04 default GCC 13.3.0 produces either a valid distinct `json-v1` advisory observation or a clear diagnostic pointing to `--format text` / GCC 14+.
  - Add a minimal GCC 13 fixture regression test.
- **Non-goal:** Do not claim branch completeness from `-j` exports lacking `-b`.

---

## IR-3 · Go Statement `--diff` Guidance & Native JUnit Contract

- **Affected module(s):** (`coverwhy.py`, `coverwhy_codecov_migrate.py`, docs)
- **Current state on `9d5c9333`:**
  - `coverwhy.py` compares Go coverage profiles as statement counts only (no changed-line `--diff` or branch coverage).
  - `coverwhy_codecov_migrate.py` lines 841–843 refuse numeric Go gates unconditionally with a message explaining statement-vs-line mismatch.
  - Go's native `go test -json` does not emit JUnit XML directly; users must choose a separate JUnit exporter (e.g., `gotestsum --junitfile`).
- **Requested interface:**
  - Keep the refusal on numeric Go line-parity migration (accurate and safe).
  - Add an explicit optional statement-only changed-block advisory mode **or** document a stable, canonical `coverwhy-go-diff-contract` note explaining why Go `--diff` stays refused and recommending exact native `gotestsum` / `go test -coverprofile` invocation flags without hiding statement-vs-line semantics.
- **Acceptance criteria:**
  - Zero silent conflation of Go statements with line counts.
  - Clear CLI error message on `coverwhy base.out head.out --diff PATCH` pointing to the supported statement comparison command (`--by-package --explain`) and Go JUnit guidance.
- **Non-goal:** Do not approximate Go line coverage heuristically inside `coverwhy-migrate`.

---

## IR-4 · Source-Only Preview Graduation Roadmap (`pyproject.toml` & Package Manifest)

- **Affected module(s):** (`pyproject.toml`, `tests/platform_package_manifest.json`, `coverwhy_history.py`, `docs/history.html`)
- **Current state on `9d5c9333`:**
  - `pyproject.toml` lists 118 `py-modules` and 12 `project.scripts`; `tests/platform_package_manifest.json` lists 568 `files`.
  - Three new `fb2c6e37..9d5c9333` modules are **not** in either file (source-only previews):
    - `coverwhy_job_cohort.py` (also has **no CLI entrypoint** — Python API `compare(...)` only)
    - `coverwhy_run_window.py` (CLI present)
    - `coverwhy_scope_evidence.py` (CLI present)
  - `coverwhy_history.py` `FORMATS` remains `('go', 'coverage-py', 'lcov', 'cobertura')` (does not yet accept `gcov-json` or `jacoco-grouped`).
  - `docs/history.html` consumes v1 `trend` exports only, not `coverwhy-history-endpoint-comparison-v1` (from `coverwhy-history compare`).
- **Requested interface:** Publish a short graduation checklist/roadmap deciding for each preview module:
  1. Target `pyproject.toml` `py-modules` / `project.scripts` entry (and matching `tests/platform_package_manifest.json` entry), including whether `coverwhy_job_cohort.py` gains a read-only CLI wrapper.
  2. Whether `coverwhy-history` `FORMATS` will expand to `gcov-json` / `jacoco-grouped` (with strict format-family isolation).
  3. Whether `docs/history.html` will accept `coverwhy-history-endpoint-comparison-v1` or remain trend-only.
  4. Whether `coverwhy-history compare` should keep exit `0` for `missing_endpoint`/`ambiguous_time`/`reverse_time_order` (currently documented as a caller contract).
- **Acceptance criteria:** Installed wheel matches `tests/platform_package_manifest.json` cleanly once promoted, with zero unadvertised entrypoints.

---

## IR-5 · `pyenv` Shim UX in VS Code (`editor/coverwhy-vscode`)

- **Affected module(s):** (`editor/coverwhy-vscode/src/backend.js`)
- **Current state on `9d5c9333`:**
  - `editor/coverwhy-vscode/src/backend.js` lines 108–124 (`nativeInterpreter`) require ELF (`7f454c46`), Mach-O, or PE (`4d5a`) magic bytes unless `allowPosixScript` is `true` (used only for installed `cli` console scripts).
  - Source mode (`backend.js` line 195) calls `nativeInterpreter(python)` with `allowPosixScript = false`, so selecting a `pyenv` shim script (e.g., `.../pyenv/shims/python3.12`) fails with generic `backend_unavailable` and no actionable message.
  - Additionally, on hosts where multiple Python versions exist under `pyenv` (observed on Ubuntu 24.04 with `3.10.22` and `3.12.16` installed), invoking the `python3.10` shim fails unless activated via `pyenv local`/`global` even though `versions/3.10.22/bin/python3.10` works directly.
- **Requested interface:** Keep the security check refusing arbitrary shell wrappers in source mode, but detect common version-manager shim paths (e.g., `*/shims/python*` or `#!` script selected in `source` mode) and return a specific user-facing diagnostic showing the exact resolution command (`pyenv which python3` or `python -c "import sys; print(sys.executable)"`) rather than generic `backend_unavailable`.
- **Acceptance criteria:**
  - Arbitrary shell scripts remain rejected (security boundary preserved).
  - Selecting a `pyenv` shim surfaces an actionable hint pointing to the real interpreter binary.
  - Extension unit tests in `editor/coverwhy-vscode/test/` cover shim rejection with the clearer hint.

---

## IR-6 · Playwright `--suite-hostname-is-project` Scope Expansion

- **Affected module(s):** (`testhealth.py`, `coverwhy_test_analytics.py`, `coverwhy_run_window.py`)
- **Current state on `9d5c9333`:** `--suite-hostname-is-project` exists only on strict two-file `coverwhy-tests` and `testhealth.read_report(..., suite_hostname_is_project=...)` (see [`docs/test-health-playwright-projects.md`](test-health-playwright-projects.md)). It is not available in advisory `compare`, `history`, grouped `coverwhy_test_analytics`, or `coverwhy_run_window`.
- **Requested interface:** Support an explicit opt-in `suite_hostname_is_project` flag (default `False`) in grouped JUnit analytics and run-window manifests (per-shard or top-level declaration requiring matching mode across all runs), **or** keep it two-file-only and return an explicit error message steering users to `PLAYWRIGHT_JUNIT_INCLUDE_PROJECT_IN_TEST_NAME=1`.
- **Acceptance criteria:** Mixed identity modes across runs/shards are always refused (never silently merged); default behavior stays unchanged.

## Later candidate status (pinned `bfbd9bc`)

The original IRs are historical. At exact
`bfbd9bc473c2e19dbb4245abb25a07938da0cb69`:

- **IR-1:** The same eight underlying `coverwhy-ci` provider IDs are
  still present; the four requested IDs are not implied by local fixtures
  or generic portable CI wrappers.
- **IR-2:** Addressed for the distinct older-format advisory entry point:
  `coverwhy-gcov --format json-v1` now observes GCC 13 line instances and
  reported taken arcs. Strict v2 readers do not silently accept v1,
  and no strict v1 policy gate is established.
- **IR-3:** Go statements remain distinct from line counts. No Codecov
  numeric line-gate equivalence is inferred.
- **IR-4:** 21 console launchers, 130 Python modules and 580 manifest files
  are listed. Nine additional candidate launchers cover portfolios, JaCoCo
  group aliases and local PR review. The historic three source-only preview
  modules remain outside that package inventory. History accepts native
  `gcov-json` (v2 reported physical source lines) as well as its original
  formats; `jacoco-grouped` is not listed as a native history format here.
  History endpoint query exit zero remains distinct from a comparable delta.
- **IR-5:** The historical shim diagnostic is an IDE usability request;
  no actual VS Code GUI execution or additional interpreter resolution
  behavior is established by this document.
- **IR-6:** Partially addressed by explicit caller-declared
  suite-hostname-as-project support for project-scoped portfolio windows.
  That is not automatic host or cross-project identity verification.

These are pinned source/package observations, not evidence of publication,
hosted CI execution or production compatibility. Re-evaluate before
describing a later checkout; do not turn historic missing-feature assertions
into current tests.


### Subsequent native history update (pinned `d5aa484`)

At `d5aa4847840d9a2ccf7c8943e11b7d9823bd64a3`, the remaining grouped
JaCoCo history gap noted in the `bfbd9bc` snapshot above is addressed.
Explicit `jacoco-grouped` history records aggregate native reported lines
for group-qualified source members, with a scope bound to the declared alias
mapping and reported membership. This is a separate format/metric: do not
pool it with generic lines, Go statements or GCOV physical source lines.
Changed mappings or member sets require a new scope. No source identity,
independent execution, hosted compatibility, branch/method history or
grouped flag/portfolio support follows from this local observation.
See [local history](local-history.md) for the exact recording contract.
