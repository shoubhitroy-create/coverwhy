# JUnit reports from real tools

`NAME.base.junit` and `NAME.head.junit` are JUnit XML written by the named tool on 26 December 2026 from small synthetic suites.
Afterwards only failure/skip/output text, `message` values, checkout paths, host names and timestamps were replaced.
They do not end in `.xml` because another test reads every `.xml` fixture as a coverage report.
Element structure, counts, durations and test names are as the tool wrote them.

Core change in most pairs: one test breaks, one is skipped, one is removed, one is renamed, one recovers, one stays.

| Files | Tool |
| --- | --- |
| `pytest*` | pytest 9.2.0; pytest-xdist 3.9.0 (`-n2`); pytest-rerunfailures 16.7 (`--reruns 2`) |
| `xmlrunner*` | unittest-xml-reporting 4.0.0 (`-outsuffix`: `--outsuffix ci`) |
| `robot`, `behave` | Robot Framework 7.5.1 `--xunit`; behave 1.3.3 `--junit` |
| `vitest*` | Vitest 5.1.2 `--reporter=junit` |
| `jest-junit*` | Jest 30.5.2, jest-junit 17.0.0 (`-suite-error`: `reportTestSuiteErrors`) |
| `node*`, `bun` | Node.js 22.24.0 and Bun 1.4.5 built-in JUnit reporters |
| `mocha-junit-reporter*` | Mocha 11.7.5, mocha-junit-reporter 2.2.1 (`-pending`: `includePending=true`) |
| `mocha-xunit` | Mocha 12.0.3 built-in `xunit` reporter |
| `playwright*` | @playwright/test 1.66.1 (`-projects`: two projects; `-retry`: `--retries=2`) |
| `playwright-named` | @playwright/test 1.66.1, two projects, `--retries=1`, `PLAYWRIGHT_JUNIT_INCLUDE_PROJECT_IN_TEST_NAME=1`. Per project: `stays` and `flaky` pass, `hard` fails twice over, `gets_skipped` is skipped in head, `breaks` fails in head on firefox |
| `xmlrunner-subtests` | unittest-xml-reporting 4.0.0, `--outsuffix ci`; one `subTest` starts failing, one test stays |
| `xmlrunner-subtest-skip` | unittest-xml-reporting 4.0.0, `--outsuffix ci`; one `subTest` starts calling `skipTest`, one test stays |
| `jest-junit-todo-change` | Jest 30.5.2, jest-junit 17.0.0; a passing test becomes `test.todo` |
| `cucumber`, `jasmine-reporters` | @cucumber/cucumber 13.3.0 `junit`; Jasmine 7.1.0, jasmine-reporters 2.5.2 |
