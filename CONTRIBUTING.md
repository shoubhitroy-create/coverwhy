# Contributing to CoverWhy

Thanks for helping improve CoverWhy.

## Design principles

- **Zero runtime dependencies** — standard library only in `coverwhy.py` and `summary.py`.
- **Python 3.9+ compatibility** — avoid syntax or stdlib features added in Python 3.10+.
- **Strict security posture** — `docs/index.html` and `--html` exports must keep strict Content-Security-Policy headers and escape all profile-derived strings. GitHub Action summaries must remain safe on fork pull requests with `contents: read`.
- **Exact accounting** — per-file and per-package `impact_pp` values must sum to `delta_pp`, and threshold comparisons must use exact `Fraction` arithmetic.
- **Backward compatibility** — default `compare()` JSON keys (`before`, `after`, `delta_pp`, `scope_changed`, `files`) stay stable.

## Local checks

Run the unit tests:

```bash
python3 -m unittest -v
```

Check the CLI and package install:

```bash
python3 -m venv /tmp/coverwhy-env
/tmp/coverwhy-env/bin/pip install .
/tmp/coverwhy-env/bin/coverwhy --version
/tmp/coverwhy-env/bin/coverwhy examples/base.out examples/head.out
```

Run the browser parity test (Linux with Google Chrome and Playwright):

```bash
PYTHONPATH=. python3 tests/browser.py
```

## Submitting a change

1. Fork the repository and create a branch from `main`.
2. Add or update unit tests (and `tests/browser.py` if changing `docs/index.html`).
3. Include minimal anonymized Go coverage profiles when fixing a parsing or accounting bug.
4. Open a pull request explaining the problem, behavior change, and test results.
