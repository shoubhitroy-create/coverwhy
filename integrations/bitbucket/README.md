# Bitbucket Pipelines Snippet for CoverWhy

> **Not a published Bitbucket Pipe.** Copy [`bitbucket-pipelines.yml`](bitbucket-pipelines.yml) and [`scripts/run-coverwhy.sh`](scripts/run-coverwhy.sh) into your repository.

## Status

- **Pinned release:** `coverwhy==0.8.0` (`sha256:e9fa8fd8c50bc62f0ee829223977741e0d1ae0476a1bc7d386c21da51388c40b`)
- **Install command:** `python3 -m pip install --disable-pip-version-check --only-binary=:all: --require-hashes --no-deps -r requirements.txt`
- **Local verification status:** `syntax_validated` ([`bitbucket-pipelines.yml`](bitbucket-pipelines.yml)) and `locally_tested` ([`scripts/run-coverwhy.sh`](scripts/run-coverwhy.sh) executed via `bash` against offline stub CLIs).
- **Hosted verification:** None. Not validated on Bitbucket Pipelines.
- **Secrets / tokens:** None required. No repository access token or upload token is used.

## Key behaviors

- **`after-script` diagnostics:** Runs after the main step succeeds or fails and receives `BITBUCKET_EXIT_CODE` so native test failures are preserved.
- **`BITBUCKET_PR_DESTINATION_BRANCH` note:** Recorded in `status.json` as `baseline_ref` metadata only; never treated as proof that a saved baseline artifact matches the destination commit.
- **Artifact retention:** Uploads `coverwhy-artifacts/**` via `artifacts:`.
- **Advisory vs strict mode:** In `strict` mode, note that Bitbucket Pipelines ignores the exit code of `after-script` for overall step pass/fail; move the strict CoverWhy invocation into the main `script:` block if you want threshold failures to fail the step.

## Known limitations

- Not validated on Bitbucket Pipelines or with Atlassian's pipeline schema validator.
- `yamllint` and `shellcheck` were not installed in this sandbox.
