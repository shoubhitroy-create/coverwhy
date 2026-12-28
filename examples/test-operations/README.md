# Test collection and orchestration preview
All samples are controlled synthetic explicit normalized observations, not
native exporter outputs or independent user evidence. Run:

```
python -m coverwhy_test_ops collection-diff examples/test-operations/collection-diff.json --json
```

Substitute any named workflow and matching JSON example below. The CLI is
source-only and offline; no packaging or platform registration is changed.
The caller must export stable exact test identities, completion and scope.
No file scanning, test execution, job control, or merge gate is provided.

| Workflow | Independently useful question |
|--|--|
| collection-diff | Which tests disappeared from collection before execution, even though the run report may have no failing testcase? |
| inventory-contract | Does collected inventory satisfy an explicit required/optional test contract? |
| shard-plan | Is the declared assignment complete and non-overlapping prior to running shards? |
| shard-selection | Did a shard actually select its assigned tests, distinct from whether its job passed? |
| parameter-matrix | Which declared full-factorial input combinations were not observed? |
| pairwise-matrix | Which pairwise value interactions across parameter axes lack evidence, without requiring every Cartesian combination? |
| selection-policy | Did an explicit label-based test selection include required and exclude forbidden test groups? |
| collector-health | Did all required collectors complete, report an empty collection, or indicate collection errors? |
| identity-migration | Does a deliberately provided test rename map actually bind one old-only identity to one new-only identity without collision? |
| shard-balance | How unequal are estimated shard loads from explicitly comparable historical per-test durations (not predicted wall time)? |

All results are advisory. Missing evidence remains unknown unless the caller
explicitly declares completion/scope where applicable. Slots are one-based
input positions, not raw paths or test names. For the full matrix slots,
enumeration follows declared axis/value order (last axis varies fastest).
Per-shard selection mismatch counts are unavailable when invocation scope is unverified.
Selection treats any required label as inclusion evidence; a test carrying
both required and excluded labels is a conflict, not a silent priority.

## Mutation campaign evidence

These are normalized synthetic mutation campaign observations, not native
PIT/mutmut integrations or automatically generated mutants. Stable IDs require
the caller to bind the same mutation location/operator/revision scope. The
score is an exact recorded numerator/denominator, not a gate or true code
quality score. Measured denominator includes killed, survived and no-coverage;
timeouts/errors/not-run remain unfinished; equivalent/excluded are disclosed.

| Workflow | Developer question |
|--|--|
| mutation-score | What actually contributes to a reported mutation score and what execution did not finish? |
| mutation-inventory-diff | Did the mutant inventory or same-ID operator/file association change between campaigns? |
| mutation-regression | Which exact comparable mutants changed from killed to not killed, or vice versa? |
| mutation-execution | Did the planned mutation campaign omit expected mutants or report execution failures? |
| mutation-waivers | Are equivalent/excluded mutant records backed by matching approved unexpired declarations as of a supplied date? |
| mutation-killer-evidence | Do explicit killer-test records contradict killed states or the executed-test inventory? |
| mutation-changed-files | Did explicitly changed files get declared mutation capture, distinct from zero listed mutants? |
| mutation-reproducibility | Which exact mutant identities have disagreeing measured outcomes across repeated comparable campaigns? |
| mutation-sampling | Does an exact selected sample omit entire operator groups of a declared mutant population? |
| mutation-unique-kills | Which tests uniquely account for recorded kills where the complete killer population is explicitly attested? |

No mutation operator is executed; no waiver is accepted as proof of equivalence;
no recommendation to delete a test is inferred from shared killer records.

## Requirement and acceptance evidence

These are declared traceability records, not inferred product requirements,
legal compliance, a human signoff or evidence that a passed test establishes a
requirement. Explicit revision/scope declarations are not authenticated.
Each listed requirement and criterion is an exact opaque ID.

| Workflow | Developer question |
|--|--|
| requirement-trace | Which declared requirements lack any bound test in the declared test inventory? |
| requirement-execution | Which requirements' required linked tests report adverse, incomplete or all-passed observations? |
| unlinked-tests | Which existing tests have neither a requirement link nor an explicit non-requirement allowance? |
| requirement-change-plan | Which tests explicitly linked to changed requirements are omitted from a planned invocation? |
| acceptance-criteria | Are individual acceptance criteria unlinked or inadequately evidenced despite requirement-level linkage? |
| verification-methods | Which required verification method receipts (e.g. manual/automated) are missing or adverse? |
| risk-test-plan | Which explicitly classified risk records fall below caller-defined minimum distinct planned test counts? No automatic risk score. |
| requirement-revision-receipts | Is the recorded verification linked to the exact current required requirement revision? |
| traceability-drift | Which declared requirement/test bindings were removed, replaced or added between saved trace inventories? |
| retired-requirement-links | Do active requirements point to disabled/retired tests, or active tests still reference retired requirements? |

Distinct test IDs do not establish statistically independent tests; the
minimum in the risk plan is a declared count policy only.

## Retry/quarantine policy evidence

Unlike JUnit run-history comparisons, this explicit interchange binds ordered
attempt numbers in one invocation. No ordering or retry grouping is guessed
from XML or logs. A terminal pass after failure is not proof of a flaky test.
Duration sums are not wall time. Dates are explicit caller-provided YYYY-MM-DD.

| Workflow | Developer question |
|--|--|
| retry-recovered | Which same-invocation complete attempt sequences have an initial failure followed by a terminal pass? |
| retry-limit | Did attempt ordinals exceed a stated retry/attempt budget? |
| retry-trigger | Was a retry observed immediately after a declared nonretryable outcome? |
| retry-receipt-integrity | Do explicit expected attempt counts reconcile with duplicates, missing or extra numbered attempt records? |
| retry-overhead | How much recorded execution duration belongs to retries versus initial attempts under complete comparable evidence? |
| quarantine-observations | Are actively quarantined tests still reporting adverse outcomes or missing from diagnostic execution? |
| quarantine-expiry | Which active quarantine declarations passed their explicit expiry date? |
| quarantine-exit | Which active quarantines have the required consecutive observed passes in the latest explicitly comparable runs? No automatic unquarantine. |
| quarantine-lane-overlap | Are quarantined tests assigned to the normal gate or absent from their declared diagnostic lane? |
| expected-failure-contract | Are declared expected failures reporting unexpected pass or undeclared xfail/xpass outcomes? |

## Multi-shard execution and test fixture evidence

All inputs here are saved normalized observations. Coverage units must be
exact compatible caller-defined identities, not raw line/source data or
automatically parsed coverage files. If identity scope is unverified, union
counts are unavailable (null), not deduplicated opaque IDs. Summed interval
durations must fit the exact 53-bit interoperable JSON integer range; larger
sums are rejected. Unlike generic pipeline artifacts or
JUnit before/after comparisons, these workflows reconcile multiple shard
outputs against a specific invocation and explicit evidence contracts.

| Workflow | Developer question |
|--|--|
| junit-shard-rollup | Do aggregate JUnit outcome totals reconcile with every complete non-overlapping shard receipt? |
| test-shard-collision | Did multiple executed shards report the exact same test identity, including conflicting outcomes? |
| coverage-shard-union | Does a reported aggregate coverage unit set match the union of all explicitly compatible shard unit sets? |
| coverage-shard-contribution | Which shards uniquely contribute measured or covered unit identities across a complete comparable population? |
| runner-exit-contract | Does exit zero contradict reported adverse tests under the caller-declared policy? |
| selected-execution-accounting | Did tests listed at selection lose outcome records during execution, or were unexpected tests observed? |
| shard-intervals | How much declared shard activity overlapped in a common clock, and what was peak recorded concurrency versus summed elapsed duration? |
| fixture-cleanup | Does an explicitly ordered resource acquisition/release receipt record unresolved or conflicting lifecycles? |
| fixture-scope | Were fixture instance IDs reused across distinct declared test/suite/session scope identities? |
| setup-teardown-outcomes | Did setup/teardown phases report adverse observations even when the test body passed? |

Fixture instance IDs must be stable across the supplied receipts; scope identity includes enclosing session and suite where applicable. Cross-shard identity collisions remain visible, but unknown outcomes cannot establish a disagreement. Resource IDs and raw names stay private. Missing capture is not evidence that
a resource leaked or a test never ran. Shard activity is not utilization or
CPU time.

## Property, fuzz input and differential-oracle evidence

No generator, fuzzer, application or oracle is run. All cases are explicitly
saved normalized receipts. Full SHA-256 values are caller-provided identities
and never displayed or independently authenticated.

| Workflow | Developer question |
|--|--|
| property-trial-budget | Did a completed property campaign meet the required valid trial budget despite discards? |
| generator-discard | Did explicit comparable generator discard fractions increase or exceed a stated budget? |
| counterexample-minimization | Did recorded shrinking preserve the same failure fingerprint while reducing input bytes? |
| seed-replay | Did repeated explicit same-seed replay receipts disagree in observed outcome or failure fingerprint? |
| label-coverage | Which declared generated-input classification labels miss their minimum observed fractions? Labels may overlap. |
| seed-schedule | Which explicit planned seeds lack the required number of completed attempt receipts? |
| boundary-bins | Which disjoint declared numeric input ranges or boundaries are undersampled? |
| generated-input-diversity | How many exact input digests repeat, and does a complete population meet the distinct-input count contract? |
| model-transition-coverage | Which explicitly required state/action/state transitions were unobserved or undeclared during a stateful test? |
| differential-oracle | Which same-scope paired completed reference and candidate results have unequal exact result fingerprints? |

## Assertion, test-double and side-effect receipts

The analyzer never instruments code or creates mocks. Exact identities,
outcomes, effect records and SHA-256 digests are supplied by the caller.
A matching receipt is not secure provenance or user approval.

| Workflow | Developer question |
|--|--|
| assertion-plan | Did a completed test invocation actually reach every explicitly planned assertion identity? |
| assertion-outcome-conflict | Does a passing test record contradict its explicit failed assertion receipt and stated policy? |
| expected-exception | Did explicitly observed exception type/state satisfy the declared exact expectation? No subclass inference. |
| mock-call-counts | Do observed double-operation counts exceed or fall short of the declared per-operation limits? |
| mock-call-sequence | Is the required operation sequence observed as an ordered subsequence, independent of unrelated calls? |
| stub-use | Which declared stub responses were observed, or fell through to recorded fallback behavior? |
| real-dependency-calls | Did a declared isolated test use a real dependency outside the explicit allowlist? |
| side-effect-policy | Did recorded filesystem, environment, process, network, database or clock effects exceed the exact per-test policy? |
| fixture-immutability | Did a declared immutable test fixture's recorded before/after byte digest change? |
| snapshot-approval-receipts | Do changed golden snapshot digests line up with exact saved review decision receipts, rather than stale approvals? |

## Test impact, ordering and concurrency

These workflows consume explicit test-to-symbol links, not inferred source
analysis. The greedy witness proposal is a bounded heuristic over supplied
associations and is not a guarantee that fewer tests are safe. No job or test
is scheduled or executed. Clock and revision attestations are caller claims.

| Workflow | Developer question |
|--|--|
| changed-symbol-impact | Which distinct test identities are associated with changed symbols by the saved mapping? |
| changed-symbol-selection-gaps | Did an explicit test selection omit tests mapped to changed symbols? |
| unmapped-changed-symbols | Are changed symbols outside mapping coverage or unbound within a declared complete mapping scope? |
| mapping-revision | Does the saved test-to-symbol mapping bind the intended source and test revision pair? |
| impact-witness-plan | Can a bounded greedy witness selection cover declared changed symbols with a stated maximum number of tests? |
| test-order-contract | Did actual saved test order violate declared precedence edges? |
| order-permutation-outcomes | Did comparable explicitly permuted test orders show differing outcomes for the same identity population? Not proof of dependence. |
| prerequisite-readiness | Did test launches precede successful required fixture/job prerequisites in an explicitly common clock? |
| exclusive-resource-overlap | Did recorded test intervals overlap while holding the same explicitly exclusive resource? |
| test-isolation-partition | Are declared mutually incompatible tests assigned together in a proposed concurrent batch? |

## Test dataset and fixture integrity

These workflows compare explicit saved identities and fixture contracts,
not raw personal data, spreadsheets, databases or arbitrary datasets.
Caller-supplied digests are never printed; matching or nonmatching digests
cannot certify anonymization. Numeric fixture reconciliation uses explicit
integer minor units only; no inferred money/currency conversion or accounting
certification.

| Workflow | Developer question |
|--|--|
| temporal-split-leakage | Do recorded events fall on the wrong side of a declared time-based training/holdout boundary? |
| oracle-label-conflict | Does an exact same input digest carry contradictory expected outcome labels? |
| forbidden-fixture-fields | Do saved fixture schema field names contain explicitly forbidden categories? No value scan. |
| redaction-linkability | Do recorded sensitive value digests exactly reappear in the declared sanitized export? |
| duplicate-test-templates | Do distinct test IDs share exact caller-supplied normalized template fingerprints, suggesting review of redundancy? Not proof of semantic equivalence. |

## Harness assurance and actionable test-failure evidence

These are controlled saved normalized observations, never actual fault
injection, application execution, issue-tracker access or assignment.
The zero-failure condition is exact for independent identical Bernoulli
trials under the caller's explicit assumption; it does not establish
independence, safety or a general statistical result for nonzero failures.

| Workflow | Developer question |
|--|--|
| harness-controls | Do explicitly expected positive and negative harness control outcomes agree with their observed results? |
| fault-detection | Did an explicitly recorded injected fault trigger its declared detection check, distinguishing unverified injection? |
| fault-restoration | Did an explicitly changed faulted resource digest return to its required baseline after the recorded restoration? |
| metamorphic-relation | Do original/transformed numeric result receipts satisfy a declared exact relation, independent of a golden output? |
| zero-failure-confidence | Under complete caller-attested IID trials and zero failures, does an exact one-sided probability/confidence condition hold? |
| reporter-consistency | Do intentionally overlapping reporters disagree on the same test outcome in the same declared invocation? |
| failure-artifact-completeness | Which failed tests lack explicit required diagnostic artifact types? |
| reproduction-recipe | Which failed tests have missing or incomplete declared reproduction metadata field receipts? No recipe execution. |
| failure-owner-routes | Which failed tests have no declared owner or ambiguous ownership mapping? No outreach or assignment. |
| known-failure-disposition | Is an explicitly linked issue status inconsistent with current recorded test outcome (e.g. closed issue, failing test)? |

## Test synchronization and virtual-time evidence (cross-lane replacements)

Five original generic data-integrity routes are retained in the private
development source/fixtures solely for historical evidence:
dataset-split-leakage, group-split-leakage, fixture-references,
fixture-relationship-cardinality and fixture-reconciliation.
They overlap another lane's workflows, are excluded from the proposed source
CLI dispatch and are **not counted** as public capabilities. The exact
original 100-handler checkpoint is preserved in Git history. These five
distinct test lifecycle questions replace them:

| Workflow | Developer question |
|--|--|
| synchronization-barrier | Did an explicitly recorded synchronization barrier release before required test-worker arrivals? Missing incomplete evidence is not a violation. |
| virtual-timer-schedule | Do saved fake-clock timer events show early firing, firing after cancellation or an undrained due timer? |
| cancellation-effects | Do recorded operations emit disallowed effects after acknowledged cancellation, distinct from permitted cleanup and equal-time ambiguity? |
| teardown-finalization-order | Did explicit registered test finalizers execute in reverse (LIFO) order as declared, distinct from resource release counts? |
| polling-stability | Does a recorded eventual-consistency poll's declared completion agree with consecutive observed stable condition and deadline? |

All events are caller-provided observations on explicitly shared clocks.
No synchronization, scheduling, cancellation, timer or polling operation is
performed by CoverWhy.
