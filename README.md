# CoverWhy

**Find out what changed in your tests and coverage.** Give CoverWhy the reports your test runner and coverage tools wrote. It groups related failures, reports missing evidence and explains changes in coverage counts. It runs locally, needs no account, and uses no AI.

**Release boundary:** this source checkout contains the reviewed next-major package candidate. The v0.8.0 links, Action pins and installation examples below refer to the already published historical release; verify the [release tag](https://github.com/shoubhitroy-create/coverwhy/releases) and [PyPI package](https://pypi.org/project/coverwhy/) before installing or advertising a newer public version. The candidate feature set is not evidence that a new package, hosted dashboard, editor extension or live demo has been published.

```text
$ coverwhy-tests diagnose results.xml
14 of 100 tests failed. 12 of them report the same error: ConnectionRefusedError: [Errno 111] Connection refused: orders-db at 127.0.0.1:<port>.
```

**Try a saved test report (no install).** Open the [live page](https://shoubhitroy-create.github.io/coverwhy/#one), choose **One test report**, and select your existing JUnit XML file(s). For coverage reports, choose **Coverage**. For a version-matched offline copy, open `docs/index.html` from the matching release checkout. Files stay in your browser.

| You have | Command | You learn |
| --- | --- | --- |
| One test report | `coverwhy-tests diagnose results.xml` | Which failures belong together, where to start, whether the report looks complete |
| Two test runs | `coverwhy-tests compare old.xml new.xml` | What broke, what was fixed, what is skipped or missing |
| Several test runs | `coverwhy-tests history a.xml b.xml c.xml` | Which tests fail again and again, or change back and forth |
| Two coverage reports | `coverwhy old.json new.json --explain` | Whether more code was tested, or less was measured |
| Tests and coverage | `coverwhy-tests changes --tests old.xml new.xml --coverage old.json new.json` | One summary for a pull request |

> The `coverwhy-tests` commands in this table are part of the **published v0.8.0 package**. [How to try them, how to get a report from your test runner, and the limits](docs/test-reports.md). [What changes for users of 0.7.2](docs/migration-v0.8.0.md). The coverage comparison is in the published version.

**Experimental local product capabilities in v0.8.0:** the package contains an optional offline `coverwhy-platform` launcher, doctor, saved CI/PR evidence workflows, selected browser previews and specialist saved-report diagnostics. [Start here](docs/product-platform-preview.md) · [50 additional use cases](docs/50-local-use-cases.md) · [Support and release boundaries](docs/product-support-and-release.md). These are experimental local capabilities. The separate VS Code extension still requires source and is not installed by pip; this release does not announce a new Marketplace listing or guarantee every specialist workflow is available on the live web page.

CoverWhy adds an explanation next to your test runner and CI checks. It does not replace them, and it does not claim to know why a test failed.

## Local coverage policy and CI evidence (next package candidate)

`coverwhy-check` evaluates local project and changed-line coverage gates per suite and per path from saved Go, coverage.py JSON, LCOV, Cobertura or JaCoCo reports. It uses local baseline snapshots and shows carryforward as historical evidence only, never as current coverage. Separate opt-in branch-outcome and function-entry gates require their own supported evidence. An LCOV source section without branch records is unknown for branch gates, even if another file contains branch records. [Coverage policy](docs/coverage-policy.md) · [Trusted policy in CI](docs/policy-trust.md) · [Dry-run Codecov configuration migration](docs/codecov-migration.md).

The reviewed next-major package candidate declares the `coverwhy-check`, `coverwhy-migrate` and `coverwhy-ci` console commands. They are not part of the historical published v0.8.0 package. Use the matching trusted candidate wheel or source checkout until a corresponding newer published artifact is confirmed. Keep your native test result and existing CI gates. The migration translator reports unsupported/approximate settings; it is not a hosted Codecov replacement or a parity claim.

The candidate also declares packaged commands for [local coverage and test history](docs/local-history.md) (`coverwhy-history`), [advisory GNU gcov text and explicit JSON v1/v2 comparison](docs/gcov-text-preview.md) (`coverwhy-gcov`), [local CI workflows](examples/workflows/README.md) (`coverwhy-ci`), and grouped JaCoCo report review (`coverwhy-jacoco-groups`). The [fully-covered changed-line preview](docs/fully-covered-changed-lines.md) remains separately bounded. The latter does not infer branchlessness from LCOV zero-only branch summaries: selected sections without branch records leave its full-line score unavailable, even when ordinary line coverage is known.

## Local portfolio and PR review (next package candidate)

The candidate includes five separate portfolio analysis commands and a preparation command:
`coverwhy-portfolio-coverage`, `coverwhy-portfolio-trend`,
`coverwhy-portfolio-tests`, `coverwhy-portfolio-timing`,
`coverwhy-portfolio` and `coverwhy-portfolio-prepare`.
They use explicit caller-selected local observations; missing or incompatible
evidence is withheld, not converted into a passing result. Coverage formats and
measurement units remain distinct. The local
`coverwhy-pr-check-preview` and `coverwhy-pr-local-summary` commands prepare
review evidence without posting a hosted check or executing a native test run.

Some additional workflows remain source-only previews, including the separate
VS Code extension, local service reader and other specialist adapters. They are
not implied by a Python package installation. The reviewed package inventory
is defined by [pyproject.toml](pyproject.toml) and the [wheel manifest](tests/platform_package_manifest.json).
See [support boundaries](docs/product-support-and-release.md) for release and
hosted-verification limits. Keep your native tests and CI authoritative.

## Why did coverage change?

A coverage percentage can go up without any more code being tested. Compare two reports and CoverWhy tells you what happened, in plain words.

The demo's first example: coverage goes from **40% to 80%**, and the answer is:

> The percentage increased because less code was measured. The number of covered statements did not increase.

(Covered statements `8 -> 8`; measured statements `20 -> 10`, because an uncovered file is missing from the new report.)

[**Try the live demo**](https://shoubhitroy-create.github.io/coverwhy/) · [**How to try it, no install**](https://github.com/shoubhitroy-create/coverwhy/blob/main/docs/try-it.md) · [**What should I check next?**](docs/read-a-first-result.md) · [**GitHub Action Quickstart**](https://github.com/shoubhitroy-create/coverwhy/blob/main/docs/quickstart.md) · [**Marketplace**](https://github.com/marketplace/actions/coverwhy-coverage-diff) · [**Troubleshooting & FAQ**](https://github.com/shoubhitroy-create/coverwhy/blob/main/docs/troubleshooting.md) · [**Tester Program**](https://github.com/shoubhitroy-create/coverwhy/blob/main/docs/tester-program.md) · [**Case Studies**](https://github.com/shoubhitroy-create/coverwhy/tree/main/docs/case-studies) · [Changelog](https://github.com/shoubhitroy-create/coverwhy/blob/main/CHANGELOG.md) · [Contribute](https://github.com/shoubhitroy-create/coverwhy/blob/main/CONTRIBUTING.md)

Compare two coverage profiles by file and package — or inspect a single profile — with zero runtime dependencies and no external services.

Supports:
- **Go coverprofiles** (`.out`, `.cov`) — unit: **statements**
- **Python `coverage.py` JSON** (`.json`, format versions 2 & 3, including `coverage.py < 7.13.1` `executed_lines` overlap/non-statement compatibility and 5.x/6.x JSON with `meta.version`/`meta.branch_coverage`) — unit: **executable lines** *(executable-line coverage only; branch data is detected and flagged, not merged into the metric)*
- **LCOV tracefiles** and **Cobertura XML** — unit: **lines** *([line coverage limits](#lcov-and-cobertura))*
- **Optional `coverwhy-tests` CLI/API for JUnit XML** (new in `0.6.0`) — the strict form compares reported test outcomes and single-run durations between revisions without coverage data. Verified with `pytest`, Node's built-in JUnit reporter, Maven Surefire, and `go-junit-report`; see [`docs/test-health.md`](https://github.com/shoubhitroy-create/coverwhy/blob/main/docs/test-health.md). The standalone command is stricter about totals than advisory `--tests`; see the producer table for what was checked.

Because Go statement coverage and Python executable-line coverage are different metrics, CoverWhy labels units explicitly and rejects mixed comparisons. In count-only mode, every diff prints a net-count verdict warning that line/statement identity is unknown without source/diff data (e.g., *"Net covered executable lines unchanged (5 -> 5); total measured executable lines dropped by 8 (14 -> 6). Line identity is unknown without source/diff data."*). For exact Python line-level attribution, pass the optional `--diff PATCH` (and `--source-root DIR` for multiline continuations).

The included Go example (`examples/base.out`, `examples/head.out`) is the 40% to 80% case above. The included real `coverage.py` Python example jumps from **35.71% to 83.33%** with zero extra lines executed (8 uncovered lines in `app/db.py` disappeared).

```yaml
# Advisory PR summary (permissions: contents: read — zero tokens, no uploads, fork-safe):
- uses: shoubhitroy-create/coverwhy@7c06e37141d3890e4bc4a6b336314a750ff4a35e # v0.8.0
  with:
    base: base.out   # or base.json (format auto-detected; omit base for single-profile check)
    head: head.out   # or head.json
    by-package: 'true'
```

*(Live on [GitHub Marketplace](https://github.com/marketplace/actions/coverwhy-coverage-diff) · [PyPI](https://pypi.org/project/coverwhy/) · [Offline Browser Demo](https://shoubhitroy-create.github.io/coverwhy/). The published v0.8.0 Go comparison is statement-count only — no changed-line diff or branch coverage in that route.)*

See [which report producers were checked, and how](https://github.com/shoubhitroy-create/coverwhy/blob/main/docs/formats.md) and [five worked examples on real projects](https://github.com/shoubhitroy-create/coverwhy/blob/main/examples/diagnosis-demos/README.md), including where another tool is the better choice.

## Case studies (local read-only reproductions)
- [**`spf13/cast`**](https://github.com/shoubhitroy-create/coverwhy/blob/main/docs/case-studies/spf13-cast.md) — headline Go coverage jumped **+2.18 pp** while net covered statements dropped by **42** (`523/595 -> 481/534`).
- [**`go-opentype/opentype`**](https://github.com/shoubhitroy-create/coverwhy/blob/main/docs/case-studies/go-opentype.md) — `go test` printed **`100.0%`** while `8,468 / 8,470` (`99.976%`) statements were covered; CoverWhy `--min-coverage 100` exits `1`.
- [**Public Go CI artifacts trio**](https://github.com/shoubhitroy-create/coverwhy/blob/main/docs/case-studies/go-ci-artifacts-trio.md) — independent `coverwhy==0.6.1` reproductions from public CI artifacts covering denominator filter shifts (`0xPolygon/heimdall-v2`: `+1.216 pp` masking `-275` covered statements), same-source drift (`VinuChain/VinuChain#31`), and aggregate masking (`provlift/provlift#41`).
- [**`coverage.py < 7.13.1` compatibility (`cj81499/advent-of-code`)**](https://github.com/shoubhitroy-create/coverwhy/blob/main/docs/case-studies/python-coverage-compatibility.md) — real-world root-cause fix matching `coveragepy/coveragepy#2105` across CLI, `pydiff`, and browser.

*(See [`docs/adoption-tracker.md`](https://github.com/shoubhitroy-create/coverwhy/blob/main/docs/adoption-tracker.md) for the transparent distinction between local validations and genuine external adoption.)*

## Why CoverWhy exists

Aggregate coverage deltas hide real causes:

- **Dropped or deleted untested files** — `scope_changed` and `--strict-scope` flag removed/added files immediately (Go 1.20+ also omits packages without tests: [`golang/go#58770`](https://github.com/golang/go/issues/58770)).
- **Excluded lines (`# pragma: no cover`)** — Python JSON comparisons track `excluded_lines` counts per file/package so reviewers see when uncovered lines were excluded rather than tested.
- **Generated files skew totals** ([`golang/go#77306`](https://github.com/golang/go/issues/77306)) — filter them consistently with `--exclude`.
- **Multi-module repositories silently drop profiles** ([`golang/go#59480`](https://github.com/golang/go/issues/59480)) — compare directories directly with `coverwhy base_dir/ head_dir/` to flag missing reports and show totals for newly added modules.
- **Duplicate/split cover blocks** ([`golang/go#80974`](https://github.com/golang/go/issues/80974)) — Go exact `(file, start, end)` ranges are deduplicated; Python JSON rejects duplicate object keys, non-standard `NaN`/`Infinity` constants, and impossible line overlaps (`executed & missing`, `missing & excluded`, and `executed & excluded` on `coverage.py >= 7.13.1` or unversioned reports).

## Browser (offline, zero upload)

Open the [live browser UI](https://shoubhitroy-create.github.io/coverwhy/) or open `docs/index.html` locally.

For PHP projects, see [the PHPUnit report workflow](docs/phpunit-diagnostics.md) for saving and comparing JUnit and Cobertura reports.

The browser and CLI both compare Go, coverage.py JSON, LCOV and Cobertura reports. The page also reads JUnit test reports: one run, two runs, or tests and coverage together. Choose **Coverage** for the steps below.

- Press **Try the demo**, or pick an example: less code measured (40% to 80%), more code measured (80% to 40%), same percentage with changed counts, or a real regression. Python examples are under **More examples**.
- Choose or drop a **Previous report (optional)** and a **Current report**: Go coverprofile, coverage.py JSON, LCOV or Cobertura XML. Both must be the same format.
- The result starts with a plain-language diagnosis and one next step. It is the same diagnosis as the CLI's `--explain` option. A change in what was measured is never shown in green.
- Open **Show files and packages** for search, **Scope only** and **Regressions only** filters; **Options** has format, separator normalisation and exclude globs.
- Export **JSON** or a **standalone static HTML report** locked down by CSP (`default-src 'none'`).
- Zero external requests. Use the CLI for reports over 10 MiB.

## Install the CLI

With Python 3.9+ in a virtual environment (zero runtime dependencies), the following reproducible example installs the historical published `0.8.0` release. It does not install the expanded next-major candidate. For a reviewed newer local wheel, follow the [local build and installation guide](docs/product-platform-preview.md); do not assume that a new public tag exists until its publication is verified. Do not use the optional `coverwhy-baseline fetch-artifact` command below v0.6.3; the standalone coverage comparison Action and local report comparison do not use that command.

```bash
# From PyPI (recommended):
python3 -m pip install coverwhy==0.8.0

# Or from the v0.8.0 GitHub release tag archive:
python3 -m pip install https://github.com/shoubhitroy-create/coverwhy/archive/refs/tags/v0.8.0.zip
coverwhy --version   # expected: coverwhy 0.8.0
```
*(Check availability on [GitHub Releases](https://github.com/shoubhitroy-create/coverwhy/releases) or [PyPI](https://pypi.org/project/coverwhy/). Rollback: `<venv>/bin/pip uninstall coverwhy` or `pipx uninstall coverwhy`.)*

## CLI usage

After installing the CLI, run `coverwhy base.out head.out` with your own Go reports. For Python, use `coverwhy base.json head.json`. The following examples that mention `coverwhy.py` or `examples/` require the root of a trusted source checkout. Running the script uses the checkout’s code. To test the installed version, use the `coverwhy` command with the same report paths.

### Go coverprofiles

```bash
python3 coverwhy.py examples/base.out examples/head.out
```

```text
8/20 (40.00%) -> 8/10 (80.00%) statements  +40.000 pp
Net covered statements unchanged (8 -> 8); total measured statements dropped by 10 (20 -> 10). Statement identity is unknown without source/diff data.
File lists differ. Check build tags, package filters, renames and deletions.
  +40.000 pp  base-only 0/10 -> 0/0  app/db/db.go
```

### Python `coverage.py` JSON

Generate a JSON report from your Python test run (no extra CoverWhy dependencies needed):

```bash
coverage run -m pytest
coverage json -o coverage.json
```

Compare two revisions (real `coverage.py 7.18.0` fixtures included):

```bash
python3 coverwhy.py examples/python-base.json examples/python-head.json --by-package
```

```text
5/14 (35.71%) -> 5/6 (83.33%) executable lines  +47.619 pp
Net covered executable lines unchanged (5 -> 5); total measured executable lines dropped by 8 (14 -> 6). Line identity is unknown without source/diff data.
File lists differ. Check --source, --omit, exclusions, renames and deletions.

By package:
  +47.619 pp  both      5/14 -> 5/6  app

By file:
  +47.619 pp  base-only 0/8 -> 0/0  app/db.py
```

Inspect a single Python report (sorted lowest coverage first; empty files like `__init__.py` show `N/A`):

```bash
python3 coverwhy.py examples/python-base.json --min-coverage 35 --html py-report.html
```

### Optional source-aware Python diff (`--diff` / `--source-root`)

Count-only comparison cannot tell whether equal counts mean unchanged coverage (e.g., base covers lines `{1,2}` and head covers `{3,4}`). For Python `coverage.py` JSON reports, pass a Git unified diff to classify exact line identities:

```bash
git diff -M base_rev head_rev > pr.patch
coverwhy base.json head.json --diff pr.patch --source-root . --json
```

What `--diff` distinguishes:
- **Changed lines:** `changed_covered`, `changed_missed`, `changed_excluded`, and `changed_unmapped` (never counted as covered; `changed_line_coverage_pct` is `null` / `N/A` when any changed line is unmapped or no changed lines map to coverage data — never faked as `100%`).
- **Existing mapped lines:** `existing_newly_covered`, `existing_lost_coverage`, `newly_excluded`, and `no_longer_excluded` across unchanged code, line-number shifts, and Git renames (`-M`).
- **Deleted lines:** `deleted_covered`, `deleted_missed`, and `deleted_excluded`.
- **Legacy report identity:** If coverage.py < 7.13.1 reports more executed lines than its exact covered-statement count, the counts remain exact but those executed line identities are ambiguous. They are not credited in changed, existing, or deleted line metrics; regenerate both reports with coverage.py >= 7.13.1 for precise identities.
- **Multiline continuations:** `coverage.py` can report a multiline statement at a single line. Without `--source-root`, non-start added lines stay `changed_unmapped`. With `--source-root DIR` (path-traversal guarded), CoverWhy checks that supplied head source matches patch context and additions, uses Python's `ast` and `tokenize` to map safe continuations to their enclosing statement start, and records each inference in `multiline_mappings`. Reaching a statement does not prove a continuation expression was evaluated (e.g. short-circuit operands); such lines remain unmapped. A mismatch is an input error. Source verification rejects a linked or reparse-point source root, linked/reparse-point candidate path components, and multiply linked source files rather than certifying their identity. Source verification uses the protected reader for an explicit unlinked local path, including its ancestors, with an 8 MiB per-source limit; use the actual root path rather than an alias. It refuses unsafe/private path components. This is not an atomic snapshot of a concurrently changing checkout. `--diff` reads Git's default `a/` and `b/` prefixes or `--no-prefix`, and refuses prefixes it cannot prove; it cannot detect custom prefixes that are identical on both sides or that extend `a/` and `b/` (such as `a/sub/`), and those paths will not match the reports. The coverage JSON does not authenticate revisions: generate both reports and diff from the stated base/head commits.

**Python v1 scope & limitations:**
- Measures **executable-line coverage only** (`executed_lines` / (`executed_lines` + `missing_lines`)). `excluded_lines` (e.g. `# pragma: no cover`) are excluded from the denominator and reported separately so shifts are visible.
- When `meta.branch_coverage` is `true`, CoverWhy compares executable lines only and prints an explicit notice (it does **not** use `coverage.py`'s combined line+branch `percent_covered` for comparisons or thresholds).
- `--diff` is Python `coverage.py` JSON only (Go coverprofiles are rejected with exit `2` because Go blocks/statements are not line-identical to Python executable lines). `--by-package` is not yet supported with `--diff`.
- Strict validation rejects empty/invalid JSON, duplicate JSON object keys, unsupported `meta.format` versions (only 2 & 3 when present), duplicate or overlapping line numbers, `summary`/`totals` counts that disagree with the line arrays, and malformed/overlapping/duplicate Git diff entries.
- Count-only comparisons do not require source files; `--diff` is CLI/library opt-in.

### Plain-language diagnosis: `--explain` and `--tests`

Install the CLI as shown above, then compare two reports of the same format.

```bash
coverwhy examples/base.out examples/head.out --explain
```

```text
Diagnosis [caution]: The percentage increased because less code was measured. The number of covered statements did not increase.
  Coverage: 40% -> 80%.
  Covered statements: 8 -> 8 (no change).
  Measured statements: 20 -> 10 (-10).
  Files only in the base report: 1, with 0 of 10 statements covered (app/db/db.go).
Next checks:
  - Check that both runs used the same test selection, build tags and package filters.
  - Check whether the test runner or coverage tool changed version between the runs; that can change what is counted.
  - Check whether files listed on one side only were added, removed, renamed or left out of a run.
Limits: Based only on counts in the two coverage reports. It cannot show which code was added, removed or moved, why the counts differ, or whether the change is safe to merge. Matching file lists do not show that every CI shard or test ran. Test results were not compared.
```

The usual output follows. With `--json`, a `diagnosis` key is added. To show JUnit outcome changes next to coverage:

```bash
coverwhy base.out head.out --tests base-junit.xml head-junit.xml
```

`--tests` implies `--explain` and adds `test_health` to `--json`. It is experimental and advisory: it never changes the exit code (only a missing file is an error), does not show what caused a coverage change, and a test missing from a report is not proof it was deleted. Both flags need one base file and one head file (no directories or `--diff`).

### LCOV and Cobertura

The CLI, the Action and the browser support both formats. Compare two LCOV files or two Cobertura files, not one of each.

```bash
coverwhy base/lcov.info head/lcov.info --explain
coverwhy base/coverage.xml head/coverage.xml --format cobertura
```

Limits:
- **Line coverage only.** Branch and function records are never counted.
- A line is identified by file path and line number. Repeated records are merged, so a line is counted once. Cobertura classes with the same filename are merged, except coverage.py files with the same name under different `<source>` roots: they are counted separately when the report's totals show it, and otherwise thresholds fail (see [known limits](docs/formats.md#known-limits)).
- Summary numbers (`LF`/`LH`, `line-rate`, `lines-valid`) never override line records.
- Producers differ in which lines they count, so compare reports from the same tool and settings. LCOV is never compared with Cobertura.
- Reports over 32 MiB and XML with DTD subsets or entities are rejected. Paths are compared as written.
- The GitHub Action accepts files, not report directories. Use the CLI for directory comparisons.

### Options

| Flag | Description |
| --- | --- |
| `--format {auto,go,coverage-py,lcov,cobertura}` | Input format (default: `auto`) |
| `--explain` | Print a plain-language diagnosis first |
| `--tests BASE.xml HEAD.xml` | Add JUnit outcome changes; advisory, implies `--explain` |
| `--json` | Emit machine-readable JSON (`compare()` on plain Go dicts preserves exact v0.3.0 keys `before`, `after`, `delta_pp`, `scope_changed`, `files`) |
| `--by-package` | Include weighted per-package/directory deltas (`packages` key in JSON) whose `impact_pp` sums exactly to `delta_pp` (count-only mode) |
| `--exclude GLOB` | Exclude matching files before scoring (repeatable, e.g. `--exclude '*.pb.go' --exclude 'tests/*'`) |
| `--component NAME=PREFIX` | Preview-source: named virtual path subset; repeatable, fail closed on inconclusive scope ([details below](#preview-source-named-components)) |
| `--normalize-separators` | Compare `\` and `/` as equivalent (fails exit 2 on collisions within either profile) |
| `--strict-scope` | Exit 1 when file lists (or directory profile lists) differ |
| `--min-coverage PCT` | Exit 1 if coverage percent is below `PCT` (`0..100`, exact `Fraction` math) |
| `--max-drop-pp PP` | Exit 1 if coverage drops by more than `PP` percentage points (`>=0`, exact `Fraction` math) |
| `--html FILE` | Write a standalone, `html.escape()`'d, CSP-locked static HTML report (no scripts) |
| `--diff PATCH` | Optional Git unified diff for source-aware Python `coverage.py` JSON comparison |
| `--source-root DIR` | Optional candidate Python source root for AST multiline continuation mapping (with `--diff`) |
| `--version` | Print version and exit |

Exit codes: `0` pass, `1` `--strict-scope`, threshold failure or inconclusive opt-in component evidence, `2` invalid input, incompatible metrics, or argument error.

Thresholds use exact fractions. If rounding would hide a failure, the error displays more digits or the exact fractions. With `--diff`, `--min-coverage` applies to overall candidate coverage. Closing a pipe early (for example, with `head`) preserves the coverage exit code.

### Preview-source named components

```bash
coverwhy base.info head.info --format lcov \
  --component service=src/service --component api=src/service/api --component api=src/shared \
  --json
```

This opt-in local view (not a published release promise) groups a **single
saved report or compatible base/head report pair** into named virtual
subsets. A path prefix matches the entire reported file path or a directory
boundary (`src/api` matches `src/api/a.py`, not `src/apis/a.py`). Repeat the
same name with different prefixes to form a union; a file in several
prefixes of one component is counted once. Different components may overlap,
so never add their counts or percentages. The `component_evidence` JSON
records the component's literal observed counts, unmatched/unmeasured
prefixes, small samples of base-only and head-only mapped files, and per-side
counts of overlapping, unassigned and unresolved paths.

A missing prefix, missing measurement, path ambiguity, parser caution, changed
file list or changed per-file measured/excluded counts withholds that
component's scores and comparison delta (`null`), and exits 1 even if an
ordinary project threshold passes. Observed counts can still be inspected;
absence is never reported as zero coverage. This is an intentionally
conservative report-scope check: legitimate added/removed files or changed
measurement counts can make a comparison inconclusive. Without `--component`,
all project outputs and thresholds retain their ordinary semantics.

Selectors are case-sensitive literal report paths (no globs/regex); use exact
absolute prefixes for absolute report paths, not guessed repository roots.
Leading `./` and a trailing selector slash are lexical conveniences; use
`--normalize-separators` explicitly for backslashes. Unresolvable paths or
canonical alias collisions make the view inconclusive, not silently merged.
Global `--exclude` applies before grouping. At most 32 names, 64 selectors,
512 characters per prefix, and 100,000 reported files per side are supported.
JSON, text and HTML display the view; it does not alter global coverage gates.

This does not merge split uploads, mix formats/units, model flags or history,
inspect source files, infer renames, compare Git patch scopes, or establish
that every CI job ran. Use a saved compatible report pair for each split
module; directory comparisons and Git/diff component combinations are not
supported. Even matching file names and aggregate counts do not prove the
same line identities or that files absent from both reports were measured.

### Multiple profiles / directories

```bash
coverwhy base_dir/ head_dir/ --by-package --strict-scope --html report.html
```

Scans `*.out`, `*.cov`, and `*.json` recursively in both directories, explicitly flags `missing_in_head` and `missing_in_base`, checks `--min-coverage` against newly added reports too (`head_only_totals`), and compares every matched profile independently (rejecting mixed Go/Python formats for the same report name). See [`examples/multi-module.yml`](https://github.com/shoubhitroy-create/coverwhy/blob/main/examples/multi-module.yml) and [`docs/recipes/base-vs-pr.md`](https://github.com/shoubhitroy-create/coverwhy/blob/main/docs/recipes/base-vs-pr.md).

Directory scans skip unrelated JSON such as `package.json` and warn on stderr. Skipped files do not affect scope. Invalid JSON, malformed coverage reports and explicitly supplied non-coverage files still fail. A scan with no reports in either directory also fails.

## GitHub Action (`CoverWhy Coverage Diff`)

- **GitHub Marketplace:** [`CoverWhy Coverage Diff`](https://github.com/marketplace/actions/coverwhy-coverage-diff)
- **Go PR recipe:** [`examples/pull-request.yml`](https://github.com/shoubhitroy-create/coverwhy/blob/main/examples/pull-request.yml)
- **Python PR recipe (zero secrets, no hosted coverage services):** [`examples/python-pull-request.yml`](https://github.com/shoubhitroy-create/coverwhy/blob/main/examples/python-pull-request.yml)
- **Optional cached-baseline workflows (avoid rerunning baseline suite on every PR):** [`docs/cached-baseline.md`](https://github.com/shoubhitroy-create/coverwhy/blob/main/docs/cached-baseline.md)

```yaml
- uses: shoubhitroy-create/coverwhy@7c06e37141d3890e4bc4a6b336314a750ff4a35e # v0.8.0
  id: coverage
  with:
    base: base.json
    head: head.json
    format: coverage-py
    by-package: 'true'
    exclude: |
      tests/*
      */migrations/*
    min-coverage: '80'
    max-drop-pp: '1.0'
```

The examples intentionally retain the immutable historical Action pin at the [v0.8.0 release commit](https://github.com/shoubhitroy-create/coverwhy/commit/7c06e37141d3890e4bc4a6b336314a750ff4a35e).

Requires Bash and Python 3.9+. Runs safely on fork PRs with `contents: read` and writes bounded, `html.escape()`'d Markdown tables (max 30 rows, 200-char paths) to `$GITHUB_STEP_SUMMARY`.

### Inputs

| Input | Default | Description |
| --- | --- | --- |
| `base` | `''` | Baseline report path (omit for single-profile mode) |
| `head` | *(required for coverage)* | Candidate or single report path |
| `format` | `'auto'` | Report format: `'auto'`, `'go'`, `'coverage-py'`, `'lcov'`, or `'cobertura'` |
| `strict-scope` | `'false'` | Fail when file lists differ |
| `normalize-separators` | `'false'` | Compare `\` and `/` as equivalent |
| `by-package` | `'false'` | Include weighted per-package/directory deltas |
| `exclude` | `''` | Newline-separated glob patterns to exclude |
| `min-coverage` | `''` | Minimum coverage percent (`0..100`, exact decimal) |
| `max-drop-pp` | `''` | Maximum drop in percentage points (`>=0`, exact decimal) |
| `tests-head` | `''` | v0.8.0: JUnit XML file or folder to explain below the coverage; never fails the job because of test results |
| `tests-base` | `''` | v0.8.0: JUnit XML file or folder of the older run |

### Outputs

| Output | Description |
| --- | --- |
| `delta-pp` | Change in percentage points (empty in single-profile mode) |
| `scope-changed` | Whether file lists differ (`true`/`false`) |
| `before-pct` | Baseline percentage (empty in single-profile mode) |
| `after-pct` | Candidate or single-profile percentage |
| `threshold-failed` | Whether `min-coverage` or `max-drop-pp` failed (`true`/`false`) |
| `tests-failing`, `tests-missing` | v0.8.0: counts from `tests-head` and `tests-base` |

## Reading the numbers

One percentage point (pp) is the difference between 40% and 41%. For each file or package/directory we subtract the baseline coverage fraction times its change in measurable count from its change in covered count, divide by the new total count, and multiply by 100. Contributions sum exactly to `delta_pp` before rounding.

## Development & tests

```bash
python3 -m unittest -v
PYTHONPATH=. python3 tests/browser.py
PYTHONPATH=. python3 tests/browser_tests_parity.py
PYTHONPATH=. python3 tests/browser_tests_view.py
```

- [Contributing](https://github.com/shoubhitroy-create/coverwhy/blob/main/CONTRIBUTING.md) · [Architecture](https://github.com/shoubhitroy-create/coverwhy/blob/main/docs/ARCHITECTURE.md) · [Roadmap](https://github.com/shoubhitroy-create/coverwhy/blob/main/docs/ROADMAP.md) · [Maintainer Learning Guide](https://github.com/shoubhitroy-create/coverwhy/blob/main/docs/LEARNING_GUIDE.md) · [Security Policy](https://github.com/shoubhitroy-create/coverwhy/blob/main/SECURITY.md) · [Code of Conduct](https://github.com/shoubhitroy-create/coverwhy/blob/main/CODE_OF_CONDUCT.md)
