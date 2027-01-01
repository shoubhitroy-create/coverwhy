# Migrating from codecov.yml: `coverwhy-migrate`

A dry-run translator from a Codecov configuration to a suggested
[`coverwhy.json`](coverage-policy.md). It reads one local file, contacts nothing
and never calls Codecov. It is not a claim of Codecov parity.
Not yet in a published release; install from source to use it.

```bash
coverwhy-migrate codecov.yml --flag-report unit=lcov:coverage/lcov.info
coverwhy-migrate codecov.yml --flag-report unit=lcov:shard-*.info \
  --expected-reports unit=3 --write coverwhy.json
```

`codecov.yml` does not say where reports are, so name every report you upload
with `--flag-report NAME=FORMAT:PATH` (`go`, `coverage-py`, `lcov`,
`cobertura`, `jacoco`, `gcov-json` or `jacoco-grouped`). `gcov-json` means
the GNU gcov intermediate JSON **v2** dialect; `jacoco-grouped` means native
JaCoCo aggregate XML with explicit module groups. See the grouped example
below. Use your Codecov flag names; with no flags choose any name. Paths
are relative to the directory that will hold `coverwhy.json`. Leaving out an
upload changes the total, and the translator cannot detect that. List each
literal report path (including a glob pattern) only once across all flags;
an exact duplicate declaration is unusable input (exit 2, no config written).
The translator does not resolve filesystem aliases or expand globs, so
different declarations can still select the same physical file at runtime.
`coverwhy-check` rejects such reuse across shards or flags.

`--json` prints the diagnostics and config as JSON. `--write` never overwrites.

| Exit | Meaning |
|---|---|
| 0 | fully translated configuration (only `note` diagnostics; reports not inspected) |
| 1 | `unsupported` or `approximate` items, or nothing runnable |
| 2 | unusable file or command line, or `--write` target exists |

**Read every diagnostic.** With exit 1 a suggested config may enforce fewer
gates than Codecov did; each omitted gate is listed under its YAML path. An
`approximate` item is stricter than Codecov, never looser. No config is emitted
if a named flag has no report, or if blocking statuses exist and none can be
translated (a policy without gates would pass everything).

The translator reads configuration only. Exit 0 is not an indication that
reports exist, are complete, or map to the repository. Keep your native CI
checks unchanged. Review the suggested config, then use
`coverwhy-check --config coverwhy.json --json` on complete saved artifacts
from a comparable run. Inspect the result's verdict, configured checks and
evidence problems before enabling a required gate.

## Grouped JaCoCo reports

Pass `--flag-report java=jacoco-grouped:reports/grouped.xml` for a native
aggregate XML report. A group hierarchy identifies a module, not a source
directory. Migration does not inspect the XML or infer the source roots.
Review and supply a separate `path_fixes` entry for each full leaf group
prefix (`@group/.../@source/`). Its target must be the actual, disjoint
repository-relative source directory ending in `/`. Declare `expected_groups`
on the flag when you know the complete group inventory, so missing or
unexpected measured groups are inconclusive even without a baseline.

For example, an evidence-only policy for a project with groups `one/one` and
`two/two`, each containing a `demo/Calc.java` at the respective module source
root, could be:

```json
{
  "schema_version": 1,
  "flags": {
    "java": {
      "format": "jacoco-grouped",
      "reports": ["reports/grouped.xml"],
      "expected_groups": ["@group/one/one/@source/", "@group/two/two/@source/"]
    }
  },
  "path_fixes": [
    {"from": "@group/one/one/@source/", "to": "one/src/"},
    {"from": "@group/two/two/@source/", "to": "two/src/"}
  ]
}
```

Use your actual report hierarchy and source roots; retain other flags and
reviewed gates from your existing configuration. The example declares no
coverage threshold. Mapping proves neither report freshness nor Codecov
equivalence. See [coverage policy](coverage-policy.md#limits) for mapping
and group inventory validation.

## Before you expect gates

Codecov's defaults mostly do not translate:

- **Partial lines.** Codecov's ratio is `hits / (hits + partials + misses)`.
  CoverWhy gates executed lines, so a partly taken branch counts as covered.
  Line gates are emitted only with `parsers.lcov.partials_as_hits: true` (or
  `cobertura`) in the source, or `--assert-no-partials`, your statement that the
  reports hold no branch data. The translator does not check that statement, now
  or in later runs. `coverage-py`, `jacoco`, `jacoco-grouped` and
  `gcov-json` line-gate translations need this assertion; do not make it
  for a branch-bearing native report merely to produce a numeric gate.
- **`target: auto`** with the default `removed_code_behavior: adjust_base`
  removes deleted lines from the base. That can fail where a plain drop limit
  passes, so no gate is emitted. `off`, `removals_only` and
  `fully_covered_patch` translate to `project.max_drop_pp`.
- **Patch `target: auto`** (the default) has no equivalent.
- **Go** numeric gates are never emitted: CoverWhy scores statements.
- A status type with no `default` entry is treated as having Codecov's implied
  default. Write `default: off` if you do not want it.

## Mapping

| Codecov | CoverWhy |
|---|---|
| numeric project/patch `target` | `project.min` / `patch.min` |
| `threshold` with a numeric target | dropped; full target required (stricter). `max_drop_pp` is a different check |
| project `target: auto` + `threshold` | `project.max_drop_pp` (default `"0"`), see above; needs `--baseline` |
| patch `target: auto` | refused |
| `informational: true`, `off` | no gate |
| several statuses on one scope | the strictest of each rule |
| status `paths` | a component `status-NAME` |
| status `flags`: one flag / all flags | that flag / the total |
| status `flags`: a subset, or with `paths` | refused |
| `if_ci_failed`, `branches`, `only_pulls`, `base` | reported; CoverWhy has no such filter |
| `if_not_found` | a missing report never passes in CoverWhy |
| `component_management` `paths`, `statuses`, `default_rules` | `components` |
| component `flag_regexes` | component refused |
| `flag_management` / `flags` statuses | per-flag gates; an individual flag's key replaces the default |
| flag `paths` (other than everything) | that flag's gates refused |
| flag `carryforward: true` | `carryforward: true`: history only, **never satisfies a gate** |
| flag `joined: false` | total and component gates refused |
| `ignore` | `ignore` globs; a folder or file name becomes `name` and `name/**` |
| `ignore` regex, negation, root-less wildcard | refused, **and so are all numeric gates** |
| `fixes` literal `a/::b/`, `a/::` | `path_fixes` |
| other `fixes` (`::add/`, regex, wildcard, overlapping) | refused, and so are all numeric gates |
| `parsers.v1` or unknown parsers | refused, and so are all numeric gates |
| `coverage.status.changes` | refused (`indirect.max_lost_lines` is not the same check) |
| `coverage.precision`, `round: down` | no setting needed; a target with more decimals is refused |
| `coverage.range`, `comment`, `notify`, `github_checks`, `slack_app`, `codecov.*` | reported, not translated |

Path patterns are refused when a regex reading and a glob reading would differ
materially (`^ $ ( ) + |`, `.*`, or a trailing `*` in status/component paths).
In particular, bare `.*` is ambiguous as a status, flag or component path:
Codecov's [Path Regexp](https://docs.codecov.com/docs/path-regexp) says status
checks and flags do not accept regex paths, whereas [Status Checks](https://docs.codecov.com/docs/commit-status)
mentions regular expressions. Do not widen a possible dotfile-only scope to the
whole report; review the original intent and use explicit `**` for all paths.
The existing regex-capable global `ignore: ['.*']` convention still means all
files, not a status selector.

Codecov documents [two approaches to flag management](https://docs.codecov.com/docs/flags).
When legacy `flags` and effective modern `flag_management` settings conflict
on `paths` or `joined`, the precedence is not established here. Review the
conflict; no numeric gates are emitted for that flag or for totals/components
depending on the ambiguous flag. Other independent flag gates may still be
translated. An individual modern flag's settings still override its modern
defaults, and compatible or nonconflicting legacy settings are preserved.

Branch and function gates are not produced: no Codecov key is assumed to
correspond to them.

## Accepted input

JSON, or this YAML subset: block mappings and lists, plain and quoted scalars,
one-line flow lists, `{}` and comments. Anchors, aliases, merge keys, tags,
block or multiline scalars, flow maps, multiple documents, tabs, duplicate keys
and unquoted boolean/null keys are rejected with a line number. Repeated names in
`flag_management.individual_flags` are also refused because precedence is ambiguous. Rewrite those
parts, or convert the file to JSON.

## Sources

Codecov documentation as read on 2026-12-30, under
`https://docs.codecov.com/docs/`: `codecovyml-reference`, `commit-status`,
`removed-code-behavior`, `flags`, `carryforward-flags`, `components`,
`ignoring-paths`, `fixing-paths`, `about-code-coverage` (hit/partial/miss
ratio) and `frequently-asked-questions`. `merging-reports` gives no line-level
rules.

## Not verified

Codecov was not run and its code was not inspected. These are interpretations:

- `threshold` is in percentage points, not a relative fraction of the base.
- How Codecov rounds before comparing a status.
- Whether status, component, ignore and fix patterns are anchored at the root,
  and when a pattern is read as a regex instead of a glob. A literal `.` is
  taken literally.
- Rule order for several `fixes`; Codecov's built-in default fixes are not
  replicated.
- Whether naming only custom statuses leaves the default status active (assumed
  yes, the stricter reading).
- Whether a status or flag key in an individual entry replaces or adds to
  `default_rules` (assumed replaces, as the `flags` page describes exceptions).
- Whether flag `paths` also change Codecov's total.
- That Codecov and CoverWhy find the same measured lines in a given report.
  Codecov's parsers may skip or adjust lines in ways the documentation does not
  state.
