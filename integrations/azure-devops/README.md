# Azure DevOps Pipeline Template Candidate for CoverWhy

> **Not published to the Azure DevOps Marketplace.** Reference [`azure-pipelines-template.yml`](azure-pipelines-template.yml) from your repository after pinning to a reviewed commit SHA.

## Status

- **Pinned release:** `coverwhy==0.8.0` (`sha256:e9fa8fd8c50bc62f0ee829223977741e0d1ae0476a1bc7d386c21da51388c40b`)
- **Install command:** `python3 -m pip install --disable-pip-version-check --only-binary=:all: --require-hashes --no-deps -r requirements.txt`
- **Local verification status:** `syntax_validated` ([`azure-pipelines-template.yml`](azure-pipelines-template.yml)) and `locally_tested` ([`scripts/run-coverwhy.sh`](scripts/run-coverwhy.sh) executed via `bash` against offline stub CLIs).
- **Hosted verification:** None. Not validated on Azure Pipelines hosted or self-hosted agents.
- **Secrets / tokens:** None required. Zero upload tokens and zero service connections are used.

## Key behaviors

- **Read-only defaults:** Defaults to `mode: 'advisory'` and publishes diagnostics only via `PublishPipelineArtifact@1` with `condition: always()`.
- **Parameter injection protection:** Template parameters are passed through `env:` (`CW_*`) rather than interpolated inline into `bash:` commands.
- **Separate summary and strict gate:** The advisory summary step runs unconditionally (`condition: always()`). The strict gate step runs only when `mode == 'strict'` and prior steps succeeded (`and(succeeded(), eq('${{ parameters.mode }}', 'strict'))`).
- **`System.PullRequest.TargetBranch` note:** Recorded as `baseline_ref` metadata only; it is never treated as proof that a saved baseline artifact matches the target branch commit.
- **Shallow-clone note:** For Git diff workflows, configure `checkout: self` with `fetchDepth: 0`.
- **Native test failure preservation:** Write your test command's exit code to `.coverwhy-native-exit` (or pass `NATIVE_EXIT_CODE`).

## Known limitations

- Not tested on Azure DevOps Pipelines; no Azure Pipelines schema validator or `yamllint`/`shellcheck` was installed in this sandbox.
- Note on the strict step: if you use `condition: always()` on custom downstream steps, keep the native test exit code propagated explicitly.
