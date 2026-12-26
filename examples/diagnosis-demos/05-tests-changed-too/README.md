# 05: The tests changed as well

Two cases where the coverage number alone gives the wrong impression.

| Case | Coverage | Tests |
| --- | --- | --- |
| **a.** An optional dependency is missing | 898/958 -> **900**/958 lines, up 0.21 points | 43 newly **skipped** |
| **b.** Python 3.12 -> 3.13 | 567/788 -> **566**/788 lines, down 0.13 points | 1 newly **failing** |

In **a**, coverage improves because the tests ran the fallback code. Seven lines stopped running and nine others started: -7 + 9 = +2.

In **b**, the failing test and the lost line are **unrelated**. The test is about `tbutils`; the line is `funcutils.py:306`. Leaving the failing test out gives the same one-line difference.

## Source

- **a:** [astanin/python-tabulate](https://github.com/astanin/python-tabulate) at [`268615a5c27dc40e5c22454c07b44d5c50410da0`](https://github.com/astanin/python-tabulate/tree/268615a5c27dc40e5c22454c07b44d5c50410da0), MIT licence. Python 3.13.18, pytest 9.0.2, coverage.py 7.18.0, numpy 2.4.4, pandas 3.0.2. Base has `wcwidth` 0.6.0 installed; head does not.
- **b:** [mahmoud/boltons](https://github.com/mahmoud/boltons) at [`9005642440e1479dd26c2c5d64c27f596445aaac`](https://github.com/mahmoud/boltons/tree/9005642440e1479dd26c2c5d64c27f596445aaac) (23.1.1), BSD 3-Clause licence. Python 3.12.3, then 3.13.18; pytest 8.4.2, coverage.py 7.18.0. This is an old release on a newer Python, not a bug report about the current one.
- Run by us as examples. Neither project uses or endorses CoverWhy.

## Commands

[`reproduce.sh`](reproduce.sh) does everything. Each run is `coverage run --source=PACKAGE -m pytest --junitxml=...` followed by `coverage xml`. For **b** the committed report covers two files to stay small; the whole package goes from 2562 to 2563 missed lines of 7361.

Compare, from the repository root:

```sh
D=examples/diagnosis-demos/05-tests-changed-too/reports
# a, without and then with test results
python3 coverwhy.py $D/skipped-base.cobertura.xml $D/skipped-head.cobertura.xml --explain
python3 coverwhy.py $D/skipped-base.cobertura.xml $D/skipped-head.cobertura.xml --tests $D/skipped-base.junit.xml $D/skipped-head.junit.xml
# b
python3 coverwhy.py $D/failing-base.cobertura.xml $D/failing-head.cobertura.xml --tests $D/failing-base.junit.xml $D/failing-head.junit.xml
```

## Expected counts, by hand

- **a:** 797+0+101 = **898**, then 799+0+101 = **900**, of 855+2+101 = **958**. Skipped tests: 1, then 44, so **43** more.
- **b:** 287+280 = **567**, then 286+280 = **566**, of 418+370 = **788**. Tests: 415 passed, then 414 passed and **1** failed.

## What existing tools say

Full output is in [`existing-tools.txt`](existing-tools.txt).

- `pytest` prints the skipped and failing totals, and fails the build in **b**.
- `coverage report` 7.18.0: 93.737% -> 93.946% in **a**, with no hint of the skipped tests.
- `pycobertura diff` 4.1.0: in **a** it names all seven lost lines and exits 3. In **b** it names line 306 and exits 2.

**Already solved?** Case **b**, yes: a failing test already stops CI. Case **a**, partly: `pytest` shows `44 skipped`, but stays green. For the lost lines, `pycobertura diff` is better than CoverWhy, which shows only the net +2.

## What CoverWhy adds

Case **a**, coverage only. This is marked `better`, which is misleading here:

> Coverage increased. More lines are covered (898 -> 900).

Case **a**, with `--tests`. Now it is marked `caution`:

> Coverage increased. More lines are covered (898 -> 900). 43 tests are newly skipped.

Case **b**, with `--tests`:

> Coverage decreased. Fewer lines are covered (567 -> 566). 1 test that passed before now fails.

## What CoverWhy cannot conclude

- In **a**, that seven lines were lost. It compares totals per file, so gains hide losses.
- In **b**, that the failure caused the drop. It did not, although the headline puts them side by side. CoverWhy's "Limits" line says the same.
- Why the tests were skipped or failed.
