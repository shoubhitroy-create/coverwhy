# Trusted GitHub Checks handoff (offline preview, no publisher)

This source-only integration prepares a **local** GitHub Checks create-request
body from a strict CoverWhy policy result and a native test-process status.
It is not a hosted integration, GitHub App, Marketplace listing, or Codecov
service replacement. It never contacts GitHub, uses an API token, fetches
artifacts, runs project tests, publishes a check, or changes a Git checkout.
Use the reviewed candidate implementation of the check-preview export
(`--format github-check-run`); the published 0.8.0 wheel does not provide
this candidate policy/Checks handoff. The candidate retains version text
0.8.0, so a version string is not a sufficient provenance check.

The recipe takes only a tested checkout, explicitly trusted full Git commit
IDs, known native status, optional selected baseline snapshot and its trusted
commit, and a trusted interpreter. It applies the policy from the trusted
base commit, not the PR's possibly weakened policy. It does not promise an
independent coverage report is genuine: tests, build scripts or a compromised
runner can still produce fabricated evidence.

## Try it locally, without a hosted service

Use a real saved report generated from your own tested checkout. The base
commit must already contain a reviewed `coverwhy.json`, for example:

```json
{
  "schema_version": 1,
  "flags": {"unit": {"format": "lcov", "reports": ["coverage-artifact/unit.info"]}},
  "project": {"min": "75"}
}
```

Keep this report path ignored, not tracked. Run the same native test command
and coverage instrumentation as usual, retain its native exit code, and
preserve the exact report. The strict gate must run in a separate trusted job
or environment, from the actual tested commit with **unmodified tracked files**.
The saved report is evidence, not trusted code.

Install the reviewed candidate wheel by exact local path and SHA in a private
isolated environment outside the PR checkout (fresh venv recommended). If you
intentionally replace a different wheel carrying the same 0.8.0 version,
explicitly use `--force-reinstall`; ordinary same-version install can retain
old bytes. For source review, pass `--tool-source /absolute/reviewed/source`
outside the tested checkout. The script uses the selected interpreter in
Python isolated mode and a stripped child environment.

From a POSIX trusted gate with absolute paths and full 40/64-character
lowercase SHA values supplied by trusted CI metadata:

```sh
gate_rc=0
"$TRUSTED_PYTHON" -I -B "$TRUSTED_RECIPE/prepare_check.py" \
  --repo "$TESTED_CHECKOUT" \
  --tested-commit "$TESTED_COMMIT" \
  --policy-commit "$REVIEWED_BASE_COMMIT" \
  --native-exit "$NATIVE_TEST_EXIT" \
  --python "$TRUSTED_PYTHON" \
  --output-dir "$RUNNER_TEMP/coverwhy-check-handoff" --summary || gate_rc=$?
exit "$gate_rc"
```

The output directory must be a **new** path under an existing real trusted
parent outside the PR checkout, tested isolated tool source, and attacker
control. The script fails rather than reuse an existing path or symlink.
Optional `--git-base FULL_SHA` selects a distinct trusted diff base;
otherwise it uses the policy commit. For a real reference snapshot, pass
`--baseline /absolute/selected/snapshot.json --expect-baseline-commit FULL_SHA`
together. The policy engine still verifies that it corresponds to the actual
merge-base. No guess at latest coverage or missing baseline is made. Optional
`--expect-policy-sha256 HEX` is an independently trusted normalized policy
digest (CRLF normalized to LF under the policy lock contract).

### Local artifacts and status

- `check-run.json` is the validated minimized candidate create-request body:
  name, exact tested head SHA, completed status, success/failure conclusion,
  fixed title and summary of status/counts/exit codes. No annotations, report
  paths, coverage lines, source text, test identities or diagnostic content.
- `status.json` is the local completion marker. Require
  `check_ready: true` and verify its `check_payload_sha256` against the
  exact bytes of `check-run.json`. A matching digest is integrity evidence,
  not an authentication token or proof of tests. The marker contains fixed status/exit fields and the check-body digest, not the raw policy digest. Never use a stale file from
  another run. Missing marker, missing payload, or different SHA means no
  publishable request.
- Optional `summary.md` is the same fixed summary, suitable for a trusted
  runner's reviewed step summary. The script does not append anywhere itself.
- `policy.private.json`, `policy.sha256.private.txt`,
  `preview.private.json`, `*.tmp` and `*.stderr.private.txt` are private
  local evidence. **Do not upload the whole directory or append these files
  to a public CI summary.** They may contain paths or untrusted report text.
  Keep under normal private data retention policy or remove after review.

Exit precedence is native failure first, then strict policy failure,
inconclusive evidence or unavailable/no-applicable gate. A strict coverage
pass cannot turn a failed native process green. A valid native failure or
coverage failure can have a valid **failure** check body; capture the
nonzero status until reviewed artifacts have been retained, then exit with it.
A result with no applicable gate fails closed (not zero coverage or success).
Malformed/stale/unbound policy results, unsupported preview records, failed
tool execution and render mismatch emit no ready check body; no synthetic
success result is invented. With native success they return nonzero;
native nonzero retains its original status after valid invocation (invalid or duplicate trusted command metadata is refused before execution). The candidate policy/report
producer and preview validate actual exact thresholds and report digest;
the recipe additionally binds the trust record and check head and verifies
that optional summary equals the validated body.

## Trustworthy CI wiring (outline, not a dispatched workflow)

1. A protected, reviewed workflow runs under `pull_request` with
   **contents: read** only, no write tokens/secrets. Protect workflow files
   and their trusted metadata/control paths with appropriate required review
   or required-workflow rules. Pin reviewed actions and the trusted CoverWhy
   tool bytes; do not install tool code from the PR.
2. The native test job checks out the exact PR head, not a different synthetic
   merge commit unless that is what it will report. It runs the project's
   real test/coverage command and captures native status with a reviewed step
   wrapper. CI test code is untrusted; do not execute it in the policy gate.

   Example shell shape, adapted to your actual native command:

   ```sh
   native=0
   pytest --cov --cov-report=lcov:unit.info || native=$?
   printf 'native_exit=%s\n' "$native" >> "$GITHUB_OUTPUT"
   exit "$native"
   ```

   Keep the native job's failure visible, retain saved coverage on the
   intended success/failure paths, and pass the native step output plus
   platform job status from protected CI metadata to the trusted gate. The
   gate should require a valid exit code and preserve a failed/cancelled/
   skipped or absent test job as nonzero; if no exact process code exists,
   use an explicitly documented failure default (e.g. 1), not fabricated
   exact test metadata. Do not treat an arbitrary artifact value as a trusted
   test status. PR code can still tamper with output/report contents; this
   boundary prevents a valid-looking coverage report from waiving the
   trusted platform failure, not from lying about all test execution.
3. The separate read-only gate job downloads only the selected current-run
   artifact into a private temporary location, checks out that same exact
   tested commit, copies only the expected regular named report into a new
   ignored directory, and invokes the recipe above using trusted full SHAs.
   Do not run PR tests/builds/hooks, execute artifact contents, trust
   repository-supplied configuration paths, or expose secrets in this job.
   The trusted policy-commit must be the reviewed base from the event/rules,
   not an arbitrary SHA asserted by the check report. Keep raw policy output
   private; if optionally retaining the minimized request for authorized
   review, upload **only** the explicit `status.json` and `check-run.json`
   (and optional reviewed `summary.md`) after checking the marker and digest,
   then propagate the original gate_rc. Rejected/missing check body does not
   get published by this recipe.
4. If testing GitHub's synthetic merge commit instead of the branch head,
   use its exact SHA in both jobs and in the request. Do not relabel a merge
   result as a check against a different PR head. A new SHA means a new check
   artifact/independent reviewed run; exact API head selection is the
   publisher's responsibility.

A maintainer may **separately opt in** to a trusted publisher after review.
GitHub's Checks create endpoint requires an authorized GitHub App with
repository `checks:write` permission. A publisher must accept only a
reviewed current-run artifact from the protected gate, revalidate exact
repository/installation/run/expected tested-head identity, check completion
status, allowed fixed schema and payload digest, enforce consistent native
and policy statuses, and make the intentionally authorized API request.
Do not hand GitHub credentials to PR code, the offline recipe, a fork PR job,
untrusted received artifacts or a `pull_request_target` job that executes or
checks out untrusted PR code. Fork PR jobs generally lack write authority;
keep this diagnostic local/read-only instead. This recipe has no publisher,
no API call, no automatic check posting or annotation upload. A hash or a JSON
body is not sufficient to authorize a write. See GitHub's
[Checks API](https://docs.github.com/en/rest/checks/runs#create-a-check-run)
and [policy trust details](../../docs/policy-trust.md).

## Local acceptance

`verify_recipe.py` constructs small real Git histories from reviewed saved
native coverage.py LCOV examples and tests the trusted policy and actual local
preview/export implementation. Select a reviewed candidate containing the
check-run exporter, and point at the reviewed native fixture directory:

```sh
python -I -B integrations/github-checks/verify_recipe.py \
  --python /absolute/trusted/python \
  --tool-source /absolute/reviewed/candidate-source \
  --native-fixtures /absolute/reviewed/source/examples/branch-line-adapters \
  --receipts /absolute/private/new-receipt.json
```

Controls distinguish a real local native test success from explicitly
simulated nonzero status codes. Malformed/stale/unknown-gate producer
controls are trusted fixture stubs, not claims that real native reporters
emitted those bytes. The acceptance probe does not build, deploy, call an API
or prove live GitHub check delivery. This POSIX recipe is source-only;
Windows/macOS runtime and hosted CI are not verified.
