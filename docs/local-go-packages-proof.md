# Reviewed explicit multi-package Go local native run receipt

This source-only preview extends the **scope** of the fixed local Go native
observer without changing the existing root-only W19/W20 request, proof,
reference or verification schemas. It is not a sandbox, remote identity
attestation or automatic policy/PR integration. Only execute trusted,
reviewed source with a trusted installed local toolchain. Tests are code
running as the current user and can perform arbitrary operations, including
network calls. Module/toolchain resolution is forced offline; this does not
isolate the source code's own network or filesystem operations.

Supported scope is deliberately limited: POSIX, independently pinned clean
single Git module, root `go.mod` containing only module and Go-version
lines, optionally root `coverwhy.json`, ordinary root or subdirectory `.go`
source files, safe ASCII directory components (no hidden directories,
`vendor`, `testdata`, nested modules, embed data, assembly, cgo or dependency
configuration). No external module dependency, workspace, auto-downloaded
toolchain or arbitrary source-supplied command/argument. The request must
select **two to sixteen** distinct, lexically sorted exact package import
paths under that module, with root package supported as the bare module
name. Each selected directory must contain native test and non-test Go
files. No wildcard or `./...` traversal, no claimed enumeration of the
entire module. Unselected package tests are not run by the fixed invocation;
reviewed source dependencies may of course execute as imported code and
are not a different claimed tested-package scope.

```sh
python -m coverwhy_local_go_packages_proof identify --go-executable /trusted/go/bin/go
```

Create an independently selected request, with full lowercase hashes and
unique nonce. The Go executable/version come from the selected trusted
local toolchain; a binary hash is not an attestation of its full compiler,
linker, standard library or runtime environment.

```json
{"schema":"coverwhy-local-go-packages-request-v1","nonce":"<unique 64-hex nonce>","head":"<reviewed tested commit>","module_path":"example.test/module","module_sha256":"<exact go.mod SHA256>","producer":{"runner":"go-explicit-packages-native-count-json-v1","go_sha256":"<selected executable SHA256>","go_version":"<identify version>"},"packages":["example.test/module/alpha","example.test/module/beta"]}
```

Retain the expected raw request SHA and expected nonce independently. The
runner materializes exact pinned Git blobs after clean-checkout verification,
uses fixed `go test -json -count=1 -covermode=count -coverprofile=<fresh
path> ./alpha ./beta` with the safe explicit selected package arguments,
fixed offline Go resolution settings and fresh isolated build cache. The
native process output and time are bounded as in the root proof. Existing
nonce output is never overwritten; exact native coverage, JSON event stream
and stderr bytes become the receipt's hashed members.

```sh
python -m coverwhy_local_go_packages_proof run \
  --request request.json --expect-request-sha256 "$REQUEST_PIN" \
  --expect-nonce "$NONCE" --source-repo reviewed-repo \
  --go-executable /trusted/go/bin/go --output-parent native-runs > receipt.json
python -m coverwhy_local_go_packages_proof verify \
  --request request.json --expect-request-sha256 "$REQUEST_PIN" \
  --expect-nonce "$NONCE" --receipt receipt.json \
  --expect-receipt-sha256 "$RECEIPT_PIN" --expect-native-exit "$ACTUAL_EXIT" \
  --output-parent native-runs
```

The recorder separates the aggregate native JSON event stream by exact
selected `Package` identity, preserves each package's original event order,
and validates its complete supported package/test terminals. At least one
executed test terminal and observed coverage statement per selected package
are required. Every native measured file must map to a selected package and
tracked source in the recording step; the verifier rechecks exact selected
raw report bytes, package scope and facts against the independently pinned
receipt. The actual native exit must agree with whether any selected
package failed. A genuine native test failure may produce a usable receipt
and preserves exit1; build failure or missing/unusable package events or
coverage produces no receipt. Unselected or missing package identities,
mismatched raw member or malformed event/report refuse; invalid verification
of an actual failed native process preserves supplied failure exit1.

The receipt reports individual package coverage statement counts and
package/test terminal counts, plus summed observed statements and test
terminals. Parent/subtest terminal records are counted as observed native
records, not guaranteed unique logical tests. It does not prove a full
native instrumentation universe even when every selected package has some
coverage: a syntactically valid truncation within a package can still report
fewer observed statements. Changing the actual raw artifact after an
independently pinned observation refuses verification; a deliberately
re-pinned fabricated receipt undermines that trust assumption. Missing a
whole selected package is separately rejected by the scope check. Scope
supports only the selected native packages, not all module packages or
arbitrary flag/shard aggregation. No global nonce registry, freshness,
cryptographic signer, reference-inventory composition, native JUnit, semantic
PR/selected delivery or publisher authorization. No installed/release or
automatic orchestration integration.

## Try a complete local example

For a copy-ready walkthrough, including the request and SHA selection files,
a genuine successful native run, a genuine failed test that still produces a
valid receipt, and human-readable package summaries, see
[the local two-package example](../examples/local-go-packages/README.md).
It generates only its own small synthetic Git module in a new directory.
