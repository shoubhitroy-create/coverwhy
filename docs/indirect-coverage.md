# Detect indirect coverage regressions in paired LCOV and Cobertura reports (preview)

An overall score and the coverage of added lines can both improve while an unchanged line stops being exercised. A regression on existing code is different from an uncovered addition or a line missing from the candidate report. Use this experimental local, explicitly selected comparison to detect those different outcomes. It is an independent advisory/gate alongside the native runner and the existing changed-line coverage gate.

Save two **comparable** LCOV or Cobertura XML reports that you produced at the exact base and candidate revisions. For example, with an existing local Git repository:

```sh
coverwhy /reports/base.info /reports/head.info --format lcov \
  --git-root /work/project --git-mode committed \
  --git-base BASE_COMMIT --git-head HEAD_COMMIT \
  --indirect-coverage --json
```

Use `--git-mode merge-base` only if the baseline report actually corresponds to the resolved merge-base revision. The explicit mode is not a report provenance assertion. Use `--format cobertura` for Cobertura input.

If the reports were generated from distinct roots, specify a lexical prefix for each, e.g. `--base-report-root /ci/base --head-report-root /ci/head`. For this indirect review, report paths are mapped to exact repository-relative paths; the pre-existing overall pair and changed-line reports retain their original path policies. No suffix matching, inferred aliases or unrecorded report downloads are used. `--normalize-separators` explicitly handles Windows-style separators; path collisions fail. A report path outside an explicit mapping remains unresolved, not silently discarded from the gate.

For Cobertura, relative class filenames are joined lexically with the report's declared source directory, if present. Absolute source directories must be under the exact selected Git repository root or the explicitly supplied checkout prefix. Relative source directories are retained as part of the repository path. If multiple source roots produce different possible paths, or any cannot be mapped, the strict review withholds identity rather than guessing by filename or checking which checkout file happens to exist. Absolute class filenames continue to require an explicit prefix. A positive method-line record that would override an explicitly uncovered class-level line is retained by the ordinary union parser, but the paired strict review withholds that ambiguous identity. A method-line identity omitted from a nonempty class-level map is also withheld by strict review; the ordinary parser's class-first behavior is unchanged. Optional LCOV checksums are compared across mapped surviving measured lines when both reports provide them; differing checksums withhold completeness, while absent checksums do not establish or disprove provenance.

By default this review is advisory. Opt into `--max-indirect-loss 0` to reject any confirmed mapped existing line changing from covered to uncovered. Other exact nonnegative integer limits (up to 999999) are supported. The exit status is 1 for a breached limit **or inconclusive evidence**, 2 for invalid/unsupported input, and 0 only when the selected policies pass. The patch coverage and overall drop policies remain separate options; they can be combined. Keep the native test runner as the test gate.

The output section `indirect_coverage_evidence` contains counts and local path/line identities; it distinguishes:

- `lost`: a surviving measured line was hit in the base and not hit at the head.
- `gained`: the reverse. Gains do not cancel losses for the explicit maximum-loss gate.
- `no_longer_measured` and `newly_measured`: surviving source lines lacking a measurement on one side, not asserted as coverage changes, and withhold a complete loss count.
- `deleted_reported` and `added_reported`: report lines belonging to physical edits, additions and deletions, not indirect losses.
- `unknown_files`, `unmapped_report_paths`, `report_uncertain` and `cross_path_identity_uncertain`: mappings, opaque files, producer evidence or potential moves which prevent a complete comparison.

The `complete_loss_count` is null when the reported identity comparison is incomplete, even if an observed subset has zero losses. The terminal/HTML summary labels that subset as observed. The optional `indirect_coverage_gate` records completeness, status and the configured maximum. Neither section is generated unless the new review or gate is requested.

## Boundaries

- Only explicitly supplied LCOV and Cobertura **line** evidence, local immutable committed/merge-base Git scopes and unfiltered report-path union are supported. The adapter verifies exact regular source blob identities, source bounds and line mapping against immutable Git endpoints; it reacquires the patch against its pinned endpoints. It never reads source outside those selected revisions or emits source text. This does not establish the producing revision or trusted CI provenance of either supplied report.
- Removed paths and introduced paths are distinguished by Git; rename/copy detection is not enabled in this preview. When a reported removed path coexists with any introduced path, or vice versa, the strict count is withheld: no-rename mode may conceal a moved identity. This includes an introduced destination missing from the head report; unrelated additions and removals can therefore conservatively fail the gate too. Binary paths, symlinks, unsupported encoding, unusable mappings, missing surviving measurements, incomplete parser evidence or no comparable measured surviving lines cannot yield a strict pass. The limit applies to the union of reported surviving identities only, not files omitted from both reports. It is not an assertion of full repository coverage or why any tests failed.
- Existing Python change-aware analysis remains a separate feature. No generic branch/function, Java, coverage.py, Go statement-to-line, flag or carryforward parity is claimed by this new adapter.
- Scope is bounded to 256 unique report paths, 250,000 reported line identities, 8 MiB per source blob, 32 MiB aggregate source bytes, 500,000 aggregate source lines and the existing local Git acquisition deadlines. Excess evidence is rejected rather than truncated into a passing gate.

## Codecov comparison

The hosted [Codecov Unexpected Coverage Changes documentation](https://docs.codecov.com/docs/unexpected-coverage-changes) describes detecting changes on lines not edited by a pull request, and [Status Checks](https://docs.codecov.com/docs/commit-status) distinguishes total and patch coverage. This local preview adds a bounded offline indirect-loss policy for explicitly supplied comparable LCOV/Cobertura line evidence. It is not hosted status integration, native partial branch parity, automatic pseudo-base selection, report collection, or historical carryforward coverage. It does not make a universal superiority claim.
