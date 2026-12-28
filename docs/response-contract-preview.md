# Saved JSON response contract behavior (experimental source preview)

Review **actual saved response bodies against explicitly supplied
expectations**. This is distinct from comparing OpenAPI declarations, HTTP
capture status changes, or generic JSON snapshots. It cannot prove an API
works, predict every client, determine a root cause, or infer compatibility
for an entire service.

The preview reads regular local UTF-8 JSON files only. It never sends an HTTP
request, starts an API, scans a repository, discovers responses, evaluates
expressions or references, reads credentials, writes an output file, or
applies a CI gate.

## Try controlled local producer examples

The checked-in examples are serialized responses from a small deterministic
local function in `examples/response-contract/generate.py`. It has no
listener, requests, or network access. These are controlled examples, not
independent production API data or real-world adoption.

```sh
python -m coverwhy_response_contract validate examples/response-contract/contract-base.json examples/response-contract/base.json
python -m coverwhy_response_contract compare examples/response-contract/contract-base.json examples/response-contract/base.json examples/response-contract/candidate.json --select-case account
python -m coverwhy_response_contract compatibility examples/response-contract/contract-base.json examples/response-contract/contract-candidate.json examples/response-contract/base.json --select-case inventory
```

In the account case, the old response has a missing required field and one
undeclared key. The new response has a value outside the declared enum and
a **different** undeclared key. Both have two violations, but their exact
path/rule observations differ. CoverWhy shows two base-only and two
candidate-only violation identities, rather than pretending an unchanged
aggregate count means nothing changed. In a different inventory example, an
observed payload conforms to the original declaration but lacks a newly
required field in the candidate declaration. This is a concrete example to
review, not proof of a backward-incompatible deployed API.

Use `--json` to get the bounded structured diagnostic. Exit 0 means evidence
was reported, including observed violations and inconclusive scope, not
that a response passed a gate. Exit 2 means invalid inputs or output
failure. Closing an output pipe is handled separately.

## Explicit response contract

The supported narrow schema is intentionally not general JSON Schema or
OpenAPI. Declare exact named cases with exact object keys or array indices
and literal expectations. A minimal contract:

```json
{
  "schema": "coverwhy-response-contract-v1",
  "scope": "example-service",
  "cases": [
    {
      "case": "get-account",
      "expected_status": [200],
      "fields": [
        {"path": [], "type": "object", "required": true, "additional_keys": "deny"},
        {"path": ["id"], "type": "integer", "required": true, "minimum": 1},
        {"path": ["name"], "type": "string", "required": true, "nullable": true},
        {"path": ["roles"], "type": "array", "required": false, "max_length": 10},
        {"path": ["roles", 0], "type": "string", "required": false, "enum": ["viewer", "editor"]}
      ]
    }
  ]
}
```

Root fields `schema`, `scope` and `cases` are required. Each case has a
unique nonempty `case` identifier, a `fields` list and optional
`expected_status` list of unique integers 100–599. No URL/header/cookie or
request metadata is accepted. A case must explicitly declare one required
root path `[]`. Each field has a unique array of exact path segments,
a `type` and boolean `required`. Path segments are object-key strings
or nonnegative integral array indices. Every ancestor must be explicitly
declared with matching container type; there are no wildcard paths,
implicit recursion, regular expressions, external references, conditional
or executable constraints.

Supported fields:

- `type`: object, array, string, integer, number, boolean. A JSON number
  is exactly parsed as a bounded Decimal; integer means mathematically
  integral, including a JSON number written as 1.0. Booleans are distinct
  from numbers. No coercion from strings is performed.
- `required`: a missing required field violates the structural
  declaration, whereas a missing optional field is an explicit absence.
- `nullable`: optional boolean defaults to false. A required nullable
  field must still be present. Present null is different from absence and
  is permitted only if explicitly nullable. Conditional descendant fields
  of an absent optional parent or a permitted null are not applicable.
  An invalid-type parent blocks descendant checks and is not treated as
  evidence that separate descendants are missing.
- `additional_keys`: optional explicit `allow` or `deny` for object
  fields only. A deny policy checks observed direct keys against directly
  declared child paths. Undeclared keys under unspecified/allow policy
  are not violations; the tool does not infer completeness. Array
  indices outside selected declared paths are not implicitly validated.
- `enum`: unique nonempty list of scalar boolean, string or numeric
  values of the declared type. Null permission is specified by nullable,
  not enum. Explicit enum values are evaluated without outputting them.
- `minimum`, `maximum`: inclusive exact numerical bounds for number
  or integer fields. No NaN/infinite values. Bounds and enum declarations
  must be logically consistent in the supported subset.
- `min_length`, `max_length`: inclusive nonnegative integer bounds on
  strings (Unicode code points), arrays (items) or objects (member keys).
  Not byte sizes, grapheme counts or a general schema assertion. Non-null
  typed present fields have their applicable constraints evaluated.

Structural checks distinguish required absence, forbidden null,
incompatible type and explicitly disallowed additional keys. Behavioral
expectations refer only to actual saved scalar/bound/status observations.
Missing optional or permitted-null fields do not fail non-null expectations;
invalid or missing required fields block relevant expected-value checks.
An optional explicit HTTP-status allowlist checks only the bundle's saved
status metadata; if it is absent, that expectation is unknown, not a
success. This tool never checks arbitrary headers or credentials.

## Saved response data

Prefer a curated bundle of already saved response bodies:

```json
{
  "schema": "coverwhy-response-cases-v1",
  "scope": "example-service",
  "complete": true,
  "cases": [
    {"case": "get-account", "status": 200, "body": {"id": 4, "name": null, "roles": ["viewer"]}}
  ]
}
```

Both contract and bundle declared scope must match exactly. `complete` is
a caller-supplied assertion, not verified capture completeness. The case
name is explicit; duplicate names or duplicate JSON object keys invalidate
the input. Missing declared cases and observed undeclared cases are
inconclusive and are never counted as validated cases. Unknown/missing
behavioral evidence remains separate from known structural observations.

A single saved JSON body can be checked without creating a bundle using
`--raw-case EXACT_NAME`; when used, the file is treated as the named body,
not as a capture envelope. That is a caller-selected partial scope, without
status metadata. In compare mode both files are interpreted as that same
explicit case. Use `--select-case EXACT_NAME` to focus the report on one
case (other cases are explicitly not assessed). Names used in command
arguments may be visible locally in process lists/history; do not include
secrets in identifiers or send sensitive production captures.

## Before/after and compatibility

`compare CONTRACT BASE HEAD` matches the exact case identifier and exact
body field path, separating absence, null, type incompatibility and explicit
literal expectation failures. It compares observed violation identities
(path, rule, structural/behavioral class, and expected/actual fixed type
where applicable). Different actual invalid values with the same violation
kind are deliberately not equated to distinct faults or echoed. Counts
refer to violation identities, not unique bugs. A missing case on one side
makes its pair inconclusive; it cannot establish a fix or introduction.
A partial capture can still provide observations about common saved cases,
not proof about cases that were not captured.

`compatibility BASE_CONTRACT CANDIDATE_CONTRACT CASES` tests **the same
saved examples** against each exact declared contract scope. It distinguishes
examples observed conforming to both, to only one, observed violations in
both, or incomplete/inconclusive expectations. Structural findings and
applicable behavior checks remain separate. It does not compare all
possible inputs, derive schema compatibility, prove old clients work or
inspect deployed code.

## Privacy, location pointers and limits

Every output contains fixed status/rule/type words, counts, and
comparison-local numbered case/path slots. It never prints actual values,
raw JSON keys, paths, case names, scope names, HTTP headers/status values,
or error source excerpts. A one-based contract field ordinal points to the
corresponding entry in the original declared field list; unexpected-key
rows point to the parent's declared field, so the developer can inspect
that local object privately. These ordinals are declaration locations, not
line numbers. Path slots are local to a case/report and are not persistent
identifiers. Exact observed type and violation categories are evidence that
can still leak details; review privately before sharing. This is not an
anonymity guarantee.

The 4 MiB per-file, 40 nesting-depth, 200,000 JSON node, 200 case, 10,000
declared field, 16 path-segment, 64-digit/exponent-bounded number and bounded
string limits avoid interpreting unbounded structures. Each JSON report
retains at most 250 case rows and 250 violation rows, with totals and
omitted counts; text displays fewer details. Resource bounds may reject
otherwise valid JSON. Unsupported schemas/fields and ambiguous or malformed
input fail closed; untrusted paths, values and errors are not printed.

Validation includes the deterministic local producer, actual standalone CLI
subprocesses, cross-Python tests, exact Decimal counterexamples, hostile
input and privacy canaries. No deployed API, network call, general JSON
Schema engine or production producer was used or certified.
