# Non-GitHub CI Provider Integrations

> **No public registry, plugin directory, orb registry, Marketplace, Pipe, or GitLab CI/CD Catalog publication exists.** Every folder below is a self-contained, copy-pasteable integration candidate pinned to the published `coverwhy==0.8.0` wheel SHA-256.

## Pinned package source

| Field | Value |
| --- | --- |
| Package version | `coverwhy==0.8.0` |
| Wheel SHA-256 | `e9fa8fd8c50bc62f0ee829223977741e0d1ae0476a1bc7d386c21da51388c40b` |
| Install flags | `python3 -m pip install --disable-pip-version-check --only-binary=:all: --require-hashes --no-deps -r requirements.txt` |
| Cloud tokens / secrets | **None** (no `CODECOV_TOKEN`, no write tokens, no upload service) |
| Offline test override | `COVERWHY_BIN` (and optional `COVERWHY_TESTS_BIN`) skips `pip install` strictly for offline verification |

## Verification status matrix

All local checks in this branch were executed on Linux x86_64 with Python 3.12.16, GNU bash 5.2.21, Ruby 3.2.3 (`psych`), `yq`, Go 1.24.3, `coverage.py` 7.17.3, and `pytest` 9.2.0. Not installed in this sandbox: `pwsh`, `shellcheck`, `yamllint`, `actionlint`, `bats`, and hosted CI runners.

Local Git fixture CI rehearsal (`test_integrations_w7_rehearsal.py` + `test_integrations.py`: **27 ran, 26 passed, 1 skipped** for `pwsh`, 45.790s) rehearsed all 6 provider recipes inside real temporary local Git repositories with authentic `go test -coverprofile`, `coverage.py` JSON, and `pytest --junitxml` (including real failing pytest run), plus clearly labeled synthetic fixtures for LCOV, malformed XML/LCOV, and shard directories:

| Provider | Files | Source / Wheel SHA-256 | Test environment | Executed local steps | Result | Missing permissions / blockers | Native gate preservation | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| CircleCI | [`circleci/config.yml`](circleci/config.yml), [`circleci/README.md`](circleci/README.md) | `0.8.0` / `e9fa8fd8...8c40b` | Linux, Python 3.12.16, bash 5.2.21, Ruby psych, `yq` | `ruby-psych` & `yq` YAML checks; extracted embedded shell command passed `bash -n`, `test_integrations.py`, and W7 Git fixture rehearsal | Pass (local) | Orb Registry publication blocked at OAuth; no hosted run in this session | `.coverwhy-native-exit` / `NATIVE_EXIT_CODE` preserved under `when: always`; `OUT_DIR` validated before `write_status`; symlinked/unsafe/`"1 2"` exit file fails closed (`2`) | `locally_rehearsed` / `syntax_validated` (not hosted-reverified here) |
| Buildkite | [`buildkite/plugin.yml`](buildkite/plugin.yml), [`buildkite/hooks/post-command`](buildkite/hooks/post-command), [`buildkite/README.md`](buildkite/README.md) | `0.8.0` / `e9fa8fd8...8c40b` | Linux, Python 3.12.16, bash 5.2.21, Ruby psych, `yq` | `ruby-psych` & `yq` YAML checks; `bash -n` + executable bit + `test_integrations.py` + W7 Git fixture rehearsal (incl. multiline env-spoofing regression) | Pass (local) | Not published to Plugin Directory; no Buildkite agent; no `bats`/`shellcheck` | `BUILDKITE_COMMAND_EXIT_STATUS` preserved on all exit paths; `compgen -e` prevents multiline env spoofing | `locally_rehearsed` / `syntax_validated` |
| GitLab CI | [`gitlab/templates/coverwhy/template.yml`](gitlab/templates/coverwhy/template.yml), [`gitlab/scripts/run-coverwhy.sh`](gitlab/scripts/run-coverwhy.sh), [`gitlab/README.md`](gitlab/README.md) | `0.8.0` / `e9fa8fd8...8c40b` | Linux, Python 3.12.16, bash 5.2.21, Ruby psych, `yq` | Multi-doc YAML (`YAML.load_stream`, `yq -s .`); `bash -n` + executable bit + `test_integrations.py` + W7 Git fixture rehearsal | Pass (local) | **Not published on GitLab CI/CD Catalog**; no `glab ci lint` or GitLab Runner | `.coverwhy-native-exit` / `NATIVE_EXIT_CODE` preserved under `when: always`; symlinked/unsafe/`"1 2"` exit file fails closed (`2`) | `locally_rehearsed` / `syntax_validated` |
| Jenkins | [`jenkins/Jenkinsfile`](jenkins/Jenkinsfile), [`jenkins/scripts/run-coverwhy.sh`](jenkins/scripts/run-coverwhy.sh), [`jenkins/scripts/run-coverwhy.ps1`](jenkins/scripts/run-coverwhy.ps1), [`jenkins/README.md`](jenkins/README.md) | `0.8.0` / `e9fa8fd8...8c40b` | Linux, Python 3.12.16, bash 5.2.21 (no `pwsh`) | Structural `Jenkinsfile` & `.ps1` checks; `run-coverwhy.sh` passed `bash -n`, `test_integrations.py`, and W7 Git fixture rehearsal | Pass (`.sh` local); `.ps1` static only | No Jenkins controller/plugin; `pwsh` unavailable for runtime `.ps1` execution | `currentBuild.result` saved/restored in `post { always {} }`; `NATIVE_EXIT_CODE` preserved | `.sh`: `locally_rehearsed`; `Jenkinsfile`: `syntax_validated`; `.ps1`: `untested` (runtime) |
| Azure DevOps | [`azure-devops/azure-pipelines-template.yml`](azure-devops/azure-pipelines-template.yml), [`azure-devops/scripts/run-coverwhy.sh`](azure-devops/scripts/run-coverwhy.sh), [`azure-devops/README.md`](azure-devops/README.md) | `0.8.0` / `e9fa8fd8...8c40b` | Linux, Python 3.12.16, bash 5.2.21, Ruby psych, `yq` | `ruby-psych` & `yq` YAML checks; `bash -n` + executable bit + `test_integrations.py` + W7 Git fixture rehearsal | Pass (local) | Not published to Marketplace; no Azure Pipelines hosted validation | Separate advisory summary (`condition: always()`) & strict gate; native exit preserved; symlinked/unsafe/`"1 2"` exit file fails closed (`2`) | `locally_rehearsed` / `syntax_validated` |
| Bitbucket Pipelines | [`bitbucket/bitbucket-pipelines.yml`](bitbucket/bitbucket-pipelines.yml), [`bitbucket/scripts/run-coverwhy.sh`](bitbucket/scripts/run-coverwhy.sh), [`bitbucket/README.md`](bitbucket/README.md) | `0.8.0` / `e9fa8fd8...8c40b` | Linux, Python 3.12.16, bash 5.2.21, Ruby psych, `yq` | `YAML.safe_load(..., aliases: true)` & `yq` checks; `bash -n` + executable bit + `test_integrations.py` + W7 Git fixture rehearsal | Pass (local) | Not published as a Bitbucket Pipe; no hosted Bitbucket validation | `after-script` receives `BITBUCKET_EXIT_CODE`; empty `NATIVE_EXIT_CODE=""` no longer masks `BITBUCKET_EXIT_CODE`; strict mode belongs in `script:` | `locally_rehearsed` / `syntax_validated` |

### W7 rehearsal findings & honest limitations

Defects discovered and fixed during local Git fixture rehearsal (each backed by a failing-before regression test in `test_integrations_w7_rehearsal.py`):

- **CircleCI traversal write on invalid native exit:** `OUT_DIR` is now validated before writing `status.json` when `NATIVE_EXIT_CODE` is invalid.
- **Buildkite multiline env-var spoofing:** replaced `env` line-splitting with `compgen -e BUILDKITE_PLUGIN_COVERWHY_` so unrelated multiline env vars cannot inject or trigger option errors.
- **`NATIVE_EXIT_FILE` fail-closed handling & empty overrides:** symlinked, traversal, bad-character, or non-regular `NATIVE_EXIT_FILE` values now exit `2` (`invalid_input`) instead of silently defaulting to `0`; only leading/trailing ASCII whitespace is trimmed so `"1 2"` fails instead of becoming exit `12`; empty `NATIVE_EXIT_CODE=""` no longer masks `BITBUCKET_EXIT_CODE` / `NATIVE_EXIT_FILE`.
- **Subshell-dropped `status.json["errors"]`:** `check_artifact` now writes `RESOLVED_PATH` directly instead of running inside `$(...)`, so missing/empty/invalid artifact messages persist into `status.json["errors"]` across all 6 providers.
- **Empty artifact directories:** `check_artifact` now rejects directories containing no regular files as `missing_artifact` (exit `2`), closing a gap where `coverwhy --format lcov` exited `0` with `"profiles": {}` on an empty baseline directory.

Known local/upstream limitations observed honestly (not modified in this branch):

- No hosted CI runs were executed for any of the 6 providers; YAML/shell checks used `ruby-psych`, `yq`, and `bash -n` (no `shellcheck`, `yamllint`, `actionlint`, `bats`, or `pwsh`).
- `jenkins/scripts/run-coverwhy.ps1` is static-only without `pwsh`: note `Out-File -Encoding utf8` writes UTF-8 with BOM on Windows PowerShell 5.1 (not PowerShell 7+), and `ReparsePoint` checks inspect the leaf path only.
- `check_artifact` rejects leaf symlinks (not parent directory symlinks, to avoid false positives on symlinked OS temp dirs).
- `coverwhy-tests --comparable --fail-on-regression` rejects directory inputs (exit `2`, `junit_error`) even though `coverwhy-tests compare` supports JUnit shard directories and flags missing/duplicate test cautions.
- `coverwhy.py` prints full `argparse` usage text on stderr for malformed LCOV and mixed formats (exit `2`; no Python traceback, workflow-command leak, or secret leak observed).
- `CODECOV_TOKEN`, `GITHUB_TOKEN`, and `CI_JOB_TOKEN` canary values were not leaked into stdout, stderr, or any file in `CW_OUT_DIR`.


### Fresh diagnostic outputs for every run or retry

The six shell-provider rehearsals reserve a fresh output directory before writing diagnostic artifacts. A pre-existing diagnostic artifact, unsafe output path, or existing claim is refused rather than removed or overwritten. Use a new per-run/per-attempt directory; on refusal the fixed `coverwhy-provider-output-refusal-v1` stderr receipt records `status_json_written: false` and the effective exit code, so **do not upload an old `status.json` or output directory as current-run evidence**. A malformed native exit indicator can produce an `invalid_input` status only after a valid output path has been safely reserved. A known nonzero native exit retains precedence. These are local shell behaviors, not a claim that a hosted provider has been exercised. The existing PowerShell example is outside this new shell-only verification.

## Shared provider integration contract

Every self-contained provider script obeys the exact same contract so behavior stays consistent across CI platforms:

### Inputs

| Environment variable | Buildkite equivalent | Values / default | Notes |
| --- | --- | --- | --- |
| `CW_REPORT_KIND` | `BUILDKITE_PLUGIN_COVERWHY_REPORT_KIND` | `coverage` (default), `junit`, `both` | Anything else exits `2` |
| `CW_BASE_REPORT` | `BUILDKITE_PLUGIN_COVERWHY_BASE_REPORT` | path | Required for `coverage` / `both`; missing exits `2` |
| `CW_HEAD_REPORT` | `BUILDKITE_PLUGIN_COVERWHY_HEAD_REPORT` | path | Required for `coverage` / `both`; missing exits `2` |
| `CW_JUNIT_BASE` | `BUILDKITE_PLUGIN_COVERWHY_JUNIT_BASE` | path / dir | Required for `junit` / `both`; missing exits `2` |
| `CW_JUNIT_HEAD` | `BUILDKITE_PLUGIN_COVERWHY_JUNIT_HEAD` | path / dir | Required for `junit` / `both`; missing exits `2` |
| `CW_FORMAT` | `BUILDKITE_PLUGIN_COVERWHY_FORMAT` | `auto` (default), `go`, `coverage-py`, `lcov`, `cobertura`, `jacoco`, `clover` | Passed to `coverwhy --format` |
| `CW_MODE` | `BUILDKITE_PLUGIN_COVERWHY_MODE` | `advisory` (default), `strict` | Anything else exits `2` |
| `CW_STRICT_SCOPE` | `BUILDKITE_PLUGIN_COVERWHY_STRICT_SCOPE` | `false` (default), `true` | Passes `--strict-scope` |
| `CW_MIN_COVERAGE` | `BUILDKITE_PLUGIN_COVERWHY_MIN_COVERAGE` | decimal string | Passes `--min-coverage` |
| `CW_MAX_DROP_PP` | `BUILDKITE_PLUGIN_COVERWHY_MAX_DROP_PP` | decimal string | Passes `--max-drop-pp` |
| `CW_FAIL_ON_TEST_REGRESSION` | `BUILDKITE_PLUGIN_COVERWHY_FAIL_ON_TEST_REGRESSION` | `false` (default), `true` | Opt-in `coverwhy-tests --comparable --fail-on-regression` |
| `CW_OUT_DIR` | `BUILDKITE_PLUGIN_COVERWHY_OUT_DIR` | `coverwhy-artifacts` | Validated path, no traversal or leading `-` |
| `NATIVE_EXIT_CODE` | `BUILDKITE_COMMAND_EXIT_STATUS` (or `BITBUCKET_EXIT_CODE`) | unsigned integer | Clamped to `1` if `> 255` to avoid POSIX wraparound |

### Exit-code precedence

1. **Native test failure preserved first:** If `native_exit_code != 0`, exit with `native_exit_code` (clamped to `1` if `> 255`). A passing coverage run never masks a failed test suite.
2. **Hard input / artifact errors (exit `2`):** Invalid config, traversal/symlink/backslash/drive paths, unknown Buildkite plugin options, missing or empty required artifacts, or tool exit `>= 2` always exit `2` in **both** `advisory` and `strict` mode.
3. **Strict policy failures (exit `1`):** In `strict` mode, exit `1` when `coverwhy` or opt-in `coverwhy-tests` exits non-zero.
4. **Advisory completion (exit `0`):** In `advisory` mode, exit `0` once diagnostics are generated, even if coverage dropped or a threshold failed.

### Artifacts written to `CW_OUT_DIR`

- `status.json` — schema `coverwhy-provider-status-v1` (deterministic sorted-key ASCII JSON recording provider, pinned version/SHA-256, exit codes, `diagnostic_status`, `effective_exit_code`, `baseline_ref`, and `errors`).
- `coverage.json`, `coverage.stderr.txt` — coverage comparison only (never mixed with JUnit).
- `junit.md`, `junit.json`, `junit.stderr.txt`, optional `junit-gate.txt` — JUnit diagnostics only (never mixed with coverage).

### Security rules

- No `eval`, no `Invoke-Expression`, no TLS verification overrides, and no upload tokens.
- All file paths are validated against traversal (`..`), backslashes, Windows drive letters, newlines/CR, and symlinks, resolved to absolute paths, and passed to `coverwhy` / `coverwhy-tests` after `--`.
- Buildkite additionally rejects unknown `BUILDKITE_PLUGIN_COVERWHY_*` keys, empty explicit values, and leading `-` option-like plugin path inputs.
