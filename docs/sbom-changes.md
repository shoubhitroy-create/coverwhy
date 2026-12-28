# What changed in a software bill of materials?

CoverWhy SBOM Changes compares two **already saved** local JSON inventories:
recorded package identities, versions, license information and direct
dependency observations. It does not generate SBOMs, run scanners, contact
registries, evaluate vulnerabilities, modify dependencies or determine
legal compliance.

## Try it

From a source checkout using Python 3.9+:

```console
python -m coverwhy_sbom examples/sbom-changes/cyclonedx-before.json examples/sbom-changes/cyclonedx-after.json
python -m coverwhy_sbom examples/sbom-changes/spdx-before.json examples/sbom-changes/spdx-after.json --json
```

These synthetic examples each record three components per side. One
package version changes, one identity appears only in the baseline,
one only in the candidate. The application root has changed outgoing
edges while renamed local reference IDs still point to the same
version-free package identity. The CycloneDX example changes explicit
component scope and the SPDX example changes the concluded license
independently of the declared license.

Use two comparable saved SBOMs from the same project and comparable
generation settings, target, build phase and scope. Cross-format
inventory comparison is also supported:

```console
python -m coverwhy_sbom examples/sbom-changes/cyclonedx-before.json examples/sbom-changes/spdx-after.json
```

## 1. CycloneDX JSON import

Supports the relevant common field subset of CycloneDX JSON 1.2–1.7:
component `purl`, `version`, `bom-ref`, `scope`, `licenses` and
`dependencies[].ref/dependsOn`. The recorded inventory includes the
metadata root as subject, then top-level and nested components in
preorder. The one-based record position follows that traversal. Nested
composition is not a dependency edge. Tool metadata, vulnerability
records, arbitrary properties and external references are not imported
as component inventory. Service references are used only for collision
checks. Duplicate local references are invalidated rather than combined.

A missing `bom-ref` does not prevent explicit PURL inventory matching,
but supplies no local graph reference. Missing component arrays are
reported, not treated as proof of an empty product.

See [CycloneDX JSON reference](https://cyclonedx.org/docs/1.6/json/) and
[dependency representation](https://cyclonedx.org/use-cases/software-dependencies/).

## 2. SPDX JSON import

Supports SPDX-2.2 and SPDX-2.3 JSON package records with valid local
`SPDXID`, `versionInfo`, and one explicit `externalRefs` PURL entry
of category `PACKAGE-MANAGER`, type `purl`. Empty or invalid package
IDs, duplicate IDs (including collisions with document/file/snippet IDs),
missing or multiple PURLs are unidentified rather than joined. Package
names never serve as fallback identity. One-based source positions
refer to the original package array. All packages count toward recorded
inventory, including subjects explicitly identified by `documentDescribes`
or document-level DESCRIBES/DESCRIBED_BY relationships.

Declared and concluded license fields remain separate. Source locations,
license texts, copyrights, external URLs and external documents are not
fetched or rendered. See [package fields](https://spdx.github.io/spdx-spec/v2.3/package-information/)
and [relationship fields](https://spdx.github.io/spdx-spec/v2.3/relationships-between-SPDX-elements/).

## 3. Conservative identity comparison

Only an explicit valid canonical-shaped PURL is eligible for pairing.
The intentionally strict lexical subset requires lowercase scheme/type,
uppercase percent escapes, no escaped unreserved ASCII characters,
nonempty path segments and unique sorted lowercase qualifier keys.
PyPI and npm also have conservative name checks. This is not a complete
PURL registry/type-specific semantic validator and does not silently
normalize noncanonical forms.

The join key removes only the PURL version. Qualifiers/subpaths remain
part of the identity. If the explicit package version and decoded PURL
version coexist, they must agree. Version strings are compared literally,
not semantically sorted. Local IDs, names and loosely similar packages
never join two reports. The same rules apply across formats; actual
generator scope is not verified.

- **added_observation / removed_observation:** identity appears on only
  one side with explicit inventory arrays and eligible PURLs for all
  recorded components. This is **not proof** of install, deletion,
  remediation or deployed software change.
- **updated_version / same_version:** unique matched identity with
  different/equal recorded version strings.
- **version_unknown:** unique match without both version strings.
- **ambiguous_identity:** multiple occurrences of the same version-free
  PURL at either side. No arbitrary pairing or merge.
- **unmatched_incomplete_inventory:** one-sided identity where some
  inventory data does not establish eligible identity.
- **unidentified_record:** individually counted record without reliable
  PURL or required local-ID evidence.

### Ecosystem inventory observation warning

The fixed public PURL-type vocabulary also summarizes record counts by
known ecosystem/type. Unrecognized type strings are grouped as
`other`, unresolved identities as `unidentified`, without exposing
the arbitrary source strings. A type observed only in one document
is explicitly flagged as possible generator/extraction/scope
difference, **not proof** of its actual addition or removal.

Reference: [ECMA-427 PURL specification](https://ecma-international.org/publications-and-standards/standards/ecma-427/).

## 4. License inventory and optional exact-ID advisory

CycloneDX licenses are recorded as `reported`; SPDX tracks `declared`
and `concluded` separately. Cross-format roles are never treated as
equivalent license assertions. The report compares recorded metadata
and recognized ID observation counts. Compound expressions, multiple
license choices, custom names/references, unknown/deprecated IDs and
missing assertions are inconclusive for policy. Raw expressions or
license names are not emitted.

```console
python -m coverwhy_sbom examples/sbom-changes/spdx-before.json examples/sbom-changes/spdx-after.json --license-policy examples/sbom-changes/license-policy.json
```

A local policy must specify exactly two arrays, `allow` and `deny`,
containing distinct, nonoverlapping **exact active SPDX IDs**.
The frozen vocabulary contains 667 nondeprecated IDs from
[SPDX license-list-data 3.27.0](https://github.com/spdx/license-list-data/tree/v3.27.0),
extracted at development time from installed packaging data as factual
identifiers only (no packaging runtime dependency). Later SPDX list
entries require a vocabulary update.

Single exact ID results are `listed_allow`, `listed_deny` or
`not_listed`; other evidence is `inconclusive`. Results are advisory,
not a legal license/compliance determination or an instruction to
allow/deny the package. No evaluation of AND/OR/WITH expressions,
obligations or license compatibility takes place. The supplied policy
example is illustrative only, not a recommendation. When a matched exact
ID becomes unknown, custom or NOASSERTION evidence, the report marks
`exact_to_unknown` as loss of recorded exact-ID evidence, not a confirmed
license change.

### Example: inventory-scope drift and a policy-listed license

A second **synthetic** scenario uses package names fastapi, react and
brother-ql with invented versions and illustrative license fields.
It does not assert the actual licenses or contents of any real project.

```console
python -m coverwhy_sbom examples/sbom-changes/ecosystem-before.json examples/sbom-changes/ecosystem-after.json --license-policy examples/sbom-changes/ecosystem-policy.json
```

The observed npm type disappears from the supplied candidate, and the
recorded GPL-3.0-or-later field matches an explicit local deny-list entry.
These are distinct review signals: an ecosystem may be missing from
the generator's recorded inventory, and a license assertion warrants
review under the local illustrative policy. Neither proves a real
product change or a compliance violation.

## 5. Explicit dependency graph and scope change

CycloneDX direct outgoing edges compare only for matched unique components
with an explicit `dependsOn` array on both sides (an explicit empty array
is valid). Every endpoint must resolve to a unique unambiguous PURL.
Missing/duplicate source arrays, unresolved endpoints and ambiguous
identities yield unavailable evidence. Version changes do not themselves
change a dependency edge.

SPDX direct DEPENDS_ON and inverse DEPENDENCY_OF normalize to the same
direction. Explicit inverse BUILD, DEV, RUNTIME, OPTIONAL, PROVIDED and
TEST_DEPENDENCY_OF relationships preserve distinct recorded edge kinds.
An SPDX package with no outgoing relationship recorded is **unknown**,
not assumed dependency-free. Other relationship types, non-package
endpoints and external references are not followed or inferred.

Graph comparison is same-format only. It reports recorded outgoing edge
sets in base only, candidate only or both, with bounded source positions.
No transitive resolution, graph completeness or runtime inference occurs.
CycloneDX scope compares only explicit required/optional/excluded values
on both matched occurrences. SPDX typed dependency relationships are
not treated as CycloneDX component scope. No compatible standardized
component byte-size field is used; arbitrary producer size properties
are ignored and size comparison is reported unavailable.

## Output and privacy

Text displays aggregate results and up to ten review rows. JSON is
versioned; exact totals cover all processed rows, and at most 2,000
detail rows are retained, with an omitted count. Each side of a detail
row contains up to eight record examples; edge examples are similarly
bounded.

Default output omits raw PURLs, package coordinates/versions, local
IDs, external URLs, paths, expressions and arbitrary metadata. Counts,
record positions and recognized license counts can still be sensitive.

For private local inspection only:

```console
python -m coverwhy_sbom examples/sbom-changes/cyclonedx-before.json examples/sbom-changes/cyclonedx-after.json --show-identifiers --json
```

Opt-in output attempts safe bounded coordinate/type/version tokens and
recognized SPDX-ID details (up to 20 per record; aggregate ID
observations are complete). Suspicious tokens are withheld, but
arbitrary secrets can resemble ordinary package tokens, so this is not
anonymization. Qualifier values, raw PURLs, subpaths, local IDs, URLs
and raw expressions are always withheld. Review either report before
sharing it.

## Limits and API

Inputs are regular local UTF-8 JSON files, 16 MiB per SBOM, up to
20,000 component records, 100,000 dependency relationships/edges and
bounded nesting/structure/collections. Policy JSON is limited to
256 KiB. Pipe at most one input with `-`. URL, archive, directory,
link and device inputs are not supported. The command creates no files;
don't redirect stdout to an input file. Exit 0 means rendering
completed, not that a product is safe or compliant. Exit 2 means invalid
or unsupported input. There is no security, license or merge gate.

Python API: `parse_sbom(data, format="auto")`, `read_sbom(path, format="auto")`,
`parse_purl(value, reported_version=None)`, `parse_policy(data)`,
`compare_sboms(base, candidate, policy=None, show_identifiers=False)`,
and `render_text(report)`. Internal parsed SBOM objects retain
identities needed for matching and must not be shared as anonymized data.

## Verification boundaries

Synthetic fixtures exercise documented common fields. Two actual public
official examples were independently imported and self-compared in
development, without running generators:

- [CycloneDX Laravel SBOM](https://github.com/CycloneDX/bom-examples/blob/ed522d1f051c364e045b87c20665003a0c4ea777/SBOM/laravel-7.12.0/bom.json):
  version 1.2, 62/62 exact component matches, 62 exact license observations;
  graph evidence correctly unavailable.
- [SPDX ACME example](https://github.com/spdx/spdx-examples/blob/master/presentations/SBOMS-SPDX-Now-and-Future/ACME-v2.3.spdx.json),
  blob `e9465a6fa2fe5a61b2e35baffd79396fc19a9958`: four package records,
  two explicit PURL identities matched; the two purl-free records per
  document remained unidentified, not paired.

The original public documents are not redistributed in this repository.
Unsupported formats include SPDX 3.x JSON-LD, XML, tag-value, proprietary
SBOM schemas, full schema validation and vulnerability scanning.
