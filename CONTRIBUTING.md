# Contributing to CoverWhy

Thanks for helping improve CoverWhy — bug reports, edge-case fixtures, docs fixes, and blunt feedback explaining where native tooling is simpler are all genuinely welcome.

## Design principles

- **Zero runtime dependencies** — standard library only across `coverwhy.py`, `pydiff.py`, `baseline.py`, and `summary.py`.
- **Python 3.9+ compatibility** — avoid syntax or stdlib features added in Python 3.10+.
- **Strict security posture** — `docs/index.html` and `--html` exports must keep strict Content-Security-Policy headers and escape all profile-derived strings. GitHub Action workflows stay safe on fork pull requests with `permissions: contents: read` and `env:` variable passing.
- **Exact accounting** — per-file and per-package `impact_pp` values must sum to `delta_pp`, and threshold comparisons must use exact `Fraction` arithmetic.
- **Honest metrics & backward compatibility** — default `compare()` JSON keys (`before`, `after`, `delta_pp`, `scope_changed`, `files`) stay stable; incompatible metrics (Go statements vs Python executable lines) are rejected explicitly rather than blended.

## Architecture at a glance

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for the module map, data flow, and security invariants.

## Development setup & checks

```bash
# 1. Editable or isolated local install (Python 3.9+, zero runtime deps)
python3 -m venv /tmp/coverwhy-env
/tmp/coverwhy-env/bin/pip install -e .
/tmp/coverwhy-env/bin/coverwhy --version

# 2. Full unit & integration test suite (install coverage.py to run all 95 tests)
/tmp/coverwhy-env/bin/pip install coverage
/tmp/coverwhy-env/bin/python -m unittest -v

# 3. Static checks (optional dev tools)
ruff check --select=F,B,W coverwhy.py pydiff.py baseline.py summary.py
mypy --ignore-missing-imports coverwhy.py pydiff.py baseline.py summary.py

# 4. Browser parity test (Linux with Chromium and Playwright)
PYTHONPATH=. python3 tests/browser.py
```

## Regression & mutation expectations

- When fixing a parsing, accounting, or security bug, include a **minimal anonymized fixture** (never paste private source code or tokens) and verify the regression test actually fails without your fix.
- Do **not** weaken validation globally to accommodate a buggy producer version (follow the `coverage.py < 7.13.1` version-gated pattern in `coverwhy.py`).

## AI-assistance policy

AI-assisted contributions are allowed if disclosed honestly in the PR description. Contributors remain responsible for reviewing, testing, and accurately explaining every line submitted.

## Versioning, releases & issue triage

- **Semantic versioning (pre-1.0):** `0.x.y` — patch releases (`0.5.1`) fix bugs, docs, and compatibility without breaking existing CLI flags or default JSON keys; minor releases (`0.6.0`) add new optional capabilities.
- **Releases:** Tagged `vX.Y.Z` from `main` after hosted CI, browser parity, wheel `twine check --strict`, and clean-room install pass. Historical tags are never force-moved.
- **Triage:** Issues are labeled by scope (`bug`, `enhancement`, `good first issue`, `security`). Confirm reproduction before coding large changes.
- **Security reports:** See [`SECURITY.md`](SECURITY.md).

## Submitting a change

1. Fork the repository and create a branch from `main`.
2. Add or update unit tests (and `tests/browser.py` if changing `docs/index.html`).
3. Keep PRs narrowly scoped; run the checks above and disclose AI assistance if used.
4. Open a pull request explaining the problem, root cause, behavior change, and exact test results.
