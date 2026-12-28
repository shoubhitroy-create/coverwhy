# What changed in my dependencies?

Compare two saved dependency snapshots **without installing dependencies, running
package scripts, querying registries, or using credentials**. This tool
explains recorded dependency changes. It is not a dependency resolver, SBOM
generator, vulnerability scanner or security audit.

## Try the local examples

```console
python -m coverwhy_dependencies compare examples/dependencies/base.package-lock.json examples/dependencies/candidate.package-lock.json
python -m coverwhy_dependencies compare examples/dependencies/base.requirements.txt examples/dependencies/candidate.requirements.txt --json
```

The npm case uses real npm-generated version 2 and version 3 package-lock files
for a synthetic local workspace package moving from 1.0.0 to 1.1.0, with its
root declaration gaining a development scope. There is one linked-install
record and one workspace-definition record; these are not two distinct
installed packages. The Python example uses real pip freeze output generated
from isolated synthetic distribution metadata, without installing packages.
One distribution upgrades, and another appears.

For your own project, save both lock/pinned snapshots explicitly and compare
them. Use analogous producer configurations: comparing two different platforms,
dependency groups or install strategies can change records without changing
your project code.

## Understand the report

- Added/removed refer to **recorded installation locations or definitions**,
  not necessarily unique package names. A moved installation is one removal
  plus one addition. An actual package identity change at the same location
  is uncomparable, not a version upgrade. Multiple nested copies are never
  reduced to one arbitrarily chosen version.
- Upgraded/downgraded refer only to supported version precedence. npm supports
  strict bounded SemVer release/prerelease ordering, including numeric vs
  nonnumeric identifiers; build metadata can change without changing
  precedence. Python supports a bounded numeric PEP 440 subset consisting of
  release segments, explicit a/b/rc, post and dev components. Epochs, local
  versions and other valid unsupported spellings remain opaque. Equality of
  raw strings is equality of recorded versions, not installed bytes.
- npm root declarations identify directly declared dependencies and their
  runtime/development/optional/peer scopes. Other records are **not
  root-declared** or nonroot locations; this is not proof of transitive
  reachability. Duplicate-install summaries separate copies, recognized
  versions, opaque-version counts and recorded scope flags. Changes to npm
  `dev`, `optional`, `devOptional`, `peer` and `inBundle` markers are
  reported as metadata changes, not inferred behavior. Workspace definitions
  and linked install locations are distinguished. A link's version/name can
  only come from an exact non-link record in the same lockfile; the link target
  is never opened. Python pins say nothing about directness or dependency graph.
- Source, integrity and link changes compare only recorded fields. Nothing is
  fetched, resolved, checked against a vulnerability database, or asserted to
  be trustworthy. Missing fields are unknown, not safe. Same strings do not
  prove same artifacts.
- Input paths, npm install-location paths, source URLs, declaration specs,
  opaque versions and integrity hashes are never emitted. Record IDs are
  local to a report, not stable public package IDs. The default report also
  withholds package names and version text, including duplicate-installation
  and root declaration groups. It retains stable report-pair package aliases,
  observation categories and known-version counts. Use the explicit
  --show-identifiers option for private local triage to see package names and
  supported version strings; opaque versions, source URLs and hashes remain
  withheld. Even plausible names/version metadata can contain secrets.
  Review any report before sharing.

The text view shows at most 20 changed records. Use `--json` to inspect all
bounded changed records, separate installed/pinned vs workspace counts,
duplicate-installation summaries and changed root declarations.

## Optional advisory policy

```console
python -m coverwhy_dependencies compare before.txt after.txt --max-added 2 --deny-downgrades --json
```

`--max-added N` counts new recorded locations/definitions, not unique
packages. `--deny-downgrades` is violated if any known precedence decreases,
inconclusive if unknown precedence or unmatched installation locations for the
same recorded actual package identity can hide a decrease. Such location
changes remain an addition and removal, not an inferred correspondence.
Unrelated package additions/removals do not establish a version downgrade.
`--deny-source-changes`
checks paired npm records for changes to recorded sources, hashes or link
markers. Missing recorded fields, no comparable pairs, or unmatched locations
on both sides with the same recorded actual package name (including workspace
definitions) make that check inconclusive unless a paired record already
shows a violation. No move is inferred. Python cannot evaluate this check.
Unrelated new and removed entries are a different comparison and are not
checked against previous source/hash fields. Policy evaluation is
always advisory and runs only on supported, completely parsed inputs. The
command exits 0 on a completed report regardless of policy or version changes
and 2 on input/argument errors. It is not a default CI gate and cannot assert
a successful security check.

## Supported input and limits

Both formats require a named, regular UTF-8 (optional BOM) file. No URLs,
stdin, final symlinks, includes or implicit file discovery. An explicitly
selected path may reside on an OS-mounted filesystem. Max 8 MiB per snapshot,
20,000 entries, and bounded field lengths; malformed or over-limit input is
rejected rather than partially compared.

- npm package-lock v2/v3: reads the authoritative packages map and root
  declarations, not the redundant legacy dependencies tree in v2. Root entry
  is required; duplicate JSON keys or ambiguous locations fail. Supports
  nested/scoped npm installation locations, aliases, straightforward recorded
  workspace definitions and local links whose targets are unambiguous in the
  map. Unknown link target versions are not read from other files. Exotic
  workspace layouts (e.g. unnamed, unlinked workspace entries), complex
  cross-map location ambiguity, missing non-link versions, v1, yarn/pnpm
  lockfiles, npm manifests and malformed data are not supported.
- Python: explicit `name==version` pins from pip freeze or a requirements
  snapshot; comments and blank lines allowed. Names are canonicalized
  case-insensitively with runs of dashes/dots/underscores treated equivalently.
  Duplicate names, options, includes, continuations, editable/URL installs,
  extras, unpinned/range/wildcard/arbitrary-equality requirements and markers
  are unsupported. Do not strip those records to claim a complete snapshot.
  An empty Python pin list can legitimately describe an empty set, but verify
  the export actually completed.

- NuGet package files and .NET projects are unsupported by this dependency
  comparator. When a rejected input has a conventional `packages.config`,
  `packages.lock.json`, `.csproj` or `.nuspec` name and matching syntax, the
  diagnostic offers native guidance rather than requesting Python pins or
  an npm lock. For an already-restored PackageReference project, see
  [the .NET package-list command](https://learn.microsoft.com/en-us/dotnet/core/tools/dotnet-package-list);
  legacy projects can use [Get-Package in Visual Studio](https://learn.microsoft.com/en-us/nuget/reference/ps-reference/ps-ref-get-package).
  These are independent inspection tools, not additional CoverWhy input
  formats. CoverWhy does not run them or interpret their output.

Programmatic entrypoints are `read_snapshot(path, format="auto"|"npm"|"python")`
and `compare_snapshots(base, candidate, policy=None, show_identifiers=False)`. Snapshot objects include
private raw metadata internally; never serialize a Snapshot. The comparison
returns a versioned dictionary with bounded explicit report fields.
