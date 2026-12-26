# What changed in localization resources?

Compare explicitly saved JSON locale resources before merging a software
change. This local diagnostic finds missing/extra/empty keys, altered tree
shapes, mismatched simple placeholder contracts, incomplete caller-declared
plural category sets, and exact text matches against a deliberately supplied
fallback reference. It does not create or assess translations, scan source
code, follow imports, load an i18n engine, evaluate ICU/CLDR rules, or
predict runtime localization behavior.

## First results

```console
python -m coverwhy_i18n_changes check examples/i18n/en-after.json --source-label en --scope ui --target fr examples/i18n/fr-after.json --plural-spec examples/i18n/plural-spec.json --json
python -m coverwhy_i18n_changes changes examples/i18n/en-before.json examples/i18n/en-after.json --source-label en --scope ui --before-target fr examples/i18n/fr-before.json --after-target fr examples/i18n/fr-after.json --plural-spec examples/i18n/plural-spec.json
```

You can repeat `--target LABEL FILE` or before/after target arguments for
multiple locale files. Source, target and scope labels are supplied by the
caller; use non-sensitive labels because those explicit labels are shared
in the output (language labels are lower-cased for matching). The tool
doesn't establish that a purported locale file belongs to that language,
product, resource namespace or release.

The included examples are synthetic saved JSON resources to demonstrate
the supported shape; they were not produced by a localization service or
validated for linguistic adequacy. The plural expectations are an
illustrative user-declared contract, not a claim about French or English
plural rules.

## Key inventory and before/after completeness

Inputs are JSON objects whose values are strings or more nested objects.
Arrays, nulls, booleans/numbers and other resource shapes are unsupported.
Paths are exact arrays of object keys: `["menu.title"]` differs from
`["menu","title"]`. Key order does not define identity. Duplicate object
keys are rejected instead of silently keeping the last one. A string/object
conflict is a different structural problem from missing keys: descendants
under a conflict are not double-counted as missing/extra.

The source is the explicit inventory reference. Missing means no matching
target key; empty means a recorded blank/whitespace-only target under a
source key; extra means a target key not in this source. Source blank
strings are reported separately. None of these observations establishes
translation quality or user-visible omission.

Changes compares only target labels given in both snapshots and separates
new/removed source keys from transitions on shared source keys. A newly
introduced source key with no translation is **new source-scope missing**,
not a regression of an existing translation. Newly/previously supplied
locale files are separate scope observations, not all their keys suddenly
missing or fixed. String/object type changes are reported between versions
even if source and target both changed consistently. No matching namespace
or runtime scope is inferred from filenames.

## Explicit placeholder grammar

The default `--placeholders both` recognizes the following small
contract; use `named` or `printf` to restrict it explicitly.

- Named: literal `{name}` where name is an ASCII identifier. Names and
  multiplicity must match; order may change.
- Printf: simple `%s`, `%d`, `%i`, `%f`, `%u`, `%x`, `%X`, `%o`,
  `%c`; sequential arguments have ordered positions, or explicit
  contiguous positions such as `%2$d %1$s` can reorder them. Types and
  occurrence counts must match at each position. `%%` is a literal percent
  for this printf-enabled grammar. Mixed sequential/positional modes or
  incompatible types at one position are inconclusive.

Widths, precision/modifiers, mapping syntax, complex or nested ICU braces,
i18next double braces, ambiguous apostrophe/backslash/template escaping,
mixed placeholder families in a string, unmatched braces, ambiguous
percent text, and unsupported tokens are **inconclusive**, not a successful
comparison from partial regex matches. Missing/blank strings are
not compared. A matched result means only these explicitly parsed
contracts match, not that another engine's interpretation, escaping,
formatting, meaning or translation is correct. Other interpolation dialects
(including implicit dollar-name syntax) are outside this grammar.

## Explicit plural category coverage

Plural objects are **not guessed from their names**. Provide a local
`--plural-spec` with exact message key component arrays and expected
categories for every selected source/target language label. Example:

```json
{"schema_version":1,"messages":[["cart","items"]],"expected_categories":{"en":["one","other"],"fr":["one","many","other"]}}
```

The accepted category identifiers (zero/one/two/few/many/other) are merely
the vocabulary for this explicit contract. The caller supplies the actual
expected set; no CLDR language rules are derived. Designated messages
are removed from ordinary leaf inventory so target-specific categories
are not mislabeled missing/extra against the source's category set.
Missing, unexpected, empty and incompatible-shape categories are separate.
Compare placeholders only for shared, explicitly expected nonempty source
and target categories. An additional target category with no source
reference remains unassessed. ICU-style number sign inside plural
messages is inconclusive. Before/after transitions for plural categories
describe the same explicit declared category scope, not inferred source
expansion behavior.

## Fallback equality, only with explicit reference and approvals

```console
python -m coverwhy_i18n_changes check examples/i18n/en-after.json --source-label en --scope ui --target fr examples/i18n/fr-after.json --plural-spec examples/i18n/plural-spec.json --fallback-reference examples/i18n/en-after.json --approved-fallbacks examples/i18n/approved-fallbacks.json
```

The approval file must explicitly list permitted exact key paths for each
selected target locale (an explicit empty list is valid):

```json
{"schema_version":1,"approved_fallbacks":{"fr":[["brand","title"]]}}
```

The observation is exact nonempty target text equality to a matching
nonempty reference key. Equal text may be intentional (names, numbers,
shared words), not proof of a runtime fallback. Missing/empty target or
reference text is not claimed as an equality. Report approved and
unapproved equality separately. For `changes`, supply both
`--before-fallback-reference` and `--after-fallback-reference` and the
same approval mapping; newly observed unapproved equality is distinguished
from new source scope. A change in reference text itself can change this
observation; no fallback cause is inferred.

## Private evidence, limits and advisory exit status

Default outputs contain only explicit labels, counts, fixed status enums
and one-based preorder node records (including object/group nodes) in each
saved file. Plural categories come only from the fixed documented
vocabulary. No raw translation strings, placeholder names, default
key names, input paths, fallback values or approvals are printed. An
explicit `--show-private-keys` includes exact key component arrays only
for private review, not translated strings. Review even counts and
explicit labels before sharing.

Named regular UTF-8 JSON files only (optional BOM, no remote URLs or
final symlinks/devices; explicitly selected files can be on an OS-mounted
filesystem). The tool never scans directories or follows references. Per
file: 4 MiB, depth 32, 40,000 tree nodes, 65,536-character string and
256-character key-component bounds, duplicate detection and preallocation
JSON structure guard. Combined selected resources: 32 MiB / 200,000 nodes;
maximum 16 target locales per snapshot and bounded plural specification
(2,000 messages, 80,000 aggregate declared category checks). A comparison-work
limit of 100,000 nodes counts the source again for every target audit on
both sides; split large requests by locale or namespace. Exceeding input
or work limits is an inconclusive error, not a partial count.

Reports retain a shared maximum of 4,000 logical detail rows across all
audits and at most 200,000 escaped private-key characters. The detail
budget can omit finding/structural/plural/fallback records, explicitly
counting omissions per section and across the report. All aggregate
completeness, category and before/after transition counts remain exact
within the accepted comparison budget; detail omissions do not turn into
successful checks. Use smaller locale/namespace batches for additional
record references.

Exit 0 means an advisory report was produced, even when missing keys or
placeholder mismatches/inconclusive syntax are observed. Exit 2 means
invalid/unsupported input, arguments or ordinary report-output failure.
No result is a default translation-quality, compliance or release gate.

API: `read_locale`, `parse_locale`, `audit_locale`, `check_locales`,
`compare_locales`, and `main(argv=None)`. Locale and Audit objects hold
private key/text/state metadata internally; only the output dictionaries
are intended for serialization.
