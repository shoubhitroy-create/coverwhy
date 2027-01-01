# Offline provider-to-service handoff (source-only preview)

This narrow adapter uses an explicit caller-pinned artifact inventory, **not** a
live CI connector. The released provider wrapper still performs its own
comparison and preserves the native test exit. Its derived coverage/JUnit JSON
is never treated as raw input to the policy or service.

Run from the source checkout:

```sh
python -m coverwhy_provider_handoff handoff.json --root /private/spool \
  --expect-sha256 "$INDEPENDENT_TRUSTED_HANDOFF_SHA256" > receipt.json
python -m coverwhy_provider_handoff handoff.json --root /private/spool \
  --expect-sha256 "$INDEPENDENT_TRUSTED_HANDOFF_SHA256" --emit-evidence > evidence.json
python -m coverwhy_service init --db evidence.db
python -m coverwhy_service ingest --db evidence.db evidence.json
python -m coverwhy_service query run --db evidence.db --project project \
  --repository owner/repository --run-id run-attempt-1 --require-gate
```

The first invocation's receipt contains the same service evidence, its digest,
policy/config/provider status digests and the verified raw report metadata.
No service schema changes are necessary. The second invocation revalidates the
inputs, and emits the unwrapped service schema. Ensure its canonical digest
matches the first receipt if using both invocations. Neither invocation
executes anything from the supplied reports.

The trusted handoff JSON has exact keys:

- `schema: "coverwhy-provider-service-handoff-v1"`.
- `inventory`: complete `coverwhy-ingest-manifest-v1` object (project,
  repository, branch, commit, run_id, scope, expected_flags, flags);
  run_id must represent the independently known CI attempt, not a reusable
  job identifier. Each flag specifies its raw format and exact logical
  filenames, lengths, hashes and required report count. See
  `coverwhy_ingest.py`. The inventory may not contain aliases or duplicate
  report bytes.
- `provider`: the provider label from the existing portability status
  contract (gitlab-ci, buildkite, jenkins). `status`, `policy`, `config` each
  have `path` (relative to spool), `size`, `sha256`.
- `config` must name root `coverwhy.json`; all its configured flag report
  declarations must be explicit literal paths matching the inventory.
  Carried reports are unsupported here.
- `policy_exit`: actual strict policy subprocess result, 0 or 1 (not an
  advisory result). Its report must include the trust record from
  `--expect-tested-commit` and `--expect-policy-sha256`, and match the selected
  config's normalized digest, tested commit and expected full baseline
  commit. The policy result's reported per-flag format, count, basename,
  byte lengths and hashes must exactly match the pinned raw inventory.
- `baseline_commit`: full known base SHA; matches the policy snapshot and
  provider's explicit baseline_ref.
- `native_exit`: actual native process exit, independently known and
  matching the exact provider status. The provider's effective wrapper exit
  is recorded separately.
- `junit: {"expected": N, "reports": {"shard-id": {"path": ...,
  "size": ..., "sha256": ...}}}`: all required **raw head** JUnit shards
  present (N >= 1), no duplicate bytes/aliases/IDs, incomplete test summaries
  refused. Its declared count is distinct from the service's coverage-shard
  count.
- `observed_at`: UTC timestamp, YYYY-MM-DDTHH:MM:SSZ.

The independent pin must come from a trusted orchestration step, not
recomputed from a potentially edited spool at review time. The wrapper
status format does not carry head or attempt identity; this adapter proves
consistency against the separate pinned inventory, not authentic provider
origin or freshness. Likewise, the existing policy trust fields describe a
locked evaluation; a saved JSON report alone does not cryptographically
authenticate the process. Source bytes/test execution are not replayed by
this builder. Reuse a native exit only for the actual intended attempt.
No access control, hosted validation, service deployment, remote publishing,
or distributed snapshot/atomicity is claimed.

A missing, changed, stale (different independently pinned identity), linked,
or inconsistent required input refuses evidence (exit 2). Incomplete
inventories require regeneration/repair before import. Exit 0 means
**valid evidence constructed**, including valid native-failure evidence,
not a passing job. Keep the native job exit independently, and separately
query the service gate. A valid failing native run can be stored with service
ingest exit 0, then query with --require-gate exits 1. Don't replace a failed
native job's exit with either builder/ingest exit.

The native test uses a genuine local Node test-runner LCOV/JUnit output,
Git worktree trust locks, actual GitLab wrapper and released local wheel,
source policy and service SQLite. No hosted provider is contacted.
