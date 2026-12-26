# Documentation evidence regression review (experimental)

Three local workflows inspect explicitly saved documentation-related
evidence without visiting links, crawling files or running documented
commands. Compare observations, not content or live systems. An absent
or incomplete check is not a successful result.

This is a **source-checkout preview**, not an installed release command.
Run the actual example workflows:

```sh
python -m coverwhy_doc_evidence links examples/doc-evidence/links-before.json examples/doc-evidence/links-after.json --confirm-comparable
python -m coverwhy_doc_evidence inventory examples/doc-evidence/documentation.json examples/doc-evidence/implementation-after.json --previous-implementation examples/doc-evidence/implementation-before.json
python -m coverwhy_doc_evidence examples examples/doc-evidence/snippets.json examples/doc-evidence/example-results-after.json --previous-results examples/doc-evidence/example-results-before.json --confirm-comparable --json
```

The examples use a controlled, synthetic documentation set. Actual local
HTML anchor/file checks on explicitly constructed temporary fixture files
are recorded in the first pair. HTTP statuses and redirect destinations
are synthetic; no requests were made. The interface inventory is generated
from explicit Python argparse declarations created by a fixture script,
not by invoking an external command's help. Snippet fingerprints are
derived from literal synthetic snippet text, but the recorded validation
outcomes are synthetic; no snippet was run. None is independent adoption
or evidence that a real website/application behaves this way.

## 1. Compare saved link observations

The normalized format is **CoverWhy-specific**. It is not native Lychee,
linkchecker, SARIF or arbitrary JSON. Lychee's official
[CLI flags](https://lychee.cli.rs/guides/cli/) describe JSON output,
custom accepted statuses, filtering and selectable fragment checks;
the [official repository issue with a JSON example](https://github.com/lycheeverse/lychee/issues/1637)
illustrates why an error-only report can be insufficient: a historical
report records successful counts but an empty success-map. An error
disappearing from such output need not mean a successful replacement
check. Native checker version/dialect and full per-link success,
configuration and fragment evidence have not been verified here. No
Lychee binary was available. Do not feed its raw JSON to this preview or
infer successful observations from absent rows. Prepare this strict
normalized interchange yourself from complete saved evidence, explicitly
marking unknown/unavailable checks and partial scope. No adapter or
crawler is provided.

Example input:

```json
{
  "schema": "coverwhy-doc-links-v1",
  "scope": "handbook",
  "producer": {
    "name": "your-saved-checker",
    "version": "1.2.3",
    "configuration": "explicit-config-and-selection-identifier"
  },
  "complete": true,
  "links": [
    {
      "document": "docs/start.md",
      "target": "https://example.test/start",
      "kind": "http",
      "observation": "http_response",
      "http_status": 200,
      "fragment": "not_applicable",
      "redirect": {"hops": 0},
      "line": 12,
      "column": 3
    },
    {
      "document": "docs/start.md",
      "target": "guide.html#install",
      "kind": "local",
      "observation": "local_file_present",
      "fragment": "missing",
      "line": 15
    }
  ]
}
```

The root keys and per-row required keys must match this schema; optional
row fields are exactly `http_status`, `redirect`, `line` and `column`.
The scope, producer name/version/configuration and `complete` flag are
caller declarations about the selected saved checks, not independent
verification. A complete export can contain unknown or failed checks.
Use a stable literal scope and configuration identifier, not raw settings,
secrets, headers, private tokens or shell commands. No URL normalization
or file lookup is performed. Identity is exact (document, target);
duplicate identities are rejected instead of guessing how repeated
occurrences should match. Preserve the producer's actual scope. If
several rows refer to a single occurrence identity, consolidate them
only when you have explicit evidence rather than selecting a favorable
result. Changing a target/document identity is an observation leaving
or entering the report, not automatically a repaired or newly broken link.

- `kind`: `http` or `local`.
- `observation`: `http_response`, `local_file_present`, `local_file_missing`,
  `timeout`, `blocked`, `network_error`, `excluded`, `unsupported`,
  `not_checked`, `redirect_loop`, or `unknown`.
  HTTP responses require recorded status 100–599 and HTTP kind; local
  file evidence requires local kind. Redirect-loop evidence is HTTP only.
- `fragment`: `present`, `missing`, `unknown`, `not_applicable`.
  Explicit present/missing requires a recorded reachable parent (2xx HTTP
  or local file present). Use unknown when the fragment was not checked,
  not not-applicable. The literal target is opaque; the analyzer doesn't
  infer whether it contains a fragment.
- `redirect` (optional): explicit recorded HTTP response redirect evidence.
  `{"hops":0}` denotes documented zero hops. Positive hops (1–100) require
  `final_target`, an exact recorded private string. Absence of the entire
  redirect record is unknown, not zero. Compare only observed pairs; a
  changed hop count or destination does not identify why it changed.
- `line` and `column`: optional recorded positive integers, column
  requires line. No source document text is read or opened.

HTTP 404/410, explicit missing local file and explicit missing fragment
are *broken-evidence observations at check time*, not a declaration of
permanent failure. HTTP 401/403/407/429/451 indicate access/rate restrictions,
5xx server responses and other non-2xx responses remain unconfirmed.
Timeouts, blocked, network error, excluded/unsupported/unchecked,
redirect loops and unknown fragment checks are not counted as either
reachable or broken. A recorded 2xx or local-present observation is
reachable only when the explicit fragment field is present/not-applicable.

The exact matched reachable → broken count is described as a possible
regression only if both scopes and producer/configuration declarations
match, both inputs declare completion, and you explicitly supply
`--confirm-comparable`. Otherwise, matching scope allows descriptive
transitions only; scope mismatch disallows pairing. Prior broken on
both snapshots is separate, as are candidate-only broken observations,
broken after an unknown baseline, and previously broken observations
that no longer appear (an evidence gap, not a resolved failure). Broken → reachable is a later observation, not
proof the underlying problem is fixed.

**Synthetic demo:** 3 previously reachable exact identities have new
broken evidence (one synthetic 404, one actual controlled missing HTML
anchor and one actual controlled missing local file); one broken
identity is preexisting, one baseline-only broken is absent rather
than fixed, one candidate-only broken has no matched prior evidence,
one candidate broken has timeout baseline, and one 429 remains unknown.
An explicitly recorded redirect pair changes; another loses redirect
detail and is correctly unknown. Lines/columns and anonymous document
slots refer to saved rows; URLs/destinations are never printed.

## 2. Documentation/interface inventory and version-pin drift

Provide two independently prepared, explicit inventories. This is not
source code, `--help` output, shell snippets, API requests, markdown, or
a real behavior/compatibility test.

```json
{
  "schema": "coverwhy-doc-interface-v1",
  "role": "documentation",
  "scope": "tool-cli",
  "complete": true,
  "entries": [
    {"kind":"command","command":["tool","compare"]},
    {"kind":"option","command":["tool","compare"],"token":"--json"},
    {"kind":"example","command":["tool","compare"],"token":"quickstart"}
  ],
  "pins": [
    {"name":"tool-version","value":"0.7.0"}
  ]
}
```

Use `role: "implementation"` for an explicit saved implementation/help
inventory. Exact command identity is an array of 1–16 simple command
tokens (ASCII letters/digits then letters/digits/dot/underscore/plus/hyphen,
each ≤64). Option entries have literal `--name` or one-character short
option spelling; example entries have an explicit private example ID.
Command entries must not contain token. Options/examples are tied to the
whole command identity. In a declared complete inventory, each child's
owning command must appear. Duplicates are refused. Alias semantics,
parameter types, arguments, execution, and help text are not inferred.

The `pins` array contains exact named version/pin declarations (e.g.
an installation instruction's named release pin). Compare values only
for the same explicit names; a textual mismatch is evidence to review,
not a semver downgrade or proof of bad installation. A missing declaration
is a separate observation. Values and names are not printed.

For the same scope, report matched, documentation-only and
implementation-only entries, per kind, and equal/different/one-side-only
pins. Partial declared inventories retain observations, not stronger
absence claims. Scope mismatch disables comparison. Optional
`--previous-implementation` shows previously listed but currently absent
entries and pin changes, independent of the docs-vs-current comparison.
A historical record disappearing is not proof that a command no longer
works. No source/help is run to decide.

**Synthetic demo:** one documented command and option no longer listed in
the current saved implementation inventory, one newly listed command and
option absent from the saved docs, one documented-only example ID, and
one named release pin mismatch. The earlier implementation listed the
two still-documented identities; no behavior changes are asserted.

## 3. Declared documentation examples vs saved validation outcomes

Supply explicit snippet declarations and saved results separately. They
are joined only by exact private snippet ID and caller-provided SHA-256
fingerprint (64 lowercase hex digits). A result on different snippet
content/version is stale, not a current pass or fail; the fingerprint
declaration is not cryptographic authentication or inspection of actual
documentation contents.

```json
{
  "schema": "coverwhy-doc-snippets-v1",
  "scope": "handbook",
  "complete": true,
  "snippets": [
    {
      "id":"quickstart",
      "fingerprint":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "required":true
    }
  ]
}
```

Saved result format:

```json
{
  "schema": "coverwhy-doc-snippet-results-v1",
  "scope": "handbook",
  "producer": {"name":"example-validator","version":"1","configuration":"local-fixtures"},
  "complete": true,
  "results": [
    {
      "id":"quickstart",
      "fingerprint":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "outcome":"passed"
    }
  ]
}
```

Supported recorded outcomes: passed, failed, skipped, timeout,
not_run, unknown. The example above uses a deliberately synthetic hash
placeholder; a real caller must supply the fingerprint of the intended
snippet version. Missing result, mismatched fingerprint, undeclared
result and nonexecuted/unknown outcomes stay visible separately from
failed and passed evidence. Required and optional snippets have separate
counts; neither creates an automatic gate. Duplicate IDs are rejected.
Scope mismatch disables association. A prior saved result via
`--previous-results` may show passed → failed for the same declared
fingerprint; the candidate regression count requires completed matching
scope/producer/configuration and explicit `--confirm-comparable`.

**Synthetic demo:** one current recorded fail after a recorded pass with
the same fingerprint, one matching pass, one stale pass (not counted as
pass), one missing declared result, one skipped, one timed out and
one undeclared result. No examples were executed by CoverWhy.

## Privacy, readiness, bounds

All reports are advisory. `review_observations_present` means selected
recorded observations should be reviewed; `evidence_incomplete` means
important evidence is missing/unknown without another review observation;
`selected_observations_only` is neither a passing check nor deployment
approval. The separate evidence-incomplete flag is retained even when
review observations exist. No automatic failure gate. Exit 0 means an
advisory result was produced; exit 2 means invalid/unsupported input or
ordinary output failure. JSON errors are curated and inconclusive.

Outputs only fixed enums/labels, counts, input-array record ordinals, and
explicit location/HTTP-status/hop numbers. Document slots are local to
the pair, not persistent identities or anonymization. No source document,
URL, redirect destination, command, option name, version/pin text,
snippet ID/fingerprint, raw error, or producer/configuration label is
emitted, including in errors. Review counts privately before sharing.
The module stores private identities internally for exact matching, but
only its output dictionaries are intended for return/serialization.

Explicit regular UTF-8 JSON files only (optional BOM, no URL/device/link
input or recursive discovery). Capped at 4 MiB per input, depth 16,
350,000 structural tokens and 20,000 records per array (all limits apply);
at most three input files per invocation. Duplicate object keys and
identities are rejected. Unknown fields, floats, malformed UTF-8 and
unsupported values fail closed. Individual private identifiers bounded
to 2,048 characters (smaller caps on configuration/name/command/option
fields), and output retains at most 250 deterministic detail rows with
exact omitted-count metadata. Current broken/failed observations are
prioritized over scope-only detail rows. No user input is executed,
mutated or fetched. Ordinary read/output errors are reported without
leaking paths.

Tests use controlled local fixtures, adversarial schemas/duplicate identities,
uncertain outcomes, output limits, privacy canaries and actual standalone
CLI calls; they do not certify external checker dialects, live URL reachability,
documentation correctness, application CLI/help semantics, or actual
snippet test execution.
