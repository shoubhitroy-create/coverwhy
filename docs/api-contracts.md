# Identify possible breaking changes in API contracts (experimental)

Your API tests can all pass while a change to the documented HTTP contract
requires existing clients to change. CoverWhy can compare two **saved OpenAPI
3.0 or 3.1 JSON documents** locally and point out differences worth reviewing.
It does not run a server or inspect deployed behavior.

From a source checkout:

```console
python -m coverwhy_api base.json candidate.json
python -m coverwhy_api base.json candidate.json --json
python -m coverwhy_api base.json candidate.json --show-identifiers
```

The first file is the older contract. A breaking *candidate* is a possible
compatibility risk with an observable declaration behind it, not an established
production break. An additive observation describes a limited direction of a
documented change, not a guarantee of backwards compatibility. Inconclusive
means semantic support or available evidence was insufficient; a report with
zero findings cannot certify compatibility. Exit status 0 means only that the
comparison ran; invalid input produces exit status 2. Never use the default
exit status as a compatibility or merge gate.

## What the analyzer compares

- Documented HTTP path keys and methods. Equivalent templated path keys with
  renamed placeholders are inconclusive rather than asserted to be a deletion
  and an unrelated addition.
- Root and effective operation server/security scope declarations, and root
  security scheme changes: review them manually.
- Path-level and operation-level parameters, using explicit location/name
  identity and documented overrides (header names are case-insensitive).
- Required input parameters, request bodies and named object properties;
  media types, explicit scalar/object/array types, primitive enum values and
  OpenAPI 3.1 primitive `const`.
- Response status keys, media types, direct simple schemas and field
  guarantees. Removing a formerly required response field may weaken its
  documented guarantees; making a request field required may restrict
  previously accepted requests. These directions differ. A new response enum
  value or type can be a risk for a client even when the analogous input
  change is additive. Default/range response fallback or wildcard media types
  are inconclusive when removal may still be covered.

For example, changing a JSON request schema from
`{"type":"object","properties":{"name":{"type":"string"}}}`
to one that additionally requires `name` yields a breaking candidate for the
new requirement. Adding an enum value to a response can also be a breaking
candidate. Nested arrays and objects with simple explicit types are supported.

## Scope and limitations

This is not a full validator or a JSON Schema satisfiability checker. It
interprets only simple, directly declared constraints. The analyzer resolves
local component JSON Pointers for schemas, parameters, request bodies,
responses and path items, including pointer escapes. Missing, malformed,
external, unsupported, recursive, overly deep or meaningfully siblinged
references do not trigger file reads or network access; the relevant
comparison is inconclusive. Custom schema dialects, allOf/anyOf/oneOf,
readOnly/writeOnly directional fields, regex/format/numeric constraints,
schema-valued additionalProperties and compound enum values are deliberately
outside the interpreted subset. Webhooks, callbacks, response headers and
parameter content/serialization changes require manual review. Deprecation and sunset changes are review observations, not evaluated lifecycle policy. Authentication,
content negotiation, server implementation, custom client handling, generated
client behavior and relative server URL resolution are not validated.

Export plain UTF-8 JSON (not YAML) from the tool that creates your API
contract. Select two regular local files explicitly. No discovery, external
references, network fetches, execution, symlink following at the final file
component, or output-file option. Each input is bounded by 4 MiB, 100,000
JSON nodes, depth 64 and 1,024 entries in any container. Component resolution
and schema traversal have depth limits; comparison work and retained findings
are also bounded. A truncated report says so. Duplicate JSON keys and
non-finite numbers are rejected.

## Share safely

Default text and versioned JSON identify locations with anonymous,
report-local operation and location slots. Use `--show-identifiers` only if
you want explicit paths, method names, field names and other contract
locations printed. Raw descriptions, examples, enum values, credentials,
server URLs, input paths and other raw contract content are not printed.
Review a report before sharing even with anonymous slots: findings and counts
can still reveal information about the API.

Other full-featured API compatibility tools may cover more schema keywords and
client scenarios. This command is a local diagnostic complement, not a
replacement for contract tests or an exhaustive API-diff tool.

Try the real producer-generated synthetic contracts in
[`examples/api-contracts`](../examples/api-contracts/README.md) without installing
FastAPI or running a server.
