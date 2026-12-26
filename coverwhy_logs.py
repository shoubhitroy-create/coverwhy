"""Read-only, offline summaries of markers in saved CI logs (not a CI gate)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Optional, Sequence

from log_classify import MARKERS, classify
from log_compare import compare
from log_input import LogInputError, read_log
from log_timing import analyze_timing

SCHEMA_VERSION = 1
_TEXT_LIMIT = 5
_PRIVACY = ("This report omits log text, file paths and step names. Review the counts, "
            "categories, line numbers and timings before sharing. Keep the original logs private.")
_UNCERTAINTY = ("This describes patterns printed in the supplied log, not the job outcome or a root cause. "
                "Unrecognized, redacted or absent lines can hide relevant evidence.")
_CHANGE_NOTE = ("'Only in candidate' and 'only in base' refer to these logs, not to confirmed new "
                "or fixed defects. Compare the same job, steps, options and logging level.")
_STATUS_NAMES = {"only_in_candidate": "only in candidate", "only_in_base": "only in base",
                 "count_increased": "more matching lines", "count_decreased": "fewer matching lines",
                 "same_count": "same number of matching lines"}


def _summary(result: dict[str, Any]) -> dict[str, Any]:
    # The classifier's signatures, categories and descriptions are from its fixed
    # catalog, never from input. Never serialize an arbitrary engine object here.
    records = [
        {"signature": item["signature"], "category": item["category"], "count": item["count"],
         "line_numbers": item["line_numbers"], "description": MARKERS[item["signature"]][1]}
        for item in result["clusters"]
    ]
    return {
        "matched_lines": result["matched_lines"], "unmatched_lines": result["unmatched_lines"],
        "uninspected_lines": result["uninspected_lines"], "limited": result["limited"],
        "clusters": records,
    }


def _input(path: str, role: str) -> list[str]:
    if path == "-" and sys.stdin.isatty():
        raise LogInputError(role + ": '-' needs piped or redirected UTF-8 text, not a terminal")
    try:
        lines = read_log(path)
    except LogInputError as exc:
        # LogInputError contains curated messages and numeric limits, never a filename.
        raise LogInputError(role + ": " + str(exc)) from None
    except (OSError, ValueError):
        raise LogInputError(role + ": cannot read this file; check the path and read permission") from None
    if not lines or not any(line.strip() for line in lines):
        raise LogInputError(role + ": no nonblank text; select a non-empty job log")
    return lines


def _change_view(base: dict[str, Any], head: dict[str, Any]) -> dict[str, Any]:
    comparison = compare(base, head)
    left = {row["signature"]: row["line_numbers"] for row in base["clusters"]}
    right = {row["signature"]: row["line_numbers"] for row in head["clusters"]}
    changes = []
    for row in comparison["changes"]:
        sig = row["signature"]
        changes.append({
            "signature": sig, "category": row["category"], "base_count": row["base_count"],
            "candidate_count": row["candidate_count"], "delta": row["delta"], "status": row["status"],
            "base_line_numbers": left.get(sig, []), "candidate_line_numbers": right.get(sig, []),
        })
    return {
        "changes": changes, "counts": {key: comparison["counts"][key] for key in _STATUS_NAMES},
        "partial": comparison["partial"], "scope_verified": False,
        "evidence_limits": comparison["evidence_limits"],
    }


def _timing_view(timing: dict[str, Any]) -> dict[str, Any]:
    # Source, status, issue codes and the basis explanation are engine constants.
    # Deliberately omit labels entirely: they are not needed to locate evidence.
    return {
        "status": timing["status"], "basis": timing["basis"], "counts": timing["counts"],
        "issues": timing["issues"], "omitted_observations": timing["omitted_observations"],
        "observations": [
            {key: item[key] for key in ("source", "elapsed_us", "start_line", "end_line")}
            for item in timing["observations"]
        ],
    }


def _quantity(amount: int, singular: str) -> str:
    return f"{amount} {singular if amount == 1 else singular + 's'}"


def _timing_text(timing: dict[str, Any]) -> list[str]:
    rows = timing["observations"]
    lines = [f"Timing: {timing['status']}."]
    if not rows:
        lines.append("No usable elapsed time found. Missing timing is not zero time.")
    else:
        for item in rows[:3]:
            kind = {"github_log_group": "log group interval",
                    "ctest_reported_total": "CTest reported total",
                    "maven_reported_total": "Maven reported total",
                    "unittest_reported_total": "unittest reported total"}.get(item["source"], "reported duration")
            us = item["elapsed_us"]
            seconds = f"{us // 1_000_000}.{us % 1_000_000:06d}".rstrip("0").rstrip(".")
            begin, end = item["start_line"], item["end_line"]
            where = f"line {begin}" if begin == end else f"lines {begin}-{end}"
            lines.append(f"- {kind}: {seconds} s ({where}).")
        lines.append("Times can overlap. They are not a job duration or proof of a slowdown.")
        total = len(rows) + timing["omitted_observations"]
        if total > 3:
            lines.append(f"Showing 3 of {total} timing observations; JSON retains up to 32.")
    return lines


def _report(args: argparse.Namespace) -> dict[str, Any]:
    header = {
        "schema_version": SCHEMA_VERSION, "mode": args.command, "advisory_only": True,
        "privacy": _PRIVACY, "interpretation": _UNCERTAINTY,
    }
    if args.command == "diagnose":
        lines = _input(args.log, "log")
        return dict(header, line_count=len(lines), signals=_summary(classify(lines)),
                    timing=_timing_view(analyze_timing(lines)))
    if args.base == args.candidate == "-":
        raise LogInputError("compare: only one input may come from stdin")
    base = _input(args.base, "base log")
    # Free original text before reading a second potentially large input.
    base_count = len(base)
    left = classify(base)
    del base
    head = _input(args.candidate, "candidate log")
    head_count = len(head)
    right = classify(head)
    return dict(header, base_line_count=base_count, candidate_line_count=head_count,
                base_uninspected_lines=left["uninspected_lines"], candidate_uninspected_lines=right["uninspected_lines"],
                comparison=_change_view(left, right), comparison_note=_CHANGE_NOTE)


def _refs(numbers: list[int]) -> str:
    return ", ".join(str(n) for n in numbers) or "none"


def _text(report: dict[str, Any]) -> str:
    parts = []
    if report["mode"] == "diagnose":
        signals = report["signals"]
        groups = sorted(signals["clusters"], key=lambda r: (-r["count"], r["line_numbers"][0]))
        matched = signals["matched_lines"]
        if matched:
            parts.append(f"{_quantity(matched, 'matching line')} across {_quantity(len(groups), 'marker type')} "
                         f"in a {report['line_count']}-line log.")
            for group in groups[:_TEXT_LIMIT]:
                parts.append(f"- {group['description']} [{group['category']}; {group['signature']}] "
                             f"{_quantity(group['count'], 'matching line')}. "
                             f"{'Line' if len(group['line_numbers']) == 1 else 'Lines'}: {_refs(group['line_numbers'])}.")
            if len(groups) > _TEXT_LIMIT:
                parts.append(f"Showing {_TEXT_LIMIT} of {len(groups)} types. Use --json for the full catalog of matches.")
        else:
            parts.append("No recognized problem markers in the inspected log lines. This does not mean the job passed.")
        parts.append(f"Unmatched lines: {signals['unmatched_lines']}; uninspected lines: {signals['uninspected_lines']}.")
        parts.extend(_timing_text(report["timing"]))
    else:
        cmp_result = report["comparison"]
        parts.append(f"Comparing {report['base_line_count']} base log lines with "
                     f"{report['candidate_line_count']} candidate log lines.")
        changed = [row for row in cmp_result["changes"] if row["status"] != "same_count"]
        if not changed:
            parts.append("No difference in recognized marker counts. This does not mean the runs were equivalent.")
        else:
            for row in changed[:_TEXT_LIMIT]:
                parts.append(f"- {row['signature']} ({row['category']}): "
                             f"{row['base_count']} -> {row['candidate_count']} matching lines "
                             f"({_STATUS_NAMES[row['status']]}). Base lines: {_refs(row['base_line_numbers'])}; "
                             f"candidate lines: {_refs(row['candidate_line_numbers'])}.")
            if len(changed) > _TEXT_LIMIT:
                parts.append(f"Showing {_TEXT_LIMIT} of {len(changed)} changed marker types. Use --json for the complete list.")
        parts.append(f"Uninspected lines: {report['base_uninspected_lines']} base, "
                     f"{report['candidate_uninspected_lines']} candidate.")
        parts.append(_CHANGE_NOTE)
        if cmp_result["partial"]:
            parts.append("Partial comparison: inspection was limited.")
    parts.extend([_UNCERTAINTY, _PRIVACY])
    return "\n".join(parts)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="coverwhy-logs", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    diag = commands.add_parser("diagnose", help="summarize one saved CI job log")
    diag.add_argument("log", help="path to a local UTF-8 text log, or - for stdin")
    diff = commands.add_parser("compare", help="compare marker counts in two logs from comparable jobs")
    diff.add_argument("base", help="older local UTF-8 text log, or - for stdin")
    diff.add_argument("candidate", help="newer local UTF-8 text log, or - for stdin")
    for command in (diag, diff):
        command.add_argument("--json", action="store_true", help="print a portable, versioned report without raw excerpts")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parser().parse_args(argv)
    try:
        result = _report(args)
    except LogInputError as exc:
        print(f"coverwhy-logs: {exc}", file=sys.stderr)
        return 2
    try:
        print(json.dumps(result, allow_nan=False, indent=2) if args.json else _text(result))
        sys.stdout.flush()
    except BrokenPipeError:
        # Avoid a second BrokenPipeError when Python flushes stdout at shutdown.
        with open(os.devnull, "w") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
