# Drone CI Integration (W16)

> **Validation status:** `static_yaml_validated` (`ruby -ryaml` + `yq`), `local_mock_runner` (Stage 1 -> Stage 2 via `run_mock_ci.py`), **`hosted_unverified`** (`drone` CLI and hosted Drone server unavailable). Not published to the Drone Plugin Registry.

## Overview

- Pipeline: [`.drone.yml`](.drone.yml) (Drone 1.x docker pipeline syntax)
- Sample project: [`sample-app/`](sample-app/) — Go 1.24 module `example.com/dronecalc` producing authentic `go test -covermode=atomic -coverprofile` and `go test -json` converted to JUnit XML via [`../non-github-kit/go_test_to_junit.py`](../non-github-kit/go_test_to_junit.py).
- Stage 1 runs Go tests, saves native exit code to `artifacts/drone/.native-exit`, converts real `go test -json` events to `artifacts/drone/junit.xml`, and exits with the native exit code.
- Stage 2 (`coverwhy-strict-check`) runs under `when: { status: [success, failure] }` via [`../non-github-kit/run-coverwhy.sh`](../non-github-kit/run-coverwhy.sh) with `CW_FORMAT=go`, `CW_MODE=strict`, `CW_STRICT_SCOPE=true`, explicit baseline files under `sample-app/baseline/`, and unique per-build `CW_OUT_DIR=coverwhy-out/drone-${DRONE_BUILD_NUMBER:-local}`.

## Pinned `coverwhy==0.8.0` vs private W16 invocation

- Default (no override): installs `coverwhy==0.8.0` (`sha256:e9fa8fd8c50bc62f0ee829223977741e0d1ae0476a1bc7d386c21da51388c40b`) with `--only-binary=:all: --require-hashes --no-deps`.
- Private W16 offline: set `COVERWHY_REPO_ROOT` to the local checkout directory.
