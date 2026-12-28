# Offline operations evidence preview

**Source-only experimental.** The command accepts a single explicitly selected,
caller-normalized JSON receipt. It reads no live deployment, secret store,
source code, or provider system, and cannot deploy, change access, run a probe,
authorize release, or certify completeness. Positive examples are controlled
synthetic provider-neutral records, not live vendor exports.

Run `python -m coverwhy_ops_preview catalog` or choose one listed task, e.g.

```sh
python -m coverwhy_ops_preview rollout-convergence examples/ops-preview/rollout-convergence.review.json
```

Every task has paired positive and concern examples and its expected status and
finding code in `examples/ops-preview/`. Inputs include exact workflow schema
markers, bounded integers and explicit identity/metadata only. All durations
and UTC instants, unless a field explicitly says otherwise, are integer seconds.
Traffic weights use basis points. Values such as digests are compared as
declared metadata, never as verified bytes. Null means missing/unverified where
the schema permits it. Identifiers and raw values are intentionally withheld
from output; 1-based row references refer to the indicated input lists. Counts
and numeric observations can still be sensitive. Exit 0 means a report was
produced (even with findings), 2 means invalid input. No default gate.

## Batch 1: deployment rollout evidence

Ten distinct questions: generation/replica convergence, target promotion artifact
consistency, planned replica disruption/floor, observed traffic split, rollback
artifact and explicit transition evidence, route/listener port/protocol, deployed
reference availability/version, current prerequisite state (not historical order), current-artifact probe
receipts, and planned changes versus permitted windows/freezes.

## Batch 2: backup and recovery

Freshness of verified recovery points; incremental parent chain integrity;
backup scope completeness; restore duration versus RTO; explicit restore
format compatibility and features; healthy-copy failure-domain coverage;
retention/hold review for a supplied removal plan (does not approve deletion);
saved copy digest verification receipts; same-epoch replication checkpoint gap;
and post-restore inventory reconciliation. The checker cannot create, restore,
delete or inspect any actual backup, nor verify storage independence, retention
law, physical digest bytes or data correctness.

## Batch 3: service and incident operations

Confirmed on-call interval union (no people or schedules changed), declared
escalation chain reachability, incident acknowledgement duration, remediation
closure evidence, severity-specific routing, authorized silence window
coverage, one-domain placement loss, exact connection drain receipt,
failover/failback rehearsal outcomes, and overlapping concurrent maintenance
impact budgets. These do not infer root cause or validate real operational
ownership, alert delivery, physical domains, live sessions or availability.

## Batch 4: network cutover records

Certificate validity overlap and literal SAN inventory (not certificate
validation; wildcard matching unsupported); prior DNS TTL retirement floor and
saved resolver view consistency; exclusive CIDR overlap; longest-prefix-only
route selection (no routing metrics or actual reachability); exclusive socket
binding conflicts (no SO_REUSE inference); literal first-match proxy prefix
shadowing; declared maximum upstream connection pools; and parent-versus-child
DNS delegation sets. No ports, DNS names or networks are contacted. Values in
examples are reserved synthetic addresses/names.

## Batch 5: portable developer workspace receipts

Declared case/NFC name collision (conservative policy, not an OS guarantee),
Windows component forms, caller-supplied UTF-16 length budgets, exact lexical
staged-link endpoint relocation (no directory-link resolution), direct POSIX
script execution metadata, longest literal mount write intent, explicit ordered
executable lookup inventory (no PATH or command execution), simple nonroot
mode bits (no ACL/parent permissions), literal sparse source prefixes (not Git
pattern evaluation), and saved checkout newline metadata. No project files
are opened, mounted, rewritten, extracted or executed.

## Batch 6: asynchronous workload receipts

Explicit enqueue wait, attempts versus retry budget, same-epoch partition
order, message identity/payload/commit reconciliation, terminal failures
versus dead-letter inventory, same-scope depth conservation, visibility and
actual processing interval overlap, declared run slots, zero-origin
same-epoch contiguous committed offsets, and message/subscriber acknowledgement
mapping. These do not interact with message systems, inspect payloads, replay
messages or guarantee delivery semantics. Exact IDs/positions are supplied
by the caller; missing receipts are not proof that work never happened.

## Batch 7: explicit capacity scenarios

Recorded placement CPU/memory sums, linear same-workload replica throughput
scenario, integer token bucket scenario (rejected requests do not consume
tokens), quota/unit-specific headroom, caller-supplied price arithmetic in
currency microunits, reservation-window coverage, greedy list scheduling on
identical workers, minimum average transfer throughput, encoded batch
limit, and same-scope cost allocation reconciliation. No pricing lookup,
cloud estimate, financial advice, real capacity promise, scheduling or spend.

## Batch 8: operational release lifecycle

Active-version support dates; immutable label drift across explicitly
same-scope saved catalogs; artifact eviction conflicts with known live/rollback
references; allowed release classes per channel; attested deployed component
version pairs; observed rollout dwell; exact same-scope canary failure fractions
against a supplied budget (not statistical significance or causal impact);
exact first-match environment/cohort flag policy; flag review/removal conflicts
with active references; and current role/distinct-reviewer signoff counts for
an exact digest. None of these authenticate human identity or approval,
verify published artifact bytes, merge, publish, flip flags or delete anything.

## Batch 9: storage operations receipts

Single-writer volume policy, free byte/inode headroom, explicit device versus
filesystem resize targets, exact mounted-volume identities, staged lexical
copy overlap, sparse data footprint scenario (not allocation guarantees),
hardlink-preserving versus independent data copies, current object-version
visibility markers, copy-before-remove shard storage pressure, and declared
extent alignment. Files, symlinks, devices, volumes and object stores are not
opened, altered, copied, renamed, expanded or deleted. These are recorded
metadata/scenario observations, never safety approval or a storage estimate.

## Batch 10: execution and cutover evidence

Exact operation plan versus observed effect receipts, partial-change
compensation receipts, read-endpoint readiness handoff, confirmed write
authority interval overlap/gaps, post-cutover writer/epoch fence receipts,
write-capable transaction freeze overlap, exact paired dual-write result/state
digests, paused operation resume checkpoint, explicit requester/reviewer/
executor separation, and active resource ownership inventory. These review
caller-prepared metadata only. They do not validate a database, authenticate
a person, grant rights, confirm an actual migration, run or reverse changes,
or execute a release.

## Workflow inventory

Each numbered task below has an executable source CLI and separate positive/review/invalid controls. This is an implementation inventory before cross-lane deduplication; it is not a claim of 100 native integrations.

1. `rollout-convergence`: Does the recorded rollout match its generation and ready replica target?
2. `promotion-content`: Did every required promotion target report the same intended artifact?
3. `disruption-budget`: Would the explicitly planned removals breach the stated ready floor or unavailable budget?
4. `traffic-split`: Do measured traffic weights match the declared split within tolerance?
5. `rollback-evidence`: Is the exact rollback artifact available and its schema transition/exercise evidenced?
6. `route-listeners`: Do recorded route targets expose the declared port and transport?
7. `deployed-references`: Are required deployed reference versions present and available without exposing values?
8. `deployment-prerequisites`: Do currently progressing or completed stages have recorded succeeded prerequisites?
9. `artifact-smoke-probes`: Are required smoke-check receipts tied to the intended artifact?
10. `change-windows`: Does the planned change fit an approved window without a freeze conflict?
11. `backup-freshness`: Is the latest verified recovery point within the declared age objective?
12. `incremental-backup-chain`: Can the chosen incremental backup be traced to a full member without scope/order/verification gaps?
13. `backup-dataset-scope`: Does the saved backup inventory cover every required dataset?
14. `restore-time-objective`: Did the measured restore exercise meet its stated elapsed-time objective?
15. `restore-target-compatibility`: Is the exact restore format pair and required feature set attested for the target?
16. `backup-failure-domains`: Do recorded healthy copies span enough independent declared failure domains?
17. `backup-retention-review`: Does a planned backup removal conflict with an explicit active hold or minimum age?
18. `backup-copy-digests`: Do supplied verification receipt digests match expected backup objects?
19. `replica-checkpoint-gap`: How far behind is the recorded same-epoch recovery checkpoint?
20. `restore-reconciliation`: Did the restored inventory match explicit pre-restore record and partition counts?
21. `oncall-window-coverage`: Which required on-call seconds lack confirmed coverage intervals?
22. `escalation-chain`: Does each declared escalation path reach an acknowledged human route without cycle or gap?
23. `incident-acknowledgement`: Which saved incident acknowledgement durations missed their explicit objective?
24. `incident-action-closure`: Which remediation actions remain overdue or closed without completion evidence?
25. `severity-alert-routing`: Are required severity-to-responder-role routes explicitly enabled?
26. `alert-silence-windows`: Do declared silences stay inside their service/severity-specific approval windows?
27. `service-domain-loss-capacity`: Would recorded ready placement capacity still meet the floor after losing its largest known domain?
28. `connection-drain-removal`: What do exact connection counts show at removal and the declared drain deadline?
29. `failover-failback-rehearsal`: Did the saved failover select the planned target and required failback complete?
30. `concurrent-maintenance-budget`: Does combined overlapping maintenance impact breach a declared resource budget?
31. `certificate-cutover-window`: Does the planned certificate cutover fit both recorded validity and minimum overlap?
32. `certificate-literal-name-coverage`: Does the explicit literal subject-name inventory contain every required DNS identity?
33. `dns-cutover-ttl`: Would planned retirement occur before the previous declared cache TTL floor?
34. `dns-view-consistency`: Do explicit observed resolver views return the intended address set?
35. `exclusive-cidr-overlap`: Do declared exclusive address allocations overlap in one routing realm?
36. `longest-prefix-route-review`: Under explicit longest-prefix-only semantics, does the recorded next hop match expectation?
37. `socket-binding-conflicts`: Do exclusive declared local bindings overlap at an exact host/transport/port?
38. `proxy-prefix-rule-shadow`: Under explicit first-match literal-prefix rules, does an earlier rule shadow a different target?
39. `connection-pool-budget`: Could declared maximum connection pools oversubscribe the recorded upstream limit?
40. `dns-delegation-inventory`: Do saved parent and child authoritative DNS sets match the declared intended delegation?
41. `portable-path-collision`: Would distinct saved logical names collide under the declared case/normalization policy?
42. `windows-path-component-review`: Do saved logical components include known Windows reserved/trailing/forbidden forms?
43. `portable-path-length-budget`: Do projected full paths or components exceed supplied UTF-16 unit limits?
44. `staged-link-relocation`: Do exact saved symlink endpoints stay in the staged inventory without cycles or lexical escape?
45. `posix-script-launch-metadata`: Do saved direct-script flags and byte-format metadata satisfy basic POSIX launch expectations?
46. `workspace-mount-write-contract`: Are declared write paths beneath a recorded read-only or unknown longest mount?
47. `environment-command-resolution`: Does the first explicitly observed executable match the expected digest under declared search order?
48. `workspace-posix-mode-access`: Under a simple nonroot permission-bit model, is the required mode bit recorded?
49. `sparse-source-selection`: Are all explicitly required source paths included by declared literal sparse prefixes?
50. `checkout-newline-contract`: Do observed text line endings match the declared checkout policy?
51. `queue-delivery-wait`: Did recorded enqueue-to-first-delivery wait meet the stated objective?
52. `delivery-attempt-budget`: Do saved per-message attempt sequences exceed the explicit retry budget or follow success?
53. `partition-delivery-order`: Are recorded deliveries inverted in a declared partition and epoch?
54. `delivery-idempotency-receipts`: Does a repeated message identity carry different payload metadata or multiple recorded commits?
55. `dead-letter-reconciliation`: Do explicitly expected terminal failures match saved dead-letter receipts?
56. `queue-depth-accounting`: Does same-scope begin/end depth reconcile declared enqueue and removal categories?
57. `message-visibility-overlap`: Were actual processing intervals after visibility expiry or overlapping across distinct workers?
58. `scheduled-run-slot-coverage`: Do observed runs match supplied expected slots, tolerance and outcome?
59. `consumer-checkpoint-receipts`: Does an explicitly same-epoch offset checkpoint have contiguous processing evidence?
60. `fanout-acknowledgement-coverage`: Are exact required subscriber/message acknowledgements evidenced?
61. `node-placement-capacity`: Do explicitly assigned CPU/memory requests fit recorded node capacities?
62. `replica-throughput-scenario`: Does a linear same-workload throughput scenario plus headroom fit the declared replica maximum?
63. `rate-bucket-scenario`: Would a supplied chronological request sequence fit the explicit token bucket policy?
64. `quota-reservation-headroom`: Will declared additional allocations fit matching unit-specific quota receipts?
65. `declared-cost-budget`: Does the known caller-priced quantity scenario exceed its supplied budget?
66. `timed-capacity-reservation`: For how many seconds do recorded capacity reservations fall below the required floor?
67. `worker-deadline-scenario`: Does declared-order greedy scheduling on identical workers fit the supplied deadline?
68. `transfer-throughput-window`: Would the minimum average throughput needed for a planned transfer exceed supplied capacity?
69. `encoded-batch-envelope`: Do saved encoded sizes and overhead fit an explicit batch byte/count envelope?
70. `cost-allocation-reconciliation`: Do exact same-scope recorded allocations reconcile the supplied billed total?
71. `active-version-support-window`: Are active deployed versions inside their explicitly declared support calendar?
72. `immutable-release-label-drift`: Did a previously recorded immutable release label change content identity in the same catalog?
73. `release-artifact-eviction-review`: Would a supplied artifact eviction plan conflict with live or rollback references?
74. `release-channel-class-policy`: Does the declared release class fit the explicit target channel policy?
75. `deployed-component-version-pairs`: Are exact cross-component deployed version pairs attested as compatible?
76. `rollout-stage-dwell`: Did an observed rollout advance before the declared dwell after traffic became effective?
77. `canary-failure-fraction-policy`: Does exact observed comparable canary failure fraction exceed the explicit allowed increase?
78. `cohort-flag-first-rule`: Under declared exact first-match flag rules, do cohort/environment outcomes match expectations?
79. `flag-lifecycle-reference-review`: Are active flags overdue for review or planned removal while referenced?
80. `change-signoff-receipt-quorum`: Do current exact-change signoff receipts meet explicit role and distinct-reviewer counts?
81. `volume-exclusive-writer-receipts`: Do known active write attachments violate an explicit single-writer volume policy?
82. `filesystem-byte-inode-headroom`: Do planned allocations exceed recorded free filesystem bytes or inodes?
83. `storage-resize-layer-reconciliation`: Do observed block and filesystem sizes meet their separate declared resize targets?
84. `mounted-volume-identity`: Does each exact mount point show its expected persistent volume identity?
85. `staged-copy-path-overlap`: Do proposed lexical source/destination paths overlap within a declared storage realm?
86. `sparse-copy-data-footprint`: Would the known data extent/logical byte scenario exceed the target copy capacity?
87. `hardlink-copy-expansion`: Would independently copying explicitly shared hardlink groups expand their data footprint?
88. `object-current-version-visibility`: Does the unique saved current object version or delete marker match expected visibility?
89. `shard-move-storage-headroom`: Could a copy-before-remove shard movement exceed recorded node storage capacity?
90. `storage-extent-alignment`: Do supplied storage extent offsets and lengths align to the declared allocation unit?
91. `operation-plan-effect-reconciliation`: Do observed applied effects match the exact declared operation plan scope and required effect set?
92. `partial-change-compensation-receipts`: Do required per-operation compensation receipts report restoration to the declared prior state?
93. `read-cutover-readiness-handoff`: Which planned cutover seconds have no confirmed accepted read endpoint readiness?
94. `write-authority-handoff`: Do saved confirmed writer authority intervals overlap or leave an unverified cutover gap?
95. `cutover-write-fence-receipts`: Did any saved post-fence commit occur under a different declared writer or epoch?
96. `transaction-freeze-window-review`: Did recorded write-capable transaction intervals overlap a declared freeze window?
97. `dual-write-receipt-reconciliation`: Do exact same-operation durable outcome and state digest receipts agree across two sinks?
98. `paused-operation-resume-checkpoint`: Does the resumed operation report the same saved checkpoint identity and position?
99. `operator-role-separation-receipts`: Do exact-change requester/reviewer/executor receipts meet the declared distinct-actor policy?
100. `active-resource-owner-inventory`: Do active resources have recorded currently valid owners in the declared inventory?

### Evidence-integrity correction

An observed scheduled-run start does not resolve an unknown outcome; unknown
delivery attempts likewise remain unverified. Deployment prerequisite states
are current observations, not historical timing proof. A drain deadline is
not an earliest-removal policy: an exact early zero count is not a breach;
a removed service at/after the deadline needs exact deadline evidence.
Contradictory DNS answer/negative status versus literal address inventory is
invalid. Multiple exact-current receipts for one operator role leave that
role unresolved rather than picking an actor arbitrarily.
