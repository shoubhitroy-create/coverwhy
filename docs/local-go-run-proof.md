# Fixed reviewed local Go run receipt (source-only preview)

This optional tool observes a fixed native Go test invocation in an isolated
materialization of a locally reviewed, clean Git commit. It is separate from
saved-report semantic or Go block-reference checks. The operator must trust
and review the executed source and selected local Go toolchain: **this is not
a hostile-code sandbox**. A test can perform arbitrary operations as the
current user, including network calls. Go dependency/toolchain resolution is
forced offline, but the preview does not claim network isolation or sandboxing.
Do not execute untrusted checkout contents with it.

This deliberately narrow initial scope supports POSIX, a root Go module with
only `go.mod`, ordinary root `.go` files (including native tests), and optional
`coverwhy.json`. The module has exactly a `module` path directive and a `go`
version line; no dependency, workspace, nested module, vendor, replace,
retract or tool directives. The executable must be independently selected
locally as absolute `.../bin/go`; `identify` records the exact Go executable
SHA-256 and version from that selected tool. The surrounding installed
compiler/linker/standard library and runtime are **not whole-toolchain
attested** by this executable hash. Pin the genuine reviewed local trust
inputs independently rather than accepting values from the tested change.

```sh
python -m coverwhy_local_go_run_proof identify --go-executable /trusted/go/bin/go
```

Prepare a request containing exactly the following fields (the hash/nonce and
commit are full lowercase hex):

```json
{"schema":"coverwhy-local-go-run-request-v1","nonce":"<random unique 64-hex nonce>","head":"<reviewed tested commit>","module_path":"example.test/module","module_sha256":"<exact go.mod bytes SHA256>","producer":{"runner":"go-root-native-count-json-v1","go_sha256":"<selected executable SHA256>","go_version":"<exact identify version>"}}
```

Keep the expected raw request SHA and nonce independently. Use a new unique
nonce for each actual execution and an existing output directory outside the
Git project. The source must be at the exact reviewed commit with a clean
tracked/untracked checkout. The preview materializes the pinned commit into
a new temporary directory, verifies the exact module bytes and invokes only
`go test -json -count=1 -covermode=count -coverprofile=<fresh path> .` with
fixed environment, a fresh isolated build cache and no inherited Go
configuration, cgo, workspace or module proxy. Exit0 and ordinary test exit1
are supported only when a real native coverage profile and complete supported
single-package JSON event sequence exist; missing artifacts, build/setup
failure without a usable profile, unsupported scope or other exits cannot
produce a stronger receipt. Stdout/stderr capture and duration are bounded;
this is not a general filesystem/resource sandbox.

```sh
python -m coverwhy_local_go_run_proof run \
  --request request.json --expect-request-sha256 "$REQUEST_PIN" \
  --expect-nonce "$NONCE" --source-repo reviewed-repo \
  --go-executable /trusted/go/bin/go --output-parent native-runs > receipt.json
```

The run creates an exclusive `native-runs/run-<nonce>` directory and refuses
any preexisting entry (never overwrites). It retains exact native
`coverage.out`, `events.jsonl`, and `stderr.txt`, hashes and sizes, observed
native process exit, native statement counts and test-terminal facts. It
preserves actual ordinary test failure as exit1, not exit0; a failed process
without usable evidence emits no receipt. Test-level skip/terminal counts
are evidence of the observed native event stream, not JUnit conversion or
proof that the entire intended test/coverage scope executed.

Keep the raw receipt SHA and actual native exit independently. Verification
checks the original request pin/nonce and trusted receipt pin, selected
exclusive-run directory files, exact hashes/sizes and raw coverage/event
consistency against the receipt. It does not rerun the process, validate the
source checkout again or authenticate the original observer independently.

```sh
python -m coverwhy_local_go_run_proof verify \
  --request request.json --expect-request-sha256 "$REQUEST_PIN" \
  --expect-nonce "$NONCE" --receipt receipt.json \
  --expect-receipt-sha256 "$RECEIPT_PIN" --expect-native-exit "$ACTUAL_EXIT" \
  --output-parent native-runs
```

A verifier refuses wrong nonce, selected raw bytes, mismatched receipt or
changed declaration. An authentic pinned historic receipt and its identical
copied bytes may still verify under the **same** independently selected
nonce; there is no live freshness, global nonce ledger or cryptographic
signer. Do not re-pin an untrusted replacement. The result explicitly
withholds whole-toolchain attestation, native profile completeness, remote
identity/freshness, publisher authorization, source sandboxing and native
JUnit generation. This standalone receipt does not claim semantic PR or
selected delivery lineage: the existing PR evidence requires its own bound
JUnit, request and provider semantics, and this tool makes no JUnit adapter.
No remote calls or automatic CI/policy/publisher/release integration.
