# Preview a PR check without publishing it

`python -m coverwhy_pr_check_preview` combines a native test process exit
code with the evaluated coverage gates from **one strict** `coverwhy-check`
run. By default it prints one small, deterministic local-plan JSON object
to stdout. Explicit alternative formats produce a GitHub Checks create-request
body or its Markdown summary, still offline. It never calls GitHub, writes
files, executes code from reports or needs a token. The private package
candidate also exposes the same offline preview as
`coverwhy-pr-check-preview`; it is not part of the published v0.8.0 wheel.

Use this when deciding what a CI job would report for a particular PR head.
The earlier changed-line Markdown review and line annotations answer
different questions. This preview never converts a review or an annotation
count to a passing check. Only fixed enum strings, validated commit ID,
gate counts and numerical statuses are exported: no file names, test names,
problem text or coverage report bodies appear in the output.

## Run

In a trusted checkout and protected CI job, run your native tests normally.
Capture the **unmodified** process exit code; do not use the code of
`tee` or an advisory wrapper. The illustration below uses a POSIX shell
and assumes the policy evaluator already knows where to find the reports.
Replace the unittest command with your actual project's test command.
Set `HEAD_SHA` independently from trusted CI event metadata for the *actual
tested PR head*, not a synthetic merge SHA or a value taken from the report.
Use a trusted copy of the tool and the intended policy, not PR-supplied
workflow code with elevated permissions.

```sh
: "${HEAD_SHA:?supply the expected tested PR head SHA}"
umask 077
work=$(mktemp -d) || exit 2
native=0
python -m unittest discover || native=$?

policy=0
python -m coverwhy_policy --config coverwhy.json --commit "$HEAD_SHA" --json > "$work/policy.json" || policy=$?
if [ "$policy" -gt 1 ]; then
  python -m coverwhy_pr_check_preview --head "$HEAD_SHA" --native-exit "$native" --policy-exit "$policy"
else
  digest=$(python -c 'import hashlib,pathlib,sys; print(hashlib.sha256(pathlib.Path(sys.argv[1]).read_bytes()).hexdigest())' "$work/policy.json") || { [ "$native" -ne 0 ] && exit "$native"; exit 2; }
  python -m coverwhy_pr_check_preview --head "$HEAD_SHA" --native-exit "$native" --policy-exit "$policy" \
    --report "$work/policy.json" --report-sha256 "$digest"
fi
```

When the producer and renderer are separate jobs, pass the digest and
exit codes as **trusted producer metadata**, not through the same writable
artifact as the report. Keep the report private; remove the temporary
directory when no longer needed. A digest computed from an attacker-controlled
file is not proof that the file is genuine. The head is a producer declaration;
this adapter does not prove which revision actually ran, whether tests ran or
whether someone weakened the policy. Never publish results from an untrusted
workflow as a required check.

## Contract

The local plan names the head and reports `conclusion` (`success` or
`failure`), `reason`, `policy_result`, the two process exit codes, the
non-advisory policy verdict, gate counts by status and a problem count.
The default plan (also selected by `--format plan`) is **not** an API request.
No hosted check, sticky comment, annotation or branch-protection rule is
created, updated or verified by any output mode.

- Any nonzero native exit takes precedence, including when the policy passed
  or the selected report is invalid. An invalid report emits no plan.
- For a completed policy run, require SHA-256 match, full exact head match,
  strict exit/verdict agreement and consistency of the status counts, scope
  and rule identities, and problems. Native producers determine underlying
  measurements. Determinate project/patch minimum checks must agree with the
  scope's observed counts, display and threshold. Opt-in branch/function
  project and patch minimums must each match their distinct metric row in
  the requested scope, including exact count-based threshold decision, the
  truncated display and status. Missing, aggregate-only, unknown or unlisted
  metric rows are rejected; an inconclusive row has no score and a
  not-applicable metric must have zero measured outcomes. This binds the
  policy receipt, not raw producer coverage or its independent provenance.
  Repeating a head, exit code, path, digest or format is a CLI error;
  a later value can never override earlier producer metadata. A passing
  advisory run emits the same receipt and exit as a strict passing run:
  configure strict mode in trusted CI; the preview cannot prove the invocation.
- A failed or inconclusive policy gives a failing check. With zero applicable
  gates, even a genuinely successful evidence-only policy run previews a
  **failure** (`no_applicable_gate`), not a green threshold check. A mixture
  of passing and N/A gates can pass if nothing failed or was inconclusive.
  This is intentionally stricter than CoverWhy's ordinary policy exit.
- Policy exits above 1 indicate unusable results; no report is read. The
  preview records `policy_execution_error` and never infers success.
- Invalid input, an unknown result schema or contradictory/stale evidence
  produces a fixed error and no check JSON. Supports one explicit, unlinked
  UTF-8 policy JSON file up to 4 MiB and 4,096 unique configured gates.
- Normal exit: native failure code, else policy failure code, else 1 for no
  applicable gates, else 0. Invalid input or output error returns 2 unless
  a known native failure takes precedence. CLI syntax errors return 2.

## Optional GitHub Checks request body and Markdown

Select `--format github-check-run` in either branch of the example above to
write a JSON **create request body** rather than the local plan. The body
contains the validated check name, exact head ID, completed status, the same
success/failure conclusion, and an output title plus a short Markdown summary.
It omits timestamps, details URLs, external IDs, annotations, report filenames,
file paths and raw diagnostic text. The summary shows the native and policy
exit codes, fixed outcome, gate counts and problem count, or explicitly says
those counts are unavailable. The output is deterministic and at most 4 KiB.
For a local Markdown summary (or use by a trusted CI job summary), choose
`--format summary`; it is the same text as the request's output summary.

A completed and failed gate produces a *valid failure body* with a nonzero
exit status. Malformed inputs produce no body. Do not turn inconclusive runs,
zero-applicable-gate runs or native failures into success/neutral. Preserve
the actual preview exit code. In a trusted CI context with a fresh private
temporary directory, replace the rendering step in the earlier example with
the following capture (the values come from that producer, not uploaded report fields):

```sh
preview=0
if [ "$policy" -gt 1 ]; then
  python -m coverwhy_pr_check_preview --head "$HEAD_SHA" --native-exit "$native" --policy-exit "$policy" \
    --format github-check-run > "$work/check-body.json" || preview=$?
else
  python -m coverwhy_pr_check_preview --head "$HEAD_SHA" --native-exit "$native" --policy-exit "$policy" \
    --report "$work/policy.json" --report-sha256 "$digest" --format github-check-run \
    > "$work/check-body.json" || preview=$?
fi
# Hand the exit code and private body (if valid) to the trusted consumer.
# No publication is attempted here.
exit "$preview"
```

An independently authorized publisher may submit a validated, complete
body to GitHub's Create a check run endpoint, `POST /repos/{owner}/{repo}/check-runs`.
See the [official REST API contract](https://docs.github.com/en/rest/checks/runs#create-a-check-run).
The publisher must use credentials for a GitHub App with Checks write permission,
and must independently choose and verify the authorized repository, actual
tested head and trusted report producer. Use the platform's current supported
API version. An empty, partial, malformed or inconsistent output must not
be published as a success. Do not expose elevated credentials to PR-supplied
code or run untrusted fork code in a privileged workflow. GitHub has
fork-related check association restrictions; this offline formatter cannot
guarantee the platform accepts or associates the head. The publisher is
responsible for trusted check registration, duplicate-run/update handling,
API response validation and branch-protection setup. This is not an
installed GitHub App or a hosted check service; no remote behavior has
been validated. Keep the underlying receipt private; paths and raw data
do not belong in the public body.

Local regression replay (includes actual strict policy CLI, not just fixtures):

```sh
python -m unittest test_coverwhy_pr_check_preview test_coverwhy_pr_check_payload
```
