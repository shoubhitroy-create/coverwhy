# W16 Local Development Kit

This guide documents [`examples/w16-dev-kit/`](../examples/w16-dev-kit/README.md),
a reproducible, zero-download, multi-language onboarding kit that generates real
native baseline/head coverage and test-result pairs into a fresh output directory.

> **Scope note:** This kit is purely local and offline. It does not require a
> hosted account, upload token, network access, or global package installs. It
> complements [`examples/workspace-kits/`](../examples/workspace-kits/README.md)
> (static saved snapshots) and
> [`examples/quickstart-python-ci/`](../examples/quickstart-python-ci/README.md)
> (single-language Python saved quickstart).

## 1. Safety & reproducibility guarantees

- **No overwrites:** `--out-dir` must not exist (empty or non-empty). Symlink
  output targets, symlink parent directories, and destinations inside
  `examples/w16-dev-kit/` are refused with exit `2`.
- **Clean source tree:** Every native test runner executes inside a fresh
  ephemeral temporary directory. No `.coverage`, `__pycache__`, `junit.xml`, or
  `coverage.out` files are written into the kit directory.
- **Offline enforcement:** Subprocesses run with `PYTHONDONTWRITEBYTECODE=1`,
  `PIP_NO_INDEX=1`, `GOPROXY=off`, `GOSUMDB=off`, and `GOTELEMETRY=off`.
- **Integrity manifest:** Every generated file is recorded in `MANIFEST.json`
  with POSIX relative path, byte length, and SHA-256 digest. Re-verify anytime
  with `--verify <out-dir>`.
- **Path & secret hygiene:** `pytest` JUnit `hostname` attributes are redacted
  to `redacted-local` and any ephemeral sandbox root paths inside failure/skip
  tracebacks are replaced with XML-safe `redacted-sandbox` tokens (recorded in
  `sanitized_fields`). Generation fails closed if `Path.home()` or secret-like
  tokens appear in any artifact.
- **Semantic determinism:** Coverage counts, measured denominators, file sets,
  test outcomes, and native exit codes are identical across runs on the same
  toolchain. Raw file SHA-256 digests differ across runs only where native tools
  embed wall-clock timestamps or execution durations.

## 2. One-command generation & verification

### POSIX (`run_pair.sh`)

```sh
./examples/w16-dev-kit/run_pair.sh --out-dir /tmp/my-w16-pair --language all --scenario all --json
./examples/w16-dev-kit/run_pair.sh --verify /tmp/my-w16-pair --json
```

### PowerShell (`run_pair.ps1`)

Does **not** assume `bash` on Windows:

```powershell
.\examples\w16-dev-kit\run_pair.ps1 -OutDir C:\temp\my-w16-pair -Language all -Scenario all -Json
.\examples\w16-dev-kit\run_pair.ps1 -Verify C:\temp\my-w16-pair -Json
```

> **Honest verification note:** `pwsh` is unavailable on the Linux authoring
> host. `run_pair.ps1` has been checked statically (syntax structure, parameter
> parity, strict mode, error handling, no `bash` dependency) and has not been
> executed under PowerShell 7+ or Windows yet.

### Direct Python 3.9+ entrypoint (`produce.py`, stdlib only)

```sh
python3 examples/w16-dev-kit/produce.py \
  --out-dir /tmp/my-w16-single \
  --language node \
  --scenario changed_lines \
  --json
```

Optional overrides for testing or custom toolchains: `--coverwhy-root`,
`--python-bin`, `--coverage-bin`, `--pytest-bin`, `--node-bin`, `--go-bin`.

## 3. Language & offline availability matrix

| Language | Status | Pinned version observed | Native artifacts | Limitations |
| --- | --- | --- | --- | --- |
| Python | `available_offline` | Python `3.12.16`, `coverage.py 7.17.3`, `pytest 9.2.0` | `coverage.json`, `coverage.xml` (Cobertura), `junit.xml` | Automatically bridges separate `pipx` venvs for `coverage` and `pytest` via `PYTHONPATH`. |
| JS/TS (Node) | `available_offline` | `node v22.23.5` | `lcov.info`, `junit.xml` | Uses built-in `--test --experimental-test-coverage` with `--test-reporter=lcov` and `--test-reporter=junit`. `--diff` requires paired `base head --source-root`. |
| Go | `available_offline` | `go1.24.3` | `coverage.out`, `go-test.json` | Native `go test` does not emit JUnit XML (`unavailable_native_without_third_party`). `coverwhy --diff` refuses statement-level Go coverprofiles with exit `2`. |
| Java | `unavailable_offline_coverage_tool` | OpenJDK `21.0.13.0.3` | None (refuses exit `3`) | No cached `jacocoagent.jar`/`jacococli.jar` or JUnit jars; Gradle's `gradle-jacoco-8.8.jar` is only a plugin wrapper. |
| .NET | `unavailable_offline_coverage_tool` | .NET SDK `10.0.115` / `8.0.134` | None (refuses exit `3`) | No offline NuGet cache (`Microsoft.NET.Test.Sdk`, `xunit`/`nunit`, `coverlet`); `dotnet build --no-restore` fails with `NETSDK1004`. |

## 4. Published `coverwhy==0.8.0` vs private W16 preview commands

Always distinguish commands available in the **published PyPI release
`coverwhy==0.8.0`** from commands that exist **only in this private W16 source
tree**.

| Surface | Published `coverwhy==0.8.0` | Private W16 source-only preview |
| --- | --- | --- |
| Core coverage diff | `coverwhy` (`--format`, `--strict-scope`, `--diff`, `--source-root`, `--min-changed-coverage`, `--max-drop-pp`, `--explain`, `--tests`, `--json`) | Additional flags: `--component`, `--indirect-coverage`, `--max-indirect-loss`, `--base-report-root` |
| JUnit test-health | `coverwhy-tests` (`--comparable`, `--fail-on-regression`, `--fail-on-skip`, `--json`) | Additional flag: `--fail-on-missing` |
| Baseline manifests | `coverwhy-baseline` (`config-hash`, `create`, `verify`, `fetch-artifact`) | Additional flags: `--baseline-kind`, `--expected-baseline-kind` |
| Portable CI / policy / history | Not in `0.8.0` | `coverwhy-ci`, `coverwhy-check`, `coverwhy-history`, `coverwhy-gcov`, `coverwhy-migrate` |

When running from a source checkout, substitute:

- `coverwhy` → `python3 coverwhy.py`
- `coverwhy-tests` → `python3 testhealth.py`
- `coverwhy-baseline` → `python3 baseline.py`
- `coverwhy-ci` → `python3 coverwhy_ci.py`

## 5. Scenario matrix (verified from fresh temp dir)

Run these commands with working directory set to the generated `<out-dir>`:

### `missing_scope`
- **Python:** `10/13 (76.92%) -> 7/7 (100.00%)` executable lines (`ledger.py` dropped).
  - Published `0.8.0`: `coverwhy missing_scope/python/base/coverage.json missing_scope/python/head/coverage.json --format coverage-py --strict-scope --explain` → exit `1`
  - Private W16: `coverwhy-ci --coverage-base missing_scope/python/base/coverage.json --coverage-head missing_scope/python/head/coverage.json --strict-scope --mode strict` → exit `1`
- **Node:** `15/19 -> 10/10 (100.00%)` lines (`ledger.js` dropped) → `--strict-scope` exit `1`
- **Go:** `8/11 -> 6/6 (100.00%)` statements (`ledger.go` dropped) → `--strict-scope` exit `1`

### `changed_lines`
- **Python:** real `change.patch` adding 6 executable lines and 2 blank lines above `apply_cap`. Use the retained `head-src` to verify which additions are non-code; without matching source, the strict threshold may leave them unmapped.
  - `head-pass`: `coverwhy changed_lines/python/base/coverage.json changed_lines/python/head-pass/coverage.json --format coverage-py --diff changed_lines/python/change.patch --source-root changed_lines/python/head-src --min-changed-coverage 100` → exit `0`
  - `head-fail`: same command with `head-fail` (`4/6 = 66.67%`) → exit `1`
- **Node:** real `change.patch` adding 10 lines in `applyCap` (requires paired reports + `--source-root`).
  - `head-pass` → exit `0`
  - `head-fail` (`6/10 = 60.00%`) → exit `1`
- **Go:** real `change.patch` generated, `head-pass` (`11/11`) and `head-fail` (`9/11`) recorded natively; `coverwhy --format go --diff ...` explicitly refuses with exit `2` because Go coverprofiles measure statements rather than lines.

### `test_skip_failure`
- All three runnable languages keep `100.00%` coverage while introducing a real
  discount regression (`amount + discount`) and one real skipped test; native
  exit code is `1`.
- **Published `0.8.0` (`python`, `node`):** `coverwhy-tests test_skip_failure/<lang>/base/junit.xml test_skip_failure/<lang>/head/junit.xml --comparable --fail-on-regression` → exit `1`.
- **Private W16 (`python`, `node`, `go`):** `coverwhy-ci ... --mode strict --native-exit-code 1 --native-test-status failed --min-coverage 80` → exit `1` (`native_failed`).

### `absent_shard`
- `expected_shards.json` declares `shard-billing` and `shard-ledger`; head only
  contains `shard-billing` (never zero-filled).
- **Published `0.8.0`:** `coverwhy absent_shard/<lang>/base/shards absent_shard/<lang>/head/shards --format <fmt> --strict-scope` → exit `1`.
- **Private W16:** `coverwhy-ci --base absent_shard/<lang>/base/shards --head absent_shard/<lang>/head/shards --expect <shard-b> --expect <shard-l> --mode strict` → exit `2` (`missing_artifact`).

### `baseline_update`
- Creates real `baseline.py` manifests for `baseline-previous` (commit `1111...`,
  `previous-successful-run`) and `baseline-promoted` (commit `2222...`,
  `base-tip`).
- **Published `0.8.0`:** verifying stale manifest against expected commit
  `2222...` exits `1` (`commit SHA mismatch`); verifying promoted manifest exits
  `0`.
- **Private W16:** adds `--expected-baseline-kind base-tip` (verified on Python).

### `safe_comparison`
- Identical file/module scope across base and head, with full `ledger` test
  coverage added and all tests passing.
- **Published `0.8.0`:** `coverwhy ... --strict-scope --max-drop-pp 0 --explain`
  exits `0` with `Diagnosis [better]`.

## 6. Verification suite

Run from the repository root:

```sh
python3 -m unittest test_w16_dev_kit -v
ruff check --select=F,B,W examples/w16-dev-kit/produce.py test_w16_dev_kit.py
bash -n examples/w16-dev-kit/run_pair.sh
```
