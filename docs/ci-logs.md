# What changed in this CI job?

Try the [two included example job logs](../examples/ci-logs/README.md); no CI account or real logs needed.

Start with the job that surprised you. This local source-checkout command groups recognizable messages, compares their counts with a previous run, and points you to lines worth reading. It **does not** run tests, determine why a job failed, or calculate a new pass/fail status.

## First result in one minute

1. In your CI provider, open **one job** and use its plain-text/raw-log download or export. If the provider gives you an archive, select the relevant plain-text job log yourself. Save it privately as UTF-8 text, e.g. `candidate.log`. Don't enable debug tracing, generate a token, or upload a log to use this tool.
2. From the checkout containing `coverwhy_logs.py` and the four `log_*.py` modules, run:

   ```console
   python -m coverwhy_logs diagnose candidate.log
   ```

3. Open the original file **locally** at a cited line. The numbers start at one and refer to physical lines in the saved file, not a viewer's wrapped screen rows. The report text is a fixed description, not a copy of the line.

For a first dry run, save the following as a new plain-text file. These are illustrative log records, not shell commands:

```text
Installing dependencies
ModuleNotFoundError: No module named 'example'
[INFO] Total time: 1.25 s
```

You should see one missing-module marker pointing to line 2, and Maven's **reported** duration on line 3. Neither tells you how the job ended. A caller could print these same lines intentionally.

## Compare two runs

Save the same job from an earlier revision as `base.log`. Use comparable runner settings, steps, and verbosity. Don't combine multiple jobs or zip archives; interleaving can invalidate timing and counts.

```console
python -m coverwhy_logs compare base.log candidate.log
python -m coverwhy_logs compare base.log candidate.log --json
```

`pytest.failed: 2 -> 3` means three matching log lines versus two. It does **not** prove there was one additional failing test. Retries or different tests can print the same type of marker. “Only in base” means the marker was not observed in the candidate **log**, not that someone fixed a bug. If you need exact test identities, compare complete JUnit reports instead. The CI provider remains the source for the final job status.

## Portable report, no raw excerpts

```console
python -m coverwhy_logs diagnose candidate.log --json
```

The program writes its summary only to standard output. To create a shareable copy, copy **the summary, not the original log**, into a new `.json` or `.txt` file with your text editor. Review it before sending: failure types, file line numbers, counts and elapsed times can still reveal internal information. Avoid redirecting output to an input filename: your shell can truncate it before the tool starts. There's no output-file option, network upload or telemetry.

JSON includes `schema_version`, `mode`, and `advisory_only`. In `diagnose`, read `signals.clusters` for each marker and source line references and `timing.observations` for measured intervals. In `compare`, `comparison.changes` lists the counts, delta, and base/candidate line references. Input paths, runner/group names, test or package names, raw lines, and environment contents are not included. When the original files must stay private, share **only a reviewed report**.

## How to interpret limits

- Text shows at most five marker types (or five changed types); JSON includes unchanged comparisons and all recognized types. Counts are matching lines, not unique failures. Up to eight example line numbers are retained per marker and input, even when the count is larger. Long uninspected lines are explicitly counted; a partial comparison says so.
- Timing uses timestamped GitHub-style log group boundaries when present or supported producer-reported totals (CTest, Maven, Python unittest). Nested intervals can overlap. Don't sum them, assume they cover the entire run, or treat the largest printed duration as proof of a bottleneck. With no usable boundaries or totals the result is **unavailable**, not zero. Text shows up to three timing observations; JSON retains up to 32 and reports additional omissions.
- Inputs must be local regular UTF-8 text files, or `-` for piped/redirected standard input. Either one of the two compare inputs can be `-`, not both. Limits per input: 8 MiB, 100,000 lines, 64 KiB per line. Lines over 4,096 normalized characters are skipped by the marker classifier. No archives, log URLs, or cloud credentials are needed. Blank or unreadable input is an error.
- A completed analysis exits with `0` regardless of which markers it found. Invalid arguments, unsupported input or read failures exit with `2`; diagnostics go to standard error. **Never use this command's exit code as a coverage, test or merge gate.**
