# Buildkite Plugin Candidate for CoverWhy

> **Not published to the Buildkite Plugin Directory.** Use this folder directly only after reviewing and pinning it to a commit SHA in your own repository.

## Status

- **Pinned release:** `coverwhy==0.8.0` (`sha256:e9fa8fd8c50bc62f0ee829223977741e0d1ae0476a1bc7d386c21da51388c40b`)
- **Install command:** `python3 -m pip install --disable-pip-version-check --only-binary=:all: --require-hashes --no-deps -r requirements.txt`
- **Local verification status:** `syntax_validated` (`plugin.yml`) and `locally_tested` (`hooks/post-command` executed via `bash` against offline stub CLIs).
- **Hosted verification:** None. Prior private candidate passed local BATS/linter checks outside this branch, but was **not** hosted-validated on Buildkite and `bats`/`shellcheck` are not installed in this sandbox.
- **Secrets / tokens:** None required. No upload tokens or write credentials are used.

## Example usage

```yaml
steps:
  - label: ":test_tube: tests + CoverWhy"
    command: pytest --cov=src --cov-report=json:reports/head.json --junitxml=reports/head.junit.xml
    artifact_paths:
      - "coverwhy-artifacts/**/*"
    plugins:
      - ./integrations/buildkite:
          report_kind: both
          base_report: baseline/coverage.json
          head_report: reports/head.json
          junit_base: baseline/junit.xml
          junit_head: reports/head.junit.xml
          format: coverage-py
          mode: advisory
```

## Security and validation rules

- Unknown `BUILDKITE_PLUGIN_COVERWHY_*` environment variables are rejected with exit `2` (unless a non-zero `BUILDKITE_COMMAND_EXIT_STATUS` must be preserved).
- Empty explicit option values, path traversal (`..`), backslashes, Windows drive letters (`C:`), newlines/CR, symlinks, and leading `-` option-like config paths are rejected with exit `2`.
  - If a literal filename starts with `-` (e.g., `-evil.info`), reference it as `./-evil.info` or an absolute path; it is still resolved via `os.path.abspath` and passed after `--`.
- `BUILDKITE_COMMAND_EXIT_STATUS` is preserved on every exit path so a passing coverage check never turns a failed command green.
- Ensure `hooks/post-command` keeps its executable bit (`chmod +x`).
- Coverage (`coverage.json`) and JUnit (`junit.md`, `junit.json`) diagnostics are executed and stored separately.
- `BUILDKITE_PULL_REQUEST_BASE_BRANCH` is recorded as metadata only (`baseline_ref`); it is never treated as proof that a baseline file matches the target commit.

## Known limitations

- Not tested on Buildkite hosted or self-hosted agents.
- `bats`, `shellcheck`, and Buildkite's official plugin linter were not installed in this sandbox.
- This plugin does not fetch remote artifacts from Buildkite's API; fetch/download the exact baseline commit artifact in a preceding step.
