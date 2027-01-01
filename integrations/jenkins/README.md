# Jenkins Declarative Pipeline Candidate for CoverWhy

> **Not a published Jenkins Plugin.** Copy and review the `Jenkinsfile` and helper scripts in your own repository.

## Status

- **Pinned release:** `coverwhy==0.8.0` (`sha256:e9fa8fd8c50bc62f0ee829223977741e0d1ae0476a1bc7d386c21da51388c40b`)
- **Install command:** `python3 -m pip install --disable-pip-version-check --only-binary=:all: --require-hashes --no-deps -r requirements.txt`
- **Local verification status:**
  - [`scripts/run-coverwhy.sh`](scripts/run-coverwhy.sh): `locally_tested` (executed via `bash` against offline stub CLIs).
  - [`Jenkinsfile`](Jenkinsfile): `syntax_validated` (structural checks only; no Jenkins controller linter available).
  - [`scripts/run-coverwhy.ps1`](scripts/run-coverwhy.ps1): `untested` at runtime (`pwsh` is not installed in this Linux sandbox; static safety checks only).
- **Hosted verification:** None. Not executed on a Jenkins controller/agent.
- **Secrets / tokens:** None required. No upload token or credential binding is used.

## Key behaviors

- **`post { always { ... } }`:** Runs even when the test stage fails, preserving diagnostics and archiving `coverwhy-artifacts/**`.
- **Explicit baseline check:** Rejects empty `BASE_REPORT` without silently falling back to `lastSuccessfulBuild` or "latest".
- **`currentBuild.result` preservation:** Captures `priorResult` before invoking CoverWhy and restores it afterward if it was `FAILURE`, `UNSTABLE`, or `ABORTED`. CoverWhy can never turn a failed or unstable build back to `SUCCESS`.
- **Cross-platform dispatch:** Runs [`scripts/run-coverwhy.sh`](scripts/run-coverwhy.sh) on Unix agents and [`scripts/run-coverwhy.ps1`](scripts/run-coverwhy.ps1) on Windows agents.
- **Multibranch PR context:** Records `CHANGE_TARGET` as `baseline_ref` metadata only.

## Known limitations

- `pwsh` is not available in this sandbox, so `run-coverwhy.ps1` has **not** been executed here.
- Jenkins Declarative Pipeline linting (`jenkins-cli declarative-linter`) was not run because no Jenkins controller is available.
- Baseline artifact retrieval from an exact target commit build must be added explicitly before calling `run-coverwhy.sh` / `run-coverwhy.ps1`.
