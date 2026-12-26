# Lockfile integrity and semantic dependency drift

Review dependency lock changes and manifest/lock record inconsistencies locally,
without running a package manager, resolving dependencies, downloading packages,
reading config/credentials, running scripts or querying security databases.

## Start from saved files

```console
python -m coverwhy_lock_integrity uv-compare examples/lock-integrity/base.uv.lock examples/lock-integrity/candidate.uv.lock
python -m coverwhy_lock_integrity uv-graph examples/lock-integrity/candidate.uv.lock --json
python -m coverwhy_lock_integrity cargo-compare examples/lock-integrity/base.Cargo.lock examples/lock-integrity/candidate.Cargo.lock
python -m coverwhy_lock_integrity cargo-graph examples/lock-integrity/cargo-metadata.json --lock examples/lock-integrity/base.Cargo.lock --json
python -m coverwhy_lock_integrity npm-check examples/lock-integrity/npm/package.json examples/lock-integrity/npm/package-lock.json
```

**Python support:** TOML commands use only Python's standard library
`tomllib`, so require Python 3.11+. On Python 3.9/3.10 they explicitly
report unsupported with guidance. npm-check and Cargo metadata graph
without the optional TOML lock check work on Python 3.9+. No runtime
dependency or fallback TOML parser is introduced.

The uv examples were generated using uv 0.13.15 in a fully local synthetic
three-package workspace in offline/no-build/no-download mode. One
transitive workspace package changes version from 1.0.0 to 1.1.0 and its
parent's recorded resolved target changes, even though the parent
declaration remains textually unchanged. The npm sample was generated
using npm 11.21.3 `--package-lock-only --offline --ignore-scripts --no-audit`
in a local synthetic workspace. Cargo examples are hand-authored
synthetic version-4 lock and version-1 metadata files following the
official representation; Cargo was not installed here.

## Semantic lock records, not line order

uv.lock supports format version 1, revisions through 5 (or absent revision).
Cargo.lock supports versions 3 and 4. The uv and Cargo lock formats can
evolve, so other format versions and unsupported structures fail visibly.

Package records retain name, recorded version and source identity privately.
Exact identities pair first. A name unique in both files can expose
version/source record drift; multiple unmatched identities of the same
name are explicitly ambiguous, not collapsed to an arbitrary replacement.
Numeric-only version strings may be shown, but other version spellings,
package names, sources, URLs, paths and hashes are withheld. No upgrade/
downgrade precedence is inferred by this lock-specific diagnostic.

TOML key/table order and package record order do not create differences.
Known dependency record collections are treated as unordered multisets
with markers/group context kept. uv wheel records, marker lists, manifest
member lists, and recognized dependency metadata lists ignore ordering.
Unknown list fields (including option arrays) preserve ordering: it may
matter. Reordering option table **keys** alone is not a semantic change.
The minimized regression test proves reordering package records, dependency
records and option keys leaves the canonicalized records unchanged, while
a transitive version change remains visible.

Recorded dependency selectors are resolved against the supplied lock's
explicit name/version/source records only. Bare names that refer to multiple
packages are ambiguous; references with no match are missing. No resolver
or marker engine is invoked. The tool separates changed target identities
from changes to selector spelling that still resolve to the same exact
record. Actual source, wheel/checksum and other retained metadata differences
are distinct flags; no artifact is verified. Unresolved edges are reported
and prevent an equivalence claim. Even no recorded difference is not proof
that a resolver will choose the same graph.

## npm root manifest versus lock declarations

Provide the two explicit saved files in the same local directory (logical
same-root check, not a filesystem discovery or proof of original project
provenance). Supports package-lock.json v2/v3 with a root record at
`packages[""]`. The manifest and recorded root dependency, dev, optional
and peer declaration maps are compared exactly, by name and scope. Missing,
extra and different recorded spec strings are separate observations. Root
name/version differences are recorded only when both are available.

A declared package without a matching top-level install-location record
is listed separately, because optional/platform/peer semantics, workspace
configuration and other factors can explain it. Equivalent spec spelling,
npm normalization, override behavior, exact transitive graph and resolver
satisfaction are not evaluated. A matched declaration is not proof
the lockfile is current or dependency contents are safe.

Declaration references in reports are one-based within each file's four
declaration sections (runtime, development, optional, peer in that order;
keys in original object order). A developer can inspect those records
in the original local file.

## Direct/transitive evidence from explicit recorded roots

`uv-graph` uses a uniquely recorded current-project local/virtual source
(`"." `) or an explicitly selected unique package name via `--root NAME`.
Only default edges are followed; optional/development groups are counted
as excluded. Marker-conditioned default edges are potential recorded edges,
not evaluated platform requirements. Where reachable targets are missing
or ambiguous, reported reachability is a lower-bound observed graph;
something currently transitive-only in the observed subset might also
be direct in an unresolved context. A missing or non-unique root yields
an inconclusive graph.

`cargo-graph` uses already saved `cargo metadata --format-version 1` JSON
with explicit package IDs, `resolve.nodes` edges and `resolve.root` or
workspace members as the root set. It distinguishes directly recorded
edges from transitive-only reachable records relative to those roots.
Feature/target/kind context is not evaluated; missing contexts and target
conditions are counted. Absent resolve data yields inconclusive graph;
inconsistent references are rejected. Cargo.lock alone does not imply
which package is the root or a direct dependency.

An optional `--lock` Cargo.lock cross-check compares exact metadata
name/version/source records and explicitly resolved edge targets. Metadata
can be narrower than the lockfile because of features, target filters and
workspaces; discrepancies or unreported/ambiguous local identities are
recorded clues, not proof of lock/manifest staleness.

## Privacy, scope and exit codes

All commands are read-only local diagnostics. Explicit UTF-8 regular files
(optional BOM) only; remote URLs, final symlinks/devices, malformed/duplicate
records and oversized inputs are rejected. A given file may be on an
OS-mounted filesystem. Limits: 8 MiB per file, depth 64, 350,000 structure
nodes, 20,000 package records, 100,000 dependency edges and bounded string
fields. Integer fields are limited to 128 decimal characters including
a sign after parsing (including TOML binary/octal/hexadecimal literals);
oversized values fail before decimal conversion. The JSON path has a
preallocation structural guard; TOML uses
the standard parser plus file/structural bounds, not a homemade parser.
Private records reside in bounded memory; never serialize internal objects.

Text output is concise, JSON contains bounded metadata. Package names,
raw sources/checksums/artifact URLs, specs, opaque versions, marker
expressions, dependency aliases and file paths are not included. Package
record references are one-based original package-list positions, and
counts themselves may be sensitive. Review before sharing. No credential
or arbitrary raw input values are printed.

Exit 0 indicates an advisory report (including unresolved/inconclusive
graph reports), even when discrepancies are found. Exit 2 indicates
invalid or unsupported input/arguments; JSON mode emits a curated
inconclusive error. Exit 0 never approves a deploy or a lockfile.

Programmatic entrypoints: `read_lock(path, format)`, `compare_locks`,
`check_npm_files`, `check_npm`, `uv_graph`, `cargo_graph`, `main(argv=None)`.
Only report dictionaries are intended for serialization.

Format references:
[uv lockfile layout](https://docs.astral.sh/uv/concepts/projects/layout/),
[uv resolution and markers](https://docs.astral.sh/uv/concepts/resolution/),
[uv stable workspace metadata guidance](https://docs.astral.sh/uv/reference/internals/metadata/)
(the private lockfile format is not guaranteed stable),
[Cargo lockfile encoding](https://doc.rust-lang.org/stable/nightly-rustc/cargo/resolver/encode/index.html),
[Cargo metadata format](https://doc.rust-lang.org/cargo/commands/cargo-metadata.html),
[npm lockfile package map](https://docs.npmjs.com/files/package-lock.json/).
