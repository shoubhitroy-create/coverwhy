# CoverWhy W16 Local Development Kit

A minimal, self-contained, offline, multi-language kit that produces real native
baseline/head coverage and test-result pairs into a **new** output directory with
one command.

This kit **complements** rather than replaces existing examples:

- [`examples/workspace-kits/`](../workspace-kits/README.md) holds static, saved
  snapshots for `python -m coverwhy_workspace scan|pair`.
- [`examples/quickstart-python-ci/`](../quickstart-python-ci/README.md) is a
  single-language Python (`pricing.py` / `shipping.py`) quickstart with saved
  reports.
- **`examples/w16-dev-kit/`** generates fresh native reports on demand across
  Python, Node.js 22, and Go 1.24 for six diagnostic scenarios, recording exact
  SHA-256 digests in `MANIFEST.json` with zero network downloads and zero writes
  into the kit source tree.

See [`docs/w16-local-dev-kit.md`](../../docs/w16-local-dev-kit.md) for the full
scenario matrix, safety rules, and `published 0.8.0` vs `private W16 preview`
command split.

## Quick start (one command)

POSIX (`bash`):

```sh
./examples/w16-dev-kit/run_pair.sh --out-dir /path/to/new-devkit-output --language all --scenario all --json
./examples/w16-dev-kit/run_pair.sh --verify /path/to/new-devkit-output --json
```

PowerShell (Windows / PowerShell 7+; **static-only on Linux** — `pwsh` is not
installed on the authoring host):

```powershell
.\examples\w16-dev-kit\run_pair.ps1 -OutDir C:\temp\new-devkit-output -Language all -Scenario all -Json
.\examples\w16-dev-kit\run_pair.ps1 -Verify C:\temp\new-devkit-output -Json
```

Cross-platform Python 3.9+ (stdlib only):

```sh
python3 examples/w16-dev-kit/produce.py --out-dir /path/to/new-devkit-output --language python --scenario missing_scope
```

The output directory **must not already exist** and must not be inside
`examples/w16-dev-kit/`. Symlink output paths and symlink parents are refused.

## Pinned environment & offline availability

See [`TOOL_VERSIONS.json`](TOOL_VERSIONS.json) for machine-readable details.

| Language | Offline status | Runner & emitted reports | Notes |
| --- | --- | --- | --- |
| `python` | `available_offline` | `coverage.py 7.17.3` (`coverage.json`, `coverage.xml`) + `pytest 9.2.0` (`junit.xml`) | Handles separate `pipx` venvs with zero installs |
| `node` | `available_offline` | `node v22.23.5 --test --experimental-test-coverage` (`lcov.info`, `junit.xml`) | Built-in test runner & V8 coverage, zero npm packages |
| `go` | `available_offline` | `go1.24.3 test -count=1 -coverprofile=coverage.out -json` (`coverage.out`, `go-test.json`) | `GOPROXY=off GOSUMDB=off`; native JUnit XML unavailable without third-party tools; `coverwhy --diff` refuses statement-level Go coverprofiles (exit `2`) |
| `java` | `unavailable_offline_coverage_tool` | OpenJDK 21 present; no JaCoCo agent/CLI or JUnit jars cached | Refuses with exit `3`; never fabricates reports |
| `dotnet` | `unavailable_offline_coverage_tool` | .NET SDK 10.0.115 / 8.0.134 present; no NuGet/coverlet/test cache | Refuses with exit `3`; never fabricates reports |

## Scenarios

| Scenario | What it proves |
| --- | --- |
| `missing_scope` | Dropping `ledger` makes headline % jump to `100.00%` while covered lines/statements drop; `--strict-scope` exits `1`. |
| `changed_lines` | Real `git diff --no-index` unified patch adding `apply_cap`/`applyCap`; Python and Node pass (`exit 0`) on full coverage and fail (`exit 1`) on missed branches; Go explicitly refuses `--diff` (`exit 2`). |
| `test_skip_failure` | Introduces a real discount bug (`amount + discount`) plus a real skipped test while keeping `100.00%` coverage; preserves native exit `1`. |
| `absent_shard` | Explicit expected inventory (`expected_shards.json`) with `shard-ledger` genuinely absent (never zero-filled). |
| `baseline_update` | Creates real `baseline.py` manifests for stale (`1111...`) vs promoted (`2222...`) baselines; `verify` rejects stale (`exit 1`) and accepts promoted (`exit 0`). |
| `safe_comparison` | Same file/module scope, genuine coverage increase on `ledger`, all tests passing; `--strict-scope --max-drop-pp 0 --explain` exits `0`. |
