# CoverWhy

Find out what changed in your tests. Give CoverWhy a JUnit XML report from your test runner:

```sh
coverwhy-tests demo                       # an example, no files needed
coverwhy-tests diagnose results.xml       # which failures share an error?
coverwhy-tests compare old.xml new.xml    # what broke, and what went missing?
coverwhy-tests history a.xml b.xml c.xml  # which failures keep coming back?
```

These commands explain and always exit 0 when they have a result. Keep your test runner as the gate. They run offline, with no account and no AI. Run `coverwhy-tests diagnose --help` for options. The matching release checkout includes the full guide and limits in `docs/test-reports.md`.

## Experimental local product capabilities

The 1.0.0 Python distribution registers 21 console commands. Its experimental local launcher is available as:

```sh
coverwhy-platform catalog
coverwhy-platform demo
coverwhy-platform WORKFLOW --help
```

This launcher connects existing local comparisons, first-run report
guidance, saved CI and PR evidence, and explicitly supported experimental
diagnostics. Its specialty workflows are advisory and many need
caller-prepared saved interchange; they do not collect data from live
services or approve deployments. The original coverage and strict
two-report JUnit gate options remain available; evidence checks may be stricter. For exact
support, verification and use-case limits, read
`docs/product-platform-preview.md` and `docs/product-support-and-release.md`
in the matching trusted source checkout. The browser workbench is local;
the VS Code development-host preview requires source and is not installed
by the Python package. See [PyPI v0.8.0](https://pypi.org/project/coverwhy/0.8.0/) for the previous published release. Experimental interfaces retain their explicit support limits; registration is not a claim of stability or hosted-provider verification.

## Local policy and report workflows

This distribution includes the opt-in offline policy and migration commands
`coverwhy-check` and `coverwhy-migrate`, local evidence evaluation with
`coverwhy-ci`, saved-report history with `coverwhy-history` and explicit GNU
gcov diagnostics with `coverwhy-gcov`. The migration command translates only
supported Codecov configuration settings and does not inspect report data.
Keep existing native test and CI gates until the saved-evidence checks have
been reviewed. The matching checkout documents supported formats and limits
in `docs/coverage-policy.md`, `docs/codecov-migration.md`,
`docs/local-history.md` and `docs/gcov-text-preview.md`.

## Local portfolio previews

This distribution includes five experimental offline portfolio analysis commands:
`coverwhy-portfolio-coverage` compares explicitly selected history endpoints,
`coverwhy-portfolio-trend` summarizes explicit fixed-cohort checkpoint histories and withholds gaps,
`coverwhy-portfolio-tests` reviews separately ordered project JUnit windows,
`coverwhy-portfolio-timing` compares explicitly declared earlier/later timing windows within each project,
and `coverwhy-portfolio` places both independent reports together.
These commands were not part of the published PyPI v0.8.0 wheel.
The experimental `coverwhy-portfolio-prepare` command prepares these same explicit
coverage selections and a separate JUnit manifest in a new local directory.
See `--help` and the matching checkout's `docs/portfolio-review-preview.md`
for exact inputs (and `docs/local-test-portfolio-timing.md` for timing,
`docs/portfolio-trend-preview.md` for checkpoint histories). They compare local caller-selected evidence, not actual
repository identity, hosted CI, or a merged quality score; keep native gates.

## Local JaCoCo group analytics preview

This distribution also includes the experimental `coverwhy-jacoco-groups` for native
grouped JaCoCo XML with explicitly declared display-name aliases. It reports
native per-file and group lines/branches plus optional instruction and group
method counts; it does not rewrite reports, map source roots or evaluate a
coverage gate. This command was not part of the published PyPI v0.8.0 wheel.
See the matching source checkout's `docs/jacoco-display-aliases-preview.md`
for the mapping contract and limitations.

## Local PR review previews

This distribution includes two additional experimental offline commands:
`coverwhy-pr-check-preview` renders an already evaluated strict coverage
policy and separately supplied native test exit as a local check preview;
`coverwhy-pr-local-summary` renders a local Markdown review with selected
saved comparison observations and optional local Git changed-line navigation.
Neither command posts a check, contacts GitHub, reruns a coverage producer,
requires credentials, or authorizes a merge. They were not part of the
published v0.8.0 wheel. See the matching checkout's
`docs/pr-check-preview.md` and `docs/pr-local-summary.md` for the exact input
contracts and limitations.

## Coverage

Your coverage report went from 40% to 80%. Did more code get tested?
If both reports show eight covered statements, the number went up because less code was measured. CoverWhy shows the counts and which files moved, so you can decide what to check next.

Compare two saved reports locally, with Python 3.9 or newer and no runtime dependencies:

```sh
coverwhy base.out head.out --explain
coverwhy previous/lcov.info current/lcov.info --explain
coverwhy baseline.cobertura.xml current.cobertura.xml --tests old-tests.xml new-tests.xml
```

Use two reports of the **same format** from comparable runs. Go coverprofiles measure statements; coverage.py JSON, LCOV and Cobertura measure lines. LCOV branch or function numbers do not become line coverage. The optional JUnit comparison tells you which test records appeared in only one report, failed, or became skipped. A change in coverage and a skipped test can occur together without one proving the other. Test results are advisory and do not override a coverage gate.

For reproducible historical examples, [open the v0.8.0 walkthroughs](https://github.com/shoubhitroy-create/coverwhy/tree/v0.8.0/examples/diagnosis-demos). If you prefer not to install anything, [try the sample in your browser](https://shoubhitroy-create.github.io/coverwhy/). The comparisons are local; no tokens, source uploads, or service registration are required.
