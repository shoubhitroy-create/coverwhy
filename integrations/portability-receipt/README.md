# Compare local GitLab, Buildkite and Jenkins integration outputs

This **source-only, offline review** checks whether three already-saved
CoverWhy integration output directories have the same visible result
semantics. It does not download artifacts, install CoverWhy, run CI/tests,
post comments, submit checks or authenticate a hosting provider. The existing
GitLab and Buildkite scripts already verify required saved report inputs and
emit deterministic provider status/exit metadata; this tool does not duplicate
or modify either wrapper. Jenkins provides a third independent recipe shape.

Use reviewed wrapper output from identical test/report scope, producer
settings and **actual released CoverWhy 0.8.0** pinned wheel SHA-256
e9fa8fd8c50bc62f0ee829223977741e0d1ae0476a1bc7d386c21da51388c40b. Keep native
test outcomes and report provenance separately. Use one fresh private output
directory per provider/run: wrappers may write status after early failure;
an old output file left in a reused directory is not fresh evidence.

## Local review command

Use absolute real directories, one each of GitLab CI, Buildkite and Jenkins.
Their status documents must use the reviewed provider labels gitlab-ci,
buildkite and jenkins, and contain the same declared baseline metadata, mode,
report kind and format. The caller's assertion below explicitly means the
inputs, test scope, thresholds and exporter settings were checked outside
this verifier, not inferred from equal percentages or provider labels.

```sh
python -I -B integrations/portability-receipt/compare_receipts.py \
  --confirm-comparable \
  --artifact-dir /private/outputs/gitlab \
  --artifact-dir /private/outputs/buildkite \
  --artifact-dir /private/outputs/jenkins
```

The command reads only the explicit local files named status.json,
coverage.json and junit.json in each selected directory. Use regular files
(no symlinks or hardlinks) and separate real directories; do not select
untrusted extracted artifact locations through links. Bound each status
document to 64 KiB and each diagnostic JSON to 4 MiB. Local reads check
size, identities and timestamps; duplicate JSON keys, nonfinite constants,
invalid input, malformed data, or substituted file types are refused.
A concurrent malicious writer or compromised local environment is not
made safe by this check; select immutable copies in a trusted directory.

What the receipt compares:

- Reviewed status schema, provider-specific label and pinned release
  metadata; report kind, explicit/auto format, mode, diagnostic status,
  individual diagnostic exits and native process exit. Recompute expected
  effective exit with native status first, then hard errors, then strict
  failures. Reject contradictory reported exits.
- The complete **decoded** coverage/JUnit JSON for every successful
  diagnostic, not just an aggregate percentage. JSON object order and
  whitespace alone do not make a difference. Different arrays, values,
  report paths, scope/line identity, metrics or diagnostic details do.
  No root guessing or path normalization; compare the same report format
  and project-relative evidence.
- Missing/unavailable diagnostics remain distinct from observed diagnostics.
  A preflight missing-artifact status must not be accompanied by stale
  diagnostic files. A successful selected family must have a readable,
  structurally recognizable JSON object; a failed diagnostic may leave no
  stdout or an empty file, but a nonempty failed stdout is refused as
  ambiguous evidence. Unselected families must not acquire old outputs.
- Exact literal baseline metadata equality and count of wrapper errors.
  The original baseline label and error strings are not echoed. They are
  caller metadata, not proof of matching revisions or provenance.

A minimized receipt includes provider labels, fixed statuses, mode/format,
exit codes, artifact availability and mismatch category. It excludes raw
report data, report filenames, source/test identities, diagnostic strings,
raw artifact digests, private baseline names and paths. Comparison digests
of canonical diagnostic contents stay in process memory. Provider order in
the output is fixed; reversing the three input arguments does not change a
matching receipt. Never interpret equal saved output bytes or a declared
wheel SHA in status.json as authentication of CI, genuine execution or
complete reports. This verifier does not attest the actual threshold
configuration or input hashes because the existing provider status schema
does not retain them; caller must explicitly verify comparability.

| Receipt status | Meaning | Process exit |
|---|---|---|
| equivalent_observed_diagnostics | All comparable observed diagnostics and contract fields match | Agreed native/effective provider exit (including real nonzero) |
| equivalent_unavailable_diagnostics | All visible outcome/error fields and available diagnostics match, but evidence is unavailable for at least one selected family | Agreed nonzero provider exit |
| different | Valid individually selected outputs differ in visible semantics | 1, with mismatch categories; no invented shared exit |
| invalid_evidence | Missing status/required diagnostic, duplicate provider/input directory, unsupported format/schema, noncomparable selection, contradictory exit, malformed/unsafe/stale artifact | 2 |

A matching failure is a verified **matching failure**, not a passing coverage
gate. Advisory diagnostic failure may legitimately have effective exit 0;
the diagnostic status remains visible. Preserve native provider job exits
independently; don't wrap this receipt as a replacement for CI's native
test outcome or posted check. This verifier only supports the three
reviewed provider labels and ordinary paired JSON reports described here;
it does not generalize to arbitrary adapters, directory-specific output
schemas or new candidate policy-engine reports.

## Reproduce the local acceptance

Use a reviewed source checkout and exact trusted published 0.8.0 wheel
launchers (absolute paths from one isolated installation, verified wheel
archive digest). The probe uses the existing untouched provider scripts
with their documented offline launcher overrides, genuine previously saved
native Cobertura and JUnit outputs under examples/diagnosis-demos, and
controlled malformed/missing/stale artifact variants. It never dispatches
a real provider job or uses tokens.

```sh
python -I -B integrations/portability-receipt/verify_portability.py \
  --source /absolute/path/to/reviewed/source \
  --coverwhy-bin /absolute/published-0.8.0-venv/bin/coverwhy \
  --tests-bin /absolute/published-0.8.0-venv/bin/coverwhy-tests \
  --receipts /private/new-acceptance.json
```

The optional --archived-root points to already-existing actual local W8
provider output directories named provider-scenario, so their six scenarios
can be replayed without running them again. Other controls use fresh,
locally executed wrappers. The acceptance checks equivalent advisory,
strict coverage/JUnit failure, native failure, missing input,
coverage-only/JUnit-only diagnostics, controlled malformed reports and
differing actual native report pairs; it rejects duplicate paths/providers,
malformed JSON, false green native status, stale/missing/linked artifacts (including an actual second invocation into each reused successful output directory),
contradictory format and baseline metadata, and verifies deterministic
ordering. These are local acceptance checks, not a claim to have hosted
or published a GitLab/Buildkite/Jenkins integration, or to have gained users.
