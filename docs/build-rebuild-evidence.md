# Diagnose saved build-rebuild and cache evidence (experimental)

Inspect two saved Ninja v5 build logs and optionally separately exported,
caller-normalized graph/cache evidence. The analyzer helps locate observed
outputs, longer latest recorded intervals, appended records and opaque
command hash changes; it never runs Ninja, compilers, shell commands, opens
build scripts, scans the build tree, fetches cache data, or asserts a build
rebuild cause.

From the source checkout:

```sh
python coverwhy_build_changes.py examples/build-changes/before.ninja_log examples/build-changes/after.ninja_log
python coverwhy_build_changes.py examples/build-changes/before.ninja_log examples/build-changes/after.ninja_log --before-meta examples/build-changes/before.json --after-meta examples/build-changes/after.json
python coverwhy_build_changes.py examples/build-changes/before.ninja_log examples/build-changes/after.ninja_log --before-meta examples/build-changes/before.json --after-meta examples/build-changes/after.json --json
```

The example files are explicitly synthetic, not observed production builds or
independent users. They illustrate:

* Three unique output records in the first saved log, five records and four
  distinct outputs in the second. Under the declared matching lineage and
  exact parsed-record prefix, two appended records are observed: one for a
  previously observed output and one newly observed output. This is not a
  count of independent command executions.
* The previously observed output has a latest recorded interval of 10 ms
  versus 40 ms, and its recorded hash value changes under the declared
  compatible context. Other outputs have historical records still present.
* The first single-invocation declaration permits observed interval
  calculations: 20 ms span/union and overlapping output records; the
  second accumulated log is **not** interpreted as one invocation. Two
  records with identical times/hash/restat may be multiple outputs of one
  command or coincident commands, not independent executions.
* The separately declared graph has an extra dependency, a changed dependency
  kind, one explicitly missing referenced input and a cycle. Explicit cache
  observations move from two hits to one hit and two misses.
  The hit fraction among explicit hit/miss records changes by -2/3. The
  appended output identities co-occur with graph changes/cache misses/hash
  changes; no causal relationship is established.

## Native input semantics and limits

This implementation supports the actual **Ninja log v5** field layout only.
Its source was checked against the official Ninja v1.11.1
[build log reader/writer](https://github.com/ninja-build/ninja/blob/v1.11.1/src/build_log.cc)
and [builder timing/recording implementation](https://github.com/ninja-build/ninja/blob/v1.11.1/src/build.cc),
as well as the [Ninja manual](https://ninja-build.org/manual.html#ref_log).
The source establishes that recorded elapsed fields are build-relative
milliseconds, successful edge recording produces output records, prior
records may be appended and later compacted, and the fifth v5 field is a
hexadecimal command hash. The third mtime/restat field is deliberately
treated as an opaque integer, not epoch time or cache age.

The UTF-8 text header is `# ninja log v5`. Each newline-terminated row has
exactly five tab-separated fields:

```text
start_ms<TAB>end_ms<TAB>opaque_restat_mtime<TAB>output_path<TAB>opaque_hex_command_hash
```

The first two fields are bounded nonnegative signed-32-bit values in
milliseconds, with end >= start. The mtime field is signed-64-bit, and the hash
is hexadecimal up to unsigned 64 bits. v4, v6, v7 and other versions are
rejected rather than guessed. There is no rehashing, assumption about hash
algorithm across producer versions/builds, or use of a hash as proof that
commands differ/are identical. Only caller-declared compatible
`hash_context_id` permits labelling observed hash value drift as comparable.
Without it, literal numeric hash-value differences may be recorded but not
interpreted as compatible command-hash changes. Raw values are withheld.

Output path identities are exact UTF-8 decoded text; no path normalization,
filesystem lookups or case folding. Repeated output names are valid
in historical logs. The latest record is the last saved record for that exact
output, not the one with numerically largest timestamp. Identical repeated
rows can be repeated records or indistinguishable histories; they are not
deduplicated as independent commands. An absent output record is not proof
of cache hit, deleted file, skipped target, or failure. Ninja's log does not
reliably encode invocation boundaries. Timestamps from different invocations
are not a build timeline.

The exact parsed-record prefix test compares private output identities and
all numeric record fields, not byte formatting. Only a caller-declared same
scope and nonempty matching lineage plus this prefix allows suffix record
counts. If log compaction/rewrite or another capture breaks the prefix, append
evidence is unavailable. Zero appended rows does not prove a cache hit.
Latest per-output durations remain descriptive historical observations even
when no single-run timeline is available.

Timeline span, interval union and overlap are reported only when the
caller declares a one-invocation capture and output records do not repeat or
appear out of completion-time order. Zero-length intervals are valid but
contribute no duration. Overlap is between **output records**, not unique
commands or runner concurrency. Coincident times/hash/restat can come from
a multi-output edge or distinct coincident edges; they are not merged as
a verified command. Neither sum nor union is a complete build's elapsed
wall time or CPU work. The tool does not infer critical paths.

Ninja was not installed in the validation environment; native producer
execution could not be verified. The tests use the documented v5 layout
with synthetic recordings, not a claimed native producer run. The analyzer
does not install or launch Ninja.

## Optional caller-normalized evidence manifests

The optional `--before-meta` / `--after-meta` inputs are explicit JSON files
written by your data exporter or manually prepared. They are not Ninja
build scripts, Graphviz graphs, or raw cache tool output. Example:

```json
{
  "version": 1,
  "scope_id": "same-selected-build-scope",
  "log_complete": true,
  "single_invocation": false,
  "lineage_id": "same-physical-build-log-history",
  "hash_context_id": "compatible-producer-and-hash-context",
  "graph": {
    "complete": true,
    "targets": [
      {"output": "obj/a.o", "dependencies": [
        {"input": "src/a.c", "kind": "explicit"}
      ]}
    ],
    "inputs": [{"input": "src/a.c", "present": true}]
  },
  "cache": {
    "complete": true,
    "source_id": "my-cache-producer",
    "schema_id": "my-normalized-events-v1",
    "records": [
      {"id": "compile-a", "target": "obj/a.o", "outcome": "miss", "key_id": "opaque-key"}
    ]
  }
}
```

Scope, lineage and producer context IDs are caller declarations, never
authenticated facts. An explicitly different scope causes paired output
comparison to abstain. `log_complete` describes the selected saved log,
not whether every target executed. Graph/cache objects and the two optional
context labels may be omitted without pretending the unavailable evidence
is clean.

### Graph observations

Use explicit output paths and external inputs, with unique identities.
Dependencies are declared target-to-input edges of kind `explicit`,
`implicit` or `order_only`; validation edges and other graph semantics are
unsupported. Duplicate/ambiguous dependency identity on a target is rejected,
including conflicting kinds. No dependency graph is inferred from Ninja output
logs. Edge changes are calculated between matching caller-declared scopes:
newly observed edges, edges only present in the former export, and kind
changes are separate; no real graph deletion is asserted from partial export.
Cycles use iterative strongly connected components of the explicit target
graph, not downstream blocked-node counts. An explicitly referenced external
input with `present: false` is a caller-declared missing input. A missing
declaration or `present: null` is unknown and reported separately. The tool
does not verify a file's existence. A declared target without a saved
log output record is not automatically missing or cached.

### Cache observations

Provide distinct observation IDs and exact target labels from one saved
normalized cache source/schema. Outcomes: `hit`, `miss`, `invalidated`,
`bypassed`, or `unknown`. One record is one explicitly supplied observation,
not necessarily one Ninja execution. An invalidation is not automatically a
miss; unknown/bypassed/invalidated do not enter the hit fraction denominator.
Hit fraction uses an exact numerator and denominator of explicitly observed
hit/miss events. Aggregate differences require both caller-declared complete
cache exports, exact same source/schema and same scope. Partial compatible
exports still permit exact matched-record observations, but no aggregate rate
delta. Unknown/missing observations are never inferred as hits. Exact observation
IDs on different targets are not compared; optional explicit opaque key IDs
may show recorded key change, not cache key content. Source/context IDs are
not emitted. Records whose target has no matching saved output are counted,
not interpreted as an actual cache result inferred from build absence.

When lineage prefix evidence is available, the report also shows exact output
identity overlap between appended records and compatible recorded hash drift,
declared dependency changes and explicit after-export miss/invalidation
records. This is **co-observation only**, not a causal connection: sources can
cover different work, invocations or time ranges.

## Privacy, bounded behavior and verification

Output and dependency paths, graph/input/cache identifiers, cache keys,
recorded hashes, raw restat timestamps and source file paths are withheld.
Ordinal output slots follow first appearance in baseline log, then candidate,
then explicitly supplied graph/cache identities. Relevant log line and
manifest position references support local review without exposing names.
Counts, timing and graph properties may still reveal confidential
information. Review before sharing; withholding names is not anonymization.

Each Ninja log is bounded to 8 MiB, 100,000 records, 40,000 distinct outputs,
8,192 bytes per record and 2,048 UTF-8 bytes per private identity. A truncated
final record, unexpected field count, unsupported version, malformed numbers,
invalid UTF-8 or bound violations abort, not a silently partial result.
Normalized metadata uses the existing strict duplicate-key bounded JSON
loader (8 MiB), up to 20,000 graph targets, 40,000 external inputs, 100,000
dependency edges or cache observations per manifest. Inputs are selected
regular local files; one redirected stdin input is allowed. No network,
filesystem scanning, input mutation, extraction, command invocation or repair.
Exit 0 means a report was produced, not that a build or cache is healthy;
malformed input or ordinary output failure returns 2.

Tests cover malformed input and caps, historical duplicate output records,
prefix attestation/rewrite, exact per-output duration and randomized interval
union/overlap arithmetic, a 5,000-node graph, exact SCC versus downstream nodes,
explicit cache outcome and rational comparison, privacy canaries and the
source CLI.
