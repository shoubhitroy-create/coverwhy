# Try CoverWhy without installing anything

CoverWhy tells you, in plain words, what changed in your tests: which failures share an error, which tests went missing, and why a coverage percentage moved.

You need a web browser. Your files stay in the browser: nothing is uploaded, and there is no tracking.

## 1. See an example

1. Open <https://shoubhitroy-create.github.io/coverwhy/>.
2. The page opens with an example: 14 of 100 tests failed, and 12 of them report the same error. Choose your own test report (JUnit XML) in the box above it. **How to get a test report** on the page has the command for your test runner.
3. For coverage, choose **Coverage** and press **Try the demo**.

Coverage goes from 40% to 80%, but no extra code was tested. An untested file is simply missing from the new report.

## 2. Try your own two coverage reports

Both the browser and the published CLI accept Go coverprofiles, coverage.py JSON, LCOV and Cobertura XML. Choose **Coverage** on the page first.

You need one report from the old code and one from the new code. Run the same tests with the same settings both times.

1. Go to the old code (for example, your `main` branch). Run the command for your language.
2. Copy the report somewhere safe and give it a clear name, such as `old`. The next run may overwrite it.
3. Go to the new code and run the same command again.
4. On the page, choose the old file under **Previous report** and the new file under **Current report**. The answer appears by itself.

| Language or tool | Command | File to choose |
| --- | --- | --- |
| Go | `go test -coverprofile=cover.out ./...` | `cover.out` |
| Python (coverage.py) | `coverage run -m pytest` and then `coverage json -o coverage.json` | `coverage.json` |
| Vitest | `npx vitest run --coverage --coverage.reporter=lcov` | `coverage/lcov.info` |
| Jest | `npx jest --coverage --coverageReporters=lcov` | `coverage/lcov.info` |
| .NET | `dotnet test --collect:"XPlat Code Coverage"` | `TestResults/<long id>/coverage.cobertura.xml` |

- Vitest needs its coverage add-on: `npm install -D @vitest/coverage-v8`.
- .NET needs the `coverlet.collector` package in the test project. Each test project writes its own file; compare the same project both times. We checked reports from Coverlet built from its source, but not from the NuGet package, so please tell us if one fails.
- Both files must be the same type, and each must be 10 MiB or smaller.

## 3. What the answer means

| Colour and label | What it means | What to do next |
| --- | --- | --- |
| Amber: **Caution** | The two runs did not measure the same code. The percentage alone can mislead you. | Open **Show files and packages**. Look for files that are in only one report. Were they added, removed, renamed or left out by mistake? |
| Red: **Worse** | The same amount of code was measured and less of it is covered. | Look at the files with fewer covered lines. Was a test removed, skipped or changed? |
| Green: **Better** | The same amount of code was measured and more of it is covered. | Check that the newly covered files are the ones you meant to test. |
| Grey: **Neutral** | The totals match, or you chose only one report. | Add a previous report, or check that you chose the right two files. |

The page also shows one next step under **What to do next**.

CoverWhy only compares counts. It cannot tell you whether the tests are good, whether every test ran, or whether a change is safe to merge.

## 4. Tell us what you think (optional)

Was the answer clear? Did it change what you did next? You can reply in [this GitHub discussion](https://github.com/shoubhitroy-create/coverwhy/discussions/30). It is public, so please remove private file names first. You do not need to share your reports.
