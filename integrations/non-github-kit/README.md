# Non-GitHub CI Integration Kit (W16)

> **No hosted CI runner, plugin registry, or marketplace publication is claimed.** All four integrations in this kit (`woodpecker`, `drone`, `concourse`, `tekton`) are self-contained, local-first, offline-capable templates using zero upload tokens.

## Validation labels

| Label | Meaning |
| --- | --- |
| `local_mock_runner` | Executed Stage 1 (real native test/coverage tools) -> Stage 2 (`run-coverwhy.sh` + `coverwhy_ci.py` / `coverwhy.py`) inside isolated temporary directories via `run_mock_ci.py`. |
| `static_yaml_validated` | Parsed and checked with both `ruby -ryaml` (`Psych`) and `yq`. Provider-specific CLIs (`woodpecker-cli`, `drone`, `fly`, `tkn`, `actionlint`) are not installed in this sandbox. |
| `hosted_unverified` | Not executed on hosted Woodpecker, Drone, Concourse, or Tekton servers. |

## Pinned `coverwhy==0.8.0` vs private W16 source invocation

- **Published `coverwhy==0.8.0` (default when no offline override is set):**
  - Wheel SHA-256: `e9fa8fd8c50bc62f0ee829223977741e0d1ae0476a1bc7d386c21da51388c40b`
  - Install command used by `run-coverwhy.sh` / `run-coverwhy.ps1`:
    ```bash
    python3 -m pip install --disable-pip-version-check --only-binary=:all: --require-hashes --no-deps -r requirements.txt
    ```
  - Runs `coverwhy-ci` (when `CW_ENGINE=ci`, default); the POSIX Bash wrapper also supports `coverwhy` + `coverwhy-tests` (when `CW_ENGINE=direct`).
- **Private W16 offline source invocation:**
  - Set `COVERWHY_REPO_ROOT=/path/to/coverwhy` to invoke `coverwhy.py`, `coverwhy_ci.py`, and `testhealth.py` directly with zero pip downloads.
  - Alternatively set `COVERWHY_BIN` (and optional `COVERWHY_CI_BIN`, `COVERWHY_TESTS_BIN`).

## Files in this kit

- [`run-coverwhy.sh`](run-coverwhy.sh) — Shared Bash wrapper with atomic single-use output reservation, fail-closed `NATIVE_EXIT_FILE`, `CW_WORKDIR` support, `CW_JOB_SKIPPED` handling, cross-platform path validation, and `--normalize-separators` forwarding.
- [`run-coverwhy.ps1`](run-coverwhy.ps1) — PowerShell counterpart (UTF-8 without BOM, `Set-StrictMode -Version Latest`, atomic claim directory, reparse-point refusal). **Static-only on Linux** where `pwsh` is unavailable. Native Windows verification targets the PowerShell CI engine with explicit `COVERWHY_PYTHON`, native absolute paths, JUnit and coverage artifacts, strict/advisory thresholds, and native exit precedence.
- [`go_test_to_junit.py`](go_test_to_junit.py) — Stdlib-only converter turning authentic `go test -json` event streams into JUnit XML. Repeated test executions (such as `-count=2`) retain every reported outcome under the original test identity; duplicate identities do not establish which occurrence to compare between runs. Outputs are scoped to their reported occurrence, and missing elapsed times are omitted (not reported as zero).
- [`run_mock_ci.py`](run_mock_ci.py) — POSIX local mock runner executing Stage 1 -> Stage 2 across all 4 CI systems and exporting structured JSON receipts. Requires both Ruby Psych and `yq`; the native Windows tests separately parse all eight YAML files with PyYAML (syntax only, not dual-validator or hosted-provider validation).

## Exit-code precedence & atomic output reservation

1. **Known nonzero native exit code wins** (`NATIVE_EXIT_CODE` or `NATIVE_EXIT_FILE`, clamped to `1` if `> 255`). A passing coverage run never masks failed native tests.
2. **Hard input / artifact / safety errors exit `2`** in both `advisory` and `strict` mode: missing/empty reports, empty directories, symlinks, `..` traversal, Windows backslashes/drive letters in CLI file paths, invalid config, malformed `NATIVE_EXIT_FILE`, skipped required upstream jobs (`CW_JOB_SKIPPED=true`), or tool exit `>= 2`.
3. **Output directories are strictly single-use.** `run-coverwhy.sh` checks known diagnostic files and atomically claims `OUT_DIR/.coverwhy-output-claimed` with `mkdir`. On collision or unsafe path it emits a `coverwhy-provider-output-refusal-v1` JSON receipt to stderr with `status_json_written: false` and leaves existing artifacts untouched.
4. **POSIX wrapper separator handling:** CLI file path inputs containing backslashes (`\`) or Windows drive prefixes (`C:`) are rejected fail-closed by Bash. Use the PowerShell CI wrapper for native Windows paths. Windows-style separators *inside* coverage reports are normalized when `CW_NORMALIZE_SEPARATORS=true` (forwarded as `--normalize-separators`).
5. **Explicit local baselines only:** Every integration requires an explicit local baseline report or `coverwhy-ci-manifest-v1` file (`CW_BASELINE_KIND=explicit-user`). No hosted API or upload token is assumed.

## Local usage

```bash
python3 integrations/non-github-kit/run_mock_ci.py --provider all --mode strict
python3 -m unittest test_w16_non_github_ci -v
```
