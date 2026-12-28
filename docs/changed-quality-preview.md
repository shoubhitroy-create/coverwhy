# Changed-line findings from saved static-analysis reports (preview)

The existing CoverWhy quality parser compares two saved SARIF 2.1, ESLint or Ruff JSON reports. The separate changed-quality preview reuses that parser, maps each reported primary source range to exact changed textual lines in an explicit Git patch, and separates three observations:

- A finding range intersects a changed candidate line.
- A finding is reported on a different line in a mapped changed file.
- A finding is reported at a path outside the changed textual files.

The latter two categories are **not** proof a finding existed in an earlier revision. A single candidate report cannot establish historical introduction or causation. For that question, compare comparable before/after quality reports using the existing quality command. Unknown paths, duplicate identities, missing coordinates, unverified/mismatching source and opaque entries do not become clean results.

## Run the offline adapter

From a checkout that includes this standalone preview module:

```sh
python -m coverwhy_changed_quality report.json changes.patch --format ruff --source-root . --report-root /absolute/report/checkout --analyzed-files analyzed-files.json --attest-complete-scope --max-changed-findings 0
```

Use `--format eslint` or `--format sarif` for those saved JSON formats, or `auto` when the parser can detect the input. `--source-root` is the explicitly selected local candidate source directory. Candidate hunk additions and context must match that source; absent/symlinked/oversized source is unverified. The patch and source root should describe the same candidate revision. Matching text is not proof that the linter report is from that revision. Absolute report paths need an exact lexical root; if reports use Windows separators, explicitly opt in via `--normalize-separators`. No suffix-based guessing, case folding, remote URLs, parent traversal, ambiguous aliases or filesystem resolution of SARIF source URIs is performed. A single declared local SARIF URI base may match the explicit report root; nested or remote bases stay unresolved.

The analyzed-files manifest is a JSON array of canonical repository-relative paths, generated independently from the actual checker invocation and reviewed by the caller. Include clean files, not just files with findings. ESLint's supported JSON explicitly lists clean files, so the manifest is optional for that producer; where both inventories exist, the intersection is used, never an asserted override of absent producer evidence. Ruff and SARIF do not furnish a reliable complete clean-file inventory in the supported parser, so their optional budget gate requires the manifest. `--attest-complete-scope` asserts that the saved run is complete, unsuppressed and comparable to the desired changed-file policy; it is caller evidence, not an independent proof. Scope and verified source are required before reporting a clean changed-line fraction. The fraction counts changed textual lines without an observed intersecting finding under the stated scope, not semantic correctness, severity-weighted quality or exact compatibility with diff-quality's score.

`--max-changed-findings N` is an opt-in count budget. `--min-clean-changed-percent PCT` is an optional exact rational threshold on the separately defined caller-attested clean changed textual line fraction; it is not a claim of score equivalence with diff-quality. Both can be used together. Exit 1 means a recorded budget breach or insufficient attested changed-line evidence; exit 0 means the recorded budget is satisfied with complete attested evidence. Exit 2 means invalid or unsupported input. Without the budget, the output is advisory JSON with exit 0 on successful parsing, even if evidence is inconclusive or findings are observed. Empty/no-measured patch evidence is never an automatic pass with a gate. Multiple findings on one changed line count as multiple findings but only one affected line. Multi-line findings intersect changed lines across their reported ranges, treating a later end line at explicit column 1 as exclusive. This is line-range attribution, not code-flow analysis.

Default rows use anonymous local file IDs and finding ordinals. Use `--show-identifiers` deliberately for private path/rule text; no message excerpts, URLs, source text or checker command strings are displayed or executed. Output row count is bounded; aggregate observed findings remain complete. This module neither installs nor runs lint tools. Run the selected checker separately according to your repository policy and keep native CI tests/gates. The standalone preview does not modify the production Action or stable package.

## Reproduce a native Ruff check

A local verification generated genuine Ruff 0.11.13 JSON and SARIF output from a harmless self-authored Python file (the lint tool does not execute it). The baseline source contained `a = 1` and `c = existing_missing`. The candidate inserted `b = introduced_missing` between them. A real Git patch from those files adds precisely candidate line 2. The `F821` checker reports candidate lines 2 and 3; only line 2 belongs to the patch.

To replay on your own machine, set up an isolated temporary Git repository with the baseline and candidate above, capture its explicit patch, and run the installed pinned checker separately:

```sh
ruff check --isolated --select F821 --output-format json x.py > report.json
# Ruff exits 1 for findings; the saved report is still the actual artifact.
ruff check --isolated --select F821 --output-format sarif x.py > report.sarif
printf '["x.py"]\n' > analyzed-files.json
```

Point the adapter at that actual candidate checkout and the saved patch. In native verification both formats produced exactly one changed finding, one outside-changed-line finding and zero unresolved findings. The zero-finding budget failed (exit 1) with complete caller-attested scope. A budget of one can pass for that exact fixture. The actual source and patch were not taken from any upstream project; they are controlled tests. Native ESLint execution was not available in this verification; its supported report shape is exercised by the existing parser and new deterministic fixtures. See [saved checker adapters](changed-quality-adapters.md) and [additional native dialects](changed-quality-extra-adapters.md) for narrower separately verified producer formats. Do not infer historical FindBugs compatibility from SpotBugs.

See [the functional parity roadmap](diff-cover-parity-review.md) for the other unresolved comparison dimensions. This standalone module must be included in preview packaging and pass installed-command and native-platform integration checks before any release claim.

For additional third-party or team-specific checkers, see [Custom checker reports and trusted execution](custom-checker-preview.md).
