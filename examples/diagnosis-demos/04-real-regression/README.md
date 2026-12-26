# 04: A line that used to run no longer does

A real upstream commit removes one test. Nothing in the package source changes.

| | Before | After |
| --- | ---: | ---: |
| Covered lines in `boltons/iterutils.py` | 387 | 386 |
| Measured lines | 565 | 565 |
| Coverage | 68.50% | 68.32% |
| Passing tests | 485 | 484 |

The line is `iterutils.py:1476`, which raises an error for an invalid size.

The drop is genuine, but it is small and was **deliberate**: the commit message explains that the test pinned exact error wording. A coverage drop is not proof of a mistake.

## Source

- [mahmoud/boltons](https://github.com/mahmoud/boltons), BSD 3-Clause licence
- Head: [`dfd632467c06089a19427e14010e83f57502c9bc`](https://github.com/mahmoud/boltons/commit/dfd632467c06089a19427e14010e83f57502c9bc)
- Base: its parent, [`f5f5cd867ee98f15def2b6a19bfba203de29b961`](https://github.com/mahmoud/boltons/tree/f5f5cd867ee98f15def2b6a19bfba203de29b961)
- coverage.py 7.18.0, pytest 9.0.2, Python 3.13.18
- Run by us as an example. The project does not use or endorse CoverWhy.

## Commands

[`reproduce.sh`](reproduce.sh) does everything. At each commit:

```sh
coverage run --source=boltons -m pytest -q tests
coverage lcov --include=boltons/iterutils.py
```

The whole test suite runs; the committed report covers one file to stay small. For the whole package, `coverage report` gives 2215 missed lines, then 2216, of 7266: also one line.

Compare, from the repository root:

```sh
D=examples/diagnosis-demos/04-real-regression/reports
python3 coverwhy.py $D/base.lcov.info $D/head.lcov.info --tests $D/base.junit.xml $D/head.junit.xml
```

## Expected counts, by hand

The two LCOV files differ in two rows: `DA:1476,1` becomes `DA:1476,0`, and `LH:387` becomes `LH:386`. So covered lines go 387 - 1 = **386** and measured lines stay **565**. coverage.py writes 1 or 0 here, meaning "ran" or "did not run", not how many times.

## What existing tools say

Full output is in [`existing-tools.txt`](existing-tools.txt).

- `genhtml` differential report (LCOV 2.0-1): `LBC 1`, "lost baseline coverage", and its source page marks the line.
- `pycobertura diff` 4.1.0: one more missed line, **1476**, and exits 2.
- `coverage report -m` 7.18.0: 1476 is new in the "Missing" list.
- `diff-cover` 12.0.0: "No lines with coverage information in this diff". It checks changed lines, and only a test file changed.

**Already solved?** Yes. `genhtml` and `pycobertura diff` are better here, because they name the line and CoverWhy does not. Use them if you can.

## What CoverWhy adds

> Coverage decreased. Fewer lines are covered (387 -> 386). 1 test from the older report is not in the newer one.

It marks this `worse` and names the file and the absent test, `test_guiderator_size_bounds`.

## What CoverWhy cannot conclude

- Which line was lost.
- That the absent test caused it, or that the test was deleted rather than renamed.
- Whether the loss matters.
