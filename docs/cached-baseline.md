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

| Language | Save on `push: main` | Compare on `pull_request` |
| --- | --- | --- |
| **Go** (`statement-coverage`) | [`examples/cached-baseline-go-save.yml`](../examples/cached-baseline-go-save.yml) | [`examples/cached-baseline-go-pr.yml`](../examples/cached-baseline-go-pr.yml) |
| **Python** (`executable-line-coverage`) | [`examples/cached-baseline-python-save.yml`](../examples/cached-baseline-python-save.yml) | [`examples/cached-baseline-python-pr.yml`](../examples/cached-baseline-python-pr.yml) |

The example workflows are pinned to merged PR #7 commit `b2ebc74b6dec2207cf8a2832799b47e2697eaeec` (an immutable commit on `main` containing `baseline.py` and all security hardening fixes). You may also resolve `@v0.5.0^{}` with `git ls-remote --tags https://github.com/shoubhitroy-create/coverwhy.git v0.5.0^{}` once tagged.

---

## Security & fork-PR model

- **Always `on: pull_request`, never `pull_request_target`:** Untrusted PR code never executes with write permissions or repository secrets.
- **Minimal token scope (`permissions: contents: read`):** On GitHub Actions, fork PRs can restore caches created on the default branch (`main`) with read-only `contents: read` and no secrets. Fork PRs cannot write to `main`'s cache scope.
- **No `restore-keys:` prefix fallback and no `"latest"` lookup:** Prefix fallback silently serves a stale commit's coverage profile. CoverWhy uses exact-key lookup only:
  ```text
  coverwhy-baseline-v1-<format>-<metric>-<config_hash[:12]>-<40-char-commit-sha>
  ```
- **Trusted base checkout first:** The PR workflows check out `github.event.pull_request.base.sha` and compute `config_hash` + restore + verify the baseline **before** checking out the untrusted PR head.
- **Manifest & archive hardening:** Strict RFC 8259 JSON (rejects `NaN`/`Infinity` and duplicate keys), rejects symlinks and path traversal (`..` / absolute paths / zip-slip), enforces size caps (`50 MiB` report / archive, `256 KiB` manifest), checks SHA-256 and byte length, re-parses the coverage report to confirm format/unit agreement, and strips `Authorization` headers across cross-origin redirects during REST artifact downloads.
- **REST artifact option (`fetch-artifact`):** Teams that need 30–90 day retention (beyond `actions/cache`'s 7-day idle eviction) can use `coverwhy-baseline fetch-artifact` with `permissions: { contents: read, actions: read }`. It filters strictly by exact artifact name, `expired == false`, `workflow_run.head_sha == expected_commit`, `head_branch`, and `head_repository_id == repository_id`. If a fork PR or restricted org token receives HTTP `401`/`403`, it reports `status: "permission_denied"` and triggers explicit fallback (or fails in strict mode).

---

## Verification statuses & fallback behavior

| Status | Meaning | Default `verify` exit | With `--emit-fallback-output` |
| --- | --- | ---: | --- |
| `ok` | Manifest, SHA-256, provenance, format/unit/metric, test status, and freshness all passed | `0` | `verified=true`, `needs_fallback=false` |
| `missing` | Manifest or report file absent (e.g. cache miss or first commit) | `1` | `verified=false`, `needs_fallback=true` + warning |
| `stale` | Older than `--max-age-days` (default `14`), expired artifact, or far-future clock skew | `1` | `verified=false`, `needs_fallback=true` + warning |
| `corrupt` | Invalid JSON, schema mismatch, SHA-256/size mismatch, symlink/zip-slip, or unparseable report | `1` | `verified=false`, `needs_fallback=true` + warning |
| `mismatch` | Wrong `commit_sha`, `tree_sha`, `repository`, `branch`, `workflow`, `format`, `unit`, `metric`, `config_hash`, or fork-origin artifact | `1` | `verified=false`, `needs_fallback=true` + warning |
| `failed_tests` | `test_status != "passed"` (refused during both `create` and `verify`) | `1` (`create` exits `2`) | `verified=false`, `needs_fallback=true` + warning |
| `permission_denied` | HTTP `401`/`403` from GitHub API during `fetch-artifact` (e.g. fork/restricted token) | `1` | `verified=false`, `needs_fallback=true` + warning |

- **Strict cached-only mode:** omit `--emit-fallback-output` and remove the fallback test step — any unverified baseline fails the PR check loudly (never falsely passes).
- **Safe fallback mode (default in copyable PR workflows):** `--emit-fallback-output` lets the next step check `if: steps.verify.outputs.verified != 'true'` and measure the **exact `base.sha`** natively. Rejected artifacts are never passed to CoverWhy.

---

## Known limitations

1. **`actions/cache` eviction:** GitHub evicts caches unused for 7 days or when total repository cache size exceeds 10 GB. Cache misses trigger explicit fallback unless you switch to `fetch-artifact` with `actions: read`.
2. **GitHub Actions `fetch-artifact` permission restrictions & pagination:** Some organizations block `actions: read` for fork PRs (returning `permission_denied` and triggering explicit fallback). `fetch-artifact` paginates up to `10` pages (`100` items/page) and fails loudly rather than silently returning partial results if exceeded.
3. **Config & lockfile drift causes safe misses:** Updating Go/Python, `coverage.py`, `pytest`, `go.mod`/`go.sum`, `pyproject.toml`/lockfiles, `.coverwhy.coveragerc`, or test flags changes `config_hash`, intentionally forcing a cache miss and fallback rather than comparing incompatible runs. The Go PR template runs `setup-go` from `baseline/go.mod`; if a PR bumps the `go` directive, adjust candidate toolchain setup accordingly.
4. **PR base drift:** The workflows compare against `github.event.pull_request.base.sha` (the commit the PR targets on GitHub). If `main` advances rapidly, update/rebase PRs when exact tip-of-`main` comparison is desired.
5. **Self-hosted runner residue:** Both PR workflows run `rm -rf .coverwhy-baseline` before `actions/cache/restore`, and `fetch-artifact` extracts into a fresh temporary directory before atomically replacing `dest_dir`, so stale files from previous runs cannot satisfy verification.
6. **Single-profile bundle per key:** Multi-module Go repos should either cache one merged report per module key or continue using [`examples/multi-module.yml`](../examples/multi-module.yml).
7. **Exact metric honesty:** Python branch data (`branch_data_present: true`) is recorded in the manifest, while `metric` stays `executable-line-coverage`. CoverWhy never treats branch coverage as line coverage or compares Go statements against Python lines.
8. **Hidden-directory artifact uploads (`include-hidden-files: true`):** `actions/upload-artifact` v4.4+ (verified on both `v4.6.2` and `v7.0.2`) defaults to `include-hidden-files: false` and excludes `.coverwhy-baseline/` unless `include-hidden-files: true` is set (included in both `examples/cached-baseline-*-save.yml` templates). When consuming a fetched bundle, pass the exact `report_path` returned by `coverwhy-baseline fetch-artifact` / `verify` (e.g., `.fetched-go/report.out`, `.fetched-py/report.json`) rather than hardcoding the original filename.
9. **Live verification scope (honest status):**
   - **Verified live on GitHub-hosted runners (zero secrets, same-repo PR):** In disposable repo [`shoubhitroy-create/coverwhy-baseline-smoke`](https://github.com/shoubhitroy-create/coverwhy-baseline-smoke):
     - Save run [`51570121989`](https://github.com/shoubhitroy-create/coverwhy-baseline-smoke/actions/runs/51570121989) reproduced the `No files were found` failure on both `upload-artifact@v4.6.2` and `@v7.0.2` without `include-hidden-files: true`, then succeeded with `include-hidden-files: true` for both Go and Python bundles and saved both to `actions/cache`.
     - PR verify run [`51578088723`](https://github.com/shoubhitroy-create/coverwhy-baseline-smoke/actions/runs/51578088723) (PR `#1`, `permissions: { contents: read, actions: read }`, zero secrets) restored and verified both cached baselines, fetched both artifacts via `coverwhy-baseline fetch-artifact` using default `GITHUB_TOKEN`, and verified the exact Go (`1/2 -> 2/2, +50.0 pp`) and Python deltas.
   - **Still unverified:** Execution on an **external cross-fork PR** from an independent GitHub account (tracked in issue `#16`). Local Go/Python fixtures, mocked two-port HTTP API tests, and static YAML security checks pass.

---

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
