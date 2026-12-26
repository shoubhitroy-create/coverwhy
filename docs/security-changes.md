# What changed in the security scanner report?

CoverWhy Security Changes is an **offline comparison of already saved
vulnerability-scanner JSON reports**. It can help a developer investigate
whether previously reported advisories are still present, which package
versions were reported, and what changed in scanner-provided severity and
fixed-version metadata. It never runs a scanner, queries vulnerability
databases, chooses an upgrade, or estimates exploitability or security risk.

## Try the five capabilities in one workflow

From a source checkout with Python 3.9 or newer:

```console
python -m coverwhy_security_changes examples/security-changes/trivy-before.json examples/security-changes/trivy-after.json
python -m coverwhy_security_changes examples/security-changes/osv-before.json examples/security-changes/osv-after.json --json
```

The examples are **synthetic** reports with fictional advisory IDs and
packages. The Trivy example compares two target scopes: one observed
vulnerability group has a changed installed-version string and severity
label, one is newly observed, and one is not observed in the newer report.
The OSV example has explicit aliases tying previously distinct records to a
single observed advisory group; its installed-version string, reported score
and fixed-version metadata change.

For your own work, save two complete JSON reports from the **same scanner
and comparable job** (using the same scanner settings, vulnerability database
policy, target labels and package extraction setup). Use those files instead
of the examples. The two supported formats are detected when possible; use
`--format trivy` or `--format osv` to be explicit. You may pipe one input
using `-` instead of its filename, but not both.

### 1. Trivy JSON vulnerability report import

Supports Trivy's documented schema version 2: `ArtifactType`, `Results`,
`Target`, `Class`, `Type`, and vulnerability records with explicit
`VulnerabilityID`, `PkgName`, `InstalledVersion`, and optional
`Severity`, `FixedVersion`, `PkgPath`, `PkgIdentifier.PURL`.
The supported result classes are `os-pkgs` and `lang-pkgs`. Other scanner
sections (including secret, license, misconfiguration and crypto findings)
are not interpreted or displayed. A missing/null vulnerability array is
**inconclusive**; an explicit empty array contains no observed findings.

Reference: [Trivy JSON reporting documentation](https://trivy.dev/docs/dev/guide/configuration/reporting/#json).

### 2. OSV-Scanner JSON import

Supports the documented nested `results`, `source`, `packages`,
`package.name/ecosystem/version`, `vulnerabilities[].id/aliases`,
and optional `groups[].ids/aliases/max_severity` shape. Supported source
types: lockfile, SBOM, git, docker, os, artifact. The package must identify
an explicit ecosystem, name and version. If a record uses only a commit,
has missing identity, or belongs to an unknown source type, it does not
provide reliable comparable package-version evidence. When an OSV
all-packages result omits the optional vulnerability list, the package
contributes zero *observed vulnerability records*, not proof of clean
coverage. A source with no package array is incomplete.

References:
[OSV-Scanner JSON output](https://google.github.io/osv-scanner/output/#json) and
[official result model](https://github.com/google/osv-scanner/blob/main/pkg/models/results.go).
The version-free grouping is CoverWhy's own comparison logic, not a
reimplementation of OSV's affected-version matching.

### 3. Match records by explicit scope, identity and aliases

Trivy targets match only if the artifact type, result class/type, and
target string are exactly equal. Within that scope, package name,
optional package path and version-free PURL identity (including
qualifiers/subpath) distinguish instances. OSV source path and type must
match exactly. Within that source, compare explicit ecosystem, package
name, optional OS package name and version-free PURL. If a PURL contains
an explicit package version it must agree with the recorded installed
version after decoding that version token.

Absolute checkout paths, image tags, target labels and optional identity
metadata must remain comparable; no fuzzy path rewriting, case folding or
ecosystem guesswork is performed. Different paths or duplicate targets
are reported separately as unavailable scope, not as fixed or newly
introduced vulnerabilities. Comparing different scanner formats is an error.

Within a matched target and package identity, explicit primary IDs, OSV
aliases and OSV group IDs/aliases form connected components across both
inputs. `related` IDs, similar titles and advisory prose do not establish
equivalence. Multiple installed versions remain a set inside a group;
no semantic version sorting, range membership or upgrade ordering is
inferred. Exact duplicate scanner records still contribute to raw record
counts. Counts of alias groups are determined jointly by both supplied
reports, so changed alias metadata may change grouping.

Statuses:

- `new`: observed in the candidate only, in a recorded matching scope.
- `absent`: observed in the baseline only, in a recorded matching scope.
  **This is not proof of remediation.**
- `version_changed`: a matched observed group has different recorded
  version strings or version sets.
- `metadata_changed`: a matched group has equal version strings but
  different severity, score, fixed-version references or record multiplicity.
- `unchanged`: those observed fields are equal, not proof of equal risk.
- `scope_unavailable`: a comparable scope could not be established
  from the recorded identities, or supported records are incomplete.

Meaningful comparison still requires confirming scanner coverage,
configuration, filtering, database freshness and the actual CI result.
A missing source, empty report or unsupported field cannot demonstrate
that a vulnerability was fixed.

### 4. Compare reported severity and fixed-version metadata

Summaries count one highest recorded label per observed alias group, with
the full set of recorded labels in detailed rows. Known labels (including
MODERATE, preserved separately from MEDIUM) are not inferred from prose
or numeric scores. Explicit OSV group maximum numeric scores are
preserved separately; CVSS vectors are not decoded or classified. Missing
metadata is unknown. Alias-linked records may report different labels.

Trivy's explicit `FixedVersion` strings and matching-package OSV
`affected[].ranges[].events[].fixed` version references are compared as
recorded metadata. OSV ranges must name the same ecosystem/package and
be SEMVER or ECOSYSTEM, not Git ranges. We **do not** test which range
contains a version, infer whether the advisory affects runtime code, or
claim a referenced fix is installable or appropriate. A missing fixed
reference means none was reported, not that no fix exists.

### 5. Review privately, then share only what is appropriate

Text output gives totals and up to ten candidate-first review rows,
ordered by recorded label and then explicit numeric score, not estimated
risk. Use `--json` for the versioned structured report; source positions
are one-based in the original file (Trivy: result and vulnerability;
OSV: source, package and vulnerability). Status and severity totals
cover all imported groups. Detail rows are capped at 2,000 with a
reported omission count; each side's source-position examples are
capped at eight.

By default, no raw target paths, package names, advisory IDs, exact
versions, URLs, scanner environment, advisory descriptions or secret
content is emitted. Counts, labels and source positions can still reveal
internal project information. A private local view may be useful:

```console
python -m coverwhy_security_changes examples/security-changes/osv-before.json examples/security-changes/osv-after.json --show-packages
```

This opt-in attempts to show only bounded printable package identity,
ecosystem, advisory ID, version and fixed-reference tokens (up to
20 per list, with omitted counts in JSON). Suspicious strings, URLs,
path-like values and control/command-bearing fields are withheld.
Arbitrary secrets can still look like ordinary package tokens; do not
treat this as anonymization or share the private view by default.
Original source/result paths and advisory prose are withheld even in
private mode.

No files are created or overwritten by the command. It writes only to
stdout; if saving a report, use a new file rather than redirecting onto
an input file. Output has no active links, network fetches, automatic
remediation or external posting.

## Limits and automation

Inputs must be explicit local regular UTF-8 JSON files (not symbolic
links, devices, URLs, archives or directories), or one piped input.
Each is limited to 16 MiB, up to 512 target/source rows, 10,000
vulnerability records, 30,000 OSV packages, bounded alias/range
collections, depth 128 and a structural delimiter budget. Unsupported
or malformed JSON yields an error or explicitly incomplete record
scope. Exit 0 means the comparison rendered, **not** the scan passed or
a component is secure; exit 2 means an invalid or unsupported input.
There is no security, test, coverage or merge gate.

Python API:

- `parse_report(data, format="auto") -> ScanReport` parses already
  loaded scanner JSON; `read_report(path, format="auto")` applies
  local input and structural safety bounds before parsing.
- `compare_reports(base, candidate, show_packages=False)` returns
  schema-v1 report data. `render_text(report)` formats that result.
  Keep the internal `ScanReport` objects private: they carry the
  source identity strings needed for matching.

Validation uses synthetic fixtures shaped against the official
schemas/producer model above; the initial tests do not execute the
scanner binaries or download live vulnerability databases. Unsupported
outputs include SARIF, CycloneDX, SPDX, other scanner outputs,
Trivy schema versions other than 2, and commit-only vulnerability
matching. This is an advisory comparator, not a replacement for
Trivy, OSV-Scanner or your organization's security review.
