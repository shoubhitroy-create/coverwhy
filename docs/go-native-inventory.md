# Independently selected Go block inventory check (source-only preview)

A Go coverprofile has a header and block records, but no end-of-report marker
or expected block/file count. A syntactically valid prefix can accurately
show 100% of its **observed** statements after a trailing uncovered row or
whole file disappeared. The ordinary CoverWhy report-only percentage remains
correct about what the selected file contains; it cannot prove capture
completeness. `--strict-scope` compares file/profile lists, not the native
block universe inside a file. A strict policy `expected_reports` count
establishes file inventory, not completeness of a selected profile. With an
independently captured full baseline of unchanged source, strict policy can
withhold changed/missing measured identities; if both baseline and current
reports omit the same evidence, this protection cannot discover omitted
blocks. Raw semantic replay can verify internal consistency of those selected
report bytes, not native instrumentation completeness or freshness.

The optional `python -m coverwhy_go_inventory` local preview compares exact
native raw block identities against a trusted reference profile known
independently to belong to the **same tested source revision, native producer,
instrumentation configuration, path convention and intended scope**. Capture
and retain it independently before inspecting candidate bytes. Do not
substitute a historical profile from a different revision or test selection
that changes the instrumentation universe. The tool does not infer native
Go AST/block layout, run tests, invoke Git or a native compiler or validate a
caller-declared source commit against report content. It is source-only,
not part of the existing published CLI or an automatic policy condition.

The trusted operator retains the exact reference manifest SHA-256 separately.
It binds the selected expected tested commit and the raw independent reference
coverprofile SHA-256, and has exactly these fields:

```json
{"schema":"coverwhy-go-block-reference-v1","tested_commit":"<full lowercase commit>","reference_sha256":"<raw reference file SHA256>"}
```

```sh
python -m coverwhy_go_inventory \
  --reference-manifest expected-native.json --expect-manifest-sha256 "$TRUSTED_MANIFEST_PIN" \
  --reference trusted-reference.out --candidate candidate.out \
  --expect-candidate-sha256 "$RETAINED_CANDIDATE_PIN" \
  --expect-tested-commit "$EXPECTED_TESTED_COMMIT"
```

Use independently retained expected pins from the trusted operator's workflow,
not digests newly calculated from a potentially changed reference or report.
The candidate pin selects the exact byte file subsequently intended for policy
analysis; it does not authenticate execution. The manifest binds the expected
source commitment to its selected reference bytes, but this is still an
operator assertion, not source provenance. If a trusted complete comparable
reference is unavailable, do not invoke this as proof of completeness.

The checker reuses the existing native Go profile parser, normalizes exactly
identical native duplicate block identities as that parser does, and compares
raw case-sensitive report file paths, each native line/column range, exact
statement count and coverage mode. Hit-counter changes do not affect
inventory membership. Missing/extra blocks or files, inconsistent statement
counts or mode change fail closed; valid profile differences are reported as
counts without printing paths/source text. Invalid/unusable JSON, malformed
reports, mismatched pins/selected commit or repeated arguments return 2 and
no receipt. A valid mismatch returns 1 with receipt; exact selected inventory
equality returns 0. Do not treat an inventory match as a passing coverage/test
gate. Run the existing policy separately against the same pinned candidate
bytes, preserve actual native job exit, and ensure the verification and policy
select the same file. No atomic delivery or file immutability is assumed.

**Limits:** even if the selected reference is itself accidentally incomplete,
matching it returns a match, not general native completeness. Duplicate
identical block rows do not count as extra blocks, and a duplicate cannot
replace a missing identity. The exact comparison is deliberately narrow;
legitimate different report scope/mode or instrumentation changes require a
new independently trusted comparable reference. The result always records
`native_profile_completeness_proven:false`,
`report_to_commit_provenance_verified:false`,
`native_execution_verified:false`, `remote_freshness_verified:false`.
It adds no live authentication, publisher authorization, source execution,
provider requests or otherwise speculative Go instrumentation guarantees.
