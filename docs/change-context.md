# What changed around a surprising test or CI result?

Use this **offline patch context** alongside a real coverage, test, lint,
dependency or CI comparison. If a reported metric moved after a configuration
change or a file disappeared, the named file sections and patch line references
can give you useful things to inspect. The patch does not prove why the metric
moved, which tests ran, whether the change is risky, or whether the PR is safe.

Try a synthetic patch pair from the repository root:

```console
python -m coverwhy_changes summarize examples/change-context/candidate.patch
python -m coverwhy_changes compare examples/change-context/previous.patch examples/change-context/candidate.patch
```

The newer example includes a source modification, a CI configuration
modification and a documentation rename. It contains **no recognized test-file
section**. That is merely a fact about this patch, not evidence that tests
weren't written or run. You can compare actual test/coverage/lint results from
independently saved reports to decide what to investigate.

For your own Git checkout, **you** choose the relevant revisions and export a
patch using your local Git, for example:

```console
git diff --no-ext-diff --no-color --no-textconv --src-prefix=a/ --dst-prefix=b/ --binary BASE HEAD > change.patch
python -m coverwhy_changes summarize change.patch --json
```

Replace BASE and HEAD with your intended revisions. Choose a new output file,
not a path that contains an existing report or source file. The tool itself
does not execute Git, open a repository, discover files, apply a patch,
contact a service, or run tests. It reads only the explicitly selected patch
file (or '-' for piped input).

## What is observed

- Counts of added, deleted and context **recorded patch lines**, plus exact
  hunk counts and up to eight individual unified hunk ranges/line references per section. The
  parser checks hunk count/coordinate consistency, not source contents.
- Change composition inferred only from transparent filename and directory
  patterns for config, docs, test and source; unknown paths stay unknown.
  Mixed rename/copy categories retain old and new category information.
- Explicit creation, deletion, rename, copy, binary and mode changes. A
  pure rename or mode-only change does not imply inserted/deleted source lines.
  Binary text-line metrics are unavailable; the aggregate counts only actual
  text hunks. Encoded binary blocks have their framing, compressed lengths
  and delta instruction counts checked within resource bounds, without
  reconstructing or applying data. Object hashes are not verified.
- Review reminders attached to observed sections, such as config changes,
  lifecycle changes, binary changes, or large text sections. They are prompts
  for human follow-through, not risk scores, code review findings or gates.
- Compare saved patches by the exact old/new path pair. A missing match means
  only absent from one supplied patch. Content and baseline equality cannot
  be established from patch count equality, and binary-side text-count deltas
  are unavailable.

## Input and privacy contract

Supports conventional one-file-at-a-time Git unified patch sections using
standard prefixes `a/` and `b/`, Git UTF-8 quoting (space-containing and
Unicode names), octal escapes representing valid UTF-8, LF/CRLF records,
newline-at-EOF markers, context or zero-context hunks, lifecycle and mode
metadata, binary marker and standard two-block Git binary patch. Recognizable
empty-file add/delete metadata is accepted using an empty-blob hash prefix;
an abbreviated hash is not verified against a repository.

Combined merge diffs, email-format patches, word diffs, custom prefixes,
unsupported file modes, non-UTF-8 content/path names, control characters in
paths, missing index records for content changes, and malformed/truncated
records fail explicitly. Bounds: 8 MiB input, 100,000 physical lines,
64 KiB per line, 4,096 file sections, and 64 MiB aggregate expanded binary
record verification. A valid but selectively exported patch can still omit
whole files/hunks without a detectable syntax error.

Default text/JSON uses local anonymous section slots, never original content,
names, or raw index hashes. Slots are not stable across unrelated reports.
Use `--show-paths` only for private local inspection; opted-in path names
are rendered as escaped strings. Even the default output can reveal sensitive
counts, categories or change kinds, so review it before sharing.

An analysis exits 0 regardless of findings; malformed inputs exit 2.
**Do not use this preview as a test, coverage, or merge gate.**
