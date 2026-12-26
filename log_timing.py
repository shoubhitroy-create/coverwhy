"""Duration evidence from *one* ordered job's normalized local text log.

Rank observed wall-clock intervals, not slow jobs, CPU time or a critical path.
GitHub log groups may only show the shell prologue and environment; even a
complete log group is not necessarily a workflow step. Nested observations
overlap and must not be summed. Exact unittest/CTest/Maven summaries are self-reported
by the producer, not independent measurements. Unknown titles are withheld.
No downloads, remote data, or reliance on machine clock/time zone.
"""
from __future__ import annotations

import heapq
import re
from datetime import date
from typing import Any, Optional

_MAX_RESULTS = 32
_MAX_DEPTH = 64
_ISSUE_EXAMPLES = 3
# Canonical labels, never user-supplied strings. Raw command lines, paths and
# repo-specific/private group names are not needed in a shareable summary.
_LABELS = {
    "build": "Build", "test": "Test", "tests": "Tests", "lint": "Lint",
    "install dependencies": "Install dependencies", "package": "Package",
    "set up job": "Set up job", "complete job": "Complete job",
}
_STAMP = re.compile(
    r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})"
    r"(?:\.([0-9]{1,9}))?(Z|[+-][0-9]{2}:[0-9]{2})"
)
_DEC = r"([0-9]{1,8})(?:\.([0-9]{1,6}))?"
_CTEST = re.compile(r"Total Test time \(real\) *=[ \t]*" + _DEC + r"[ \t]+sec")
_MAVEN = re.compile(r"\[INFO\][ \t]+Total time:[ \t]+" + _DEC + r"[ \t]+s")
_UNITTEST = re.compile(r"Ran [0-9]{1,8} tests? in " + _DEC + r"s")
_BASIS = (
    "Single ordered job only. Group durations are elapsed wall time between log markers, "
    "not active work or guaranteed workflow-step durations. Groups may overlap; do not sum them. "
    "Producer totals are printed durations. Only recognized evidence is ranked."
)
_MAX_JS_INT = (1 << 53) - 1


def _stamp_ns(token: str) -> Optional[int]:
    m = _STAMP.fullmatch(token)
    if m is None:
        return None
    y, mo, d, h, minute, s = (int(m[i]) for i in range(1, 7))
    if h > 23 or minute > 59 or s > 59:
        return None
    z = m[8]
    adjustment = 0
    if z != "Z":
        oh, om = int(z[1:3]), int(z[4:6])
        if oh > 23 or om > 59 or z == "-00:00":
            return None
        adjustment = (1 if z[0] == "+" else -1) * (oh * 60 + om) * 60
    try:
        days = date(y, mo, d).toordinal()
    except ValueError:
        return None
    seconds = ((days * 24 + h) * 60 + minute) * 60 + s - adjustment
    frac = (m[7] or "").ljust(9, "0")
    return seconds * 1_000_000_000 + int(frac)


def _split_line(line: str) -> tuple[Optional[int], str]:
    # Only treat a single leading ISO-like token as a timestamp. In particular
    # do not pull apparent markers out of arbitrary log prose or quoted text.
    line = line.rstrip("\r\n")
    if len(line) >= 11 and line[4:5] == "-" and line[7:8] == "-" and line[10:11] == "T":
        split = re.match(r"([^ \t]{1,40})[ \t]+", line)
        if split:
            return _stamp_ns(split[1]), line[split.end():].rstrip(" \t")
    return None, line.rstrip(" \t")


def analyze_timing(lines: list[str]) -> dict[str, Any]:
    """Rank up to 32 longest supported observations; evidence uses 1-based lines.

    Durations are integral microseconds, truncated *after* subtraction. This is
    storage precision, not a claim of accuracy; a coarse producer timestamp
    cannot reveal sub-second work. Zero means no distinguishable interval.
    Pass normalized lines for one unprefixed job. Do not combine jobs/streams.
    """
    # Heap tie-break prefers earlier source occurrence. Source lines distinguish
    # repeated/unknown group labels; identical names are never equated or merged.
    rows: list[tuple[int, int, int, dict[str, Any]]] = []
    issues: dict[str, dict[str, Any]] = {}
    stack: list[tuple[int, str, Optional[int], int]] = []
    overflow = 0
    serial = 0
    epoch = 0
    last_stamp: Optional[int] = None
    paired = totals = 0

    def problem(code: str, line_no: int, count: int = 1) -> None:
        info = issues.setdefault(code, {"count": 0, "example_lines": []})
        info["count"] += count
        if line_no and len(info["example_lines"]) < _ISSUE_EXAMPLES:
            info["example_lines"].append(line_no)

    def observe(source: str, label: str, us: int, begin: int, end: int) -> None:
        nonlocal serial
        serial += 1
        record = {"source": source, "label": label, "elapsed_us": us,
                  "start_line": begin, "end_line": end}
        item = (us, -begin, serial, record)
        if len(rows) < _MAX_RESULTS:
            heapq.heappush(rows, item)
        elif item[:3] > rows[0][:3]:
            heapq.heapreplace(rows, item)

    for n, raw in enumerate(lines, 1):
        ts, body = _split_line(raw)
        if ts is not None:
            if last_stamp is not None and ts < last_stamp:
                epoch += 1
            last_stamp = ts
        # Recognize only runner-rendered group markup. Raw "::group::" etc.
        # can be echoed commands, not actual boundaries.
        if body.startswith("##[group]"):
            if len(stack) == _MAX_DEPTH:
                overflow += 1
                problem("group_depth_limit", n)
            else:
                title = body[9:].strip()
                label = _LABELS.get(title.lower(), "Other log group") if len(title) <= 24 else "Other log group"
                stack.append((n, label, ts, epoch))
            continue
        if body == "##[endgroup]":
            if overflow:
                overflow -= 1
            elif not stack:
                problem("unmatched_group_end", n)
            else:
                begin, label, start, started_epoch = stack.pop()
                if start is None or ts is None:
                    problem("missing_or_invalid_boundary_timestamp", begin if start is None else n)
                elif started_epoch != epoch or ts < start:
                    problem("clock_moved_back_within_group", n)
                elif (ts - start) // 1000 > _MAX_JS_INT:
                    problem("interval_out_of_range", n)
                else:
                    observe("github_log_group", label, (ts - start) // 1000, begin, n)
                    paired += 1
            continue
        # Tool-emitted totals can be recognized even without log timestamps.
        # Anchor the whole line: e.g. 'echo Total ...' is not a summary.
        if body.startswith("Total Test time (real)"):
            match = _CTEST.fullmatch(body)
            source, label = "ctest_reported_total", "CTest total"
        elif body.startswith("[INFO]") and "Total time:" in body[:32]:
            match = _MAVEN.fullmatch(body)
            source, label = "maven_reported_total", "Maven total"
        elif body.startswith("Ran ") and " in " in body[:24] and " test" in body[:24]:
            match = _UNITTEST.fullmatch(body)
            source, label = "unittest_reported_total", "unittest total"
        else:
            continue
        if match is not None:
            us = int(match[1]) * 1_000_000 + int((match[2] or "").ljust(6, "0"))
            observe(source, label, us, n, n)
            totals += 1
        else:
            problem("unrecognized_producer_duration", n)
    if overflow:
        problem("unclosed_group", 0, overflow)
    for frame in stack:
        problem("unclosed_group", frame[0])
    observed = paired + totals
    status = ("partial" if issues else "available") if observed else "unavailable"
    if not observed and not issues:
        problem("no_recognized_duration_evidence", 0)
    return {
        "status": status, "basis": _BASIS,
        "observations": [v[3] for v in sorted(rows, reverse=True)],
        "issues": issues, "omitted_observations": observed - len(rows),
        "counts": {"group_intervals": paired, "producer_totals": totals,
                   "unclosed_groups": len(stack) + overflow},
    }
