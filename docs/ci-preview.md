# CI diagnostic suite (experimental source preview)

This offline tool helps you ask what changed between CI job logs, find evidence
worth reading, and share a report without pasting the log. It is not a service,
not a test runner, and not a pass/fail or merge gate. It runs from this source
checkout on Python 3.9 or later with no third-party runtime dependencies.
Existing CoverWhy CLIs and imports are unchanged.

## Get a first result

```console
python -m coverwhy_ci_preview diagnose examples/ci-logs/candidate.txt
python -m coverwhy_ci_preview compare examples/ci-logs/base.txt examples/ci-logs/candidate.txt
python -m coverwhy_ci_preview diagnose examples/ci-logs/retry.txt
```

In the synthetic retry example, two different process-exit codes appear, a disk-full message is visible, and the explicitly numbered retry wrapper reports an initial failure and eventual success. Neither the disk message nor the retry proves the root cause or test flakiness.

Download a single job's log yourself (plain text, gzip or a ZIP archive), save
it privately and replace the example paths. The diagnosis combines marker
counts, timing evidence, code-location references and explicit process outcome,
retry and resource records. The comparison focuses on marker lines from two
comparable saved jobs; it cannot establish that job scopes match.

```console
python -m coverwhy_ci_preview members saved-jobs.zip
python -m coverwhy_ci_preview diagnose saved-jobs.zip --member "job-name.txt"
python -m coverwhy_ci_preview diagnose large-plain-job.log --tail-bytes 262144 --json
```

The member list explicitly reveals member names; keep it private. A tail is
partial and all its references are relative to the retained window, not
original file line numbers. It cannot establish absence of an earlier failure.
The parser preserves physical LF record numbering and only the last retained
progress frame on overwritten lines. Large, malformed or unsafe archives are
rejected, never extracted.

## Other workflow views

```console
python -m coverwhy_ci_preview matrix --help
python -m coverwhy_ci_preview jobs --help
python -m coverwhy_ci_preview format --help
```

Matrix views summarize multiple user-selected named job logs, using explicit job
IDs/group assignments rather than inferring a job pairing. Job views analyze
saved workflow job metadata (not raw logs). Output views transform a classic
marker/timing report into a human-readable card, Markdown, HTML, possible next
checks or a reduced support payload. For example:

```console
python -m coverwhy_ci_preview diagnose examples/ci-logs/candidate.txt --classic-json | python -m coverwhy_ci_preview format card
```

Use `--json` for the integrated diagnostic schema; `--classic-json` is a
distinct interchange format for the classic output views. It is intentionally
unavailable for known partial/overwritten-progress inputs, since it cannot
represent those input details. Avoid redirecting outputs to any input path.

By default, the diagnosis does not include raw excerpts or source paths.
`--show-paths` explicitly reveals paths printed in the log; only use privately.
Even with paths omitted, review counts, location IDs, numeric codes, timestamps
and other metadata before sharing. None of the previews needs a cloud account,
token, network connection, or installation of a coverage tool.

More detail: [classic log diagnosis](ci-logs.md), [run termination evidence](ci-log-run-failure.md),
[input extensions](log-input-extensions.md), [multi-job log matrix](ci-log-matrix.md), [job metadata](job-health.md), [report views](ci-log-triage.md).
