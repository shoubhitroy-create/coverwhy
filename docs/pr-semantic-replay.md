# Bounded local semantic replay (private source-only preview)

`python -m coverwhy_pr_semantic_replay` is a separate, opt-in, offline
stronger local consistency check. It first runs the normal PR service
preflight, including pinned policy declarations. It then regenerates a
baseline snapshot from independently pinned raw baseline coverage and the local
Git source at the pinned base commit. The same reviewed config and exact
head Git source are used to recompute the original policy report using the
actual evaluator and snapshot parser. The complete canonical report must
match the supplied policy, including measured counts, gates, problems,
source scopes, and trust bindings. The producer is not invoked.

Create a separately trusted replay manifest with exactly these keys:

```json
{
  "schema": "coverwhy-pr-semantic-replay-v1",
  "intent_sha256": "<independently trusted existing PR-intent SHA256>",
  "baseline_inventory": { "...": "existing coverwhy-ingest-manifest-v1 object" },
  "diff_mode": "none"
}
```

The baseline inventory is a complete validated raw report inventory at the
pinned base commit, with the same project, repository, report scope and exact
literal flag report paths as the head inventory. A caller must independently
trust the baseline inventory and pin the whole replay manifest, not accept
pins selected by an unknown producer. If the actual policy invocation used
`--git-base`, select `"merge-base"`; the unique local actual merge base must
equal the pinned base. Never guess a replay invocation or synthesize a
baseline from the head report. `none` means no diff input was used.

```bash
python -m coverwhy_pr_semantic_replay replay.json \
  --expect-sha256 "$REPLAY_PIN" --native-exit "$NATIVE_EXIT" \
  --intent intent.json --root head-spool --handoff handoff.json \
  --query query.json --check check.json \
  --source-repo trusted-local-git-worktree --baseline-root base-spool
```

Include `--comment` only if the original intent pins a comment plan. Same
native-exit precedence and local failure behavior as preflight: rc0 only for
matching eligible success; matching policy/native failure remains nonzero;
unsupported, incomplete or inconsistent evidence exits 2 (or the actual
native failure), with no replay receipt. A successful check sets
`raw_policy_replayed:true`, `native_execution_verified:false`,
`identity_authenticated:false`, `publisher_authorized:false`, and
`remote_freshness_verified:false`.

Narrow support: LCOV, native Go statements and coverage.py JSON lines, relative literal report paths, exactly reviewed root
`coverwhy.json` bytes committed at both endpoints, source_root `.`, project
minimum gates at total/flag level only, no components, carryforward, ignore,
path mapping, separator normalization, branch/function/patch/drop/indirect
gates, symlink/gitlink source, partial/promisor repo or mutable checkout.
All LCOV `SF` identities must name regular tracked files at the selected
commit. For the newly supported Go and coverage.py JSON formats, initial
scope is exactly one flag containing one literal report, with no mixed
units or multi-shard OR aggregation. Go requires a tracked, root-level
`go.mod` and no nested module; native import-qualified paths must use that
exact declared module prefix and map to an exact tracked `.go` file. The
engine keeps weighted Go statement cells, not line counts. coverage.py JSON
requires exact tracked repository-relative paths; mapping aliases, path
rewrites, and absolute paths are refused. Both formats cross-check the
raw verifier's native facts against the actual evaluator snapshot per-file
cells, integer counts and unit, for baseline and head separately. The v2
receipt adds `native_raw_facts_reconciled` with `format` and `unit` for
these two formats; the LCOV receipt remains unchanged. The separate receipt
consumer requires that same exact declaration and complete policy digest.
No branch/function, indirect or patch gates are added, regardless of raw
report contents. Existing explicit `none` or immutable `merge-base` diff
scope only; unsupported producer input or incompatible source/config fails
closed. Source trees are materialized from bounded Git object reads, never
checked out or executed, with file object hashes verified. Strict source
limits: up to 2048 regular files and 32 MiB per tree, report data <=32 MiB per
run, shared Git acquisition deadline. Snapshot completeness must hold for
baseline. Missing, unsupported or otherwise invalid inputs fail closed.

**Not provenance:** this recomputes using the same evaluator rather than an
independent parser or native execution. Source Git commit selection uses a
trusted local repository. A report may be genuinely stale yet byte-identical
to the current native output. The mechanism cannot prove the report was
produced by a particular attempt, infer absent coverage reports, authenticate
a publisher, distinguish replayed identical bytes, or authorize any remote
API call. GitLab/GitHub remote delivery, Windows/macOS and other formats are
not validated by this preview.

## Explicit downstream receipt-consumer guard

The replay producer now emits v2 receipts binding the exact base and head
commits, raw reviewed config digest, raw and canonical whole-policy digests,
complete baseline inventory digest, explicit diff mode, original PR intent,
Check/comment pins, service evidence/query pins, and actual native and policy
exit/result. A downstream offline consumer can require a *separately trusted*
pin of a v2 receipt produced by that replay process and revalidate ordinary
projection evidence independently. Older v1 preflight and v1 semantic
receipts are not sufficient for this stronger intent:

```bash
python -m coverwhy_pr_semantic_intent replay.json \
  --expect-replay-sha256 "$REPLAY_PIN" \
  --semantic-receipt replay-receipt.json \
  --expect-semantic-receipt-sha256 "$TRUSTED_REPLAY_RECEIPT_PIN" \
  --native-exit "$NATIVE_EXIT" --intent intent.json \
  --root head-spool --handoff handoff.json --query query.json --check check.json
```

`--comment` is required when the original intent pins a comment. This guard
reconstructs the exact v2 receipt fields, rechecks the current projection and
requires canonical equality with the independently pinned replay receipt.
Missing pins/files, unsupported config, mismatch or old schemas fail closed.
An honest matched failure remains nonzero. The stronger receipt schema is
`coverwhy-pr-semantic-intent-v1`, with `trusted_receipt_pin_matched:true` and
`raw_policy_reexecuted_by_guard:false`.

**Trust boundary:** the receipt pin must be obtained independently from a
trusted execution of the semantic replay command. Merely hashing an arbitrary
receipt from the report producer is not independent evidence. Like any
hash-based integrity check, the guard cannot tell a forged receipt for which
the caller has independently (but incorrectly) accepted a matching pin from
a receipt really emitted by replay. To avoid this dependency, invoke the
replay command directly with independent raw baseline and source inputs. The
guard does not reacquire raw baseline files or rerun the producer; it consumes
a trusted local receipt, not current remote state. It authorizes no publish.
