# Optional paired provenance checks in the GitHub Action (candidate)

The normal CoverWhy Action accepts two saved coverage reports and compares their
contents. It cannot infer which commits or test configurations produced them.
This candidate adds an opt-in guard for two **schema-v2, single-report Go or
coverage.py JSON manifests** created with `coverwhy-baseline create`. Existing
Action inputs and behavior are unchanged when the guard is not requested.
These Action inputs are a candidate enhancement, **not available on the
published v0.8.0 Action**; do not pin the v0.8.0 SHA and expect this guard.

## How to use it

Generate both manifests only after the corresponding test command succeeds,
using an exact full checkout SHA and the same trusted test configuration. See
[cached baselines](cached-baseline.md) for the existing manifest format,
config-hash command, artifact retrieval and trust model. Produce the expected
configuration fingerprint independently in the trusted workflow, using the
declared toolchain, test command, config files, exclusions and relevant extra
identity values; **do not use the hash read from the received manifest** as the
verification expectation. Select the repository identity and two commit SHAs
from trusted workflow metadata (rather than from the received artifacts). For a
PR workflow, use the exact baseline and candidate checkout SHAs; the synthetic
PR merge SHA is not automatically interchangeable with the PR head SHA.

After acquiring the four files, the comparison step would look like this
(replace the candidate SHA placeholder with a reviewed commit containing this
enhancement, and use your trusted configuration step's output):

```yaml
- uses: shoubhitroy-create/coverwhy@<reviewed-commit-containing-this-feature>
  id: coverage
  with:
    base: reports/base.out
    head: reports/head.out
    format: go
    require-provenance: 'true'
    base-manifest: reports/base.manifest.json
    head-manifest: reports/head.manifest.json
    base-commit: ${{ github.event.pull_request.base.sha }}
    head-commit: ${{ github.event.pull_request.head.sha }}
    manifest-repository: ${{ github.repository }}
    manifest-config-hash: ${{ steps.trusted_config.outputs.config_hash }}
    manifest-max-age-days: '14'
    max-drop-pp: '1.0'
```

The shown GitHub context is appropriate only if those exact commits were
measured and the producer recorded the same target repository identity. The
manifest verifies a declared common configuration, not arbitrary comparisons
across deliberately different test environments. The `trusted_config` example
assumes your workflow has a trusted, earlier `coverwhy-baseline config-hash`
step, as in the cached-baseline recipes. Do not add credentials or secrets to
any manifest configuration. Acquisition of reports and manifests is external
to this step (local files, cache, your CI's artifact mechanism); no token,
network call or hosted coverage service is used for the guard itself.

## Inputs and outputs

`require-provenance: 'true'` makes a missing configuration fail rather than
fall back. Providing **any** manifest-related nonempty input also activates
verification, even without the explicit flag. Both reports and manifests,
both full commit SHAs, one common expected repository identity and the full
64-digit shared configuration hash are then required. `manifest-max-age-days`
defaults to 14; the allowed range is 0..3650. This uses the existing baseline
freshness check, including rejection of unreasonable future timestamps.

The `provenance-status` Action output is empty when verification is not
requested, `verified` when both snapshots pass the checks, or `failed` when
the guard rejects the inputs. A guard failure exits **2** before emitting any
coverage delta, percentage, threshold result, or JUnit output. Do not treat an
empty output as a pass. Even `verified` does not mean a coverage threshold or
test verdict passed; check the step's overall outcome separately. A normal
coverage threshold or strict-scope failure still exits 1. JUnit reporting is
still advisory and remains separate from the coverage manifest.

The guard stages bounded regular non-symlink input files in a private
temporary directory, reuses the v2 baseline verifier against each snapshot
and compares the verified report snapshots (not the original file paths).
It recomputes the canonical configuration fingerprint from the manifest's
stored toolchain, test command, config-file digests/sizes/paths, exclusions,
extra identities and format/schema metadata, rejecting missing, malformed or
inconsistent metadata without reading the named config-file paths.
Incorrect commit/repository/config claims, failed-test statuses, stale data,
format disagreement, malformed manifests and digest/size mismatches are
rejected. It supports the baseline format's Go and coverage.py JSON reports;
LCOV/Cobertura still work in the unguarded Action, not this manifest mode.
The manifest's config fingerprint is a producer-declared identity, not a
cryptographic attestation. A party that can forge both the report and its
manifest can still lie about the run. This is not a signature, remote CI
verification or protection against a malicious process controlling the runner
or the trusted expectations. It does not prove test collection or CI shard
completeness, and it does not authenticate JUnit reports.

Use trusted producers, pin the consumer Action, keep real CI completion and
expected-artifact checks, and do not grant permissions or publish private
report contents merely to use this local comparison.
