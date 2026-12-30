# Coverage policy: `coverwhy-check`

One offline command that answers "may this change merge?" from saved reports.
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

On the base branch, save a snapshot and keep it (a CI cache or artifact):

```bash
coverwhy-check --commit "$(git rev-parse HEAD)" --save-snapshot coverwhy-base.json
```

On the change:

```bash
coverwhy-check --baseline coverwhy-base.json --git-base origin/main
```

`--git-base` diffs `HEAD` against its merge base with that local ref, so take the
snapshot at that commit. It needs `source_root` to be the Git root, and compares
committed code only: run it on a clean checkout. `--diff change.patch` accepts a saved Git diff instead.

Exit 0 means every configured gate passed and no evidence problem was found.
Exit 1 means a gate failed or could not be proven. Exit 2 means the
configuration or an input file is unusable. `--advisory` reports and exits 0.
A configuration with no thresholds only checks the evidence.

## What is measured

| | Metric |
|---|---|
| Project, Go | statements, as `go tool cover` counts them |
| Project, coverage.py / LCOV / Cobertura | lines |
| Patch, all formats | added lines that the report measures |
| Branches, functions | not gated here (`coverwhy-diff` reports changed branches) |

Statements and lines are never added together. A total or component that mixes
Go with a line format has no project score; put the thresholds on the flags.

A changed Go line is **partial** when some blocks on it ran and others did not,
and partial is not counted as covered. Lines with only a signature brace,
punctuation or a comment are not code. Added lines that a report does not
measure are listed as `unmeasured` and are not part of the percentage.

Percentages are rounded down.

## When the answer is `inconclusive`

- a listed report is missing, or a glob does not match `expected_reports` files
- a report is empty, malformed, truncated, internally inconsistent, or uploaded twice
- a report path cannot be mapped to a file in the source tree, or points past its end
- shards disagree about which lines or statement blocks exist
- a changed source file is in no report
- a file left the reports although it still exists, or an unchanged file now measures different lines
- the diff and the baseline disagree, or the baseline is incomplete or was made
  with different flags, `ignore` or `path_fixes`

Report files must sit inside the config directory or the source root.

A verdict of `fail` wins over `inconclusive`; the problems are still listed.

## Paths

Paths are matched relative to `source_root` (default: the config's directory).
Absolute paths below it are shortened, and Go import paths lose the module name
from the root `go.mod`. Anything else needs an explicit rule, first match wins:

```json
"path_fixes": [{"from": "/home/runner/work/app/app/", "to": ""}]
```

On Windows `\` always means `/` and the prefix comparison ignores case. Elsewhere,
such as checking Windows-made reports on Linux, set `normalize_separators: true`. In `ignore` and `paths`, `*`
and `?` stay within one directory and `**` crosses directories.

## Carryforward

A flag with `carryforward: true` and **no** report in this run reuses the
baseline's evidence for it. A partly uploaded flag is never carried.

- The output says `STALE`, with the source commit and the number of runs.
- It applies only to files that are byte-identical to when they were measured.
  A changed file keeps its measured lines as uncovered. A deleted file is dropped.
- It never counts toward changed lines.
- After `max_carried_runs` (default 5) the flag must be run again.

Identical source does not prove identical behavior: a change elsewhere can move
coverage in an untouched file, and carried evidence cannot show it.

## Unchanged lines

With `--baseline`, lines that did not change but lost or gained coverage are
listed. For changed files a diff is needed to follow lines that moved, and Go
lines of such files are compared without the comment and brace filtering.
`indirect.max_lost_lines` gates the losses.

## Limits

- Snapshots and reports are trusted as saved. Their hashes are recorded, but
  nothing proves which commit produced a report.
- Without `--diff` or `--git-base`, a new file that no report mentions goes unnoticed.
- Renames are followed only when the diff records them.
- `coverwhy.json` comes from the change under review, so protect it in review as
  you would CI configuration.
- JaCoCo, Clover, OpenCover, Coverlet JSON and LLVM JSON are not inputs here.
  Coverlet and LLVM can export Cobertura or LCOV.
