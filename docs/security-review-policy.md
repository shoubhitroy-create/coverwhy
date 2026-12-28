# Review recorded security observations with an explicit local policy

This optional offline layer consumes the normalized findings and exact
scope/alias pairing from [CoverWhy Security Changes](security-changes.md).
It adds two distinct workflows: **review selection based on reported
severity and fixed-version-reference evidence**, and **time-limited local
exceptions matched to exact report identity**. It is not a vulnerability
scanner, a security gate, a risk assessment, a legal conclusion or an
automatic remediation tool.

## Example

From a source checkout using Python 3.9+:

```console
python -m coverwhy_security_policy examples/security-policy/before.json examples/security-policy/after.json
```

Without an explicit comparable-scope attestation, the result is
inconclusive; observations and provisional selection are still visible.
The fictional samples demonstrate a preexisting observation, one
baseline-only observation, three new observations, and different recorded
fixed-version-reference evidence.

If you have actually inspected your saved scans and can confirm
comparable target coverage, scanner settings, filters, database policy
and complete output, you may request the scoped advisory view:

```console
python -m coverwhy_security_policy examples/security-policy/before.json examples/security-policy/after.json --attest-comparable-scope --only-fixable
```

The flag is a caller assertion, not verification by the tool. Known
missing records, unsupported sections, duplicate/missing target scope or
other reported import limitations still make the result inconclusive.
Never attest on the basis of these outputs alone. The tool does not infer
actual scanner coverage or database freshness.

## Review selection

- The default `--observations new` selects only **newly reported**
  candidate groups within recorded comparable scope. `--observations all`
  also considers preexisting groups. Absent observations are never
  described as fixed, and unknown/ambiguous scope remains inconclusive.
- The default severity selection is exact reported HIGH or CRITICAL.
  Use `--severity HIGH` or `--severity CRITICAL` to select explicit
  labels; repeat to select both. If a group contains multiple explicit
  alias-linked labels, a matching selected label is evidence for
  this filter only. Numeric scores are **not** converted to severity
  labels. Unknown labels that prevent a decision are inconclusive,
  not silently excluded as low severity.
- `--only-fixable` means **recorded fixed-version reference present**,
  not verified available remediation. Equivalently use
  `--fix-reference present`; use `not-reported` to review groups
  without a recorded reference, or `any` (default) for either.
  These filters use the existing analyzer's explicit Trivy fixed-version
  strings or exact-package OSV fixed events. The tool does not check
  applicability, versions, availability, installability or safety.

Results remain advisory. With eligible attested scope and classifiable
selected evidence, the report can say there are matching observations
to review, or no unsuppressed matching observations. In all other
cases it says inconclusive. This is never a "secure" or "passed" result.

## Explicit expiring local exceptions

An optional suppression manifest is a local JSON document, not an
external service or a modified scan. An example:

```console
python -m coverwhy_security_policy examples/security-policy/before.json examples/security-policy/after.json --only-fixable --suppressions examples/security-policy/suppressions.json --as-of 2026-12-26 --attest-comparable-scope --json
```

The sample has one active exact-match exception, one expired
exception and one unmatched exception. It retains the expired and
unmatched entries in the review, and does not erase any observed
finding from the underlying comparison.

The strict schema has exactly `schema_version: 1` and `entries`.
Each entry has exactly:

- `scanner`: `trivy` or `osv`.
- `target`: exact scope fields. Trivy uses `artifact_type`, `class`,
  `type`, `target`; OSV uses `source_type`, `source_path`.
- `package`: exact package fields. Trivy uses `ecosystem`, `name`,
  `package_path`, `purl`; OSV uses `ecosystem`, `name`,
  `os_package_name`, `purl`. Use the scanner's reported values;
  the optional path/OS-package/PURL fields must be explicit empty
  strings when absent. For a versioned PURL, give the source value;
  the same frozen analyzer normalization checks its version and
  preserves identity qualifiers.
- `installed_version`: the exact recorded candidate version string.
- `advisory_id`: exact candidate ID or explicitly recorded alias.
- `expires_on`: calendar date YYYY-MM-DD. Active through that date
  inclusive; expired the following day.
- `reason`: required nonblank single-line reason, bounded to 2,048
  characters. Reasons are validated but not retained or output.

The manifest must be supplied together with an explicit
`--as-of YYYY-MM-DD`. No implicit use of the machine clock.
Duplicate exact identities are rejected. A different version,
package instance, target or advisory identity does not match.
Aliases from the baseline alone do not match the candidate.
If two different entries match the same alias group, or a group
has multiple installed versions, the exception is ambiguous and does
not apply. Entries matching multiple candidate groups are also ambiguous.
An expired or unmatched entry never suppresses a candidate. Expiry,
matching and application statuses are reported independently so an
expired unmatched entry is still visible. An eligible active match
only suppresses a **selected review observation**, not raw scanner
findings or other records. Inconclusive scope prevents application,
even with an apparently valid manifest entry.

Example OSV target/package forms:

```json
{
  "source_type": "lockfile", "source_path": "requirements.txt"
}
```

```json
{
  "ecosystem": "PyPI", "name": "example-package",
  "os_package_name": "", "purl": ""
}
```

These exact private identities and reasons may be sensitive. Keep
the manifest local. It is never automatically written or edited.

## Output and safety

Use `--json` for the schema-v1 result. Observation totals and review
counts cover all imported groups, including those beyond the bounded
2,000 detail rows; actionable observations are prioritized in the
limited text/JSON detail view. Manifest status includes all supplied
entries (up to 1,000). Report positions refer to the underlying
scanner's 1-based result/source, package (OSV) and vulnerability
positions. Private paths, package names, advisory IDs, version
strings, raw records, URLs and reasons are never output; even counts
and positions can be sensitive. Review the report before sharing.

The command reads only explicit local saved JSON inputs, or one piped
input. It uses the existing analyzer's bounded report ingestion.
Manifest JSON is limited to 512 KiB and rejects duplicate keys or
unexpected fields. The command creates no files, executes no scanner
or commands from input, and performs no network requests.

Exit 0 means the review rendered, including when observations request
review or are inconclusive. Invalid/unsupported input exits 2. There is
**no default gate** or gate option; do not use this exit code to infer
security or compliance.

API: `Selection(...)`, `parse_suppressions(data)`,
`read_suppressions(path)`, `review_policy(base, candidate, selection,
suppressions, as_of, attest_scope)`, and `render_text(result)`.
The review inputs are normalized internal `ScanReport` objects from
the existing analyzer. The frozen comparator's scope/alias matching
enumerates all groups and verifies the policy observation totals
against its complete aggregate comparison, not its capped details.

Tests use documented-shape synthetic scanner records (not live scanning).
No claims of actual vulnerabilities, actual fix availability, or
real-world program security are made.
