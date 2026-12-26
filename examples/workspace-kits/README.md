# Find your first pair of reports

From a trusted source checkout, try the saved Python example. No test runner,
build, network connection or account is needed to inspect these files.

```sh
python -m coverwhy_workspace scan examples/workspace-kits/python/head
python -m coverwhy_workspace pair examples/workspace-kits/python/base examples/workspace-kits/python/head
```

The first command should find coverage.json and reports/junit.xml. The second
should match each one to its own earlier copy. Choose the coverage command
for executable lines or the JUnit command for test outcomes. These are separate
questions. Before running a suggested command on real data, check that both
runs finished and that their runner, test selection and coverage scope agree.

Replace `python` in **both directory arguments** with one of the kits below.
The last column links the exact scan and pair transcripts from the repository
root. Each base and head directory represents a saved snapshot.

| Kit | Where to look | What the producer recorded | Output |
| --- | --- | --- | --- |
| python | coverage.json and reports/junit.xml | 3/4 to 4/4 lines, one to two passing tests | [Python](python/expected.txt) |
| jest | coverage/lcov.info | 3/4 to 4/4 lines | [Jest](jest/expected.txt) |
| go | coverage.out | 2/3 to 3/3 statements | [Go](go/expected.txt) |
| java | target/surefire-reports/TEST-PriceTest.xml | Two passes, then one pass and one skip | [Maven](java/expected.txt) |
| dotnet | TestResults/coverage.cobertura.xml | 25/51 to 39/51 lines, with different input sets | [Coverlet](dotnet/expected.txt) |

## How these files were made

Producer commands below describe fixture creation only. The workspace
assistant never runs them. Python, Jest, Go and Java were run on Linux x86_64.

- **Python 3.12.14, pytest 9.0.3, pytest-cov 7.1.0, coverage.py 7.13.5.**
  `price(count)` raises ValueError for a negative count and returns twice
  the count otherwise. The base checks two items. The head adds a negative
  case. Each run used `python -m pytest -q --cov=price --cov-report=term --cov-report=json:coverage.json --junitxml=reports/junit.xml`,
  with output names arranged for the kit. The JUnit hostname was removed.
- **Jest 30.2.0, Node 24.22.3.** `price.js` exports a function returning
  zero for a negative quantity and twice the quantity otherwise. The base
  tests two items. The head adds a negative case. We ran
  `jest --runInBand --coverage --coverageReporters=lcov --coverageReporters=json-summary`
  and checked the line counts against the accompanying JSON summary.
- **Go 1.27.5.** `go test -count=1 -coverprofile=coverage.out .` measured
  a price function returning zero for negative quantities and twice the
  quantity otherwise. The second snapshot adds a negative-input test.
- **Maven 3.9.9, Surefire 3.2.5, JUnit Jupiter 5.10.2, OpenJDK 21.**
  The two tests check absolute values of zero and minus two. The negative
  test starts with `Assumptions.assumeTrue(!Boolean.getBoolean("positiveOnly"))`.
  After compilation with ECJ 3.39.0 targeting Java 17, the runs used
  `mvn -o org.apache.maven.plugins:maven-surefire-plugin:3.2.5:test -DpositiveOnly=false`
  and then `-DpositiveOnly=true`. Surefire recorded the aborted assumption
  as skipped. The XML properties block was removed to omit local machine data.
- **Coverlet 10.1.1.** These are the unchanged
  [console producer fixtures](../../tests/fixtures/cobertura/producers/README.md)
  `coverlet-tests-b.xml` and `coverlet-merged.xml` from v0.7.1. The second
  includes hits from run A as well as B. A path match alone cannot detect
  this change. Require identical merge inputs for a like-for-like comparison.
  The original producer was built from source. No local .NET SDK, NuGet
  collector or fresh .NET run is claimed here.
