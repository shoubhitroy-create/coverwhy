# 5-Minute Quickstart: Go & Python GitHub Actions

Add explainable coverage diffs to pull requests in under five minutes — **no external service, no upload token, no PR comment permissions, and safe on fork PRs**.

> **Live on [GitHub Marketplace](https://github.com/marketplace/actions/coverwhy-coverage-diff):** Marketplace's `@v0.6.4` tag is valid; examples below pin to immutable `v0.6.4` commit `3c348968d019f052c1a48a5209b70c7186bc3d2c` (Action runtime `summary.py` is identical to `v0.6.1` `54b74a9f630158f0ed34c4eb5ad87196a9c1206f` and `v0.6.0` `506a73622a030311cc070c101f8298998ffa1fb4`). Keep your existing coverage gate unchanged while trying CoverWhy as an advisory summary. To roll back, delete the workflow file — nothing else in your repo is modified. Prefer no CI changes first? Drop two saved reports into the [offline browser demo](https://shoubhitroy-create.github.io/coverwhy/) (no uploads). *(For Go-only `v0.3.0`, use `025280ccfa6357d0bfce32b8f032ce2af0e984c0`.)*

---

## Option 1: Go (single module)

Save as `.github/workflows/coverwhy.yml`:

```yaml
name: Coverage diff (Go)
on: pull_request
permissions:
  contents: read
jobs:
  coverage:
    runs-on: ubuntu-latest
    timeout-minutes: 15
    steps:
      - uses: actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683 # v4.2.2
        with:
          ref: ${{ github.event.pull_request.base.sha }}
          path: baseline
          persist-credentials: false
      - uses: actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683 # v4.2.2
        with:
          repository: ${{ github.event.pull_request.head.repo.full_name }}
          ref: ${{ github.event.pull_request.head.sha }}
          path: candidate
          persist-credentials: false
      - uses: actions/setup-go@d35c59abb061a4a6fb18e82ac0862c26744d6ab5 # v5.5.0
        with:
          go-version-file: candidate/go.mod
          cache: false
      - name: Measure baseline
        working-directory: baseline
        run: go test -coverprofile=../base.out ./...
      - name: Measure PR head
        working-directory: candidate
        run: go test -coverprofile=../head.out ./...
      - name: Explain coverage change
        uses: shoubhitroy-create/coverwhy@3c348968d019f052c1a48a5209b70c7186bc3d2c # v0.6.4
        with:
          base: base.out
          head: head.out
          by-package: 'true'
          # Optional filters and gates:
          # exclude: |
          #   *.pb.go
          #   *_gen.go
          # min-coverage: '80'
          # max-drop-pp: '1.0'
```

Open the PR's **Actions → Coverage diff (Go) → Summary** to see the base/head totals, factual verdict (real gain vs dropped untested code), per-package deltas, and top 30 changed files.

For repositories with multiple `go.mod` files (including nested modules or repos with no root `go.mod`), use [`examples/multi-module.yml`](../examples/multi-module.yml) and [`docs/recipes/base-vs-pr.md`](recipes/base-vs-pr.md). Go mode compares statement counts by file/package (no changed-line diff or branch coverage). Did it help explain an actual coverage change? Optional feedback: [Discussion `#30`](https://github.com/shoubhitroy-create/coverwhy/discussions/30).

---

## Option 2: Python (`coverage.py` JSON)

Save as `.github/workflows/coverwhy-python.yml`:

```yaml
name: Coverage diff (Python)
on: pull_request
permissions:
  contents: read
jobs:
  coverage:
    runs-on: ubuntu-latest
    timeout-minutes: 15
    steps:
      - uses: actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683 # v4.2.2
        with:
          ref: ${{ github.event.pull_request.base.sha }}
          path: baseline
          persist-credentials: false
      - uses: actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683 # v4.2.2
        with:
          repository: ${{ github.event.pull_request.head.repo.full_name }}
          ref: ${{ github.event.pull_request.head.sha }}
          path: candidate
          persist-credentials: false
      - uses: actions/setup-python@42375524e23c412d93fb67b49958b491fce71c38 # v5.4.0
        with:
          python-version: '3.12'
      - name: Measure baseline
        working-directory: baseline
        run: |
          set -euo pipefail
          python -m venv .venv
          .venv/bin/pip install --quiet coverage pytest
          .venv/bin/pip install --quiet .
          .venv/bin/coverage run -m pytest
          .venv/bin/coverage json -o ../base.json
      - name: Measure PR head
        working-directory: candidate
        run: |
          set -euo pipefail
          python -m venv .venv
          .venv/bin/pip install --quiet coverage pytest
          .venv/bin/pip install --quiet .
          .venv/bin/coverage run -m pytest
          .venv/bin/coverage json -o ../head.json
      - name: Explain coverage change
        uses: shoubhitroy-create/coverwhy@3c348968d019f052c1a48a5209b70c7186bc3d2c # v0.6.4
        with:
          base: base.json
          head: head.json
          format: coverage-py
          by-package: 'true'
          # Optional filters and gates:
          # exclude: |
          #   tests/*
          #   */migrations/*
          # min-coverage: '80'
          # max-drop-pp: '1.0'
```

> **Keep your current coverage policy.** These steps use the repo's existing coverage configuration, including file selection, exclusions and branch settings. If comparison shows the same files under two different checkout roots, set `relative_files = true` in that existing configuration on both sides and regenerate both reports. Preserve your existing measurements; do not replace the configuration just to make paths match.

---

## Option 3: Already generating profiles in CI?

For an advisory first look, add this step after your tests write the report (Go or Python). With only a current report it shows a snapshot, **not a change**. Add `base` later when you have a comparable earlier report.

```yaml
- uses: shoubhitroy-create/coverwhy@3c348968d019f052c1a48a5209b70c7186bc3d2c # v0.6.4
  with:
    head: coverage.json   # or cover.out (auto-detected)
    by-package: 'true'
    # min-coverage: '80'  # optional: enable only when you intend to enforce a gate
```

## Security checklist (built into both workflows)
- `on: pull_request` (never `pull_request_target`)
- `permissions: contents: read` (never `pull-requests: write`)
- `persist-credentials: false` on every checkout
- Full 40-character commit SHA pinning for third-party actions
- Zero secrets or hosted coverage tokens
- Bounded, HTML-escaped Markdown tables (`<= 30` rows, `<= 200`-char paths) written to `$GITHUB_STEP_SUMMARY`

## Large repositories: cached baseline workflow (optional)

To avoid rerunning the full baseline test suite on every PR, see [`docs/cached-baseline.md`](cached-baseline.md) for copyable Go and Python workflows that cache immutable, SHA-256-verified baseline bundles per commit with explicit fallback and fork-safe read-only permissions.
