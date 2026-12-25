# Technical Case Study: Three Ways a Single Go Coverage Percentage Misleads You (Public CI Artifacts, Zero Checkout)

> **Honesty notice:** All three analyses below are **independent, local, read-only reproductions using public GitHub Actions artifacts** (`coverwhy==0.6.1` from [PyPI](https://pypi.org/project/coverwhy/0.6.1/)). **None** of the [`0xPolygon/heimdall-v2`](https://github.com/0xPolygon/heimdall-v2), [`VinuChain/VinuChain`](https://github.com/VinuChain/VinuChain), or [`provlift/provlift`](https://github.com/provlift/provlift) maintainers are CoverWhy users, adopters, or endorsements. No PRs or issues were opened on any of the three repositories (`0xPolygon/heimdall-v2` was not contacted; the CoverWhy author later shared the diagnostic findings in single comments on [`VinuChain/VinuChain#31`](https://github.com/VinuChain/VinuChain/issues/31#issuecomment-8063397040) and [`provlift/provlift#41`](https://github.com/provlift/provlift/issues/41#issuecomment-8063403234), with no maintainer adoption or endorsement).

## Summary

Existing CoverWhy Go case studies cover **refactor shrinkage** ([`spf13/cast`](spf13-cast.md): `+2.176 pp`, `-42` covered / `-61` measured statements) and **rounding at `100.0%`** ([`go-opentype/opentype`](go-opentype.md): `8,468 / 8,470` printed as `100.0%`). This case study examines three more failure modes Go teams hit in CI — **denominator filter shifts**, **same-source nondeterminism**, and **aggregate masking** — diagnosed directly from saved CI artifacts without a source checkout or matching Go toolchain (avoiding the wrong-checkout `go tool cover -func` trap noted in [`docs/troubleshooting.md`](../troubleshooting.md)).

| Failure mode | Public repo & CI runs | Headline | Underlying reality | `scope_changed` |
| --- | --- | --- | --- | --- |
| **1. Denominator filter shift** | [`0xPolygon/heimdall-v2`](https://github.com/0xPolygon/heimdall-v2) (`GPL-3.0`)<br>runs `49783774419` vs `50781294589` | `69.45% -> 70.67%` (**`+1.216 pp`**) | **`-275`** covered (`13512 -> 13237`), **`-724`** measured (`19455 -> 18731`) after `Makefile:71` filter ([`68df07ab`](https://github.com/0xPolygon/heimdall-v2/commit/68df07ab86ad3f2d56b1df36c7fdb07c4ec8094a)) | `true` (`--strict-scope` exit `1`) |
| **2. Same-source nondeterminism** | [`VinuChain/VinuChain#31`](https://github.com/VinuChain/VinuChain/issues/31) (`LGPL-3.0`)<br>runs `51676207506`, `51740436108` att. 2, `51743016225` | `36.53% -> 36.45%` (**`-0.075 pp`**, rounded `36.5% -> 36.4%`) | **`-15`** covered (`7293 -> 7278` of `19967`); 3rd run surfaces a 4th varying file: `evmcore/tx_pool.go` (`+1`) | `false` |
| **3. Aggregate masking** | [`provlift/provlift#41`](https://github.com/provlift/provlift/issues/41) (`Apache-2.0`)<br>run `47660479908` | **`89.40%`** (`2985/3339`, passes `80%` floor) | Lowest package is **`internal/registry` (`79.34%`, `169/213`)**; `internal/hcledit` moved to **`80.00%` (`224/280`)** | Single profile |

*(All six referenced artifacts were verified unexpired on `2026-12-25` and expire in March 2027. Counts are reproduced with [PyPI `coverwhy==0.6.1`](https://pypi.org/project/coverwhy/0.6.1/); CI integration is available via the [GitHub Marketplace Action `CoverWhy Coverage Diff`](https://github.com/marketplace/actions/coverwhy-coverage-diff).)*

---

## 1. Denominator Filter Shift: `0xPolygon/heimdall-v2`

Between two green `develop` runs in `0xPolygon/heimdall-v2`, headline statement coverage appeared to rise by **+1.216 pp** (`69.45% -> 70.67%`):

- **Base:** run [`49783774419`](https://github.com/0xPolygon/heimdall-v2/actions/runs/49783774419) (`5997c8a11483571967a4e3e3d3a9c9d7f517b5f2`, `2026-12-16`), artifact `16993273664` (`test-coverage`, `4,760,256` B zip / `46,575,762` B `coverage.out`, expires `2027-03-16`).
- **Head:** run [`50781294589`](https://github.com/0xPolygon/heimdall-v2/actions/runs/50781294589) (`85d41462ae1c5f71743c051d2457e161f3830c9b`, `2026-12-21`), artifact `17429311913` (`test-coverage`, `4,563,489` B zip / `44,255,912` B `coverage.out`, expires `2027-03-21`).
- **Root cause:** commit [`68df07ab86ad3f2d56b1df36c7fdb07c4ec8094a`](https://github.com/0xPolygon/heimdall-v2/commit/68df07ab86ad3f2d56b1df36c7fdb07c4ec8094a) (*`build, ci, lint: audit and tighten the non-code tooling (#732)`*, `2026-12-18`) broadened the exclusion regex at `Makefile:71`:
  ```makefile
  @grep -Ev '(_mocks?|\.pb(\.gw)?|\.pulsar)\.go:|/(mocks|testutil)/' coverage.tmp > coverage.out
  ```

Running `coverwhy 0.6.1 --by-package` on the two `mode: set` profiles (processed in `5.973s` via the streaming CLI; the offline browser UI caps inputs at `10 MiB`):

```text
13512/19455 (69.45%) -> 13237/18731 (70.67%) statements  +1.216 pp
Net covered statements: 13512 -> 13237 (-275); total measured statements: 19455 -> 18731 (-724). Statement identity is unknown without source/diff data.
File lists differ. Check build tags, package filters, renames and deletions.

By package:
   +1.263 pp  base-only 233/676 -> 0/0  github.com/0xPolygon/heimdall-v2/helper/mocks
   -0.020 pp  base-only 26/32 -> 0/0  github.com/0xPolygon/heimdall-v2/x/stake/testutil
   -0.020 pp  base-only 12/12 -> 0/0  github.com/0xPolygon/heimdall-v2/x/checkpoint/testutil
   -0.007 pp  base-only 4/4 -> 0/0  github.com/0xPolygon/heimdall-v2/x/milestone/testutil
   +0.005 pp  both      18/24 -> 19/24  github.com/0xPolygon/heimdall-v2/x/chainmanager
   -0.005 pp  both      36/48 -> 35/48  github.com/0xPolygon/heimdall-v2/x/stake

By file:
   +1.281 pp  base-only 222/665 -> 0/0  github.com/0xPolygon/heimdall-v2/helper/mocks/i_contract_caller.go
   -0.020 pp  base-only 26/32 -> 0/0  github.com/0xPolygon/heimdall-v2/x/stake/testutil/utils.go
   -0.018 pp  base-only 11/11 -> 0/0  github.com/0xPolygon/heimdall-v2/helper/mocks/i_http_client.go
   -0.010 pp  base-only 6/6 -> 0/0  github.com/0xPolygon/heimdall-v2/x/checkpoint/testutil/checkpoint.go
   -0.010 pp  base-only 6/6 -> 0/0  github.com/0xPolygon/heimdall-v2/x/checkpoint/testutil/util.go
   -0.007 pp  base-only 4/4 -> 0/0  github.com/0xPolygon/heimdall-v2/x/milestone/testutil/milestone.go
   +0.005 pp  both      17/23 -> 18/23  github.com/0xPolygon/heimdall-v2/x/chainmanager/module.go
   -0.005 pp  both      23/29 -> 22/29  github.com/0xPolygon/heimdall-v2/x/stake/module.go
```

JSON output reports `before: [13512, 19455]`, `after: [13237, 18731]`, `delta_pp: 1.2163616468800438`, and `scope_changed: true` (`--strict-scope` exits `1`). An independent deduplicated block sum matched bit-for-bit (`12,300` / `11,750` unique blocks).

**Fair context:** `0xPolygon/heimdall-v2` **already uses Codecov** (`codecov/codecov-action@303a32d7a59b442fa8d48b6a1cc6825c09c847a5` / `v7.1.1` at `.github/workflows/ci.yml:114`) with `codecov.yml` ignoring `helper/mocks/**`, `**/testutil/**`, and generated files. This example illustrates **why denominator filter changes must be surfaced rather than read as test gains** — it is **not** a claim to replace Codecov.

---

## 2. Same-Source Nondeterminism: `VinuChain/VinuChain#31`

Issue [`VinuChain/VinuChain#31`](https://github.com/VinuChain/VinuChain/issues/31) investigates why CI's rounded coverage total moved from `36.5%` to `36.4%` across runs with identical Go sources (`go 1.26.12` in `go.mod`). Downloading the saved `cover-prof` artifacts (`mode: set`, `1,056,904` B uncompressed `cover.prof` each) reproduces the drift directly — with zero checkout and without installing Go `1.26.12`:

- **A:** run [`51676207506`](https://github.com/VinuChain/VinuChain/actions/runs/51676207506) (`2f743dbb9e3b1bf3cc97ac8f17c5a35174acf0c7`, `elemont`, attempt 1), artifact `17805295746` (`103,961` B zip, expires `2027-03-24`).
- **B:** run [`51740436108`](https://github.com/VinuChain/VinuChain/actions/runs/51740436108) (`70aca9920ecb6d4455bd2754d77d4305bad64c3b`, `ci/faster-ci`, attempt 2), artifact `17831063160` (`103,908` B zip, expires `2027-03-25`). Diff vs A: `.github/workflows/ci.yml` only.
- **C:** run [`51743016225`](https://github.com/VinuChain/VinuChain/actions/runs/51743016225) (`cf1ce7e1c9e4a6a6f339ac160b57eeb31b2dbae8`, `ci/faster-ci`, attempt 1), artifact `17831672533` (`103,872` B zip, expires `2027-03-25`). Diff vs A: `.github/workflows/ci.yml` and `.github/workflows/fuzz-nightly.yml` only.

Exact `coverwhy 0.6.1` outputs:

- **A → B** (`scope_changed: false`, exact `delta_pp: -0.07512395452496619`):
  ```text
  7293/19967 (36.53%) -> 7278/19967 (36.45%) statements  -0.075 pp
  Net drop in covered statements: -15 (7293 -> 7278) with unchanged total (19967). Statement identity is unknown without source/diff data.
     -0.065 pp  both      18/21 -> 5/21  github.com/Fantom-foundation/go-opera/valkeystore/signer.go
     -0.005 pp  both      71/93 -> 70/93  github.com/Fantom-foundation/go-opera/gossip/protocols/dag/dagstream/dagstreamleecher/leecher.go
     -0.005 pp  both      83/89 -> 82/89  github.com/Fantom-foundation/go-opera/opera/genesisstore/fileshash/reader_file.go
  ```
- **A → C** (surfaces a **4th scheduling-dependent file not listed in `#31`**: `evmcore/tx_pool.go`):
  ```text
  7293/19967 (36.53%) -> 7280/19967 (36.46%) statements  -0.065 pp
  Net drop in covered statements: -13 (7293 -> 7280) with unchanged total (19967). Statement identity is unknown without source/diff data.
     -0.065 pp  both      18/21 -> 5/21  github.com/Fantom-foundation/go-opera/valkeystore/signer.go
     +0.005 pp  both      640/859 -> 641/859  github.com/Fantom-foundation/go-opera/evmcore/tx_pool.go
     -0.005 pp  both      83/89 -> 82/89  github.com/Fantom-foundation/go-opera/opera/genesisstore/fileshash/reader_file.go
  ```
- **B → C:**
  ```text
  7278/19967 (36.45%) -> 7280/19967 (36.46%) statements  +0.010 pp
  ```
  (`evmcore/tx_pool.go`: `640/859 -> 641/859`, `dagstreamleecher/leecher.go`: `70/93 -> 71/93`.)

Because `scope_changed` is `false` and the denominator stays `19967` across all three runs, reviewers immediately know the swing is execution variance across the same statement set rather than a dropped file — though counts alone still cannot confirm exact statement identity without source/diff inspection.

---

## 3. Aggregate Masking: `provlift/provlift#41`

In `provlift/provlift`, `.github/workflows/ci.yml` (`go 1.26.6`) runs `go test -race -coverprofile=coverage.out -covermode=atomic ./...` (line 124), enforces a total `>= 80%` threshold via `awk` (line 157), and uploads `coverage.out` via `actions/upload-artifact@v4.6.2` (line 162). Issue [`#41`](https://github.com/provlift/provlift/issues/41) notes that a ~90% total hides weaker packages (flagging `internal/hcledit` at `~76%` locally at the time it was opened).

Inspecting the single saved CI artifact `15992388609` (`coverage`, `20,984` B zip / `171,156` B uncompressed `coverage.out`, expires `2027-03-06`) from run [`47660479908`](https://github.com/provlift/provlift/actions/runs/47660479908) (`1319572344c3e612ca3e1691708861d004fb8303`, `2026-12-06`) with `coverwhy --by-package` shows:

- **Total:** `2985/3339 (89.40%)` statements — comfortably clears the `80%` aggregate floor.
- **Actual lowest package:** **`internal/registry` at `79.34%` (`169/213`)**, driven by `internal/registry/credentials.go` (`72.97%`, `54/74`).
- **Previously flagged package:** `internal/hcledit` moved to **`80.00%` (`224/280`)**.

That single-profile audit illustrates why static per-package checklists drift over time while a single repo-wide floor hides whichever package is currently weakest.

---

## Exact Commands to Reproduce (`coverwhy==0.6.1`, Zero Checkout)

Pinning exact GitHub Actions artifact IDs avoids multi-attempt ambiguity and identical artifact names across runs:

```bash
python3 -m pip install coverwhy==0.6.1

# 1. 0xPolygon/heimdall-v2 (46.6 MB + 44.3 MB; use CLI, not the 10 MiB browser UI)
gh api repos/0xPolygon/heimdall-v2/actions/artifacts/16993273664/zip > h-base.zip
gh api repos/0xPolygon/heimdall-v2/actions/artifacts/17429311913/zip > h-head.zip
unzip -p h-base.zip coverage.out > h-base.out
unzip -p h-head.zip coverage.out > h-head.out
coverwhy h-base.out h-head.out --by-package --strict-scope   # exits 1 (scope_changed)

# 2. VinuChain/VinuChain#31 (identical Go sources; no Go 1.26.12 checkout needed)
gh api repos/VinuChain/VinuChain/actions/artifacts/17805295746/zip > vc-a.zip
gh api repos/VinuChain/VinuChain/actions/artifacts/17831063160/zip > vc-b.zip
gh api repos/VinuChain/VinuChain/actions/artifacts/17831672533/zip > vc-c.zip
unzip -p vc-a.zip cover.prof > vc-a.prof
unzip -p vc-b.zip cover.prof > vc-b.prof
unzip -p vc-c.zip cover.prof > vc-c.prof
coverwhy vc-a.prof vc-b.prof
coverwhy vc-a.prof vc-c.prof
coverwhy vc-b.prof vc-c.prof

# 3. provlift/provlift#41 (single-profile package audit)
gh api repos/provlift/provlift/actions/artifacts/15992388609/zip > pl.zip
unzip -p pl.zip coverage.out > pl.out
coverwhy pl.out --by-package
```

*(For automated fork-safe PR summaries with `permissions: contents: read` and zero tokens, see [`docs/recipes/base-vs-pr.md`](../recipes/base-vs-pr.md) and the [`CoverWhy Coverage Diff` Action on GitHub Marketplace](https://github.com/marketplace/actions/coverwhy-coverage-diff), pinned to immutable `v0.6.1` SHA `54b74a9f630158f0ed34c4eb5ad87196a9c1206f`.)*

---

## Honest Limitations and When Native Tools Suffice

- **Go statement counts only:** no changed-line diff (`--diff` is Python `coverage.py` JSON only and exits `2` on Go coverprofiles), no branch coverage, and no per-function breakdown (file and `--by-package` levels only).
- **Statement identity caveat:** every count-only diff explicitly warns *"Statement identity is unknown without source/diff data."*
- **Workflow and runtime limits:** no custom per-package floor maps (keep `awk` or Go scripts for targeted per-package gates like a dedicated `internal/hcledit` floor), no sticky PR comments (`$GITHUB_STEP_SUMMARY` only), no artifact upload (pair with `actions/upload-artifact`), and Python `3.9+` is required. The offline browser UI caps inputs at `10 MiB` — use the CLI for large `-coverpkg` profiles.
- **When native or SaaS tools are better:** `go tool cover -func` works cleanly when run *inside the matching checkout* and gives function-level percentages. Hosted tools such as Codecov or `octocov` are better fits when you want sticky PR comments, badges, patch coverage, or long-term trend dashboards.

*(See [`docs/adoption-tracker.md`](../adoption-tracker.md) for the transparent distinction between local reproductions like these and genuine external adoption.)*

*AI assistance disclosure: Artifact metadata, commands, and draft prose were assembled and verified with Antigravity / Codex using public GitHub Actions artifacts and `coverwhy==0.6.1` CLI runs.*
