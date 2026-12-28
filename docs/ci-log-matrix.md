# Triage multiple CI jobs locally (experimental)

When several CI jobs print errors, it can be hard to tell where to start. This
optional advisory command compares recognized diagnostic **marker families**
across the exact logs you select. It never opens repository directories,
discovers jobs, fetches CI artifacts, or reads files named in a log.

Save the relevant plain UTF-8 logs from the CI provider. From a source checkout:

```console
python -m log_matrix summarize --job linux=linux.log --job win=windows.log
```

The text report lists each job's earliest recognized marker with its line
number, frequently repeated markers, and markers seen across more than one or
just one supplied job. The same family can include different test names,
retries or multiple printed copies of a failure. A job with no matching markers
is **not** a passing job. The earliest marker is just the earliest matching
line in that file; it may be a symptom, not the cause.

## Compare selected job maps between runs

Use the same ID for the same explicitly selected job in the two runs. IDs are
caller-declared and case sensitive. Different job IDs are never paired based
on their filenames, log contents or similarity.

```console
python -m log_matrix compare --base-job linux=linux-old.log --candidate-job linux=linux-new.log --candidate-job windows=windows-new.log
```

Here `job-2` only exists in the supplied candidate map. This says nothing about
whether the Windows job existed, passed or failed in the baseline run. The
per-job marker deltas for `job-1` describe observed matching line counts, not
a change in the number of failed tests. If a supplied filename is missing or
unreadable, the command stops with an error instead of treating it as a
missing job. For a stronger comparison, export the same jobs, steps,
configurations and verbosity in both runs. No job correspondence, completeness
or final outcome is independently verified.

## Group jobs by a label you provide

For example, group test jobs by operating system or by interpreter version:

```console
python -m log_matrix summarize --job l1=l1.log --job l2=l2.log --job w1=w1.log --group l1=linux --group l2=linux --group w1=windows
```

Group labels are explicit, never inferred. The report shows marker families
whose **observed proportions** differ across the supplied groups (e.g. 1 of 2
supplied jobs in one group versus 0 of 1 in another). It does not infer an
operating-system bug or statistical significance. Unlabelled jobs remain
ungrouped. A difference based on a partial log is particularly uncertain.

## Privacy and evidence

- By default the report uses numbered job/group slots, ordered by your supplied
  IDs (baseline arguments first, then candidate-only IDs). Slot assignments
  are stable within a report; changing argument order can renumber them.
  References such as `job-3 line 17` mean physical line 17 of that slot's file.
- `--show-labels` is optional and explicitly includes the job and group labels
  you provided, which could reveal private information. Labels are 1–64 ASCII
  letters/digits/dots/underscores/hyphens with an initial letter/digit. Do not
  put secrets into labels. Input filenames, paths and log excerpts are never
  printed. Even counts and line references can reveal information, so review
  before sharing.
- Add `--json` to include all marker and category observations, support counts,
  group differences, up to eight source line references per marker per job,
  and both sides of a comparison. JSON is advisory-only, schema version 1.
  The text report keeps top lists short; it does not replace the original log.
- This command uses the same classifier and redaction as the single-log
  diagnostics. It cannot recognize all problem patterns. Long uninspected
  lines are counted and trigger `partial`. No claim about a fix is made when a
  marker disappears.

## Limits

At most 32 explicitly selected regular files, 32 MiB total (both sides
combined for comparisons), and 250,000 physical records. Per-file limits from
single-job ingestion still apply: 8 MiB, 100,000 lines, 64 KiB per line;
classifier inspection skips normalized lines longer than 4,096 characters.
Repeated references to the same physical file in one map are rejected on
filesystems that expose file identities; separate copies may still represent
the same job. Files must remain stable during the read. Blank, malformed,
oversized, device, link and directory input is rejected; there is no stdin,
archive, URL, auto-pairing or output-file option.

The reader checks the selected file's identity and size against preflight
metadata, and rechecks the open descriptor and named entry before returning
observations. On Windows it holds the file with write and delete sharing
disabled and compares timestamps within the same metadata API, since a fresh
file's path and descriptor timestamps can differ. A changed or inaccessible
saved file is an input error, not a missing job. This is not a filesystem
isolation boundary; choose trusted local input directories.

An analysis exits with 0 even if it finds markers. Invalid input exits with 2.
**Do not make this command a test, coverage, or merge gate.**
