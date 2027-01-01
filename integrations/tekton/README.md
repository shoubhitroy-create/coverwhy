# Tekton Pipelines Integration (W16)

> **Validation status:** `static_yaml_validated` (`ruby -ryaml` + `yq`), `local_mock_runner` (Stage 1 -> Stage 2 via `run_mock_ci.py`), **`hosted_unverified`** (`tkn` CLI and Kubernetes/Tekton cluster unavailable).

## Overview

- Pipeline: [`pipeline.yaml`](pipeline.yaml) (`tekton.dev/v1` `Pipeline`) running two parallel test shards (`test-shard-pricing`, conditional `test-shard-extra`) and a `finally:` verification task (`coverwhy-strict-check`) so Stage 2 executes even after Stage 1 failures.
- Tasks:
  - [`tasks/run-node-tests.yaml`](tasks/run-node-tests.yaml) — Stage 1 using Node 22's built-in `node --test --experimental-test-coverage` with native `lcov` and `junit` reporters (**zero npm installs**).
  - [`tasks/coverwhy-check.yaml`](tasks/coverwhy-check.yaml) — Stage 2 invoking [`../non-github-kit/run-coverwhy.sh`](../non-github-kit/run-coverwhy.sh) with `CW_FORMAT=lcov`, `CW_MODE=strict`, `CW_STRICT_SCOPE=true`, `CW_NORMALIZE_SEPARATORS=true`, explicit baseline manifest `sample-app/baseline/manifest.json`, and `CW_OUT_DIR` parameter.
- Sample project: [`sample-app/`](sample-app/) — `pricing.js` with two native test shards (`pricing.test.js`, `pricing_shard2.test.js`).

## Branch, skipped shard, and exit semantics

- `run-extra-shard` demonstrates conditional shard skipping. When omitted, Stage 2's `CW_EXPECT` / manifest `expected_reports` catches the absent shard instead of passing silently.
- Known nonzero `.native-exit-pricing` retains exit precedence over passing coverage.

## Pinned `coverwhy==0.8.0` vs private W16 invocation

- Default (no override): installs `coverwhy==0.8.0` (`sha256:e9fa8fd8c50bc62f0ee829223977741e0d1ae0476a1bc7d386c21da51388c40b`) with `--only-binary=:all: --require-hashes --no-deps`.
- Private W16 offline: set `COVERWHY_REPO_ROOT` to the local checkout directory.
