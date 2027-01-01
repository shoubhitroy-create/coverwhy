# Fully covered changed lines (preview)

This is a separate metric from ordinary changed-line coverage and changed
branch-outcome coverage. An explicitly measured changed line must have been
executed and, if it is branchful, every recorded branch outcome on that
line must be covered. An explicitly measured branchless line keeps its
ordinary hit or miss status. Missing branch metadata is not treated as
branchlessness; a branch-only coordinate without an ordinary line
measurement is not a measured line for this metric.

```bash
python -m coverwhy_full_branch_lines examples/branch-line-adapters/head.xml \
  --format cobertura --diff examples/branch-line-adapters/patch.diff \
  --source-root examples/branch-line-adapters --min-fully-covered-changed-lines 50
```

The genuine native coverage.py Cobertura fixture shows two measured changed
lines executed, of which one has a partial branch: ordinary changed-line
coverage is 2/2; branch-outcome coverage is 1/2; fully covered changed-line
coverage is 1/2. The explicit gate checks an exact fraction, not a rounded
display value.

The command supports the existing validated single-report branch adapters:
coverage.py JSON, LCOV, Cobertura, JaCoCo and OpenClover. For Java, specify
the same mapping required by its ordinary branch route (JaCoCo
`--project-prefix` or Clover `--report-root` as applicable). Optional
`--diff-include` and `--diff-exclude` patterns select explicit validated patch
entries. It does not merge reports, infer instruction/statement identities,
or OR aggregate branch counts. For native Clover the underlying line
projection requires all recorded statements on a physical line to be hit;
the full metric adds the requirement on recorded conditions.

The same saved report supplies compatible line and branch evidence. The
ordinary-line counters included for context are evaluated on this
branch-data-validated scope; use the established ordinary-line route if
branch evidence is unavailable. Candidate hunk matching and recorded
outcomes are not independent report provenance. Unknown, unmeasured,
ambiguous, opaque or missing source evidence makes the full headline score
unavailable and any requested gate fail. Explicitly branchless measured
lines never fabricate branch outcomes: when there are no branchful
changed lines, the branch-outcome fraction is unavailable while the
fully covered line ratio can still match ordinary measured line coverage.

### LCOV zero-only branch sections

An LCOV source section can report `BRF:0` and `BRH:0` even when the
producer did not enable branch instrumentation (for example,
[cargo-llvm-cov without its optional branch mode](https://github.com/taiki-e/cargo-llvm-cov/blob/v0.9.4/README.md)).
Those totals do **not** prove branchlessness. For the fully-covered metric,
changed measured lines in an LCOV section without any branch records are
unresolved, not assumed hit or classified as uncovered. The ordinary line
evidence retains its actual hits and misses. An affected selected file makes
the full headline percentage unavailable and its explicit gate fails even
at a zero minimum. A branchful file with complete recorded outcomes remains
eligible; a zero-only file outside the selected patch scope does not poison
it. No ordinary-line or separate recorded-branch-outcome gate is changed.

This is a deliberately more conservative eligibility rule than the earlier
preview, including genuine branchless LCOV files: the format itself cannot
distinguish those from disabled instrumentation. Use the ordinary measured
line metric when only line coverage is available, or a supported
branch-enabled producer format that explicitly attests branch measurement.
Do not replace absent branch records with zero totals to satisfy a gate.

## Comparison with diff-cover 12.0.0

The installed upstream tool's official
[`--branch-coverage` change history](https://github.com/Bachmann1234/diff_cover/blob/main/CHANGELOG)
documents Cobertura's partial-branch line policy. The following results were
replayed with the actual official diff-cover 12.0.0 package on the same
genuine native saved reports and controlled Git patches:

| Format | diff-cover ordinary | diff-cover branch flag | CoverWhy ordinary line | CoverWhy full line |
| --- | ---: | ---: | ---: | ---: |
| coverage.py Cobertura | 2/2 | 1/2 | 2/2 | 1/2 |
| coverage.py LCOV | 2/2 | 2/2 | 2/2 | 1/2 |
| JaCoCo | 2/4 | 2/4 | 2/4 | 1/4 |
| OpenClover | 1/4 | 1/4 | 2/4 | 1/4 |

These are exact measured examples, not an assertion of identical
implementations or universal compatibility. Only the Cobertura fixture
establishes parity with the upstream option; the other formats demonstrate
the stricter explicit branch-complete metric. OpenClover's ordinary
projection policies differ between the tools.
