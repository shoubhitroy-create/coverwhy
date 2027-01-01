# Local reviewed native run proof (source-only preview)

Provider handoff checks selected preexisting report bytes and a declared native
exit. It cannot establish that those bytes were emitted by a new local test
process. This optional separate proof adds evidence under an explicitly
trusted local runner and reviewed-source boundary. It is not generic CI
freshness, remote authenticity, a publisher authorization or a sandbox.

The only available runner is `python-unittest-coverage-json-v1`: fixed
stdlib `unittest` discovery of `tests/test_*.py`, actual coverage.py JSON of
`src/`, no arbitrary commands, config-selected plugins, test selectors or
coverage config, actual JUnit constructed from observed unittest result
callbacks. Multiple/duplicate/unsupported subtest or expected-failure outcome
records fail closed. The worker uses the chosen installed Python/coverage.py
from the trusted local implementation, restricted environment (no inherited
secrets), private materialized source, no Git working directory execution,
and a fixed 90-second timeout. **Do not run unknown or unreviewed source.**
Reviewed code can still execute arbitrary local Python or use the network; this
is not OS process containment. The local filesystem, interpreter, installed
packages, and CoverWhy implementation must be trusted by the operator. The
identity fingerprint covers the selected interpreter binary, package's
Python/native implementation files, version, and worker file, not every
transitive dependency or the OS.

## Operator-owned request and exclusive output

From the trusted source-only CoverWhy checkout and chosen local Python with
coverage.py installed, `python -m coverwhy_local_run_proof identify` displays
its actual worker/interpreter/coverage identity. Independently review and pin
that identity before authorizing a run. Select a fresh unique random 64-char
lowercase hexadecimal nonce yourself; independently retain its expected value
and the request's exact SHA256. The request is an exact JSON object:

```json
{
  "schema": "coverwhy-local-run-request-v1",
  "nonce": "<unique caller-controlled 64 hex>",
  "reviewed_config_sha256": "<raw bytes SHA256 of coverwhy.json at reviewed base>",
  "producer": { "...": "exact independently trusted identify output" },
  "project": "project", "repository": "org/repo", "branch": "feature",
  "head": "<full reviewed tested commit>", "base": "<full reviewed policy commit>",
  "pull_request": 1, "workflow_id": 2, "run_number": 3, "run_attempt": 1, "author_id": 4
}
```

The source repository must be at the exact clean Git head, with no untracked
files. Only bounded regular committed source blobs are materialized into a
new private area; verified committed `coverwhy.json` must exactly match the
pinned base policy and head copy. The existing bounded semantic project-min
scope applies, exactly one coverage-py flag, literal `head.report`, no carry,
globs, metrics, mappings, path aliases or mixed units. The source must not
track `.coverage`, `head.report` or `head.xml`.

```bash
python -m coverwhy_local_run_proof run \
  --request request.json --expect-request-sha256 "$REQUEST_PIN" \
  --expect-nonce "$NONCE" --source-repo reviewed-worktree \
  --output-parent /trusted/local/output-parent > local-run-receipt.json
```

This POSIX preview exclusively creates `run-$NONCE` under the already existing
trusted output parent, refuses any preexisting directory/file/link, and runs
exact fixed worker once. Failed/incomplete runs leave the directory reserved;
never automatically reuse the nonce or overwrite artifacts. Actual generated
`head.report` and `head.xml` must both be regular independently bounded files
with exactly that directory inventory. On an observed native test result,
receipt pins run identity, request, nonce, producer, reviewed policy, actual
native exit, and raw reports' exact path/size/SHA256. Return code 0 for actual
passing tests, 1 for actual native failures with complete raw artifacts, 2 for
unusable proof (no receipt). No remote action is performed. Independently
retain the exact raw receipt digest from that actual trusted run. Exclusivity
only reserves that nonce under that output parent; it does not maintain a
global nonce ledger across machines or output roots.

## Stronger local PR proof: independently retained receipt required

The complete semantic replay and receipt-consuming guard remain separate
requirements. Use the actual runner output bytes in the usual handoff spool,
with the exact reviewed config, actual native exit, and independently pinned
baseline raw report. Then produce the existing semantic replay receipt and
independently trust its digest. To verify the optional stronger local proof:

```bash
python -m coverwhy_local_run_proof verify \
  --request request.json --expect-request-sha256 "$REQUEST_PIN" \
  --expect-nonce "$NONCE" --proof local-run-receipt.json \
  --expect-proof-sha256 "$TRUSTED_LOCAL_RUN_RECEIPT_PIN" \
  --replay-manifest replay.json --expect-replay-sha256 "$REPLAY_PIN" \
  --semantic-receipt semantic.json --expect-semantic-sha256 "$SEMANTIC_PIN" \
  --native-exit "$ACTUAL_NATIVE_RC" --intent intent.json --root head-spool \
  --handoff handoff.json --query query.json --check check.json
```

Include `--comment` only when the original intent requires it. This command
revalidates the existing guarded semantic intent, independently pinned run
request and original run receipt, expected nonce, exact run/attempt/commit/
project/config identities and both raw artifact digests/sizes from current
handoff spool. It emits distinct `coverwhy-pr-local-run-proof-v1` evidence
only on complete matching local receipts, preserving native failure. It does
not reexecute that test process or independently prove remote freshness.
`publisher_authorized` remains false. Projection-only or merely complete
semantic receipts are not this optional local-process proof.

The receipt pin must originate from a trusted independent invocation of this
runner. A producer who fabricates an internally matching receipt whose hash
an operator accepts can still deceive a hash-only verifier. Identical copied
artifacts are indistinguishable by hash; the exclusive producer directory and
independently retained receipt are the distinct benefit. No cryptographic
signature, remote identity, live freshness, global nonce or anti-malicious
same-user filesystem race attestation. Only controlled Linux/POSIX Python
fixtures are tested in this preview; Go/Node/other runner models and native
Windows/macOS remain unsupported/unverified.
