# Four practical report and source workflows

This isolated local preview extends the [third-wave preview](third-wave-local-preview.md)
without changing strict coverage/JUnit gates, public pins, live browser or
publisher logic. The four new user utilities are deliberately separate from
the prior 588 active specialist diagnostic selectors. Plan/create/verify and
other stages, guide help, already existing per-report diagnostics and fixed
source checks are not additional distinct capabilities. ZIP inspection and
run-pack review address related saved-report triage needs.

Start with [the beginner walkthrough](beginner-first-five-minutes.md), then
use `coverwhy-platform guide list` and `coverwhy-platform guide show FAMILY ACTION`
for the four curated new entrypoints. The guide explains inputs; it never
executes an analyzer, creates a copy or runs a producer. No new source
examples are bundled in the wheel for these tasks. Use your own explicitly
chosen compatible, ordinary, non-secret saved evidence or a trusted source
checkout's documented controlled examples.

| Need | Initial command template | What it does |
|---|---|---|
| Find usable reports in one saved CI ZIP | `coverwhy-platform report-archive inspect REPORTS.zip --json` | Reads only selected bounded ordinary report ZIP bytes, no extraction; anonymous regular-member slots and current/partial/unrecognized outcomes; no combined coverage or automatic report pairing. |
| Retain actual reports before rerunning tests | `coverwhy-platform run-snapshot plan ROOT NEW_DESTINATION --report RELATIVE_REPORT` | Read-only reviewed plan of exact selected files and a new destination outside root. Only on supported POSIX descriptor-relative operations. |
| Compare multiple matching saved reports | `coverwhy-platform run-pack plan BEFORE_ROOT AFTER_ROOT --local-view` | Explicit selected saved directories, exact compatible relative-path pairs and private local plan digest; no inferred matched scope or aggregate score. |
| Review selected changed Python files together | `coverwhy-platform changed-source-pack plan BEFORE_ROOT AFTER_ROOT --file RELATIVE.py --local-view` | Exact chosen paths, fixed source observations available after reviewed plan; no source execution or arbitrary discovery. |

Run each selected family's `--help` for supported commands, limits and
required flags. The installed guide has fourteen curated first-use questions
but only the existing four verified optional sample workflows; none of these
new four promises a bundled source/report pack.

## Explicit snapshot copy and subsequent comparison

Choose an ordinary local report root and a **new destination** in a trusted
existing private parent directory you own, outside the source root. Do not
use a concurrently hostile/mutable destination namespace, even if permissions
appear private. `plan` writes nothing. Review the selected relative paths,
formats, sizes and local confirmation digest. Only if you intend the local
private copy, repeat your exact selection with:

    coverwhy-platform run-snapshot create ROOT NEW_DESTINATION --report RELATIVE_REPORT --confirm PLAN_CONFIRMATION_DIGEST
    coverwhy-platform run-snapshot verify NEW_DESTINATION

Actual create copies exactly selected report bytes into a new secure directory
and writes a private manifest and completion marker; existing paths are not
overwritten, renamed, deleted or automatically cleaned up. A failed create
may leave a partial directory that is not a verified snapshot. Review it
locally. Never use it as a valid complete pack. Native Windows creation is
deliberately refused, no permissive fallback; this isolated candidate has
actual Linux POSIX results but not native macOS acceptance. See
[the exact snapshot contract](report-snapshot-preview.md).

If you later want to compare two saved sets, verify snapshots individually
and select their `reports/` subdirectories. Run the explicit `run-pack plan`
with local-view and review compatible pairs. Only after confirming intended
same logical reports and matching capture scope:

    coverwhy-platform run-pack compare BEFORE_ROOT AFTER_ROOT --confirm-plan REVIEWED_PLAN_SHA256 --confirm-scope --json

No automatic combined counts, complete-run verdict or successful merge gate.
A plan digest is a local consistency receipt; source/producer authenticity
is not independently proven. Keep opt-in paths and digests private. Existing
strict coverage and JUnit commands remain the explicitly selected actual
gates. See [run-pack evidence boundaries](run-pack-preview.md).

ZIP inspection is read-only of one local ZIP, never an extraction route;
[exact ZIP input requirements](report-archive-viewer.md) describe supported
formats and bounded member structures. Changed-source review likewise first
needs a deliberate explicit path selection, then review the local digest:

    coverwhy-platform changed-source-pack run BEFORE_ROOT AFTER_ROOT --file RELATIVE.py --confirm-plan REVIEWED_PLAN_SHA256 --confirm-scope --json

The fixed source checks do not execute Python or Git, prove call compatibility
or re-run tests. See [changed-source review](changed-source-pack-preview.md).
Default output is privacy-minimized; some opt-in local paths or digests
and derived counts can reveal sensitive context. These are local preview
utilities: no publication, automatic report capture, external access, editor/
browser adapter for these new schemas, or independently verified adoption.
