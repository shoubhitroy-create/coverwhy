# Selected PR delivery target (experimental source-only)

This optional offline preview compares one previously independently selected
PR delivery target with a pinned semantic guard receipt, its exact proposed
check/comment plans, and its saved aggregate service `query run` response. It
uses the same pure proposal preparation as the simulated publisher and the
existing pinned service dashboard loader. It never runs native code, calls a
provider, opens or modifies a publisher journal, simulates an effect, or
claims current remote state. No installed console script.

The existing simulator rejects conflicting plans and older known attempts on
its local stream. It cannot know that a locally coherent first delivery now
belongs to a different PR head or an unselected workflow/run/attempt if no
newer local record exists. This preview adds an explicit selected-target
comparison, not an allegation of a bug in the simulator's documented local
scope.

A trusted operator/orchestrator independently selects and pins this exact
small JSON snapshot before inspecting candidate-controlled plan bytes:

```json
{
  "schema": "coverwhy-pr-selected-delivery-v1",
  "state": "open",
  "observed_at": "2026-01-02T00:00:00Z",
  "project": "fixture",
  "repository": "example/fixture",
  "branch": "main",
  "head": "<full selected head commit>",
  "base": "<full selected reviewed base commit>",
  "pull_request": 5,
  "workflow_id": 11,
  "run_number": 7,
  "run_attempt": 2,
  "author_id": 99,
  "intent_sha256": "<independently selected intent file SHA-256>",
  "query_sha256": "<independently selected saved run query byte SHA-256>",
  "evidence_sha256": "<independently selected canonical aggregate SHA-256>"
}
```

This snapshot is not a GitHub event or authenticated assertion. Its `state`,
identity and observation time are supplied by the trusted operator. The
selection must refer to exactly one attempt (including workflow), not simply
"latest success". Include the already independently selected intent/query and
canonical aggregate pins. These are separate from the semantic guard receipt
pin. Do not manufacture a selection or pins from a potentially altered
producer artifact; a correctly re-pinned forgery is outside this consistency
check's trust boundary.

```sh
python -m coverwhy_pr_selected_delivery \
  --selection selected-target.json --expect-selection-sha256 "$INDEPENDENT_SELECTION_PIN" \
  --guard semantic-intent.json --expect-guard-sha256 "$INDEPENDENT_GUARD_PIN" \
  --intent intent.json --query query.json --check check.json --comment comment.json
```

Omit `--comment` only for a pinned no-comment intent. The preview compares
exact selection identity and declared open state against the guarded plan;
all selected receipt pins must agree. The selected run query must reconstruct
its pinned aggregate and match the exact selected project/repository/branch,
head and reserved `gh-<workflow>-<run>-<attempt>` run key. A recorded query
conflict blocks. The saved gate/native exit must agree with the guard. A
success also requires complete declared shards, positive observed JUnit tests
without failures/errors/unknowns, and no shared-source warning. The selected
observation timestamp may not predate the saved service observation; this is
only an ordering of pinned declared timestamps, **not** a check of age against
a trusted clock or current remote freshness.

Return 0 only for a matching selected successful check, nonzero (native/policy
failure preserved) for an honest matching selected failure, and 2 with no
receipt for blocked/invalid/mismatched selection. Keep the actual native
job status separate; a diagnostic exit must not replace it. Receipt includes
exact selection, guard, plan, intent, query and aggregate pins and explicit
`identity_authenticated:false`, `remote_freshness_verified:false`,
`publisher_authorized:false`, `network_used:false`,
`journal_read_or_written:false`. It authorizes no publication and is not
consumed automatically by the simulator. An operator may run it as a
precondition for a separately scoped local simulation, without suggesting
that check and subsequent simulation are atomic or freshness remains true.
There is no guarantee about changes occurring after selection; a real
publisher would need independently reviewed live-state verification and
conditional delivery, not this offline receipt alone.

See [semantic replay](pr-semantic-replay.md), [simulated publisher](pr-simulated-publisher.md) and
[selected saved service dashboard](team-dashboard-preview.md) for related
separate source-only components.
