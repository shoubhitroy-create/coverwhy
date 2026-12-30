# Coverage policy: `coverwhy-check`

One offline command that checks whether saved coverage evidence satisfies an
explicit local coverage policy. It is not an overall merge-safety decision.
It runs no tests, needs no account and sends nothing anywhere.
Not yet in a published release; install from source to use it.

## Start

`coverwhy.json` at the repository root:

```json
{
  "schema_version": 1,
  "flags": {
    "unit": {"format": "go", "reports": ["unit.out"]},
    "integration": {"format": "go", "reports": ["it-*.out"], "expected_reports": 3,
                    "carryforward": true}
  },
  "components": {
    "api": {"paths": ["api/**"], "project": {"min": "80"}}
  },
  "ignore": ["**/*.pb.go"],
  "project": {"max_drop_pp": "0.5"},
  "patch": {"min": "90"},
  "indirect": {"max_lost_lines": 0}
}
```

At the baseline commit, collect all configured reports, save a snapshot and
keep it (a private CI artifact or cache). The example policy has gates that
need a diff and/or an earlier snapshot, so an initial capture can be
`inconclusive` even when its saved evidence is complete. Use advisory capture
and verify the snapshot's completeness separately before keeping it:

```bash
coverwhy-check --advisory --commit "$(git rev-parse HEAD)" --save-snapshot coverwhy-base.json
python -c 'import json,sys; sys.exit(0 if json.load(open("coverwhy-base.json", encoding="utf-8")).get("complete") is True else 1)'
```

This is a baseline capture, not a passing coverage gate. Use a new snapshot
filename per capture; existing files are not overwritten.

On the change:

```bash
coverwhy-check --baseline coverwhy-base.json \
  --expect-baseline-commit "$(git merge-base HEAD origin/main)" --git-base origin/main
```

`--git-base` diffs `HEAD` against its merge base with that local ref, so take the
snapshot at that commit. It needs `source_root` to be the Git root, and compares
committed code only: run it on a clean checkout. `--diff change.patch` accepts a saved Git diff instead.

The snapshot declares its source commit. With `--git-base`, an attached snapshot
must name the **actual resolved merge base**, and a supplied `--commit` must
match actual HEAD; a different or missing snapshot commit is rejected. When
using saved `--diff`, pass `--expect-baseline-commit` to bind the declared
baseline identity explicitly. A full 40/64-digit Git hash is required for these
commit declarations. The CLI does not authenticate the origin of reports.

The unpublished policy snapshot format is now **schema v2** (the configuration
and ordinary result JSON remain schema v1). Regenerate old preview v1 policy
snapshots with this candidate; do not relabel their version number. A snapshot
contains bounded, validated report/cell/flag evidence and a canonical digest of
measurement configuration: exact named flag format, report patterns and expected
inventory, declared and effective source root, ignores, path mapping and
separator mode. The effective root is config-relative when possible; an explicitly
selected cross-volume root uses a non-relocatable hashed absolute identity.
Path/pattern declarations are represented by hashes
rather than repeating raw host paths in the identity. Changing thresholds,
component selectors or future carry limits alone does not invalidate an earlier
measurement; changing the report inventory or root does. Reject contradictory
identities, malformed digests, duplicate cells and impossible carried metadata.

In normal gate mode, exit 0 means no configured gate failed or remained
unproven, and no evidence problem was found. Exit 1 means a gate failed or
could not be proven (or the evidence is incomplete). Exit 2 means the
configuration, input or output is unusable. A configuration with no
thresholds only checks the evidence. `--advisory` exits 0 for a completed
evaluation, including a failed/inconclusive verdict; unusable input or output
still exits 2. The JSON `verdict` and `exit_code` describe the non-advisory
policy decision even when the process is advisory.

### CI output

Run `coverwhy-check` as a standalone command in a local CI job. Omit
`--advisory` on the actual gate. Use `--json` for the versioned machine-readable
result (for example redirect it to a private artifact file). Plain text and
JSON neutralize CI runner command tokens; decoded JSON retains the original
values. The text is not a Markdown renderer: do not paste untrusted report
paths or raw JSON into a Markdown job summary without escaping. There is no
policy-specific `--markdown` option or composite Action integration here; the
existing CoverWhy coverage/JUnit Action and its job-summary outputs remain
separate.

## What is measured

| | Metric |
|---|---|
| Project, Go | statements, as `go tool cover` counts them |
| Project, coverage.py / LCOV / Cobertura | lines |
| Patch, all formats | added lines that the report measures |
| Branches, functions | not gated here (`coverwhy-diff` reports changed branches) |

Statements and lines are never added together. A total or component that mixes
Go with a line format has no aggregate numeric project counts or score; put
the thresholds on compatible flags. Incomplete or ambiguous evidence may
show available observed counts, but not a current percentage or proven gate.

A changed Go line is **partial** when some blocks on it ran and others did not,
and partial is not counted as covered. Added lines that a report does not
measure are listed as `unmeasured` and are not part of the percentage. An
unmeasured Go addition that cannot be conservatively identified as
declaration/comment/structural-only makes the patch gate inconclusive, not
passing; ambiguous declarations and continuations are not a complete Go AST
proof. Display percentages are rounded down; gate thresholds use exact counts.

## When the answer is `inconclusive`

- a listed report or any configured glob match is missing, or the full report
  inventory does not match `expected_reports`
- a report is empty, malformed, truncated, internally inconsistent, or the
  same physical report is reused (including across flags); identical duplicate
  shard content is suspect
- a report path cannot be mapped to a file in the source tree, or line/Go
  block byte coordinates exceed that source
- saved diff added or context lines (including deletion-only contexts) do not
  match the candidate source
- shards disagree about which lines or statement blocks exist or supply conflicting
  non-empty LCOV checksums
- a changed source file is in no report
- a file left an individual expected flag although it still exists, or its
  unchanged source now measures different lines; another flag's report does
  not prove that the missing flag was collected
- the diff and the baseline disagree, or the baseline is incomplete or was made
  with different report inventory, flags, source root, `ignore` or `path_fixes`

Report files must sit inside the config directory or the source root. A diff that
marks a measured source as deleted while it still exists is inconsistent.

A verdict of `fail` wins over `inconclusive`; the problems are still listed.

## Paths

Paths are matched relative to `source_root` (default: the config's directory).
A root selected by the config must resolve within the config directory (including
that directory itself); a config-controlled relative, absolute or symlink path
cannot authorize reading a sibling or external directory. If the caller really
needs a trusted separate checkout, select it explicitly with `--root DIR`.
The selected config must be a regular non-symlink file. Source reads, including
Go module metadata, stay within the selected source root and are size-bounded.
These checks do not isolate a malicious process controlling the runner or the
caller's explicitly selected directory.
Absolute paths below it are shortened, and Go import paths lose the module name
from the root `go.mod`. Anything else needs an explicit rule, first match wins:

```json
"path_fixes": [{"from": "/home/runner/work/app/app/", "to": ""}]
```

On Windows `\` always means `/` and the prefix comparison ignores case. Elsewhere,
such as checking Windows-made reports on Linux, set `normalize_separators: true`. In `ignore` and `paths`, `*`
and `?` stay within one directory and `**` crosses directories.

## Carryforward

A flag with `carryforward: true` and **no** report in this run may display
historical reference evidence from an eligible baseline. A partly uploaded
flag is not carried. Historical evidence is not current coverage:

- The output says `STALE`, with the prior source commit, recorded carry steps
  and changed-file count. JSON separates `historical_reference_only` from the
  current reports and scopes.
- Carried hits and counts do not contribute to current project or changed-line
  scores or gate passes. An absent flag remains incomplete; an incomplete
  snapshot is never eligible as a new complete baseline.
- `max_carried_runs` (default 5) bounds recorded carry history, not elapsed
  real-world time or independently verified CI executions.

A matching normalized source digest does not prove identical behavior:
a change elsewhere can move coverage in an untouched file, and historical
evidence cannot show it. Rerun the flag to establish current evidence.

## Unchanged lines

With `--baseline`, lines that did not change but lost or gained coverage are
listed. For changed files a diff is needed to follow lines that moved, and Go
lines of such files are compared without the comment and brace filtering.
`indirect.max_lost_lines` gates the losses.

## Limits

- Snapshots and reports are trusted as saved. Their hashes and declared identity
  are checked for structural consistency, not signed or authenticated. A Git
  comparison binds the supplied commit label to the actual local merge base/HEAD,
  not a proof that the report was generated there. A caller-selected predecessor
  and run-count limit cannot establish chronological age or prevent deliberately
  replaying or rewriting a trusted snapshot. Keep CI's own artifact and freshness
  controls; this offline command has no trusted clock/remote state or producer attestation.
- Without `--diff` or `--git-base`, a new file that no report mentions goes unnoticed.
- Renames are followed only when the diff records them.
- `coverwhy.json` comes from the change under review, so protect it in review as
  you would CI configuration.
- JaCoCo, Clover, OpenCover, Coverlet JSON and LLVM JSON are not inputs here.
  Coverlet and LLVM can export Cobertura or LCOV.
