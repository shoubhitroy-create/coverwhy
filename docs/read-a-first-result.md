# Coverage changed. What should I check?

**Start with the question, not the command.** Did more code run, did the report measure different code, or did some tests stop running? A green percentage alone can't tell you.

## No reports yet? Try this

Open the [browser demo](https://shoubhitroy-create.github.io/coverwhy/) and pick the Go example that jumps from 40% to 80%. No account, installation or CI changes are needed.

| | Earlier | Later |
|---|---:|---:|
| Statements reached by tests | 8 | 8 |
| Statements measured | 20 | 10 |
| Coverage | 40% | 80% |

**Answer: the test run did not cover more statements in total.** Ten previously untested statements in `app/db/db.go` no longer appear in the report. Look at the changed files: was that file intentionally removed or renamed? If it still exists, compare the package filters and the CI jobs that produced each report. The two reports alone cannot tell you which happened, or prove exactly the same statements ran.

## I already have test results

1. Download the **coverage reports**, not their HTML dashboards, from the same test job on two revisions. Keep each run in its own folder so files aren't overwritten. Use matching report formats, project-relative paths, test selections and settings unless the change to one of those is exactly what you're investigating.
2. Drop the earlier and later **coverage** files into the browser's two slots. They are read locally. The browser limit is 10 MiB per file. For test outcomes, use the CLI; a JUnit file is **not** a coverage file.
3. Open the file breakdown. **More measured code, unchanged covered count?** Examine files that appeared in only one report. **Same measured count, fewer covered?** Start with files that lost covered lines or statements. **Tests now skipped or missing?** Compare test selection, dependencies and CI jobs, even when coverage rose. Matching totals do not establish matching files or a complete run.

If your CI doesn't save reports, use the project's normal test environment on each revision. Keep its existing coverage include/exclude rules. These are representative commands, not extra tools everyone needs to install:

| What your project uses | Generate one run's report |
|---|---|
| Go module | `go test -coverprofile=cover.out ./...` |
| Python / pytest / coverage.py | `python -m coverage run -m pytest --junitxml=tests.xml`, then `python -m coverage json -o coverage.json`. If your project already uses pytest-cov, export JSON and JUnit from its existing run instead of measuring twice. |
| Jest (LCOV) | With Jest already installed in your project: `npx jest --coverage --coverageReporters=lcov`. Look for `coverage/lcov.info`, or the configured output directory. |
| Python, if CI needs XML (Cobertura) | After the same coverage.py run: `python -m coverage xml -o coverage.xml`. This is line coverage. It is different from pytest's `tests.xml`. |

If using two separate checkouts, identical file names need to be recorded relative to each checkout's root, not as different absolute paths. For a monorepo include the package directory: two different `lib/main.dart` files shouldn't be combined. More producers, including what's **tested** versus only **parsed**: [format guide](formats.md).

## When the percentage and the tests disagree

In a [recorded comparison](../examples/diagnosis-demos/05-tests-changed-too/README.md), coverage rose from **898/958 to 900/958 lines**, but the test reports showed **43 newly skipped tests**. The next useful question wasn't “How do we raise coverage?” It was “Were those skips expected?” Review one named skip and its reason in the test logs. The reports don't prove the skips caused the coverage change.

With your own earlier and later folders, pick the command that fits your version:

- **Released 0.6.4:** `coverwhy earlier/coverage.json later/coverage.json` compares coverage.py JSON (or pass the two Go reports); `coverwhy-tests earlier/tests.xml later/tests.xml` compares compatible JUnit reports separately. Neither command changes your test suite.
- **Source checkout containing the combined diagnostic:** run the following from the CoverWhy repository root, replacing the paths with your reports. On Windows, use `py` in place of `python` if that's your Python launcher. Both test XML files must be from the corresponding coverage runs. The same command also accepts two LCOV files, or two Cobertura files, in place of the two JSON files.

```sh
python coverwhy.py earlier/coverage.json later/coverage.json --explain --tests earlier/tests.xml later/tests.xml
```

No JUnit capture? Drop `--tests earlier/tests.xml later/tests.xml`; don't interpret the absence of test data as “all tests passed.” The test-health result is advisory; keep your normal test runner and CI gates. CoverWhy explains the recorded change, not whether a PR is safe to merge.
