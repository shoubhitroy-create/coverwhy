# Review all selected reports for one saved run

Experimental source/local preview-wheel workflow; this is not a claim of
support in the published v0.8.0 package or a change to its stable diagnostics.
This adds **one run-pack workflow**, not another coverage or test engine and
not a new rule for every report format.

A developer often has both a coverage file and a JUnit report from a saved
CI run. The existing doctor can inspect/compare one chosen report; PR-health
requires previously generated diagnostics. Run-pack lets you inspect
all recognized reports in one explicitly selected dedicated report directory,
then compare the exact corresponding files across two saved directories after
one reviewed-plan confirmation. There is no requirement to prepare separate
intermediate comparison JSON files.

## Try a real saved producer example

Run these from a trusted CoverWhy source checkout (Python 3.9+).
The tool itself neither runs tests nor opens a project import path.

    python -m coverwhy_run_pack inspect examples/workspace-kits/python/head
    python -m coverwhy_run_pack plan examples/workspace-kits/python/base examples/workspace-kits/python/head --local-view

The current snapshot has both a coverage.py JSON report showing **4/4
executable lines** and a JUnit report with **2 recorded passing testcases**.
Those counts refer to different units; there is no combined total.

The plan proposes two exact corresponding report pairs and leaves each
uncompared, with its relative path, full report SHA-256 and a local-only
combined plan SHA-256. After checking both saved runs really concern the
intended comparable test selection, tools, source roots, exclusions and
completed shards, copy the actual displayed plan digest:

    python -m coverwhy_run_pack compare examples/workspace-kits/python/base examples/workspace-kits/python/head --confirm-plan ACTUAL_LOCAL_REVIEWED_SHA256 --confirm-scope

The existing trusted engines then report the coverage pair **3/4 → 4/4**
and the JUnit pair **1 → 2 recorded testcases** independently. The caller's
scope assertion does not authenticate any run. The new testcase identity is
observed, not proof of how the workload changed. A coverage increase beside
recorded new skips/failures remains two separate observations, never a
passing verdict or an assertion that one caused the other.

Use --json for the versioned `coverwhy-run-pack-v1` structured preview result;
the schema identifier does not make this a stable released workflow. Use --local-view only when
inspecting private paths and fingerprints. Default output has no source
names, test names, paths, raw excerpts, report hashes or plan digest. If you
only need one raw report and no whole-pack confirmation, the existing doctor
and CoverWhy comparison commands are unchanged.

## Narrow the scope

Select **dedicated local, stable report directories**, not an entire unknown
repository, dependency cache, mounted network filesystem or live producer
output directory. Discovery reuses workspace's bounded coverage & JUnit
recognizer; conventional candidate names are checked by content, not just
suffix. Other specialist evidence types are not guessed, and configuration or
source files are not used as instructions. Use repeated --only RELATIVE_PATH
to limit inspection/pairing exactly; use the same selections for plan and
compare. This selection is not a full-root inventory and does not imply every
test report or shard exists.

- Recognized: Go coverprofiles, coverage.py JSON, LCOV, Cobertura, compatible
  JUnit XML. Malformed or contradictory totals, incomplete LCOV/Cobertura and
  unsupported inputs can be omitted/invalid by the strict discoverer;
  an unrecognized or missing candidate is never a successful observation.
- Pairing: exact same logical relative path, compatible measured format/unit
  and Go mode, **distinct selected bytes**, and no duplicate-content
  ambiguity. Exact names alone do not prove equivalent workload or identity.
  Moved, incompatible, one-sided, ambiguous or unavailable rows stay
  unresolved. Identical bytes are literal equality, not proof of two runs.
  Known generic ordinal report names such as report-001.xml are not
  treated as reliable logical correspondence. For such or moved reports,
  explicitly review the identity and choose two actual files through the
  existing doctor.
- A partial/limited discovery (the existing scanner's partial flag) or
  recognized-pack cap blocks all comparisons. Noncomparable rows and
  exclusions remain visible; exact unblocked pairs can still be compared
  after review without claiming the rest of the pack is complete.
- The optional --base-manifest / --head-manifest (and inspect --manifest)
  accept the existing workspace schema-1 .cw.json inventory.
  These are explicit caller-selected files. Their report lists are checked
  against the actual fresh selected scan; no paths from the manifest are
  opened as selectors. A mismatch, malformed inventory or contradictory
  declared tool/config blocks comparison. Equal labels/hashes are not
  producer authentication.
  Material omissions recorded in the supplied inventory remain separately
  visible as `manifest_material_omissions`, even if those entries disappear
  before the fresh scan. They keep evidence incomplete but do not block
  otherwise eligible per-report observations. Do not add the saved and
  current omission counts: they may refer to the same records. Known outside
  report-name-policy exclusions alone do not imply missing report evidence.

For independently created saved snapshot packs, use the snapshot creator's
explicit verification first and select the verified PACK/reports
directory with original safe relative paths. Ordinary run-pack does **not**
look in parent/sibling folders, authenticate a custom snapshot marker or
assume a copied directory came from a completed capture. Do not pass a
partial or unverified snapshot as a completed run. If your snapshot renamed
reports to opaque ordinal filenames, this is not a supported automatic
identity mapping.

## What confirmation binds

The plan SHA-256 binds the canonical versioned private plan: the chosen
absolute roots and observed root identities, exact normalized relative
selection, fixed budgets, discovered report inventories (paths, formats,
units, modes, sizes and SHA-256), omission/partial states, exact structural
pair states, and any explicit workspace inventory bytes/declared labels.
The plan lists unresolved rows too. It is an integrity check on a reviewed
selection, not a signature, authenticated revision, or shareable report.
It covers recognized selected report bytes and observed omissions, not
every unrelated or unrecognized file.

Compare rebuilds discovery and that exact plan, then checks the supplied
full SHA-256 and caller scope assertion. It re-captures **all recognized
files including unpaired and identical rows** with the anchored protected
reader, validates byte hashes and report identities, and checks inventory
bytes again before calling any analysis worker. Changed plan or unavailable/
changed captured file blocks comparison results. The trusted bounded existing
doctor receives immutable byte buffers, not file paths, discovered commands
or caller project modules. It never opens source paths named inside a report.
Reads are separate, not an atomic filesystem transaction; choose a stable
directory with no concurrent producers.

## Result and limits

The top-level coverwhy-run-pack-v1 result has advisory-only mode/status,
explicit chosen-scope kind, caller confirmation flag, independently verified
scope false, whole-run completeness unverified, observed inventories and
omissions, bounded positional rows, counts **of report rows**, and fixed
limitations. A row's nested diagnostic is the existing doctor aggregate
projection, with fixed additional review labels derived from its available
counts (e.g. newly skipped observed test records); no names, raw paths or
invented causal relations. Diagnostic notes preserve uncertainty.
Exact integral JSON values beyond the interoperable 2^53-1 magnitude are
decimal strings. No default gate/approval, no duplicate counting of
overlapping shards, no percentage or cross-format averaging.

At most 16 recognized reports per tree and 32 MiB combined captured bytes,
8 MiB each; discovery depth 8, 10,000 entries and 32 probes per tree, 15
seconds per discovery. Worker calls are bounded to 15 seconds each and 60
seconds combined across the report pack, using the existing trusted doctor
worker and its Linux address-space limit. Filesystem I/O itself may block
outside the time check. The ordinary protected directory/file boundary
rejects linked ancestors, symlinks, hardlinked reports, special entries,
unsafe/private filenames and unsafe relative selections. POSIX mounted
filesystem provenance, actual producer scope and atomicity are unverified;
native Windows/macOS have not been independently tested here.
No writes, extraction, live network, source execution or external tools.

Exit 0 means an advisory inspect/plan/compare result was delivered, including
explicit unresolved evidence. Exit 2 means invalid arguments, unavailable/
changed evidence, partial or capped discovery, blocked/changed confirmation
or a bounded worker failure. A blocked comparison has no diagnostic rows
claiming a comparison; a worker failure leaves an unavailable row and never
turns it into a successful review.

Native replay tests use the existing recorded Python coverage/JUnit, Go,
Jest LCOV, Maven JUnit and Coverlet Cobertura fixtures. The heterogeneous
test pack exercises independent engine parity only, not reports from one
actual shared project; the Coverlet pair intentionally has distinct merged
inputs documented in the producer kit, not proof of like-for-like coverage.
The remaining malformed, scope, mutation and missing tests use controlled
local fixtures. No independent developer adoption, real third-party run,
new producer support or production release is asserted.
