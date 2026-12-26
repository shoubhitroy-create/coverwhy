# Snapshot and configuration regressions

These offline commands help diagnose two frequently confusing situations:
a saved JSON response or build artifact changed, or a dotenv template gained
or lost required assignment keys. They compare the two explicitly selected
files without running your application, reading your process environment or
scanning your repository.

## JSON snapshot comparison

    python -m coverwhy_snapshots json base.json candidate.json

The JSON comparison ignores object key order and compares decimal numbers
exactly (for example, 1 and 1.0 have the same numerical value, but true and 1
have different types). It reports additions/removals of object keys or array
positions, type changes and scalar value changes separately. Arrays are
positional: inserting an element can change the apparent values of later
positions. Moved elements are not matched heuristically. An added/removed
subtree or changed type counts once at the boundary, not once per descendant.
These are observations of shape and value, not validation against a schema
contract or claims of a broken deployment.

Example baseline:

    {"request_id":"first","result":{"passed":3},"flags":[true,false]}

Example candidate:

    {"request_id":"second","result":{"passed":4,"skipped":1},"flags":[true,false]}

This reports one key addition and two scalar value changes, including the
volatile request ID. To explicitly ignore a volatile scalar:

    python -m coverwhy_snapshots json base.json candidate.json --mask /request_id

Literal JSON pointers use ~0 to identify a literal tilde and ~1 for a slash
inside an object key. The asterisk is a literal key character, not a wildcard.
Arrays use canonical zero-based decimal indexes. Specify --mask more than once
to mask multiple scalars. The root, duplicate pointers and overlapping pointers
are rejected. A mask applies only if both documents have that scalar at an
identical-type path through the same kinds of ancestor containers. Missing
targets, type changes, changed ancestor container types and compound targets
are not silently masked. They appear as explicit mask-scope results; their
changes remain in the normal comparison. Changed versus unchanged masked
scalar counts are retained. No values are printed, even in an opt-in view.

## Dotenv key inventory comparison

    python -m coverwhy_snapshots dotenv baseline.env candidate.env

This compares assigned key sets, including shared, new and missing keys.
It does not compare value changes. Keys are exact and case-sensitive; source
line numbers refer to the physical line where an assignment begins.

The supported subset includes blank lines, comments, KEY=VALUE, optional
leading export and whitespace around assignments, unquoted literal values and
single- or double-quoted values with escaped delimiters and multiline content.
Quoted multiline bodies do not introduce keys. Dotenv values are never
expanded. Dollar signs, command-looking strings and environment references
are not evaluated. Comments after unquoted values begin only at the start of
the value or after whitespace. Duplicate keys, unterminated quotes, unsupported
key syntax, assignment-less lines, concatenated quoted chunks, unquoted
embedded quotes and backslash continuations are rejected in this conservative
grammar. It is not a shell or a universal dotenv interpreter.

## Privacy and advisory comparisons

Both commands support --json and optional --max-structural-changes N.
For example:

    python -m coverwhy_snapshots json base.json candidate.json --max-structural-changes 0
    python -m coverwhy_snapshots dotenv baseline.env candidate.env --max-structural-changes 0

The budget counts structural observations, not scalar value changes. Dotenv
structural changes are new and missing keys. In JSON mode, a missing or
unapplied requested mask makes the budget inconclusive. This is advisory:
successful comparisons exit 0 even when the budget is exceeded. Invalid or
unreadable inputs exit 2 without partial results. Do not use this exit code
as an automated gate.

For private triage, --show-paths in JSON mode includes exact, escaped JSON
pointers and --show-keys in dotenv mode includes exact key identifiers.
These may contain sensitive text and are untrusted. The default view uses
deterministic comparison-local aliases. Neither mode outputs raw values,
filenames or external references. Detail rows are capped at 1,000; exact
aggregate counts and the number of omitted detail rows remain available.
Excessively long opt-in pointers are withheld with an explicit omission count.

Inputs are explicit local UTF-8 regular files, not directories, URLs, devices,
archives or symbolic links. One input may be redirected stdin. Limits:
8 MiB per input, 64 JSON levels, 200,000 JSON values/containers, 1,024 characters
per key, bounded exact finite number literals (256 characters and exponent
magnitude at most 10,000), 256 mask pointers up to 4,096 characters, 100,000
dotenv lines and 50,000 dotenv assignments. Duplicate JSON object keys and
unpaired Unicode surrogates are rejected.

Verification covers generated dataclass/API-style snapshots, deployment
template literals, reordered object keys, exact 53-bit-plus integers, masked
scope changes, shifted arrays, malformed/hostile inputs, and CLI output
privacy. These comparisons do not claim universal dotenv parser compatibility.
