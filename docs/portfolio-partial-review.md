# Observed-only partial JUnit records in a combined portfolio review

Add `--partial-review` to the existing offline combined portfolio command
when you need to inspect reported testcase records from incomplete JUnit
reports alongside the separate coverage endpoint review.

```sh
coverwhy-portfolio --member api main unit - lines base head api-endpoints.json \
  --test-manifest project-series.json --same-scope-per-project --partial-review
```

The explicit opt-in uses schema `coverwhy-local-portfolio-review-v5` with
`review_options` describing whether the existing `--endpoint-records`
and `--outcome-review` options are enabled. Calls without partial review
retain their existing v1-v4 schemas and output. The exact standalone partial
review is carried inside `junit_window_report`, not joined to coverage
endpoints. The existing coverage endpoint report and each project summary
remain unchanged.

Partial slots have observed listed testcase-record counts and bounded
declared-versus-recorded container examples. Adjacent partial pair
comparisons describe only observed record changes. An unavailable, copied or
retry-marked counterpart blocks the pair; no gaps are bridged. No hidden
subtest identities or flakiness are inferred. Every partial comparison stays
inconclusive and contributes no eligible aggregate, repeated outcome, or
timing samples. The independent coverage endpoints do not establish a
window-slot binding.

The existing `--markdown` option displays the separate partial slots and
adjacent pair summaries. The JSON output retains the exact detailed standalone
report. Incomplete evidence continues to exit 2; this is not a CI quality gate.

For Markdown saved via redirected stdout, use UTF-8. On PowerShell set
`$env:PYTHONIOENCODING = "utf-8"` before running the command; on POSIX
prefix it with `PYTHONIOENCODING=utf-8`. A legacy output code page may
not encode a Markdown arrow; check stderr and the saved text rather than
treating an empty export as a completed review.
