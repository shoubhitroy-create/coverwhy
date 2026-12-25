# Cobertura fixtures (real producer output)

Generated 2026-12-26 on Linux from tiny throwaway sources. The only edit is
path sanitising: the scratch directory was replaced by `/work` (also inside the
dotted package names of `coveragepy-two-sources.xml`).

Expected counts are the producer's own text summary, or for the two-source
case hand-counted source lines. None come from `cobertura.py`.

| fixture | producer | producer's totals (covered/measured lines) |
|---|---|---|
| coveragepy.xml | coverage.py 7.18.0, branch | calc 6/8, util 2/2, `__init__` 0/0 |
| coveragepy-two-sources.xml | coverage.py 7.18.0 | a/util.py 1/1, b/util.py 2/3 (hand count) |
| gcovr.xml | gcovr 8.9, gcc 13 | m.c 4/6 |
| jest.xml | Jest 30.5.2 | 4/6 |
| nyc.xml | nyc 18.0.0 | 4/6 (66.66%) |
| vitest-istanbul.xml | Vitest 3.2.7, @vitest/coverage-istanbul 3.2.7 | 3/5 (60%) |
| vitest-v8.xml | Vitest 3.2.7, @vitest/coverage-v8 3.2.7 | 7/12 (58.33%) |
| phpunit.xml | PHPUnit 9.6.17, PHP 8.3, pcov | 3/5 |

What they show: all but coverage.py emit a DOCTYPE; Istanbul (Jest, nyc,
Vitest) lists declaration lines only under `<method>`, outside its own
`lines-valid`; PHPUnit writes two classes for one file.

## Commands

```sh
# Python: src1/pkg/{__init__,calc}.py, src2/util.py, run.py
coverage run --branch --source=src1,src2 run.py && coverage xml -o coveragepy.xml
# two sources, run from two/run with same-named ../a/util.py and ../b/util.py
coverage run --source=../a,../b r.py && coverage xml -o coveragepy-two-sources.xml
# C: m.c
gcc --coverage -O0 m.c -o m && ./m && gcovr --cobertura-pretty --cobertura gcovr.xml
# JavaScript: src/calc.js (CommonJS), src/esm.js (same code, ES exports)
npx jest --coverage --coverageReporters=cobertura --coverageReporters=text
npx nyc --reporter=cobertura --reporter=text node -e "const c=require('./src/calc.js');c.add(1,2);c.sign(1)"
npx vitest run esm.test.mjs --globals --coverage.enabled --coverage.provider=istanbul \
  --coverage.reporter=cobertura --coverage.reporter=text --coverage.include=src/esm.js   # also: provider=v8
# PHP: src/Calc.php, tests/CalcTest.php
phpunit --coverage-filter src --coverage-cobertura phpunit.xml --coverage-text tests
```

## Not tested

Package hosts were not reachable where these were made, so there is no real
output from: Coverlet (NuGet), the Java `cobertura` tool (Maven Central),
simplecov-cobertura (RubyGems), gocover-cobertura (Go module proxy). Nothing
was generated on Windows, so backslash paths are covered only synthetically.

## Compared with pycobertura 4.1.0

Run on these fixtures and on a two-class duplicate. pycobertura is a fuller
tool (source-annotated diffs, many output formats) and depends on lxml, click,
jinja2, ruamel.yaml and tabulate. Its totals differ from `parse_cobertura`:

- a partially covered branch line counts as not hit (coveragepy.xml: 7 hits of
  10 statements, against 8 of 10 here and in coverage.py's line columns);
- the same line in two classes of one file counts twice (2 statements, here 1).

Its `diff` wants the source trees unless `--no-source` is given.
