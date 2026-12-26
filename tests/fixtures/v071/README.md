# Producer fixtures added for 0.7.1

Generated 2026-12-26 on Linux x86_64. The only edit is path sanitising: the
scratch directory was replaced by `/work`. Used by `test_v071_producers.py`.
Expected totals come from the producer's own summary, not from CoverWhy.

| file | producer | native total | SHA-256 prefix |
|---|---|---|---|
| coveragepy-6.5.0-empty-module.info | coverage.py 6.5.0, Python 3.13 | 4/4 (`coverage report`) | d49752afb8218c05 |
| coveragepy-7.6.1-empty-module.info | coverage.py 7.6.1, Python 3.13 | 4/4 | 00069c7a4009562c |
| coveragepy-7.13.0-empty-module.json | coverage.py 7.13.0, Python 3.13 | 4/4 | e79ff8205f47473e |
| coveragepy-7.18.0-two-roots-mask.xml | coverage.py 7.18.0 | 4/5 | 6af23fa49dcaec6d |
| pytest-cov-7.1.0-two-roots-base.xml | pytest-cov 7.1.0, coverage.py 7.18.0 | 16/19 | 8113b418650e6b3e |
| pytest-cov-7.1.0-two-roots-head.xml | same, one function added to pkg/calc.py | 17/23 | 23c9eac96ed83530 |
| node-22.24.0-test.info | Node 22.24.0 `--test` lcov reporter | 20/27 (spec reporter: 74.07%) | 527f9e1638d33675 |

## Commands and sources

- Empty module: `pkg/__init__.py` (empty), `pkg/comment.py` (one comment),
  `pkg/m.py` (one function), `run.py` imports both and calls it.
  `coverage run --source=. run.py`, then `coverage lcov` or `coverage json`.
- Mask: `a/util.py` is `def f():` / `return 1` / blank / `f()` (3 of 3 run);
  `b/util.py` is `def g():` / `return 1` (1 of 2). `.coveragerc` has
  `source = a, b`; `coverage run r.py && coverage xml`, where `r.py` runs both
  files with `runpy.run_path`.
- pytest-cov: packages `pkg` and `other`, each with `__init__.py` and
  `calc.py`. `pytest --cov=pkg --cov=other --cov-report=xml`.
- Node: `node --experimental-strip-types --test --experimental-test-coverage
  --test-reporter=lcov --test-reporter-destination=lcov.info run.test.js`
