# Saved runtime diagnostics (isolated source preview)

This additive preview is intentionally **not** registered in the existing
installed launcher, editor, browser, or release package. From the reviewed
checkout, use Python 3.9+ (standard library only):

```sh
python -m coverwhy_runtime_diagnostics catalog
python -m coverwhy_runtime_diagnostics cgroup-cpu-throttling examples/runtime-diagnostics/cgroup-cpu-throttling.json
```

Numbered workflow rows retain historical batch positions; gaps are intentionally pruned overlaps, not available routes. The catalog and manifest are authoritative.

The only input is one explicitly selected regular local UTF-8 JSON file, at most
4 MiB. This preview does not read `/proc`, cgroup, a cluster, live metrics or
credentials itself; never supply secret-bearing snapshots. There are no tool
executions, network requests, active probes, package downloads, mutations,
or CI gates. A successful diagnostic exits 0, including uncertainty; invalid
evidence/inaccessible input exits 2. A closed stdout pipe is handled separately
from ordinary output failures.

## Evidence contract

All examples in [examples/runtime-diagnostics](../examples/runtime-diagnostics)
are controlled, **synthetic saved observations**, not a native exporter or
production incident record.

```json
{
  "schema": "coverwhy-runtime-evidence-v1",
  "workflow": "cgroup-cpu-throttling",
  "complete": true,
  "same_scope": true,
  "data": {"before": {}, "after": {}, "elapsed_ms": 1000}
}
```

Route-specific examples show every required field. `complete` and
`same_scope` are explicit caller declarations, not verified. The latter
requires matching intended entity/instance, producer semantics, collection
scope and elapsed window/clock. Set either false where that cannot be asserted.
Numeric counter comparisons are withheld on unattested scope, resets,
missing exact identities, or incompatible accounting. Individual current
observations remain useful even when the overall status is inconclusive.
`elapsed_ms` is a positive explicit elapsed duration (not derived from raw
timestamp differences) up to 31 days. Negative integers, unsupported fields,
duplicate keys/identities, unbounded structures, floating and non-finite JSON
numbers are rejected unless route-specific signed handling is documented.
Inputs use lossless integers ≤2^53−1. Exact integer computations exceeding
that bound in output are decimal strings. Fractional ratios are displayed as
six-decimal strings or null for unavailable denominators. No status means
healthy, release-ready or safe.

Named evidence entities are exact privately matched and represented with
comparison-local slot numbers only. Raw paths, filenames, arbitrary user
strings, log lines and device identifiers are omitted. Numeric values,
counts and categories can still disclose context. Review output before
sharing; it is not an anonymizer. Only fixed workflow names and known
metric categories appear in default reports. Local read race checks detect
ordinary changes, not malicious filesystem races.

## Batch 1: operating-system and cgroup runtime accounting

| # | Workflow and saved evidence fields | Distinct question answered and limitations |
|---|---|---|
| 1 | `cgroup-cpu-throttling`: cgroup v2 `cpu_stat` raw key/value text and `cpu_max` quota+period | Delta throttled periods / observed periods, observed CPU rate, quota change; cumulative throttle duration is not wall share. |
| 2 | `cgroup-memory-events`: v2 `memory_events`, current/max/high byte gauges (use `"max"` for no finite limit) | Did high/max/OOM/kill counters increase despite similar current bytes? The events are not task IDs or causal proof. |
| 3 | `linux-pressure-stall`: explicit CPU/memory/I/O PSI text | Absolute observed stall-time deltas from cumulative microseconds; distinguish some/full pressure; reject impossible overlap/range, no summing resources. |
| 4 | `linux-disk-activity`: saved Linux `/proc/diskstats` 11/15/17-data-field layouts | Per matching device completed I/O counts, transferred 512-byte sectors, mean recorded ticks/op, I/O tick vs weighted tick, in-flight gauge; no delay distribution. |
| 5 | `linux-network-interface-errors`: saved `/proc/net/dev` 16 counter columns | Match exact interfaces and find receive/transmit drop/error deltas separately, not inferred packet losses or cause. |
| 6 | `process-fd-pressure`: explicit open descriptor count, own soft/hard limit (null unknown, `"unlimited"` unbounded) | Contrast actual gauge to the process's own open-file limit; rejects invalid limits, not FDSize or process leak proof. |
| 7 | `linux-memory-headroom`: `/proc/meminfo` MemTotal/MemAvailable/SwapTotal/SwapFree kB | Kernel-estimated headroom and occupied swap; capacity drift invalidates before-after comparison; not swap traffic. |
| 8 | `linux-vm-reclaim-paging`: explicit base/head `/proc/vmstat` counters and page-size bytes | Observe swap pages/bytes, major faults and selected direct/kswapd scanning/stealing; not assumed latency or reclaim cause. |
| 9 | `linux-cpu-tick-mix`: saved `/proc/stat`, 10 CPU tick fields | Exact tick shares (user excluding guests, guest, system/IRQ, idle, iowait, steal), no guest double-count; CPU changes/reset unknown. |
| 10 | `filesystem-block-inode-pressure`: explicitly saved statvfs-like integer inventory by matching ID | Compare caller-available block and inode headroom, separate reserved free space, capacity drift and unknown inode counters; no filesystem scan. |

The native text subsets follow Linux kernel accounting conventions. These
synthetic examples and direct source invocation tests do **not** demonstrate
native OS collection, every kernel version, real application workloads or
native Windows/macOS execution. Incompatible text layouts fail rather than
invent fields. A zero denominator stays unavailable, not zero utilization.

## Batch 2: observed service reliability, queue and admission behavior

For these workflows `window` contains explicit inclusive boundary values
`start_ms`, `end_ms` in a single caller-attested clock, ≤31 days. Intervals
represent half-open segments [start,end); touching intervals are not
overlapping. No timestamp is a claim of UTC or actual wall clock. Where
a derived event comparison requires common clocks/complete observed scope,
unattested evidence is inconclusive. Synthetic records have no external
requests, real user identities, secrets or production effects.

| # | Workflow | Distinct problem and supported evidence |
|---|---|---|
| 11 | `availability-intervals` | Reconcile explicit up/down/unknown segments; gaps unknown, no unsupported uptime claim. |
| 12 | `request-error-budget` | Exact observed request-based SLO error-budget consumption and burn against supplied objective-millionths and disjoint observed windows; unknown outcomes/gaps suppress whole-window verdict. |
| 13 | `request-retry-amplification` | Group caller-named logical operations and explicit attempts; detect ordinal gaps, prior success contradictions, eventual success vs terminal failure and unresolved operations. |
| 16 | `circuit-breaker-dwell` | Track recorded closed/open/half-open/unknown dwell and reopen transitions using explicit ordered state changes; no inferred endpoint availability. |
| 17 | `cache-miss-overlap` | Find concurrent saved backend fetch intervals for the same cache key; exact interval union vs summed work, not inferred stampede cause. |
| 18 | `connection-pool-acquire` | Compare listed checkout wait distribution, actual timeout waits and observed peak borrowed intervals with explicitly recorded capacity. |
| 19 | `rate-limit-window-accounting` | Inspect disjoint fixed admission windows, admitted vs explicit limit and independently observed limited/other/unknown decisions; not token-bucket inference. |
| 20 | `deadline-propagation` | Inspect exact parent-linked operation deadlines, late completion, child deadline extending parent and invalid/missing/cyclic links, without assuming a causal trace. |

Each route has a checked-in JSON fixture and independent exact numerical
assertions, route-specific invalid-input test via the real module command,
scope/partial warnings, and private identifier controls. No native exporter
integration is claimed for the intentionally narrow caller-built event schemas.

## Batch 3: execution and memory runtime observations

| # | Workflow | Distinct problem answered |
|---|---|---|
| 21 | `gc-pause-observed-time` | Union of explicitly stop-the-world pauses versus concurrent GC intervals; recorded pause distribution, overlap, generation; no wall-time double count. |
| 22 | `post-gc-retention-trend` | Compare live/used heap gauges after ordered completed full GC cycles at compatible recorded capacity; retention trend not a leak. |
| 24 | `lock-wait-contention` | Recorded per-exclusive-lock acquisition waits and timed-out waits; detect overlapping purported exclusive holders, not guessed owner/deadlock. |
| 25 | `thread-wait-state-drift` | Paired stable thread identities' sampled state transitions and unmatched scope; point observations, not dwell duration. |
| 26 | `process-context-switch-mix` | Native saved process status voluntary/nonvoluntary context-switch counter deltas and observed fractions; stable process identity asserted, no inferred cause. |
| 27 | `cgroup-task-limit-events` | Task gauge vs pids.max and recorded pids.events max delta including transient limit hits not visible in snapshot alone. |
| 28 | `syscall-error-accounting` | Exact paired aggregate syscall call/error fractions by private identity; no syscall execution or assumed application failure. |
| 29 | `process-memory-accounting` | Saved smaps_rollup RSS/PSS/private clean+dirty/swap differences; shared versus proportional resident accounting, no cross-process sum. |
| 30 | `async-task-lifecycle` | Explicit parent/task records show non-detached child continuing beyond parent's finish or unfinished at capture end; validate missing/cyclic parents, no claimed leak/cancellation. |

The examples use controlled schema-shaped saved events or Linux text subsets.
No profiler, real scheduler, service, or runtime task was invoked by the
analyzers; the evidence is not a native production capture.

## Batch 4: stream processing and distributed coordination evidence

| # | Workflow | Distinct question answered |
|---|---|---|
| 31 | `consumer-offset-lag` | Explicit exclusive log-end minus committed next offset, exact epoch/identity comparability; not time lag or message count. |
| 34 | `replication-stage-distance` | Explicit same-epoch log positions, receive→durable→apply stage distance and invalid ordering, byte/logical units separate; not lag seconds. |
| 35 | `quorum-observation` | Majority arithmetic for explicitly supplied voter sets including both sides of joint membership, unknown eligibility and missing observations; not consensus certification. |
| 40 | `event-watermark-lateness` | Recorded event vs ingestion clock difference and event before supplied watermark, negative clock deltas/unknown watermark withheld from relevant comparisons. |

All broker offsets/identities, lease intervals, quorum membership and
watermarks are explicitly saved caller data. These examples are synthetic.
The analyzer does not connect to a broker, database, service, cluster or
replication controller and cannot change message state. Operator judgement
is required for interpretation.

## Batch 5: kernel and protocol accounting

These workflows consume documented Linux saved text subsets embedded in the
JSON examples. They do not read the live kernel. Exact entity names are
used privately for matching; output contains only local slots and fixed
metric names. Unknown formats or absent required fields are rejected.

| # | Workflow | Distinct question answered |
|---|---|---|
| 41 | `interrupt-cpu-concentration` | Per-IRQ recorded counter deltas across exact CPU columns and matching descriptor, largest observed CPU share, no inferred CPU time. |
| 42 | `tcp-retransmission-observations` | TCP OutSegs/RetransSegs/InSegs/InErrs/OutRsts paired native counter deltas, not interface loss or HTTP errors. |
| 43 | `tcp-listen-queue-events` | Distinct recorded listener overflow/drop and optional full-request-queue counters, not summed as client failures. |
| 44 | `tcp-socket-state-accounting` | TCP inuse/orphan/TIME_WAIT/alloc/memory gauge differences and page size; avoid overlapping gauge sums. |
| 45 | `kernel-slab-object-capacity` | Native slabinfo v2.1 active objects, allocated slots and backing-page bytes versus payload bytes; unknown backing inconsistency. |
| 46 | `buddy-high-order-availability` | Free bytes in high-order blocks versus total free bytes for explicit order; fragment evidence not allocation guarantee. |
| 47 | `numa-allocation-locality` | Saved numa node local/other allocation deltas, separate hit/miss/foreign counters; no inferred remote access timing. |
| 48 | `cgroup-io-limit-observations` | Cgroup per-device BPS/IOPS accounting vs fully explicit unchanged io.max values; not enforcement proof. |
| 49 | `process-self-child-cpu` | Saved /proc/PID/stat stable recorded starttime and own vs waited-for-child user/system CPU ticks; not live worker concurrency. |
| 50 | `process-logical-storage-io` | Logical syscall bytes vs backing-storage accounting, syscall counts and cancelled writes; not cache-hit or durability metric. |

## Batch 6: telemetry integrity and recorded alert evidence

| # | Workflow | Distinct question answered |
|---|---|---|
| 51 | `metric-label-cardinality` | Distinct selected metric label combinations and per-label cardinality counts, local private matching; not Prometheus empty/missing-label normalization or cost prediction. |
| 52 | `scrape-target-coverage` | Explicit target expectations and latest saved receipt freshness, missing, failed or empty success; not a live scrape. |
| 53 | `sampling-stage-accounting` | Offered vs selected vs exported/dropped and unaccounted selected populations, explicit matching strata, not inferred sampling rates from captures. |
| 54 | `clock-offset-bound-review` | Pairwise differences from externally measured offset±uncertainty, compare whole interval against tolerance; no clock sync or NTP requests. |
| 55 | `sample-cadence-gaps` | Expected periodic slots, jitter bounds, off-grid/repeated/missing saved observations, large ranges represented compactly. |
| 56 | `alert-pending-timer-evidence` | Explicit sustained breach interval and evaluator firing records, early/outside/missing eligible fire evidence; no alert or rule execution. |
| 58 | `metric-exemplar-linkage` | Exact recorded exemplar→trace/span identity and timestamp evidence, missing sampled trace distinguished from linked timestamp discrepancy. |
| 59 | `trace-context-hop-continuity` | Explicit correlated send/receive hop IDs preserve declared trace and parent span identities, missing context not reconstructed. |
| 60 | `telemetry-resource-identity-collision` | Detect distinct known resources collapsing to the same projected identity-key tuple, omitted keys distinct from collisions; no actual aggregation claim. |

The examples are synthetic explicit evidence contracts, not native exporter
SDK integration. No exporter, notification, scraping, clock probe or live
trace execution was run.

## Batch 7: runtime mechanism and hardware-counter evidence

| # | Workflow | Distinct question answered |
|---|---|---|
| 61 | `event-loop-utilization` | Explicit cumulative active/idle loop microseconds and accounted elapsed share; not CPU time or measured event-loop delay. |
| 62 | `managed-gc-fragmentation` | Saved managed heap fragmented bytes/pinned-object count vs committed/heap size, no inferred pin cause. |
| 63 | `python-gc-collection-yield` | Saved generation-level collection/collected/uncollectable deltas and observed objects/collection, no byte or pause inference. |
| 64 | `go-heap-release-accounting` | Go MemStats identities (HeapSys=Idle+InUse, Released≤Idle, Alloc≤InUse), idle retained vs released, not RSS. |
| 65 | `jvm-safepoint-phase-cost` | Explicit sync-to-safepoint vs VM-operation and remaining phase durations, not stop-world interval union. |
| 66 | `jit-deoptimization-observations` | Explicit deoptimization event categories and repeatedly observed method IDs, no reason-to-latency causation. |
| 67 | `jit-code-cache-pressure` | Explicit code-cache segment reservation/commit/use and compiler-disable event counter delta, not heap capacity. |
| 68 | `classloader-runtime-retention` | Stable runtime-epoch loader identity inventory and class-count observation changes, unloaded-class counter; unobserved loader not proven unloaded. |
| 69 | `event-loop-referenced-handles` | Explicit active handle categories referenced after caller-declared logical work completed, no claim about process exit. |
| 70 | `hardware-counter-event-ratios` | Fully-running compatible hardware event counts IPC/branch/cache miss fractions; mismatched or multiplexed counters not silently scaled. |

These are caller-normalized explicit integer receipts following stated runtime
measurement meanings. No JVM, Node, Go, Python GC profiler, perf command,
or native hardware-counter collection happened in the analyzer. All examples
are synthetic, and capability count is problem-level, not producer count.

## Batch 8: advanced kernel resource and scheduler evidence

| # | Workflow | Distinct question answered |
|---|---|---|
| 71 | `thermal-frequency-events` | Saved thermal-throttle event delta vs frequency and temperature gauges. |
| 72 | `energy-counter-wrap` | Explicit counter modulus, no reset continuity and increment strictly less than modulus assertion; energy delta and mean power, not assumed single-wrap when an increment could span a modulus. |
| 73 | `cgroup-ancestor-memory-headroom` | Tightest recorded finite ancestor memory headroom along explicit hierarchy without summing inclusive gauges. |
| 74 | `cpu-placement-entitlement` | Requested/effective/online CPU-list intersections and explicit quota entitlement comparison. |
| 75 | `dirty-writeback-accounting` | Separate dirty/writeback gauges and recorded dirtied/written page counter changes, not durability evidence. |
| 76 | `zram-compression-backing` | Native saved mm_stat original/compressed/allocator backing bytes with overhead, not cache hit or swap I/O. |
| 77 | `hugetlb-pool-availability` | Explicit unreserved free hugepage pool vs requested page count, reserved and surplus distinct. |
| 78 | `transparent-hugepage-fallbacks` | Independent THP fault/collapse fallback/failure/split counter observations. |
| 79 | `process-runqueue-wait-accounting` | Stable-task saved schedstat run vs runqueue wait ns and recorded timeslices, not block I/O time. |
| 80 | `zombie-process-parent-observations` | Saved process lifetime identities and explicit zombie state with parent links, no inferred reaping or process termination. |

Only selected explicit evidence is used. No thermal sensor, RAPL device,
CPU placement controller, page pool, cgroup, process or filesystem is accessed.

## Batch 9: transport, socket and network-stack observations

| # | Workflow | Distinct question answered |
|---|---|---|
| 81 | `tcp-flow-congestion-gauges` | Explicit stable individual flow RTT/RTO/cwnd and retransmission counter changes, not HTTP duration or aggregate retrans count. |
| 82 | `listener-accept-queue-headroom` | Actual selected per-listener pending accept gauge versus configured backlog, distinct from kernel aggregate overflow events. |
| 83 | `udp-buffer-error-observations` | UDP receive/send buffer/no-port/input error counters, not combined as drop total. |
| 84 | `softnet-receive-budget` | Saved per-CPU softnet hexadecimal receive processing, drop and time-squeeze counters; matching row scope required. |
| 85 | `conntrack-insertion-pressure` | Explicit state-table capacity and insertion failure/early eviction accounting, no active connection scan. |
| 86 | `ephemeral-port-observed-occupancy` | Selected local socket port-number inventory vs declared ephemeral range and reservations, reuse and unobserved numbers not allocatable-port proof. |
| 87 | `ip-fragment-reassembly-events` | Fragment piece creation, datagram fragmentation and reassembly failure counts; no mismatched-unit percentages. |
| 88 | `link-carrier-transition-events` | Recorded carrier up/down counters and observed speed/duplex change; no inferred outage duration. |
| 89 | `tls-resumption-observations` | Explicit session-resumption attempted/observed status and successful full/resumed handshake durations; no certs, session IDs or TLS connections. |
| 90 | `explicit-veth-peer-accounting` | Explicit trusted paired virtual-link directional counter differences; no inferred loss or peer topology. |

Network evidence is wholly offline, synthetic and explicitly provided.
No remote host, endpoint, interface, certificate or port is inspected,
discovered, probed or modified.

## Batch 10: accelerator and measured workload evidence

| # | Workflow | Distinct question answered |
|---|---|---|
| 91 | `accelerator-activity-overlap` | Saved compute/copy activity interval unions and overlap per distinct device, uncovered capture time not inferred idle. |
| 92 | `host-device-transfer-accounting` | Directional saved transfer bytes and summed individual copy durations, descriptive bytes per summed duration not link bandwidth. |
| 93 | `execution-device-fallback` | Explicit expected/actual execution device and reason records, not inferred model behavior or actual accelerator call. |
| 94 | `accelerator-launch-fence-delay` | Explicit same-clock submission→device start, device interval and completion→fence observation gaps. |
| 95 | `load-schedule-latency-bias` | Schedule-to-completion vs actual-start latency distributions and unstarted/unfinished observations, no synthetic latency correction. |
| 96 | `inflight-time-area-reconciliation` | Independent occupancy time-area vs observed completion duration sum in explicitly complete no-boundary-active window. |
| 97 | `explicit-cold-start-cost` | Caller-marked cold/warm completed latency samples and included startup portion, not guessed first-request label. |
| 98 | `cpu-work-unit-efficiency` | CPU accounting per completed declared comparable business-work unit, uncompleted work and unit mismatch remain inconclusive. |
| 99 | `worker-barrier-straggler-evidence` | Explicit expected worker assignments and recorded completion-to-barrier gaps, no inferred critical path. |
| 100 | `batch-formation-filling` | Explicit membership/fill and formation wait vs declared batch-size/timeout trigger; not queue processing duration. |

All accelerator and workload evidence is synthetic caller-normalized saved
receipts. No profilers, models, devices, load generators or native accelerator
tools were invoked.

## Audit replacements: ten additional distinct runtime problems

The historical numbered positions omitted above were removed from dispatch,
examples, tests and public catalog after cross-lane overlap review. They do
not count toward the active 100. The replacement workflows below address
different observed runtime questions. Historical features do not coexist
in this preview as hidden routes.

| # | Workflow | Distinct question answered |
|---|---|---|
| 101 | `open-deleted-file-backing` | Explicit open-unlinked inode identity backing blocks, deduplicate multiple descriptors, expose unknown/conflicting inode accounting; not a disk scan or deletion. |
| 102 | `descriptor-lifetime-kind-retention` | Exact stable descriptor lifetime IDs, retained/new/unobserved kind-specific records, not reused fd-number matching or descriptor-limit pressure. |
| 103 | `runtime-wait-for-cycles` | Iterative SCC on explicitly contemporaneous observed runtime waiter→holder edges, not source/dependency graph or confirmed deadlock. |
| 104 | `priority-inversion-observation` | Explicit recorded higher-effective-priority waiter/lower-priority holder overlapping interval, not generic wait duration or causal priority inversion proof. |
| 105 | `cpu-frequency-residency` | Comparable saved cpufreq time-in-state bin-counter deltas and weighted recorded residency frequency rather than point frequency gauge. |
| 106 | `process-numa-resident-placement` | Explicit saved resident mapping page counts by node/size against declared preferred nodes, not host NUMA allocation counter or unique physical bytes. |
| 107 | `oom-victim-record-linkage` | Exact saved OOM victim process lifetime IDs linked to explicitly recorded process termination evidence, not counting OOM events alone or assuming exit-code cause. |
| 108 | `cacheline-ownership-transfer-observations` | Explicit opaque cacheline/object attribution and selected local/remote HITM sample observations, not microarchitecture-wide IPC or proven false sharing. |
| 109 | `linux-load-pressure-interpretation` | Native saved loadavg 1/5/15 vs runnable/blocked gauges and explicitly eligible CPU count; not utilization or PSI stall measurement. |
| 110 | `ksm-page-sharing-accounting` | Nominal additional coalesced-page bytes from explicit pages_sharing, distinct shared/unshared/volatile gauges and scans, not measured RSS or compressed-memory savings. |

## Independent audit corrections

Identity matching requires complete and same-scope caller declarations.
When not attested, the report marks the remaining literal supplied-key
spelling groupings explicitly, with cross-scope entity conclusions
withheld. Specific identity joins (e.g. trace exemplar linkage, resource
identity collisions, worker receipts, scrape target freshness) are null
when scope is unverified. They are not claims of identical processes,
accounts, messages, producers or end-to-end continuity.

A recorded parent and leaf with equal finite cgroup memory headroom are
ties, not a more restrictive ancestor. The exact smallest finite remaining
bytes and all tied levels are reported; an ancestor is more restrictive
only if its recorded remaining finite bytes are strictly less than the
leaf's (or a leaf has no finite limit). Unattested hierarchy scope withholds
that comparison entirely.

These replacements remain synthetic saved evidence, with actual module
entrypoint regression tests. No OS collection, model workload, network
operation, dependency installation or destructive action is performed.

The same strict tie discipline applies to interrupt concentration rankings:
all equally largest CPU slots are listed and a unique largest slot is
withheld on a tie. A selected cold invocation without an explicit startup
breakdown remains diagnostically incomplete, even when elapsed latency
itself is present.
