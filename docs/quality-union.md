# Saved quality-report union (preview)

`coverwhy-quality-union` reviews one to sixteen already saved checker
reports against one explicit candidate patch. It does not launch linters,
download reports, change the repository, or infer an analysis from filenames.
One report is useful when receipt-bound, native Git or filtered scope is needed. The simpler single-report changed-quality command remains available for a saved patch and manifest.

Create a UTF-8 JSON array with one receipt per supplied report, in input
order. Each object must have exactly these eight fields:

- `report_sha256`: SHA-256 of the exact report file bytes.
- `format`: explicit supported saved-report format (for example `ruff`,
  `pyflakes`, `sarif` or `eslint`).
- `producer_version`: version of the producer that generated this report.
- `configuration_sha256`: digest of the exact checker settings, rules,
  toolchain and other inputs relevant to its analysis. Different tools may
  naturally have different configurations. Shards of one checker must agree.
- `source_revision`: full 40- or 64-hex local source revision ID. Every
  report must attest the same candidate revision.
- `analyzed_files`: exact canonical repository-relative file inventory
  (including clean files); use null if the inventory is unavailable.
- `scope_complete`: true only if the caller knows that the stated checker
  actually completed the stated analysis; otherwise false.
- `report_root`: exact lexical prefix for absolute producer paths, or null
  when its paths are already repository-relative.

These are caller statements, not signed receipts, and CoverWhy does not
authenticate the producer or prove the report matches the stated source.
The report digest binds the supplied bytes, not the truth of the attestation.
An explicit command flag is required to treat scope as attested.

```bash
coverwhy-quality-union ruff-a.json ruff-b.json pyflakes.txt \
  --receipts quality-receipts.json --attest-receipts \
  --diff proposed.diff --source-root . \
  --max-changed-findings 10 --min-clean-changed-percent 90
```

For an explicitly trusted local Git worktree, use an immutable scope:

```bash
coverwhy-quality-union ruff.json pyflakes.txt \
  --receipts quality-receipts.json --attest-receipts \
  --git-root . --git-mode committed --git-base main --git-head feature \
  --source-root . --diff-include 'src/*.py' --diff-exclude 'src/generated/*'
```

The native Git route also supports `merge-base`; all receipt revisions must
match the resolved candidate commit. Mutable staged/unstaged/worktree
scopes are not supported by this receipt-bound command. Literal candidate
source hunk verification is independent of the Git commit metadata and
report provenance.

Exact duplicates within compatible checker reports are deduplicated; tools
remain separate even if they identify the same line or rule spelling.
Different report dialects for one checker, inconsistent versions or
configuration, missing inventories, ambiguous paths, unresolved findings,
unverified candidate source or incomplete producer analysis prevent a
clean-line percentage and passing gate. The affected-line count is a union
of actual changed line ranges, not a count of findings. Every selected
checker must attest scope for every selected changed textual file.

Path filters select exact Git entry paths before measuring. The full patch
must be valid, including entries excluded from the selected scope. Filters
do not make invalid report evidence complete. Source reads use the bounded,
unlinked local evidence reader, so use a real lexical candidate root rather
than a linked alias.

JSON is the default output. `--output-format markdown` and
`--output-format html` emit inert review summaries to stdout. By default,
paths, rule names and tool names are aliases; use `--show-identifiers`
only for local review of untrusted report identifiers. Message text and
source snippets are not emitted. Invalid inputs return exit 2; optional
gates return exit 1 if incomplete or insufficient. With no gate the result
is advisory and may be inconclusive (null clean-line fraction) despite
exit 0.
