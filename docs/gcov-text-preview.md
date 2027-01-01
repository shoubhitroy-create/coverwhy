# GNU gcov plain text comparison (candidate)

`coverwhy-gcov` is a separate advisory CLI over saved GNU gcov `.gcov` text
files. It does not change the existing `coverwhy` auto-detection, Action,
changed-line gates, history store, or browser demo. This is candidate source,
not a claim about the published v0.8.0 package.

Build and run your instrumented program, then export plain gcov text from the
corresponding build directory. Check the compiler/producer exit status, stderr,
and expected output files before keeping the reports. For example:

```sh
gcc --coverage -O0 -c main.c helper.c
gcc --coverage main.o helper.o -o demo
./demo
gcov main.c helper.c
```

Save the reports for each independent, comparable baseline and candidate run.
Provide separate, explicitly selected files for each source, repeating the
side option if needed:

```sh
coverwhy-gcov --base saved/base/main.c.gcov --base saved/base/helper.c.gcov \
              --head saved/head/main.c.gcov --head saved/head/helper.c.gcov
```

The command returns advisory JSON (exit 0 for parsed observations, 2 for
unreadable/malformed/unsupported input). The ordinary file-count comparison
uses exact integer pairs and a source-name match, with denominator and scope
signals. Additional `line_execution_detail` rows give each reported source's
executed, measured, partial and exceptional-unexecuted line counts. A missing
side is `null`, not an observed zero. `status: observed_only` is not a gate.

The metric is **observed executed physical source-line rows** in the selected
plain gcov text files. Plain positive decimal counts, including `1*`, contribute
one observed executed row. A starred row means some block evidence is
unexecuted; the adapter exposes it separately. `#####` and `=====` both mark
measured but unexecuted rows, with the exceptional-only marker counted
separately. `-` is unmeasured, not uncovered. No statement, branch, basic-block,
condition, function or fully-executed-line percentage is inferred.

**Native gcov stdout summary parity is not established.** Native gcov may
count repeated function-instance or object-level contributions that do not
appear as separate physical rows in the saved text. In a real GCC 14.2 trial
with two C++ objects sharing an inline header, the header's native stdout
summary was 4/6 while its plain `.gcov` artifact contained two measured,
starred, executed physical rows (2/2). The selected native total changed
11/16→13/16; the observed physical-row comparison changed 9/12→11/12. These
are different metrics, not rounding error or reconstructed native coverage.
Both Source-only and full-header reports remain advisory, with
`native_summary_parity_established: false`.

The narrow supported input is one uncolored plain per-source report, with
UTF-8 printable `Source` and contiguous physical rows. Native single-object
reports include `Graph`, `Data`, positive `Runs`, optionally `Working directory`
/`Programs`; native multi-object `gcov main.c helper.c` on GCC 14.2 emits only
`Source` in each report. The latter is supported but explicitly labeled
`run_metadata_present: false`, with source-only report counts. Partial sets of
run metadata are rejected; even present metadata does not authenticate a run.
Header order is not assumed. Unknown metadata, human-readable counts, extra block/branch/function
rows, C++ instantiation-detail groups/duplicate line rows, missing recorded data,
malformed counts and duplicate or recognized aliased source identities in a
collection are rejected. Use a compatible LCOV or Cobertura export (for example
from gcovr) for those dialects, not a lossy edit to the report. `.gcda`, `.gcno`,
compressed gcov JSON and multi-source text `gcov --stdout` are outside text mode.
See the [separate JSON v2 mode](#intermediate-json-v2-preview) below.

Input files must be explicitly selected bounded, unlinked local files; limit
128 files, 32 MiB and 500,000 physical lines per side, 8 MiB per file. No source
or graph/data path named by a report is opened. Source text, graph/data paths,
working directory and run counts are not printed. Literal `Source` identities
and aggregate metrics are included in the local output, so review before sharing.
Do not submit credentials or private reports to a hosted service to use this CLI.

Plain gcov text has no end-of-report checksum or internal aggregate to attest
completeness. A cleanly truncated tail, missing source report, stale data or a
changed compiler/configuration may be undetectable. The adapter does not match
source lines across revisions, prove report-to-commit provenance, or certify a
complete test run. Keep native coverage and CI gates; use comparable builds and
verify native producer summaries independently.

Native verification in `test_gcov_text.py` uses actual GCC/gcov C and C++
program executions (including `*` and `=====`). Small non-overlapping source
fixtures match native stdout counts; the shared-inline-header fixture explicitly
exercises the native-summary divergence above. Other dialects have explicit
rejection tests. GCC documentation: [Invoking gcov 14.x](https://gcc.gnu.org/onlinedocs/gcc-14.1.0/gcc/Invoking-Gcov.html#Invoking-Gcov).


## Intermediate JSON v2 (preview)

For GCC 14 gcov's native intermediate format, there's no need to convert to
LCOV. In each comparable instrumented build directory, run the program, then
`gcov -j -b -c sample.c` and save the resulting `sample.gcov.json.gz`.
Check gcov's status, stderr and expected data files. To save uncompressed
JSON, use `gcov -j -b -c -t sample.c > sample.json` instead. Compare the two
saved artifacts using the candidate's existing command:

```sh
coverwhy-gcov --format json-v2 --base saved/base.gcov.json.gz --head saved/head.gcov.json.gz
```

- **Lines:** `before` and `after` count positive-count line **instances** over
  all reported line instances. The same numbered C++ source line instantiated
  for two functions counts twice. `distinct_measured_line_numbers` counts it
  once per source; it isn't the rate denominator.
- **Branches:** `taken_branch_records` counts reported arcs with positive
  counts; `branch_records` is the number of reported arcs (including reported
  exception arcs). These are *taken at least once*, not gcov's separate
  “Branches executed” figure. Both fields are null when no arcs were reported:
  a missing `-b` export cannot establish 0% or 100%. No attempt is made to
  match branch identities across revisions or derive condition coverage.
- **Scope:** One v2 document per side; at most 128 source records; 4 MiB
  per document, both stored and expanded. Accepts explicit UTF-8 JSON or one
  gzip member; no extraction to disk. Duplicate source aliases or repeated
  (source, line number, function name) records are rejected, not merged.
  Source identities are literal report labels and are included in output;
  an absolute producer working directory, when provided, is used only to reject
  duplicate relative/absolute spellings within that export. No source path is
  opened or paired across exports by this check. Build directories and function
  names are not displayed as separate metadata fields. Compare like-for-like
  compiler flags, source roots and object sets. Neither an empty graph-only
  run, stale counters, omitted artifacts, nor a clean truncation of the set
  of valid records can generally be detected.
- **Evidence:** On Linux GCC/gcov 14.2.0, a two-path C function produced
  5/6→6/6 executed line instances and 1/2→2/2 taken arcs while gcov's source
  “Branches executed” remained 100%. A C++ template example reported 3/3 line
  instances on just 2 distinct physical line numbers and 2/4 taken arcs.
  `python -m unittest test_gcov_json_v2` reruns those comparisons when the
  pinned native tools are available. No claim of general native summary
  parity, native Windows/macOS verification or a coverage gate.

## Intermediate JSON v1 (advisory preview)

For saved reports emitted by GCC/gcov 13, explicitly select the older dialect:

```sh
coverwhy-gcov --format json-v1 --base saved/base.gcov.json --head saved/head.gcov.json
```

One raw JSON document or a single gzip member per side is supported. The
`coverwhy-gcov-json-v1-advisory-v1` schema reports line instances and
taken-at-least-once branch record counts. No arc records means unavailable
branch counts, not zero coverage. Native source/destination block identities
are absent in v1; no function-entry or branch identity evidence is established
by this command, and `policy_gate_supported` is false. Strict policy input
remains v2 only; neither default text mode nor explicit v2 mode guesses v1.

This preview was checked against the unchanged retained GCC 13.3.0 reports in
`tests/service-native` (manifest includes original/scrubbed checksums and
native export command receipts). Their native LCOV and gcov stdout agree:
4/9 to 11/13 executed source line instances, and 3/6 to 5/8 taken branch
records. GCC 13 was not freshly executed for this candidate; GCC 14 v2
remains a separate dialect. These are observed counts, not provenance,
completeness, cross-revision branch pairing, general producer parity or gates.
