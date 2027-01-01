# Explicit changed-line, changed-branch and same-scope shard evidence (preview)

These commands analyze existing saved reports. They do not execute tests or prove that a report corresponds to the candidate revision. Use matching coverage settings and preserve the actual artifacts.

## Java report changes

From the repository checkout, the native Java examples show 2 of 4 changed lines covered and 1 of 2 branch outcomes covered.

```bash
coverwhy examples/java-line-adapters/base/jacoco.xml examples/java-line-adapters/head/jacoco.xml --format jacoco --diff examples/java-line-adapters/patch.diff --source-root examples/java-line-adapters/candidate --project-prefix src --min-changed-coverage 50 --min-changed-branch-coverage 50
coverwhy examples/java-line-adapters/base/clover.xml examples/java-line-adapters/head/clover.xml --format clover --diff examples/java-line-adapters/patch.diff --source-root examples/java-line-adapters/candidate --head-report-root /tmp/diffcover-java-audit/repo --changed-branches
```

JaCoCo requires an explicit project prefix connecting package/sourcefile names to Git paths; use an empty argument when the root is identical. Clover's explicit report root strips a lexical prefix from candidate report identities. The example report uses an absolute path from the original fixture generator; no file at that path is read. Reports need complete source records; classes without source maps and unresolved grouped module paths are not safe evidence. The candidate root must contain matching source. Do not assume comparing reports under distinct roots establishes scope continuity; use consistent report path settings.

JaCoCo's line metric uses instruction coverage on each physical line. Clover's projection covers a physical line only when all recorded statement records on that line were executed; it is not Clover's native total percentage coverage (TPC), which combines statements, methods and conditions. Both projections differ from branch outcomes. The Java formats are explicit `--diff` only, not auto-detected or accepted as directory scans.

## Independent branch outcomes

`--changed-branches` adds advisory branch evidence. `--min-changed-branch-coverage PCT` enables an independent exact outcome threshold for explicit LCOV, Cobertura, JaCoCo and Clover reports, with `--diff` and matching `--source-root`. It does not change the meaning of `--min-changed-coverage`. Every changed coordinate must be attributable; zero measured outcomes, absent or contradictory records, unknown line identities, opaque copies/binary changes, or unverified source cannot pass the branch gate even at a threshold of zero. An explicitly measured branchless line is different from an unmeasured line. No cross-producer branch equivalence, test causation, or statement/function gate is asserted.

Branch counts use distinct LCOV BRDA outcomes, single-report Cobertura per-line condition-coverage fractions (aggregates, not unique identities), native JaCoCo bytecode branch outcomes, or native Clover condition outcomes. They are never OR-merged across reports. JSON contains separate `changed_line_evidence`, `changed_branch_evidence`, and optional gate records. Text and HTML label the metrics separately. Gate failure/inconclusive means exit 1; invalid input or unsupported combination means exit 2. Without a branch gate the branch output remains advisory.

## Same-scope report shards

```bash
coverwhy-merge-lines shard-a.info shard-b.info --format lcov --same-revision-and-config --min-coverage 80 --json
```

This command supports two to 32 saved coverage.py JSON, LCOV or Cobertura reports of one common format. It never creates or overwrites report files. Under **explicit caller attestation** of the same revision and coverage configuration, it ORs boolean hits only when file, measured-line and explicit exclusion identities agree exactly, with no unresolved path or parser uncertainty. To normalize differing lexical report roots, repeat `--report-root PREFIX` once per input in order; an empty argument is no mapping. Relative paths must be exact after mapping; no basename or suffix guessing. Identical shards are idempotent. The aggregate input limit is 32 MiB and the line identity cap is one million.

Without attestation, equal line universes alone do not prove provenance. Incomplete evidence reports literal observed counts with null exact counts and no exact percentage, and exits 1 whether or not a threshold was requested. `--min-coverage` checks the exact merged line ratio. Aggregate branch, method, statement or function counts are not merged. JSON marks branch metadata present but not merged, rather than inventing a combined branch percentage.

### Expected report flags for partial CI runs

Equal line universes in the reports that happened to arrive do **not** show
that every planned CI shard produced a report. Declare the expected flags
from your actual CI matrix and associate exactly one saved report with each
observed flag, in positional input order. For example, a run with unit and
integration reports but no browser report is incomplete:

```bash
coverwhy-merge-lines unit.info integration.info --format lcov --same-revision-and-config \
  --report-flag unit --report-flag integration \
  --expected-flag unit --expected-flag integration --expected-flag browser \
  --min-coverage 0 --json
```

Even if the observed union covers every measured line, this exits 1:
`flag_inventory.missing_flags` names `browser`, its observed counts are
null (unknown, not zero), and exact overall coverage and the gate are
inconclusive. One received report is permitted in flag-inventory mode so a
partially delivered CI matrix can still be diagnosed. Each expected and
observed flag must be distinct, 1–45 ASCII letters, digits, underscores,
hyphens or dots (case-sensitive); unanticipated names and reused input files
are rejected with exit 2. Separate files with equal bytes may legitimately
be the outcomes of different tests. This mode still requires two to 32
expected flags. With all flags present, the existing line-universe,
exclusion, provenance attestation and parser-evidence checks still apply.
When multiple LCOV shards supply different nonempty checksums for the same
canonical source line, the affected source path is withheld and the exact
union/gate is inconclusive, even if all flags are present. This applies to
legacy unlabeled merges too. Missing or matching checksums do not prove
source provenance and are accepted only under the existing caller
attestation and scope checks. Per-flag counts describe each parsed report
individually; the merged observed union omits conflicting paths.
The JSON inventory's `complete` means all **declared labels** are present;
it does not imply that the overall report is complete. Per-flag counts are
only observed literal line identities, not additive totals. No prior result
is carried forward, and neither a flag label nor file identity proves CI
execution, report authenticity, or that the declared inventory is exhaustive.
Disjoint monorepo/module scopes, branch or function merging, stored history,
and component/path filters are outside this flag mode.

The examples and commands in this document are preview-source experiments, not a released product promise. No native macOS usability evidence is asserted here.
