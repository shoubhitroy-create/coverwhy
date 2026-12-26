# Diagnose changes in saved HTTP network captures

Compare two explicitly saved HAR 1.2 network captures from the same intended
browser workflow. This answers practical questions such as "why did the
request count grow?", "which endpoint became an HTTP error even though the
total error count stayed fixed?", "which recorded request got slower?" and
"which captured origin or response-size measurement changed?"

It does not send, replay or validate requests, resolve DNS, visit sites, open
a browser, read referenced files, infer causation, or implement a release
gate. Keep original HAR data private because it can contain credentials,
cookies, URLs with personal data, bodies, IP addresses and other secrets.

## Quick start

From a source checkout:

```sh
python coverwhy_http_changes.py examples/http-changes/synthetic-before.har examples/http-changes/synthetic-after.har --first-party-origin https://example.test
```

The included demonstration uses entirely synthetic HAR-shaped records for the
reserved example.test namespace. There are six earlier and seven later
requests, one HTTP error in each capture, but one matching request moved to
an HTTP error and another moved out of error. One endpoint has a recorded
latency increase, duplicated requests and changed-query variants are left
unmatched, and a newly recorded origin is outside the caller-declared origin.
These are not actual website requests or evidence of a network regression.

One file lists the available observations. Two files compare earlier then
later. One input may be `-` for UTF-8 JSON from standard input. Use
`--json` for structured output. Request slots are 1-based positions in the
input entry arrays; origin IDs are anonymous comparison-local numbers, not
raw names or hashes. Default and JSON reports never expose raw methods,
URLs, query strings, headers, cookies, bodies, IPs or hostnames.

Optional budgets are explicit growth limits, not default gates:

```sh
python coverwhy_http_changes.py examples/http-changes/synthetic-before.har examples/http-changes/synthetic-after.har --confirm-comparable --first-party-origin https://example.test --max-request-growth 0 --max-http-error-growth 0 --max-transfer-growth 100 --max-latency-growth-ms 20 --max-external-origin-growth 0
```

Exit 0 means an advisory report was produced even when a budget is exceeded.
Invalid or unsupported evidence exits 2. No runtime network access is used.

## Five diagnostic capabilities

1. **Bounded offline HAR import and privacy.** Accepts native-shaped HAR
   1.2 log metadata and HTTP(S) entry structures with a valid timezone-aware
   timestamp, request method/URL, response status/content, cache and timing
   objects. Missing measurement fields and -1 sentinel values remain
   unavailable; malformed required objects, invalid numbers and duplicate
   JSON keys are rejected. Private optional collections are only
   shape-checked, never interpreted/rendered. Raw values exist privately in
   memory while parsing; only minimized observations are intended to leave
   the process.
2. **Endpoint status drift.** Matches exact method, privately normalized
   scheme/ASCII host/default port and exact path/query text. A URL fragment
   is ignored; empty path becomes /. Query order, spelling and an explicit
   empty-query delimiter are retained; headers, cookies and body content are
   not compared. Exact duplicates are ambiguous, and unmatched query
   variants on both sides are separately identified rather than guessed.
   Observed status changes and HTTP error appearances/disappearances are
   counted even when net error count is unchanged. HTTP 4xx/5xx and recorded
   status 0 (no HTTP response) are separate observations. Only-before/after
   records are absent only from the supplied lists, not proof an endpoint
   was removed. Changed request-body size/presence limits timing
   comparability; matching size still does not establish equal content.
3. **Waterfall latency evidence.** Uses explicit per-request total time and
   individual recorded phases blocked/DNS/connect/send/wait/receive/SSL,
   in milliseconds. Unknown phases are not zero; a total need not be
   reconstructed from phases. A difference between a total and a fully
   available additive phase sum is a producer-evidence warning (0.1 ms
   tolerance). SSL is a subphase of connect and is not added again.
   Ranks matched observed total increases/decreases, and highlights the
   largest recorded additive phase increase when available, not a causal
   driver. Overlapping requests must not be summed as page load duration.
4. **Payload/transfer and cache observations.** Request and response
   header/body lengths, response content size, and optional producer
   `response._transferSize` extension are distinct measurements. The standard
   response body may be compressed; content.size is the producer-reported
   content length, often decoded. No difference is reinterpreted as
   transfer size or compression. Optional reported compression field
   inconsistencies are flagged, not used to estimate missing bytes.
   Aggregate deltas require all listed measurements known in both captures;
   measured subtotals and missing counts remain separate. Per-request
   measured changes are ranked within each supported byte metric. HTTP 304,
   redirect status, redirect-target-field presence, cache metadata presence
   and explicit disk/memory/service-worker flags are reported independently;
   zero transferred bytes is not inferred to be a cache hit, and redirects
   are not reconstructed into chains.
5. **Anonymous origin scope and budget advice.** Reports anonymous origin
   counts, origins recorded only before/after, and counts of origins and
   requests outside the explicitly declared `--first-party-origin` list.
   Origins are exact scheme/host/port, not registrable domains or proof of
   third-party activity. If no first-party origin is declared, outside-scope
   counts are unavailable. Budgets cover request-count growth, HTTP error
   growth, explicit transfer-extension byte growth, largest matched total
   latency increase and outside-origin growth. They remain unverified
   without caller attestation of the same intended scenario/scope. Observed
   page-count drift or unresolved page references makes scope unverified
   even when attested. Unknown metric totals, or incomplete matching for
   a within-latency-budget verdict, stay inconclusive. Attestation is not
   proof of trace completeness or consistent environment.

## Limits and producer validation

HAR records are capped at 16 MiB, 20,000 entries and pages, 64 JSON nesting
levels, two million structural elements, 4,096 entries per ignored private
metadata array, and 8,192 characters per URL. Durations are bounded exact
decimal milliseconds; byte counts/aggregate totals are bounded to 2^53-1
for exact JSON integer representation. Malformed or unsupported inputs fail
closed. Unsupported non-HTTP(S) URLs, non-ASCII hosts not already in ASCII
form, and URL-embedded credentials are rejected; no decoding or network
normalization is attempted. Literal paths and queries are not normalized
beyond the limited rule above, so equivalent spellings may remain unmatched.
Detail rankings retain up to 30 rows with exact totals and omitted counts.

The synthetic fixture checks were accompanied by an attempt to export a
native Chromium HAR against a localhost-only demo server. The environment's
Chromium wrapper had no underlying installed browser binary and the
Playwright browser cache was absent. Therefore the checked-in HAR examples
are transparently synthetic; native browser/export-tool compatibility
remains unverified. The offline analyzer itself does not depend on Chromium,
Playwright or any HTTP library/network connection.
