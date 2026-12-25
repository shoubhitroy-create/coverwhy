# 03: A CI shard did not report

Tests are split into two shards. In the head run, shard B's report never arrives. Same commit, same tests, so nothing in the project got worse.

| Case | Coverage | Covered / measured lines | File list |
| --- | --- | --- | --- |
| **a.** Only imported files are measured | 76.33% -> **77.10%** | 803/1052 -> 404/524 | 3 files gone |
| **b.** All files are measured (`--source`) | 76.33% -> **38.40%** | 803/1052 -> 404/1052 | **unchanged** |
| **c. SYNTHETIC:** shard B reports, but its tests are skipped | 76.33% -> **38.40%** | 803/1052 -> 404/1052 | **unchanged** |

The same missing shard raises coverage in **a** and halves it in **b**.

**The ambiguity:** the coverage reports of **b** and **c** are byte-for-byte identical. In **b** the tests are fine and a file is missing. In **c** the tests really stopped running. Without `--tests`, CoverWhy says exactly the same about both, and calls both `worse`.

## Source

- [mahmoud/boltons](https://github.com/mahmoud/boltons) at [`d31d821d56c8f7756af9c30a864077f2e5855321`](https://github.com/mahmoud/boltons/tree/d31d821d56c8f7756af9c30a864077f2e5855321), BSD 3-Clause licence
- coverage.py 7.18.0, pytest 9.0.2, Python 3.13.18
- We made up the two shards and use only six modules, to keep the files small. This is not the project's CI, and the project does not use or endorse CoverWhy.
- **SYNTHETIC:** for case **c** we added a file-level `pytest.skip` to shard B's three test files. The reports still come from a real run.

## Commands

[`reproduce.sh`](reproduce.sh) does everything: it runs each shard, then `coverage combine` and `coverage xml`. Compare, from the repository root:

```sh
D=examples/diagnosis-demos/03-missing-ci-shard/reports
# a
python3 coverwhy.py $D/imported-both.cobertura.xml $D/imported-only-a.cobertura.xml --explain
# b, then c, without test results: identical output
python3 coverwhy.py $D/source-both.cobertura.xml $D/source-only-a.cobertura.xml --explain
python3 coverwhy.py $D/source-both.cobertura.xml $D/source-b-skipped-SYNTHETIC.cobertura.xml --explain
# b, then c, with test results: they differ
python3 coverwhy.py $D/source-both.cobertura.xml $D/source-only-a.cobertura.xml --tests $D/both.junit.xml $D/only-a.junit.xml
python3 coverwhy.py $D/source-both.cobertura.xml $D/source-b-skipped-SYNTHETIC.cobertura.xml --tests $D/both.junit.xml $D/b-skipped-SYNTHETIC.junit.xml
```

## Expected counts, by hand

- Shard A's files: 125+94+185 = **404** covered of 150+137+237 = **524**
- Shard B's files: 110+90+199 = **399** covered of 123+108+297 = **528**
- Both: 404+399 = **803** of 524+528 = **1052**
- Tests: 34 in shard A, 35 in shard B, 69 together

## What existing tools say

Full output is in [`existing-tools.txt`](existing-tools.txt).

- `coverage report` 7.18.0: 76.33%, then 77.10% (a) or 38.40% (b and c). In **b** it shows three files at 0.00%, a strong hint.
- `pycobertura diff` 4.1.0: lists the three files. In **a** it reports `+0.77%` and exits 0, so a CI check would pass. In **b** it exits 2.

**Already solved?** Yes, one step earlier. Make CI fail when a shard's artifact is missing (for example `if-no-files-found: error` on upload, and check the number of files before combining). Do that first. No report comparison replaces it.

## What CoverWhy adds

Case **a**, with `--tests`:

> The percentage increased because less code was measured. The number of covered lines went down. 35 tests from the older report are not in the newer one.

Cases **b** and **c**, without `--tests`:

> Coverage decreased. Fewer lines are covered (803 -> 404).

Case **b**, with `--tests`:

> Coverage decreased. Fewer lines are covered (803 -> 404). 35 tests from the older report are not in the newer one.

Case **c**, with `--tests`:

> Coverage decreased. Fewer lines are covered (803 -> 404). The newer run has 3 more skipped test records. 35 tests from the older report are not in the newer one.

**b** has 34 test records and 0 skipped; **c** has 37 records and 3 skipped.

## What CoverWhy cannot conclude

- In **b**, that a shard is missing. Without `--tests` it cannot tell this from a real loss. Because some files lost all their covered lines, it suggests checking that every shard ran.
- Even with `--tests`, whether 35 absent tests were deleted, renamed or never reported. Deleting shard B's test files would give the same two reports as losing the shard. Only the CI artifact list can settle that.
