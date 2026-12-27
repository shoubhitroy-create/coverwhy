# Offline interoperability diagnostics (isolated source preview)

One command per distinct developer task:

```sh
python -m coverwhy_interop_diagnostics avro-reader examples/interop-diagnostics/batch1/avro-reader-finding.json
```

An explicitly selected JSON object has `schema_version: 1`, `workflow`,
a caller-declared Boolean `complete`, and a workflow-specific `evidence`
object. Each example provides the exact supported shape. Except for the
primitive Avro schema subset and embedded XML, these are caller-prepared
normalized declarations, **not native exporters/parsers or live checks**.
No paths embedded in evidence are opened. Only the explicit local regular
file is read; safe workspace file boundaries reject symlinks, hardlinks and
private filename patterns. The file is capped at 2 MiB, rows at 5,000 per
array, duplicate JSON keys rejected, JSON bounded by the existing strict
depth/structure/token preflight, and output details at 1,000 with exact
omitted count. No network, project code execution, automatic discovery,
configuration changes, or implicit output files. Exit 0 means an advisory
report was produced, never a pass or guaranteed compatibility. Exit 2
means unsupported/unreadable/malformed input. Output is bounded fixed
observation code, count and anonymous slot; callers can map a slot to the
described ordering privately. No user values or paths echoed, although
aggregates can be sensitive. An incomplete scope makes absence claims
uncertain; exact positive contradictions still warrant review.

## Batch 1 — typed communication contracts

| Workflow | Developer problem addressed | Input and limits / slot ordering |
|---|---|---|
| avro-reader | Can this primitive reader interpret records produced under writer schema? | Native JSON named record with primitive fields and optional defaults only. Reader missing-field defaults and supported primitive promotions; no complex unions, aliases, logical types, schema registry resolution. Slots sorted reader field names. |
| protobuf-tags | Could field number reuse or drift corrupt the binary field contract? | One explicitly normalized message per side; field number, name, primitive/message/enum type and cardinality; expanded reserved number sets (not intervals); same-number name difference is review, not proof of reuse. No compiler/wire decode. Slots sorted tag number, tag-name movement sorted common names. |
| grpc-client | Are saved client RPC declarations present with expected method shape on the server? | Explicit service/method/request/response identity and two streaming Booleans; no gRPC connection, package alias resolution or generated stub compatibility proof. Slots sorted client method identities. |
| graphql-selections | Will enumerated client selections require fields/arguments absent from the declared server inventory? | Explicit parent/field declarations, arguments and required arguments, exact return type and saved selection argument names. No SDL/operation parsing, fragments, coercion, abstract types or argument values. Slots follow client selection order. |
| xml-namespace | Did an expected expanded XML path vanish after a namespace change, despite same local names? | Embedded XML and exact expanded path array; bounded simple XML subset forbids DTDs and processing instructions (except simple XML declaration), no XInclude processing or schema validation. Only aggregate path counts. |
| message-channels | Are declared subscribers incompatible with the published schema set, or lacking a matching producer? | Exact literal channel and schema inventory; refuses wildcard/topic templates, no broker-specific routing or proof a producer ran. Slots follow subscription rows. |
| registry-identity | Could copied messages' schema IDs resolve to differing schema fingerprints between two environments? | Explicit recorded numeric IDs and 64-hex fingerprints; equality only, no registry query, fingerprint computation or decoding. Slots sorted distinct copied message IDs. |
| enum-consumers | Can declared producer enum values be consumed by known closed decoders? | Explicit producer value set and known consumer behavior on unrecognized value; fallback/unknown not interpreted as successful mapping. Slots sorted consumer identities. |
| event-router | Do recorded exact event discriminators have absent or duplicate handler declarations? | Exact event type + handler declarations; duplicates are review, not runtime dispatch multiplicity. Slots sorted event types. |
| fixed-layout | Do recorded fixed-width serialization field offsets overlap or extend past the declared frame? | Byte offsets and widths of a fixed layout; no padding/alignment/bitfield interpretation, no encoding arbitrary bytes. Slots sorted field identities. |

Protocol subset references: [Avro schema resolution](https://avro.apache.org/docs/1.12.0/specification/),
[Protobuf field numbers](https://protobuf.dev/programming-guides/proto3/),
[gRPC method types](https://grpc.io/docs/what-is-grpc/core-concepts/).
The controlled saved fixtures do not establish native producer integration,
independent developer adoption or complete protocol conformance. The
`*-supported.json` and `*-finding.json` fixtures are independently executed
through the source CLI; `expected.json` specifies reviewed fixed reason codes.

## Batch 2 — HTTP client contracts and bounded transfer evidence

These accept explicit normalized receipt fields, not general HTTP headers,
HAR, network traffic, route framework configuration or external URI
resolution. Use harmless opaque aliases for cursor and idempotency identities,
not actual tokens or credentials. No DNS, requests, caching or retries run.

| Workflow | Developer problem addressed | Exact scope |
|---|---|---|
| route-matches | Which declared requests can match no route or conflicting routes? | Normalized uppercase method and decoded path segment arrays; null route segments are one-segment placeholders. No query/percent/path normalization, regex, precedence or framework-specific matching. Request order slots. |
| media-accept | Does a saved response representation contradict explicit client media preferences? | Parameter-free media ranges and integer q-thousandths; exact type specificity. Recorded preference review, not a claim the server must honor Accept. |
| cors-preflight | Why might a recorded cross-origin preflight fail a browser's explicit header/method/credentials contract? | Normalized origin and credentials-mode evidence, requested non-safelisted header names, status and recorded allow lists. No live browser/network/security assessment. Explicit wildcard and credentials rules; authorization needs an explicit header. |
| page-chain | Did an explicitly saved pagination walk skip links, cycle or mix snapshot identities? | Ordered cursor aliases, next alias or null, optional snapshot label; no offset guessing or live request. |
| coordinate-axis-contract | Did an explicit same-coordinate-system axis reorder preserve logical coordinate components? | Synthetic axis aliases, explicit component bounds, exact decimal pairs. Different CRS/axis identity remains unverified; no location lookup/projection/GIS. |
| retry-window | Is a recorded planned retry earlier than the normalized declared Retry-After window? | Caller parsed absolute epoch seconds; no header parser, clock correction, sleep or retry. |
| cache-validator | Is saved Conditional GET evidence inconsistent with recorded weak-match entity-tag identity? | Explicit opaque tag aliases without W/ or quotes; no wildcard, Vary/representation identity inference or server causality. |
| cursor-lifetime | Would a recorded use be outside its explicitly declared issuance/expiry interval? | Caller-issued opaque cursor aliases and integer timestamp interval, expiry exclusive. No token inspection. |
| api-version-window | Do planned client calls fall outside a declared server version availability/sunset interval? | Exact version labels and explicit epoch seconds; no assumption that deprecation means removal or a SemVer resolver. |
| range-assembly | Would explicitly observed byte segments leave gaps, overlaps, impossible lengths or mixed-representation evidence in a planned assembly? | Half-open numeric ranges, recorded body sizes, optional exact representation digest; no reconstruction, downloads or actual content guarantee. |

Primary semantics references: [RFC 9110](https://www.rfc-editor.org/rfc/rfc9110.html)
and [Fetch Standard CORS protocol](https://fetch.spec.whatwg.org/).
Reports flag observations rather than general protocol conformance; fixtures
are synthetic and not captured live traffic. The separate existing HAR
workflow remains unchanged.

## Batch 3 — cross-record and temporal interchange

Explicit saved normalized evidence; not a general SQL engine, CSV scanner,
population inference or financial audit. Use pseudonymous IDs, not personal
data. Non-null identities are exact caller-prepared labels.

| Workflow | Developer problem addressed | Exact scope |
|---|---|---|
| foreign-references | Which recorded child references lack a corresponding selected parent, or violate nullable-reference policy? | Declared parent ID set, selected child references, explicit null permission; absent parent is uncertain when scope partial. |
| join-cardinality | Is an observed inner join count plausible given the declared group cardinalities and uniqueness expectations? | Explicit group counts, exact Cartesian products of matching keys, integer budget and cardinality type. No query execution or SQL null/outer join semantics. |
| key-crosswalk | Which migration identity mappings are missing or non-bijective under a declared identity crosswalk? | Exact source and target ID sets and mapping pairs. Source fan-out and target collisions are distinct findings, no alias guessing. |
| balances | Does a saved additive ledger reconcile opening plus recorded same-unit signed movements to closing? | Exact signed bounded integers per named same-unit ledger, no currency conversion, financial advice or accounting certification. |
| array-layout | Does a dense array retain its logical values under explicit row-major versus column-major memory order? | Exactly shaped two-dimensional arrays of bounded typed scalars, max 5000 elements, no inferred reshape/transpose or external tensor library. |
| acknowledgments | Do selected correlation IDs lack acknowledgments, have unmatched acknowledgments or repeat acknowledgments? | Explicit send/ack ID inventory. No proof of message delivery, side effects or successful processing. |
| time-bucket | Are declared time intervals overlapping or records assigned outside the declared bucket? | Half-open integer timestamp intervals, same caller-chosen units/epoch. No timezone calendar inference. |
| timestamp-roundtrip | Did the instant change across a saved exporter/importer timestamp pair despite offsets? | Strict explicit ISO-like offset date-time subset, at most microsecond precision, supported ±14-hour offsets, unknown -00:00 rejected. No named timezone, leap second or clock proof. |
| decimal-roundtrip | Did exact decimal values or declared precision/scale bounds change after interchange? | Explicit decimal string pairs, no floating point, precision dimension counts on normalized textual forms, exact decimal equality, no rounding-policy guessing. |
| unicode-identity | Do distinct observed identity strings collapse under explicitly selected Unicode normalization? | NFC, NFKC or NFC+casefold as defined by running Python; no claim another storage engine's collation is equivalent. |

All examples are controlled synthetic interchanges. The prior CSV column,
record and distribution comparison remains separate.

## Batch 4 — layered configuration interoperability

These use caller-prepared logical inventories, never actual environment
variables, secret files, commands, Kubernetes deployment or settings
mutation. Use non-sensitive identifiers and precomputed fingerprints of
safe declarations only. Do not hash low-entropy secret values for inputs.

| Workflow | Developer problem addressed | Exact scope |
|---|---|---|
| layer-precedence | Did recorded effective settings select a different declaration than the unique highest-priority recorded layer? | Explicit priority and key assignment digest, exact top-level winner only; equal priority unresolved, no environment loading. |
| interpolation-graph | Could recorded variable dependencies be unresolved, cyclic or dependent on a cycle? | Explicit reference graph and known external names; bounded iterative pruning, no parsing/interpolating real config or loading named external values. |
| overlay-membership | Did a shallow replace versus recursive leaf merge produce unexpected keypath membership? | Explicit leaf paths for both layers and actual membership; scalar/subtree replacement rules, no array merge or value evaluation. |
| flag-rule-overlap | Can equal-priority declarative rules with differing decisions match the same explicitly modeled condition set? | Conjunctions of finite allowed labels up to 150 rules, 32 predicates each; absent predicates unconstrained, no general flagging framework, order tie-break inference or user identification. |
| rollout-buckets | Do normalized rollout intervals overlap or leave part of a required allocation domain absent? | Explicit half-open integer intervals and stated full coverage requirement. No hashing algorithm, assignment of people or runtime rollout. |
| broadcast-shape | Would two explicitly saved operand shapes be broadcast-compatible with their recorded result shape? | Right-aligned dimensions, equal-or-one extents, scalar and zero extents, no tensor allocation/framework calls or implicit reshape. |
| quantity-contract | Does a saved unit conversion violate explicit dimension or normalized quantity equality? | Positive rational unit factors and exact bounded decimal quantities, no physical-unit guess, offset conversion or approximate floating point. |
| switch-constraints | Does an existing recorded Boolean config violate mutually-exclusive, at-least-one or linked-group constraints? | Explicit given switch states and declared constraints; missing states inconclusive when scope partial, no settings evaluation. |
| activation-expectation | Do saved changed-setting receipts record an activation action below an explicitly declared restart/reload requirement? | Explicit action hierarchy and safe declaration fingerprints; does not infer a change actually took effect or process restarted. |
| null-translation | Did an explicit config conversion change unset/null/empty/nonempty semantics from its declared mapping? | Normalized state categories only, not automatic config source parsing or literal values. |

The prior configuration required/default/type/value checker is separate.
This batch addresses interactions across layers, declarations and mappings,
not new syntax switches on that checker.

## Batch 5 — bounded encoding, framing and native snippet interoperability

These process explicitly embedded benign snippets only, always within the
saved JSON byte limit. No file paths, automatic file extraction, network
or writing decoded payloads. Selected byte fields use strict padded
canonical Base64 and a 64 KiB per-snippet cap unless documented smaller.

| Workflow | Developer problem addressed | Exact scope |
|---|---|---|
| encoded-text | Do explicitly saved bytes decode into the expected codepoints in the declared codec? | Strict UTF-8, UTF-16 LE/BE, Latin-1; no guessing, BOM auto-stripping, secret inspection, or arbitrary codec. |
| endian-field | Does an explicit binary numeric field decode to the expected integer under given byte order and signedness? | Exactly 1/2/4/8 bytes, explicit expected decimal integer string, no arbitrary serialization format. |
| csv-dialect | Would two explicitly declared CSV dialects parse the same saved snippet into different cell matrices? | Stdlib strict CSV with four delimiter choices, single/double quote, doublequote/skipinitialspace; 64 KiB snippet, bounded rows and cells. Not a column-quality or historical dataset diff. |
| date-dialect | Does a saved fixed-width date token parse differently or fail in a second declared calendar format? | Four explicit numeric formats, identical Gregorian date interpretation where applicable; no locale or two-digit-year guessing. |
| base64-integrity | Is a saved binary export inconsistent with its declared canonical alphabet or expected source digest? | Strict padded standard or URL-safe Base64, exact SHA-256 comparison; no payload or decoded bytes printed. |
| field-capacity | Could a saved text value exceed a storage/consumer's declared UTF-8 byte, UTF-16 unit or Unicode codepoint capacity? | Exact explicit length unit; no grapheme or database collation/storage inference. |
| json-integer-transport | Did exact integer JSON text exceed its explicit consumer representation domain or arrive with a different value? | Bounded decimal integer lexemes, binary64-safe/signed64/unsigned64 or explicitly arbitrary domain; not a claim about an actual engine unless receipt was gathered from the engine. |
| json-pointer-mapping | Does an explicit RFC6901-style extraction resolve a wrong scalar or fail because of escaping/indexing? | Embedded JSON, exact tilde escapes, pointer root/key and canonical array index, expected typed scalar. No remote references, arbitrary query evaluator or response schema inference. |
| line-framing | Do saved bytes produce the expected number of record frames under explicit LF/CRLF contract and required final delimiter? | Exact separators; embedded contrary line-break bytes flagged. No multiline escaping or application protocol reconstruction. |
| percent-encoding | Does a saved URI component or form component decode differently from the expected text under its declared plus/escape semantics? | Strict UTF-8 percent decoding, no URL navigation, filesystem paths, recursive decoding or general URI grammar certification. |

The synthetic fixtures exercise actual stdlib decoders locally; the
analyzers do not launch external producer tools or read real credentials.

## Batch 6 — warehouse, incremental and streaming contract receipts

These are normalized saved data contracts, not data-engine clients or
automatic extraction. Use exact synthetic or explicitly authorized
pseudonymous records and safe high-entropy fingerprints, never private
tenant information or production payloads.

| Workflow | Developer problem addressed | Exact scope |
|---|---|---|
| copartition-contract | Could producer/consumer co-partition declarations be incompatible despite using the same topic? | Exact logical key schema/order, count and partitioner identity; no hash execution, partition assignment or broker connection. |
| transform-mapping | Are required export fields left unassigned or mapped from absent inputs? | Explicit source/required/optional field inventories, mapping destination and source dependencies, constant declaration only. No expression execution or type coercion. |
| group-aggregation | Does a recorded group count/sum/minimum/maximum reconcile with the explicit selected signed-integer values? | Exact group-level arithmetic, complete claim required for discrepancy certainty, no rounding or engine query. |
| probability-receipt | Does a saved exact probability vector cover its declared classes and sum to one with values in range? | Explicit normalized class catalog and exact decimal probabilities, exact rational sum, duplicate/missing/unlisted class checks. No model inference, scores or calibration/quality claim. |
| effective-dated-join | Did a recorded historical lookup select the wrong declared version interval? | Explicit per-identity half-open versions, overlap makes lookup inconclusive, sorted non-overlapping intervals with indexed lookup. |
| dedup-survivor | Did a selected deduplication survivor fail the declared latest-order rule? | Explicit unique record IDs and exact order numbers; highest-order ties unresolved, no heuristic/source scan. |
| quarantine-partition | Did accepted and quarantine inventories overlap or fail to partition the selected input identities? | Exact identity sets, absence uncertain unless full scope asserted; no data deletion or routing. |
| retention-checkpoint | Is a required replay offset outside its recorded retained/available range? | Explicit numeric per-partition next offset and declared earliest retained/available end; no offset reset, repair or broker calls. |
| evaluation-split | Are the same explicitly identified entities present in split pairs declared disjoint? | Exact entity ID sets; not semantic near-duplicate detection, fairness, or proof of training/data leakage. |
| tenant-identity-scope | Does a saved scoped key lookup resolve to a different recorded scoped identity or fingerprint? | Fully pseudonymous selected lookup receipt and entity map, no authorization testing, network, credential handling or exploit. |

All fixtures synthetic, not independently captured production receipts.

## Batch 7 — stateful API contract evidence

Use explicit normalized saved operation receipts and harmless aliases.
No runtime instrumentation, endpoint access, auth actions, repair/retry,
cache eviction, transactions, or actual write execution occurs.

| Workflow | Developer problem addressed | Exact scope |
|---|---|---|
| state-transitions | Did a saved operation trace traverse a nondeclared transition or prematurely claim terminal completion? | Explicit allowed state-event-state triples, starting/terminal declarations and saved trace; verifies receipt adherence, not test model coverage or automatic state inference. |
| optimistic-update | Did a claimed successful conditional update carry a stale revision precondition? | Exact safe revision fingerprints and recorded accepted/conflict outcome; no proof of real concurrency or actual update. |
| redirect-method | Did a recorded redirect follow-up change the request method contrary to 307/308 preservation or an explicit chosen policy? | Saved status, methods and normalized explicit policy; no redirect following or broad client-specific semantics inference. |
| error-handling | Did a client choose an action outside its declared handling policy for a recorded error class? | Explicit retry/stop/local-reauth/manual-review policy and recorded action; not HTTP status-only advice or any automatic action. |
| omitted-defaults | Did a client omit a parameter while assuming a different recorded server fallback? | Exact operation/parameter declarations and non-sensitive fallback fingerprints; no actual request, introspected server behavior or default resolver. |
| page-entity-accounting | Did paginated result payload inventories duplicate entities or fail to reconcile a declared unique total despite a plausible page count? | Exact entity identity sets across saved pages, distinct from cursor-link continuity checked by page-chain. No request fetching, scope inference or payload printing. |
| bulk-results | Does a saved bulk operation response contain conflicting/duplicate item results, omit requested items or contradict declared outcome totals? | Explicit requested IDs, per-item outcome records and count partition, no side-effect proof. |
| feature-handshake | Is a multi-feature protocol handshake inconsistent with simultaneously offered/supported capabilities and required feature set? | Explicit declared sets, no actual protocol connection or single media-type preference selection. |
| atomicity-receipts | Does a saved rollback/commit receipt contain selected effects inconsistent with the declared all-or-none effect contract? | Explicit effect ID inventory, disposition and recorded effects, no database transaction execution or verified side-effect causality. |
| vary-cache-key | Does a recorded effective cache key alias group differing declared variant identities and distinct representation fingerprints? | Exact resource/variation aliases and fingerprints, no actual cache read, raw request headers or proof wrong response was served; distinct from conditional validator checks. |

These workflows use controlled synthetic receipts; no production API test,
security certification or application-specific protocol support is claimed.

## Batch 8 — governed metadata, calendar and concurrent interchange

Explicit metadata/policy receipt checking only: never obtain actual
classified field values, personal data, credential values, production
records or policy documents automatically. No legal compliance, privacy
certification, data deletion, clock-setting or merge action is claimed.

| Workflow | Developer problem addressed | Exact scope |
|---|---|---|
| export-projection | Does recorded exported field disposition conflict with its explicit retain/redact/omit policy? | Field aliases and declared/observed metadata only; no actual payload, redaction proof or secret scanner. |
| record-retention | Does an individual recorded data lifetime state contradict its explicit expiry or hold? | Synthetic per-record alias, expiry epoch, hold Boolean and presence state. Not storage backup retention, actual deletion verification or compliance conclusion. |
| tombstone-projection | Are selected read-model projections still listing source-tombstoned identities or missing corresponding tombstone receipts? | Explicit source marker IDs and projection visibility/marker sets; no real read model, database operation or delete. |
| declared-purpose | Does a saved data class use receipt list a purpose outside its caller-declared allowed purpose categories? | Pseudonymous class/purpose metadata, no actual data access, legal consent validation or inferred classification. |
| offset-schedule | Does a recorded wall-time conversion lack a valid instant or fall into overlapping scheduled offsets? | Explicit non-overlapping UTC intervals and stated offsets; no zone database lookup, daylight rule invention or local clock adjustment. |
| numeric-dialect | Could a saved localized numeric token parse to different exact decimals or fail under two explicit separator contracts? | ASCII numeric strings, explicit '.'/',' decimal and optional strict three-digit grouping, no locale guessing. |
| calendar-offset | Does a recorded business-day offset agree with the caller-provided nonworking weekdays and individual dates? | Explicit Gregorian date calendar, forward offset at most366 business days; no real holiday lookup or financial/calendar recommendation. |
| relative-order | Did the relative order of common IDs change between saved producer/consumer ordered inventories? | Exact caller-selected ID order; differing scope unknown, no guessed locale collation or sorting implementation. |
| sampling-quotas | Do saved stratum sample counts satisfy declared minimum/maximum quotas? | Exact declared counts; no population inference, randomness, statistical significance or fairness. |
| three-way-fields | Are independently changed left/right field receipts contradictory relative to one common recorded base? | Exact safe fingerprint equality and explicit field inventory; flags divergent two-sided changes, does not merge or infer values. |

Synthetic inputs only. The scope/hold/expiry/purpose flags are caller
attestations and not observed legal, security or business compliance.

## Batch 9 — transport binding and representation receipts

These are explicit saved synthetic/non-sensitive declarations or tiny
embedded snippets. Never include request authorization, signatures, actual
cookie values, personal data, sensitive headers or production endpoints.
No external request, signature generation, verification using credentials,
file write, decoded payload output or application code execution.

| Workflow | Developer problem addressed | Exact scope |
|---|---|---|
| multipart-parts | Does a recorded multipart upload part inventory disagree with declared field names, kinds, allowed media labels or cardinalities? | Normalized declared fields and part metadata only, never read/parse uploaded file contents or a multipart boundary. |
| query-multimap | Did saved form-query serialization bind different repeated names/values or order than explicitly expected? | Stdlib bounded query string parsing with strict percent/UTF-8 handling, optional exact pair order, no actual URL or query execution. |
| header-cardinality | Are declared singleton request/response headers duplicated or carrying conflicting recorded fingerprints? | Case-insensitive normalized header names, safe fingerprints only, declared required/singleton sets. No RFC-wide coalescing rules, raw header values or secret inspection. |
| coding-stack | Does recorded decode step order differ from the inverse of a declared ordered encoding stack, or fail to reproduce the expected payload fingerprint? | Explicit label sequences and safe digests. Never decompress or invoke a decoder tool. |
| uri-reference | Does offline relative URI reference resolution yield a different absolute URI than explicitly expected? | Python urllib URL join on local supplied HTTP(S) text, no request/DNS or origin policy security assessment. Exact declared URI equality; apparent origin change a cautious observation. |
| html-form-presence | Do saved form entry name counts agree with normalized control states for ordinary successful-control subset? | Text/hidden/checkbox/radio/select/submit, explicit disabled/checked/selected/activated state, no DOM/browser scan or framework behavior assumption. |
| canonical-receipts | Did two interoperability endpoints record differing canonical component membership/order or input digest before a signing/serialization boundary? | Safe component aliases and precomputed non-secret fingerprints only, no signature, key, authentication, network or cryptographic validation. |
| recurrence-calendar | Do saved occurrence dates agree with declared daily/weekly recurrence interval and count? | Gregorian date-only start/count, fixed daily/weekly intervals, not business-calendar offset or general iCalendar RRULE support. |
| bit-flag-contract | Is a recorded decoded flag set inconsistent with the explicit mask and unique power-of-two flag declarations? | Bounded integer mask, exact bit flags only, no permissions/auth claims. |
| tlv-frames | Does a selected bounded binary TLV-shaped snippet have incomplete declared record lengths or missing/repeated contract tags? | Explicit toy supported layout: unsigned one-byte tag, unsigned two-byte big-endian length and exactly that many opaque payload bytes. Not a universal TLV/BER parser. Never inspect/emit payloads. |

Actual local stdlib parsers are used for bounded snippets. No native
network protocol, upload, editor or external framework validation was run.

## Batch 10 — final concrete exchange and binding invariants

| Workflow | Developer problem addressed | Exact scope |
|---|---|---|
| payload-format | Is a selected received snippet incompatible with its expected content kind (e.g. HTML error page instead of JSON object)? | Bounded embedded Base64 bytes, strict JSON object/XML subset or explicitly labeled HTML/payload magic prefix checks. Not a full archive/parser validation or report auto-discovery. |
| json-patch-preconditions | Would sequential test/add/replace/remove scalar object-member operations fail a local saved-document precondition? | Narrow RFC6901 pointer/RFC6902-style object-member subset, strict typed scalar, simulated in memory only until first issue. No arrays/root/move/copy, output mutation or full patch application claim. |
| pivot-cells | Does a saved wide-to-long data reshape preserve each exact row/column cell identity and typed scalar? | Explicit wide row maps and normalized long cells, duplicate/missing/different cells; not a generic CSV row diff. |
| weighted-rate | Does a saved reported rate equal the exact pooled numerator/denominator fraction from explicitly selected groups? | Generic bounded counts and exact fractions, zero denominator uncertain; no averaging guessed, coverage/test metric or SLO computation. |
| topk-membership | Did a selected top-K result omit higher-scored identities or include below-cutoff identities? | Explicit exact decimal scores and selected ID set; equal cutoff ties explicitly unresolved, no model/scoring execution. |
| call-binding | Does a saved call's positional count and explicit keyword-name set bind to a declared Python-style SDK signature? | Explicit supported parameter kinds/default-presence, actual stdlib Signature.bind on opaque sentinel args; no source inspection/function import/execution, no argument values or runtime type checks. |
| delete-impact | Could a selected explicit proposed entity removal set include more declared cascades or encounter surviving restrict/set-null references? | Local saved logical entity/relation/policy graph, iterative declared cascade closure, unresolved references and policies; no SQL, real database deletion/constraint or authorization proof. |
| vector-clock | Does a claimed ordering/concurrency relation agree with the supplied recorded actor counter vectors? | Exact normalized vector order; absent actor means zero only where complete scope asserted, no wall-clock/causality guarantee. |
| chunked-utf8 | Could individually decoding selected UTF-8 chunks fail even though the complete concatenated stream is valid? | Actual bounded strict stateless versus incremental stdlib decoders, no network, no payload rendering or replacement characters. |
| positional-columns | Could same-size producer column and consumer parameter lists bind different named/type declarations by ordinal? | Explicit ordered name/type inventories, no SQL execution, type coercion/schema guessing or generic sorting/relative-order check. |

All 100 separately named workflow functions have controlled supported and
adverse examples executed through the source CLI; malformed controls
verify curated exit 2. They are distinct local diagnostic work candidates,
not 100 independently adopted product features or independently audited
native producer integrations. Unsupported semantics remain explicit.

## Cross-lane duplicate exclusion

The earlier isolated checkpoint 7031594 contained three distinct route
implementations which duplicated developer problems also owned by the
operations/timing lanes: `idempotency-receipts`, `stream-sequence`,
`watermark-lateness`. Their original evidence remains at that immutable
checkpoint, but they are deliberately removed from this lane's public
source route and counted catalog rather than added again. The same
developer problem is counted once. This child substitutes the independent
coordinate-axis, dense-array-layout and exact normalized probability-receipt
questions with new actual CLI fixtures. A fourth exact overlap,
`named-endpoints` (ops route-listener contract), is likewise excluded
from the later child and replaced by explicit broadcast-shape agreement,
a different array-operation compatibility question. Generic acknowledgement versus
multi-subscriber fanout acknowledgement remains pending independent
semantic deduplication: if considered the same developer problem do not
count both. No native tool or production adoption is implied.
