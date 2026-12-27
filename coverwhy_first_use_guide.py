"""Read-only, curated first-use help for selected local preview workflows."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Any, Optional, Sequence

from coverwhy_evidence_io import EvidenceArgumentParser, EvidenceIOError, emit_stdout, read_selected_bytes
from coverwhy_preview_resources import example_path


@dataclass(frozen=True)
class Asset:
    argument: str
    relative: str
    size: int
    sha256: str


@dataclass(frozen=True)
class Guide:
    question: str
    arguments: tuple[str, ...]
    input_contract: str
    capture: tuple[str, ...]
    scope: str
    read_result: str
    reference: str
    samples: tuple[Asset, ...] = ()
    command_includes_workflow: bool = True


# This is intentionally a small curated beginner index, not a complete
# inventory of every reason code or experimental selector.
GUIDES: dict[tuple[str, str], Guide] = {
    ("source-review", "parameter-contract"): Guide(
        "Did a Python function's declared parameter shape change?",
        ("BEFORE.py", "AFTER.py", "--same-scope"),
        "Exactly two selected UTF-8 Python source files. Not JUnit or Git patches.",
        ("From a trusted checkout, save the same logical source file at OLD and NEW revisions.",
         "Example trusted producers: git show OLD:src/api.py ; git show NEW:src/api.py. Save each stdout byte-for-byte to a new file outside the checkout.",
         "Or use two already saved source versions. The analyzer parses them, never imports or runs them."),
        "Use --same-scope only when both files represent the intended same logical module. Otherwise reported literal-key changes remain unverified.",
        "Changed declarations and required positional/keyword-only counts are review clues, not API compatibility or actual call failures.",
        "Before/after source line numbers locate the declarations; anonymous slots are not names."),
    ("source-review", "staging-divergence"): Guide(
        "Which saved Git paths had both staged and unstaged changes?",
        ("BEFORE.bin", "AFTER.bin", "--same-scope"),
        "Exactly two binary saved Git porcelain v2 status receipts with branch records.",
        ("From the same trusted repository, capture before and after the user-selected staging activity.",
         "For each capture: git status --porcelain=v2 -z --branch --untracked-files=all.",
         "Preserve NUL delimiters exactly; use new receipt files outside the checkout so capture does not introduce untracked files."),
        "Use --same-scope only for the same intended repository and producer settings; snapshots are not current worktree state.",
        "An after-only divergence record means a saved path now lists both an index and a worktree change, not that changes are lost.",
        "The current report uses anonymous comparison slots and may lack a native record ordinal. Inspect the original saved status locally; do not interpret a sorted slot as a pathname or raw record number."),
    ("repository-review", "range-series-review"): Guide(
        "Did a rebased patch series add, omit, change or reorder recorded patches?",
        ("RANGE.txt", "--scope-attested"),
        "Exactly one saved Git range-diff text report, not two patch files.",
        ("Select the old and new commit ranges yourself, retaining the exact pre-rebase tip if available.",
         "Trusted producer: git range-diff --no-color --no-patch BASE..OLD BASE..NEW.",
         "Save its completed stdout as a new text receipt. Do not perform a rebase merely to create evidence."),
        "Use --scope-attested only if the selected old/new ranges address the intended same patch series.",
        "The JSON records producer-paired changed/equal or one-sided patches and positions, not semantic patch equality or merge safety.",
        "input_line points into the saved range-diff; before_position and after_position are producer series positions.",
        (Asset("RANGE.txt","repo-review-later/range-series.txt",36,"72294b30c558556f938407151fab8b9db36933df1c0396a71dff31f9c78f9124"),)),
    ("repository-review", "blame-attribution-drift"): Guide(
        "Did recorded Git attribution change for unique unchanged line text?",
        ("BEFORE.txt", "AFTER.txt", "--scope-attested"),
        "Exactly two saved Git line-porcelain blame outputs, not human-format blame or source files.",
        ("Select corresponding source files/revisions from a trusted repository.",
         "Capture git blame --line-porcelain --no-abbrev OLD -- src/api.py and the matching NEW invocation separately.",
         "Preserve completed text outputs. Do not infer ownership from blame."),
        "Use --scope-attested only for the intended comparable source selection.",
        "Unique identical text can pair recorded origin, commit and original line. Ambiguous, quoted or unsupported attribution remains uncertain; no author or code-equivalence claim.",
        "The reported before/after final source line positions refer to the original saved blame records."),
    ("repository-review", "history-cochange"): Guide(
        "Which other files appear in selected commits that touch my chosen file?",
        ("HISTORY.bin", "FOCUS.bin", "--scope-attested"),
        "Exactly two byte-preserved NUL receipts: selected commit numstat history plus selected changed path names.",
        ("Capture git log -z --format=%H --numstat --no-renames HEAD from the intended trusted history.",
         "Choose a small focus (for example: git diff --name-only -z OLD NEW -- src/api.py); do not automatically include every changed path if seeking other co-changing files.",
         "Save the two completed binary stdout captures to fresh files outside the checkout."),
        "Use --scope-attested only for matching intended repository/path scope and known selected history.",
        "Counts of listed commits and co-changing paths describe historical observations, not dependency or impact guarantees.",
        "first_commit_slot and first_file_slot identify ordinals in the saved history; compare selected-focus and all-listed commit counts."),
    ("native-supply", "checksums"): Guide(
        "Do selected release artifact bytes match a previously trusted manifest?",
        ("SHA256SUMS", "--file", "LABEL=ARTIFACT"),
        "One trusted GNU SHA-256 text manifest plus one or more --file LABEL=LOCAL_PATH selections.",
        ("Obtain the expected manifest from a separately trusted publication or record it from the known original artifact.",
         "Example trusted original producer: sha256sum artifact.bin. Save its output as SHA256SUMS before the artifact is changed.",
         "Use the exact label in that manifest, even if your candidate file has a different local filename. Do not recreate the expected manifest from the suspect candidate."),
        "No same-scope option is needed for an exact selected manifest/byte comparison; the manifest's authenticity remains the caller's responsibility.",
        "A recorded mismatch is actionable; exact digest match is not signature, provenance or trust verification. Unselected manifest entries are unknown.",
        "The two finding slots identify manifest row and explicit selection ordinal."),
    ("native-supply", "depfiles"): Guide(
        "Does a compiler-produced dependency receipt list a changed header?",
        ("AFTER.d", "--before", "BEFORE.d", "--changed", "include/b.h", "--same-scope"),
        "One candidate GCC-style Make depfile; optional prior depfile and repeated explicit changed dependency tokens.",
        ("From a trusted controlled source and the same preprocessing configuration, capture dependency text before and after.",
         "Example: gcc -MM -MP -MQ build/demo.o -Iinclude demo.c. Save each completed stdout to a new .d file.",
         "Use --changed with the exact literal depfile token, not a guessed absolute path."),
        "Use --same-scope only for comparable producer settings and target naming; -MM may omit system headers.",
        "Recorded dependency additions/removals and selected dependency membership are not a complete build graph or proof a rebuild is unnecessary.",
        "Finding slots refer to target-rule/selected-input ordinals in the explicit saved evidence; use --json for the numeric references."),
    ("native-supply", "elf-dynamic"): Guide(
        "Did emitted ELF shared-library dependencies or search declarations change?",
        ("BEFORE.txt", "AFTER.txt", "--same-scope"),
        "Exactly two complete C-locale GNU readelf -dW dynamic section text captures.",
        ("Select the intended old and new existing ELF artifacts from trusted builds with known comparable context.",
         "Capture LC_ALL=C readelf -dW old.so and LC_ALL=C readelf -dW new.so separately; no artifact execution is needed."),
        "Use --same-scope only for comparable selected binary artifact/configuration scope.",
        "Review recorded NEEDED, SONAME and RPATH/RUNPATH changes; no actual loader resolution or ABI compatibility is established.",
        "Finding slots refer to dynamic-entry ordinals, not library names. Use --json for numeric references.",
        (Asset("BEFORE.txt","supply-evidence-next/elf-before.txt",1083,"aca2890f2274183fd4ed1153137a77b896625f88198791404d571047d93ed137"),
         Asset("AFTER.txt","supply-evidence-next/elf-after.txt",1356,"e3da68930bf027284baa0d30fdb6113c23631798291a4e8f68df0544fd374b2b"))),
    ("test-quality", "screenshot-diff"): Guide(
        "Which exact pixel samples differ in two saved static PNGs?",
        ("BEFORE.png", "AFTER.png", "--same-scope"),
        "Exactly two static 8-bit noninterlaced RGB/RGBA PNG files; no APNG or unsupported color formats.",
        ("Save screenshots of the intended same UI state and comparable viewport/device scale using a trusted capture workflow.",
         "Keep the original static PNG bytes and choose the two saved files. The analyzer does not open or run a browser."),
        "Use --same-scope only for comparable selected captures. The flag does not establish visual equivalence.",
        "Changed pixel count, maximum channel difference and optional bounding rectangle describe raw decoded samples, not perceptual or accessibility regression proof.",
        "The JSON bounding rectangle uses pixel coordinates x0,y0,x1,y1 with exclusive upper bounds.",
        (Asset("BEFORE.png","test-quality-later/pixels-base.png",77,"a5c7038965565ee91117723b3b7ab52e4463b36a16ef24ab65362a80d4cd398e"),
         Asset("AFTER.png","test-quality-later/pixels-changed.png",89,"1ea0470f58b9bb9a2419b2479e70f2730c976e93be5b586556587743586ec5d7"))),
    ("test-ops", "acceptance-criteria"): Guide(
        "Which declared acceptance criteria lack linked observed test outcomes?",
        ("RECEIPT.json",),
        "Exactly one normalized coverwhy-test-ops-input-v1 JSON acceptance-criteria receipt; raw JUnit XML is not this input.",
        ("Create a small explicit receipt from known acceptance criteria, known criterion-to-test links and actual saved test outcomes.",
         "The receipt needs schema, workflow, criteria, test_links, outcomes and same_revision. A raw JUnit report does not establish those requirement links.",
         "Use the reviewed sample shape or choose the normal CoverWhy tests workflow for JUnit alone."),
        "Set same_revision only when the selected requirements, links and observed outcomes refer to the intended same revision.",
        "An unlinked criterion or unverified/adverse linked outcome is a review observation, not a successful gate or complete requirement validation.",
        "Detail positions refer to explicit input order, not test names.",
        (Asset("RECEIPT.json","test-operations/acceptance-criteria.json",459,"d5803385457f13321bec425013e3a25bbdac9b0599a0c79268e959f2086f99b1"),)),
    ("report-archive", "inspect"): Guide(
        "What usable reports are actually present in my saved CI ZIP?",
        ("REPORTS.zip", "--json"),
        "Exactly one ordinary, bounded, report-only local ZIP of selected saved reports. No URL or extracted directory.",
        ("Choose a trusted, non-secret report ZIP already saved from the intended CI job.",
         "Inspect that explicit file without extracting, combining or pairing members."),
        "Confirm which run and job produced the selected ZIP separately; the report viewer does not verify completeness or provenance.",
        "Use member-readable, partial, unusable and unrecognized counts as observations, not a combined coverage score or pass.",
        "Anonymous slots refer to regular members in archive order. Member paths and report names are withheld."),
    ("run-snapshot", "plan"): Guide(
        "How do I keep my current coverage and test reports before a test rerun overwrites them?",
        ("ROOT", "NEW_DESTINATION", "--report", "RELATIVE_REPORT"),
        "Explicit existing local source root and exact relative report paths; destination must be new outside the root in a trusted existing owned private parent. POSIX anchored operation support is required.",
        ("Before rerunning tests, choose the existing report files you want to retain. Do not select secrets.",
         "Run plan to review the exact selection; this creates no files.",
         "Only if you deliberately want the copy, repeat the exact selection with create --confirm PLAN_DIGEST using the local digest. Then run verify on the new snapshot."),
        "The digest acknowledges the exact selected local plan, not valid test results. No native Windows creation; do not use an untrusted or concurrently hostile writable namespace.",
        "A verified snapshot is a private copy of selected report bytes, not proof of a completed run. No existing destination is overwritten.",
        "Keep the local confirmation digest private. The explicit selection and private snapshot manifest preserve relative paths; summary slots do not expose them."),
    ("run-pack", "plan"): Guide(
        "How can I compare a saved previous test run with the current reports without manually pairing each file?",
        ("BEFORE_ROOT", "AFTER_ROOT", "--local-view"),
        "Two explicitly selected existing saved-report directories, optionally restricted by exact relative reports. Candidate reports must have compatible recognized formats and exact matching relative paths.",
        ("Select comparable completed saved report directories containing the original evidence, not unrelated or flattened ordinal files.",
         "If using snapshots, verify each first and select its reports subdirectory. Run plan to review ready and unresolved pairs.",
         "Only after review, repeat the exact roots and selection with compare --confirm-plan PLAN_DIGEST --confirm-scope."),
        "Use comparable scope confirmation only for the intended same logical reports/run settings; the analyzer does not prove provenance.",
        "Read each report comparison separately; unknown pairs remain visible. This is not a combined test/coverage total or a merge gate.",
        "Default output uses anonymous report slots. The proposed --local-view explicitly discloses private local paths and plan digest; keep those local."),
    ("changed-source-pack", "plan"): Guide(
        "How can I review several common Python source changes together across two saved versions?",
        ("BEFORE_ROOT", "AFTER_ROOT", "--file", "RELATIVE.py", "--local-view"),
        "Two explicit existing local source snapshots and selected exact relative Python files (repeat --file or use the supported saved NUL path receipt).",
        ("Choose matching logical source paths, not an entire repository to scan. Keep untrusted or private source out of shared evidence.",
         "Run plan and review which file pairs were readable; --local-view displays the private combined plan digest.",
         "After checking the same intended paths/scope, repeat the selection with run --confirm-plan PLAN_DIGEST --confirm-scope."),
        "A digest binds selected observed bytes; comparable scope is your explicit assertion, not independently established.",
        "The fixed six source-declaration/marker checks are review observations, not source execution, call compatibility or test proof.",
        "Anonymous file slots follow explicit input order; observed declaration positions are source line numbers. Keep the plan token private."),
    ("report-archive", "plan"): Guide(
        "Do two saved report ZIPs contain compatible matching reports that I can compare without extraction?",
        ("BEFORE.zip", "AFTER.zip", "--confirm-scope", "--local-view", "--json"),
        "Two explicitly selected ordinary bounded report-only ZIPs. Only exact relative member names with compatible supported report signatures can pair.",
        ("Save two known intended CI report artifacts locally outside this tool. Do not extract, merge, rename member identities or recreate the original archive to make it match.",
         "First inspect each or plan without confirmation. Once the intended same logical reports, producer settings and scope are reviewed, run the shown plan for its private digest.",
         "Repeat the exact selected ZIPs in the same order with compare --confirm-scope --confirm-plan PLAN_DIGEST --json only after reviewing that plan."),
        "The digest binds both exact ZIP bytes and your scope assertion, not source authenticity or CI completeness. A changed/repacked ZIP requires a fresh reviewed plan.",
        "Review separate per-report counts and transitions, unresolved/ambiguous or repeated bytes, not a combined passing score.",
        "Anonymous member slots refer to each saved ZIP's regular members in archive order, not stable identities. Keep the opt-in plan digest private."),
    ("actions-artifact", "review"): Guide(
        "Does my locally saved CI artifact receipt match the run, revision and download bytes I independently expected?",
        ("ARTIFACTS.json", "EXPECTED.json", "--run", "RUN.json", "--json"),
        "One native saved Get artifact object or List artifacts page, one independently reviewed coverwhy-actions-artifact-expectation-v1 JSON document, optional saved workflow-run receipt and optional exact local downloaded bytes.",
        ("Obtain the relevant native GitHub Actions receipts separately through your normal trusted access. Save only the intended JSON; the analyzer does not fetch, follow URLs or accept tokens.",
         "Write the independent expectation using reviewed run ID and artifact ID or name; prefer explicit ID, full revision and repository IDs. The schema and controlled example are documented in actions-artifact-preview.md.",
         "Only if an independently obtained expected SHA-256 covers the exact downloaded file bytes, supply its download_digest data and optionally add --archive FILE --confirm-independent-digest. Never calculate the expected value from the same suspect download."),
        "Saved fields and independently supplied fingerprint may match while actual artifact-to-attempt binding, receipt authenticity, byte scope assumptions and live availability remain unverified.",
        "Inspect recorded identity/expiry mismatches, incomplete page/attempt evidence and optional exact-byte comparison; no verified provenance or successful release claim.",
        "Only fixed metadata-check labels and selected aggregate counts appear. Raw names, IDs, hashes, URLs and paths are withheld.",
        command_includes_workflow=False),
}

_SCOPE = "This guide is for selected local preview tasks, not a public release or full workflow catalog. It does not run a producer, read user-selected evidence, execute a suggested command, or write a file."
_SAVE = "Capture completed producer output byte-for-byte to fresh files outside the checkout; do not use a failed or partial capture as complete. Use a trusted local producer and preserve NUL records, not text-reencoded copies."
_SAMPLE_PRIVACY = "Local sample paths are opt-in and can disclose the installation directory. Keep them private; no user-selected path is accepted."
_SAMPLE_BLOCKED = "A fixed reviewed sample is unavailable under the normal protected reader or does not match its reviewed bytes. Check the local wheel or trusted checkout; a copy-mode installation of the reviewed wheel can avoid cache hardlinks. Never disable the protected reader or copy arbitrary rejected inputs."


def guide_for(family: str, route: str, sample_paths: bool = False) -> dict[str, Any]:
    guide = GUIDES[(family, route)]
    # A guide key can be a descriptive topic for a positional-only CLI.
    # Never insert a made-up analyzer subcommand into the template.
    command = ["coverwhy-platform", family, *([route] if guide.command_includes_workflow else []), *guide.arguments]
    sample: dict[str, Any] = {"status": "no_bundled_sample" if not guide.samples else "opt_in_required",
                              "reviewed_bundled_sample": bool(guide.samples), "local_argv": None, "files": []}
    if sample_paths and guide.samples:
        verified: dict[str, str] = {}
        try:
            for asset in guide.samples:
                path = example_path(asset.relative)
                data = read_selected_bytes(path, asset.size)
                if len(data) != asset.size or hashlib.sha256(data).hexdigest() != asset.sha256:
                    raise ValueError("Sample bytes do not match.")
                verified[asset.argument] = str(path)
        except (EvidenceIOError, OSError, ValueError, OverflowError):
            sample["status"] = "unavailable"
            sample["note"] = _SAMPLE_BLOCKED
        else:
            sample.update(status="located", local_argv=[verified.get(arg, arg) for arg in command],
                          files=[{"argument": asset.argument, "local_path": verified[asset.argument],
                                  "size_bytes": asset.size} for asset in guide.samples])
    return {"schema": "coverwhy-first-use-guide-v1", "family": family, "workflow": route,
            "question": guide.question, "command_template_argv": command,
            "input_contract": guide.input_contract, "trusted_capture_steps": list(guide.capture),
            "scope_attestation": guide.scope, "read_result": guide.read_result,
            "anonymous_reference": guide.reference, "sample": sample,
            "limits": [_SCOPE, _SAVE, _SAMPLE_PRIVACY]}


def list_guides() -> dict[str, Any]:
    return {"schema": "coverwhy-first-use-guide-v1", "curated_only": True,
            "routes": [{"family": f, "workflow": w, "question": g.question,
                        "reviewed_bundled_sample": bool(g.samples)} for (f, w), g in GUIDES.items()],
            "limits": [_SCOPE]}


def _render_guide(report: dict[str, Any]) -> str:
    sample = report["sample"]
    lines = [report["question"], "",
             "Command template (replace placeholders):", "  " + " ".join(report["command_template_argv"]),
             "Inputs: " + report["input_contract"], "", "How to obtain the inputs:"]
    lines.extend("  " + str(i) + ". " + step for i, step in enumerate(report["trusted_capture_steps"], 1))
    lines += ["", "Scope: " + report["scope_attestation"], "Read the result: " + report["read_result"],
              "Find the evidence: " + report["anonymous_reference"], ""]
    if sample["status"] == "located":
        lines.append("Verified fixed sample files (local-only):")
        lines.extend("  " + row["argument"] + ": " + row["local_path"] for row in sample["files"])
        lines.append("Exact argument array (not a shell command): " + json.dumps(sample["local_argv"], ensure_ascii=True))
    elif sample["status"] == "opt_in_required":
        lines.append("A reviewed sample is bundled: add --sample-paths to locate its fixed verified local files.")
    elif sample["status"] == "unavailable":
        lines.append(sample["note"])
    else:
        lines.append("No prepared sample for this route in the installed wheel. Use the selected producer steps.")
    lines += ["", *report["limits"]]
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    p = EvidenceArgumentParser(prog="python -m coverwhy_first_use_guide", description=__doc__)
    subs = p.add_subparsers(dest="command", required=True)
    listing = subs.add_parser("list", help="List sixteen curated first-use questions, not the full catalog.")
    listing.add_argument("--json", action="store_true")
    show = subs.add_parser("show", help="Explain one exact curated family and workflow.")
    show.add_argument("family"); show.add_argument("workflow")
    show.add_argument("--sample-paths", action="store_true", help="Locate fixed reviewed local sample bytes, showing installation paths only by request.")
    show.add_argument("--json", action="store_true")
    args = p.parse_args(argv)
    if args.command == "list":
        result = list_guides()
        text = "\n".join(["Selected first-use guide questions:", *(
            row["family"] + " " + row["workflow"] + ": " + row["question"] for row in result["routes"]),
            "Use show FAMILY WORKFLOW for exact inputs, capture steps, interpretation and optional bundled sample."])
    else:
        if (args.family, args.workflow) not in GUIDES:
            p.error("Unknown curated route.")
        result = guide_for(args.family, args.workflow, args.sample_paths)
        text = _render_guide(result)
    return emit_stdout(json.dumps(result, ensure_ascii=True, indent=2, allow_nan=False) if args.json else text)


if __name__ == "__main__":
    raise SystemExit(main())
