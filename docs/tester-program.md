# Independent Tester Program

CoverWhy is looking for honest technical feedback from Go and Python developers willing to try it on one real repository for five minutes. There are **no incentives** for stars or positive reviews — negative feedback and *"native tooling / Codecov is better for us"* are genuinely useful.

## 5-Minute Testing Procedure

1. **Try the offline demo (no install):** open [https://shoubhitroy-create.github.io/coverwhy/](https://shoubhitroy-create.github.io/coverwhy/) and click one misleading example (*deleted file* or *`# pragma: no cover`*) vs *real new test*.
2. **Install v0.6.2 in a disposable virtualenv (Python 3.9+, zero dependencies) once available:**
   ```bash
   python3 -m venv /tmp/cw-test
   /tmp/cw-test/bin/pip install coverwhy==0.6.2
   /tmp/cw-test/bin/coverwhy --version   # expect: coverwhy 0.6.2
   ```
   *(Check [PyPI](https://pypi.org/project/coverwhy/) or [GitHub Releases](https://github.com/shoubhitroy-create/coverwhy/releases) for availability. Avoid the optional artifact-download command on earlier versions.)*
3. **Run on one real pair of commits (or one profile):**
   - **Go:** `go test -coverprofile=/tmp/base.out ./...` and `head.out`, then `/tmp/cw-test/bin/coverwhy /tmp/base.out /tmp/head.out --by-package`
   - **Python:** `coverage run -m pytest && coverage json -o /tmp/base.json` (with `relative_files = true`) and `head.json`, then `/tmp/cw-test/bin/coverwhy /tmp/base.json /tmp/head.json --by-package`
4. **Compare against your native tool:** check whether `coverwhy` matches `go tool cover` / `coverage report` totals (or flags an explainable difference like rounding or raw-profile vs AST function extent).
5. **Clean up:** `rm -rf /tmp/cw-test` (or `pip uninstall coverwhy`).

## Reporting Bugs or Feedback
Open an issue via [**Bug report**](https://github.com/shoubhitroy-create/coverwhy/issues/new/choose) or post in [**Discussions → Show and tell**](https://github.com/shoubhitroy-create/coverwhy/discussions) with:
- OS, Python/Go/`coverage.py` version, and approximate repo size.
- Whether counts matched your native tool (paste the exact mismatch if not).
- What was confusing, broken, or missing.
- Whether you would run CoverWhy again on a real PR (and why / why not).

## Protecting Sensitive Data
- CoverWhy runs **100% locally** — no uploads, accounts, tokens, or telemetry.
- When reporting a bug, **do not paste private source code, credentials, or internal paths**. Reduce the issue to a minimal anonymized fixture (`pkg/a.go` or `src/mod.py`) with dummy line numbers.
