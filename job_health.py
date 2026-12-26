"""Offline, bounded analysis of saved Actions Jobs API or GitLab Jobs API JSON.

Use a single run/pipeline (one attempt) per input. The lists contain records,
not a workflow DAG. A bare GitLab API array cannot prove pagination complete.
Health and comparisons describe only these records and never CI gate results.
Names, IDs, paths and user-supplied text are withheld; ordinals reference the
1-based job position in the supplied JSON list (and step position in its list).
Durations are wall-clock observations in whole milliseconds, not active work.
"""
from __future__ import annotations

import argparse
import contextlib
from collections import Counter
from dataclasses import dataclass
from datetime import date
import errno
import json
import os
import re
import stat
import sys
from typing import Any, Optional

MAX_BYTES = 8 * 1024 * 1024
MAX_JOBS = 2000
MAX_STEPS = 20_000
MAX_ID = (1 << 63) - 1
MAX_NAME = 1024
MAX_INTERVAL = 366 * 86400 * 1_000_000_000
TOP = 20
_STAMP = re.compile(
    r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})"
    r"(?:\.([0-9]{1,9}))?(Z|[+-][0-9]{2}:[0-9]{2})"
)
_GH_ACTIVE = {"queued": "queued", "in_progress": "running", "requested": "not_run",
              "waiting": "not_run", "pending": "queued"}
_GH_CONCLUSION = {
    "success": "success", "failure": "failure", "cancelled": "cancelled",
    "timed_out": "timed_out", "skipped": "skipped", "neutral": "neutral",
    "action_required": "not_run", "startup_failure": "failure", "stale": "unknown",
}
_GL_STATUS = {
    "success": "success", "failed": "failure", "canceled": "cancelled",
    "skipped": "skipped", "manual": "not_run", "scheduled": "not_run",
    "created": "not_run", "pending": "queued", "running": "running",
    "waiting_for_resource": "queued", "preparing": "queued", "canceling": "running",
}
_EXECUTED = {"success", "failure", "cancelled", "timed_out", "neutral"}
_FAILURES = {"failure", "timed_out"}
_STATES = ("success", "failure", "timed_out", "cancelled", "skipped", "neutral",
           "queued", "running", "not_run", "unknown")
_NOTE = (
    "Only saved records are assessed. Pre-start elapsed is creation-to-start, "
    "which can include scheduling/dependency delay; it is not measured runner queue time. "
    "Execution intervals are timestamp wall time; overlapping intervals are not summed into wall time. "
    "Dependencies and critical path are unavailable in these formats. "
    "Scope checks use reported IDs, not independent verification. Job/step positions are 1-based within the supplied lists; names and IDs are withheld."
)


class InputError(ValueError):
    """A safe diagnostic: messages never include input data."""


@dataclass
class Interval:
    start: int
    end: int

    @property
    def ms(self) -> int:
        return (self.end - self.start) // 1_000_000


@dataclass
class Job:
    ordinal: int
    identity: Optional[tuple[str, ...]]
    context: Optional[tuple[str, ...]]
    state: str
    execution: Optional[Interval]
    pre_start: Optional[Interval]
    steps: Optional[list[dict[str, Any]]]
    allow_failure: Optional[bool]


@dataclass
class Snapshot:
    kind: str
    jobs: list[Job]
    complete: bool
    single_scope_verified: bool
    declared_total: Optional[int]
    issues: dict[str, int]


def _bad_json(*_args: Any) -> Any:
    raise InputError("Invalid or unsupported JSON number.")


def _bounded_integer(value: str) -> int:
    if len(value) > 20:
        raise InputError("JSON integer exceeds supported range.")
    return int(value)


def _bounded_float(value: str) -> Any:
    # Known timing fields are timestamps, never arbitrary numeric durations.
    # Unknown fields may contain legitimate fractional numbers; no computation
    # or retention of such a numeric value is needed.
    if len(value) > 64:
        raise InputError("JSON number exceeds supported length.")
    parsed = float(value)
    if not (-1e100 <= parsed <= 1e100):
        raise InputError("JSON number exceeds supported range.")
    return parsed


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise InputError("JSON contains a duplicate object key.")
        obj[key] = value
    return obj


def load_json(path: str) -> Any:
    """Read one explicit local regular file, or standard input. No fetches."""
    try:
        if path == "-":
            raw = sys.stdin.buffer.read(MAX_BYTES + 1)
        else:
            if not path or path.startswith(("//", "\\\\")) or "://" in path:
                raise InputError("Select a local regular JSON file or '-'.")
            before = os.lstat(path)
            if not stat.S_ISREG(before.st_mode) or getattr(before, "st_file_attributes", 0) & getattr(
                stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0
            ):
                raise InputError("Select a local regular file, not a link or device.")
            if before.st_size > MAX_BYTES:
                raise InputError("JSON input exceeds 8 MiB.")
            flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
            flags |= getattr(os, "O_NONBLOCK", 0)
            with os.fdopen(os.open(path, flags), "rb") as handle:
                after = os.fstat(handle.fileno())
                if not stat.S_ISREG(after.st_mode) or not os.path.samestat(before, after):
                    raise InputError("JSON input changed while opening.")
                raw = handle.read(MAX_BYTES + 1)
                final = os.fstat(handle.fileno())
                if (after.st_size != final.st_size or after.st_mtime_ns != final.st_mtime_ns
                        or after.st_ctime_ns != final.st_ctime_ns):
                    raise InputError("JSON input changed while being read.")
    except OSError:
        raise InputError("Cannot read the selected JSON input.") from None
    if len(raw) > MAX_BYTES:
        raise InputError("JSON input exceeds 8 MiB.")
    return parse_json(raw)


def _guard_json_structure(raw: bytes) -> None:
    # Bound the parser's nesting independent of Python's recursion setting.
    # ASCII quote/escape/control punctuation cannot occur inside a UTF-8
    # continuation byte. Ignore punctuation within strings.
    quoted = escaped = False
    depth = structural = 0
    for byte in raw:
        if quoted:
            if escaped:
                escaped = False
            elif byte == 92:  # backslash
                escaped = True
            elif byte == 34:  # quote
                quoted = False
        elif byte == 34:
            quoted = True
        elif byte in (91, 123):  # [ {
            depth += 1
            structural += 1
            if depth > 64:
                raise InputError("JSON exceeds 64 levels of nesting.")
        elif byte in (93, 125):  # ] }
            depth -= 1
            structural += 1
            if depth < 0:
                raise InputError("Invalid JSON structure.")
        elif byte in (44, 58):  # comma, colon
            structural += 1
        if structural > 1_000_000:
            raise InputError("JSON contains too many structural elements.")


def parse_json(raw: bytes) -> Any:
    if len(raw) > MAX_BYTES:
        raise InputError("JSON input exceeds 8 MiB.")
    _guard_json_structure(raw)
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs,
                          parse_int=_bounded_integer, parse_float=_bounded_float,
                          parse_constant=_bad_json)
    except (UnicodeError, json.JSONDecodeError, RecursionError, OverflowError):
        raise InputError("Expected valid UTF-8 JSON within nesting/size limits.") from None


def _identifier(value: Any) -> int:
    if type(value) is not int or not 1 <= value <= MAX_ID:
        raise InputError("Expected a positive job, step, run or pipeline identifier.")
    return value


def _text(value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_NAME:
        raise InputError("Missing or invalid bounded job/step metadata string.")
    # Internal matching only; no normalization: matrix names and stage labels
    # must match byte-for-byte in Unicode string terms.
    return value


def _state(row: dict[str, Any], kind: str) -> str:
    status = _text(row.get("status"))
    if kind == "github":
        conclusion = row.get("conclusion")
        if conclusion is not None:
            conclusion = _text(conclusion)
        if status == "completed":
            return _GH_CONCLUSION.get(conclusion or "", "unknown")
        if conclusion is not None:
            return "unknown"
        return _GH_ACTIVE.get(status, "unknown")
    if status == "failed" and row.get("failure_reason") == "job_execution_timeout":
        return "timed_out"
    return _GL_STATUS.get(status, "unknown")


def _timestamp(value: Any) -> Optional[int]:
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 40:
        raise InputError("Invalid timestamp field.")
    m = _STAMP.fullmatch(value)
    if not m:
        raise InputError("A timestamp must have a known RFC 3339 offset.")
    try:
        y, mo, day, hr, minute, sec = (int(m[i]) for i in range(1, 7))
        if hr > 23 or minute > 59 or sec > 59:
            raise ValueError
        days = date(y, mo, day).toordinal()
        zone = m[8]
        offset = 0
        if zone != "Z":
            hh, mm = int(zone[1:3]), int(zone[4:6])
            if hh > 23 or mm > 59 or zone == "-00:00":
                raise ValueError
            offset = (1 if zone[0] == "+" else -1) * (hh * 60 + mm) * 60
        whole = ((days * 24 + hr) * 60 + minute) * 60 + sec - offset
        return whole * 1_000_000_000 + int((m[7] or "").ljust(9, "0"))
    except ValueError:
        raise InputError("Invalid date, time or UTC offset.") from None


def _interval(a: Optional[int], b: Optional[int], issues: Counter[str]) -> Optional[Interval]:
    if a is None or b is None:
        return None
    if not 0 <= b - a <= MAX_INTERVAL:
        issues["invalid_interval_order_or_span"] += 1
        return None
    return Interval(a, b)


def _times(row: dict[str, Any], state: str, end_field: str,
           issues: Counter[str], is_step: bool = False
           ) -> tuple[Optional[Interval], Optional[Interval]]:
    start = _timestamp(row.get("started_at"))
    end = _timestamp(row.get(end_field))
    created = None if is_step else _timestamp(row.get("created_at"))
    interval = _interval(start, end, issues)
    pre_start = _interval(created, start, issues)
    if state in _EXECUTED:
        if interval is None:
            issues["execution_timing_unavailable"] += 1
    else:
        if interval is not None and (state not in {"skipped", "not_run"} or interval.start != interval.end):
            issues["interval_not_used_for_nonexecuted_or_unknown"] += 1
        interval = None
    if not is_step and state in _EXECUTED and start is not None and pre_start is None:
        issues["pre_start_timing_unavailable"] += 1
    if state in {"skipped", "not_run", "unknown", "queued"}:
        pre_start = None
    return interval, pre_start


def parse_snapshot(obj: Any, kind: str) -> Snapshot:
    """Strict parse of relevant schema; missing optional evidence stays unknown."""
    issues: Counter[str] = Counter()
    jobs: list[Job] = []
    scopes: set[int] = set()
    attempts: set[int] = set()
    missing_scope = 0
    missing_attempt = 0
    declared: Optional[int] = None
    if kind == "github":
        if not isinstance(obj, dict) or not isinstance(obj.get("jobs"), list):
            raise InputError("GitHub input must be an Actions Jobs API object with a jobs list.")
        rows = obj["jobs"]
        count = obj.get("total_count")
        if type(count) is not int or not 0 <= count <= MAX_ID or count < len(rows):
            raise InputError("GitHub total_count is missing or inconsistent.")
        declared = count
    elif kind == "gitlab":
        if not isinstance(obj, list):
            raise InputError("GitLab input must be a Jobs API array for one pipeline.")
        rows = obj
    else:
        raise InputError("Choose an explicit supported JSON format.")
    if len(rows) > MAX_JOBS:
        raise InputError("JSON input exceeds 2,000 jobs; select one smaller run.")
    all_names: set[tuple[str, ...]] = set()
    collisions: set[tuple[str, ...]] = set()
    ids: set[int] = set()
    step_count = 0
    for ordinal, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise InputError("Each job must be an object.")
        identifier = _identifier(row.get("id"))
        if identifier in ids:
            raise InputError("Duplicate job ID in selected input.")
        ids.add(identifier)
        name = _text(row.get("name"))
        state = _state(row, kind)
        if state == "unknown":
            issues["unknown_job_status"] += 1
        interval, pre = _times(row, state, "completed_at" if kind == "github" else "finished_at", issues)
        identity: Optional[tuple[str, ...]]
        context: Optional[tuple[str, ...]]
        allow_failure = row.get("allow_failure") if kind == "gitlab" else None
        steps: Optional[list[dict[str, Any]]] = None
        if allow_failure is not None and type(allow_failure) is not bool:
            raise InputError("Invalid allow_failure flag.")
        if kind == "github":
            workflow = row.get("workflow_name")
            identity = (name,)
            context = (_text(workflow),) if workflow is not None else None
            scope, attempt = row.get("run_id"), row.get("run_attempt")
            if attempt is not None:
                attempts.add(_identifier(attempt))
            else:
                missing_attempt += 1
            values = row.get("steps")
            if values is None:
                issues["step_details_unavailable"] += 1
            elif not isinstance(values, list):
                raise InputError("GitHub steps must be a list or unavailable.")
            else:
                step_count += len(values)
                if step_count > MAX_STEPS:
                    raise InputError("JSON input exceeds 20,000 steps.")
                steps = []
                numbers: set[int] = set()
                for position, step in enumerate(values, 1):
                    if not isinstance(step, dict):
                        raise InputError("Each step must be an object.")
                    number = _identifier(step.get("number"))
                    if number in numbers:
                        raise InputError("Duplicate step number in a job.")
                    numbers.add(number)
                    _text(step.get("name"))
                    step_state = _state(step, kind)
                    if step_state == "unknown":
                        issues["unknown_step_status"] += 1
                    step_span, _ = _times(step, step_state, "completed_at", issues, True)
                    if step_span is not None and interval is not None and (
                        step_span.start < interval.start or step_span.end > interval.end
                    ):
                        issues["step_outside_job_interval"] += 1
                        step_span = None
                    steps.append({"step": position, "state": step_state,
                                  "execution_ms": step_span.ms if step_span is not None else None})
        else:
            stage = row.get("stage")
            identity = (_text(stage), name) if stage is not None else None
            context = None
            pipeline = row.get("pipeline")
            if pipeline is not None and not isinstance(pipeline, dict):
                raise InputError("Invalid GitLab pipeline reference.")
            scope = pipeline.get("id") if pipeline is not None else None
            issues["step_details_unavailable"] += 1
        if scope is not None:
            scopes.add(_identifier(scope))
        else:
            missing_scope += 1
        if identity is None:
            issues["comparison_identity_unavailable"] += 1
        elif identity in all_names:
            collisions.add(identity)
        else:
            all_names.add(identity)
        jobs.append(Job(ordinal, identity, context, state, interval, pre, steps, allow_failure))
    if len(scopes) > 1 or len(attempts) > 1:
        raise InputError("Multiple runs, pipelines or attempts in one input; select a single scope.")
    if collisions:
        issues["ambiguous_job_identity_groups"] += len(collisions)
    verified = bool(rows and not missing_scope and (kind != "github" or not missing_attempt))
    complete = kind == "github" and declared == len(rows)
    if not complete:
        issues["pagination_completeness_unverified"] += 1
    if not verified:
        issues["single_scope_unverified"] += 1
    return Snapshot(kind, jobs, complete, verified, declared, dict(issues))


def _overlap(jobs: list[Job]) -> dict[str, Any]:
    intervals = [job.execution for job in jobs if job.execution is not None]
    if not intervals:
        return {"status": "unavailable", "observed_jobs": 0, "listed_jobs": len(jobs),
                "span_ms": None, "covered_interval_ms": None, "overlapping_interval_ms": None,
                "peak_concurrent_intervals": None}
    first = min(x.start for x in intervals)
    last = max(x.end for x in intervals)
    if last - first > MAX_INTERVAL:
        return {"status": "inconsistent_span", "observed_jobs": len(intervals), "listed_jobs": len(jobs),
                "span_ms": None, "covered_interval_ms": None, "overlapping_interval_ms": None,
                "peak_concurrent_intervals": None}
    events: dict[int, int] = {}
    for item in intervals:
        if item.start != item.end:
            events[item.start] = events.get(item.start, 0) + 1
            events[item.end] = events.get(item.end, 0) - 1
    union = overlap = active = peak = 0
    prev = first
    for stamp in sorted(events):
        if active:
            union += stamp - prev
        if active >= 2:
            overlap += stamp - prev
        active += events[stamp]
        peak = max(peak, active)
        prev = stamp
    return {"status": "observed_subset", "observed_jobs": len(intervals), "listed_jobs": len(jobs),
            "span_ms": (last - first) // 1_000_000,
            "covered_interval_ms": union // 1_000_000,
            "overlapping_interval_ms": overlap // 1_000_000,
            "peak_concurrent_intervals": peak}


def _rank(rows: list[dict[str, Any]], field: str) -> dict[str, Any]:
    rows = sorted(rows, key=lambda r: (-r[field], r["job"], r.get("step", 0)))
    return {"total_available": len(rows), "rows": rows[:TOP]}


def summarize(snapshot: Snapshot) -> dict[str, Any]:
    """Safe shareable-format data only, with no raw provider strings."""
    counts = {state: 0 for state in _STATES}
    rows = []
    observed_failures = []
    step_totals: Counter[str] = Counter()
    slow_jobs = []
    slow_steps = []
    waits = []
    for job in snapshot.jobs:
        counts[job.state] += 1
        row = {"job": job.ordinal, "state": job.state,
               "execution_ms": job.execution.ms if job.execution is not None else None,
               "pre_start_ms": job.pre_start.ms if job.pre_start is not None else None,
               "allow_failure": job.allow_failure,
               "steps_available": job.steps is not None, "failed_step_count": None}
        if job.execution is not None:
            slow_jobs.append({"job": job.ordinal, "execution_ms": job.execution.ms, "state": job.state})
        if job.pre_start is not None:
            waits.append({"job": job.ordinal, "pre_start_ms": job.pre_start.ms, "state": job.state})
        if job.steps is not None:
            failed = 0
            for step in job.steps:
                step_totals[step["state"]] += 1
                if step["state"] in _FAILURES:
                    failed += 1
                    observed_failures.append({"job": job.ordinal, "step": step["step"], "state": step["state"]})
                if step["execution_ms"] is not None:
                    slow_steps.append({"job": job.ordinal, **step})
            row["failed_step_count"] = failed
        rows.append(row)
    # No word "passed" or gate success inferred from a subset or unknown data.
    if counts["failure"] + counts["timed_out"]:
        verdict = "job_failures_observed"
    elif observed_failures:
        verdict = "step_failures_observed"
    elif (not (snapshot.complete and snapshot.single_scope_verified) or counts["unknown"]
          or step_totals["unknown"] or not rows
          or snapshot.kind == "github" and snapshot.issues.get("step_details_unavailable")):
        verdict = "inconclusive"
    elif counts["success"] == len(rows):
        verdict = "all_listed_jobs_report_success"
    else:
        verdict = "not_all_listed_jobs_report_success"
    hints = []
    if counts["unknown"] or step_totals["unknown"]:
        hints.append("Inspect unknown provider status/conclusion records before drawing conclusions.")
    if not snapshot.complete:
        hints.append("Confirm all API pages were saved before inferring that a job is absent.")
    if not snapshot.single_scope_verified:
        hints.append("Confirm these records belong to exactly one run/pipeline and attempt.")
    if observed_failures:
        hints.append("Inspect the listed failing step positions in the original job details and logs.")
    if counts["cancelled"] or counts["queued"] or counts["running"] or counts["not_run"]:
        hints.append("Distinguish jobs that did not finish execution from completed failures.")
    if waits:
        hints.append("Inspect long creation-to-start intervals separately from execution; they are not runner-only queue time.")
    if slow_jobs:
        hints.append("Review the longest observed execution intervals; overlapping jobs may run in parallel.")
    return {
        "provider": snapshot.kind, "verdict": verdict, "basis": _NOTE,
        "metadata": {"listed_jobs": len(rows), "declared_total": snapshot.declared_total,
                     "pagination_complete": snapshot.complete,
                     "single_scope_verified": snapshot.single_scope_verified,
                     "issues": snapshot.issues},
        "job_status_counts": counts, "jobs": rows,
        "step_status_counts": dict(step_totals),
        "failing_steps": {"total_available": len(observed_failures), "rows": observed_failures[:TOP]},
        "longest_execution_jobs": _rank(slow_jobs, "execution_ms"),
        "longest_execution_steps": _rank(slow_steps, "execution_ms"),
        "longest_pre_start": _rank(waits, "pre_start_ms"),
        "observed_timeline": _overlap(snapshot.jobs),
        "dependencies": "unavailable",
        "actions": hints,
    }


def compare(before: Snapshot, after: Snapshot) -> dict[str, Any]:
    """Compare exact unique name (GitHub) or stage/name (GitLab) identities.

    Caller must select the same logical workflow/pipeline across snapshots.
    No fuzzy matching, matrix normalization, numeric ID matching, or guessing.
    """
    if before.kind != after.kind:
        raise InputError("Compare metadata exports of the same supported format.")
    left: dict[tuple[str, ...], list[Job]] = {}
    right: dict[tuple[str, ...], list[Job]] = {}
    for index, snap in ((left, before), (right, after)):
        for job in snap.jobs:
            if job.identity is not None:
                index.setdefault(job.identity, []).append(job)
    matched: list[dict[str, Any]] = []
    unmatched_before: list[int] = []
    unmatched_after: list[int] = []
    ambiguous = []
    workflow_mismatch = []
    for key in sorted(set(left) | set(right)):
        a, b = left.get(key, []), right.get(key, [])
        if len(a) > 1 or len(b) > 1:
            ambiguous.append({"before_jobs": [j.ordinal for j in a], "after_jobs": [j.ordinal for j in b]})
            continue
        if not a:
            unmatched_after.append(b[0].ordinal)
            continue
        if not b:
            unmatched_before.append(a[0].ordinal)
            continue
        first, second = a[0], b[0]
        if first.context is not None and second.context is not None and first.context != second.context:
            workflow_mismatch.append({"before_job": first.ordinal, "after_job": second.ordinal})
            continue
        delta: Optional[int] = None
        if first.execution is not None and second.execution is not None and first.state == second.state:
            # Compare rounded recorded observations, not CPU/active work.
            delta = second.execution.ms - first.execution.ms
        matched.append({"before_job": first.ordinal, "after_job": second.ordinal,
                        "before_state": first.state, "after_state": second.state,
                        "status_changed": first.state != second.state,
                        "execution_change_ms": delta,
                        "workflow_name_agrees": (first.context == second.context)
                        if first.context is not None and second.context is not None else None})
    matched.sort(key=lambda x: x["before_job"])
    increases = sorted((r for r in matched if r["execution_change_ms"] is not None and
                        r["execution_change_ms"] > 0),
                       key=lambda x: (-x["execution_change_ms"], x["before_job"]))
    coverage = before.complete and after.complete and before.single_scope_verified and after.single_scope_verified
    return {
        "provider": before.kind, "matches": matched,
        "unmatched_before": sorted(unmatched_before), "unmatched_after": sorted(unmatched_after),
        "identity_ambiguous": ambiguous, "known_workflow_mismatch": workflow_mismatch,
        "identity_unavailable_before": [j.ordinal for j in before.jobs if j.identity is None],
        "identity_unavailable_after": [j.ordinal for j in after.jobs if j.identity is None],
        "largest_execution_increases": {"total_available": len(increases), "rows": increases[:TOP]},
        "coverage_confirmed": coverage,
        "match_identity_unambiguous": not (ambiguous or workflow_mismatch
            or any(j.identity is None for j in before.jobs + after.jobs)),
        "scope": ("Compare only corresponding saved logical workflows/pipelines. Matching uses exact unique "
                  "job names (GitHub) or stage and name (GitLab), including matrix text. Duplicate identities "
                  "stay unmatched. Matched status/elapsed changes concern recorded jobs, not causal slowdowns. "
                  "Unmatched records are absent from the selected lists only; other pages, attempts, renamed "
                  "jobs and changed matrix configuration may explain absence."),
        "before": summarize(before), "after": summarize(after),
    }


def _duration(value: Any) -> str:
    if value is None:
        return "unavailable"
    return f"{value / 1000:.3f}s"


def _render_summary(report: dict[str, Any]) -> str:
    meta = report["metadata"]
    lines = [f"CI job health: {report['verdict'].replace('_', ' ')}.",
             f"{meta['listed_jobs']} listed jobs; pagination complete: {'yes' if meta['pagination_complete'] else 'unverified'}; "
             f"single run/pipeline and attempt: {'verified' if meta['single_scope_verified'] else 'unverified'}.",
             "Observed states: " + (", ".join(f"{name}={count}" for name, count in
                                              report["job_status_counts"].items() if count) or "none")]
    non_success = [row for row in report["jobs"] if row["state"] != "success"]
    if non_success:
        lines.append(f"Non-success job records (showing {min(10, len(non_success))} of {len(non_success)}):")
        for row in non_success[:10]:
            flag = " (allow_failure enabled)" if row["allow_failure"] else ""
            lines.append(f"  Job {row['job']}: {row['state']}{flag}.")
    failing = report["failing_steps"]
    if failing["total_available"]:
        lines.append(f"{failing['total_available']} recorded failing/timed-out step(s); first {len(failing['rows'])}:")
        for r in failing["rows"]:
            lines.append(f"  Job {r['job']}, step {r['step']}: {r['state']}.")
    for key, field, title in (("longest_execution_jobs", "execution_ms", "Longest job execution"),
                              ("longest_execution_steps", "execution_ms", "Longest step execution"),
                              ("longest_pre_start", "pre_start_ms", "Longest creation-to-start")):
        table = report[key]
        lines.append(f"{title} ({table['total_available']} observed):")
        for row in table["rows"][:5]:
            label = f"Job {row['job']}" + (f", step {row['step']}" if "step" in row else "")
            lines.append(f"  {label}: {_duration(row[field])} ({row['state']}).")
        if not table["rows"]:
            lines.append("  unavailable.")
    timeline = report["observed_timeline"]
    lines.append(f"Observed job interval span: {_duration(timeline['span_ms'])}; covered time: "
                 f"{_duration(timeline['covered_interval_ms'])}; overlapping time: "
                 f"{_duration(timeline['overlapping_interval_ms'])}; peak concurrent intervals: "
                 f"{timeline['peak_concurrent_intervals'] if timeline['peak_concurrent_intervals'] is not None else 'unavailable'}.")
    if meta["issues"]:
        lines.append("Evidence gaps: " + ", ".join(f"{k.replace('_', ' ')} ({v})" for k, v in sorted(meta["issues"].items())))
    lines.extend(report["actions"])
    lines.append(report["basis"])
    return "\n".join(lines)


def _render_compare(report: dict[str, Any]) -> str:
    changes = [r for r in report["matches"] if r["status_changed"]]
    increases = report["largest_execution_increases"]
    before_meta, after_meta = report["before"]["metadata"], report["after"]["metadata"]
    lines = [f"Exact unique matches: {len(report['matches'])}; status changes: {len(changes)}.",
             f"Ambiguous name groups: {len(report['identity_ambiguous'])}; known workflow mismatches: "
             f"{len(report['known_workflow_mismatch'])}; unmatched listed jobs: "
             f"{len(report['unmatched_before'])} before, {len(report['unmatched_after'])} after.",
             f"Input pagination and scope checks: {'complete' if report['coverage_confirmed'] else 'unverified'}; "
             f"listed jobs: {before_meta['listed_jobs']} before, {after_meta['listed_jobs']} after."]
    for row in changes[:10]:
        lines.append(f"  Job {row['before_job']} before / {row['after_job']} after: "
                     f"{row['before_state']} -> {row['after_state']}.")
    lines.append(f"Recorded execution increases: {increases['total_available']}.")
    for row in increases["rows"][:5]:
        lines.append(f"  Job {row['before_job']} before / {row['after_job']} after: "
                     f"+{_duration(row['execution_change_ms'])}.")
    lines.extend([report["scope"], "\nCurrent snapshot:", _render_summary(report["after"])])
    return "\n".join(lines)


def _stdout_is_pipe() -> bool:
    try:
        return stat.S_ISFIFO(os.fstat(sys.stdout.fileno()).st_mode)
    except (AttributeError, OSError, ValueError):
        return False


def _broken_stdout_error(error: OSError, pipe: bool) -> bool:
    # Windows CRT writes to an anonymous pipe whose reader closed can raise
    # EINVAL rather than BrokenPipeError. Restrict that mapping to pipe
    # handles so real file/device output errors are not reported as success.
    return (isinstance(error, BrokenPipeError) or error.errno == errno.EPIPE
            or os.name == "nt" and pipe and (
                error.errno == errno.EINVAL or getattr(error, "winerror", None) in (109, 232, 233)))


def _discard_failed_stdout() -> None:
    """Quarantine a failed buffered stream before interpreter shutdown.

    Merely dup2'ing fd 1 may leave a Windows TextIOWrapper/BufferedWriter
    with an unwritten buffer or an unusable handle. Drain/close the original
    if possible, and replace the interpreter's stdout reference with a live
    null stream so the shutdown flush cannot turn the intended exit into 120.
    """
    old = sys.stdout
    sink = open(os.devnull, "w", encoding="utf-8")
    with contextlib.suppress(AttributeError, OSError, ValueError):
        os.dup2(sink.fileno(), old.fileno())
    with contextlib.suppress(OSError, ValueError):
        old.flush()
    # Keep sink alive through interpreter finalization, even when close or
    # flush of the old wrapper fails. Do not let its destructor retry via
    # sys.stdout/sys.__stdout__.
    sys.stdout = sink
    if sys.__stdout__ is old:
        sys.__stdout__ = sink  # type: ignore[misc]  # intentionally replace broken original stream
    with contextlib.suppress(OSError, ValueError):
        old.close()


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("--format", choices=["github", "gitlab"], required=True,
                        help="explicit provider; no auto-detection")
    parser.add_argument("files", nargs="+", metavar="FILE",
                        help="one saved list, or two lists (before then after) for the same logical workflow; '-' reads stdin")
    parser.add_argument("--json", action="store_true", help="structured report with opaque ordinal references")
    args = parser.parse_args(argv)
    if not 1 <= len(args.files) <= 2 or args.files.count("-") > 1:
        parser.error("select one or two saved JSON files (stdin at most once)")
    try:
        snapshots = [parse_snapshot(load_json(f), args.format) for f in args.files]
        if len(snapshots) == 1:
            result = summarize(snapshots[0])
            renderer = _render_summary
        else:
            result = compare(snapshots[0], snapshots[1])
            renderer = _render_compare
        output = json.dumps(result, ensure_ascii=True, allow_nan=False, indent=2) if args.json else renderer(result)
        pipe = _stdout_is_pipe()
        try:
            print(output, flush=True)
        except OSError as exc:
            _discard_failed_stdout()
            if not _broken_stdout_error(exc, pipe):
                print("Job health: cannot write report output.", file=sys.stderr)
                return 2
        return 0  # diagnostic only, never a gate!
    except InputError as exc:
        print(f"Job health: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
