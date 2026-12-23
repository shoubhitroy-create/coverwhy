# CoverWhy

Did coverage improve, or did an untested file drop out?

[**Try the live demo**](https://shoubhitroy-create.github.io/coverwhy/) · [Download v0.3.0](https://github.com/shoubhitroy-create/coverwhy/archive/refs/tags/v0.3.0.zip) · [Tests](https://github.com/shoubhitroy-create/coverwhy/actions/workflows/tests.yml) · [Changelog](CHANGELOG.md) · [Contribute](CONTRIBUTING.md)

Compare two Go coverage profiles by file and package — or inspect a single profile — with zero runtime dependencies and no external services. The included example goes from 40% to 80% with **zero extra statements covered**: ten uncovered statements disappeared from the second report.

## Why CoverWhy exists

Aggregate Go coverage deltas hide real causes:

- **Generated files skew totals** ([`golang/go#77306`](https://github.com/golang/go/issues/77306)) — filter them consistently with `--exclude`.
- **Multi-module repositories silently drop profiles** ([`golang/go#59480`](https://github.com/golang/go/issues/59480)) — compare directories directly with `coverwhy base_dir/ head_dir/` to flag missing reports.
- **Packages without tests are omitted in Go 1.20+** ([`golang/go#58770`](https://github.com/golang/go/issues/58770)) — `scope_changed` and `--strict-scope` highlight disappeared files immediately.
- **Duplicate/split cover blocks** ([`golang/go#80974`](https://github.com/golang/go/issues/80974)) — exact `(file, start, end)` ranges are deduplicated rather than double-counted.

## Browser (offline, zero upload)

Open the [live browser UI](https://shoubhitroy-create.github.io/coverwhy/) or open `docs/index.html` locally.

- Drag and drop two profiles to compare, or drop a single profile to inspect it sorted lowest coverage first.
- Toggle **By file** / **By package**, search paths, and filter to **Scope only** or **Regressions only**.
- Optional **Normalize separators (`\` → `/`)** with collision detection and **Exclude globs** (e.g. `*.pb.go, *_gen.go`).
- Export **JSON** (matching `coverwhy.compare()`) or a **standalone static HTML report** locked down by CSP (`default-src 'none'`).
- Strict Content-Security-Policy with zero external requests. Use the CLI for profiles over 10 MiB.

## Install the CLI

With Python 3.9+ in a virtual environment (zero runtime dependencies):

```bash
python3 -m pip install https://github.com/shoubhitroy-create/coverwhy/archive/refs/tags/v0.3.0.zip
coverwhy --version
```

## CLI usage

### Compare two profiles

```bash
python3 coverwhy.py examples/base.out examples/head.out
```

```text
8/20 (40.00%) -> 8/10 (80.00%)  +40.000 pp
File lists differ. Check build tags, package filters, renames and deletions.
  +40.000 pp  base-only 0/10 -> 0/0  app/db/db.go
```

### Inspect a single profile

```bash
coverwhy cover.out
coverwhy cover.out --min-coverage 80 --html report.html
```

Lists total coverage, per-package coverage, and per-file coverage sorted lowest first. Files and packages with no measurable statements appear last as `0/0`, with coverage shown as `N/A` (`null` in JSON). A profile with no measurable statements at all is rejected.

### Options

| Flag | Description |
| --- | --- |
| `--json` | Emit machine-readable JSON (keeps backward-compatible keys `before`, `after`, `delta_pp`, `scope_changed`, `files`) |
| `--by-package` | Include statement-weighted per-package deltas (`packages` key in JSON) whose `impact_pp` sums exactly to `delta_pp` |
| `--exclude GLOB` | Exclude matching files before scoring (repeatable, e.g. `--exclude '*.pb.go' --exclude '*_gen.go'`) |
| `--normalize-separators` | Compare `\` and `/` as equivalent (fails exit 2 on collisions within either profile) |
| `--strict-scope` | Exit 1 when file lists (or directory profile lists) differ |
| `--min-coverage PCT` | Exit 1 if coverage percent is below `PCT` (`0..100`, exact `Fraction` math) |
| `--max-drop-pp PP` | Exit 1 if coverage drops by more than `PP` percentage points (`>=0`, exact `Fraction` math) |
| `--html FILE` | Write a standalone, `html.escape()`'d, CSP-locked static HTML report (no scripts) |
| `--version` | Print version and exit |

Exit codes: `0` pass, `1` `--strict-scope` or threshold failure, `2` invalid input or argument error.

### Multi-module directories

```bash
coverwhy base_dir/ head_dir/ --by-package --strict-scope --html report.html
```

Scans `*.out` and `*.cov` recursively in both directories, explicitly flags `missing_in_head` and `missing_in_base`, and compares every matched profile independently. New candidate profiles are also read and validated: their `[covered, total]` counts appear in JSON under `head_only_totals`.

In directory mode, `--min-coverage` applies to **each candidate profile**, including newly added ones, after exclusions. A new module at 0% fails an 80% minimum even if existing modules pass. `--max-drop-pp` compares only matched profiles: a missing baseline is not 0% coverage. A minimum with no candidate profiles, or a drop limit with no matched profiles, exits 2 (nothing to measure). Without these flags, missing counterparts remain scope notices; use `--strict-scope` if they should fail the check. The [example workflow](examples/multi-module.yml) discovers tracked modules separately in each revision (excluding `vendor` and `testdata`), so adding or removing an entire module appears in the report even without a root `go.mod`.

## GitHub Action

[Recipe: show Go coverage on a pull request without enforcing a target](docs/recipes/base-vs-pr.md).

[Copy this pull request workflow](examples/pull-request.yml) into `.github/workflows/coverwhy.yml`, or add this step to an existing job that already produces coverage profiles:

```yaml
- uses: shoubhitroy-create/coverwhy@v0.3.0
  id: coverage
  with:
    base: base.out
    head: head.out
    by-package: 'true'
    exclude: |
      *.pb.go
      *_gen.go
    min-coverage: '80'
    max-drop-pp: '1.0'
```

Requires Bash and Python 3.9+. Runs safely on fork PRs with `contents: read` and writes bounded, `html.escape()`'d Markdown tables (max 30 rows, 200-char paths) to `$GITHUB_STEP_SUMMARY`. For reproducible builds, pin the action to a full commit SHA.

### Inputs

| Input | Default | Description |
| --- | --- | --- |
| `base` | `''` | Baseline profile path (omit for single-profile mode) |
| `head` | *(required)* | Candidate or single profile path |
| `strict-scope` | `'false'` | Fail when file lists differ |
| `normalize-separators` | `'false'` | Compare `\` and `/` as equivalent |
| `by-package` | `'false'` | Include statement-weighted per-package deltas |
| `exclude` | `''` | Newline-separated glob patterns to exclude |
| `min-coverage` | `''` | Minimum coverage percent (`0..100`, exact decimal) |
| `max-drop-pp` | `''` | Maximum drop in percentage points (`>=0`, exact decimal) |

### Outputs

| Output | Description |
| --- | --- |
| `delta-pp` | Change in percentage points (empty in single-profile mode) |
| `scope-changed` | Whether file lists differ (`true`/`false`) |
| `before-pct` | Baseline percentage (empty in single-profile mode) |
| `after-pct` | Candidate or single-profile percentage |
| `threshold-failed` | Whether `min-coverage` or `max-drop-pp` failed (`true`/`false`) |

## Reading the numbers

One percentage point (pp) is the difference between 40% and 41%. For each file or package we subtract the baseline coverage fraction times its change in statement count from its change in covered statements, divide by the new total statements, and multiply by 100. Contributions sum exactly to `delta_pp` before rounding.

Exact duplicate ranges `(file, start, end)` count once if any execution hit them. Supports `set`, `count`, and `atomic` modes. Empty measurements are rejected.

## Development & tests

```bash
python3 -m unittest -v
PYTHONPATH=. python3 tests/browser.py
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines.
