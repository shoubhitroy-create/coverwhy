# Find performance changes in saved benchmark results

You already ran benchmarks, and now you have two JSON files. This diagnostic
shows which like-for-like timings became longer or shorter, by how much, and
where the evidence is insufficient. It does not execute benchmarks, contact
a server, require a token or decide whether CI should pass.

## Quick start

From a source checkout, try the included **synthetic** examples:

```sh
python coverwhy_benchmarks.py --format pytest-benchmark --threshold 10 examples/benchmarks/pytest-before.json examples/benchmarks/pytest-after.json
python coverwhy_benchmarks.py --format google-benchmark --threshold 10 examples/benchmarks/google-before.json examples/benchmarks/google-after.json
```

Both describe a recorded timing increase of 25% and a decrease of 20%, using a
10% threshold. These fixture values illustrate the arithmetic; they are not
benchmark results from the CoverWhy repository.

For real inputs, export native pytest-benchmark JSON or Google Benchmark JSON
from two runs of the corresponding benchmarks and substitute those saved
files. A single file lists available timings without requiring a threshold.

```sh
python coverwhy_benchmarks.py --format google-benchmark --clock cpu --threshold 10 before.json after.json --json
python coverwhy_benchmarks.py --format pytest-benchmark before.json
```

One input may be `-` for UTF-8 JSON from standard input. Names, host details,
URLs and commit information are withheld by default. Positions are 1-based
indexes into the original benchmarks array; a Google repetition group uses
its first timing row's position. Use `--show-names` only for a private local
diagnosis. It intentionally includes raw benchmark identity text (escaped for
display). Review output before sharing it.

Exit 0 means an analysis was produced, **not** that performance passed a gate.
Invalid input exits 2. Comparison requires an explicit percentage threshold
from 0 to 10000, with equality to the threshold counted if the timing changed.

## Five diagnostic capabilities

1. **pytest-benchmark import:** reads native full node IDs and statistics in
   seconds, enforces positive round/iteration counts and consistent
   minimum/median/mean/maximum, distinguishes unavailable spread, and checks
   reported bounds/median against raw samples when present. A known elapsed
   timer is required for comparison (perf_counter, monotonic or time, including
   qualified aliases). Unknown/custom/CPU timers are not treated as wall
   time. Different recognized elapsed timer sources are not compared.
2. **Google Benchmark import:** reads native iteration and aggregate rows,
   uses exact decimal conversion of ns/us/ms/s, keeps producer-reported
   real_time and cpu_time separate, and groups raw repetitions by explicit run
   name and thread count. A single iteration row is a reported per-operation
   run average; multiple repetitions use a median of run averages and sample
   standard deviation, **not** a median/stdev of individual operations.
   Native aggregate-only median + declared repetition count can be compared
   with a matching raw-repetition median. Incomplete/errored/skipped rows,
   duplicate repetition indexes and inconsistent median aggregates are marked.
   Percentage, complexity and RMS aggregates are not per-operation durations.
3. **Identity and drift:** matches exact unique pytest full node ID or Google
   run name plus thread count. Renames, ambiguous identities, incompatible
   clocks/statistic bases and missing thread counts are not guessed. Results
   distinguish comparable pairs, ambiguous groups, unavailable pairs and
   entries present only in one file. Absence from the selected file says
   nothing about whether a benchmark was deleted.
4. **Threshold and variability:** computes the relative timing difference
   from the previous observation. Classification is calculated before decimal
   display rounding. Zero baseline has no defined relative change. When
   standard deviations are available, an overlap/separation marker for
   descriptive median ± standard deviation bands warns about observed spread;
   those are not confidence intervals and do not establish significance.
   Changed shared selected machine metadata is reported without exposing its
   values. An explicit recorded mismatch makes all usable matched timing
   pairs **environment-drift/inconclusive**: the numeric movements remain
   visible as observations, but are not ranked or counted as regression,
   improvement or within-threshold candidates. Even identical metadata does
   not guarantee a comparable workload or machine state; missing metadata
   remains unverified.
5. **Actionable report:** ranks the largest threshold-crossing relative
   increases/decreases, shows previous/current timing, descriptive spread,
   sample counts in JSON, and names only on explicit request. Text is concise;
   JSON includes all bounded entries/pairs and up to 20 entries per ranking.
   Seconds and percentage values are decimal strings to avoid binary float
   loss. A threshold crossing is a candidate for investigation, not proof of
   an actual regression.

## Evidence boundaries

The Google `--clock wall` option selects the producer's **real_time** field,
which can include manually submitted timing when the benchmark uses manual
timing. CPU time is selected separately with `--clock cpu`. pytest-benchmark
support is currently elapsed-timing-only and requires the native timer
metadata above. The tool does not infer active work, causal changes, repeated
commit history, confidence intervals, statistical significance, throughput or
memory regressions.

Inputs are bounded at 16 MiB, 20,000 rows, 2,000 identities, 500,000 raw
pytest samples, 64 JSON nesting levels and two million structural elements.
Durations must be nonnegative and, aside from zero, lie between 1e-24 s and
366 days. A malformed/duplicate JSON key or unsupported timing unit fails
closed. Native Google aggregate rows require explicit run_name. A benchmark
run may include environmental variation; run repeated controlled trials
before drawing conclusions about a threshold crossing.

During development the module was exercised on actual pytest-benchmark
5.3.1 exports (two parameterized Python benchmarks, 7 rounds of 10
iterations), and actual Google Benchmark 1.9.4 native exports with 4 repeats,
aggregate-only and single-run modes. The real_time comparison and CPU fields
were checked on those exports; CPU-clock selection was also tested with
independent fixtures. A manually supplied timing fixture produced a known
25% real_time change. Its manual timing values do
not represent measured runtime or adoption.
