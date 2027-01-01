# Local PR / aggregate service preflight (source-only preview)

This adapter checks a proposed GitHub Check Run create body and optionally a
saved PR comment create/update plan **before any separate publisher considers
them**. It does not publish, authorize a publisher, authenticate a CI job,
query a live service, run a shell, or establish that a PR is still current.

A standalone check body does not include JUnit, complete shard inventory or
service conflict facts. A successful service ingest merely means a record was
stored. The preflight requires the independently pinned provider handoff,
matching exact service query and check body rather than relying on either
of those success signals alone.

## Prepare

Use the existing provider handoff builder, strict policy report and aggregate
service query documented in [provider-service-handoff.md](provider-service-handoff.md).
For this stricter PR use, create the policy with the explicit trusted
`--policy-commit <base>` and `--expect-tested-commit <head>` bindings, a
paired baseline snapshot and full expected base commit. The handoff's run ID
must be `gh-<workflow_id>-<run_number>-<run_attempt>` using the exact positive
integer identities chosen independently of the candidate. For example,
workflow 11, run 7, attempt 2 has run ID `gh-11-7-2`. This new adapter does
not silently rename any existing service run; other run ID conventions are
not accepted here.

Save one `coverwhy-service-run` query response for that run, including its
canonical aggregate SHA-256. The query's exact bytes have a separate SHA-256.
A trusted upstream orchestration step supplies these pins, not a reviewer
recomputing digests from potentially altered artifacts. The expected intent
manifest pins the provider handoff, service query, canonical aggregate,
Check Run create body and optional existing PR comment plan:

```json
{
  "schema": "coverwhy-pr-service-preflight-v1",
  "project": "fixture",
  "repository": "example/fixture",
  "branch": "main",
  "head": "<full lowercase head ID>",
  "base": "<full lowercase reviewed base ID>",
  "pull_request": 5,
  "workflow_id": 11,
  "run_number": 7,
  "run_attempt": 2,
  "author_id": 99,
  "native_exit": 0,
  "handoff_sha256": "<64 lowercase hex>",
  "query_sha256": "<64 lowercase hex>",
  "evidence_sha256": "<64 lowercase hex>",
  "check_sha256": "<64 lowercase hex>",
  "comment_sha256": null
}
```

All fields are required, and the repository must be canonical lowercase.
For a comment write intent, replace the null with its exact byte digest
and supply `--comment` pointing to the saved plan. The plan must be an exact
create/update from the existing offline planner, not an arbitrary body,
a noop, a skip, or a block. This preflight reconstructs its fixed managed
body and binds repository, PR, author, workflow, run, attempt, head, base,
native exit and check-body digest. It does not replace checking a live saved
event/comment snapshot or the conditional previous-comment receipt in a
future authorized publisher.

Run locally:

```sh
python -m coverwhy_pr_service_preflight intent.json \
  --expect-sha256 "$INDEPENDENT_INTENT_SHA256" \
  --native-exit "$ACTUAL_NATIVE_EXIT" \
  --root /private/spool --handoff handoff.json \
  --query run-query.json --check check-run.json
```

A success intent is eligible in the **local preflight only** if the exact
provider report collection revalidates, the strict policy report's complete
scope and gate inventory (including exact configured thresholds and selected
component flags) matches the pinned configuration, the canonical service
aggregate reconstructs to the same digest, the service query has no recorded conflicts
or shared-source warning, all required coverage and JUnit shards are
identified by raw digest, observed JUnit records include a genuine reported
pass and no failure/error/unknown outcome, the actual native process exit and
provider diagnostic result are clean, and the same strict policy check
counts/report problems are reflected in the minimized proposed Check body.

The gate inventory check rejects an omitted, extra or altered configured
gate even when all artifact digests have been consistently re-pinned. The
check does not re-run the producer's raw coverage, source, baseline or patch
evaluation: internally consistent but incorrect measured counts are not
independently verified here. A stronger semantic replay requires the exact
pinned head/base source, raw reports, replay parameters and trusted evaluator;
do not treat this local projection as that verification.

The shared-source warning is conservative deliberately: it can describe
legitimate unchanged evidence, but the preflight cannot distinguish
replay from an independently executed new attempt. In that case no
success is emitted. Unknown, incomplete or all-skipped JUnit evidence also
cannot establish this stricter approval, regardless of the generic
service's gate. A valid failing intent with matching failure aggregate can
emit a `matched_failure` receipt, without eligibility for success.

Exit 0 is `matched_success`; matching failure returns its real native or
policy failure (or 1 for no applicable passing gate). Blocked/inconsistent
input emits no receipt and exits 2 unless a trusted nonzero native exit
takes precedence. Never replace the original native process return code with
this builder's status. Every emitted receipt includes
`publisher_authorized: false`, `identity_authenticated: false` and
`remote_freshness_verified: false`. Actual byte equality does not authenticate
the caller, CI producer, GitHub identity or attempt; no cross-file filesystem
snapshot or current store state is proven. No credentials, network or remote
action are involved.

Native regression execution from source requires Node, Git, Bash and the
trusted local published 0.8.0 wheel CLI:

```sh
COVERWHY_NATIVE_TEST_BIN=/path/to/coverwhy python -m unittest -v test_pr_service_preflight
```
