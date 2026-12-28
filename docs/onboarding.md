# Try CoverWhy in 5 Minutes (Offline, Zero Accounts)

CoverWhy answers one question: **did test coverage actually improve, or did the denominator just shrink?**

Everything runs locally — no uploads, no tokens, no third-party services.

## Minute 1 — Try the browser demo (zero install)

1. Open the [browser demo](https://shoubhitroy-create.github.io/coverwhy/) or open `docs/index.html` from this checkout. Select **Try the demo** (the Go example showing 40% → 80%).
2. Read the two counts: **8 → 8 covered statements, 20 → 10 measured statements**. The percentage doubled without an increase in the number covered.
3. Open **Show files and packages**. One untested file is missing from the later report. Was the file removed, or did the test job leave it out? Check the file change and CI settings; the counts can't decide that for you.
4. Have your own two reports, or wondering about skipped tests? Follow **[What should I check next?](read-a-first-result.md)**. JUnit test results are compared in the CLI, not in the browser.

## Minute 2 — Install the CLI (Python 3.9+, zero dependencies)

Use v0.8.0; the optional artifact-download command requires v0.6.3 or later. Choose a new, unused virtual environment directory for this trial.

```bash
python3 -m venv /tmp/coverwhy-try
/tmp/coverwhy-try/bin/pip install --quiet coverwhy==0.8.0
/tmp/coverwhy-try/bin/coverwhy --version
# Expected: coverwhy 0.8.0
```

*(Check availability on [PyPI](https://pypi.org/project/coverwhy/) and [GitHub Releases](https://github.com/shoubhitroy-create/coverwhy/releases). Rollback/cleanup: if you created the disposable environment, remove just that folder using your file manager; remove the single added workflow file if testing in CI.)*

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

Run the same existing project coverage configuration in both checkouts. If the reports contain absolute checkout paths, set `relative_files = true` under your existing coverage run configuration in both revisions and regenerate the pair. Do not replace your selection or omit settings.

```bash
git worktree add /tmp/cw-base BASE
git worktree add /tmp/cw-head HEAD

(cd /tmp/cw-base && coverage run -m pytest && coverage json -o /tmp/base.json)
(cd /tmp/cw-head && coverage run -m pytest && coverage json -o /tmp/head.json)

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
