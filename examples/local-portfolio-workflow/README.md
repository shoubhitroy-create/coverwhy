# Real local portfolio workflow: two repositories, one explicit cohort

This source-only example creates two **distinct** toy local Git repositories:
a discount calculator and a shipping calculator. It uses the existing
reviewed local-run proof's native unittest/coverage.py producer, records each
real endpoint in its own local history database, then calls the existing
coverage endpoint and JUnit portfolio CLIs. It adds no aggregation algorithm,
package entrypoint, hosted integration or provider adapter.

## Run
Requires POSIX, Git, Python 3.9+ and existing coverage.py. Run from the
matching source checkout with assertions enabled:

```sh
python -B examples/local-portfolio-workflow/reproduce.py --output ./local-portfolio-demo
```

Choose a new output directory. No dependencies or source are downloaded.
Only the demo-owned toy repositories execute. Every actual command, expected
and actual status, stdout and stderr remains in `commands/`; if a check
fails, inspect its partial output rather than overwriting it.

## Expected results

| Repository | Baseline covered/measured | Head covered/measured | Head JUnit |
|---|---:|---:|---|
| Discount | 3/4 | 4/4 | 2 passed |
| Shipping | 5/10 | 8/10 | 2 passed, 1 failed |

The test collections have stable identities. Some previously skipped tests
are executed at the head; one real shipping assertion fails. Native process
exit 1 remains saved as failure. The portfolio arithmetic independently
reconciles the actual coverage.py line sets and summaries, native JUnit records,
and history outputs. The weighted line cohort is **8/14 → 12/14**,
+28.571429 percentage points (not an unweighted average). Each endpoint has
five recorded tests; base has two passes and three skips, head has four passes
and one recorded failure. The test portfolio records 7 known pass/adverse
observations, including one adverse, across both endpoints.

`coverage-portfolio.json` contains both exact base/head history selections.
`tests-manifest.json` and `tests-portfolio.json` contain the separate
chronological JUnit series. `summary.json` indexes actual raw native reports,
producer outcomes and comparison results. Each repository keeps its own Git
history, native receipts, SQLite DB and saved endpoint selection. Comparisons
leave each database byte-identical.

The example also selects a genuinely absent expected shipping observation and
shows both coverage and test endpoint cohort totals withheld rather than
using only the discount repository. In a separate JUnit manifest an expected
shipping report slot is null, so the test-portfolio command returns 2 and
reports incomplete evidence. The demo exit 0 means the expected outcomes,
including the native assertion and incomplete-evidence exit statuses,
matched; it is not a CI gate.

This is a **controlled local** workflow with two distinct toy repositories.
Project scope, complete report capture and observation times are fixture
assertions; no external repository identity, CI freshness, production user,
actual provider, statistical flakiness, or hosted superiority is verified.
See [coverage portfolio](../../docs/portfolio-analytics-preview.md) and
[JUnit portfolio](../../docs/local-test-portfolio-preview.md).

## Prepare your own explicit review selections without hand-writing JSON

The matching private candidate now proposes the installed
`coverwhy-portfolio-prepare` command (not available in published v0.8.0).
It forwards the same source helper behavior shown below. The helper accepts
the existing eight-field coverage member
selection plus a separate ordered JUnit window for each **same declared
project label**. No directory discovery or date/run matching is performed.
Paths are relative to your invoking directory (saved as absolute paths in
the new output directory). A bare `-` in a JUnit window explicitly means an
expected report was not supplied; use `./-` for a literal file named "-".

```sh
python -B examples/local-portfolio-workflow/prepare_review.py \
  --output ./prepared-review \
  --member api main unit - lines base head api/endpoints.json \
  --member web main unit - lines base head web/endpoints.json \
  --junit api api/old.xml api/new.xml \
  --junit web web/first.xml - web/new.xml \
  --same-scope-per-project
```

The output is validated through the actual composition reader, so invalid
context or different project labels do not produce a prepared directory.
The four new files are:

- `coverage-members.json`: the literal eight-field selections as arrays
  (helper format; the coverage CLI takes repeated `--member` arguments).
- `tests-manifest.json`: the existing native test portfolio manifest,
  preserving explicitly ordered paths and null slots.
- `review-arguments.json`: ready argument array for the combined CLI,
  avoiding manual shell quoting.
- `preparation.json`: validation status and scope limitations.

Run the prepared argument array from the matching source checkout:

```sh
python -c "import json,subprocess,sys; a=json.load(open('prepared-review/review-arguments.json')); raise SystemExit(subprocess.call([sys.executable,'-m','coverwhy_portfolio_review',*a]))"
```

If using the matching private candidate wheel, substitute
`coverwhy-portfolio-prepare` for the source helper invocation above and use the
installed `coverwhy-portfolio` executable instead of the source module command.
You may add `--markdown` when running the prepared arguments. All local
selections remain subject to validation when rerun; the helper does not
pin report bytes or establish freshness. Reports may contain private local
paths. A valid incomplete selection (such as the explicit null slot above)
writes the files, reports incomplete evidence and returns 2; no missing
report is guessed or treated as zero. Invalid selection also returns 2 but
writes no files prior to validation. A successful preparation is advisory,
not a native test gate.
