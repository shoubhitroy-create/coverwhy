# 01: The coverage tool was upgraded

Same source, same 489 passing tests. Only Vitest changed, from 3.2.4 to 4.1.5.

| | Vitest 3.2.4 | Vitest 4.1.5 |
| --- | ---: | ---: |
| Covered lines | 719 | 357 |
| Measured lines | 737 | 365 |
| Coverage | 97.56% | 97.81% |

The percentage rises by 0.25 points while the covered-line count halves. Neither number says anything about the tests.

## Source

- [unjs/ufo](https://github.com/unjs/ufo) at [`f06c800d0c59f2a4a1b9ba65eb6cb61a84419be6`](https://github.com/unjs/ufo/tree/f06c800d0c59f2a4a1b9ba65eb6cb61a84419be6) (v1.6.4), MIT licence
- `vitest` and `@vitest/coverage-v8` 3.2.4, then 4.1.5; TypeScript 5.9.3; Node.js 22.24.0
- Run by us as an example. The project does not use or endorse CoverWhy.

## Commands

[`reproduce.sh`](reproduce.sh) does everything. The measurement, in each case:

```sh
npx vitest run --coverage.enabled --coverage.provider=v8 --coverage.include='src/**' --coverage.reporter=lcovonly
```

Compare, from the repository root:

```sh
D=examples/diagnosis-demos/01-coverage-tool-upgrade/reports
python3 coverwhy.py $D/base.lcov.info $D/head.lcov.info --explain
```

## Expected counts, by hand

Add up the `DA:` rows per file (`oracle.py` does the same):

- Covered: 68+5+91+90+53+107+305 = **719**, then 27+0+31+60+27+43+169 = **357**
- Measured: 68+5+91+97+55+112+309 = **737**, then 27+0+31+63+28+45+171 = **365**

`lcov --summary` gives the same totals. Vitest prints 97.55% and 97.8% because it cuts decimals instead of rounding.

## What existing tools say

Full output is in [`existing-tools.txt`](existing-tools.txt).

- `lcov --summary` (2.0-1): 719 of 737, then 357 of 365. The answer is visible if you compare the counts.
- `genhtml` differential report (2.0-1): `ECB 357`, `EUB 10`. That means 367 lines from the old report are no longer counted (plus the 5 in `index.ts`, which it leaves out).
- `diff-cover` 12.0.0: "No lines with coverage information in this diff", because no source changed.

**Already solved?** Yes, by `genhtml`, if you have the source tree and know its category codes. It is also more precise, because it works line by line.

## What CoverWhy adds

> The percentage increased because less code was measured. The number of covered lines went down.

It marks the change `caution`, not `better`, and suggests checking whether the coverage tool changed version. It needs only the two report files.

## What CoverWhy cannot conclude

- That the upgrade caused this. It only sees counts. We know because we changed nothing else, and because Vitest 3.2.4 with its `experimentalAstAwareRemapping` option also gives 357/365.
- Which count is "right". The tools map code to lines differently.
- It lists all seven files as having fewer covered lines. None of them lost any testing.
