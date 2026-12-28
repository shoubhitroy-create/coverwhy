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

The v0.8.0 Python package optionally exposes:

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
two-report JUnit gate options retain their prior behavior. For exact
support, verification and use-case limits, read
`docs/product-platform-preview.md` and `docs/product-support-and-release.md`
in the matching trusted source checkout. The browser workbench is local;
the VS Code development-host preview requires source and is not installed
by the Python package. See [PyPI v0.8.0](https://pypi.org/project/coverwhy/0.8.0/) for the published package. Experimental interfaces retain their explicit support limits.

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

For reproducible examples, [open the walkthroughs](https://github.com/shoubhitroy-create/coverwhy/tree/v0.8.0/examples/diagnosis-demos). If you prefer not to install anything, [try the sample in your browser](https://shoubhitroy-create.github.io/coverwhy/). The comparisons are local; no tokens, source uploads, or service registration are required.
