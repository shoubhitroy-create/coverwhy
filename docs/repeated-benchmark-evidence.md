# Repeated-run performance evidence (benchstat and hyperfine)

Use this diagnostic when a benchmark change might be noise, rather than a
reproducible performance problem. It reads two native hyperfine exports or
a native benchstat comparison CSV that you have already produced. Unlike a
single saved benchmark-result comparison, it exposes repeated-run sample
counts and descriptive variability, and can interpret already-reported
benchstat statistical evidence under an explicit trust policy.

It does not execute commands, rerun benchmarks, compute p-values, upload
results, or enforce a CI gate.

## Quick start

From a source checkout:

```sh
python coverwhy_statbench.py --format hyperfine examples/statbench/hyperfine-before.json examples/statbench/hyperfine-after.json --effect-threshold 10
python coverwhy_statbench.py --format benchstat examples/statbench/benchstat-demo.csv --effect-threshold 15
```

For **trusted, externally supplied** benchstat statistical evidence, specify
your effect threshold, alpha and explicit matching environment declarations:

```sh
python coverwhy_statbench.py --format benchstat examples/statbench/benchstat-demo.csv --effect-threshold 15 --trust-p-values --alpha 0.05 --environment examples/statbench/declared-same.json
```

The included benchstat example is a native CSV generated from synthetic Go
benchmark samples, so its apparent statistical differences are illustrations,
not evidence of a real project change. Replacing the environment file with
`examples/statbench/declared-toolchain-drift.json` makes the matched comparisons
environment-drift/inconclusive even when p and effect thresholds are met.

A single hyperfine JSON provides sample summaries without a comparison
threshold. Two hyperfine JSONs use earlier then later. Benchstat always
expects one already-generated two-input CSV. All comparisons require an
explicit effect threshold (relative percentage, 0 to 10000). One input may
use `-` for stdin. Add `--json` to get structured records. A completed
diagnostic exits 0 regardless of suggested changes; invalid evidence exits 2.

## Five evidence capabilities

1. **Native benchstat comparison CSV:** handles the default two-input native
   table shape with before/after median, CI percentages, producer-reported
   delta (or suppressed/undefined), p cell and sample counts (including
   different n values). Tested against Go x/perf benchstat pinned at
   `v0.0.0-20261209194708-331cfee220ce`. A producer `~` does not mean the
   observed effect was zero. A missing p cell or a sample-count-only P cell
   is not evidence of p=0. Unsupported metric tables are counted, and
   geomeans are excluded because the benchmark set may differ.
2. **Native hyperfine repeated-run JSON:** reads seconds from `times`,
   requires per-run exit codes, recomputes median, mean, sample standard
   deviation and bounds, and rejects inconsistent summary fields. All
   successful samples are used; a nonzero exit invalidates the comparison
   rather than cherry-picking successful runs. Native user/system times are
   validated but not mixed with wall time. This works on actual native
   hyperfine 1.19.0 exports.
3. **Robust identity and spread:** hyperfine matches exact unique command
   labels plus their parameter maps (without exposing the labels). Equal
   labels alone do not establish equal executable/workload. Duplicate
   identities and only-one-side results remain distinct. Median, sample
   standard deviation and IQR use saved samples; IQR uses linear
   interpolation at index (n-1)*p. Fewer than six recorded samples per side
   is insufficient repeated-run evidence. This minimum is a heuristic,
   not a claim of statistical power. Benchstat supplies already-paired rows;
   duplicate identities within one table are withheld from comparison.
4. **Opt-in effect and statistical evidence:** a threshold crossing is an
   observed increase/decrease, not statistical significance. A benchstat
   advisory additionally requires user trust, explicit alpha (0 < alpha <
   1), finite reported confidence-range cells, reported sample counts ≥6
   each, producer numeric delta, an explicit reported p whose conservative
   upper rounding bound is strictly below alpha, and matching declared
   environment. Native benchstat p has three decimal places; therefore
   p=0.000 is not zero, and p+0.0005 (capped at 1) must be below alpha.
   No p-value is computed or fabricated for hyperfine. A zero baseline
   makes the percentage undefined. A trusted p-value does not prove
   causation, adequate experimental controls, or freedom from multiple
   comparison effects.
5. **Separate allocations and timing:** native benchstat time/op units
   (sec/op, s/op, ms/op, us/op, ns/op) normalize to seconds/op; B/op
   (allocated bytes per operation) and allocs/op (allocation count per
   operation) remain independent. Relative changes and ranked candidates
   are reported by metric with the producer's CI and sample-count evidence.
   Allocation counts are not peak memory and B/op is not RSS. Hyperfine
   wall time is seconds/run, never compared to time/op or allocation
   quantities. No throughput or peak-memory metric is claimed by this tool.

## Environment declaration

The optional environment JSON is supplied by the person who ran the
benchmarks, not inferred from command names:

```json
{
  "before": {
    "benchmark": "logical workload and invocation",
    "cpu": "machine and CPU settings",
    "toolchain": "compiler/runtime versions",
    "config": "benchmark options, dependency and environment configuration"
  },
  "after": {
    "benchmark": "logical workload and invocation",
    "cpu": "machine and CPU settings",
    "toolchain": "compiler/runtime versions",
    "config": "benchmark options, dependency and environment configuration"
  }
}
```

The four values must be complete and exactly equal for a statistical
advisory. A differing value makes matched evidence environment-drift /
inconclusive; missing declarations withhold the advisory. Values are never
printed. Do not make matching declarations if environmental differences are
known. Equal declarations are not independently verified and cannot establish
equal thermal state, load, scheduler or other unrecorded conditions.

## Evidence and scope limits

The example benchstat CSV is the actual output of the pinned producer
on a controlled synthetic 10-sample Go-format fixture: +25% recorded time,
+100% B/op and +100% allocs/op for one benchmark. Actual producer stderr
included all-equal sample warnings; the CSV alone does not retain those
warnings. Review real warnings, test assumptions, benchmark configuration,
selection and repeated comparisons before trusting statistical evidence.
Native output can change; the parser supports the demonstrated two-column
shape rather than arbitrary projection layouts.

The included hyperfine JSONs were generated by real hyperfine 1.19.0 from
seven repeated sleep-command runs per input. The named workload was
intentionally changed between demos and thus is only a wall-time example,
not a product performance claim. Hyperfine emitted outlier warnings during
development. A synthetic test also checks that a large outlier can change
the mean without changing the median; another confirms CPU user/system
values are not substituted for wall times. A synthetic +16.057% case with
declared compiler drift remains inconclusive; it is not a reproduction of
an external project's benchmark data.

Files are bounded at 16 MiB; CSV at 20,000 records and seven columns;
hyperfine at 2,000 result objects and 500,000 samples; JSON nesting 64
levels and two million structural elements. Malformed or duplicate JSON
keys, inconsistent supported CSV numeric cells, units, summary fields and
non-finite data fail closed. Unknown CSV metric tables are explicitly
unsupported. Position numbers refer to CSV records or hyperfine result
array positions (1-based); arbitrary names, commands, file paths and
environment values are withheld. No independent adoption, statistical
significance or source-code causation is established by these demos.
