# Changelog

All notable changes to CoverWhy are documented in this file.

## [1.0.0] - 2027-01-01

A substantially expanded local-first workflow for understanding coverage, test
and CI changes from saved evidence. Version 1.0.0 adds opt-in policy,
history, migration, and cross-project analysis while retaining the existing
coverage, baseline, and JUnit comparison commands. The package declares
21 console entrypoints and no new required runtime dependency. Installed
experimental commands and source-only previews retain their explicit support
boundaries; a major version number is not a promise of hosted parity.

### Added: coverage and quality policy

- `coverwhy-check`: one offline policy run over saved Go, coverage.py JSON,
  LCOV, Cobertura and JaCoCo reports, with separate project and changed-line
  thresholds, per-suite flags, path components, shard merging, local baseline
  snapshots, historical-only carryforward (it never satisfies a current gate),
  and coverage lost on unchanged lines. Missing or ambiguous evidence remains
  inconclusive. See [coverage policy](docs/coverage-policy.md).
- Opt-in project and changed-line branch-outcome and entered-function gates
  for supported producer formats. These metrics are separate from ordinary
  line coverage; unknown branch evidence stays unknown.
- Separate changed-line comparison for supported coverage formats, including
  Go report statement blocks with an explicit Go patch interpretation.
  Fully-covered changed-line evidence is separately identified and can be
  inconclusive even when ordinary counts are available.
- `coverwhy-merge-lines` and `coverwhy-quality-union` for explicitly selected
  compatible reports; unlike measurement units are not silently blended.
- `coverwhy-gcov` and `coverwhy-jacoco-groups`: opt-in native saved-evidence
  views, with distinct line-instance, reported physical-line and
  group-qualified reported-line semantics where applicable.

### Added: local history, portfolio and test analytics

- `coverwhy-history`: durable local aggregate observations, selected endpoint
  comparisons, inventory-audited trends, and optional historical
  references. New explicit `--require-comparable` can require coverage,
  JUnit, either, or both metric families without changing the comparison
  JSON; it is not a quality gate. Native GCOV v2 and JaCoCo grouped and
  ungrouped reports can be recorded under their documented format contracts.
- `coverwhy-portfolio-coverage` and `coverwhy-portfolio-trend` compute weighted
  counts for caller-selected fixed repository cohorts, with separate generic
  lines, Go statements, GCOV physical source lines and native grouped JaCoCo
  reported-line cohorts. Missing, incompatible and overlapping observations
  withhold the affected aggregate or delta. Grouped JaCoCo requires the exact
  whole-report mapping/member scope.
- `coverwhy-portfolio-tests`, `coverwhy-portfolio-timing`, `coverwhy-portfolio`
  and `coverwhy-portfolio-prepare` support separately declared JUnit windows,
  outcome and timing comparisons, partial evidence review, explicit endpoint
  records and local Markdown reports. No inferred cross-family time alignment,
  unique-test fleet score or confirmed flakiness claim.
- Local history and portfolio views render explicit counts and unavailable
  evidence. The matching source checkout includes additional static dashboard
  and VS Code development-host previews; neither is a deployed or Marketplace
  product.

### Added: CI, migration, and local PR review

- `coverwhy-ci` and `coverwhy-migrate`: saved local CI evidence checks and
  dry-run Codecov configuration migration. Unsupported and approximate
  translations are reported explicitly rather than silently copied.
- `coverwhy-pr-check-preview` and `coverwhy-pr-local-summary` generate local
  review receipts from selected evidence, without posting a provider check
  or authorizing a merge.
- `coverwhy-platform` connects reviewed local workflows and specialist
  diagnostics through its fixed launcher. The source checkout also includes
  additional provider-independent CI examples, local service/database and
  dashboard previews, and migration guidance. These are not authenticated
  production services or live provider integrations.

### Changed and compatibility notes

- More explicit report-format, scope, completeness, and identity distinctions
  reduce misleading favorable coverage or test summaries when reports are
  incomplete, missing, or inconsistent.
- Improved report-count reconciliation and independent endpoint evidence
  handling; existing input that relied on ambiguous or incomplete evidence
  may now produce a different result or inconclusive status. Keep native test
  runners and existing CI gates while evaluating new optional policy rules.
- Review the matching checkout's [format contracts](docs/formats.md),
  [history guide](docs/local-history.md),
  [portfolio review](docs/portfolio-review-preview.md),
  [migration guide](docs/codecov-migration-concise.md), and
  [support boundaries](docs/product-support-and-release.md) before changing
  an established workflow.

### Verification and remaining limits

The consolidated source was exercised locally through native producer
fixtures, focused CLI regression tests, local integration workflows, and
distribution checks on earlier exact candidate trees. Those receipts are
not a hosted CI matrix for the final version tag: validate the exact
versioned artifact and target platforms separately. The source includes
experimental interfaces and controlled fixtures; independent adoption,
production capacity, authenticated hosted PR checks, and live Codecov
comparative superiority have not been established. No release or
publication status is inferred from this changelog alone.

## [0.8.0] - 2026-12-28

CoverWhy can explain one failing test report and review changed-line evidence. Published package: [PyPI v0.8.0](https://pypi.org/project/coverwhy/0.8.0/); [GitHub release](https://github.com/shoubhitroy-create/coverwhy/releases/tag/v0.8.0). No new runtime dependencies. See [what could surprise you](docs/migration-v0.8.0.md) for compatibility and evidence limits. Correctness and fail-closed safety fixes can change results for incomplete or mismatched evidence.

### Added
- `coverwhy-tests diagnose`: explains one JUnit run. Groups failures that share an error, separates assertion, timeout, setup, build and crash evidence, shows where failures are, why tests were skipped, and whether the report looks complete. Reads a file, several files or a folder, and cut-off files up to the cut.
- `coverwhy-tests compare`: explains two runs. New failures grouped by error, failure swaps behind equal totals, tests that still fail with a different error, vanished classes, and separate warnings for damaged reports.
- `coverwhy-tests history`: outcomes and times per test over several runs, with the number of observations. Never calls a test flaky.
- `coverwhy-tests changes`: tests and coverage in one summary, with possible relations kept apart from facts.
- `coverwhy-tests demo`: each of these with invented data.
- `--json` (versioned) and `--markdown` (escaped, shortened) for all of them.
- Browser page: one test report, two runs, or tests and coverage, with examples, filtering and downloads. Same results as the command line, checked by a parity test.
- Action: optional `tests-head` and `tests-base` inputs add an explanation to the job summary. They never change the result of the job's coverage checks.
- CI runs pytest, Vitest, Jest, Node.js, gotestsum, Maven, Gradle and .NET and checks what CoverWhy says about their reports.

### Integrated experimental local product capabilities

- A fixed optional `coverwhy-platform` entrypoint connects existing
  commands, local report discovery, doctor, saved CI and PR evidence,
  specialist diagnostics and explicit local UI previews.
- Twelve additional saved-evidence diagnostic routes join the existing
  technical/runtime diagnostic families. [50 additional use cases](docs/50-local-use-cases.md)
  counts distinct developer questions including the new practical
  interfaces, not formats, flags, or adoption claims.
- The local package uses explicit reviewed runtime/asset inventory,
  retains the existing version metadata and console entrypoints, and
  adds no runtime dependencies. See the
  [support and release boundaries](docs/product-support-and-release.md);
  normalized inputs and preview interfaces remain experimental.
  Native Windows/macOS verification and publication remain distinct
  evidence claims; see the support and release boundaries.

### Experimental changed-line review

- Explicit candidate-only and two-report changed-line gates, native local Git patch scopes, compatible same-scope line shards, conservative missing evidence, and separate branch-outcome metrics.
- Saved quality diagnostics from supported producer dialects, explicit per-tool scope receipts, safe report projections and opt-in local checker execution. See [the parity and migration review](docs/diff-cover-parity-review.md) for supported routes and intentional differences.
- Safe bounded multi-output files, typed policy inputs, explicit non-applicable decisions, and local source identity checks. None of these establish report provenance or authorize publication automatically.
- [Custom checker reports](docs/custom-checker-preview.md): external neutral JSON diagnostics, declarative advisory mappings, and explicitly opted-in, digest-pinned trusted checker execution on supported POSIX systems. Arbitrary repository plugins are not automatically imported or run; trusted execution is not an OS sandbox.

### Fixed
- The strict comparison ended with a traceback and exit 1 for reports in a multi-byte encoding such as Shift_JIS. It now exits 2, like other unreadable reports.
- Wider diagnostics avoid unsupported favorable conclusions: npm source assurance requires comparable direct records without ambiguous moves; changed or unresolved response-header references and incomplete OpenAPI request-body evidence require review; zero candidate benchmark times do not imply speedups. CI text summaries include recorded step states, including timeouts and skipped steps when detailed rows are capped.

### Changed
- The page opens with test reports; the coverage view is at `#coverage`.
- `coverwhy-tests` with one file still exits 2, and now names the command to use.

## [0.7.2] - 2026-12-27

A narrow LCOV coverage-gate correctness fix. No new formats, flags or runtime dependencies.

### Fixed
- LCOV reports now check the declared line count against distinct measured line identities in each source section, rather than allowing repeated line records to hide missing evidence. Coverage thresholds fail closed when the report is incomplete, and ungated results retain the observed counts with an explicit incomplete-evidence warning. Valid repeated records still merge as before, including the existing coverage.py empty-module compatibility. The browser follows the same completeness rule.

### Verification
- Linux and Windows checks passed. Native macOS was not verified for v0.7.2; the PR native macOS jobs were cancelled before any runner steps. See the [release notes](https://github.com/shoubhitroy-create/coverwhy/releases/tag/v0.7.2).

## [0.7.1] - 2026-12-26

Correctness, safety and compatibility fixes on top of 0.7.0. No new formats, flags or runtime dependencies. Default JSON keys keep their names and types.

### Upgrade notes
- **Some gates that passed can now fail, on purpose.** Cobertura reports from coverage.py that measure several source roots containing same-named files were undercounted. `--min-coverage` and `--max-drop-pp` now use the exact counts, or fail when the report does not contain enough to know. coverage.py JSON and LCOV are not affected. A gate that failed only because the base was undercounted can now pass.
- `coverwhy-tests --fail-on-regression` and `--fail-on-skip` can exit 2 (inconclusive) where 0.7.0 exited 0: a previously passing test is absent and an unmatched test fails or is skipped in the same place. A proven regression still exits 1.
- When output cannot be written or memory runs out, `coverwhy` and the Action exit 2 instead of 1 or 120. (`coverwhy-tests` and `coverwhy-baseline` can still exit 120 when output cannot be written.)
- `--html` refuses to overwrite one of its own inputs (exit 2).
- Percentages that are not exactly 0 or 100 are shown with more decimals instead of as `0.00%` or `100.00%`. This includes the Action's `before-pct` and `after-pct` outputs. Thresholds were and are exact.

### Fixed: coverage reports
- Cobertura from coverage.py: files with the same name under different `<source>` roots are counted separately when the report's own totals show they are separate. Before 7.18.0 coverage.py leaves one of the files out of the XML; thresholds then fail with an explanation instead of passing.
- coverage.py JSON before 7.13.1 on Python 3.11+ is accepted when it lists line 0 for an empty module, such as an empty `__init__.py`. The same line in coverage.py LCOV before 7.6.2 is ignored with a note.
- `--diff`: Python files with a UTF-8 byte order mark, and patches containing a bare carriage return, no longer stop the run. Lines whose identity a bare carriage return makes uncertain stay unmapped. Patches made with Git's `diff.mnemonicPrefix` are refused with the command to regenerate them; 0.7.0 could report a false "newly covered" line. The same applies to other custom path prefixes, and `--no-prefix` patches with a top folder named `a` or `b` now keep that folder.
- Piped input (`/dev/stdin`, `<(...)`) works for every coverage format; `--tests` still needs regular files. UTF-16 input is named as such.
- Very large numbers, deeply nested JSON with `--diff`, and thresholds such as `1e-99999999` give a prompt input error instead of a traceback or a hang. Limits: 19 digits for Go counts, 4294967295 for Go and coverage.py line numbers, 100 characters and exponents up to 100 for thresholds.
- Long `--exclude` lists on Python 3.9 and 3.10, and `--diff --source-root` on very large new files, no longer take quadratic time.

### Fixed: test results
- The diagnosis says first when most tests could not be matched between the two reports, always states how many were matched, and names the tests that fail or have an unknown outcome.
- A test report whose totals disagree with its records is never summarised as "no changes seen".
- New JSON keys `presence.unmatched_failure_scopes` and `presence.unmatched_skip_scopes` in `coverwhy-tests` output. Go and coverage.py comparisons can now carry `notes`, as LCOV and Cobertura already did.

### Fixed: safety
- File names in `--diff` text, warnings, argument errors, `coverwhy-tests` and cached-baseline messages can no longer start a GitHub log command or send control characters to a terminal.
- `--html` writes a complete report or leaves the old one, except where the existing file can only be updated in place.
- `coverwhy-baseline` reports a damaged download or archive as a status, so `--emit-fallback-output` works.

### Fixed: Windows output
- With the default legacy pipe encoding, text output escapes unencodable file and test names instead of raising a Unicode encoding error. This also preserves the success exit code of `coverwhy-baseline create` and `verify` when printing a path outside the active code page. Explicit output-error policies and UTF-8, JSON and HTML output are preserved.

### Fixed: Action and browser page
- The Action summary keeps every failure reason and shows the safety warnings that the CLI prints.
- The page clears an old result when a report is chosen again, and follows the CLI's rules for all of the above.
- Clearer messages for a raw `.coverage` database, Istanbul, SimpleCov, JaCoCo and HTML files, and for paths that differ only by separator or by absolute and relative style.

## [0.7.0] - 2026-12-26

### Added
- First-run guidance: distinguish changes in the list of measured files from changes in coverage, see tests beside coverage without assuming causation, and recover when a test XML report is selected instead of a coverage report.
- LCOV tracefile and Cobertura XML input (line coverage only) in the CLI, Action and browser page. See the [support contract](docs/design/v0.7.0-contract.md) for verified producers and limits.
- `--explain`: a plain-language diagnosis of why the percentage moved, also shown in the Action summary and browser.
- `--tests BASE.xml HEAD.xml`: advisory JUnit changes beside coverage. Test results never change the exit code, and a test report that cannot be compared only gives a warning.
- Additional `coverwhy-tests` report keys (see [test health](docs/test-health.md)).

### Changed
- Reports larger than 32 MiB are rejected for the new formats, and `coverwhy-tests` rejects reports whose repeated suite and test names exceed 32 MiB in total.
- When both directories contain Go or coverage.py reports, they are compared as before; LCOV and Cobertura files beside them are counted in a warning and compared only with `--format`. If only one directory has such reports and the other has LCOV or Cobertura files, the comparison exits 2 and asks for `--format`.
- `coverwhy-tests` counts a test with `<failure>` or `<error>` plus only `rerunFailure`/`rerunError` children as failing instead of unknown. Times with more than 12 decimals or a negative exponent, and repeated `<failure>` elements, are accepted.
- Unreadable folders stop a directory comparison (exit 2), and symlinked folders are named in a warning. Both were ignored silently.
- Deeply nested JSON is reported as an input error instead of a traceback.
- Runs with `--min-coverage` or `--max-drop-pp` (and `--strict-scope`) print a warning when files or whole reports from base are missing in head, or a file has no measured lines left. The exit code is unchanged; `--strict-scope` remains the opt-in failure.

### Fixed
- Directory thresholds now fail when a file that is a coverage report in base is no longer one in head (for example `{}`). v0.6.3 passes the threshold with only a skip warning.
- Control characters in report names are escaped in error and threshold messages.
- Report names can no longer reach GitHub's log reader as `##[command]` text, or change the formatting of the Action summary (for example `__init__.py`).
- Go counts too large to compare are an input error (exit 2) instead of a traceback.
- The browser page no longer fails on more than about 100,000 changed files, and matches the CLI for unusual exclude patterns and line endings.
- File names that a legacy console encoding cannot show are escaped instead of ending in a traceback.

## [0.6.4]

*(Patch release: directory-comparison threshold correctness. Coverage formats, cached-baseline schema v2 and the `coverwhy-tests` interface are unchanged.)*

### Fixed
- Directory comparisons with `--max-drop-pp` or `--min-coverage` now fail when a file that is a coverage report in base is no longer one in head (for example `{}`). Previously it was listed as missing and the threshold passed with only a skip warning.
- Print a warning when thresholds did not cover a report that is absent in head. The exit code is unchanged; `--strict-scope` remains the opt-in failure.
- An unreadable folder stops a directory comparison (exit 2), and symlinked folders are named in a warning. Both were skipped silently.

## [0.6.3]

*(Patch release: Windows artifact destination safety. Schema v2, standalone coverage comparisons and the `coverwhy-tests` interface are unchanged.)*

### Fixed
- Harden Windows destination alias validation and final artifact installation so the optional fetch command rejects unsafe destination spellings and preserves paths created before installation.
- Add native Windows regressions for path validation and late destination changes; retain existing POSIX behavior and the dedicated-directory requirement.

## [0.6.2]

*(Patch release: safer optional cached-baseline artifact installation. Schema v2, standalone coverage comparisons and the `coverwhy-tests` interface are unchanged.)*

### Fixed
- Validate and preserve destination data when installing verified cached baseline artifacts. Use a fresh or empty dedicated destination for each fetch; existing nonempty destinations are refused. See [cached-baseline documentation](docs/cached-baseline.md) for migration guidance.
- Add regression coverage for artifact destination validation and installation failures, including native Windows CI on Python 3.9, 3.12 and 3.13.

## [0.6.1] - 2026-12-25

*(Patch release: Marketplace metadata compatibility, refreshed PyPI landing-page README, and Go onboarding/docs fixes. Zero Python/JS runtime or cached-baseline schema changes; `coverwhy-baseline` remains schema v2.)*

### Fixed
- **GitHub Marketplace metadata** (`action.yml`): shortened `description` from 140 chars to 111 chars (`<125`-char Marketplace UI limit). Action runtime (`summary.py`) is unchanged from `v0.6.0`.
- **PyPI landing-page metadata** (`README.md`): refreshes the embedded README on PyPI to show live `coverwhy==0.6.1` instructions instead of `v0.6.0`'s pre-release archive link. Also restores the omitted `Net covered statements unchanged (8 -> 8)...` line in the Go CLI example output.
- **Go onboarding, security & example workflow hygiene** (`docs/`, `examples/`): documents both Go `go tool cover -func` pitfalls (mismatched-checkout line shift and `0.1–0.3 pp` AST function-extent offset), fixes exact error headings and venv-scoped uninstall commands in `docs/troubleshooting.md`, updates `SECURITY.md` (`0.6.x`), `docs/tester-program.md`, `docs/recipes/base-vs-pr.md`, `docs/case-studies/spf13-cast.md`, and `docs/cached-baseline.md`, adds pinned `actions/setup-python@v5.4.0` to `examples/multi-module.yml`, and reads `baseline/go.mod` in `examples/pull-request.yml`.
- **Packaging CI** (`.github/workflows/packaging-matrix.yml`): updates version assertions and release branch pattern to `0.6.1`.

## [0.6.0] - 2026-12-24

*(Minor release per `CONTRIBUTING.md` because `coverwhy-tests` adds a new optional CLI/API and cached-baseline config identity moves from schema v1 to schema v2. Note: `0.5.1` was never tagged as a GitHub release; the previous published tag is `v0.5.0`.)*

### Added
- Optional **`coverwhy-tests` CLI/API** (`testhealth.py`) for comparing compatible JUnit XML test reports independently of coverage. Verified with `pytest`, Node's built-in JUnit reporter, Maven Surefire, and `go-junit-report`; see [`docs/test-health.md`](docs/test-health.md). **No browser test-health UI** and no Jest/Vitest, Gradle, or .NET TRX compatibility claim.
- Real two-revision walkthrough fixtures and generator (`examples/walkthrough/`), parallel Python matrix combine recipe (`examples/python-matrix-combine.yml`), privacy-safe trial feedback template (`.github/ISSUE_TEMPLATE/feedback.yml`), expanded troubleshooting/rollback guide (`docs/troubleshooting.md`), and Linux & Windows packaging matrix CI (`.github/workflows/packaging-matrix.yml`).
- Seeded differential coverage accounting and real Git edit tests (`test_differential_properties.py`).

### Fixed & Changed
- **Breaking (cached-baseline only): config identity schema v2** (`baseline.py`, `docs/cached-baseline.md`). Legacy v1 hashes collapsed quoted/escaped whitespace and truncated config hashes; v2 preserves meaningful whitespace and uses full 64-character SHA-256 config hashes in both cache keys and artifact names (`coverwhy-baseline-v2-<format>-<full-64-char-config-hash>-<40-char-commit-sha>`). **Migration:** update producer and consumer pins together to `v0.6.0` (or the same reviewed schema-v2 commit) and regenerate trusted baselines; legacy v1 manifests are rejected even without an expected config hash. Coverage CLI/API (`coverwhy`) is unchanged.
- **Strict two-file archive extraction & upload** (`baseline.py`, `examples/cached-baseline-*-save.yml`, issue `#16`). Save templates upload only `manifest.json` and `report.{out,json}` with `include-hidden-files: true`. REST `fetch-artifact` rejects unexpected extra entries, malformed manifests, mismatched report names, unsafe/symlink/duplicate entries, and archives exceeding `50 MiB` before promoting to `dest_dir`.
- **REST artifact run-ID provenance binding** (`baseline.py`). Downloaded artifacts must have `manifest.run_id` matching GitHub's positive integer `workflow_run.id` and `head_repository_id == repository_id`; missing or malformed provenance fails closed.
- **Legacy `coverage.py` line-identity safety** (`pydiff.py`). Preserves exact legacy `coverage.py < 7.13.1` totals and withholds ambiguous executed-line identities instead of reporting false 100% changed-line coverage.
- **SHA-pinned legacy Go example workflows** (`examples/multi-module.yml`, `examples/pull-request.yml`). Zero unpinned third-party actions remain across `.github/workflows/*.yml` and `examples/*.yml`.
- **Note on external contributions:** PR `#18` (`--show-unchanged`, by `@bhumika-231206`) is **excluded** from `0.6.0` pending her own review and owner approval.

### Included from untagged 0.5.1 preparation (since `v0.5.0`)

### Added
- Three reproducible technical case studies: [`docs/case-studies/spf13-cast.md`](docs/case-studies/spf13-cast.md), [`docs/case-studies/go-opentype.md`](docs/case-studies/go-opentype.md), and [`docs/case-studies/python-coverage-compatibility.md`](docs/case-studies/python-coverage-compatibility.md).
- Onboarding & adoption docs: [`docs/onboarding.md`](docs/onboarding.md), [`docs/troubleshooting.md`](docs/troubleshooting.md), [`docs/tester-program.md`](docs/tester-program.md), and [`docs/adoption-tracker.md`](docs/adoption-tracker.md).
- SHA-pinned TestPyPI and PyPI Trusted Publishing (OIDC) workflow (`.github/workflows/publish-pypi.yml`, `pypa/gh-action-pypi-publish@v1.14.3`), hardened to restrict production publishes to non-draft/non-prerelease `refs/tags/v*` tags, verify tag==version match and `--no-deps` wheel install, drop unnecessary permissions on publish jobs, and enforce timeouts.
- Structured GitHub bug report template (`.github/ISSUE_TEMPLATE/bug_report.yml`, PR #10).
- Python `3.13` and `3.14` package classifiers in `pyproject.toml`, and CSP-safe SEO/Open Graph `<meta>` tags in `docs/index.html`.
- Governance, contributor & maintainer docs (PR #12): [`SECURITY.md`](SECURITY.md), [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md), expanded [`CONTRIBUTING.md`](CONTRIBUTING.md), [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md), [`docs/ROADMAP.md`](docs/ROADMAP.md), [`docs/LEARNING_GUIDE.md`](docs/LEARNING_GUIDE.md), and `.github/dependabot.yml`.

### Changed & Fixed
- **Fixed `coverage.py < 7.13.1` JSON compatibility** (`coverwhy.py`, `pydiff.py`, `docs/index.html`) — `coverage.py < 7.13.1` (fixed upstream in `coveragepy/coveragepy#2105`) did not intersect `analysis.executed` with `statements` before emitting JSON, so excluded lines and non-statement lines (module docstrings, PEP 649 bare annotations) could appear in `executed_lines` while omitted from `summary.covered_lines`. Gated strictly on `meta.version < 7.13.1` (including `7.13.1` pre-releases), CoverWhy now strips `excluded_lines`, validates `0 <= summary.covered_lines <= len(executed - excluded)`, enforces `num_statements`, `missing_lines`, `excluded_lines`, and `totals`, and keeps strict rejection for `>= 7.13.1` and unversioned reports. Verified exact match on the full 509-file `cj81499/advent-of-code` JSON report (`11,249 / 11,819 = 95.18%`, `excluded = 1,155`). `pydiff.py` reuses the shared helpers, preserves exact totals via `covered_counts`, and emits an explicit `source_warnings` entry when non-statement lines cannot be separated.
- **Standardized `summary.py` error exit code (`2`) & sanitized `GITHUB_OUTPUT`** (`summary.py`, PR #13): invalid `COVER_*` env vars, bad formats, missing inputs, and `OSError` now print to `stderr` and exit `2` (matching `coverwhy` and `coverwhy-baseline`), while policy failures stay on exit `1`; `_write_outputs()` strips `\r`/`\n` characters.
- **CI matrix & `node24` SHA-pinned upgrades** (`.github/workflows/tests.yml`, `.github/workflows/publish-pypi.yml`, PR #12): runs unit tests across Python `3.9` (`ubuntu-24.04`), `3.12`, and `3.13`, plus `ruff`, `mypy`, markdown relative link checks, `python -m build`, and `twine check --strict`.
- Compact per-file packed-key Go parser and streaming `read_profile()` (`coverwhy.py`, PR #10): reduced 1,000,000-block Go CLI peak RSS from `531.62 MB` to **`92.18 MB` (-82.7%)** and wall time from `15.53 s` to **`10.66 s` (1.46x faster)** with exact output parity.
- Renamed GitHub Action metadata `name:` from `CoverWhy` to **`CoverWhy Coverage Diff`** (`action.yml`) to avoid colliding with the existing GitHub user account `coverwhy` on GitHub Marketplace.
- Rejected underscore numeric literals (e.g., `80_0`) in `parse_threshold()` and fixed negative sign formatting in `_fixed_decimal()` (PR #10).
- Added `_LyingZipInfo` spoofed-header cumulative zip-bomb regression test in `test_baseline.py` (**9/9 = 100%** mutations killed, PR #10).
- Converted relative `README.md` links to absolute GitHub URLs for clean PyPI rendering.

### Known Limitations
- `--diff` supports Python `coverage.py` JSON only (executable lines only; branch data is flagged, not merged). On `coverage.py < 7.13.1` reports with non-statement lines in `executed_lines`, `pydiff` uses `summary.covered_lines` for totals and emits a warning recommending `coverage.py >= 7.13.1` for exact per-line attribution.
- Live GitHub Actions execution of the cached-baseline workflow pair on an external fork PR has not yet been performed.

## [0.5.0] - 2026-12-23

### Added
- Optional source-aware Python coverage diff (`pydiff.py`, `--diff PATCH`, `--source-root DIR`) distinguishing changed covered/missed/excluded/unmapped lines, existing mapped newly covered/lost/exclusion transitions, deleted lines, Git renames/copies, line shifts, and AST multiline continuations while withholding percentages whenever any changed line is unmapped.
- Optional cached-baseline manifest & verifier (`baseline.py`, `coverwhy-baseline` CLI) with immutable SHA-256 manifests, exact commit/tree/repo/branch/format/unit/metric/config-hash verification, cross-origin redirect auth stripping, zip-slip/cumulative zip-bomb/duplicate-member/symlink-overwrite guards, fork-origin `head_repository_id` checks, server timestamp freshness checks, pagination limits, and copyable SHA-pinned Go/Python workflows (`examples/cached-baseline-*.yml`, `docs/cached-baseline.md`).
- Reproducible six-repository real-world local validation harness and report (`scripts/validate_real_world.py`, `docs/validation-report.md`; pinned to `v0.4.0` baseline commit `246fec22`).

### Fixed
- Count-only verdicts (`explain_delta` / `explainDelta`) now report NET counts and warn that line/statement identity is unknown without source/diff data.
- Directory mode skips unrelated valid JSON files (e.g. `package.json`) with warnings on `stderr` while still failing on malformed coverage reports or missing expected profiles.
- Exact threshold failures display sufficient decimal precision to show why a check failed (e.g. `79.996%` vs `80.000%` for `19999/25000`).
- Closed stdout pipes (`BrokenPipeError`) no longer emit tracebacks and preserve exact coverage/scope exit codes.
- All four cached-baseline workflow examples pass GitHub context values through `env:` instead of raw shell interpolation, clean `.coverwhy-baseline` before cache restore, hash `go.sum`/Python lockfiles when present, pin `coverage`/`pytest` versions consistently, isolate candidate venv in `$RUNNER_TEMP/head-venv`, and pin to merged PR #7 commit `b2ebc74b6dec2207cf8a2832799b47e2697eaeec`.
- Final `baseline.py` audit hardening: refuse cross-origin pagination `Link` URLs, strip `Authorization` on cross-origin direct `archive_download_url` fetches, require server-side `created_at` when `max_age_days` is enabled, and reject non-regular Unix zip member modes (e.g. FIFOs/devices) in addition to symlinks.

### Limitations
- `--diff` supports Python `coverage.py` JSON only (Go block/statement profiles are rejected with exit `2`) and measures executable-line coverage only.
- `--min-coverage` / `--max-drop-pp` gate overall coverage, not changed-line coverage.
- Live GitHub Actions execution of the cached-baseline workflow pair on an external fork PR has not yet been performed (verified locally and via mocked HTTP API tests).

## [0.4.0] - 2026-12-23

### Added
- Python `coverage.py` JSON support (`--format auto|go|coverage-py`, CLI, shared library, GitHub Action, and offline browser UI) using executable-line coverage with explicit unit labeling and excluded-line tracking.
- Reject incompatible comparisons between Go statement profiles and Python executable-line JSON reports.
- Factual accounting verdict (`explain_delta`) in CLI text, static HTML exports, GitHub Action job summary, and browser UI explaining real coverage gains vs dropped/excluded code.
- Format-aware scope hints (`--source`/`--omit`/exclusions for Python vs build tags/package filters for Go) and actionable error messages for XML/LCOV inputs.
- Interactive 5-scenario demo in `docs/index.html` contrasting misleading jumps (Go deleted file, Python deleted file, Python `# pragma: no cover`) with real coverage gains (Go and Python new tests).
- 5-minute Go & Python GitHub Action quickstart (`docs/quickstart.md`), reproducible offline integration guide (`docs/integration-guide.md`), real `coverage.py 7.18.0` fixtures (`examples/python-base.json`, `examples/python-head.json`), and safe `pull_request` workflow (`examples/python-pull-request.yml`).
- Strict RFC 8259 JSON validation: reject `NaN`/`Infinity` constants, duplicate JSON keys (Python & JS), malformed/overlapping line lists, unsupported format versions, and `summary`/`totals` mismatches against line arrays.
- Directory comparisons now display `head_only_totals` for newly added modules/profiles in CLI text and HTML exports.

### Fixed
- Single-profile reports retain zero-statement files and packages as N/A instead of crashing or showing NaN.
- The browser no longer displays stale results when a selected profile is rejected or still being read.
- The multi-module workflow example discovers baseline and candidate modules independently, including repositories without a root module.
- Directory coverage gates no longer silently pass newly added under-covered profiles or thresholds that have no applicable measurements. JSON includes the statement totals for added profiles.

## [0.3.0] - 2026-12-23

### Added
- Single-profile inspection mode (`coverwhy profile.out`) showing total, per-package, and per-file coverage sorted lowest first.
- Statement-weighted per-package deltas (`--by-package`) with exact additive `impact_pp` summing to `delta_pp`.
- Multi-module directory comparison (`coverwhy base_dir/ head_dir/`) scanning `*.out` and `*.cov` recursively and flagging `missing_in_head` and `missing_in_base`.
- Repeatable `--exclude GLOB` filtering to exclude generated files or mocks before scoring (exits 2 if nothing measurable remains).
- Exact Python `Fraction`-based `--min-coverage PCT` (0..100) and `--max-drop-pp PP` (>=0) threshold gates.
- Standalone, `html.escape()`'d, CSP-locked HTML report export (`--html report.html`) with no scripts.
- `--version` flag (`coverwhy --version`).
- GitHub Action parity: optional `base` for single-profile mode, `normalize-separators`, `by-package`, `exclude`, `min-coverage`, `max-drop-pp`; new outputs `before-pct`, `after-pct`, `threshold-failed`; bounded escaped Markdown tables (max 30 rows, 200-char paths); Marketplace `branding`.
- Browser UI upgrades: drag-and-drop upload zones, single-profile mode, optional separator normalization with collision detection, exclude glob input, `By file` / `By package` toggle, path search, `Scope only` and `Regressions only` filters, KPI cards, and static HTML export.
- `CONTRIBUTING.md`, `CHANGELOG.md`, and `examples/multi-module.yml`.

### Fixed
- Guard empty profile dicts in `totals()` and `compare()` with `ValueError("no measurable statements")`.

## [0.2.0] - 2026-12-23

### Added
- GitHub Composite Action (`action.yml` + `summary.py`) with bounded, escaped job summaries and `delta-pp` / `scope-changed` outputs.
- Offline browser UI (`docs/index.html`) with strict CSP and JSON download.
- Optional `--normalize-separators` flag with collision detection (contributed by @limeefun in #2, closing #1).
- `pyproject.toml` packaging for `pip install` and example PR workflow.

## [0.1.0] - 2026-12-23

### Added
- Zero-dependency Python CLI (`coverwhy.py`) explaining Go statement-coverage deltas by file with exact duplicate-block deduplication, scope-change detection, `--json`, and `--strict-scope`.
