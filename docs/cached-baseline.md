# Optional Cached-Baseline GitHub Actions Workflow

Large Go and Python repositories often want to avoid rerunning the entire baseline test suite on every pull request — **without** trusting a mutable `"latest"` artifact, running untrusted PR code in privileged workflows, or silently comparing against the wrong commit.

CoverWhy provides an optional, stdlib-only verifier (`baseline.py` / `coverwhy-baseline`) and copyable, SHA-pinned workflows that:

1. Generate the native baseline coverage report **once per immutable commit** on `main` (only when tests pass).
2. Store it alongside a strict JSON manifest (`manifest.json`) binding the report's SHA-256 digest to the exact `commit_sha`, `tree_sha`, `repository`, `branch`, `workflow`, `language`, `format`, `unit`, `metric`, `toolchain`, `test_command`, and config-file hashes (`go.mod`, `pyproject.toml`, `.coveragerc`).
3. Restore the **exact immutable cache key** on `pull_request` (never `restore-keys:` prefix matching and never `"latest"`).
4. Re-verify every invariant before comparing — and **explicitly fall back** to measuring `base.sha` (or fail loudly in strict mode) on any missing, expired/stale, corrupt, failed-test, permission-denied, or mismatched baseline.

> **Standalone workflows unchanged:** [`examples/pull-request.yml`](../examples/pull-request.yml), [`examples/python-pull-request.yml`](../examples/python-pull-request.yml), and `action.yml` retain their exact existing behavior and thresholds.

---

## Copyable workflows

> **REST artifact download:** Use `coverwhy-baseline fetch-artifact` only with **`v0.6.3` or later**, once available on PyPI and GitHub Releases. Do not use the REST download option on earlier versions. The pinned cache-restore and local verification examples below do not invoke this command.

| Language | Save on `push: main` | Compare on `pull_request` |
| --- | --- | --- |
| **Go** (`statement-coverage`) | [`examples/cached-baseline-go-save.yml`](../examples/cached-baseline-go-save.yml) | [`examples/cached-baseline-go-pr.yml`](../examples/cached-baseline-go-pr.yml) |
| **Python** (`executable-line-coverage`) | [`examples/cached-baseline-python-save.yml`](../examples/cached-baseline-python-save.yml) | [`examples/cached-baseline-python-pr.yml`](../examples/cached-baseline-python-pr.yml) |

All four example workflows use schema v2 (strict two-file allowlist, full 64-char SHA-256 config hash, workflow run-ID provenance) and are pinned consistently to immutable `v0.6.2` commit SHA `bc50f37efe829a8dfab87a5bd0df11233ce9faca`. *(Historical PR `#7` commit `b2ebc74b6dec2207cf8a2832799b47e2697eaeec` used schema v1, which `0.6.0` rejects.)*

The save workflows upload exactly `manifest.json` and `report.out` (Go) or
`report.json` (Python). The pinned
[upload-artifact v4.6.2](https://github.com/actions/upload-artifact/tree/ea165f8d65b6e75b540449e92b4886f43607fa02#uploading-hidden-files)
ignores files inside dot-prefixed directories by default. The templates opt in
with `include-hidden-files: true` and an explicit two-file allowlist; do not
replace it with the entire hidden directory. The common root is
`.coverwhy-baseline`, so the downloaded ZIP contains the two files at its root.


---

## Security & fork-PR model

- **Always `on: pull_request`, never `pull_request_target`:** Untrusted PR code never executes with write permissions or repository secrets.
- **Minimal token scope (`permissions: contents: read`):** On GitHub Actions, fork PRs can restore caches created on the default branch (`main`) with read-only `contents: read` and no secrets. Fork PRs cannot write to `main`'s cache scope.
- **No `restore-keys:` prefix fallback and no `"latest"` lookup:** Prefix fallback silently serves a stale commit's coverage profile. CoverWhy uses exact-key lookup only:
  ```text
  coverwhy-baseline-v2-<format>-<metric>-<full-64-char-config-hash>-<40-char-commit-sha>
  ```
- **Trusted base checkout first:** The PR workflows check out `github.event.pull_request.base.sha` and compute `config_hash` + restore + verify the baseline **before** checking out the untrusted PR head.
- **Manifest & archive hardening:** Only the exact two root entries (`manifest.json` and the format-specific report) are accepted, with no extra files, directories, or metadata entries; extraction is staged. Strict RFC 8259 JSON (rejects `NaN`/`Infinity` and duplicate keys), rejects symlinks and path traversal (`..` / absolute paths / zip-slip), enforces size caps (`50 MiB` report / archive, `256 KiB` manifest), checks SHA-256 and byte length, re-parses the coverage report to confirm format/unit agreement, and strips `Authorization` headers across cross-origin redirects during REST artifact downloads.
- **REST artifact option (`fetch-artifact`):** Teams that need 30–90 day retention (beyond `actions/cache`'s 7-day idle eviction) can use `coverwhy-baseline fetch-artifact` with `permissions: { contents: read, actions: read }`. It filters strictly by exact artifact name, `expired == false`, `workflow_run.head_sha == expected_commit`, `head_branch`, `head_repository_id == repository_id`, and the manifest’s `run_id` matching the server-provided positive integer `workflow_run.id`. The save templates already populate `--run-id`; manually created artifacts without it must be regenerated (ordinary local manifest verification is unchanged). The artifact listing does not supply a run-attempt number, so this is run identity, not an attestation of a particular attempt or a cryptographic signature. If a fork PR or restricted org token receives HTTP `401`/`403`, it reports `status: "permission_denied"` and triggers explicit fallback (or fails in strict mode).

---

## Config identity migration (schema v2)

The v1 hash collapsed quoted or escaped whitespace, which could treat different
test command arguments as identical. v2 preserves exact toolchain and extra
values, and exact commands containing quotes, expansions, escapes, operators,
newlines or non-ASCII text. Only simple ASCII bare-word commands normalize
spaces/tabs between words. Config-file contents, declared exclusions and sorted
extra keys remain deterministic. Full SHA-256 config hashes identify cache
keys and artifact names; artifact names are now
`coverwhy-baseline-v2-<format>-<full-64-char-config-hash>-<40-char-commit-sha>`.

Update both producer and consumer pins together, regenerate a trusted baseline,
and use normal exact-base fallback (or strict failure) until a v2 bundle exists.
Legacy v1 manifests are rejected even when no expected config hash is supplied.
Do not rename old artifacts or change their schema field to bypass validation.
These are declared config identities, not proof of the precise execution
environment. Include applicable toolchain, lockfiles, installed dependency and
nonsecret environment identity as inputs when required; never include secrets.
All four `examples/cached-baseline-*.yml` templates target schema v2 (`v0.6.2`); update producer and consumer pins together when upgrading from v1.

## Verification statuses & fallback behavior

| Status | Meaning | Default `verify` exit | With `--emit-fallback-output` |
| --- | --- | ---: | --- |
| `ok` | Manifest, SHA-256, provenance, format/unit/metric, test status, and freshness all passed | `0` | `verified=true`, `needs_fallback=false` |
| `missing` | Manifest or report file absent (e.g. cache miss or first commit) | `1` | `verified=false`, `needs_fallback=true` + warning |
| `stale` | Older than `--max-age-days` (default `14`), expired artifact, or far-future clock skew | `1` | `verified=false`, `needs_fallback=true` + warning |
| `corrupt` | Invalid JSON, schema mismatch, SHA-256/size mismatch, symlink/zip-slip, or unparseable report; unsafe fetch destination | `1` | `verified=false`, `needs_fallback=true` + warning |
| `mismatch` | Wrong `commit_sha`, `tree_sha`, `repository`, `branch`, `workflow`, `format`, `unit`, `metric`, `config_hash`, or fork-origin artifact | `1` | `verified=false`, `needs_fallback=true` + warning |
| `failed_tests` | `test_status != "passed"` (refused during both `create` and `verify`) | `1` (`create` exits `2`) | `verified=false`, `needs_fallback=true` + warning |
| `permission_denied` | HTTP `401`/`403` from GitHub API during `fetch-artifact` (e.g. fork/restricted token) | `1` | `verified=false`, `needs_fallback=true` + warning |
| `error` | Network or local I/O failure during artifact retrieval or installation | `1` | `verified=false`, `needs_fallback=true` + warning |

- **Strict cached-only mode:** omit `--emit-fallback-output` and remove the fallback test step — any unverified baseline fails the PR check loudly (never falsely passes).
- **Safe fallback mode (default in copyable PR workflows):** `--emit-fallback-output` lets the next step check `if: steps.verify.outputs.verified != 'true'` and measure the **exact `base.sha`** natively. Rejected artifacts are never passed to CoverWhy.

---

## Known limitations

1. **`actions/cache` eviction:** GitHub evicts caches unused for 7 days or when total repository cache size exceeds 10 GB. Cache misses trigger explicit fallback unless you switch to `fetch-artifact` with `actions: read`.
2. **GitHub Actions `fetch-artifact` permission restrictions & pagination:** Some organizations block `actions: read` for fork PRs (returning `permission_denied` and triggering explicit fallback). `fetch-artifact` paginates up to `10` pages (`100` items/page) and fails loudly rather than silently returning partial results if exceeded.
3. **Config & lockfile drift causes safe misses:** Updating Go/Python, `coverage.py`, `pytest`, `go.mod`/`go.sum`, `pyproject.toml`/lockfiles, `.coverwhy.coveragerc`, or test flags changes `config_hash`, intentionally forcing a cache miss and fallback rather than comparing incompatible runs. The Go PR template runs `setup-go` from `baseline/go.mod`; if a PR bumps the `go` directive, adjust candidate toolchain setup accordingly.
4. **PR base drift:** The workflows compare against `github.event.pull_request.base.sha` (the commit the PR targets on GitHub). If `main` advances rapidly, update/rebase PRs when exact tip-of-`main` comparison is desired.
5. **Self-hosted runner residue:** Both PR workflows run `rm -rf .coverwhy-baseline` before `actions/cache/restore`. For `fetch-artifact`, choose a fresh, dedicated path (nonexistent or an empty regular directory, with no symlink or Windows reparse-point path components). On macOS, `/tmp` and `/var` are system links, so use a path in the workspace, `$RUNNER_TEMP`, or `/private/tmp/...` instead. Existing nonempty directories, including previously fetched bundles, are rejected without deleting their contents. Use a new unique path for each fetch and consume only the verified `report_path` returned by the command. Never use the working directory, its ancestors, or a filesystem root as an artifact destination. Do not let other processes mutate the destination or its staging parent concurrently; these checks are not a security boundary against another process with write access to the same workspace.
6. **Single-profile bundle per key:** Multi-module Go repos should either cache one merged report per module key or continue using [`examples/multi-module.yml`](../examples/multi-module.yml).
7. **Exact metric honesty:** Python branch data (`branch_data_present: true`) is recorded in the manifest, while `metric` stays `executable-line-coverage`. CoverWhy never treats branch coverage as line coverage or compares Go statements against Python lines.
8. **Hidden-directory artifact uploads (`include-hidden-files: true`):** `actions/upload-artifact` v4.4+ (verified on both `v4.6.2` and `v7.0.2`) defaults to `include-hidden-files: false` and excludes `.coverwhy-baseline/` unless `include-hidden-files: true` is set (included in both `examples/cached-baseline-*-save.yml` templates). When consuming a fetched bundle, pass the exact `report_path` returned by `coverwhy-baseline fetch-artifact` / `verify` (e.g., `.fetched-go/report.out`, `.fetched-py/report.json`) rather than hardcoding the original filename.
9. **Live verification scope (honest status):**
   - **Verified live on GitHub-hosted runners (zero secrets, same-repo PR):** In disposable repo [`shoubhitroy-create/coverwhy-baseline-smoke`](https://github.com/shoubhitroy-create/coverwhy-baseline-smoke):
     - Save run [`51570121989`](https://github.com/shoubhitroy-create/coverwhy-baseline-smoke/actions/runs/51570121989) reproduced the `No files were found` failure on both `upload-artifact@v4.6.2` and `@v7.0.2` without `include-hidden-files: true`, then succeeded with `include-hidden-files: true` for both Go and Python bundles and saved both to `actions/cache`.
     - PR verify run [`51578088723`](https://github.com/shoubhitroy-create/coverwhy-baseline-smoke/actions/runs/51578088723) (PR `#1`, `permissions: { contents: read, actions: read }`, zero secrets) restored and verified both cached baselines, fetched both artifacts via `coverwhy-baseline fetch-artifact` using default `GITHUB_TOKEN`, and verified the exact Go (`1/2 -> 2/2, +50.0 pp`) and Python deltas.
   - **External cross-fork technical verification (`coverwhy-baseline-smoke` PR `#3`, run [`51631519162`](https://github.com/shoubhitroy-create/coverwhy-baseline-smoke/actions/runs/51631519162)):** `pull_request` event, read-only `Actions`/`Contents`/`Metadata` permissions, differing repo IDs (`1509982514` vs `1510406013`), schema-v2 cache hit, deliberate miss fallback, REST `fetch-artifact`, schema-v1 rejection, and corrupt-report rejection all passed. *(Technical verification only — not external adoption.)*

---

## Hosted smoke evidence and remaining fork test

On 2026-12-24, the [hosted cached-baseline smoke run](https://github.com/shoubhitroy-create/coverwhy/actions/runs/51559364765) at commit `6d8b56fc8f8bb6f83af675e724cbc56f3c5c92bc` passed both jobs:

- [Go](https://github.com/shoubhitroy-create/coverwhy/actions/runs/51559364765/job/159350478205): native statement coverage 1/2 (50%), exact cache miss and hit, REST upload/download and verification (artifact ID `17756024103`, 907 bytes).
- [Python](https://github.com/shoubhitroy-create/coverwhy/actions/runs/51559364765/job/159350477769): native executable line coverage 3/4 (75%), exact cache miss and hit, REST upload/download and verification (artifact ID `17757735326`, 1,236 bytes).

Both verified archives contained only the manifest and report and had 30-day retention. These are **same-repository, same-run** checks using real GitHub-hosted infrastructure, not a cross-fork or a run of the four copyable workflow files. *(Update: the separate external cross-fork check subsequently passed on `coverwhy-baseline-smoke` PR `#3`, run [`51631519162`](https://github.com/shoubhitroy-create/coverwhy-baseline-smoke/actions/runs/51631519162), recorded above; issue `#16` remains open for owner closeout.)*

To finish issue #16, use a disposable public fixture repository under an authorized
account and an independently authorized account's fork. Copy the save and PR
workflow pairs into the fixture repository, keeping `pull_request` and
`persist-credentials: false`. Run the main save job first; open a same-repo PR
and a fork PR against its exact base SHA. Record run URLs, verified statuses, cache
hit/miss, and the resulting coverage counts. To test fallback without deleting
anything, advance the base to a new commit with no saved baseline (or disable the
save workflow for that commit). In a separate test variant, use `fetch-artifact`
with `actions: read` and `github.token` only in the trusted retrieval step;
verify before checking out the candidate. Check missing, stale, wrong-config
and permission-denied results invoke exact-base measurement, and a failing
native test stops the comparison. Never grant write tokens or secrets to fork code.

## Reproduce locally

```bash
# 1. Run unit, integration, negative, and mocked HTTP/fork-permission tests
python3 -m unittest -v test_baseline

# 2. Create and verify a real Go baseline bundle locally
go test -coverprofile=base.out ./...
python3 baseline.py create \
  --report base.out \
  --bundle-dir /tmp/go-bundle \
  --commit-sha "$(git rev-parse HEAD)" \
  --git-dir . \
  --repository owner/repo \
  --branch main \
  --format go \
  --toolchain "$(go env GOVERSION)" \
  --test-command "go test -coverprofile=base.out ./..." \
  --test-status passed

python3 baseline.py verify \
  --manifest /tmp/go-bundle/manifest.json \
  --expected-commit "$(git rev-parse HEAD)" \
  --expected-repo owner/repo \
  --expected-format go \
  --expected-metric statement-coverage \
  --max-age-days 14
```
