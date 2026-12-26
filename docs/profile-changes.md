# Offline profile-change diagnostic (source preview)

Is a hot path now taking a much larger portion of recorded profile weight, or
did the producer simply collect more samples? Which leaf or inclusive frame
changed? Did the export report more allocation traffic or more live bytes at
capture? This standalone preview answers those questions from **two explicitly
saved reports**. It does not collect a profile, inspect source trees, run
binaries, load pickled/marshaled `pstats`, install a profiler, or call a service.

## Try it

From the preview checkout (Python 3.9+, standard library only):

```sh
python -m coverwhy_profile_changes examples/profile-changes/base.folded examples/profile-changes/candidate.folded --metric samples --show-frames --attest-comparable-scope --stack-share-increase-pp 10
```

The supplied sample-count examples are deliberately synthetic: 100 vs 200
recorded samples does not prove a slowdown. The new
`request;revalidate;query;wait` stack has 60 of 200 samples, an observed
share increase of 30 percentage points. Its new frame `revalidate` is
inclusive-only (zero self weight). The preexisting
`request;query;wait` stack moves from 50% to 20%. The advisory requests
review because the selected 10 pp threshold was exceeded; status is not
a CI gate and the successful comparison exits 0.

Remove `--show-frames` for private-by-default output; stable, comparison-local
aliases replace exact frame spellings. Add `--json` for structured output.
Even anonymized weights, shape and ordering can be sensitive. This is not a
general-purpose anonymizer.

## Inputs

Each input is a UTF-8 local regular file, with the same explicit metric. For
folded text choose one `--metric` for both files. The accepted folded-stack
subset has one root-to-leaf stack of semicolon-separated nonempty frame
spellings, one or more ASCII spaces/tabs, a **positive integer weight**, and a
newline per record. Unix and CRLF line endings work. Internal spaces in a
frame are valid; ambiguous surrounding whitespace, controls, embedded
newlines, blank/zero-weight records, decimals, comment headers and a missing
final newline are rejected. Identical ordered stacks aggregate by integer sum;
frame spellings are case-sensitive and not path-normalized. The analyzer
cannot verify whether the unwinder omitted frames or two exported names refer
to the same function. Folded text has no missing/empty-report metadata, so an
empty folded file is rejected. Declare partial input with `--baseline-partial`
or `--candidate-partial`.

The alternative strict **CoverWhy interchange** JSON is not a claim of native
pprof/speedscope/Chrome profile support. Encode explicit semantics and
completeness as follows; numeric weights must be positive integers. Repeated
records aggregate. A deliberate empty `stacks` list is representable (there
is no meaningful share with zero total). Duplicate keys, unsupported fields
and non-integer weights are rejected. The JSON declaration of completeness
cannot be upgraded by CLI flags; partial flags can only downgrade it.

```json
{
  "schema": "coverwhy-folded-profile-v1",
  "metric": "retained-bytes",
  "complete": true,
  "stacks": [
    {"frames": ["handler", "allocate"], "weight": 4096}
  ]
}
```

Default format detection chooses JSON only when the first non-whitespace
byte is `{`; otherwise choose folded text. Force `--format folded` for a
text frame starting with `{`. JSON and folded text can be compared if
metric, frame conventions and scope are comparable, but no conversion is
inferred. The accepted units are:

| Metric | What the weight explicitly measures |
|---|---|
| `samples` | Number of recorded observations (never elapsed seconds) |
| `cpu-time-ns` | Reported CPU-time nanoseconds, not wall time |
| `allocated-bytes` | Recorded cumulative allocated bytes |
| `allocated-count` | Recorded cumulative allocation events |
| `retained-bytes` | Reported live/retained bytes at capture |
| `retained-count` | Reported live/retained allocation count at capture |

The four memory measures are intentionally independent. A retained increase
does not establish a leak, allocation traffic does not establish live memory,
and neither establishes process RSS, peak memory, or retention duration.
Integer counts and byte/time units are not silently converted. An explicit
JSON metric conflict or differing metrics is an error.

## Evidence and interpretation

- Totals are sums of recorded weights; a share is a record's weight divided
  by its own snapshot total. More observations can change totals without
  changing the distribution. Equal shares can conceal larger absolute
  reported allocation/CPU weights; both views are shown.
- Self means the explicitly reported leaf. Inclusive weight counts each frame
  once within a stack, even if recursion repeats it. Inclusive frame
  attributions overlap, so never sum them as though they were disjoint.
- Hot stacks are exact ordered identities; ranks show share increases and,
  separately, positive absolute weight growth. A stack newly/no longer
  observed is present/absent among exported positive records, not proof that
  a function started/stopped executing. The largest movements include drops.
  `--top 1..100` limits display only, not aggregate counts or advisory checks.
  Ties are deterministic. Six-place display percentages are rounded; ordering
  and threshold comparisons use exact rational arithmetic.
- No threshold is a default pass/fail decision. If the caller chooses
  `--attest-comparable-scope`, they attest the same intended measurement
  scope, workload/exposure, sampling settings, profile completeness and
  identity conventions (rather than the analyzer independently proving
  equivalence). Explicit partial data keeps scope inconclusive. Without
  attestation the output is useful descriptive evidence, not a candidate
  regression verdict. A sampling/exposure/workload mismatch, differing
  call-stack unwind depth, inlining, renamed/ambiguous symbols or missing
  exports remain limitations.
- Optionally select `--stack-share-increase-pp N` (0–100 percentage points)
  and/or `--total-increase-percent N` (0–1,000,000 percent). A strict excess
  triggers a **review request**, never a performance/security gate. Total
  sample counts are not applicable to the total increase advisory. Undefined
  baseline/denominators and unattested/partial scope are inconclusive.
  Absolute totals for CPU/allocations/retained memory require comparable
  measurement/workload/exposure and capture semantics. A within-threshold
  status is not a proof of safety, performance equivalence or statistical
  significance. No p-values, confidence intervals, wall-time conversions or
  causality are invented. `--json` emits integer recorded weights and decimal
  strings (or null) for fractional percentages. Exact arithmetic is used
  before six-place rendering, including tiny increases displayed as zero.

Error status is 2 with generic private-safe diagnostics. A successfully
rendered report is exit 0, including selected review requests and inconclusive
scope. All input paths and raw frame spellings are omitted by default; opt-in
frame output escapes names and only includes frames referenced by the
displayed detail rows. Treat opt-in output as private.

## Controlled measured example (not a general profiler)

The optional producer script generates four fresh local files with explicitly
named, disjoint CPU intervals measured using Python's thread CPU clock and
actual live allocation tracebacks/bytes captured with the standard-library
`tracemalloc` snapshot. It uses deliberately different synthetic work and
allocation amounts, only reports selected scopes, and will not overwrite an
existing output directory. If a platform's thread CPU clock is too coarse
for a short interval, the controlled workload doubles within an explicit
attempt bound until the clock actually advances. The measured interval
includes all those attempts; no artificial positive timing is substituted. It neither accepts arbitrary executable code nor
profiles a real application. Runtime CPU values vary each run, so there is
no predetermined timing assertion.

```sh
python examples/profile-changes/generate_controlled.py profile-preview-new
python -m coverwhy_profile_changes profile-preview-new/cpu-before.json profile-preview-new/cpu-after.json --json
python -m coverwhy_profile_changes profile-preview-new/retained-before.json profile-preview-new/retained-after.json --json
```

The two types intentionally cannot be combined. Inspect real recorded
weights, note that the local experiment uses different amounts of synthetic
work, and do not attest equivalent production workload based on this example.

## Bounded scope and validation

Each input is capped at 8 MiB, 50,000 records, 25,000 exact unique stacks,
50,000 unique frames, 500,000 frame occurrences, 128 frames per stack,
1,024 UTF-8 bytes per frame and 64 KiB per folded row. Positive integer
weights and total are capped at 2^53−1 for lossless JSON integer values.
JSON nesting/structural complexity is bounded before decoding. Explicit
regular files only; symlinks, nonlocal URI/UNC paths and special files are
rejected. The reader detects ordinary replacement/metadata changes during
read, not a cryptographic or hostile-filesystem guarantee. The pure
`parse_profile` and `compare_profiles` APIs are for caller-controlled
parsed snapshots.

Standard-library tests cover exact duplicate/recursive weights, independent
randomized arithmetic, metric mismatches, privacy, malformed and adversarial
inputs, partial/empty evidence, threshold rounding boundaries and actual
controlled producer exports. No native py-spy, perf, pprof, speedscope, JFR,
or OS-specific profiler integration is claimed. This is a separate source
preview, not part of the production CLI or installed distribution.
