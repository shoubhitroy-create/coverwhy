# Explain a saved CI failure in one command (experimental)

This source preview coordinates CoverWhy's existing bounded log, ZIP/gzip,
marker, termination/retry, source-location, timing, matrix and saved Jobs API
analyzers. It adds a single concise explanation, correlation of explicitly
paired metadata/step/log evidence, missing-evidence checks, and a comparison of
two caller-paired saved runs. It neither replaces your CI provider nor declares
a root cause, job success from absence, or merge gate.

## Start with one log or archive

From the source checkout:

```sh
python coverwhy_ci_doctor.py examples/ci-logs/candidate.txt
python coverwhy_ci_doctor.py examples/ci-doctor/before-test.txt --json
python coverwhy_ci_doctor.py saved-ci-logs.zip
python coverwhy_ci_doctor.py saved-ci-logs.zip --member 'job/step.txt'
```

One named regular UTF-8 or BOM-marked UTF-16 log, gzip file, or ZIP archive is
supported by the existing strict reader. You may pipe one saved log as `-`.
For a named ZIP, the doctor validates the archive and reads the sole file
member, or the bounded `.txt`/`.log` file members; no extraction or writes.
When there are more than 16 eligible members, select an exact member or make
an explicit manifest. Non-selected members are counted. A member is a **log
unit**, not necessarily a job: full-job logs and step logs can overlap. No job
identity is inferred from a path or filename. To locate an automatic ZIP
member's source locally, use the existing private
`python coverwhy_ci_preview.py members saved-ci-logs.zip` listing; slots are
validated local-member order, with only eligible text extensions retained when
multiple file members exist. Or select an exact member yourself.

The readable answer distinguishes actual provider metadata (if supplied),
printed process termination/timeout/cancellation, diagnostic marker groups,
source/log references, resource/retry observations and recorded elapsed
intervals. Marker review priority considers explicit failing-step/job linkage
and then concrete diagnostics before generic summaries. This is an inspection
priority, not a proven cause or a count of failed tests. No recognizable
marker does not mean the job passed.

A named plain UTF-8 file can be inspected with `--tail-bytes N`. The report
marks prefix bytes omitted and tail line references as relative to the
retained window, never original file line numbers. Progress redraws and
uninspected long lines are noted; no claim that all diagnostics were captured.

## Pair saved metadata and logs explicitly

Use an explicit local manifest to select multiple log units. Save job metadata
from the relevant Actions Jobs API run/attempt or GitLab Jobs API pipeline
before running the analyzer. It performs no API requests. Manifest example:

```json
{
  "version": 1,
  "metadata": {
    "format": "github",
    "path": "jobs.json",
    "job_labels": {"linux": 1, "windows": 2}
  },
  "logs": [
    {"label": "linux-test", "path": "linux.txt", "job": "linux", "step": 3},
    {"label": "windows-job", "path": "win.zip", "member": "job.txt", "job": "windows"}
  ]
}
```

All manifest file paths are explicit local regular relative paths under the
manifest's directory, with portable forward slashes; no traversal or linked
directories. Do not run manifests from untrusted parties without inspecting
every selected path. A named ZIP entry in a manifest requires an exact
`member`. Plain logs optionally accept `tail_bytes`. Up to 16 log units and
32 job labels; labels are exact short ASCII identifiers. Duplicate log labels,
physical file/member pairs, and duplicate metadata-position mappings are
rejected. Metadata row/step ordinals are **1-based positions in the supplied
lists**, not guessed from the producer filename or provider ID. The caller
must verify each pairing. A `step` requires the corresponding mapped job and
saved GitHub step record. GitLab has no comparable step details. Multiple
log units can map to the same job; groups report distinct caller-declared
jobs, not copies of logs. Without metadata, optional job labels are just
caller-declared groups, not authenticated jobs. Metadata-only manifests
(`logs: []`) provide the saved status and missing-log evidence when logs are
unavailable.

```sh
python coverwhy_ci_doctor.py --manifest examples/ci-doctor/before.json
python coverwhy_ci_doctor.py --manifest examples/ci-doctor/before.json --json
```

This detects whether jobs with recorded failures/timed-out states or failing
steps have usable nonblank explicitly paired logs. It identifies recorded
failing step positions without an exact step-log pairing (a whole-job log is
not a step-specific pairing), distinguishes cancellation and unfinished
statuses from failure, and keeps observed job execution and creation-to-start
separate. Creation-to-start includes scheduling and dependencies; it is not
runner-only queue time. Job intervals and printed log durations can overlap;
never sum them as total active work or a critical path. Incomplete/paginated
or unverified run scope remains explicit.

## Compare two saved attempts or runs

```sh
python coverwhy_ci_doctor.py --manifest examples/ci-doctor/after.json --before examples/ci-doctor/before.json
python coverwhy_ci_doctor.py --manifest examples/ci-doctor/after.json --before examples/ci-doctor/before.json --json
```

Exact caller labels must be provided on both sides. A saved job pair with
incompatible recorded name/workflow/stage identity is not treated as the same
job. Where provider step identities are available, matching requires exact
private step number and name, and unique names on both sides. Renamed,
renumbered or duplicate/unmatched steps are left unmatched, not counted as
fixed. Log pair comparisons also abstain on conflicting job/step pairings.
Reported failure-to-success and success-to-failure transitions describe saved
metadata only. If verified single-run GitHub metadata reports the same run
with a later attempt, that relationship is shown explicitly; differing runs,
same/earlier attempts, GitLab pipelines and unverified context remain distinct.
A later recorded success or absent marker does not prove a repair or flaky
test. Caller selection and recorded identities do not prove identical workload,
configuration, verbosity, shards or environment.

The included synthetic sample has three listed jobs: Linux and macOS report
failure, Windows cancellation. Only Linux has an explicitly paired failing-step
log; macOS lacks a log. The second saved candidate reports Linux success on
attempt 2 and still records macOS failure and Windows cancellation. The
comparison is honest about what was supplied and what remains unknown. It is
not evidence of independent adoption. Tests also produce and inspect a real
local Python unittest failure output.

## Share a compact private-by-default report

```sh
python coverwhy_ci_doctor.py --manifest examples/ci-doctor/after.json --before examples/ci-doctor/before.json --support
```

`--support` emits `kind: coverwhy-ci-doctor-support`, schema version 1,
advisory-only, the current metadata status counts or null, count of distinct
failure-evidence jobs and reconciliation of usable/nonpaired logs, selected
and partial log-unit counts, bounded fixed catalog marker summaries and
comparison counts/attempt relation if supplied. This is suitable for a
consumer that validates its schema; it does not include log text, paths,
producer names/IDs or caller labels. Metadata totals are observed listed jobs,
not the number of jobs from a live run. Top markers have their observed line
counts, log-unit counts and distinct explicit job-group counts. Missing
metadata fields stay null, never zero or green by default.

`--json` returns full positional evidence; `--json --local-labels` explicitly
reveals caller labels, and `--json --local-paths` explicitly includes
recognized source paths using the existing location analyzer. These opt-ins
are for local review, not support reports. Path opt-in is rejected for a
partial tail. Raw excerpts/commands, job/step names, archive names, source
paths and labels are withheld by default. Numeric counts, timings, line
references and even fixed categories may still reveal confidential activity;
review before sharing. This is not anonymization.

## Limits

At most 16 total log units and 32 MiB combined selected/text-byte budget
across both compared runs, 250,000 retained lines total; existing per-file cap
8 MiB and 100,000 lines. Unknown expanded gzip or piped inputs reserve the
whole per-log budget conservatively. ZIP compressed and per-member bounds,
CRC/layout/unsafe-member checks are reused; no extraction. Manifest limit
128 KiB; metadata uses existing bounded Jobs API reader (8 MiB, at most 2,000
jobs and 20,000 steps per saved set). Malformed input aborts, never produces a
green-looking partial result. Empty selected log units explicitly lack evidence.
Metadata, parsing, report records and source locations are bounded; review
omitted-count fields and individual original logs when necessary. The default
text is intentionally short, and complete retained evidence is in local JSON.

No runtime network access, filesystem discovery, command execution, automated
repair, input mutation, or external write. Exit 0 means a report was generated,
not that CI succeeded. Invalid evidence or ordinary output failures return 2;
a consumer closing stdout early is handled normally.
