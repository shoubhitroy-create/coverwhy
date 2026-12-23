# CoverWhy

Did coverage improve, or did an untested file drop out?

[**Try the live demo**](https://shoubhitroy-create.github.io/coverwhy/) · [Download v0.2.0](https://github.com/shoubhitroy-create/coverwhy/archive/refs/tags/v0.2.0.zip) · [Tests](https://github.com/shoubhitroy-create/coverwhy/actions/workflows/tests.yml) · [Contribute](#contribute)

Compare two Go coverage profiles by file. The included example goes from
40% to 80% with **zero extra statements covered**. Ten uncovered statements
disappeared from the second report.

## Browser

Open the [browser comparison](https://shoubhitroy-create.github.io/coverwhy/) or extract the ZIP and open `docs/index.html` locally.
Try the sample, then choose two profiles to see totals, impact bars and a
downloadable JSON report. No upload or installation. Use the CLI above 10 MiB
per profile. The chart displays up to 100 changed files. JSON contains all of them.

## Install the command

With Python 3.9+ in a virtual environment, run

    python -m pip install https://github.com/shoubhitroy-create/coverwhy/archive/refs/tags/v0.2.0.zip

Then run `coverwhy base.out head.out`. No runtime dependencies.

## GitHub Action

[Copy this pull request workflow](examples/pull-request.yml) into
`.github/workflows/coverwhy.yml` for a Go module at the repository root.
It tests the base and head commits separately on a GitHub-hosted Linux runner.
Adapt the Go version, build tags and paths to your project. Use the same
options on both sides. Keep the workflow read-only and do not expose secrets
to pull requests. For existing jobs that already create both files, add this step.

```yaml
- uses: shoubhitroy-create/coverwhy@v0.2.0
  id: coverage
  with:
    base: base.out
    head: head.out
    strict-scope: 'false'
```

Requires Bash and Python 3.9+. The job summary shows totals and the 30 largest
file changes. No PR comments or write permissions. Outputs are `delta-pp`
and `scope-changed`. A coverage drop alone does not fail the step. Invalid
profiles fail it. Set `strict-scope` to true to fail on a changed file list.
For reproducible builds pin the action to a reviewed commit.

## Try it

Extract the ZIP and open a terminal in the folder containing `coverwhy.py`.
On Windows you can replace `python` with `py`. On macOS or Linux use `python3` if needed.

    python coverwhy.py examples/base.out examples/head.out

    8/20 (40.00%) -> 8/10 (80.00%)  +40.000 pp
    File lists differ. Check build tags, package filters, renames and deletions.
      +40.000 pp  base-only 0/10 -> 0/0  app/db/db.go

The same eight statements were covered both times. Ten uncovered ones
disappeared. Check the test command before celebrating the improvement.
0/0 means no measured statements on that side.

## Compare two revisions

Run the first command on the baseline and the second on the proposed change.
Keep both output files outside your checkout. Use the same Go version,
build tags and package selection for each run.

    go test -coverprofile=../base.out ./...
    go test -coverprofile=../head.out ./...
    python coverwhy.py ../base.out ../head.out --json --strict-scope

Exit 0 means success. With --strict-scope, exit 1 flags different file lists,
including ordinary additions and deletions. Exit 2 indicates an input error.
JSON pairs are [covered statements, total statements]. File paths may reveal
private package names. Review before sharing.

If two profiles refer to the same files with different slash conventions,
opt in to separator normalization:

    python coverwhy.py ../base.out ../head.out --strict-scope --normalize-separators

This compares paths with backslashes replaced by forward slashes in both
profiles, including in the text and JSON output. Case and drive letters
remain unchanged; it does not resolve relative paths or rename files.
Exact matching remains the default because backslashes may be literal
characters in Unix filenames. If two different paths within either profile
normalize to the same path, CoverWhy reports an input error (exit 2)
rather than merging their statement counts.

## Reading the numbers

One percentage point (pp) is the difference between 40% and 41%.
For each file we subtract the baseline coverage fraction times its change
in statement count from its change in covered statements. Divide by the new
project statement total and multiply by 100. These contributions add up to
the overall change before rounding. Files with unchanged counts are omitted
unless present on just one side.

This is accounting, not proof of why a test ran. A rename appears as two
paths. Different blocks can have identical totals. An unchanged file list
does not guarantee equivalent builds. Use profiles from a single revision
per side. Exact duplicate ranges count once if any execution hit them.
Supports set, count and atomic modes. Empty measurements are rejected.

## Multiple Go modules

Compare each module with its own baseline. Before comparing files, list the
reports in both artifact folders. A missing module can disappear from an
aggregate without producing any file-level warning inside the remaining
profiles. Run this check in Bash on Linux with folders named base and head.

```bash
diff -u <(cd base && ls -1 coverage_unit-go*.out | sort) \
        <(cd head && ls -1 coverage_unit-go*.out | sort)
coverwhy base/coverage_unit-go.out head/coverage_unit-go.out --strict-scope
```

Repeat the comparison for each matched report. A missing profile is a change
in scope, not evidence of zero coverage. Keep unit and integration profiles
separate when the same statements occur in both.

## Can you reproduce a misleading coverage change?

Try the same two revisions with and without a package filter. Did a package
drop out, or did the tests reach more code? [Share a small example](https://github.com/shoubhitroy-create/coverwhy/issues/new)
with the Go version, command, expected change and actual output. Replace
private paths and project names with placeholders before posting. No full
coverage report is needed.

## Contribute

Run `python -m unittest -v`. For a bug report include the command, expected
result and minimal anonymized profiles. Especially welcome are cases involving
build tags, generated files or multi-module workspaces. Add a regression test
with a fix. The repository workflow also creates two Go profiles for a smoke test.

## Browser tests

On Linux with Google Chrome, install Playwright in a development environment
and run `PYTHONPATH=. python tests/browser.py`. The browser test checks a
360-pixel viewport, JSON download, invalid input and 100 generated profile
pairs against the Python implementation.
