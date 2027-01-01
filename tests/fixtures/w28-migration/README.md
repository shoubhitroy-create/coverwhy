# W28 Codecov Migration Fixtures

Synthetic local fixtures used by `test_w28_codecov_migration_report.py` and
`scripts/w28_codecov_migration_report.py`.

## Contents

- `codecov-enterprise.yml`: Exercises flags, components (`flag_regexes` +
  paths), project/patch thresholds, `coverage.status.changes`, `ignore`,
  `fixes`, `carryforward`, `codecov.notify.after_n_builds`, `comment`,
  `slack_app`, `github_checks`, `parsers`, and a synthetic all-zero
  `codecov.token` placeholder (`00000000-0000-0000-0000-000000000000`) used
  strictly to verify secret redaction.
- `codecov-clean-lcov.yml`: Clean LCOV configuration where every setting maps
  to an equal CoverWhy rule (exit 0).
- `codecov-mixed-go-py.yml`: Mixed Go (statements) + Python (lines) example
  showing why W28 keeps units separate and emits `baseline: null` on mixed
  `max_drop_pp`.
- `codecov-carryforward-trap.yml`: Carryforward configuration paired with the
  native Python control fixture to prove missing carried flags stay `STALE` /
  `inconclusive`, never fresh green.
- `native-python-control/`: Tiny local Python package with authentic
  `coverage.py` 7.17.3 JSON reports (`pricing.json`: 10/10 = 100%,
  `billing.json`: 5/14 = 35.71%, `combined-base.json`: 15/24 = 62.50%).
- `native-go-control/`: Tiny local Go module with an authentic `go test`
  `covermode=count` profile (`reports/go-calc.out`: 83.3% of statements).

Regenerate Python reports offline with:
`PYTHONPATH=. coverage run --data-file=.cov-pricing --source=shop -m unittest discover -s tests -p test_pricing.py`
and `coverage json --data-file=.cov-pricing -o reports/pricing.json --include="shop/pricing.py"` (and similarly for `billing`).
Regenerate Go profile offline with:
`GOPROXY=off go test -count=1 -covermode=count -coverprofile=reports/go-calc.out ./...`
