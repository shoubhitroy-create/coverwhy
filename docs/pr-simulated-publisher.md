# Local simulated check/comment publisher journal (source-only)

This is a POSIX **offline simulator**, not a GitHub publisher, hosted check,
or API client. It never reads tokens, contacts a network, deploys anything,
or claims exactly-once production delivery. No installed console script.
It consumes the stronger W13 semantic-intent guard receipt: the caller must
independently retain the exact expected SHA-256 of its trusted guard result.
Passing an attacker-chosen receipt and its own checksum proves nothing.
The simulator does not re-run the raw semantic replay.

Use a new, empty, owner-controlled local directory (not a shared filesystem).
Initialize explicitly:

    mkdir -m 700 local-simulation
    python -m coverwhy_pr_simulated_publisher init --journal-dir local-simulation

Run a selected pinned projection:

    python -m coverwhy_pr_simulated_publisher apply --journal-dir local-simulation \
      --guard semantic-intent.json --expect-guard-sha256 EXPECTED_SHA256 \
      --intent intent.json --check check.json --comment comment.json

Omit the last argument only when the pinned intent explicitly has no comment.
The guard pins the identity manifest and exact check/comment-plan bytes;
the adapter revalidates projections with the existing receipt and planner
contracts. It records both the exact original plan-file digest and canonical
request-body digest, expected numeric local receipt IDs, and bound attempt plan
digest. Guard failures cannot create simulated effects. A legitimate failed
native or policy check can be simulated and preserves its nonzero result;
success never implies publication authorization.

The idempotency key is repository, PR, workflow, run number and run attempt.
Head, base, author ID, pinned guard and exact bodies are bound to its stored
plan: changing a head for the same attempt conflicts, not a new Check Run.
A newer run/attempt gets its own simulated check. Comment create requires no
prior managed slot; update requires matching author, comment ID, prior body
SHA-256 and strictly increasing sequence. An unresolved earlier attempt
blocks later plans on that stream. A repeated identical completed plan returns
noop with existing receipts; unchanged journal/mock bytes. No implicit comment
is generated. The existing preflight intentionally does not authorize a
planner-generated noop action; this simulator's noop means an already
completed identical pinned write plan, not a new write.

## Local fail-closed recovery

Two separate JSON files under one permanent exclusive flock inode:
journal.json (planned ready/pending/done transitions) and mock-effects.json
(simulated remote model). No real remote operation or use of real response IDs.
Directories and files use anchored no-follow operations, reject linked aliases,
and restrict writable shared directories. A record uses exclusive temporary
file, fsync file, atomic replacement, fsync parent directory. The simulator
checks inter-ledger consistency, expected operation ID and exact response
projection before accepting completion; no lock file deletion or
reinitialization over existing state. State bounds: 256 attempts and 4 MiB
per state file; stop rather than silently evict old idempotency evidence.

- Before durable pending marker: no operation initiated; repeat can proceed.
- Pending marker, no exact mock receipt: **ambiguous/blocked** even if current
  mock file appears to show no effect. Never blindly repeat.
- Pending marker and exact independently retained mock response: normal apply
  blocks; explicit reconcile operation checks expected ID, plan and request
  hashes, canonical body, exact head and content. It adopts that effect without
  duplicate, then may continue a still-ready subsequent operation in the
  same pinned plan. It will never initiate an operation with unresolved
  pending evidence. If uncertain, stop.
- Done: repeated exact plan validates the stored receipt and returns noop.
- A modified/missing journal or effect ledger, conflicting projection, stale
  comment precondition or held lock blocks; it does not create a replacement.

Run reconcile with same arguments as apply, replacing subcommand. Exit is
native failure first when already known, otherwise strict check result on
successful simulation (0/1); 2 for uncertainty/invalid input. Result fields
always publisher_authorized=false, network_used=false and
exactly_once_proven=false.

The mock is an independent local persisted effect record, not independent
provider evidence. Caller is trusted to pin receipt bytes and exclusively
control the simulation directory; same-UID malicious edits, NFS semantics,
power-loss guarantees or actual provider eventual-consistency behavior are
not attested. SIGKILL tests exercise explicit boundaries before/after pending
marker and effect, not every syscall/power failure. Directory fsync and
atomic replacement reduce local ambiguity but do not make a remote mutation
atomic. POSIX only; unsupported locations / filesystem failures fail closed.
No claims about actual Codecov or GitHub production parity.
