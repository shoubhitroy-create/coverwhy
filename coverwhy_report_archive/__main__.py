"""Direct local source entrypoint for the saved report ZIP viewer."""
from __future__ import annotations

import json
import sys
from typing import Any, Optional, Sequence

from coverwhy_evidence_io import EvidenceArgumentParser, emit_stdout
from coverwhy_report_archive import ReportArchiveError, inspect_archive
from coverwhy_report_archive.pair import ArchivePlanError, compare_archives, plan_archives

LABELS = {"go": "Go coverprofile", "coverage-py": "coverage.py JSON", "lcov": "LCOV",
          "cobertura": "Cobertura XML", "junit": "JUnit XML"}


def render(report: dict[str, Any]) -> str:
    counts = report["summary"]
    lines = [
        "Saved CI report ZIP (advisory; no extraction)",
        f"Recorded members: {counts['regular_members']} file(s), {counts['directories']} directory record(s)",
        f"Reports: {counts['current']} readable, {counts['partial']} partial, "
        f"{counts['unusable']} unusable, {counts['not_recognized']} not recognized",
    ]
    for row in report["members"]:
        fmt = row["format"]
        metrics = row["metrics"]
        prefix = f"Member {row['slot']:03d}: "
        if fmt == "junit":
            c = metrics["outcomes"]
            description = (f"JUnit XML - {metrics['records']} records, {c['passed']} passed, "
                           f"{c['failure'] + c['error']} failing or errored, {c['skipped']} skipped, {c['unknown']} unknown")
        elif fmt in LABELS:
            description = (f"{LABELS[fmt]} - {metrics['covered']} of {metrics['measured']} measured "
                           f"{metrics['unit']} covered ({metrics['file_count']} reported files)")
        elif row["status"] == "unusable":
            description = "unusable candidate report"
        else:
            description = "not recognized as a supported report"
        lines.append(prefix + description + (" [partial]" if row["status"] == "partial" else ""))
        lines.extend("  " + reason for reason in row["review_reasons"])
    if report["status"] == "needs_evidence":
        lines.append("More evidence is needed; no inference of a successful or complete run.")
    lines.append("Reports are not combined or paired. Slots are regular files in archive order; no names are exposed.")
    lines.append("Confirm the CI job, settings and completeness before comparing separate reports.")
    return "\n".join(lines)


def render_pair(report: dict[str, Any]) -> str:
    counts = report["counts"]
    lines = [f"Saved CI report ZIP {report['mode']} (advisory; no extraction)",
             f"Eligible pairs: {counts['eligible_pairs']}; compared: {counts['compared_pairs']}; unresolved: {counts['unresolved_rows']}",
             f"Status: {report['status']}."]
    labels = {"eligible": "eligible exact-name compatible pair", "baseline_only": "only in baseline archive",
              "candidate_only": "only in candidate archive", "ambiguous_name_unmatched": "possible case/Unicode name alias; unmatched",
              "unrecognized_members": "neither member recognized as a supported report", "unusable_or_partial": "one or both reports unusable or partial",
              "incompatible_formats": "incompatible report formats, units or Go modes", "repeated_report_bytes": "repeated report bytes; comparison withheld",
              "opaque_ordinal_identity_unverified": "opaque ordinal report name; stable report identity unverified; comparison withheld",
              "diagnosis_unavailable": "diagnosis unavailable; no comparison result", "compared": "compared saved observations",
              "compared_with_notes": "compared saved observations with review notes"}
    for row in report["rows"]:
        a = row["baseline"]
        b = row["candidate"]
        left = "-" if a is None else f"{a['slot']:03d} ({a['format'] or 'unknown'})"
        right = "-" if b is None else f"{b['slot']:03d} ({b['format'] or 'unknown'})"
        lines.append(f"Baseline {left} -> candidate {right}: {labels[row['state']]}")
        if report["mode"] == "plan" and row.get("same_report_bytes"):
            lines.append("  These selected report bytes are identical; no distinct execution is established.")
        if row["diagnostic"] is not None:
            lines.append("  " + row["diagnostic"]["headline"])
            lines.extend("  " + reason for reason in row["diagnostic"]["review_reasons"])
    if report["plan_digest"]:
        lines.append("Private plan digest: " + report["plan_digest"])
        lines.append("Compare only after review using --confirm-plan DIGEST --confirm-scope.")
    elif report["mode"] == "plan":
        lines.append("If the report scope is comparable, rerun plan with --confirm-scope --local-view to obtain its private digest.")
    if report["archive_bytes_identical"]:
        lines.append("The saved ZIP bytes are identical; this does not prove independent test executions.")
    lines.append("Matched exact relative member names only; slots are not identities. No counts are aggregated across members.")
    lines.append("Comparable scope is caller-asserted, never proven; no full-run or safe-merge inference.")
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = EvidenceArgumentParser(prog="python -m coverwhy_report_archive",
                                    description="Inspect or plan a confirmed comparison of saved, report-only CI ZIPs locally without extraction.")
    parser.add_argument("action", choices=["inspect", "plan", "compare"])
    parser.add_argument("archive", help="explicit local regular ZIP file (baseline for plan/compare; no URLs or stdin)")
    parser.add_argument("candidate", nargs="?", help="explicit candidate ZIP for plan/compare")
    parser.add_argument("--json", action="store_true", help="emit fixed anonymized member slots and aggregate observations")
    parser.add_argument("--confirm-scope", action="store_true", help="assert comparable jobs/report settings (plan and compare)")
    parser.add_argument("--local-view", action="store_true", help="expose private confirmation digest (plan only)")
    parser.add_argument("--confirm-plan", help="full reviewed private plan digest (compare only)")
    args = parser.parse_args(argv)
    try:
        if args.action == "inspect":
            if args.candidate is not None or args.confirm_scope or args.local_view or args.confirm_plan is not None:
                parser.error("unexpected comparison arguments")
            result = inspect_archive(args.archive)
        elif args.action == "plan":
            if args.candidate is None or args.confirm_plan is not None:
                parser.error("missing or unexpected plan arguments")
            result = plan_archives(args.archive, args.candidate, scope_confirmed=args.confirm_scope, local_view=args.local_view)
        else:
            if args.candidate is None or args.confirm_plan is None or args.local_view:
                parser.error("missing or unexpected comparison arguments")
            result = compare_archives(args.archive, args.candidate, args.confirm_plan, scope_confirmed=args.confirm_scope)
    except (ReportArchiveError, ArchivePlanError) as error:
        try:
            sys.stderr.write(str(error) + "\n")
            sys.stderr.flush()
        except (OSError, UnicodeError, ValueError):
            pass
        return 2
    rendered = (json.dumps(result, ensure_ascii=True, sort_keys=True) if args.json else
                render(result) if args.action == "inspect" else render_pair(result))
    emitted = emit_stdout(rendered)
    return 2 if emitted or result.get("processing_error") else 0


if __name__ == "__main__":
    raise SystemExit(main())
