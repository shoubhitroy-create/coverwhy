# Experimental configuration contract drift review

CoverWhy can compare a **maintainer-supplied explicit configuration
contract** against a saved example template or inventory, and review
changes between two declared contracts. It is not source-code analysis,
dotenv-to-dotenv key comparison, a secret scanner, an application
configuration loader, a live environment inspector, or a test of how an
application actually resolves configuration.

## Try the synthetic examples

Run from a source checkout with Python 3.9+:

```sh
python -m coverwhy_config_contract check examples/config-contract/contract-before.json examples/config-contract/template.env.example
python -m coverwhy_config_contract check examples/config-contract/contract-before.json examples/config-contract/inventory.json --format inventory
python -m coverwhy_config_contract evolve examples/config-contract/contract-before.json examples/config-contract/contract-after.json --exceptions examples/config-contract/review-exceptions.json --json
```

The first saved example lacks a required password **key** (no secret is
needed), includes an undeclared key, declares two colliding names for the
same alias group, and has a non-sensitive example port inconsistent with
the explicit default. These are separately reported observations. The
contract evolution then reports a new required key, changed default,
optional-to-required change, removed key and alias/allowed-value changes.
It annotates but does not hide a review exception.

A minimized synthetic regression inspired by a publicly reported
example/default mismatch is covered in tests: an explicit safe contract
declares `ENGINE_DIARIZER_BACKEND` default `native`, while a saved
template pins it to `pyannote`. Both are allowed literal values, yet they
differ from the *declared default*. The diagnostic distinguishes that
from a missing required key, undeclared template key and deprecated shim.
It does not inspect a project's current code or claim an undeclared key
is actually dead, and neither enum value nor key name is rendered.

## Contract schema

Supply a UTF-8 JSON document with exactly the root fields

```json
{
  "schema": "coverwhy-config-contract-v1",
  "scope": "example-service",
  "keys": [
    {"key": "PORT", "required": true, "sensitive": false, "type": "integer", "default": "8000"},
    {"key": "MODE", "required": false, "sensitive": false, "allowed_values": ["dev", "prod"], "default": "dev"},
    {"key": "PASSWORD", "required": true, "nonempty": true},
    {"key": "OLD_MODE", "required": false, "deprecated": true, "replacement": "MODE"}
  ]
}
```

This is a CoverWhy-specific declaration, not a parsed application config
schema. Required fields per key are `key` (ASCII environment-key
identifier) and `required` (boolean). Additional supported fields:

- `sensitive`: boolean, **defaults to true**. A contract author must
  explicitly opt out only for safe, non-secret configuration examples.
  `default` and `allowed_values` are refused for sensitive/unclassified
  keys. Both use literal strings, not numbers, booleans or null.
- `deprecated`: boolean (default false); optional `replacement` names
  another declared canonical key, only for deprecated keys. Cycles,
  self-references and missing replacement targets are invalid.
- `aliases`: explicit list of alternate key names. They must not overlap
  another key or alias group. Alias-only presence is reported distinctly
  (including required alias-only cases), not treated as proof of runtime
  precedence. Multiple present aliases/canonical names are ambiguous,
  regardless of value equality; no value check is performed for them.
- `type`: the literal lexical syntax, one of `string` (default),
  `integer`, `decimal`, `boolean`. Integers and decimals use bounded
  base-ten syntax without leading plus, leading zeros, exponent or units;
  booleans are exactly `true` or `false`. The tool does not coerce strings
  or guess application runtime types.
- `nonempty`: boolean (default false), means length greater than zero,
  not trim-based or semantic validation.
- `allowed_values`: optional nonempty unique list of explicitly permitted
  non-sensitive strings. Ordering does not matter; exact equality does.
- `default`: optional exact explicitly declared non-sensitive literal
  string (including empty if permitted). No field means not declared.
  A documented example can legitimately differ from a default; the
  tool reports difference, not a defect or failed gate.

Contract defaults and allowed lists themselves must satisfy the declared
literal constraints. Unsupported fields, duplicates and ambiguous identities
are rejected instead of guessed.

## Supported saved examples

**Do not give CoverWhy your active secret-bearing .env or runtime
configuration.** Use a curated synthetic or checked-in example. There are
two input forms:

- Default `dotenv`: one simple `KEY=value` assignment per line, optionally
  `export KEY=value`. Blank/comment lines, CRLF, clearly quoted literal
  single-line strings and whitespace-separated inline comments are accepted.
  Unquoted shell metacharacters, duplicate keys, escape sequences,
  backticks, command substitution, multiline syntax and unsupported
  interpolation are rejected. Simple substitutions such as `${OTHER}`
  or `$OTHER` are recognized as **nonliteral/unknown**, never expanded.
  A value beginning with a hash after the equals sign is ambiguous across
  readers and is not claimed to be empty. No dotenv loader, shell,
  subprocess, environment read or code execution is involved.
- `--format inventory`: explicit JSON inventory
  `{"schema":"coverwhy-config-inventory-v1","scope":"example-service","keys":[{"key":"PORT","literal":true,"value":"8000"},{"key":"PASSWORD"}]}`.
  A value requires `literal:true`; otherwise the key is presence evidence
  only. Inventory scope must exactly match the contract. There is no
  workspace walk or automatic code discovery.

Presence of a declared sensitive key may be checked; its actual content,
default equality, allowed value, nonempty and type are **unknown**. Even
explicitly non-sensitive literals are never echoed. The parser does not
retain template values for unknown or sensitive keys in the inventory.
The report cannot prove that a template's values are used at runtime or
that a missing/undeclared key is wrong in the application.

Select `--key NAME` (repeatable; aliases mapped only in check mode) to
focus on one or more locally known keys. Names remain absent from the
output. Avoid sensitive names/values in command arguments, since local
shell history or process listings can expose them independently.

## Review before/after declarations

`evolve BEFORE AFTER` compares exact canonical keys only when the
caller-declared scope strings match. It reports added required/optional,
removed, required/deprecated/alias/replacement changes, sensitivity/type/
nonempty changes and non-sensitive default/allowed-value evidence changes.
No automatic rename, value coercion, or actual application behavior is
inferred. If sensitivity changes and one side supplies safe literal
evidence, comparison is unknown. Equal declared scope is not independently
verified deployment scope.

Optional `--exceptions FILE` accepts an explicit local JSON annotation
document:

```json
{
  "schema": "coverwhy-config-review-exceptions-v1",
  "scope": "example-service",
  "exceptions": [
    {"key": "PORT", "change": "default_changed", "reason": "Intentional example change"}
  ]
}
```

Exact canonical key, exact supported change code and nonempty reason are
required. The reason is discarded after validation and never printed.
An annotation only labels a still-visible change; it never suppresses a
warning, approves a release, or changes an exit code. Unmatched annotations
are counted. A mismatched annotation scope returns inconclusive rather than
silently applying exceptions.

## Privacy, outputs and limits

Every report has a fixed vocabulary, count totals and comparison-local
numbered slots; no key names, alias names, literal values, scope strings,
file paths or exception reasons appear. A slot is not a persistent
identifier. Counts and type/equality outcomes can still reveal some
information; preview privately, do not assume anonymity. Files are read
locally and never written by the module.

Use `--json` for bounded JSON. Exit 0 means a diagnostic was emitted
(including differences and inconclusive scope), not a passed CI gate.
Exit 2 means arguments, file, schema or output failure. A closed output
pipe is handled without a shutdown traceback. Bounds include 4 MiB per
input, 10,000 keys/aliases, 30,000 template lines, limited values and JSON
structure, and 250 retained JSON rows (20 shown in text), with omitted
row counts. Raw source input is not reproduced in errors.

Validation uses synthetic explicit declarations and examples, standalone
CLI tests, hostile syntax/bounds/privacy tests, and cross-Python execution.
It does not certify compatibility with any particular dotenv parser,
real application configuration system, or current code defaults.
