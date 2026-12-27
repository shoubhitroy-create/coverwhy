# Native saved API and data/export evidence (local source preview)

These are six new advisory routes in an isolated source candidate. The analyzers
never start a service, execute a formula, open an external workbook, deliver
mail, contact a database, collect private browser sessions, read credentials,
or extract archives. They require the shared explicit-file reader and the
existing protected ZIP-byte inspection helper. The production distribution,
shared platform launchers, browser and editor are unchanged. Run from this
trusted checkout. All valid output (including findings) exits 0; unsupported,
unsafe or malformed input exits 2. No findings is not a pass. Reports name only
fixed codes, counts and ordinal positions; even counts can reveal context.
Use only deliberately prepared, **non-secret** examples and review before
sharing.

## Distinct developer outcomes

Ten specific questions have direct relevant controls, grouped conservatively into **eight
broad candidate decisions**, not ten new products or independently validated
usage. Formula loss and changed formula text are one formula-preservation
decision; formula result presence and cached error type form a related but
separate cached-result decision; hidden/external workbook declarations form
one export-disclosure/dependency-review family. This groups related questions
rather than turning every field/flag into a feature. Final count is subject to
independent cross-lane review.

| Group | Developer question | Fixture evidence |
|---|---|---|
| NI-01 | Will generated SDK operation naming need review because literal inline operation IDs collide, are missing or changed? | Actual FastAPI generated before/after OpenAPI documents, exact matched path/method. |
| NI-02 | Are explicit synthetic response cookie declarations incompatible with modern prefix/SameSite attribute constraints? | Actual `http.cookies.SimpleCookie` serialized good and review examples. |
| NI-03 | Which intended literal CSV export cells have formula-like leading characters? | Actual `csv.writer` output, declared text-only column, negative numbers in unselected numeric column not flagged. |
| NI-04 | Does the generated MIME display body provide a nonempty declared plaintext alternative? | Actual `email.message.EmailMessage` alternatives and related parts. |
| NI-05 | Do literal inline-image `cid:` references match exactly one immediate MIME related part with image type? | Actual generated PNG attachment metadata and mismatch; percent escape/duplicate controls. |
| NI-06 | Were previously recorded scalar formulas lost from or changed at a matching comparable XLSX cell address? | Actual Openpyxl workbook snapshots; shared/array/opaque formula markup uncertainty. |
| NI-07 | Does the saved workbook have cached error types or unavailable formula-result evidence? | Actual XlsxWriter formula result/error types, Openpyxl missing result cache; no calculation. |
| NI-08 | Does my spreadsheet export declare hidden sheets or external workbook dependences that require review? | Actual Openpyxl hidden sheet and externalLink relationship; linked parts and external targets never opened. |
| NI-09 | Did SQLite allocated-page bytes remain high while more recorded pages became reusable? | Actual standard-library SQLite database PRAGMA receipts at equal total pages and increased freelist pages. |

The table lists nine candidate groups if worksheet disclosure and external
workbook dependence are treated together (NI-08). Because NI-06 and NI-07
address the same broad generated-workbook formula integrity decision, an even
more conservative accounting groups them, giving eight additional decisions.
The externally referenced workbook is a synthetic non-existing target. Native
producer evidence does not establish adoption or support for arbitrary APIs,
email clients, spreadsheet applications, databases or deployment workflows.

## Quick actual commands

```bash
DIR=examples/native-interop
python -m coverwhy_native_interop openapi-ids "$DIR/openapi-before.json" "$DIR/openapi-after.json" --same-scope --json
python -m coverwhy_native_interop cookie-headers "$DIR/headers-review.txt" --json
python -m coverwhy_native_interop csv-literals "$DIR/literal-review.csv" --literal-column note --json
python -m coverwhy_native_interop mime-message "$DIR/message-review.eml" --json
python -m coverwhy_native_interop xlsx-evidence "$DIR/workbook-before.xlsx" "$DIR/workbook-after.xlsx" --same-scope --json
python -m coverwhy_native_interop sqlite-pages "$DIR/sqlite-before.json" "$DIR/sqlite-after.json" --same-scope --json
```

Actual native producer results (all synthetic fixture contents) are in
[producers.json](producers.json). The optional development generator
`generate_fixtures.py` uses preinstalled FastAPI, Openpyxl, XlsxWriter and
Pillow plus Python stdlib; it touches only these examples and never opens a
network listener, sends an email, connects to an external service or executes
spreadsheet formulas. The diagnostic package itself uses standard-library and
already-present CoverWhy modules only. Different producer versions or generated
archive timestamps/boundaries may produce different byte representations.

### Supported narrow native receipt contracts

* **OpenAPI:** JSON OpenAPI 3.0.x/3.1.x, explicit `info` and `paths` object.
  See [OpenAPI operation definition](https://spec.openapis.org/oas/v3.1.1.html).
  Compares literal case-sensitive operation IDs, not a particular generator's
  naming normalization, generated source compatibility or REST behavior.
  Path-item references, callbacks, components path items and webhooks are
  explicitly unreviewed; no local or network references resolved. Missing IDs
  are optional declaration evidence, not invalid OpenAPI. `--same-scope`
  attests comparable exact API paths/methods. Existing generic request/response
  API comparison is separate; these routes only analyze SDK naming evidence.
* **Set-Cookie:** explicit saved synthetic `Set-Cookie:` lines with ASCII
  token/cookie-octet syntax and distinct semicolon attributes. Does not accept
  `Cookie:` request headers, auth headers, browser databases or real session
  stores; the shared reader still refuses cookie/session/private path names.
  **Never supply actual credential values.** Prefix and SameSite examples follow
  the [IETF HTTP state management revision](https://datatracker.ietf.org/doc/html/draft-ietf-httpbis-rfc6265bis)
  (server syntax and modern UA behavior differ in prefix case treatment; the
  review uses case-insensitive prefix matching). Checks only explicitly
  recorded `Secure`, `Path`, `Domain`, `SameSite` constraints; no validation
  of expiry, public suffix, response origin, third-party partitioning, browser
  storage, transport or successful authentication. Additional attributes are
  uncertainty. Do not rename an actual cookie store to circumvent the reader.
* **CSV:** bounded UTF-8 (optional BOM) CSV using ordinary comma/quote reader,
  one complete unique header, exact row widths. Caller marks intended literal
  text columns via `--literal-column`. The analyzer reports `= + - @` and
  selected full-width variants after leading space/control whitespace, plus
  leading tab/CR/LF as review candidates. This is a deliberately conservative
  text-prefix observation, not a comprehensive exploit scanner, application
  execution detection or sanitization guarantee. Negative text may legitimately
  be flagged; numeric columns should not be declared literal text. Neither
  cell values nor formula fragments are returned.
* **MIME:** explicit MIME-Version 1.0 and Content-Type required, selected
  non-secret generated RFC-style message, standard mixed/alternative/related
  tree. The first mixed child is the supported body convention; other inline
  mixed children, unusual charsets/encodings and ambiguous related roots are
  unreviewed. Plain/HTML display payload restricted to supported ASCII/UTF-8
  text, no attachment decoding or rendering. Checks only literal `<img src=cid:...>`
  attributes and exact percent-decoded Content-ID membership of immediate
  related parts. A direct HTML alternative outside a supported related group
  with a literal CID reference is reported as unknown resource scope, not a
  confirmed missing attachment. CSS `url`, script, other attributes, display policy, remotely
  fetched images, attachment rendering and mail delivery aren't tested.
  [Multipart/related](https://www.rfc-editor.org/rfc/rfc2387),
  [CID URLs](https://www.rfc-editor.org/rfc/rfc2392), and
  [MIME body types](https://www.rfc-editor.org/rfc/rfc2046) describe the relevant
  protocol structures; multipart rendering decisions remain client-specific.
* **XLSX:** ordinary OOXML transitional workbook data with `xl/workbook.xml`,
  standard relationship XML and numbered worksheet parts. Does not support
  macro-enabled/encrypted workbooks, unspecified relationship resolution,
  arbitrary sheet types, shared/array/spill formula semantics, external data
  resolution, recalculation, table/chart behavior, workbook rendering, or
  name-reference equivalence. The comparison is literal scalar formula text
  at exact sheet name and cell address under caller-attested comparable scope;
  it is not proof that formulas were moved or overwritten. Unknown formula
  markup (including array/shared anchors whose follower cells may lack a direct
  formula element) makes the whole paired worksheet scalar comparison
  inconclusive; unrelated other worksheets remain comparable. Absent/empty
  cache evidence is also explicit uncertainty. Cached
  error type is a recorded observation, not an assertion arithmetic failed
  now. Sheet visibility is metadata, not protection or sensitivity. External
  workbook link declarations are presence only; even the linked XML part is
  intentionally not read. The ZIP reader checks all member names, type,
  sizes/aggregate limits, local headers and directory consistency, and selected
  XML byte size/CRC. It does not extract or validate unselected payloads.
  UTF-8 XML only; DTD/custom entities rejected, bounded nodes/depth. No external
  URI is dereferenced. See [ECMA-376 Office Open XML](https://ecma-international.org/publications-and-standards/standards/ecma-376/).
* **SQLite:** explicitly captured JSON receipt with schema
  `sqlite-page-allocation-v1`, database `main`, sqlite_version, integer values
  `page_size`, `page_count`, `freelist_count`, `auto_vacuum`. The example is
  generated by trusted SQLite PRAGMA queries against an in-memory synthetic
  database. See [SQLite pragma reference](https://sqlite.org/pragma.html).
  Collect a comparable consistent snapshot yourself; the analyzer never
  connects to or modifies the DB. Byte measurements are count×page-size,
  not physical allocated disk space, pager/WAL/journal/cache consumption,
  total live row bytes or proof of reclaimable filesystem size. `--same-scope`
  required for deltas. No VACUUM or migration recommendation is run.

## Limits and privacy

JSON/CSV/header receipts ≤4 MiB with strict duplicates/size/work limits;
OpenAPI ≤20,000 directly enumerated operations. CSV ≤100,000 cells, ≤256
columns, accepted values ≤32,768 characters. MIME ≤2 MiB, 512 tree nodes, depth
20, 4,096 literal image references per reviewed HTML body. XLSX ≤16 MiB input,
512 archive members, 24 MiB declared expanded/selected XML budget, 2 MiB per
parsed XML, 180,000 XML elements per parsed part, depth 48, 128 sheet entries
and 50,000 recorded cells per workbook. SQLite page inputs exact integers and
known page sizes. The common explicit evidence boundary must accept selected
regular local unlinked files. POSIX mount provenance and native Windows/macOS
behavior are not independently attested here. Every report retains exact
bounded counts and at most 2,000 finding rows (omission count supplied).

Slots refer to header row, literal selection/data-row order, MIME preorder
part/HTML-reference ordinal, workbook before/candidate side and sheet/cell
ordinal, or inline OpenAPI path/method enumeration order. The JSON examples
have sorted keys for stable fixture ordering. No raw names, URLs, source paths,
values, formulas, hashes or identifiers occur in projected findings. All
examples and regressions are local evidence only, not production adoption.
