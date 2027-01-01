# Woodpecker CI Integration (W16)

> **Validation status:** `static_yaml_validated` (`ruby -ryaml` + `yq`), `local_mock_runner` (Stage 1 -> Stage 2 via `run_mock_ci.py`), **`hosted_unverified`** (`woodpecker-cli` and hosted Woodpecker server unavailable). Not published to any plugin registry.

## Overview

- Pipeline: [`.woodpecker.yml`](.woodpecker.yml) (Woodpecker v2+ syntax)
- Sample project: [`sample-app/`](sample-app/) — Python `ledger.py` with two parallel test shards (`test_ledger.py` and `test_ledger_extra.py`) producing authentic `coverage.py 7.17.3` JSON + `pytest 9.2.0` JUnit XML.
- Stage 1 writes shard artifacts into `artifacts/woodpecker/{core,extra}/` and persists native exit codes to `.native-exit-core` / `.native-exit-extra`.
- Stage 2 (`coverwhy-strict-check`) runs under `when: [{status: [success, failure]}]` via [`../non-github-kit/run-coverwhy.sh`](../non-github-kit/run-coverwhy.sh) with `CW_MODE=strict`, `CW_STRICT_SCOPE=true`, `CW_NORMALIZE_SEPARATORS=true`, explicit baseline manifest `sample-app/baseline/manifest.json`, and unique per-pipeline `CW_OUT_DIR=coverwhy-out/woodpecker-${CI_PIPELINE_NUMBER:-local}`.

## Branch, skipped shard, and exit semantics

- `CW_BRANCH="${CI_COMMIT_BRANCH}"` and `CW_EXPECTED_BASE_BRANCH="${CI_COMMIT_TARGET_BRANCH}"` carry explicit branch context without assuming a hosted API.
- `test-shard-extra` demonstrates conditional/parallel shard skipping (`evaluate: 'RUN_EXTRA_SHARD != "false"'`). When skipped, Stage 2's `CW_EXPECT` / manifest `expected_reports` causes `coverwhy_ci.py` to fail closed instead of treating the missing shard as 0% or passing.
- Known nonzero `NATIVE_EXIT_FILE` values retain exit precedence over passing coverage.

## Pinned `coverwhy==0.8.0` vs private W16 invocation

- Default (no override): installs `coverwhy==0.8.0` (`sha256:e9fa8fd8c50bc62f0ee829223977741e0d1ae0476a1bc7d386c21da51388c40b`) with `--only-binary=:all: --require-hashes --no-deps`.
- Private W16 offline: set `COVERWHY_REPO_ROOT` to the local checkout directory.
