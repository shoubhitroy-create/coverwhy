# Native API policy and generated-export metadata: additional source preview

Four additive routes share the established private explicit-file and output
boundary. They accept deliberately selected **non-secret saved receipts**. No
API requests, credentials, image decoding, PDF opening, widget activation,
Parquet reads, query execution, dependency installs or external resolution
are performed by the analyzers. The actual native producer fixtures were
created locally from controlled synthetic content by `generate_fixtures.py`;
see `producers.json`. The generator is development-only and not run by any
command. This source preview is not a production release or adoption claim.

## Six candidate broad decisions (subject to independent overlap review)

| ID | Developer problem | Actual evidence |
|---|---|---|
| NI-10 | Did the literal effective OpenAPI credential requirement alternatives narrow, widen or become incomparable, rather than merely change JSON? | FastAPI-generated OAuth2 scopes `read` vs `read,write`, reverse comparison, synthetic OR/AND/anonymous override controls. Existing generic API security metadata warnings are separate; this does not test enforcement. |
| NI-11 | Did image export metadata change raw/orientation-adjusted dimensions or recorded frame count? | Pillow-generated PNG orientation 1 and JPEG orientation 6 with equal raw size. No pixel/rendering/screenshot comparison. |
| NI-12 | Did image export lose/change declared alpha/transparency or color-space/profile metadata? | Actual alpha PNG with embedded ICC profile vs RGB JPEG. No transparency/color-rendering guarantee. |
| NI-13 | Did a previously generated interactive PDF form lose a field, change field type or change general required/read-only/no-export declarations? | Actual ReportLab forms inspected by Pypdf, equal field counts hiding a renamed and a changed field, two actual common required-flag transitions even across type changes; no rendering, text extraction or signing. |
| NI-14 | Why do saved Parquet metadata byte totals differ for an equal row count? Which recorded row-group/count and per-column codec/chunk-byte facts changed? | Actual PyArrow uncompressed vs zstd layouts, equal rows but 3 vs 4 groups and 600 vs 896 recorded compressed bytes in controlled fixture. Bytes aren't physical file size or codec causation. |
| NI-15 | Does a selected inclusive signed-integer predicate have row groups whose saved statistics put all non-null values outside the chosen range, or insufficient statistics? | Actual PyArrow metadata with exact group min/max and native writer `write_statistics=False`; no query or actual row verification. |

Group geometry versus transparency/color to distinguish two genuinely different
image-export questions; grouped count is six (four routes), not separate
features for every flag, type or metric. If the older general API contract
work is judged the same broad task as NI-10, withhold that group rather than
counting formats or an upgraded check twice. All fixture examples are native
producer observations from synthetic artifacts, not evidence of arbitrary
producer compatibility or real user adoption.

## Quick replay

```bash
DIR=examples/native-interop-next
python -m coverwhy_native_interop openapi-auth "$DIR/api-policy-before.json" "$DIR/api-policy-after.json" --same-scope --json
python -m coverwhy_native_interop image-metadata "$DIR/image-before.json" "$DIR/image-after.json" --same-scope --json
python -m coverwhy_native_interop pdf-forms "$DIR/form-before.json" "$DIR/form-after.json" --same-scope --json
python -m coverwhy_native_interop parquet-metadata "$DIR/parquet-before.json" "$DIR/parquet-after.json" --same-scope --range-column metric --lower 5 --upper 6 --json
```

Valid outputs (including differences or unknown evidence) exit 0; unsupported,
unsafe or malformed input exits 2. Only fixed code words, ordinal slots and
bounded numbers are emitted. No field names, URL strings, scopes, document
contents, min/max data values, colors/profile bytes or actual filenames are
reported. No findings is not a pass. Share reports only after reviewing even
minimized counts and positions.

### Declared OpenAPI auth algebra

Uses the literal [OpenAPI 3.1 Security Requirement Object](https://spec.openapis.org/oas/v3.1.1.html)
semantics: all scheme/scope requirements in an object are conjunctions, entries
in the list are alternatives, an empty declaration or empty alternative permits
anonymous access in the declaration. Operation-level security replaces the
root declaration; no implicit credentials or actual route behavior inferred.
Only supported inline path methods; path refs, callbacks, webhook/other scope
and referenced/unsupported security schemes are unreviewed. Supported literal
schemes: HTTP and apiKey presence (roles outside subset), OAuth2 named flows and
explicit requested scopes inside the declared scope inventory, OpenID Connect
literal requested scope names (no discovery/fetch). Security schemes unchanged
on matched relevant names are required for the comparison. A change in the
common scheme definition, unresolved scheme, unsupported role assertion or
undeclared OAuth scope produces uncertainty, not loosening/tightening. Scope
atoms are exact strings; no implied role hierarchy or credential-sharing
semantics. Equivalent alternatives can reorder or include redundant AND terms.
The monotone declaration model is intentionally narrow; it is not an auth
security review, authorization decision, actual client acceptance, authentication
bypass assessment or enforcement guarantee. Never supply credentials or cookie
stores; the shared boundary refuses sensitive auth filenames. The checked-in
neutral filenames are synthetic OpenAPI **declarations**, not renamed secrets.

### Image header metadata

The explicit JSON envelope `pillow-image-header-v1` is a saved narrow export
from an actual selected image's metadata with only format, size, mode, EXIF
orientation, alpha-band presence, transparency-metadata presence, ICC-profile
presence and frame count (no pixel/profile bytes). The development generator
uses Pillow and `ImageCms` on synthetic images, not the analyzer. See
[Pillow image attributes](https://pillow.readthedocs.io/en/stable/reference/Image.html)
and [Pillow EXIF tags](https://pillow.readthedocs.io/en/stable/reference/ExifTags.html).
Valid orientation tag 1–8; missing tag on either side (even both) explicitly leaves adjusted geometry unknown, not silently orientation 1.
Tags 5–8 swap literal dimension order, not proof a display applies the EXIF
transform. Supported named modes/formats only, alpha band consistency checked.
For multiframe files the selected header metadata cannot establish other frame
geometry/transparency; uncertainty remains. No actual alpha-pixel usage,
image quality, color interpretation, ICC profile validity, screenshot
comparison, rendering or conversion is verified. `--same-scope` asserts the
caller paired comparable image-export artifacts.

### PDF AcroForm declarations

`pypdf-acroform-fields-v1` is a carefully selected inventory of fully-qualified
form field names, type `/Btn`, `/Tx`, `/Ch`, `/Sig`, and general PDF field flag
integers (or null if unavailable). See [Pypdf form handling](https://pypdf.readthedocs.io/en/stable/user/forms.html).
The fixture generator checks the flat native `/AcroForm` fields and `get_fields()`
cardinality from controlled synthetic ReportLab forms; it writes no field values,
defaults, signature bytes, widget actions or personal data. A real hierarchical
form or flattened map may omit duplicate/unresolved fields; only attest complete
flat field inventory when actually verified, otherwise false. Compare exact
qualified names, type and general shared bits ReadOnly, Required, NoExport, including
across field-type changes; type-specific flag meaning across changing types
remains unknown, not interpreted. Missing field
from partial inventory is uncertain. No appearance streams, widget/page layout,
JavaScript/actions, signing, form submissions or viewer interoperability.

### Flat Parquet footer-derived metadata

`pyarrow-parquet-metadata-v1` is a narrowly shaped JSON export of actual
PyArrow metadata from one explicitly selected trusted Parquet file (not a generic
Parquet parser). See [PyArrow column-chunk metadata](https://arrow.apache.org/docs/python/generated/pyarrow.parquet.ColumnChunkMetaData.html)
and [Parquet format metadata and statistics](https://github.com/apache/parquet-format/blob/master/src/main/thrift/parquet.thrift).
The development generator reads only its own synthetic flat nonrepeated files;
it verifies schema column count, names and repetition level before emitting
scope. The analyzer requires exact one chunk per recorded flat column per
row group, matching row/value counts, known codec and nonnegative sizes,
consistency of total rows, and optional null count/min/max. No nested/repeated
fields, binary/string range comparisons, unsigned or noninteger range semantics,
null predicates, multi-column compound queries, page indexes, Bloom filters,
partition discovery or statistics trust verification. Compressed/uncompressed
chunk sums omit footer/index/other filesystem details and only describe the
recorded scope; changed row-group sizes/codec/data distribution can all affect
sizes. An inclusive non-null signed-integer predicate is compared only to
explicit recorded signed-integer min/max metadata, or an exact recorded all-null
count. If the group bounds are outside the range, or group has no non-null rows
according to captured metadata, it is a **metadata-based candidate** for
exclusion. Overlapping bounds do not prove a matching row; missing bounds
produce uncertainty. Min/max observations are not verified against file rows,
not a safe pruning proof for untrusted metadata, and no actual query planner,
row matching, decompression, file reads or storage savings are measured.

### Resource and portability boundary

All input receipts ≤4 MiB each with unique strict JSON keys, bounded numbers,
150,000 JSON values and structure depth 48. Auth alternatives ≤64 per effective
requirement, 256 literal atoms per conjunction, 5,000 inline operations and
bounded aggregate comparison work. Image dimensions and frame counts bounded.
PDF ≤10,000 exact field records. Parquet ≤512 flat columns, ≤2,000 row groups,
≤20,000 chunks and exact integer aggregate byte budget. All detail lists cap
at 2,000 with explicit omission count. Same-scope flags are caller assertions,
not proof source artifacts match. The shared reader enforces explicit local
regular unlinked supported paths; native Windows/macOS and POSIX mount
provenance are not independently attested in this preview.
