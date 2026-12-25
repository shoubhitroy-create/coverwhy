# Offline Local Integration Guide

Try CoverWhy on your own Go or Python repository **without uploading private reports, creating accounts, or using external services**.

## 1. Install CoverWhy in an isolated environment

Requires Python 3.9+ and **zero runtime dependencies**:

```bash
python3 -m venv .coverwhy-venv
.coverwhy-venv/bin/pip install .
.coverwhy-venv/bin/coverwhy --version
```

*(Or install the released package directly from PyPI with `pip install coverwhy==0.6.3` / `uvx coverwhy==0.6.3`, or download a release ZIP from GitHub and run `python3 coverwhy.py ...` without installing.)*

---

## 2. Try on a Go repository

Use two separate git worktrees (or run before/after your change) and keep output files **outside** the checkout:

```bash
git worktree add ../repo-base main
(cd ../repo-base && go test -coverprofile=../base.out ./...)
go test -coverprofile=../head.out ./...
coverwhy ../base.out ../head.out --by-package --html ../coverage-diff.html
git worktree remove ../repo-base
```

Useful Go flags:
- `--exclude '*.pb.go' --exclude '*_gen.go'` — exclude generated code before scoring.
- `--normalize-separators` — compare Windows `\` and Unix `/` profiles (exits `2` on collisions).
- `--strict-scope` — exit `1` whenever files or modules appear/disappear.
- `--min-coverage 80 --max-drop-pp 1.0` — exact `Fraction` threshold gates (exit `1` on breach).

### Multi-module Go repositories

Collect each module's profile at the same module-relative path under `reports/base/` and `reports/head/`, then run:

```bash
coverwhy reports/base reports/head --by-package --html coverage-diff.html
```

CoverWhy flags `missing_in_head` and `missing_in_base` explicitly, prints totals for newly added modules, and gates `--min-coverage` against added modules too.

---

## 3. Try on a Python repository (`coverage.py`)

Ensure relative paths so two checkouts match (`pyproject.toml`):

```toml
[tool.coverage.run]
source = ["src"]
relative_files = true
```

Generate two JSON reports using your existing test runner (`pytest` or `unittest`):

```bash
git worktree add ../repo-base main
(cd ../repo-base && coverage run -m pytest && coverage json -o ../base.json)
coverage run -m pytest && coverage json -o ../head.json
coverwhy ../base.json ../head.json --by-package --html ../coverage-diff.html
git worktree remove ../repo-base
```

What CoverWhy checks on Python JSON:
- Uses **executable lines** (`executed_lines` / (`executed_lines` + `missing_lines`)).
- Tracks **`excluded_lines`** (`# pragma: no cover`) per file and package — even when executable line totals stay flat, an increase in excluded lines shows up in the diff.
- Detects `branch_coverage: true` and prints an explicit notice (v1 measures executable-line coverage only; it does **not** use combined line+branch `percent_covered`).
- Keeps empty/zero-measurable files (e.g. `__init__.py`) visible as `N/A` in single-profile inspection.

---

## 4. Inspect in the browser (100% offline)

Open `docs/index.html` locally in any browser (or visit https://shoubhitroy-create.github.io/coverwhy/).

- Everything executes locally inside the browser under a strict CSP (`default-src 'none'`).
- Drop a single report to inspect lowest-coverage files first, or drop two reports to see exact impact bars, verdict banner, excluded-line deltas, and search/filter controls.
- Click **Download JSON** for machine-readable output or **Download HTML** for a self-contained static report (zero JavaScript, escaped paths, safe to attach to PRs or artifacts).

---

## 5. Troubleshooting real-world errors

| Error message | Cause & fix |
| --- | --- |
| `incompatible coverage metrics: cannot compare Go coverprofile (statements) with Python coverage.py JSON (executable lines)` | You mixed a Go `.out` report with a Python `.json` report. Compare each language separately. |
| `XML coverage reports are not supported` / `LCOV reports are not supported` | Pass `go test -coverprofile=cover.out ./...` or `coverage json -o coverage.json`. |
| `duplicate JSON key` / `summary.* does not match line data` | Corrupted or hand-edited JSON report. Regenerate directly via `coverage json`. |
| `invalid JSON constant 'NaN'` | Non-standard RFC 8259 JSON emitted by custom tooling. Regenerate via `coverage json`. |
| `separator normalization collision` | Both `a/b.py` and `a\b.py` exist inside one report. Inspect why duplicate entries exist before normalizing. |
| `no measurable executable lines` | Report only contains empty files (e.g. `__init__.py`), `# pragma: no cover` lines, or everything matched `--exclude`. |
| Every file appears `base-only` and `head-only` on Python | `coverage.py` wrote absolute checkout paths. Set `relative_files = true` under `[tool.coverage.run]` (or pass `--rcfile`). |
