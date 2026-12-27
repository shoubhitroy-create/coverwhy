# A single local PR evidence overview (experimental source preview)

When a pull request has several saved comparison reports, read one concise
advisory before opening the specialist reports. CoverWhy PR health organizes
observed regressions, changes and missing/uncertain evidence. It does not
create a quality score, approve a merge, run a comparison or scanner, fetch
artifacts, look at the working directory, or post to a pull request.

## First run

Save the chosen comparison JSON reports with their original CoverWhy source
commands. Then list explicitly what you have **and what you expected**. For
example, from the source checkout:

```sh
python -m coverwhy_pr_health \
  --expect coverage --expect tests --expect security \
  --report coverage examples/pr-health/coverage.json \
  --report tests examples/pr-health/tests.json
```

Here the security report is intentionally missing. The example coverage
includes a changed measured scope with 8 covered units before and after.
The example JUnit report contains a recorded matched regression. These are
different synthetic/controlled example inputs, not results from a single
real PR. Their common scope has deliberately **not** been attested.

Use `--json` for the versioned structured summary. The default output is
private-minimized Markdown suitable for a local review or, after checking it,
a GitHub Step Summary. In a workflow you own, with explicit saved report paths
and the same source checkout available, redirect stdout yourself:

```sh
python -m coverwhy_pr_health --expect coverage --expect tests \
  --report coverage coverage-comparison.json --report tests test-comparison.json \
  >> "$GITHUB_STEP_SUMMARY"
```

The analyzer never reads that environment variable, writes a summary file,
authenticates, comments or changes a check. It only emits stdout. Review
even aggregate values before sharing. With more than twelve evidence rows,
the Markdown includes the highest-priority twelve and exact overview counts;
JSON retains every bounded row with all selected metrics and reason codes.

## Which comparison JSON can I use?

Only the specific **already-produced CoverWhy output shapes** below are
supported; raw linter, coverage, plan, HAR or JUnit inputs are not accepted by
the overview. Run the corresponding specialist diagnostic independently.
The registered shape subset is pinned to the tested source-preview base,
not every future report version. Unsupported or inconsistent artifacts get
an explicit invalid-evidence row rather than a guessed zero count.

| Family | Saved comparison output |
| --- | --- |
| `coverage` | `coverwhy BASE HEAD --json`: ordinary two-file Go, coverage.py, LCOV or Cobertura covered/measured counts and changed-file rows. Directory, changed-line and single-report results unsupported. |
| `tests` | `python -m testhealth BASE HEAD --json`: schema-v1 JUnit comparison (not one-report or history output). |
| `quality` | `python -m coverwhy_quality BASE HEAD --json`: schema-v1 Ruff/ESLint/SARIF comparison. |
| `dependencies` | `python -m coverwhy_dependencies compare BASE HEAD --json`: schema-v1 npm/requirements snapshot comparison. |
| `security` | `python -m coverwhy_security_changes BASE HEAD --json`: schema-v1 Trivy/OSV comparison. |
| `benchmark` | `python -m coverwhy_benchmarks --format FORMAT --threshold PERCENT BASE HEAD --json`: existing comparison shape. |
| `api` | `python -m coverwhy_api BASE HEAD --json`: schema-v1 supported OpenAPI observation comparison. |
| `terraform` | `python -m coverwhy_tfplan compare BASE HEAD --json`: schema-v1 plan comparison. |
| `package` | `python -m coverwhy_package_artifacts compare BASE HEAD --json`: schema-v1 wheel/npm distribution comparison. |
| `http` | `python -m coverwhy_http_changes BASE HEAD --json`: existing saved-HAR comparison shape; not single-capture summary. |
| `web-quality` | `python -m coverwhy_web_quality axe BASE HEAD --json` or `lighthouse BASE HEAD --json`: schema-v1 saved browser audit comparison. |
| `ci-doctor` | `python -m coverwhy_ci_doctor --manifest MANIFEST --support`: explicit compact CI-doctor support schema-v1. |

The repository examples contain actual outputs obtained by running the
listed source CLIs on their checked-in **synthetic or controlled fixtures**.
They do not represent independent usage or a shared real PR. See
[the example README](../examples/pr-health/README.md).

For unversioned coverage, benchmark and HAR results, the selected fields
and shape are checked specifically. An explicit top-level schema marker on
one of these legacy unversioned inputs denotes an unsupported contract;
the tool does not guess its meaning from familiar-looking fields. Coverage
changed-file rows may omit unchanged files, but their per-side covered and
measured count sums cannot exceed the whole-report totals.
Versioned adapters require their exact
supported schema marker and known discriminators. Count partitions, supported
categories and other explicit relationships are checked wherever the
selected fields permit. This is input validation, not authentication or
a proof that every unselected detail is true. Embedded coverage test-health
results are not counted as a second JUnit report; supply the separate
testhealth output if wanted.

## Interpret the output

Each evidence report gets an independent slot and family. You can repeat
`--report FAMILY FILE` for multiple report files of the same family and
repeat `--expect FAMILY` to declare the expected count. The tool never
adds unrelated measurements together. A duplicate file, including an
ordinary hardlink to the same record, is invalid rather than counted twice.
Expected but unsupplied slots are missing; malformed/unsupported supplied
slots are invalid. If you supply no expectation list, evidence coverage is
unverified. At most 32 report slots are supported.

- **review observed**: selected concerning observations are present
  (e.g. a reported matched testcase regression or destructive planned
  resource action). This is not independent verification, actual causation
  or a mandatory gate.
- **needs evidence**: the report contains partial, unmatched, scope or
  provenance limitations and no selected review observation.
  A CI-doctor report whose jobs all succeeded is also placed here when its
  logs contain recognized problem markers, since a masked failure and a
  recovered retry can print the same lines.
- **changes observed**: selected other movement is recorded.
- **no selected change observed**: nothing in the selected fields triggered
  the above labels. It is not a pass or proof of unreported conditions.
- **missing / invalid**: evidence cannot be considered supplied and
  supported, respectively.

A review row can simultaneously be uncertain. Review reasons and uncertainty
reasons are separate arrays; the former never clear the latter. Rows are
ordered with review observations first, then missing/invalid, uncertainty,
other changes and no selected change. The global status gives priority to
any review observation, otherwise incomplete evidence, otherwise observations
only. There is **no** global safe/healthy/passed result.

`--same-pr-scope` explicitly attests that the supplied comparisons concern
the same intended pull request, revision pair and comparable evidence
scope. Do not use this switch for the combined synthetic example. Producer
scope restrictions persist; a switch does not upgrade incomplete evidence.

Optionally provide both `--baseline-revision FULL_SHA` and
`--candidate-revision FULL_SHA` to compare caller-specified full 40/64-hex
Git object labels against exact revision labels in the supported JUnit
comparison. Short, symbolic and absent labels cannot be verified. Other
report shapes lack exact supported embedded revision labels; they are
`unavailable`, not secretly proven. Contradictory complete revision pairs
in multiple supplied JUnit reports are reported even without an expected
pair. Exact matches only establish equality of supplied label text, not
commit authenticity, report freshness or producer provenance. Hashes and
other free-text labels are never rendered.

## Output contract and safety

The schema marker is `coverwhy-pr-health-v1`. The fixed family/status,
metric-code labels, reason codes and top-level/row keys are in
[the consumer vocabulary](pr-health-vocabulary.json). Every metric is a
bounded nonnegative integer or exact decimal/integer **count-pair string**
of the form `N -> N`; there is no aggregation across unlike units.
`counts` are numbers of summary rows in each status, not a total number
of defects. `review_reasons`, `change_reasons` and
`uncertainty_reasons` are fixed vocabulary. The schema does not include
raw report strings, URLs, labels, revision values, indicator names, file
paths, error messages, HTML, private source tokens or workflow commands.
Its Markdown renderer consumes the generated in-memory summary; a different
application should validate the vocabulary on imported JSON rather than
trusting arbitrary third-party strings.

The per-report limit is 8 MiB UTF-8 JSON and aggregate selected read budget
is 32 MiB; there are explicit nesting/structure and number bounds. JSON
duplicate keys, non-finite numbers, unsupported report shapes, contradictions
in supported fields and final-component symlinks/special files are rejected.
Only explicitly selected regular local paths are read. Cannot attest an
OS-mounted storage device. No report path discovery or arbitrary commands.
The tool does not write report files or execute the originating tools.

Exit 0 means a valid advisory summary was emitted, including a review or
missing-evidence result; exit 2 means invalid arguments, invalid supplied
evidence or ordinary output failure. Where individual input artifacts are
invalid, their rows and other valid observations still appear in the summary.
Neither exit status is a pass/fail policy for the PR. No policy comparison
is promoted into a new gate.

The source-preview layer intentionally supports a fixed subset of existing
comparisons, not every current or future CoverWhy specialized output.
No report or user adoption was verified, no native CI platform access is
needed, and default privacy minimization does not ensure anonymity.
