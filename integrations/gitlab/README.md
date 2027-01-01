# GitLab CI Component Candidate for CoverWhy

> **NOT published on the GitLab CI/CD Catalog.** Do not reference a catalog URL until an official release is published and hosted-verified.

## Status

- **Pinned release:** `coverwhy==0.8.0` (`sha256:e9fa8fd8c50bc62f0ee829223977741e0d1ae0476a1bc7d386c21da51388c40b`)
- **Install command:** `python3 -m pip install --disable-pip-version-check --only-binary=:all: --require-hashes --no-deps -r requirements.txt`
- **Local verification status:** `syntax_validated` ([`templates/coverwhy/template.yml`](templates/coverwhy/template.yml)) and `locally_tested` ([`scripts/run-coverwhy.sh`](scripts/run-coverwhy.sh) executed via `bash` against offline stub CLIs).
- **Hosted verification:** None. Not validated on GitLab.com or self-managed GitLab Runners.
- **Secrets / tokens:** None required. No upload token or write secret is used.

## Design notes

- **Input safety:** All `spec: inputs` are passed through `variables:` (`CW_*`) rather than interpolated directly into shell command lines.
- **Artifact retention:** Uses `when: always` on both the job and its `artifacts:` block so diagnostics are preserved when tests fail.
- **Merge request baseline:** Records `CI_MERGE_REQUEST_DIFF_BASE_SHA` as `baseline_ref` metadata only; missing baseline artifacts explicitly exit `2` rather than falling back to a "latest" pipeline.
- **Shallow clones:** If your pipeline performs Git diff checks, set `GIT_DEPTH: "0"` (or fetch the exact `CI_MERGE_REQUEST_DIFF_BASE_SHA`).
- **Native test failure preservation:** Have your test job write its exit code to `.coverwhy-native-exit` (or pass `NATIVE_EXIT_CODE`); `run-coverwhy.sh` always exits non-zero when tests failed.

## Known limitations

- Not published on the GitLab CI/CD Catalog and not tested with `glab ci lint` or a live GitLab instance.
- `yamllint` and `shellcheck` were not installed in this sandbox.
