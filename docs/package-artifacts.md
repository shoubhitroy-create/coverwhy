# What changed in the package I am about to release?

Review the actual saved distribution artifacts, not just changes to the
source repository. The analyzer reads wheel ZIPs and npm-style tar/tgz
packages offline without extracting a file, installing a dependency, running
package scripts, contacting registries or deciding whether a release is safe.

## Quick examples

```console
python -m coverwhy_package_artifacts inspect examples/package-artifacts/candidate.whl
python -m coverwhy_package_artifacts compare examples/package-artifacts/base.whl examples/package-artifacts/candidate.whl --json
python -m coverwhy_package_artifacts compare examples/package-artifacts/base.tgz examples/package-artifacts/candidate.tgz
python -m coverwhy_package_artifacts verify-inventory examples/package-artifacts/candidate.whl examples/package-artifacts/candidate.expected.json
```

The native fixture wheels were built from synthetic local source using
setuptools 84.2.1 and build 1.6.1, with no build isolation or downloads.
Their candidate adds a file, changes source and recorded dependency and
Requires-Python text. The native fixture npm packages were packed offline
using npm with scripts disabled; the candidate's intentionally failing
prepare sentinel was not executed. Both examples keep their package version
unchanged to make content and compatibility declaration changes easy to
see. The expected candidate wheel inventory was generated from actual
member bytes by an independent stdlib zipfile/sha256 reader.

## The distribution inventory and byte comparison

Regular file members are matched by exact archive path. Added, removed,
changed bytes and equal inspected bytes are separate categories, with
count changes for heuristic file categories (source/configuration,
metadata, tests, documentation, debug/generated, bundled dependencies,
native binaries, CI configuration, other). This exposes packaging scope
drift even when a source diff is noisy. Different spellings of paths
across two archives are reported separately, not normalized into the same
file. Wheel version-specific dist-info names can legitimately enter/leave.

When **every regular file is inspected** the result distinguishes:

- Identical archive bytes (same SHA-256 over the original bounded archive).
- Equal exact file paths, byte lengths and SHA-256 but different archive
  container representation (compression, timestamps, headers, file order,
  directory records, etc.).
- Different file inventory or file bytes.

Common file metadata differences are counted separately. This is a useful
reproducibility clue, not proof of reproducible execution or trust in the
build. Directories are counted but not file-byte identities. No hashes
or names are printed by default; cryptographic digest equality is byte
equality evidence, not verification of authors/signatures.

## Compatibility metadata and declared files

For a wheel with one dist-info directory, read actual METADATA singleton
headers, repeated Requires-Dist/Provides-Extra records, Requires-Python,
WHEEL version/tag/purelib declarations and entry_points.txt (strict,
non-interpolated INI). Compare recorded declaration text and counts rather
than interpreting specifiers, markers, dependencies or import targets.
Missing/unsupported metadata is unknown, never compatibility approval.

The checklist looks for METADATA, WHEEL, RECORD and recorded required
metadata headers, and literal License-File targets under dist-info/licenses
when declared. The SHA-256 RECORD comparison covers listed non-self file
records only (RECORD cannot hash itself). Report mismatched, missing,
unlisted, unsupported hash and withheld members separately; legacy
signature files, alternative hash algorithms or unsupported/absent
records cannot establish a complete match. No cryptographic signature is
verified.

For an npm-style tarball, require package/package.json for metadata
analysis and compare explicit engines, dependency groups and script
declarations, including lifecycle-script presence. No command body,
package name, spec or target value is printed. The checklist verifies
only literal package-local main, bin, types/typings and simple root
exports paths. A non-present literal target is a review cue, not proof of
failed Node resolution (directory/extension fallback, conditions, and
other semantics are not modeled). Conditional/pattern exports are not
resolved. Files globs, bundled dependency resolution, dependency
compatibility and engine range satisfiability are out of scope.

## Exact expected inventory check

Supply a separate explicit JSON file with this shape (use actual values
from a trusted intended build; example below is illustrative):

```json
{"schema_version":1,"members":[{"path":"package/index.js","size":0,"sha256":"e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"}]}
```

Each member must have exactly path, byte size and SHA-256. No globs,
wildcards, duplicate or ambiguous paths, skipped fields or partial-inventory
flag are allowed. The expected list is checked against the actual archive
regular-file inventory. A complete exact match requires all file paths,
sizes and digests to match; directories/archive metadata are not covered.
Missing, extra and mismatched records have ordinal evidence references.
With withheld files, the result is inconclusive rather than asserting an
exact comparison. Expected inventory values/hashes are never output.

## Privacy and supported archive structures

Archives can contain accidental sensitive files. The tool flags filename
patterns (e.g. .env, .npmrc, .pypirc, private-key/certificate-like extensions,
credentials names, .ssh and .git) as review candidates. Those regular file
payloads are not individually sliced/decoded/hashed; the uncompressed tar
stream must still be bounded-decoded to interpret its headers. A ZIP
suspect's compressed payload is not inflated. Exact payload (and whole
archive hash comparison) is intentionally incomplete with a flagged
filename. Names alone produce false positives and false negatives; this
is not a secret scanner. Suspected names and data are never output.

Default text/JSON uses one-based archive member positions (including
directory records), known categories and counts. RECORD and expected
inventory references are one-based declaration row positions. The explicit
`--show-private-names` option on inspect/compare includes ordinary
member names for local review (still suppressing flagged sensitive names).
Names themselves can contain private data; never share unreviewed reports.
Raw specifiers, script bodies, metadata values, entry point names, digests
and original input paths are not printed.

Only explicitly named local regular files are read; final symlinks,
devices and remote URLs are rejected (an explicit file may reside on an
OS-mounted filesystem). Standard unsplit ZIP stored/deflated encoding
with supported descriptors and CRC/actual size checks is supported;
no encrypted or ZIP64 data. Tar is bounded plain or single gzip stream,
standard header records for regular files/directories only. Extended
PAX and GNU long-name headers, special/sparse/hard/symbolic links and
non-npm-root tar archives (including typical Python sdists) are unsupported.
Duplicate/traversal/absolute/nonportable path names and case/Unicode or
ancestor collisions fail closed. Member contents are never extracted.

Limits: 32 MiB input archive; 64 MiB expanded tar or advertised ZIP total
(with each inspected member independently bounded); 8 MiB per member;
4096 members; 4 MiB ZIP directory; 2 MiB individual metadata or expected
inventory input, bounded metadata fields and rows. Incomplete or corrupt
input is rejected, never quietly accepted as a full comparison.

## Advisory only

Exit 0 means an advisory report was produced, even if it identifies
mismatches, missing files or incomplete observations. Exit 2 means
malformed/unsupported input or argument error, with a curated inconclusive
status in JSON for input errors. Neither outcome is a release approval
or compliance/security guarantee; never treat this as a default
deployment gate.

Programmatic entrypoints: `read_artifact(path)`, `inspect_artifact`,
`compare_artifacts`, `verify_inventory`, `main(argv=None)`. Archive
objects contain private member metadata and hashes; do not serialize them.

Reference specifications:
[wheel format and RECORD](https://packaging.python.org/en/latest/specifications/binary-distribution-format/),
[core metadata](https://packaging.python.org/en/latest/specifications/core-metadata/),
[entry point metadata](https://packaging.python.org/en/latest/specifications/entry-points/),
[npm pack](https://docs.npmjs.com/cli/pack/) and
[npm package inclusion guidance](https://docs.npmjs.com/cli/using-npm/developers/).
