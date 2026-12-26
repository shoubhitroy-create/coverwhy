# Relate recorded findings to changed code (experimental source preview)

When a lint/type-check/build diagnostic changes, the patch and the report
usually live in separate tools. This preview shows whether **explicitly
mapped** finding locations intersect exact changed lines, belong to an
observed changed file, or lack the evidence for that conclusion. It also
groups recorded domains that share an explicitly declared file or module
identity in the same revision side.

This is a local evidence review, not a source scanner, raw report parser,
semantic diff, causal diagnosis, statistical correlation, automatic priority
score or merge gate. It does not run tools, open source files, fetch reports,
expand paths, or guess that equal anonymous slots from different reports
refer to the same file.

## Try a recorded example

```sh
python -m coverwhy_context_changes examples/context-changes/change.patch examples/context-changes/context.json
python -m coverwhy_context_changes examples/context-changes/change.patch examples/context-changes/context.json --json
```

The included patch came from a real Git 2.56.1 diff between two controlled
local synthetic revisions. The normalized finding rows are synthetic
explicit declarations, not a real lint/type-checker run or observed
independent adoption. Their recorded patch SHA-256 is correct. The example
produces ten findings: five exact changed-line intersections, one other
finding in a changed file, one binary-file relationship with no source line
evidence, one outside the recorded changed-file list and two unknown. One
file and two explicitly declared modules contain evidence from different
domains; the stale report is excluded. A local token reused in two reports
does not join their different file identities by accident.

## Choose the two saved inputs

1. Obtain the **existing** standard unified Git patch for the two intended
   revisions. This analyzer never runs Git. Its patch parser accepts standard
   textual/encoded binary Git patch records, not a screenshot, diffstat, or
   arbitrary source directory. Save a complete newline-terminated patch
   without custom headers; explicitly mark partial data if relevant. The
   module uses the prior checked [Git patch parser](../coverwhy_changes.py).
2. Prepare the small strict context JSON below from the finding records you
   want to review. Keep original report row references locally. A prior
   comparator's private anonymous file-1 or source-1 identifiers are
   **local to that report** and must not be treated as the same across
   independent artifacts. Only the explicit bindings in each report can
   identify which declared canonical file it means.
3. Review the revision/measurement scope and content digest with your own
   trusted workflow. A digest identifies the selected patch bytes, not the
   actual checked-out revision or a cryptographic signature. Never attest
   scope merely because labels, paths or timestamps happen to match.

The normalized interchange is CoverWhy-specific, not native Ruff, SARIF,
mypy, JUnit or CI-log parsing. It needs explicit comparable identities; it
does not reconstruct private location data from anonymized reports.

## Exact manifest contract: schema v1

Every documented field is required, including explicit null for unknown
metadata, unavailable paths or absent location ranges. Unsupported keys are
rejected to avoid quietly ingesting arbitrary diagnostic text or confusing
evidence types. Use short non-sensitive ASCII IDs/labels, exact UTF-8
repository-relative slash paths and full lowercase Git revision IDs
(40 or 64 hexadecimal digits); no absolute paths, backslashes, traversal,
drive prefixes, controls or Unicode/path normalization are guessed.

```json
{
  "schema": "coverwhy-change-context-v1",
  "scope": "example-ci",
  "base_revision": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "head_revision": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "scope_attested": true,
  "patch_sha256": null,
  "patch_complete": false,
  "files": [
    {"id": "file-A", "base_path": "src/handler.py", "head_path": "src/handler.py",
     "module_id": "module-X", "identity_attested": true}
  ],
  "reports": [
    {
      "id": "lint-export",
      "domain": "lint",
      "scope": "example-ci",
      "base_revision": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "head_revision": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
      "complete": true,
      "bindings": [
        {"source_ref": "local-slot-1", "file_id": "file-A", "side": "head",
         "recorded_path": "src/handler.py", "identity_attested": true,
         "line_coordinates_attested": true}
      ],
      "findings": [
        {"id": "report-row-42", "state": "new", "location_ref": "local-slot-1",
         "start_line": 12, "end_line": 14}
      ]
    }
  ]
}
```

The above intentionally lacks a digest and declares an incomplete patch, so
context is inconclusive. Supply the actual full SHA-256 of the saved patch
and attest scope only when you can substantiate it. Unknown or conflicting
scope, revision labels, digest or identity evidence suppresses correlation;
no match is fabricated. A same-revision comparison or mixed Git object-ID
lengths cannot establish distinct comparable snapshots.

- **Canonical files:** each ID and each non-null path must be unique on its
  own side. base_path or head_path can be null for an explicit
  creation/deletion, but not both. identity_attested is the caller's
  explicit identity assertion. A renamed pair must also match the exact
  before/after path of a recorded rename. A copy destination can be a
  separately declared new identity (base_path: null); it is not considered
  continuous with the original source. Replaced, recreated, conflicting or
  unsupported path transitions remain unknown. module_id is an optional
  explicit logical grouping, not a package guessed from filenames.
- **Reports:** one or more explicitly normalized reports with unique local
  IDs, one declared domain from lint, typecheck, compiler,
  ci-error, runtime-error, security-location or static-analysis.
  Their scope and both revision labels must match the attested context for
  joining. A partial report still supplies recorded positive findings; its
  incompleteness remains visible. A report with no supplied rows does not
  establish that it passed.
- **Bindings:** local source_ref is unique inside its own report.
  Explicitly map it to a declared file_id on base or head.
  recorded_path if supplied must exactly equal that file's declared path
  on the chosen side. Use null for an opaque report reference only if the
  explicit caller identity binding itself is warranted. Set
  identity_attested and line_coordinates_attested independently:
  knowing that a diagnostic belongs to a file does not establish that its
  line numbers refer to the same version or coordinate convention as this
  Git patch. Unknown/conflicting references or uncertified aliases do not
  form file or domain associations.
- **Findings:** unique local id per report, caller-supplied state
  new, changed, persistent, resolved, or observed.
  New/changed locations must belong to head; resolved locations must belong
  to base. The analyzer does not infer those historical states. Null
  location_ref means unknown and requires null line fields. Supply
  positive inclusive start_line/end_line together or both null.
  Unsupported/ambiguous records have no silently fabricated locations.

## Interpreting the output

- **Changed lines overlap:** exact intersection with recorded added (+)
  lines in the head revision or removed (-) lines in the baseline.
  Diff hunk context and lines adjacent to a deletion are *not* counted as
  changed. The tool validates the entire patch before deriving disjoint
  ranges. Recorded non-regular file modes and binary changes do not
  establish source line coordinates. An overlap is a place to review, not
  proof that the changed line introduced that finding.
- **Changed file only / line unavailable:** the mapped file has recorded
  patch evidence, but no exact observed line intersection or compatible
  coordinates are available. A partial patch cannot support a negative
  conclusion about overlap. Mode-only and empty file lifecycle changes
  do not invent text change ranges.
- **Outside recorded changed files:** only when context and file mapping
  agree and the caller declares the patch complete. Outside the recorded
  patch does not mean unrelated or unaffected by a change. A net patch
  does not capture transient/reverted changes or cross-file side effects.
- **Unknown / patch scope unknown:** no safe conclusion from the supplied
  revision, digest, mapping or completeness evidence. Review the
  corresponding gap code(s).
- **File/module co-occurrence:** distinct domains with compatible explicit
  location bindings to a common canonical ID on the same revision side.
  Do not combine base and head records as though simultaneously observed,
  infer relative risk from counts, or add incompatible domain measurements.
  Module membership is supplied, never derived from path prefixes. A base
  resolved finding and head new finding stay on different sides.

The JSON report includes exact observed summary counts, report/record slots
(1-based in the manifest), the patch section line, overlapping hunk-line
references and bounded range details, explicit evidence gaps, and a
review checklist. Rows are ordered by kind of evidence, not severity or
responsibility. --top N (1–200) limits displayed detail only; full
aggregate counts and omitted counts remain explicit. A usable report exits
0, including inconclusive findings. Invalid inputs exit 2. No default or
optional automatic gate is defined.

## Privacy and resource limits

Default output contains only fixed domain/state vocabulary, numbered
local slots, numeric ranges/counts and fixed diagnostics. It does not reveal
the original source paths, report/finding IDs, revisions, scope labels,
input digests or arbitrary messages. Explicit --show-paths renders only
declared canonical paths for local review; those paths are not opened.
Even numeric locations and co-occurrence structure can be confidential;
inspect all reports before sharing. This is not a general anonymizer.

Two explicit local regular files only. Symlinks, devices and URL/UNC input
arguments are refused; hostile or concurrently rearranged filesystems are
outside the guarantee. Previously bounded Git patch size is 8 MiB. The
UTF-8 normalized JSON manifest is capped at 4 MiB, 4,096 identities, 16
reports, 10,000 total bindings, 10,000 total findings, nesting depth 10 and
400,000 structural tokens; duplicate JSON keys and noninteger numerics are
rejected. Recorded line indices are positive safe bounded integers.
Hunk intersections use sorted disjoint ranges and prefix counts rather than
retesting every finding against every added line. Each detailed finding
or co-occurrence group retains at most eight references with exact omitted
counts.

The included native Git fixture, independent range arithmetic, malformed
inputs, conflicting scope, rename/copy semantics, partial patch, alias
collision, privacy and actual CLI tests exercise the supported subset. This
remains a separate source preview; no installed script or current public
release change is implied.
