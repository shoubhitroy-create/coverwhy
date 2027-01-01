# Hardened GitHub Actions Workflow Examples

These templates provide security-hardened, copyable `pull_request` workflows for CoverWhy.
They sit alongside the existing `examples/*.yml` templates (left untouched for backward compatibility, including `examples/python-matrix-combine.yml`).

## Security Model

The stable Action recipes use these safeguards; candidate source testing is
separate:

1. **`pull_request` trigger only** — never `pull_request_target`, so untrusted fork code never runs with write tokens or repository secrets.
2. **Least-privilege permissions** — `permissions: { contents: read }` only; no `write-all`, no `contents: write`, no `pull-requests: write`.
3. **Zero secrets on PRs** — runs entirely with read-only checkout (`persist-credentials: false`).
4. **Full 40-character commit SHA pinning** — every `uses:` reference reuses real pinned commit SHAs verified in this repository (no `@main` or floating `@v*` tags).
5. **No expression interpolation inside `run:` blocks** — GitHub context values are passed through `env:` when needed.
6. **Pinned CoverWhy version** — release workflows pin `shoubhitroy-create/coverwhy@7c06e37141d3890e4bc4a6b336314a750ff4a35e` (`v0.8.0`). Where `pip install` is used in a consumer workflow, pin `coverwhy==0.8.0` and use `--require-hashes` with wheel SHA-256 digests generated from the official PyPI release metadata (e.g., `pip hash` / lockfile). Do **not** install unpinned `coverwhy`.
7. **Attempt artifact upload and preserve native test failures** — test runs capture `TEST_EXIT` without aborting before artifact upload and summary generation (`if: always()`), then propagate `TEST_EXIT` so a passing coverage summary **never** turns a failed test job green. The stable PR recipes measure both revisions explicitly: after preserving any native test failure, they fail with exit `2` if either required coverage export failed, was skipped, or its report is missing or empty. Advisory means no coverage threshold is enforced; it does not mean a missing comparison is a success. A nonempty report alone does not establish report completeness or confirm artifact upload/retention.

## Stable Release vs Candidate/Source Testing

- **Recipes targeting the stable `v0.8.0` Action** (`python.yml`, `javascript.yml`, `go.yml`, `jvm.yml`, `dotnet.yml`, `cpp.yml`):
  - Use the published `v0.8.0` Action commit SHA (`7c06e37141d3890e4bc4a6b336314a750ff4a35e`).
  - Propagate the native test command's exit code in a final `if: always()` shell step because `v0.8.0` predates the `mode`, `native-test-status`, and `native-exit-code` inputs added on this branch. If you adapt the report paths, update the CoverWhy inputs and the final required-coverage file checks together. Optional JUnit reports are not made mandatory by these checks.
  - These private candidate recipe edits were checked using local final-shell-step controls, not a hosted workflow run; the Action version is published, the recipe edits are not part of that published release.
- **Candidate/source testing workflow** (`candidate-source-test.yml`):
  - Explicitly separated from the stable `v0.8.0` workflows.
  - Invokes `python3 -I summary.py` directly from the checked-out CoverWhy source to test the hardened `COVER_MODE`, `COVER_NATIVE_TEST_STATUS`, and `COVER_NATIVE_EXIT_CODE` contract and new outputs (`tests_read_failed`, `native_failed`, `effective_mode`, `diagnostic_status`).

## Supported Coverage Formats

CoverWhy's core Action (`action.yml`) supports exactly these `format` values:

| Workflow | Format | Report file | JUnit / Test diagnostic notes |
| --- | --- | --- | --- |
| `python.yml` | `coverage-py` | `coverage.json` | Native pytest `--junitxml=junit.xml` |
| `javascript.yml` | `lcov` | `coverage/lcov.info` | Runner-emitted `junit.xml` |
| `go.yml` | `go` | `coverage.out` | Optional JUnit XML if your repo already installs a converter (e.g., `gotestsum`) |
| `jvm.yml` | `cobertura` | `coverage.xml` | **Only Cobertura XML is supported by `action.yml`.** Raw JaCoCo XML is not accepted directly; convert JaCoCo XML to Cobertura XML first if using JaCoCo. |
| `dotnet.yml` | `cobertura` | `coverage.cobertura.xml` | `dotnet test --collect:"XPlat Code Coverage"` produces Cobertura XML. JUnit diagnostics require JUnit XML (not raw `.trx`). |
| `cpp.yml` | `lcov` | `coverage.info` | `ctest --output-junit junit.xml` produces JUnit XML natively (CTest >= 3.21). |

## Toolchain Setup Actions

Only commit SHAs already present and verified in this repository are used in these templates (`actions/checkout`, `actions/setup-python`, `actions/setup-go`, `actions/upload-artifact`, `actions/download-artifact`, `shoubhitroy-create/coverwhy`).
For Node.js, Java, and .NET workflows, the templates run the runner's preinstalled toolchain; if your repository requires a specific runtime version, add the corresponding `setup-*` action pinned to a verified 40-character commit SHA.
