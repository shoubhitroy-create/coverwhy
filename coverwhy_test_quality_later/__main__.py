"""Read explicit saved visual, sanitizer, or test-model evidence. Never run a target."""
from __future__ import annotations

import json
import sys
from typing import Sequence

from coverwhy_evidence_io import EvidenceArgumentParser, EvidenceIOError, emit_stdout, read_selected_bytes, read_selected_pair
from .core import InputError, MAX_INPUT, Report, analyze_json
from . import mathematical, sanitizers, visual

SCREENSHOT = "screenshot-diff"
NATIVE = {"data-race-evidence": (sanitizers.race, "Supported Go race / GCC ThreadSanitizer records. Detector-reported evidence, not independent proof of concurrency defect."),
          "invalid-memory-access-evidence": (sanitizers.asan, "Supported AddressSanitizer header, access and lifetime section evidence. Not verification of a fault address, actual source location or cause."),
          "leak-accounting-evidence": (sanitizers.lsan, "Supported LeakSanitizer block counts/summary. No code or actual memory inspected; absence is not leak-free." )}
JSON_WORKFLOWS = {
    "geometry-constraints": (visual.geometry, "Integer caller-defined common coordinate units; explicit bounds/intersection checks, not actual clipping, stacking, visibility or browser compatibility."),
    "layout-shift-sources": (visual.layout_shift, "Caller-normalized saved LayoutShift source records; entry scores in millionths. Associated entry scores may count repeatedly across sources, not causal contributions or CLS session score."),
    "approx-assertion": (mathematical.approx_assertion, "Canonical binary64 hex samples; exact mathematical abs/relative tolerance or finite ULP threshold. Not a guarantee of Python math.isclose or framework rounding behavior."),
    "decision-influence": (mathematical.decision_influence, "Observed unique-cause Boolean condition/decision pairs only; no source MC/DC certification, masking inference, evaluation or instrumentation."),
    "register-history": (mathematical.register_history, "At most 12 completed exact single-register reads/writes; strictly earlier completion establishes precedence, tied timestamps unasserted. Bounded serial witness only, not general linearizability certification."),
    "transaction-conflict-schedule": (mathematical.conflict_serialization, "Complete caller-declared committed single-version read/write schedule, conflict-serializability graph only. No MVCC, value validation, actual isolation or semantic serialization guarantee."),
}


def main(argv: Sequence[str] | None = None) -> int:
    parser = EvidenceArgumentParser(prog="python -m coverwhy_test_quality_later", description=__doc__)
    parser.add_argument("workflow", choices=sorted([SCREENSHOT, *NATIVE, *JSON_WORKFLOWS]))
    parser.add_argument("evidence", help="explicit selected local report")
    parser.add_argument("candidate", nargs="?", help="second explicit PNG for screenshot comparison only")
    parser.add_argument("--same-scope", action="store_true", help="explicit PNG comparison scope attestation")
    parser.add_argument("--complete", action="store_true", help="explicit completeness of selected native report(s), not entire run")
    parser.add_argument("--json", action="store_true", help="emit privacy-minimized JSON instead of concise text")
    a = parser.parse_args(argv)
    try:
        if a.workflow == SCREENSHOT:
            if a.candidate is None or a.complete:
                raise InputError("Invalid or unsupported selected test evidence.")
            r = Report(a.workflow, True, a.same_scope)
            first, second = read_selected_pair(a.evidence, a.candidate, visual.MAX_PNG)
            visual.screenshot_diff(first, second, r)
            output = r.result("Supported static 8-bit noninterlaced RGB/RGBA PNG raw decoded sample comparison; APNG rejected. No compositing, color management, screenshot acquisition, perceptual or semantic equivalence.")
        elif a.workflow in NATIVE:
            if a.candidate is not None or a.same_scope:
                raise InputError("Invalid or unsupported selected test evidence.")
            handler, limit = NATIVE[a.workflow]
            r = Report(a.workflow, a.complete, True)
            handler(read_selected_bytes(a.evidence, sanitizers.MAX_RAW), r)
            output = r.result(limit)
        else:
            if a.candidate is not None or a.same_scope or a.complete:
                raise InputError("Invalid or unsupported selected test evidence.")
            h, limit = JSON_WORKFLOWS[a.workflow]
            output = analyze_json(read_selected_bytes(a.evidence, MAX_INPUT), a.workflow, h, limit)
    except (EvidenceIOError, InputError, OSError, ValueError, OverflowError, RecursionError):
        print("CoverWhy: invalid, inaccessible or unsupported selected evidence.", file=sys.stderr)
        return 2
    if a.json:
        return emit_stdout(json.dumps(output, ensure_ascii=True, allow_nan=False, sort_keys=True, indent=2), limit_bytes=2 * 1024 * 1024)
    # Static labels and already minimized values only. Full JSON remains available.
    summary = [output["workflow"] + ": " + output["status"],
               "Review observations: " + str(output["review_count"]) + "; uncertainties: " + str(output["uncertainty_count"])]
    summary.extend(code + ": " + str(n) for code, n in output["observation_counts"].items())
    # Fixed numeric/status fields only; do not render nested source-derived data.
    headline = {
        SCREENSHOT: (("changed_pixels", "Changed pixel samples"), ("total_comparable_pixels", "Compared pixels"), ("maximum_sample_delta", "Maximum channel difference")),
        "geometry-constraints": (("recorded_rectangles", "Selected rectangles"), ("inside_constraints", "Containment constraints"), ("nonoverlap_constraints", "Non-overlap constraints")),
        "layout-shift-sources": (("listed_entries", "Recorded shift entries"), ("recent_input_entries_excluded", "Recent-input entries excluded"), ("non_recent_input_listed_shift_value_sum_millionths", "Listed non-recent-input value sum (millionths)")),
        "data-race-evidence": (("recognized_reports", "Recognized race reports"),),
        "invalid-memory-access-evidence": (("recognized_reports", "Recognized memory-error reports"),),
        "leak-accounting-evidence": (("recognized_reports", "Recognized leak reports"),),
        "approx-assertion": (("numeric_receipts", "Numeric assertion receipts"),),
        "decision-influence": (("condition_count", "Selected conditions"), ("conditions_with_observed_unique_cause_pair", "Conditions with observed independent influence")),
        "register-history": (("completed_operation_records", "Completed operations"), ("bounded_model_result", "Bounded register model")),
        "transaction-conflict-schedule": (("listed_committed_transactions", "Listed committed transactions"), ("directed_conflict_edges", "Directed conflict edges"), ("bounded_model_result", "Bounded conflict graph")),
    }
    for key, title in headline[a.workflow]:
        value = output["metrics"][key]
        summary.append(title + ": " + ("unverified" if value is None else str(value)))
    summary.append(output["limits"][-1])
    summary.append("Use --json for anonymous detail and numeric observations; advisory only.")
    return emit_stdout("\n".join(summary))


if __name__ == "__main__":
    raise SystemExit(main())
