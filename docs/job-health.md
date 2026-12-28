# Diagnose saved CI job metadata

When CI is slow or fails, inspect its structured job list before reading every
line of output. This diagnostic runs offline on data you already saved; it
does not fetch runs, upload data, change CI settings or enforce a gate.

From a source checkout:

```sh
python job_health.py --format github jobs.json
python job_health.py --format gitlab jobs.json --json
python job_health.py --format github before.json after.json
```

The two-input form takes the previous list first and the candidate list second.
You must select the same logical workflow or pipeline across these snapshots.
One input may use `-` to read UTF-8 JSON from standard input. A successful
analysis exits 0 even if jobs failed; an invalid input exits 2.

## What the diagnostic can tell you

1. **Input health.** Select the format explicitly. GitHub input is a saved
   Actions Jobs API response object with a `total_count` and a `jobs` array.
   The GitLab input is a saved Jobs API array for one pipeline. It checks job
   IDs and scope IDs when available, detects duplicate IDs and step numbers,
   and rejects inconsistent counts and mixed run/attempt/pipeline IDs. A
   GitLab array alone does not prove that every API page was exported. For
   GitHub, the declared total must equal the listed job count for pagination
   to be considered complete. Export the relevant attempt rather than a
   mixture of retried attempts. Missing scope or step details are marked.
2. **Outcome health.** Success, failure, timeout, cancellation, skipping,
   neutral, running, queued, not run and unknown results stay distinct.
   Failing step positions are shown even if the outer GitHub job reported
   success. GitLab job arrays do not carry step-level evidence. A GitLab
   `allow_failure` job remains a recorded failure, not proof that the
   pipeline failed.
3. **Slow jobs and steps.** The longest observed execution intervals are
   ranked separately from creation-to-start delays. These delays could
   include prerequisite or runner scheduling time; they are not direct
   measurements of runner queue wait. A missing timestamp does not become a
   zero-duration measurement. Step intervals outside a known job interval
   are withheld. Valid timestamps must include a known UTC offset, and
   a duration is stored as whole milliseconds (truncated after subtracting
   the endpoints).
4. **Before/after drift.** Jobs are matched by exact unique job name (GitHub)
   or exact unique stage/name (GitLab). Different names, matrix texts,
   duplicate names and incompatible known workflow names are not guessed
   to be equivalent. A duration difference is shown only when both records
   report the same terminal execution state and have usable timing.
   Unmatched jobs are only absent from the selected lists; they might have
   been renamed, moved to another matrix, or omitted by pagination. The
   analysis does not establish causes of increased wall time.
5. **Parallelism.** An interval sweep computes the earliest observed start
   through latest observed end, time covered by at least one recorded
   completed execution interval, time with two or more such overlapping
   intervals, and peak simultaneous intervals. These are measures of the
   observed subset only, not a workflow's total runtime or concurrency
   entitlement. Missing jobs/running jobs/omitted intervals can affect all
   measures. No critical path is inferred, and dependency data is
   unavailable in these supported job-list formats.

References in JSON and text use 1-based positions in the input jobs array and
the job's steps array. No raw names, provider IDs, paths, URLs or log contents
are returned. Keep your original metadata exports private, and review the
diagnosis before sharing it. The program does not anonymize your raw file.

## Limits and examples

Input files are capped at 8 MiB, 2,000 jobs, 20,000 steps, 64 nesting levels
and 1,000,000 JSON structural tokens. Single execution intervals longer than
366 days, backward timestamps, unrecognized statuses, missing evidence and
inconsistent spans remain unavailable or inconclusive; they are not
silently substituted. Text output is concise; JSON contains job-level
summaries and up to 20 entries per ranked/failed-step list.

The unit tests include representative GitHub and GitLab metadata, partially
saved responses, duplicate IDs/identities, unknown status, missing clock
evidence, timezone offsets, overlapping jobs, and exact matrix matching.
The GitHub parser was also checked on a live public Actions Jobs response
before this code was packaged; no network connectivity is required to run
the diagnostic. GitLab's live API did not allow the unauthenticated sample
read during that check, so GitLab compatibility is currently fixture-tested.
