# Explain test reports

> **Published v0.8.0.** In a fresh virtual environment, install `python3 -m pip install coverwhy==0.8.0`, then run `coverwhy-tests demo` and `coverwhy-platform catalog`. The integrated specialist workflows remain experimental.

`coverwhy-tests` reads the JUnit XML that most test runners can write, and tells you which failures belong together, what changed since another run, and whether the report itself looks complete. It works offline, without an account, and does not use AI.

| I have | Command |
| --- | --- |
| nothing yet | `coverwhy-tests demo` |
| one report | `coverwhy-tests diagnose results.xml` |
| two runs | `coverwhy-tests compare old.xml new.xml` |
| several runs | `coverwhy-tests history monday.xml tuesday.xml wednesday.xml` |
| tests and coverage of two runs | `coverwhy-tests changes --tests old.xml new.xml --coverage old.json new.json` |

Prefer a browser? Open `docs/index.html` in the matching release checkout for test reports. Use the CLI for `history`. The hosted coverage page can be on an earlier release. Your files stay in the browser.

## Get a report

| Tool | Command | Checked with |
| --- | --- | --- |
| pytest | `pytest --junitxml=results.xml` | 8.4, 9.2 |
| Vitest | `npx vitest run --reporter=junit --outputFile=results.xml` | 3.2, 5.1 |
| Jest | `npx jest --reporters=jest-junit` (needs the `jest-junit` package) | Jest 30, jest-junit 16 and 17 |
| Node.js | `node --test --test-reporter=junit --test-reporter-destination=results.xml` | Node 22 |
| Go | `gotestsum --junitfile results.xml ./...` | gotestsum 1.13, go-junit-report 2.1 |
| Maven | `mvn test`, then give the folder `target/surefire-reports` | Surefire 3.5.2 |
| Gradle | `gradle test`, then give the folder `build/test-results/test` | JUnit 5.10 |
| .NET | `dotnet test --logger "junit;LogFilePath=results.xml"` (needs `JunitXml.TestLogger`) | 4.1.0 with xUnit |

"Checked" means that [a script](../tests/triage_native.py) ran the real tool in CI, or that a report from it is in `tests/fixtures`. See the [other tools whose report shape was checked](test-health.md#tools-checked-with---tests). Visual Studio TRX, NUnit and xUnit.net XML are other formats; you get a message that says so.

A folder counts as one run. All JUnit files in it are read, including subfolders; other XML files are left out and counted. Links are not followed; you are told if there were any. A damaged or empty report in the folder makes the result "incomplete", and is refused in a comparison.

## What you get

```text
$ coverwhy-tests demo
14 of 100 tests failed. 12 of them report the same error: ConnectionRefusedError: [Errno 111] Connection refused: orders-db at 127.0.0.1:<port>.

Failure groups, largest first
  1. 12 tests: ConnectionRefusedError: [Errno 111] Connection refused: orders-db at 127.0.0.1:<port>
     - tests.test_orders::test_order_1
     ...
     - and 7 more (--all lists every one)
     - differs between tests: port. First message: [Errno 111] Connection refused: orders-db at 127.0.0.1:50001
  2. 2 tests: [setup] FileNotFoundError: [Errno 2] No such file or directory: 'fixtures/report.json'
```

### Failure groups

Failures are in one group when the report gives them the same error type and text. Details that change from run to run are replaced first: addresses, ports, ids, dates, durations, temporary paths, line numbers and numbers of six or more digits. The output says which were replaced, and shows an original message.

- Other numbers stay, so `assert 1 == 2` and `assert 3 == 4` are two groups. In a comparison, no value is replaced.
- When in doubt, failures stay apart. Go writes log lines exactly like errors, so a test that also logs can end up in a group of its own.
- **The same error text does not prove the same cause.** Different texts can also have one cause.
- Labels such as `timeout`, `assertion`, `setup` or `crash` come from words in the report. Without evidence there is no label.
- A failure without a message is shown as such, not guessed.

### Is the report complete?

A run that crashes can leave a report that looks fine. You are told when the file is cut off, when the report's totals are higher than its list of tests, when an error belongs to a whole suite, and when a suite's output contains a crash. Some tools count retries or subtests differently, so different totals are a reason to check, not proof of a problem. **Matching totals do not prove that every test ran.**

### Two runs

Tests are matched by exact suite, class, file and name. Names used more than once are never paired by guesswork; they are listed for you to check. A missing test is never treated as passed. A cut-off report is refused, because its missing tests would look like removed tests.

Times are compared only with `--timing`, for tests that passed in both runs, and only when they differ by at least 0.1 s and 50%. Use it when both runs had the same machine and settings: one slow run proves little.

### Several runs

`history` shows each test as a row such as `PFPPFP`. It lists tests that changed between passing and failing more than once, that started to fail, that failed every time, and that are missing from the last run, with the number of runs behind each statement. It does not call a test flaky: the code or the machine may have changed between runs. Byte-identical report copies remain visible in the raw outcome row, but only the first copy contributes to failure or timing trend evidence. Observed failure frequency is the fraction of distinct report contents with known pass, failure or error outcomes; skips, unknown, absent and ambiguous records are excluded. This is not a probability of future failure. Distinct contents do not prove independent executions. If the last known supplied outcome is a duplicate that disagrees with the last distinct known outcome, a one-way pass/fail transition is marked uncertain, not started or stopped failing. A time trend needs three positive passing times in each half of the ordered first occurrences of distinct reports, with no overlap between the halves; a test with zero-duration readings is not judged because timer resolution is unknown. Timing trends are also withheld when a test identity is ambiguous in any supplied run.

### Tests and coverage

`changes` puts both next to each other. If something might be related, it says so under "Possibly related (not proven)". The reports never show that one change caused another.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | There is a result, **even if tests failed** |
| 2 | There is no result: a file is missing, is not JUnit XML, or cannot be compared |

These commands never fail a build because of test results. Keep your test runner's own exit code as the gate. To fail on a regression between two runs, use the strict comparison below. See the [migration guide](migration-v0.8.0.md) for timing gate and encoding changes.

```sh
coverwhy-tests old.xml new.xml --comparable --fail-on-regression
```

## In GitHub Actions

Add one step after your tests. It explains the results in the job summary. The job still fails when the tests fail, because the test step failed.

```yaml
on: pull_request
permissions:
  contents: read
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      # ... check out, set up and install as you do now
      - run: pytest --junitxml=results.xml
      - name: Explain the test results
        if: ${{ !cancelled() }}
        uses: shoubhitroy-create/coverwhy@7c06e37141d3890e4bc4a6b336314a750ff4a35e # v0.8.0
        with:
          tests-head: results.xml
```

- `tests-base` adds a comparison with an older run. Make both reports in the same job from the base and the pull request commit. Do not download a base report that a pull request from a fork could have written.
- With `head` and `base` as well, the coverage summary comes first and is unchanged. Test results never change the coverage check.
- If the test runner crashed before it wrote a report, the summary says that the file does not exist. The step fails only when there is no coverage to report either.
- Use `pull_request`, not `pull_request_target`. The step needs no token or secret.

Elsewhere, print Markdown yourself: `coverwhy-tests diagnose results.xml --markdown`. Test names and messages are escaped for Markdown, and lists are shortened.

## JSON

Add `--json` to any command. Each result has `schema` (`coverwhy.tests.diagnose`, `.compare`, `.history` or `.changes`) and `schema_version` (1). Within a version, keys may be added but not renamed or removed. Read `clusters`, `counts` and `completeness` for one run; `status`, `counts`, `outcomes`, `scope`, `integrity` and `new_failure_groups` for two. All tests are included. Sentences such as `headline` and `next_steps` are for people and may be reworded.

`status` for two runs is `worse` (a test fails that did not before), `caution` (something is missing, skipped, unclear or damaged), `better` or `same`.

## Limits

- JUnit XML has no single standard. Unknown parts are skipped and counted; an unknown status or an unknown element inside a test is never treated as passed.
- 32 MiB per file and 128 MiB per run, 100,000 tests per run. The page reads 10 MiB per file.
- Document type declarations and entities are refused. Files named inside a report are never opened.
- Messages, class names and file names can be private. Look before you share a result. The strict comparison prints no messages; these commands do.
