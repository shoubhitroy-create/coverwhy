# Experimental runtime telemetry comparison

**Does a new build appear to have different runtime behavior?** Compare two
already-saved typed metric snapshots or two saved OTLP trace JSON export
envelopes locally. This is an experimental source-checkout module, not a
published command, monitoring service, alert, live scraper, profiler, CI
gate, or replacement for Prometheus or a tracing backend. It never contacts
a service, runs workloads, changes configuration, or writes a report file.

## Quick start (synthetic examples)

From the checkout with Python 3.9 or newer:

```sh
python -m coverwhy_telemetry_changes metrics examples/telemetry/base.prom examples/telemetry/candidate.prom
python -m coverwhy_telemetry_changes metrics examples/telemetry/base.prom examples/telemetry/candidate.prom --same-scope --same-counter-epoch --elapsed-seconds 10
python -m coverwhy_telemetry_changes traces examples/telemetry/base.otlp.json examples/telemetry/candidate.otlp.json --same-scope
```

In the deliberately constructed metric example, the gauge changes from 2 to
5; the counter increases by 20 over the stated 10 seconds. The exact quotient
is 2 requests/second. The 95th-percentile rank of the 20 new histogram
observations lies above 0.5 seconds; its exact value and upper bound cannot be
recovered from these buckets. No interpolation or threshold prediction is
performed. In the synthetic trace example, the observed request span changes
from 15 ms / explicit OK to 70 ms / explicit ERROR. This is evidence about
two exported spans, not a population latency estimate or proven cause.

Use `--json` for the stable versioned diagnostic object. Exit 0 means a
diagnostic was produced, including unknown or changed observations, not a
passed gate. Exit 2 is invalid arguments or unreadable/unsupported input.
No diagnostic implies a healthy or unhealthy deployment.

## Metric snapshots

Use two UTF-8 exports you already have from the same measurement source. Do
not point the tool at a URL; only saved regular files are accepted. Supported
subset: Prometheus classic text with explicit `# TYPE` declarations before
their samples, or OpenMetrics 1.0 classic text with the terminal `# EOF`.
Supported types: gauges, counters, cumulative histograms. Prometheus counter
names are matched exactly to their declared TYPE; OpenMetrics counter sample
names use the declared family plus `_total`. Classic histogram samples use
`_bucket`, `_count`, optional `_sum`, and numeric `le` bounds. Buckets
must be explicitly ordered, unique and cumulative, and end in `+Inf`
whose count equals the histogram count. The optional OpenMetrics creation
sample is checked for changes. In Prometheus, a separately typed matching
`_created` gauge changing or disappearing also prevents a claimed increment;
this is a precaution, not independent proof of a reset.

Matching is exact family name plus all decoded labels, independent of label
ordering. Type or scope changes are separate observations, not matched
deltas. A family only in one snapshot is reported as present on that side,
not automatically fixed or newly introduced code. Untyped or unsupported
families are counted and excluded from the analysis; duplicate/ambiguous or
malformed recognized samples invalidate the diagnostic. Use `--metric NAME`
(repeatable) to choose exact family names locally without echoing them in the
report. Families may contain multiple label series; these remain separate,
never summed across labels or instances. Add `--label NAME VALUE`
(repeatable) to narrow to exact decoded label pairs; all requested pairs must
match. Do not put secrets in command arguments, which may be visible in
local shell history and process listings.

The no-attestation mode displays observations but no inferred change/rate.
`--same-scope` is YOUR assertion that target, workload, instrument,
collection, labels and measurement scope are comparable. `--elapsed-seconds`
is YOUR explicitly measured positive elapsed time, not guessed from file
metadata or timestamp fields. Gauges are two point observations, and their
difference is reported only with that scope and elapsed evidence.
`--same-counter-epoch` additionally attests a continuous counter and
histogram epoch across the whole interval. Only use it when you have
independent evidence of no reset. A decrease, loss/change of explicit
creation evidence, type/boundary change, or inconsistent interval buckets
makes the corresponding quantity unknown even with attestation. Two
monotonic sampled values alone cannot prove uninterrupted continuity.
Counter increments and their exact average per second are available only
with the three required assertions. The rate is an exact rational numerator
and denominator, not an integer-rounded approximation.

Histogram p95 values are **bucket intervals** of recorded observations.
The lower endpoint is exclusive; it is unbounded for the first bucket.
The upper endpoint is inclusive when finite and unbounded at +Inf (JSON null
in either unbounded slot). Compatible snapshots can also yield counts and p95
bounds for the *interval's recorded observations*, by subtracting cumulative
counts with scope, elapsed and epoch attestation. An empty histogram has no
percentile. Do not infer a precise p95, average, threshold miss, or cause from
these bounds. A change of bucket boundaries does not support interval
subtraction. Cross-format matching is not attested.

Excluded: summaries, native/exponential histograms, exemplars, sample
timestamps, NaN/infinite sample values, UTF-8 escaped metric names, native
protobuf/binary, remote read APIs, and arbitrary metric producer versions.
Some ordinary exporter dialects use these features. Use a supported
producer export rather than modifying raw values to make them appear valid.

## OTLP traces

Supply one saved UTF-8 JSON OTLP/HTTP `ExportTraceServiceRequest` envelope
per file: `resourceSpans` → `scopeSpans` → `spans`. The supported fields
are `resource.attributes` with string-valued service.name and optional
service.namespace, instrumentation scope name/version, span name/kind,
case-insensitive nonzero hex trace/span/parent IDs, integer enum status,
and fixed-64 unsigned nanosecond start/end times (decimal strings or
JSON integers). Omitted status is UNSET, not an explicit success.
Attributes, event text and status messages are not analyzed or rendered.
Missing/ambiguous service identity cannot form a comparison cohort.

Operation cohorts use exact service namespace/name, scope name/version,
operation and span kind. Different trace IDs in different runs are not
matched as the same request. `--operation SERVICE OPERATION` optionally
selects exact service/name pairs (repeatable); scope, namespace and kind
still stay separate. `--same-scope` asserts equivalent workload,
instrumentation and sampling. Counts, explicit ERROR/OK/UNSET and observed
nearest-rank p50/p95 span durations are reported; with attestation the report
also gives their numerical observed changes. A count change may be traffic
or sampling, not a changed error rate; durations describe only exported
spans, not population estimates or statistical significance.

Parent IDs are internally checked for duplicate, missing or cyclic
relationships; trace root absence/multiplicity, child timestamps outside a
recorded parent's interval, and sibling overlaps are reported as anomalies
or structure observations. Distributed clocks, concurrency, partial capture
and instrumentation semantics are not resolved. A complete-looking graph
does not prove complete capture, and a sibling overlap does not imply
exclusive wall time. No critical path, dependency cause, service availability
or fix is inferred. Multiple file-exporter NDJSON envelopes, older
instrumentationLibrarySpans layouts, symbolic enum strings, protobuf,
Jaeger-specific exports, arbitrary OpenTelemetry metrics/logs and span
attribute correlation are outside this supported subset.

## Privacy and bounds

Only comparison-local numbered series/operation slots, fixed vocabulary,
numeric evidence and bounded counts are printed. Names, pathnames, trace IDs,
label values, resource attributes, span messages and arbitrary source strings
are not echoed. **Numeric values, timestamps and counts may still reveal
sensitive information**; preview diagnostics privately before sharing.
Slot numbers depend on the selected snapshot pair and are not persistent
identifiers. Use one targeted family/operation to produce a report whose
meaning you can identify without sharing its name. There is no guarantee of
anonymity. No input writes or remote calls are made.

The 8 MiB per-file, line/sample/identity/JSON structure and numeric bounds
avoid unbounded interpretation; reports include at most 250 rows in JSON
and 20 in text, with omitted counts. Exact Decimal sample values and rates
are serialized as strings; large count/duration integers require exact
integer handling by consumers. JSON is single-document only.

## Validation scope

The checked-in samples are **synthetic**, not independent real-world usage.
Their supported shape follows the primary specifications:

- [Prometheus exposition text format](https://prometheus.io/docs/instrumenting/exposition_formats/)
- [OpenMetrics 1.0 text format](https://prometheus.io/docs/specs/om/open_metrics_spec/)
- [OTLP protocol encoding](https://opentelemetry.io/docs/specs/otlp/)
- [OpenTelemetry trace data model](https://opentelemetry.io/docs/specs/otel/trace/data-model/)

Automated tests cover the real standalone subprocess CLI, numeric precision,
unknown continuity, exact bucket brackets, label matching, duplicates,
partial trace structure, malformed input and privacy canaries. Native
exporter SDKs and production captures were not tested here; the module is
not a compatibility certification.
