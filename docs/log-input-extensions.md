# Extended saved CI log input

This source-checkout input adapter adds five **offline, local** abilities. It
does not fetch a CI run, download URLs, extract archives, run commands, discover
files, or upload anything. It consumes a single explicit saved job log; never
combine unrelated jobs.

## Read compressed logs and choose one ZIP member

```console
python -m log_input_extended candidate.log.gz
python -m log_input_extended downloaded-logs.zip --list-members
python -m log_input_extended downloaded-logs.zip --member "build/1_test.txt"
```

The standalone input check prints metadata only. It does not diagnose failures.
The integrated diagnostic caller should use `read_log_extended` and pass
`result.lines` to its existing local analysis. A member listing is **private**:
member names are supplied by the archive and may themselves contain sensitive
job names. It intentionally includes names only when explicitly requested.
Listing verifies archive structure and member metadata, not contents or CRCs
of unselected members. Reading validates the chosen member's actual expanded
size and CRC before text processing. A directory cannot be selected as a log.

Gzip supports one complete stream with no trailing data or concatenated
streams. ZIP supports conventional non-split, non-ZIP64 stored and deflated
members (including standard streaming data descriptors); encrypted, linked
or special members, unsupported flags/methods, malformed or overlapping
records, unsafe names and filename aliases are rejected. Archives are bounded
in memory and never extracted. Self-extracting archives, some exotic ZIP
layouts and nested compression are unsupported.

Limits: 16 MiB compressed archive; 512 ZIP entries; 1 MiB ZIP directory;
128 MiB of advertised total expanded ZIP data; 8 MiB expanded selected
member/plain file; 8 MiB decoded UTF-8 text; 100,000 LF-delimited records;
64 KiB UTF-8 per physical record. All limits fail closed, except when an
explicit plain-text tail is requested. Even within these limits, selected
input occupies memory while analyzed. No archive or log declares its own
higher limit.

## Windows text and progress lines

UTF-8, UTF-8 BOM, and UTF-16 LE/BE with corresponding BOM are recognized.
Invalid UTF encodings, UTF-32, embedded NULs and guessed legacy encodings are
not supported. Use a UTF-8 export if in doubt.

A normal CRLF is still one physical record. For bare carriage returns used
to redraw progress, the last visible nonblank frame is retained; earlier
frames are not independent failure events. This is conservative progress
normalization, not terminal emulation: partial overwrite/cursor motion,
line editing and formatting details can be lost. The number of records
with discarded visible frames is `overwritten_lines`; reports should say
earlier frames were omitted when nonzero. Evidence line numbers remain
one-based physical LF records in the chosen decoded log, including blank
records. No terminal controls should be emitted by a report. Credential
pattern masking is best effort, not anonymization; always omit excerpts.

## Inspect the end of an unusually large plain log

```console
python -m log_input_extended large.log --tail-bytes 1048576
```

This explicitly limits reading to the last requested byte window of a
regular, uncompressed UTF-8 file, plus a few format/boundary bytes. If that
window cuts a record, the partial record is discarded; complete records
and a final unterminated record are preserved. If no complete line remains,
the request fails. Tail reads cannot be used with gzip, ZIP members, stdin
or partially read UTF-16. If the entire file fits the request, it is a normal
full read.

`partial=true`, `omitted_prefix_bytes` and `line_reference=retained_window`
identify truncation. In that case line 1 means the first retained record, not
the first line of the original file. The earlier context, start-state of
terminal controls and credential blocks, elapsed time, log-group nesting,
and omitted line counts are unknown. Never call an absent marker a successful
job, report a full-run conclusion, align the window to full-file line numbers,
or compare tail windows as whole logs. The diagnostic caller must refuse
partial comparison unless it visibly propagates these limitations.

## Integration

`log_input_extended.read_log_extended(path, member=None, tail_bytes=None)`
returns `LogReadResult`:
- `lines`: private normalized/redacted evidence for the existing analysis;
- `source_format`: `plain`, `gzip` or `zip`;
- `encoding`: `utf-8`, `utf-8-sig`, `utf-16-le` or `utf-16-be`;
- `partial`: whether a prefix was omitted;
- `omitted_prefix_bytes`: exact number of original plain-text file bytes
  omitted in a tail (zero otherwise);
- `line_reference`: `source` or `retained_window`;
- `overwritten_lines`: number of retained LF records whose earlier visible
  progress frames were discarded.

`list_zip_members(path)` returns named `LogMember(name, size)` values. Error
messages are instances of the existing `LogInputError` and don't include
paths, internal member names, raw log text or original exception details.
A caller should serialize only bounded metadata and its prior fixed
descriptions, never serialize `LogReadResult` (which contains private lines).
