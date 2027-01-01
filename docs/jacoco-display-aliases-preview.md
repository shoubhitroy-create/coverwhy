# JaCoCo report display aliases (private package candidate preview)

Native grouped JaCoCo reports can name module groups using human-facing
display labels such as "Billing Core" instead of portable project IDs.
The existing policy still requires its existing portable group grammar.
This standalone **advisory-only** command reads the original report, maps
every explicit display hierarchy to a caller-selected portable alias hierarchy,
and presents separate native line/branch counts for files, groups and the root.

From the installed private candidate (not the published PyPI release):

```sh
coverwhy-jacoco-groups saved-jacoco.xml display-alias-map.json
```

For example, the retained native fixture has two modules, each with a bundle
of the same display name:

```json
{
  "schema": "coverwhy-jacoco-display-alias-map-v1",
  "groups": [
    {"display": ["Billing Core"], "alias": ["billing"]},
    {"display": ["Billing Core", "Billing Core"], "alias": ["billing", "classes"]},
    {"display": ["Shared API"], "alias": ["shared"]},
    {"display": ["Shared API", "Shared API"], "alias": ["shared", "classes"]}
  ]
}
```

Map each group's complete display hierarchy, including parent groups.
The exact original display labels are compared without normalization.
Aliases must follow the existing portable group segment grammar and be unique
as complete hierarchies, including case-folded identity; their parent
hierarchies must match. No missing, duplicate, or unused mapping is inferred.
The adapter uses the existing sourcefile line and branch counter
reconciliation, and refuses incomplete native observations.

Output shows original report SHA-256, canonical mapping SHA-256, explicit
caller-declared mapping provenance, logical group aliases and private reported
source labels. Parent group counts include descendant files; root totals count
each file once. Do not sum subtotal rows together. The example reports 8/12
native lines and 2/4 branch outcomes across two distinct logical source files.
Both files are named demo/Calc.java in their respective modules.

For additional native execution metrics, opt in:

```sh
coverwhy-jacoco-groups saved-jacoco.xml display-alias-map.json --execution-metrics
```

This adds instruction counts to each file, group and the report root,
using the already reconciled per-line native instruction counters. It also
adds native method counts to groups and the report root, not to source
files. Method counts reconcile the native METHOD counter on each method
record (one covered or missed method) through class, package, group and
report summaries. A missing or unreconciled method counter marks the
affected group and its ancestors unavailable, without turning that into
zero coverage or discarding the separately observed line, branch, and
instruction counts. An empty group without an explicit method counter is
also unavailable. The retained native fixture reports 24/34 instructions
and 4/6 methods, corresponding to 12/17 instructions and 2/3 methods per
module. JaCoCo's native method coverage is not function-entry coverage in
other producers, and is never added to line or instruction counts.
The default output remains unchanged.

### Compare two native grouped reports

Supply an explicitly selected baseline report and its separate mapping:

```sh
coverwhy-jacoco-groups head-jacoco.xml head-aliases.json \
  --baseline-report base-jacoco.xml --baseline-mapping base-aliases.json
```

The comparison always includes separate native line, branch, instruction and
method counts. Each row contains before/after covered and measured counts, count
changes, and a denominator-change marker. When the declared membership is the
same, the percentage-point change is an exact signed rational numerator and
denominator, not a rounded score. A changed denominator remains labeled as
such; that numerical difference is not proof that real coverage improved.

Matching is by the exact caller-selected complete alias hierarchy. Original
display labels may differ because the caller explicitly chose matching
logical group names. New and missing groups appear separately, with observations
only for the present side. At the root and each matched group, changed declared
group or reported source-label membership withholds percentage-point
comparison; independently observed counts remain visible. Unavailable native
method evidence and not-applicable metrics are explicitly marked and do not
become zero scores. Aliases and source labels do not verify unchanged source
bytes, executed code, or test scope. This is not a coverage gate.

The retained native paired fixture exercises both paths per module:
lines 8/12 to 10/12, branches 2/4 to 4/4, instructions 24/34 to 28/34,
and methods 4/6 unchanged. The expanded fixture also includes one new unused
method with the same reported source label, demonstrating a changed measured
denominator without asserting scope equivalence.

This command does not rewrite XML, map source paths to the filesystem, evaluate
a coverage policy, authenticate a report, establish CI execution or prove
separate per-module execution. In particular, JaCoCo may merge probes for
identical class bytecode before grouping the report; this adapter faithfully
represents reported counts, not independent module execution history.
The JSON is private advisory analytics, not a policy report or gate input.
Exit 0 means the local native evidence was interpreted, not that coverage
passed. The command is proposed only for this private candidate; it is not installed by the published PyPI v0.8.0 package. For matching source-checkout use, substitute `python -m coverwhy_jacoco_group_aliases` for `coverwhy-jacoco-groups`.
