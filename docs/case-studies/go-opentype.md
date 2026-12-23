# Technical Case Study: Why `go-opentype/opentype` Printed `100.0%` When `8,468 / 8,470` Statements Were Covered

> **Honesty notice:** This is a local, read-only reproduction at a pinned public commit in [`go-opentype/opentype`](https://github.com/go-opentype/opentype) related to issue [`#74`](https://github.com/go-opentype/opentype/issues/74). It is **not** an external integration, endorsement, or user count.

## Summary
At commit [`f8afc6e8`](https://github.com/go-opentype/opentype/commit/f8afc6e80206608532b629b14159e9ad7a0fadcc), Go's native coverage summary rounds `8,468 / 8,470` (`99.976387%`) up to **`100.0%`**:

- `go test -covermode=set ./...` prints: **`coverage: 100.0% of statements`**
- `go tool cover -func` total line prints: **`100.0%`**
- Passing that rounded string to `printf '%.0f' "100.0"` produces **`100`**, so a rounded CI check passes even though **2 statements are uncovered**.

CoverWhy checks thresholds using exact Python `Fraction` arithmetic against deduplicated raw block counts, so `--min-coverage 100` exits **`1`** with:

```text
Threshold failed: coverage 99.98% (8468/8470) is below minimum 100.00%
```

*(Note: issue `#74` originally reported `99.7%` and two `0.0%` functions at an earlier commit. On `f8afc6e8`, the exact same rounding mechanism still masks 2 uncovered statements.)*

## Native Go Output vs Independent Count vs CoverWhy

| Source | Reported Result | Gate (`100%`) |
| --- | --- | --- |
| `go test -covermode=set -coverprofile=... ./...` | `100.0% of statements` | Passes falsely if parsed as float/int |
| `go tool cover -func` (`total:`) | `100.0%` (`printf '%.0f'` → `100`) | Passes falsely |
| Non-100% functions from `go tool cover -func` | `controlbox.go:77: GlyphControlBox` (`95.7%`), `math.go:707: MathKernUnits` (`93.3%`) | Shows uncovered functions exist |
| Independent deduplicated raw block count (`5,358` blocks) | **`8,468 / 8,470` (`99.976387%`)** | Fails (`2` uncovered statements) |
| CoverWhy `--min-coverage 100` | `8,468 / 8,470` (`99.98%`, exact `Fraction`) | **Exit `1`** |

Exact uncovered blocks identified in the raw profile:
- `github.com/go-opentype/opentype/controlbox.go:102.4,103.1` (`stmts=1`)
- `github.com/go-opentype/opentype/math.go:724.3,725.1` (`stmts=1`)

## When Native Tooling Is Simpler
You do **not** need CoverWhy solely to avoid floating-point rounding on a single Go profile. A small inline script (e.g., deduplicating `(file, start, end)` blocks in `awk` and checking `covered == total`) achieves the same exact `100%` gate with zero extra dependencies or GitHub Actions. CoverWhy becomes worthwhile when you also want file/package diff attribution, `--exclude` filters, scope-change detection, multi-module checks, or static HTML job summaries.

## Exact Commands to Reproduce
Verified with `go version go1.27.1 linux/amd64` and Python `3.12.16`:

```bash
git clone https://github.com/go-opentype/opentype.git /tmp/opentype-repro
cd /tmp/opentype-repro
git checkout --detach f8afc6e80206608532b629b14159e9ad7a0fadcc

CGO_ENABLED=0 GOWORK=off go test -covermode=set -coverprofile=/tmp/opentype.out ./...
go tool cover -func=/tmp/opentype.out | grep -v "100.0%"

# CoverWhy exact Fraction threshold check (exits 1):
coverwhy /tmp/opentype.out --min-coverage 100 --json
```

*AI assistance disclosure: Reproduced and drafted with Antigravity / Codex using raw `go test -coverprofile` outputs and CoverWhy CLI runs.*
