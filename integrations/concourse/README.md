# Concourse CI Integration (W16)

> **Validation status:** `static_yaml_validated` (`ruby -ryaml` + `yq`), `local_mock_runner` (Stage 1 -> Stage 2 via `run_mock_ci.py`), **`hosted_unverified`** (`fly` CLI and Concourse ATC/worker unavailable).

## Overview

- Pipeline: [`pipeline.yml`](pipeline.yml) using `do:` + `ensure:` so Stage 2 always runs even when Stage 1 exits nonzero.
- Tasks:
  - [`tasks/run-tests.yml`](tasks/run-tests.yml) — Stage 1 producing authentic Python `coverage.py 7.17.3` Cobertura XML + `pytest 9.2.0` JUnit XML into the `test-artifacts` output volume and saving `.native-exit`.
  - [`tasks/coverwhy-check.yml`](tasks/coverwhy-check.yml) — Stage 2 running [`../non-github-kit/run-coverwhy.sh`](../non-github-kit/run-coverwhy.sh) with `CW_FORMAT=cobertura`, `CW_MODE=strict`, `CW_STRICT_SCOPE=true`, `CW_NORMALIZE_SEPARATORS=true`, explicit baseline under `sample-app/baseline/`, and single-use `CW_OUT_DIR=${ROOT}/coverwhy-out/run-${BUILD_ID:-local}`.
- Sample project: [`sample-app/`](sample-app/) — Python `billing.py` + `test_billing.py`.

## Pinned `coverwhy==0.8.0` vs private W16 invocation

- Default (no override): installs `coverwhy==0.8.0` (`sha256:e9fa8fd8c50bc62f0ee829223977741e0d1ae0476a1bc7d386c21da51388c40b`) with `--only-binary=:all: --require-hashes --no-deps`.
- Private W16 offline: set `COVERWHY_REPO_ROOT` to the local checkout directory.
