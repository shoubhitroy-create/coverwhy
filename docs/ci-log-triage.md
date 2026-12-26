# Share a CI log finding without sharing the log

These optional local views start from the structured schema-v1 JSON produced by
CoverWhy's [CI log analyzer](ci-logs.md). They do not read raw job logs, check
live CI, determine a root cause, alter your environment, or post anything.
They're intended for a developer reviewing a surprising CI run or preparing a
support request.

From the checkout, using Python 3.9 or later:

```console
python -m coverwhy_logs diagnose saved.log --json | python -m triage_output card
python -m coverwhy_logs compare base.log candidate.log --json | python -m triage_output card
```

The first line is an observed count, the second points to marker types that
are worth inspecting (ordered by count or count change, not by severity),
and the third suggests a possible check. The fourth explicitly warns that
job outcome, scope and cause are unverified.

## Five output choices

| View | Use it for | What it contains |
| --- | --- | --- |
| `card` | Understand the result in a few seconds | Four lines: counts, a bounded marker list, one check, uncertainty. |
| `markdown` | Prepare a draft issue or PR comment | At most eight marker rows with example line references, up to three checks and the caveats. |
| `html` | A locally opened report | Every observed marker family, representative line references, and suggested checks, with semantic heading, table and keyboard navigation. No script, form, external link, image or network dependency. |
| `checks` | Decide what to investigate next | Deterministic category-specific checks, based on observed current-log marker families. |
| `support` | Share a more minimized machine-readable diagnostic after review | Versioned JSON with only fixed metadata, source slots, marker families and bounded counts. No paths, snippets, line references, timestamps, timings or step names. |

Examples:

```console
python -m coverwhy_logs diagnose saved.log --json | python -m triage_output markdown
python -m coverwhy_logs diagnose saved.log --json | python -m triage_output html
python -m coverwhy_logs compare base.log candidate.log --json | python -m triage_output checks
python -m coverwhy_logs diagnose saved.log --json | python -m triage_output support
```

Copy the desired output from stdout into a **new** text file in your editor:
`.md`, `.html` or `.json` as appropriate. Open the HTML file locally in your
browser. Use the links at the top to jump to the evidence or limits, and Tab
to move through the links and scrollable table. Color is not used as the sole
indicator of meaning. If you automate saving output yourself, avoid redirecting
to an input file (a shell might truncate it before analysis starts).

Markdown and HTML are drafts; neither is permission to post or distribute.
Every displayed marker description comes from the classifier's fixed catalog,
never from report-provided descriptions. The original log is needed to inspect
the source lines. Counts are matching lines, not numbers of failed tests.

## Minimized support report and preview

The support view uses a narrower schema than the full diagnosis JSON. The
fixed source slots are `log` for one run, or `base` and `candidate` for a
comparison. There are no fields for an arbitrary customer, repository, job
name, path or host. It includes counts and signature families but deliberately
omits timings and line evidence. It includes a privacy and interpretation
warning inside the JSON.

After saving the support output in a new file, inspect it before sending.
The following immediate pipeline demonstrates the validator and previews the
data that would be included:

```console
python -m coverwhy_logs diagnose saved.log --json | python -m triage_output support | python -m triage_output preview-support
```

You can also use the preview on saved JSON by sending its contents to standard
input. For example, in PowerShell, read the support file as text and pipe it to
`python -m triage_output preview-support`. In POSIX shells:

```console
python -m triage_output preview-support < support.json
```

The validator checks exact schema/version, field sets, known markers, source
slots, integer bounds and matching-count accounting. It rejects added fields,
duplicate signatures/JSON keys, malformed inputs and unknown schema versions.
It **does not** prove that the data came from a real job or that the counts are
accurate. The original report may be fabricated, incomplete, or printed by an
untrusted process. Even minimized counts and marker types can expose internal
activity. No redaction or structure check guarantees anonymization. Keep the
raw logs private and share the minimum your recipient is authorized to see.

## Compatibility and boundaries

- This is a stdin/stdout-only renderer. It does not open paths itself, create
  files, make network requests, execute commands from the report, or run tests.
- It accepts schema-v1 diagnostic/compare JSON, up to 512 KiB. It validates
  the marker data it uses and ignores unrelated metadata; it is **not** a
  complete validator of the original analysis or its timing fields.
  `preview-support` instead validates the distinct exact support schema.
- Marker references are capped by the original classifier (currently eight
  per family per input). Zero observations do not imply success and an absent
  candidate marker is not proof of a fix. Uninspected input lines are always
  counted explicitly.
- Guidance is conditional and read-only. Compare the same job, options, steps
  and logging level. Confirm the final job status separately with your CI
  provider. For exact test identities, use complete test reports rather than
  log marker counts.
- Exit 0 means rendering completed (not the job passed). Exit 2 means an
  invalid/unsupported input or invalid arguments. Avoid using any of these
  views as a test, coverage, or merge gate.

The Python API is `triage_output.render_report(report, format)`, returning
rendered text; `triage_output.validate_support(data)` returns a canonical
copy of validated minimized support data. Invalid inputs raise
`triage_output.ReportError`. Render only compatible data generated by an
appropriate analyzer version.
