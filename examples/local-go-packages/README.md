# See a real two-package Go proof, locally

This source-preview example creates its own three tiny Go packages in a
new local Git module. It runs test packages `alpha` and `beta` only, leaves
`gamma` unselected, and records two real native runs: all selected tests pass;
then an ordinary `beta` assertion fails. It saves the actual Go coverage and
native JSON test events, each observed native exit, each local proof receipt,
and the corresponding offline verification. You can inspect the exact
request and saved nonce/SHA selection files instead of typing the
full request schema by hand.

**Prerequisites:** a POSIX computer, Python 3.9+, Git, an installed locally
trusted Go toolchain, and this CoverWhy source checkout. No package downloads,
credentials or remote CI needed. The example only executes its own small
controlled source; the Go proof itself is not a sandbox for untrusted tests.
Use your actual reviewed absolute Go executable path. Run from the checkout:

```sh
python -B examples/local-go-packages/reproduce.py \
  --go-executable /trusted/go/bin/go \
  --output ./coverwhy-go-proof-demo
```

Use a **new** output folder each time (an existing directory is refused).
Native Go compilation can take a little time with the intentionally fresh
build cache. The final printout and `summary.json` should show:

| Case | alpha native test | beta native test | actual Go exit | verified receipt exit | observed statements |
|---|---|---|---|---|---|
| pass | pass | pass | 0 | 0 | 2/4 |
| expected-failure | pass | fail | 1 | 1 | 2/4 |

The whole demonstration exits 0 when both expected outcomes match. **That
is not a successful native test in the second case.** The native and verified
failure exits remain 1, even though observed coverage is numerically identical.
Gamma's failing test is deliberately excluded; it is not a reported tested
package. These synthetic fixtures are not independent users or production
repositories.

## Where to look first

Inside the selected output directory:

- `summary.json`: per-package native terminal and observed covered/measured
  statements, native and verification exits, and paths to the exact receipts.
- `pass.request.json`, `expected-failure.request.json`: explicit reviewed
  commit, module digest, selected package identities, pinned producer and nonce.
- `*.selected-request.json`: the demonstration selects the request SHA and
  nonce before running; `*.selected-receipt.json` retains the resulting receipt
  SHA and observed native exit. These controlled selections are not external
  provenance or independent reviewer evidence.
- `*.receipt.json`, `*.verify.stdout`: actual local-run and verified receipts.
- `runs/run-<nonce>/coverage.out`, `events.jsonl`, `stderr.txt`: exact native
  artifacts, including the failing test's genuine JSON terminal evidence.
- `*.run.exit`, `*.verify.exit`, `*.run.stderr`, `*.verify.stderr`: actual
  command outputs and exit status, kept separately from demo success.
- `fixture/`: the local Git module you can examine. Its final revision contains
  the ordinary failing beta test; each earlier receipt pins its corresponding
  distinct committed revision.

To use your own reviewed source, follow [the full proof schema and fixed
runner scope](../../docs/local-go-packages-proof.md). The example's filenames
and SHA files are meant to make the exact evidence inputs easy to find, not
replace independent receipt pinning in a real workflow. The native report
only describes observed instrumented statements, not complete source/test
coverage or the entire module. No JUnit adapter, publisher, hosted checks,
reference-inventory claim or remote attestation is provided here.

## Common ordinary setup problems

- **Output already exists:** choose a new directory; do not reuse a saved
  run or nonce. Existing results are left untouched.
- **Incorrect path to Go:** use the genuine installed `.../bin/go` executable
  that you independently trust, not a relative command name. The source-only
  preview is POSIX and does not install a toolchain.
- **The demo stops after a native command:** inspect the saved `.stderr`,
  `.stdout`, and `.exit` files for that step. A missing or unusable report
  cannot produce a valid native proof. An ordinary failed test can produce
  a valid failure receipt, which is different from an unusable execution.
- **Package selection in your own request:** list two to sixteen distinct,
  sorted exact package import paths with actual source and tests, not a
  wildcard or `./...`; the supported local module/exclusion scope is narrow.
- **Offline verification doesn't match:** check that the request selection,
  receipt selection, actual output parent and native exit belong to the same
  nonce. Do not overwrite or generate replacement trusted pins merely to make
  an old or different result match.
