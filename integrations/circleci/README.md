# CircleCI Inline Orb Recipe for CoverWhy

> **Not published on the CircleCI Orb Registry.** Do not replace this inline orb with a registry slug.

## Status

- **Pinned release:** `coverwhy==0.8.0` (`sha256:e9fa8fd8c50bc62f0ee829223977741e0d1ae0476a1bc7d386c21da51388c40b`)
- **Install command:** `python3 -m pip install --disable-pip-version-check --only-binary=:all: --require-hashes --no-deps -r requirements.txt`
- **Local verification status:** `syntax_validated` (YAML structure) and `locally_tested` (embedded shell script extracted from [`config.yml`](config.yml) and executed against offline stub CLIs).
- **Hosted verification:** Historical note only — branch `qa/circleci-orb-validation-20261229` (commit `35255df`, not present in this worktree's git history) previously validated an inline orb using the same wheel hash. Orb registry publication was blocked at OAuth. This refined recipe was **not** re-run on CircleCI hosted runners in this session.
- **Secrets / tokens:** None required. No `CODECOV_TOKEN` or write credential is used.

## Key behaviors

- **Inline orb only:** Copy [`config.yml`](config.yml) (or its `orbs.coverwhy` block) directly into `.circleci/config.yml`.
- **Native test failure preservation:** Your test step writes its exit code to `.coverwhy-native-exit` and exits with that code. The `coverwhy/diagnose` step runs with `when: always` and exits with the non-zero native exit code whenever tests failed (clamped to `1` if `> 255` to avoid POSIX wraparound).
- **Coverage and JUnit separation:** `coverwhy` and `coverwhy-tests` run as separate commands with separate outputs (`coverage.json` vs `junit.md` / `junit.json`).
- **Missing-artifact safety:** Missing, empty, or symlinked baseline/candidate reports produce `diagnostic_status: "missing_artifact"` in `status.json` and exit `2` in both `advisory` and `strict` mode (unless masked by a non-zero native test exit code, which takes precedence).
- **Spaces and option-like filenames:** All paths are resolved via `os.path.abspath` and passed after `--`. Relative option-like names should be written with a leading `./` (e.g., `./-evil.info`).
- **Advisory vs strict mode:** `advisory` exits `0` on diagnostic completion even if thresholds fail; `strict` exits `1` on coverage threshold/scope or opt-in test regression failures.

## Artifacts produced

Stored under `out_dir` (default `coverwhy-artifacts/`) via `store_artifacts`:

- `status.json` (`coverwhy-provider-status-v1`)
- `coverage.json` and `coverage.stderr.txt` (when `report_kind` is `coverage` or `both`)
- `junit.md`, `junit.json`, `junit.stderr.txt`, and optional `junit-gate.txt` (when `report_kind` is `junit` or `both`)

## Known limitations

- Not re-run on CircleCI hosted infrastructure here; `circleci config validate` and `shellcheck`/`yamllint` were not installed in this sandbox.
- Baseline retrieval (fetching the exact base commit artifact without silently falling back to "latest") is the caller's responsibility.
