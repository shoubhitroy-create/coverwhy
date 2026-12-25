# Diagnosis demos

Five reproducible cases where a coverage percentage moved, with the reports to compare yourself.

> Needs the unreleased v0.7.0 code in this repository. The projects used here are public examples that we ran ourselves at pinned commits. They do not use, endorse or have any link to CoverWhy.

| Demo | In one line |
| --- | --- |
| [01 Coverage tool upgrade](01-coverage-tool-upgrade/README.md) | A newer Vitest counts half as many lines, so the percentage rises although nothing was tested better. |
| [02 Scope-driven increase](02-scope-driven-increase/README.md) | Coverage jumps from 68.42% to 93.78% because ten untested files were no longer measured. |
| [03 Missing CI shard](03-missing-ci-shard/README.md) | Half the tests never report; coverage goes up or collapses depending on one setting, and counts alone cannot say why. |
| [04 Real regression](04-real-regression/README.md) | A test was removed and one line that used to run no longer does. |
| [05 Tests changed too](05-tests-changed-too/README.md) | Coverage rises while 43 tests stop running, and falls next to a failing test that is not the cause. |

## Is an existing tool enough?

Often, yes.

| Demo | Already solved by | What is left for CoverWhy |
| --- | --- | --- |
| 01 | `genhtml` differential report, if you have the source | A plain sentence without the source tree |
| 02 | `go test` output, if you read it | One summary, and a file-list warning that can fail CI |
| 03 | A CI rule that fails when a shard is missing. This is the right fix | A warning when that rule is absent |
| 04 | `genhtml` or `pycobertura diff`; both are **better**, they name the line | Little: a one-line verdict plus the removed test's name |
| 05 | `pytest`'s own summary; `pycobertura diff` is **better** on lost lines | Test and coverage changes in one place |

CoverWhy compares counts. It does not show which lines changed in LCOV or Cobertura reports.

## Check the numbers

```sh
python3 examples/diagnosis-demos/verify.py
```

This is offline. It checks three things against each other: `expected.json`, the separate counter in `oracle.py` (which never imports CoverWhy), and CoverWhy's JSON. It also checks the totals printed by the original tools.

## Rebuild the reports

```sh
examples/diagnosis-demos/04-real-regression/reproduce.sh /tmp/new-work-dir /tmp/new-output-dir
```

Leave out the second argument to overwrite the committed files. This downloads and runs other projects' code, so use a throw-away container. You need `git`, Python 3.12 and 3.13, and, depending on the demo, Go, Node.js with npm, or LCOV 2.x.

`sanitise.py` removes machine paths, host names, times and failure details from Cobertura and JUnit files. LCOV and Go reports are unmodified tool output. The reports contain names and numbers, not project source code. Files with `SYNTHETIC` in the name come from an edit we made; nothing else does.

We rebuilt every report a second time and got the same files, except that Go wrote a few rows of one profile in a different order.

Recorded on Linux x86-64 with Python 3.13.18 unless a demo says otherwise.
