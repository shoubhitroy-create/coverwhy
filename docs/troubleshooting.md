# Troubleshooting & FAQ

Short answers to common errors, edge cases, and practical questions.

## Common Errors

### `empty coverage profile` or `no measurable statements`
- Your Go test run produced only `mode: set` (e.g. no packages with tests ran, or all files were filtered out by `--exclude`).
- For Python, `files` was empty or every file had zero `executed_lines` and zero `missing_lines`.
- Fix: confirm `go test -coverprofile=... ./...` or `coverage run -m pytest && coverage json` actually ran measurable code.

### `file lists differ` / exit `1` with `--strict-scope`
- A file (or module report in directory mode) exists in only one side due to deletion, rename, build tags, `--source`/`--omit`, or a missing profile.
- `--strict-scope` is opt-in. Remove it if scope changes are expected, or check the listed `base-only` / `head-only` entries.

### `cannot compare ... with ...` (exit `2`)
- Go coverprofiles report **statements**; Python `coverage.py` JSON reports **executable lines**. CoverWhy refuses to mix them.
- Pass `--format go` or `--format coverage-py` only when auto-detection cannot tell, not to force incompatible formats together.

### `line N appears in both executed_lines and ...` (exit `2`)
- `executed_lines` and `missing_lines` can never legitimately overlap (a malformed report).
- On `coverage.py` versions with `branch_coverage: true`, `excluded_lines` can sometimes overlap `executed_lines` (see the Python compatibility case study for details once published).

### `XML coverage reports are not supported` / `LCOV reports are not supported`
- CoverWhy supports Go coverprofiles (`.out`, `.cov`) and Python `coverage.py` JSON (`.json`).
- Generate JSON from `coverage.py` with `coverage json -o coverage.json` (zero extra plugins needed).

### `path collision after normalizing separators` (exit `2`)
- With `--normalize-separators`, two distinct entries in the same profile mapped to the same normalized path (for example `pkg\a.go` and `pkg/a.go`). Inspect the duplicate entries before merging.

### Browser UI says report exceeds 10 MiB
- The offline browser interface caps inputs at 10 MiB to keep tab memory responsive. Use the CLI (`coverwhy base head`), which streams Go profiles line-by-line (1,000,000 Go blocks ran in `10.66 s` / `92.18 MB` peak RSS in benchmarks).

### GitHub Actions threshold failed when rounding looks equal
- CoverWhy uses exact `Fraction` arithmetic. For example, `19,999 / 25,000` is `79.996%`, which fails `--min-coverage 80` (and `8,468 / 8,470` is `99.976%`, which fails `--min-coverage 100`).

### `BrokenPipeError`?
- Fixed in `v0.5.0`: piping output through `head` or `less` exits cleanly while preserving the coverage exit code (`0` / `1`).

## Frequently Asked Questions

### How does CoverWhy differ from Codecov or Coveralls?
CoverWhy has no server, no account, no token, no upload, no PR comment bot, and no historical dashboard. It compares two local reports (or inspects one) and writes text, JSON, escaped static HTML, or a GitHub Actions job summary. If you want cross-PR trends, coverage badges, multi-language support (JS/Java/Rust), or PR comment threads, use Codecov, Coveralls, or `diff-cover`.

### Does CoverWhy support branch coverage?
Not yet as a scored metric. Python `coverage.py` JSON reports with `meta.branch_coverage: true` are detected and flagged with an explicit notice while CoverWhy compares **executable lines** only (never silently mixing line and branch percentages).

### Does Go mode support `--diff`?
No. Go coverprofiles record statement blocks rather than Python-style executable lines, so `--diff` is Python `coverage.py` JSON only and rejects Go profiles with exit `2`.

### How do I protect private source code or coverage reports?
- The CLI runs strictly offline with zero telemetry or network calls.
- The browser UI runs locally under CSP `default-src 'none'` — files never leave your browser tab.
- When reporting a bug, minimize or anonymize file paths and code; never paste confidential source code or tokens.

### How do I uninstall CoverWhy?
```bash
python3 -m pip uninstall coverwhy
```
To remove the GitHub Action, delete the `uses: shoubhitroy-create/coverwhy@...` step from your workflow file. No repository secrets, webhooks, or external apps are created.
