# Try CoverWhy in 5 Minutes (Offline, Zero Accounts)

CoverWhy answers one question: **did test coverage actually improve, or did the denominator just shrink?**

Everything runs locally — no uploads, no tokens, no third-party services.

## Minute 1 — Try the browser demo (zero install)

1. Open **https://shoubhitroy-create.github.io/coverwhy/** (or open `docs/index.html` locally).
2. Click **Python deleted file** (`35.71% -> 83.33%`, zero new lines executed).
3. Click **Go deleted file** (`40.00% -> 80.00%`, zero new statements covered).
4. Compare **Python `# pragma: no cover`** against **Real new test**.
5. Drag in one or two of your own Go `.out`/`.cov` or Python `coverage.json` files (up to 10 MiB; strict `default-src 'none'` CSP, zero network requests).

## Minute 2 — Install the CLI (Python 3.9+, zero dependencies)

Use v0.6.3 once available on PyPI and GitHub Releases; avoid the optional artifact-download command on earlier versions.

```bash
python3 -m venv /tmp/coverwhy-try
/tmp/coverwhy-try/bin/pip install --quiet coverwhy==0.6.3
/tmp/coverwhy-try/bin/coverwhy --version
# Expected: coverwhy 0.6.3
```

*(Check availability on [PyPI](https://pypi.org/project/coverwhy/) and [GitHub Releases](https://github.com/shoubhitroy-create/coverwhy/releases). Rollback/cleanup: `rm -rf /tmp/coverwhy-try`, or remove the single workflow file if testing in CI.)*

## Minutes 3–4 — Run on your own repository

### Go (`coverprofile`)

```bash
git worktree add /tmp/cw-base BASE
git worktree add /tmp/cw-head HEAD

(cd /tmp/cw-base && go test -coverprofile=/tmp/base.out ./...)
(cd /tmp/cw-head && go test -coverprofile=/tmp/head.out ./...)

/tmp/coverwhy-try/bin/coverwhy /tmp/base.out /tmp/head.out --by-package --html /tmp/coverwhy-report.html

git worktree remove /tmp/cw-base
git worktree remove /tmp/cw-head
```

### Python (`coverage.py` JSON)

Pass `relative_files = true` so paths match cleanly across two checkouts:

```bash
printf '[run]\nrelative_files = true\n' > /tmp/cw.coveragerc

git worktree add /tmp/cw-base BASE
git worktree add /tmp/cw-head HEAD

(cd /tmp/cw-base && coverage run --rcfile=/tmp/cw.coveragerc -m pytest && coverage json --rcfile=/tmp/cw.coveragerc -o /tmp/base.json)
(cd /tmp/cw-head && coverage run --rcfile=/tmp/cw.coveragerc -m pytest && coverage json --rcfile=/tmp/cw.coveragerc -o /tmp/head.json)

# Count-only file + package breakdown:
/tmp/coverwhy-try/bin/coverwhy /tmp/base.json /tmp/head.json --by-package

# Optional source-aware changed-line analysis:
git diff -M BASE HEAD > /tmp/pr.patch
/tmp/coverwhy-try/bin/coverwhy /tmp/base.json /tmp/head.json --diff /tmp/pr.patch --source-root /tmp/cw-head

git worktree remove /tmp/cw-base
git worktree remove /tmp/cw-head
```

### Single-profile check (no baseline needed)

```bash
/tmp/coverwhy-try/bin/coverwhy /tmp/head.out        # or /tmp/head.json
```

## Minute 5 — Optional feedback

Keep your existing coverage gate unchanged while trying CoverWhy as an advisory check. If you ran it on a real repo, one voluntary question at **[issues/new/choose](https://github.com/shoubhitroy-create/coverwhy/issues/new/choose)** or **[Discussion #30](https://github.com/shoubhitroy-create/coverwhy/discussions/30)** is plenty:

> **Did CoverWhy help explain an actual coverage change?** *(Include OS/Go/Python version or any native-tool mismatch only if you hit one.)*

> **Scope note:** Go mode is count-only (blocks are not mapped to Git diff lines, and branch coverage is not measured). Python `--diff` measures executable-line coverage only (branch data is flagged, not merged into line totals).

## Next steps

- GitHub Actions quickstart (5 min, `contents: read`): [docs/quickstart.md](https://github.com/shoubhitroy-create/coverwhy/blob/main/docs/quickstart.md) · [GitHub Marketplace](https://github.com/marketplace/actions/coverwhy-coverage-diff)
- Large-repo cached baseline workflows: [docs/cached-baseline.md](https://github.com/shoubhitroy-create/coverwhy/blob/main/docs/cached-baseline.md)
- Real-world case study (`spf13/cast`): [docs/case-studies/spf13-cast.md](https://github.com/shoubhitroy-create/coverwhy/blob/main/docs/case-studies/spf13-cast.md)
