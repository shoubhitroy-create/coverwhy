# LCOV fixtures from real producers

Generated on 2026-12-26, Linux x86_64. Absolute build directories in SF paths
were replaced with `/work/c/` and `/work/rs/` (`sed`); nothing else was edited.
Expected counts in `test_lcov.py` come from each producer's own summary.

## JavaScript (Node 22.24.0)

Sources: `src/math.js` (`add`, `sign` with one `if`, unused `unused`) and
`src/idle.js` (never imported). The test calls `add(1, 2)` and `sign(5)`.
Summaries: the `json-summary` reporter from the same run.

- `vitest.info`: vitest 5.1.2 + @vitest/coverage-v8 5.1.2
  `npx vitest run --coverage.enabled --coverage.include='src/**' --coverage.reporter=lcov --coverage.reporter=json-summary`
- `jest.info`: jest 30.5.2
  `NODE_OPTIONS=--experimental-vm-modules npx jest --coverage --collectCoverageFrom='src/**' --coverageReporters=lcov --coverageReporters=json-summary --transform='{}'`
- `c8.info`: c8 12.0.0
  `npx c8 --all --src=src --reporter=lcov --reporter=json-summary node test/m.js`

## C (same three functions in calc.c, plus main.c)

- `gcc-lcov-2.0.info`: gcc 13.3.0, lcov 2.0-1
  `gcc --coverage -O0 calc.c main.c -o t && ./t`
  `lcov --capture --directory . -o gcc.info --rc branch_coverage=1`
  Summary: `lcov --summary gcc.info --rc branch_coverage=1` (7 of 10 lines).
- `gcc-lcov-2.3.1.info`: same data, lcov 2.3.1 from its GitHub release
  tarball (emits `FNL`/`FNA`).
- `clang-llvm-cov.info`: clang / llvm 18.1.3
  `clang -fprofile-instr-generate -fcoverage-mapping calc.c main.c -o tc`
  `LLVM_PROFILE_FILE=t.profraw ./tc && llvm-profdata-18 merge t.profraw -o t.profdata`
  `llvm-cov-18 export -format=lcov tc -instr-profile=t.profdata`
  Summary: `llvm-cov-18 report`.

## Rust

- `cargo-llvm-cov.info`: cargo-llvm-cov 0.9.4, rustc/cargo 1.80.1 (Ubuntu), LLVM 18
  `cargo llvm-cov --lcov --output-path rs.info`
  Summary: `cargo llvm-cov report --summary-only` (16 lines, 5 missed).

## Python 3.13.18

- `coveragepy.info`: coverage 7.18.0, `coverage run --branch --source=. run.py`,
  `coverage lcov --include='*.py'`. Summary: `coverage report`.
- `coveragepy-checksums.info`: same data with `[lcov] line_checksums = True`.

## Not tested

Dart and Flutter: the sandbox blocked storage.googleapis.com and pub.dev, so no
Dart/Flutter output was generated. Also untested: Windows-produced tracefiles
(covered only by hand-written inputs), Go-to-LCOV converters, JaCoCo and PHPUnit.
