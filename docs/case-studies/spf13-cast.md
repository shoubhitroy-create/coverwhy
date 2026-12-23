# Technical Case Study: Why `spf13/cast` Coverage Jumped **+2.18 pp** While Covered Statements Dropped by **42**

> **Honesty notice:** This is a local, read-only historical analysis of two public commits in [`spf13/cast`](https://github.com/spf13/cast) (`MIT` license). It is **not** an external integration, maintainer endorsement, or user count. No PR or issue was opened on `spf13/cast`.

## Summary
Between commits [`7d6dc0fd`](https://github.com/spf13/cast/commit/7d6dc0fd7b06c5d2fa5635fab1acae42a048e549) and [`cf50f91a`](https://github.com/spf13/cast/commit/cf50f91a5363030896c001046adcbb3808ed36e8), `spf13/cast`'s headline Go coverage jumped from **87.90% to 90.07% (+2.176 pp)** (native `go tool cover -func`: **87.6% to 89.8%**, +2.2 pp).

**CoverWhy shows why that headline number is deceptive:**
- **68.2% of the entire gain (`+1.484 pp` out of `+2.176 pp`)** came from refactoring `number.go` (`191/220 -> 133/145`, **-58 covered statements, -75 total measured statements** — duplicated per-width integer parsing replaced by generic `ToBase`/`ToBaseE` helpers in PR #385 and PR #386).
- **Only `+0.692 pp`** came from real test/feature additions across `cast.go` (`+0.375 pp`), `slice.go` (`+0.204 pp`, PR #369), and `time.go` (`+0.113 pp`, PR #384).
- Overall net covered statements **dropped from `523` to `481` (`-42`)** while total measured statements **dropped from `595` to `534` (`-61`)**.
- **Bonus finding:** `github.com/spf13/cast/internal` sits at **`0/14` (0.00%)** (including generated `timeformattype_string.go`), and `zz_generated.go` sits at `66/76` (86.84%).

## Exact Breakdown (CoverWhy `--by-package`)

```text
523/595 (87.90%) -> 481/534 (90.07%) statements  +2.176 pp
Net covered statements: 523 -> 481 (-42); total measured statements: 595 -> 534 (-61). Statement identity is unknown without source/diff data.

By package:
   +2.176 pp  both      523/581 -> 481/520  github.com/spf13/cast

By file:
   +1.484 pp  both      191/220 -> 133/145  github.com/spf13/cast/number.go
   +0.375 pp  both      19/28 -> 21/28  github.com/spf13/cast/cast.go
   +0.204 pp  both      41/42 -> 50/51  github.com/spf13/cast/slice.go
   +0.113 pp  both      35/38 -> 40/43  github.com/spf13/cast/time.go
```

Weighted `impact_pp` sums **exactly** to `delta_pp`: `1.4839643723 + 0.3745318352 + 0.2039467472 + 0.1133037485 = 2.1757467032 pp`.

### With Generated Files Excluded (`--exclude '*zz_generated.go' --exclude '*_string.go'`)

```text
457/516 (88.57%) -> 415/455 (91.21%) statements  +2.643 pp
Net covered statements: 457 -> 415 (-42); total measured statements: 516 -> 455 (-61). Statement identity is unknown without source/diff data.

By package:
   +2.643 pp  both      457/505 -> 415/444  github.com/spf13/cast

By file:
   +1.852 pp  both      191/220 -> 133/145  github.com/spf13/cast/number.go
   +0.440 pp  both      19/28 -> 21/28  github.com/spf13/cast/cast.go
   +0.226 pp  both      41/42 -> 50/51  github.com/spf13/cast/slice.go
   +0.126 pp  both      35/38 -> 40/43  github.com/spf13/cast/time.go
```

## Native `go tool cover -func` vs Raw Profile / CoverWhy

| Metric | Base (`7d6dc0fd`) | Head (`cf50f91a`) | Delta |
| --- | ---: | ---: | ---: |
| Raw profile / CoverWhy | `523/595` (`87.90%`) | `481/534` (`90.07%`) | `+2.176 pp` |
| `go tool cover -func` | `87.6%` | `89.8%` | `+2.2 pp` |

Both report ~`+2.2 pp`. Neither `go test` nor `go tool cover -func` explains that **`number.go` shrinking by 75 statements** drove over two-thirds of the movement, or that `internal/` contributes `0/14` statements. *(The ~`0.3 pp` level offset between raw profile sums and `go tool cover -func` comes from AST function-extent matching in `cmd/cover`, similarly observed on `spf13/pflag`.)*

## Why This Matters
Deleting duplicated code in `number.go` was a **good** refactor. The problem is that a bare percentage (`87.9% -> 90.1%`) hides *why* the number moved. CoverWhy attributes every percentage point without falsely failing the PR unless you opt into strict gating.

## Exact Commands to Reproduce
Verified on `go1.24.3 linux/amd64`, Python `3.12.16`, and CoverWhy `v0.5.0` / `main` (`bc0939f`).

```bash
git clone https://github.com/spf13/cast.git /tmp/cast-case
mkdir -p /tmp/cast-base /tmp/cast-head
git -C /tmp/cast-case archive 7d6dc0fd7b06c5d2fa5635fab1acae42a048e549 | tar -x -C /tmp/cast-base
git -C /tmp/cast-case archive cf50f91a5363030896c001046adcbb3808ed36e8 | tar -x -C /tmp/cast-head

(cd /tmp/cast-base && CGO_ENABLED=0 go test -coverprofile=/tmp/cast-base.out ./...)
(cd /tmp/cast-head && CGO_ENABLED=0 go test -coverprofile=/tmp/cast-head.out ./...)

python3 -m pip install https://github.com/shoubhitroy-create/coverwhy/archive/refs/tags/v0.5.1.zip

coverwhy /tmp/cast-base.out /tmp/cast-head.out --by-package
coverwhy /tmp/cast-base.out /tmp/cast-head.out --exclude '*zz_generated.go' --exclude '*_string.go' --by-package
coverwhy /tmp/cast-head.out
```

*AI assistance disclosure: Generated and verified with Antigravity / Codex using raw `go test -coverprofile` outputs and CoverWhy CLI runs.*
