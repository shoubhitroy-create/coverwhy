"""One-shot offline CI failure explanation for explicitly selected saved evidence.

Combines the existing log input, marker, location, termination, timing, matrix
and saved Jobs API analyzers. It does not run commands, fetch artifacts, guess
which job produced a log, authenticate CI results, or decide a merge gate.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import stat
import sys
from typing import Any, NoReturn, Optional, Sequence

import coverwhy_logs as classic
import job_health
from log_classify import MARKERS, classify
from log_input import LogInputError, MAX_BYTES
from log_input_extended import (
    LogReadResult, MAX_ARCHIVE_BYTES, _bounded_read, _decode_lines, _format,
    _open_regular, _read_member, _validate_name, _zip_records, read_log_extended,
)
from log_locations import analyze_locations
from log_matrix import _view as matrix_view
from log_run_failure import analyze_run_failure
from log_timing import analyze_timing
from triage_output import _CHECKS

from coverwhy_safe_output import (
    broken_stdout_error as _broken_stdout_error,
    discard_failed_stdout as _discard_failed_stdout,
    stdout_is_pipe as _stdout_is_pipe,
)

MAX_UNITS = 16
MAX_TOTAL_BYTES = 32 * 1024 * 1024
MAX_TOTAL_LINES = 250_000
MAX_MANIFEST_BYTES = 128 * 1024
MAX_JOB_LABELS = 32
MAX_STEP_CHANGES = 128
TOP = 8
_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z", re.ASCII)
_FAILURE = {"failure", "timed_out"}
_NONCOMPLETION = {"cancelled", "queued", "running", "not_run", "skipped", "neutral"}
_LIMITS = [
    "Saved log markers and metadata are not authenticated CI results or root causes; no merge gate.",
    "Log unit counts are not failed-test or job counts. Archive members may overlap or repeat output.",
    "Only caller-declared labels pair logs with metadata job/step positions; never inferred from file names.",
    "Missing, overwritten, unrecognized or uninspected output does not establish success or a fix.",
    "Timing observations can overlap; creation-to-start includes scheduling and dependencies, not runner-only queue time.",
    "Review counts, categories and references before sharing; withholding identifiers is not anonymization.",
]


class DoctorError(ValueError):
    """Safe fixed diagnostics; never interpolate untrusted input text."""


@dataclass(frozen=True)
class LogSpec:
    label: str
    path: str
    member: Optional[str] = None
    tail_bytes: Optional[int] = None
    job: Optional[str] = None
    step: Optional[int] = None


@dataclass
class Metadata:
    snapshot: job_health.Snapshot
    report: dict[str, Any]
    labels: dict[str, int]
    # Validated raw step names/numbers stay internal for comparison, never render.
    step_ids: dict[int, list[tuple[int, str]]]
    context: Optional[tuple[int, ...]]

    def job(self, label: Optional[str]) -> Optional[job_health.Job]:
        position = self.labels.get(label) if label is not None else None
        return self.snapshot.jobs[position - 1] if position is not None else None


@dataclass
class Unit:
    spec: LogSpec
    report: dict[str, Any]
    markers: dict[str, Any]


@dataclass
class Run:
    units: list[Unit]
    metadata: Optional[Metadata]
    report: dict[str, Any]


@dataclass
class Budget:
    bytes_used: int = 0
    lines_used: int = 0

    def reserve(self, amount: int) -> None:
        self.bytes_used += amount
        if self.bytes_used > MAX_TOTAL_BYTES:
            raise DoctorError("Selected log units exceed combined byte budget.")

    def lines(self, amount: int) -> None:
        self.lines_used += amount
        if self.lines_used > MAX_TOTAL_LINES:
            raise DoctorError("Selected log units exceed combined line budget.")


def _label(value: Any) -> str:
    if not isinstance(value, str) or not _LABEL.fullmatch(value):
        raise DoctorError("Use short explicit ASCII labels.")
    return value


def _position(value: Any, maximum: int) -> int:
    if type(value) is not int or not 1 <= value <= maximum:
        raise DoctorError("Metadata positions must reference a supplied 1-based row.")
    return value


def _relative(root: Path, value: Any) -> str:
    if not isinstance(value, str):
        raise DoctorError("Manifest requires relative local file paths.")
    try:
        _validate_name(value, False)
    except LogInputError:
        raise DoctorError("Manifest requires safe relative local file paths.") from None
    # Reject intermediate linked/reparse directories as well as final linked
    # files. This is not a claim of protection against concurrent path races.
    parts = value.split("/")
    current = root
    for part in parts[:-1]:
        current = current / part
        info = current.lstat()
        if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & getattr(
            stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0
        ):
            raise DoctorError("Manifest paths may not traverse linked or special directories.")
    return str(current / parts[-1])


def _manifest_object(path: str) -> Any:
    if path == "-":
        raise DoctorError("A manifest must be a named local file.")
    with _open_regular(path) as (stream, info):
        if info.st_size > MAX_MANIFEST_BYTES:
            raise LogInputError("Manifest exceeds 128 KiB.")
        raw = _bounded_read(stream, MAX_MANIFEST_BYTES)
    return job_health.parse_json(raw)


def _metadata(root: Path, obj: Any) -> Metadata:
    if not isinstance(obj, dict) or set(obj) != {"format", "path", "job_labels"}:
        raise DoctorError("Metadata requires format, path and explicit job_labels map.")
    kind = obj["format"]
    if kind not in ("github", "gitlab"):
        raise DoctorError("Choose github or gitlab saved job metadata explicitly.")
    raw = job_health.load_json(_relative(root, obj["path"]))
    snap = job_health.parse_snapshot(raw, kind)
    raw_rows = raw["jobs"] if kind == "github" else raw
    labels = obj["job_labels"]
    if not isinstance(labels, dict) or len(labels) > MAX_JOB_LABELS:
        raise DoctorError("Use at most 32 explicit metadata job labels.")
    mapped = {_label(name): _position(pos, len(snap.jobs)) for name, pos in labels.items()}
    if len(set(mapped.values())) != len(mapped):
        raise DoctorError("A metadata job position may have only one explicit label.")
    steps: dict[int, list[tuple[int, str]]] = {}
    if kind == "github":
        for job in snap.jobs:
            if job.steps is not None:
                steps[job.ordinal] = [(step["number"], step["name"])
                                      for step in raw_rows[job.ordinal - 1]["steps"]]
    context = None
    if snap.single_scope_verified:
        first = raw_rows[0]
        context = (first["run_id"], first["run_attempt"]) if kind == "github" else (first["pipeline"]["id"],)
    return Metadata(snap, job_health.summarize(snap), mapped, steps, context)


def _load_manifest(path: str) -> tuple[list[LogSpec], Optional[Metadata]]:
    root = Path(path).absolute().parent
    data = _manifest_object(path)
    if not isinstance(data, dict) or set(data) - {"version", "logs", "metadata"} or type(data.get("version")) is not int or data["version"] != 1:
        raise DoctorError("Expected version 1 CI doctor manifest.")
    rows = data.get("logs")
    if not isinstance(rows, list) or len(rows) > MAX_UNITS:
        raise DoctorError("Select at most 16 explicit log units.")
    meta = _metadata(root, data["metadata"]) if "metadata" in data else None
    if not rows and meta is None:
        raise DoctorError("Select a log unit or saved metadata.")
    specs = []
    seen_labels: set[str] = set()
    seen_files: set[tuple[Any, ...]] = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) - {"label", "path", "member", "tail_bytes", "job", "step"} or not {"label", "path"} <= set(row):
            raise DoctorError("Invalid explicit log-unit selection.")
        label = _label(row["label"])
        if label in seen_labels:
            raise DoctorError("Duplicate log unit label.")
        seen_labels.add(label)
        filename = _relative(root, row["path"])
        member = row.get("member")
        tail = row.get("tail_bytes")
        if member is not None:
            if not isinstance(member, str):
                raise DoctorError("ZIP member must be an exact named file.")
            _validate_name(member, False)
        if tail is not None:
            _position(tail, MAX_BYTES)
            if member is not None:
                raise DoctorError("A ZIP member cannot also be a tail window.")
        job_label = _label(row["job"]) if "job" in row else None
        job = meta.job(job_label) if meta is not None else None
        if meta is not None and job_label is not None and job is None:
            raise DoctorError("Log job label must be explicitly mapped to saved metadata.")
        step = row.get("step")
        if step is not None:
            if job is None or job.steps is None:
                raise DoctorError("Step pairing requires explicit job metadata with step details.")
            _position(step, len(job.steps))
        info = os.lstat(filename)
        if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & getattr(
            stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0
        ):
            raise DoctorError("Select a regular local log file.")
        identity = (info.st_dev, info.st_ino) if info.st_ino else (os.path.normcase(os.path.abspath(filename)),)
        key = (*identity, member)
        if key in seen_files:
            raise DoctorError("A physical log unit may only be selected once per manifest.")
        seen_files.add(key)
        specs.append(LogSpec(label, filename, member, tail, job_label, step))
    return specs, meta


def _zip_source(path: str, budget: Budget, selected: Optional[str], auto: bool) -> tuple[list[tuple[LogSpec, LogReadResult]], int]:
    """Read the existing strict ZIP format once, without extraction."""
    with _open_regular(path) as (stream, info):
        if info.st_size > MAX_ARCHIVE_BYTES:
            raise LogInputError("ZIP exceeds compressed byte budget.")
        payload = _bounded_read(stream, MAX_ARCHIVE_BYTES)
    # The safe file reader validates stable input while reading; all following
    # checks operate on this immutable in-memory payload. Keep doctor-specific
    # errors outside its context manager so their static diagnostics survive.
    records = [r for r in _zip_records(payload) if not r.info.is_dir()]
    if selected is not None:
        chosen = [r for r in records if r.info.orig_filename == selected]
        if not chosen:
            raise DoctorError("Selected ZIP member is unavailable.")
    elif auto:
        chosen = records if len(records) == 1 else [
            r for r in records if r.info.orig_filename.lower().endswith((".txt", ".log"))
        ]
    else:
        raise DoctorError("Manifest ZIP inputs require exact member selections.")
    if not chosen or len(chosen) > MAX_UNITS:
        raise DoctorError("ZIP needs 1 to 16 selected text members; choose an exact member or manifest.")
    # Reserve the actual declared expanded sizes. Existing reader verifies
    # each selected member's checksum, exact size and text decoding.
    budget.reserve(sum(r.info.file_size for r in chosen))
    output = []
    for i, record in enumerate(chosen, 1):
        name = record.info.orig_filename
        lines, encoding, overwritten = _decode_lines(_read_member(payload, name))
        budget.lines(len(lines))
        output.append((LogSpec(f"unit-{i}", path, name),
                       LogReadResult(lines, "zip", encoding, False, 0, "source", overwritten)))
    return output, len(records) - len(chosen)


def _kind(path: str) -> tuple[str, int]:
    with _open_regular(path) as (stream, info):
        return _format(stream.read(4), path), info.st_size


def _read_one(spec: LogSpec, budget: Budget) -> LogReadResult:
    if spec.tail_bytes is not None:
        _position(spec.tail_bytes, MAX_BYTES)
    before: Optional[os.stat_result] = None
    if spec.path == "-":
        # Worst-case decoded size for streams with no seekable length.
        budget.reserve(MAX_BYTES)
    else:
        before = os.lstat(spec.path)
        if not stat.S_ISREG(before.st_mode) or getattr(before, "st_file_attributes", 0) & getattr(
            stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0
        ):
            raise DoctorError("Select a regular local log file.")
        kind, size = _kind(spec.path)
        if kind == "zip":
            items, _ = _zip_source(spec.path, budget, spec.member, False)
            return items[0][1]
        if kind == "gzip":
            budget.reserve(MAX_BYTES)
        elif spec.tail_bytes is not None:
            budget.reserve(min(size, spec.tail_bytes))
        else:
            budget.reserve(size)
    source = read_log_extended(spec.path, member=spec.member, tail_bytes=spec.tail_bytes)
    if before is not None:
        end = os.lstat(spec.path)
        if not stat.S_ISREG(end.st_mode) or not os.path.samestat(before, end) or (
            before.st_size, before.st_mtime_ns, before.st_ctime_ns
        ) != (end.st_size, end.st_mtime_ns, end.st_ctime_ns):
            raise DoctorError("Selected log changed between inspection and read.")
    budget.lines(len(source.lines))
    return source


def _failure_job(job: job_health.Job) -> bool:
    return job.state in _FAILURE or any(step["state"] in _FAILURE for step in job.steps or [])


def _log_link(spec: LogSpec, meta: Optional[Metadata], group_slots: dict[str, int]) -> dict[str, Any]:
    job = meta.job(spec.job) if meta is not None else None
    step = job.steps[spec.step - 1] if job is not None and job.steps is not None and spec.step is not None else None
    return {
        "explicit_job_group": group_slots[spec.job] if spec.job is not None else None,
        "metadata_job_position": job.ordinal if job is not None else None,
        "metadata_job_state": job.state if job is not None else None,
        "metadata_step_position": spec.step if step is not None else None,
        "metadata_step_state": step["state"] if step is not None else None,
        "metadata_job_wall_ms": job.execution.ms if job is not None and job.execution is not None else None,
        "metadata_creation_to_start_ms": job.pre_start.ms if job is not None and job.pre_start is not None else None,
        "metadata_step_wall_ms": step["execution_ms"] if step is not None else None,
        "metadata_job_failure_evidence": _failure_job(job) if job is not None else None,
        "pairing": "caller_declared" if spec.job is not None else "not_paired",
    }


def _analyze(spec: LogSpec, source: LogReadResult, slot: int, meta: Optional[Metadata],
             groups: dict[str, int], show_labels: bool, show_paths: bool) -> Unit:
    if not source.lines or not any(line.strip() for line in source.lines):
        # A blank member is represented as evidence absent, not healthy.
        blank = True
    else:
        blank = False
    if show_paths and source.partial:
        raise DoctorError("Private file paths are unavailable from a partial tail.")
    marker = classify(source.lines)
    termination = analyze_run_failure(source.lines, partial=source.partial or bool(source.overwritten_lines))
    location = analyze_locations(source.lines, show_paths=show_paths)
    timing = classic._timing_view(analyze_timing(source.lines))
    reasons = []
    if source.partial: reasons.append("retained_tail_only")
    if source.overwritten_lines: reasons.append("overwritten_progress_frames")
    if marker["limited"] or termination["uninspected_lines"] or location["counts"]["uninspected_lines"]:
        reasons.append("uninspected_long_lines")
    if blank: reasons.append("no_nonblank_evidence")
    link = _log_link(spec, meta, groups)
    report = {
        "unit": slot,
        "input": {"format": source.source_format, "encoding": source.encoding, "retained_lines": len(source.lines),
                  "partial": source.partial, "omitted_prefix_bytes": source.omitted_prefix_bytes,
                  "line_reference": source.line_reference, "overwritten_lines": source.overwritten_lines},
        "partial_reasons": reasons, "link": link,
        "markers": classic._summary(marker), "termination": termination, "locations": location, "timing": timing,
    }
    if show_labels:
        report["caller_log_label"] = spec.label
        if spec.job is not None:
            report["caller_job_label"] = spec.job
    return Unit(spec, report, marker)


def _meta_overview(meta: Optional[Metadata], units: list[Unit]) -> tuple[dict[str, Any], Optional[dict[str, Any]]]:
    if meta is None:
        return {"verdict": "inconclusive", "metadata_status_counts": None, "metadata_listed_jobs": None,
                "metadata_failure_jobs": None, "paired_failure_jobs_with_logs": None,
                "failed_jobs_without_logs": None}, None
    actual = meta.report
    counts = actual["job_status_counts"]
    failed = {j.ordinal for j in meta.snapshot.jobs if _failure_job(j)}
    usable = [u for u in units if "no_nonblank_evidence" not in u.report["partial_reasons"]]
    linked = {u.report["link"]["metadata_job_position"] for u in usable}
    linked_steps = {(u.report["link"]["metadata_job_position"], u.report["link"]["metadata_step_position"]) for u in usable}
    fail_steps = [(j.ordinal, step["step"], step["state"])
                  for j in meta.snapshot.jobs for step in j.steps or [] if step["state"] in _FAILURE]
    missing_steps = [dict(job=job, step=step, state=state) for job, step, state in fail_steps if (job, step) not in linked_steps]
    if counts["failure"] or counts["timed_out"]:
        verdict = "metadata_failure_observed"
    elif failed:
        verdict = "metadata_step_failure_observed"
    elif any(counts[state] for state in _NONCOMPLETION):
        verdict = "metadata_noncompletion_observed"
    elif actual["verdict"] == "all_listed_jobs_report_success":
        verdict = "metadata_all_listed_success"
    else:
        verdict = "inconclusive"
    overview = {"verdict": verdict, "metadata_status_counts": counts, "metadata_listed_jobs": len(meta.snapshot.jobs),
                "metadata_failure_jobs": len(failed), "paired_failure_jobs_with_logs": len(failed & linked),
                "failed_jobs_without_logs": len(failed - linked)}
    metadata = {
        "provider": actual["provider"], "provider_verdict": actual["verdict"], "scope": actual["metadata"],
        "job_status_counts": counts, "step_status_counts": actual["step_status_counts"],
        "failure_jobs_without_paired_log_positions": sorted(failed - linked)[:MAX_STEP_CHANGES],
        "failure_jobs_without_paired_log_omitted": max(0, len(failed - linked) - MAX_STEP_CHANGES),
        "failing_steps": actual["failing_steps"],
        "failing_steps_without_exact_step_log": {"count": len(missing_steps), "rows": missing_steps[:MAX_STEP_CHANGES]},
        "longest_execution_jobs": actual["longest_execution_jobs"],
        "longest_execution_steps": actual["longest_execution_steps"],
        "longest_creation_to_start": actual["longest_pre_start"], "observed_timeline": actual["observed_timeline"],
        "basis": actual["basis"],
    }
    return overview, metadata


# Concrete diagnostics before generic summaries; this is a review priority,
# not causation or a claim of temporal precedence over different streams.
_CATEGORY_PRIORITY = {"compile": 0, "test": 0, "dependency": 0, "permission": 0,
                      "resource": 0, "network": 0, "timeout": 0, "runtime": 0,
                      "build": 1, "exit": 2, "annotation": 3}


def _diagnostics(units: list[Unit], groups: dict[str, int]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    # Existing matrix engine aggregates per supplied stream. Re-label every
    # count as log units, not jobs; multiple logs can belong to one job.
    maps = {u.spec.label: u.markers for u in units}
    slots = {u.spec.label: i for i, u in enumerate(units, 1)}
    unit_groups = {u.spec.label: u.spec.job for u in units if u.spec.job is not None}
    view = matrix_view(maps, slots, unit_groups, groups, False)
    rows = []
    for item in view["common_markers"] + view["single_job_markers"]:
        evidence = []
        linked_jobs = set()
        failure_link_count = failed_step_link_count = 0
        for mark in item["evidence"]:
            number = int(mark["slot"].split("-")[-1])
            unit = units[number - 1]
            link = unit.report["link"]
            if link["explicit_job_group"] is not None:
                linked_jobs.add(link["explicit_job_group"])
            failure_link_count += int(link["metadata_job_failure_evidence"] is True and (
                link["metadata_step_state"] is None or link["metadata_step_state"] in _FAILURE))
            failed_step_link_count += int(link["metadata_step_state"] in _FAILURE)
            evidence.append({"unit": number, "matching_lines": mark["count"], "line_numbers": mark["line_numbers"]})
        signature = item["signature"]
        category, description = MARKERS[signature]
        rows.append({"signature": signature, "category": category, "description": description,
                     "matching_lines": item["matching_lines"], "observed_in_log_units": item["observed_in_jobs"],
                     "explicit_jobs": len(linked_jobs), "explicit_job_groups": sorted(linked_jobs),
                     "failure_linked_log_units": failure_link_count,
                     "failing_step_linked_log_units": failed_step_link_count,
                     "evidence": evidence, "suggested_check": _CHECKS.get(category, "Inspect the local evidence and actual job result.")})
    rows.sort(key=lambda r: (-int(r["failing_step_linked_log_units"] > 0), -int(r["failure_linked_log_units"] > 0),
                            _CATEGORY_PRIORITY.get(r["category"], 1), -r["explicit_jobs"], -r["observed_in_log_units"],
                            -r["matching_lines"], r["signature"]))
    scope = {"supplied_log_units": len(units), "explicit_job_groups": len(groups),
             "unpaired_log_units": sum(u.spec.job is None for u in units),
             "markers_in_multiple_explicit_jobs": [r["signature"] for r in rows if r["explicit_jobs"] >= 2],
             "markers_in_one_explicit_job": [r["signature"] for r in rows if r["explicit_jobs"] == 1],
             "markers_in_multiple_log_units": [r["signature"] for r in rows if r["observed_in_log_units"] >= 2],
             "note": "Only explicit job groups count as jobs here; archive members and steps can overlap."}
    return rows, scope


def _actions(overview: dict[str, Any], diagnostics: list[dict[str, Any]], units: list[Unit],
             metadata: Optional[dict[str, Any]], archive_omitted: int) -> list[str]:
    actions = []
    if overview["failed_jobs_without_logs"]:
        actions.append("Obtain the saved logs for metadata jobs with failure evidence that have no usable explicitly paired log.")
    if metadata is not None and metadata["failing_steps_without_exact_step_log"]["count"]:
        actions.append("Locate the recorded failing step positions; whole-job logs are not exact step-log pairings.")
    if overview["verdict"] == "metadata_noncompletion_observed":
        actions.append("Separate cancelled, skipped, queued or unfinished job records from completed failures.")
    if overview["verdict"] == "inconclusive":
        actions.append("Check actual job conclusions and completeness of the saved run; printed markers alone cannot establish the job outcome.")
    if metadata is not None and not (metadata["scope"]["pagination_complete"] and metadata["scope"]["single_scope_verified"]):
        actions.append("Confirm all metadata pages and an exact single run/pipeline and attempt were saved.")
    if archive_omitted or overview["partial_log_units"]:
        actions.append("Obtain complete relevant output; selected/partial/overwritten log units can omit evidence.")
    if any(u.report["termination"]["outcome_counts"].get("timeout") for u in units):
        actions.append("Inspect the explicit timeout records and configured job deadlines; do not infer resource exhaustion from an exit code.")
    if any(u.report["termination"]["outcome_counts"].get("cancellation") for u in units):
        actions.append("Check cancellation context in the provider record, independently of process exits.")
    if any(u.report["termination"]["resource_counts"] for u in units):
        actions.append("Inspect explicit resource markers and runner capacity; the records do not establish why a job ended.")
    for row in diagnostics[:3]:
        if row["suggested_check"] not in actions:
            actions.append(row["suggested_check"])
    if not diagnostics:
        actions.append("Read the relevant local step output and test report; no recognized marker is not a clean bill of health.")
    if metadata is not None and metadata["longest_creation_to_start"]["total_available"]:
        actions.append("Check creation-to-start intervals separately from job execution; scheduling/dependencies may contribute.")
    return actions


def _run(specs: list[LogSpec], meta: Optional[Metadata], budget: Budget, *, show_labels: bool = False,
         show_paths: bool = False, preloaded: Optional[list[tuple[LogSpec, LogReadResult]]] = None,
         archive_omitted: int = 0) -> Run:
    groups = {label: i for i, label in enumerate(dict.fromkeys(s.job for s in specs if s.job is not None), 1)}
    units = []
    for slot, spec in enumerate(specs, 1):
        source = preloaded[slot - 1][1] if preloaded is not None else _read_one(spec, budget)
        units.append(_analyze(spec, source, slot, meta, groups, show_labels, show_paths))
    diagnostics, matrix = _diagnostics(units, groups)
    overview, metadata = _meta_overview(meta, units)
    overview.update(log_units=len(units), partial_log_units=sum(bool(u.report["partial_reasons"]) for u in units),
                    matched_marker_lines=sum(u.markers["matched_lines"] for u in units),
                    archive_members_not_selected=archive_omitted)
    actions = _actions(overview, diagnostics, units, metadata, archive_omitted)
    report = {
        "schema_version": 1, "kind": "coverwhy-ci-doctor", "mode": "diagnose", "advisory_only": True,
        "overview": overview, "diagnostic_groups": diagnostics, "log_unit_scope": matrix,
        "metadata": metadata, "logs": [u.report for u in units], "next_checks": actions,
        "limits": _LIMITS, "local_identifiers_included": show_labels or show_paths,
    }
    return Run(units, meta, report)


def diagnose_file(path: str, *, member: Optional[str] = None, tail_bytes: Optional[int] = None,
                  show_paths: bool = False) -> Run:
    budget = Budget()
    if path != "-" and _kind(path)[0] == "zip":
        if tail_bytes is not None:
            raise DoctorError("ZIP inputs cannot be tail windows.")
        preloaded, omitted = _zip_source(path, budget, member, True)
        return _run([s for s, _ in preloaded], None, budget, preloaded=preloaded,
                    archive_omitted=omitted, show_paths=show_paths)
    return _run([LogSpec("unit-1", path, member, tail_bytes)], None, budget, show_paths=show_paths)


def diagnose_manifest(path: str, *, show_labels: bool = False, show_paths: bool = False) -> Run:
    specs, meta = _load_manifest(path)
    return _run(specs, meta, Budget(), show_labels=show_labels, show_paths=show_paths)


def _attempt_relation(a: Optional[Metadata], b: Optional[Metadata]) -> str:
    if a is None or b is None or a.snapshot.kind != b.snapshot.kind or a.context is None or b.context is None:
        return "unverified"
    if a.snapshot.kind == "gitlab":
        return "same_saved_pipeline" if a.context == b.context else "different_saved_pipelines"
    if a.context[0] != b.context[0]:
        return "different_saved_runs"
    if a.context[1] < b.context[1]:
        return "same_saved_run_later_attempt"
    if a.context[1] > b.context[1]:
        return "same_saved_run_earlier_attempt"
    return "same_saved_run_same_attempt"


def _job_relation(a: Optional[job_health.Job], b: Optional[job_health.Job]) -> str:
    if a is None or b is None or a.identity is None or b.identity is None:
        return "caller_pair_identity_unverified"
    if a.identity != b.identity or (a.context is not None and b.context is not None and a.context != b.context):
        return "recorded_identity_conflict"
    return "caller_pair_recorded_identity_agrees"


def _step_evidence(a: Metadata, b: Metadata, x: job_health.Job, y: job_health.Job) -> dict[str, Any]:
    ai = a.step_ids.get(x.ordinal)
    bi = b.step_ids.get(y.ordinal)
    if ai is None or bi is None or x.steps is None or y.steps is None:
        return {"status": "step_details_unavailable"}
    # Step names and numbers can shift between workflow definitions. Only
    # exact name+number pairs with unique names on both sides are comparable.
    left_names = Counter(name for _, name in ai)
    right_names = Counter(name for _, name in bi)
    left = {identity: i for i, identity in enumerate(ai, 1) if left_names[identity[1]] == 1}
    right = {identity: i for i, identity in enumerate(bi, 1) if right_names[identity[1]] == 1}
    matched = set(left) & set(right)
    changes = []
    for identity in sorted(matched, key=lambda key: left[key]):
        before = x.steps[left[identity] - 1]
        after = y.steps[right[identity] - 1]
        if before["state"] != after["state"] or before["state"] in _FAILURE or after["state"] in _FAILURE:
            changes.append({"before_position": before["step"], "after_position": after["step"],
                            "before_state": before["state"], "after_state": after["state"],
                            "before_execution_ms": before["execution_ms"], "after_execution_ms": after["execution_ms"]})
    matched_left = {left[k] for k in matched}
    matched_right = {right[k] for k in matched}
    return {"status": "exact_unique_private_step_identity_only", "matched_steps": len(matched),
            "unmatched_before_steps": len(ai) - len(matched), "unmatched_after_steps": len(bi) - len(matched),
            "before_failure_positions_unmatched": [step["step"] for step in x.steps
                                                    if step["state"] in _FAILURE and step["step"] not in matched_left][:MAX_STEP_CHANGES],
            "after_failure_positions_unmatched": [step["step"] for step in y.steps
                                                   if step["state"] in _FAILURE and step["step"] not in matched_right][:MAX_STEP_CHANGES],
            "observed_failure_or_status_changes": changes[:MAX_STEP_CHANGES], "omitted_changes": max(0, len(changes) - MAX_STEP_CHANGES)}


def _pair_step_relation(a: Optional[Metadata], b: Optional[Metadata], x: LogSpec, y: LogSpec) -> str:
    if x.step is None and y.step is None:
        return "no_explicit_step_pair"
    if x.step is None or y.step is None or a is None or b is None:
        return "step_pair_incomplete"
    first = a.job(x.job); second = b.job(y.job)
    if first is None or second is None:
        return "step_pair_incomplete"
    ai = a.step_ids.get(first.ordinal); bi = b.step_ids.get(second.ordinal)
    if ai is None or bi is None:
        return "step_pair_incomplete"
    akey, bkey = ai[x.step - 1], bi[y.step - 1]
    if akey != bkey or sum(name == akey[1] for _, name in ai) != 1 or sum(name == bkey[1] for _, name in bi) != 1:
        return "recorded_step_identity_conflict_or_ambiguity"
    return "caller_pair_recorded_step_identity_agrees"


def compare_runs(before: Run, after: Run, *, show_labels: bool = False) -> dict[str, Any]:
    a, b = before.metadata, after.metadata
    relation = _attempt_relation(a, b)
    jobs = []
    transitions = Counter({"reported_failure_to_success": 0, "reported_success_to_failure": 0})
    if a is not None and b is not None and a.snapshot.kind == b.snapshot.kind:
        for ordinal, label in enumerate(dict.fromkeys((*a.labels, *b.labels)), 1):
            x, y = a.job(label), b.job(label)
            state = _job_relation(x, y)
            row: dict[str, Any] = {"pair": ordinal, "relation": state,
                                   "before_position": x.ordinal if x else None, "after_position": y.ordinal if y else None,
                                   "before_state": x.state if x else None, "after_state": y.state if y else None}
            if show_labels: row["caller_job_label"] = label
            if x is not None and y is not None and state == "caller_pair_recorded_identity_agrees":
                if x.state in _FAILURE and y.state == "success":
                    transitions["reported_failure_to_success"] += 1
                if x.state == "success" and y.state in _FAILURE:
                    transitions["reported_success_to_failure"] += 1
                row["step_evidence"] = _step_evidence(a, b, x, y)
                row["execution_delta_ms"] = y.execution.ms - x.execution.ms if x.execution is not None and y.execution is not None else None
            jobs.append(row)
    old = {u.spec.label: u for u in before.units}
    new = {u.spec.label: u for u in after.units}
    paired = []
    for ordinal, label in enumerate(dict.fromkeys((*old, *new)), 1):
        xunit, yunit = old.get(label), new.get(label)
        row = {"pair": ordinal, "before_unit": xunit.report["unit"] if xunit else None,
               "after_unit": yunit.report["unit"] if yunit else None}
        if show_labels: row["caller_log_label"] = label
        if xunit is None or yunit is None:
            row["relation"] = "not_supplied_on_both_sides"
        else:
            xspec, yspec = xunit.spec, yunit.spec
            step_relation = _pair_step_relation(a, b, xspec, yspec)
            job_relation = _job_relation(a.job(xspec.job) if a else None, b.job(yspec.job) if b else None)
            if xspec.job != yspec.job or job_relation == "recorded_identity_conflict" or step_relation in (
                "recorded_step_identity_conflict_or_ambiguity", "step_pair_incomplete"
            ):
                row["relation"] = "pairing_conflict_or_incomplete"
            else:
                row["relation"] = "caller_paired_saved_log_units"
                row["marker_comparison"] = classic._change_view(xunit.markers, yunit.markers)
                row["partial"] = bool(xunit.report["partial_reasons"] or yunit.report["partial_reasons"])
                row["termination_counts_before"] = xunit.report["termination"]["outcome_counts"]
                row["termination_counts_after"] = yunit.report["termination"]["outcome_counts"]
            row["job_relation"] = job_relation
            row["step_relation"] = step_relation
        paired.append(row)
    # Agreeing pairs alone would silently drop a job seen in only one run.
    agreed = [row for row in jobs if row["relation"] == "caller_pair_recorded_identity_agrees"]
    matched_before = {row["before_position"] for row in agreed}
    comparison = {"attempt_relation": relation,
                  "paired_log_units": sum(row["relation"] == "caller_paired_saved_log_units" for row in paired),
                  "comparable_metadata_jobs": len(agreed),
                  "unmatched_before_jobs": len(a.snapshot.jobs) - len(agreed) if a is not None else None,
                  "unmatched_before_failure_jobs": sum(
                      _failure_job(job) and job.ordinal not in matched_before for job in a.snapshot.jobs) if a is not None else None,
                  "unmatched_after_jobs": len(b.snapshot.jobs) - len(agreed) if b is not None else None,
                  "unmatched_log_unit_pairs": sum(row["relation"] != "caller_paired_saved_log_units" for row in paired),
                  **transitions, "metadata_job_pairs": jobs, "log_unit_pairs": paired,
                  "note": "Caller labels select pairs; matching provider names/steps are not proof of identical work. Observed statuses or absent markers do not establish a bug fix or flakiness."}
    return {"schema_version": 1, "kind": "coverwhy-ci-doctor", "mode": "compare", "advisory_only": True,
            "before": before.report, "after": after.report, "comparison": comparison,
            "limits": _LIMITS, "local_identifiers_included": show_labels or before.report["local_identifiers_included"] or after.report["local_identifiers_included"]}


def support_report(report: dict[str, Any]) -> dict[str, Any]:
    current = report["after"] if report["mode"] == "compare" else report
    overview = current["overview"]
    comparison = None
    if report["mode"] == "compare":
        comparison = {key: report["comparison"][key] for key in (
            "paired_log_units", "comparable_metadata_jobs", "unmatched_before_jobs",
            "unmatched_before_failure_jobs", "unmatched_after_jobs", "unmatched_log_unit_pairs",
            "reported_failure_to_success", "reported_success_to_failure", "attempt_relation")}
    return {"schema_version": 1, "kind": "coverwhy-ci-doctor-support", "advisory_only": True,
            **{key: overview[key] for key in ("verdict", "metadata_status_counts", "metadata_listed_jobs",
                                              "metadata_failure_jobs", "paired_failure_jobs_with_logs",
                                              "failed_jobs_without_logs", "log_units", "partial_log_units",
                                              "matched_marker_lines")},
            "top_markers": [{key: row[key] for key in ("signature", "matching_lines", "observed_in_log_units", "explicit_jobs")}
                            for row in current["diagnostic_groups"][:TOP]],
            "limits": _LIMITS, "comparison": comparison}


def _first_ref(rows: list[dict[str, Any]]) -> str:
    return ", ".join(f"unit {item['unit']} line {item['line_numbers'][0]}" for item in rows[:3])


def _shown(rows: list[tuple[int, int, str]], total: int, limit: int = 3) -> str:
    """Show (rank, unit, text) rows worst rank first, always counting omissions.

    Within a rank, log units take turns: one repetitive log cannot push out
    another unit's only timeout or out-of-memory record.
    """
    turn: Counter[tuple[int, int]] = Counter()
    order = []
    for rank, unit, item in rows:
        order.append((rank, turn[rank, unit], unit, item))
        turn[rank, unit] += 1
    order.sort(key=lambda row: row[:3])
    text = "; ".join(row[3] for row in order[:limit])
    omitted = total - min(len(rows), limit)
    return text + (f"; {omitted} more record(s) not shown" if omitted else "")


_OUTCOME_ORDER = {"cancellation": 1, "zero_exit": 2, "job_success_marker": 2}
_RETRY_ORDER = {"failure_marker": 0, "success_marker": 2}


def _text(report: dict[str, Any]) -> str:
    current = report["after"] if report["mode"] == "compare" else report
    overview = current["overview"]
    output = ["CI failure explainer (saved evidence, advisory only)",
              "Outcome: " + {
                  "metadata_failure_observed": "saved job metadata records failure or timeout.",
                  "metadata_step_failure_observed": "saved metadata records failing steps.",
                  "metadata_noncompletion_observed": "saved job metadata records non-success/noncompletion states.",
                  "metadata_all_listed_success": "all listed jobs report success; not a CI gate or proof of complete health.",
                  "inconclusive": "actual job outcome cannot be established from the supplied evidence.",
              }[overview["verdict"]],
              f"Inspected {overview['log_units']} log unit(s), {overview['matched_marker_lines']} recognized marker line(s); "
              f"{overview['partial_log_units']} unit(s) partial or without nonblank evidence."]
    if overview["metadata_status_counts"] is not None:
        output.append("Recorded job statuses: " + ", ".join(f"{k} {v}" for k, v in overview["metadata_status_counts"].items() if v))
        output.append(f"Failure-evidence jobs with nonblank paired logs: {overview['paired_failure_jobs_with_logs']}; "
                      f"without usable paired logs: {overview['failed_jobs_without_logs']}.")
    if overview["log_units"] > 1 and any(u["input"]["format"] == "zip" for u in current["logs"]):
        output.append("ZIP members are log units, not necessarily distinct jobs; their output may overlap.")
    if overview["archive_members_not_selected"]:
        output.append(f"Archive members not selected: {overview['archive_members_not_selected']}; scope is not complete.")
    rows = current["diagnostic_groups"]
    if rows:
        output.append("Where to look first (review priority, not root cause):")
        for row in rows[:3]:
            output.append(f"- {row['description']} {row['matching_lines']} matching line(s), "
                          f"{row['explicit_jobs']} explicitly grouped job(s); {_first_ref(row['evidence'])}.")
    else:
        output.append("No recognized marker group; this does not mean the run passed.")
    term = []
    resources = []
    retries = []
    term_total = resource_total = retry_total = adverse = 0
    loc = []
    timing = []
    for unit in current["logs"]:
        number = unit["unit"]
        ending = unit["termination"]
        term_total += sum(ending["outcome_counts"].values())
        adverse += sum(n for kind, n in ending["outcome_counts"].items() if _OUTCOME_ORDER.get(kind, 0) < 2)
        resource_total += sum(ending["resource_counts"].values())
        retry_total += len(ending["retry_sequences"]) + ending["omitted_retry_sequences"]
        for record in ending["outcome_records"]:
            term.append((_OUTCOME_ORDER.get(record["kind"], 0), number,
                         f"unit {number} line {record['line']}: {record['kind']}" +
                         (f" code {record['code']}" if "code" in record else "")))
        for record in ending["resource_records"]:
            resources.append((0, number, f"unit {number} line {record['line']}: {record['kind']}"))
        for record in ending["retry_sequences"]:
            retries.append((_RETRY_ORDER.get(record["final_observed"], 1), number,
                            f"unit {number} line {record['start_line']}: initial {record['initial_observed']}, "
                            f"final {record['final_observed']}"))
        for record in unit["locations"]["diagnostics"][:1]:
            loc.append(f"unit {number} log line {record['log_refs'][0]['location_line']}: "
                       f"{record['description']} source {record['source_id']}:{record['source_line']}")
        for trace in unit["locations"]["tracebacks"][:1]:
            if trace["frames"]:
                frame = trace["frames"][-1]
                loc.append(f"unit {number} log line {frame['log_line']}: traceback frame "
                           f"{frame['source_id']}:{frame['source_line']}")
        if unit["timing"]["observations"]:
            item = unit["timing"]["observations"][0]
            elapsed = item["elapsed_us"]
            seconds = f"{elapsed // 1_000_000}.{elapsed % 1_000_000:06d}".rstrip("0").rstrip(".")
            timing.append(f"unit {number} lines {item['start_line']}-{item['end_line']}: "
                          f"{seconds} s ({item['source']})")
    if any(u["input"]["partial"] for u in current["logs"]):
        output.append("Tail evidence line references are relative to the retained window, not original file lines.")
    if term:
        output.append("Printed outcome evidence (not job verdict): " + _shown(term, term_total) +
                      (f" ({adverse} of {term_total} not zero/success)" if term_total > 3 else "") + ".")
    if resources: output.append("Explicit resource markers: " + _shown(resources, resource_total) + ".")
    if retries: output.append("Printed retry evidence (not a flakiness claim): " + _shown(retries, retry_total) + ".")
    if loc: output.append("Source references (private aliases): " + "; ".join(loc[:3]) + ".")
    if timing: output.append("Recorded interval/producer timing (may overlap): " + "; ".join(timing[:3]) + ".")
    metadata = current["metadata"]
    if metadata is not None:
        failures = metadata["failing_steps"]["rows"]
        if failures:
            output.append("Recorded failing steps: " + "; ".join(f"job position {r['job']}, step position {r['step']} ({r['state']})"
                                                                 for r in failures[:3]) + ".")
        for key, name, measure in (("longest_execution_jobs", "job execution", "execution_ms"),
                                   ("longest_creation_to_start", "creation-to-start", "pre_start_ms")):
            ranked = metadata[key]["rows"]
            if ranked:
                output.append(f"Longest recorded {name}: job position {ranked[0]['job']}, {ranked[0][measure]} ms.")
    if report["mode"] == "compare":
        compared = report["comparison"]
        output.append(f"Explicit comparison: {compared['paired_log_units']} paired log unit(s), "
                      f"{compared['comparable_metadata_jobs']} metadata job pair(s) with agreeing recorded identities; "
                      f"{compared['reported_failure_to_success']} report failure-to-success, "
                      f"{compared['reported_success_to_failure']} success-to-failure. Attempt relation: {compared['attempt_relation']}.")
        gaps = []
        if compared["unmatched_before_jobs"]:
            gaps.append(f"{compared['unmatched_before_jobs']} earlier job(s), "
                        f"{compared['unmatched_before_failure_jobs']} with failure evidence")
        if compared["unmatched_after_jobs"]:
            gaps.append(f"{compared['unmatched_after_jobs']} later job(s)")
        if compared["unmatched_log_unit_pairs"]:
            gaps.append(f"{compared['unmatched_log_unit_pairs']} log unit label(s)")
        if gaps:
            output.append("Unmatched between the two runs (not compared, not evidence of a fix): " + "; ".join(gaps) + ".")
    output.append("Next checks:")
    output.extend("- " + action for action in current["next_checks"][:4])
    output.append("Full positional evidence: --json. Compact private-by-default report: --support.")
    output.append("No cause, job success from log absence, or executed repair is inferred.")
    return "\n".join(output)


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        super().error("invalid arguments; see --help (input values withheld)")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = Parser(description=__doc__.split("\n\n", 1)[0], allow_abbrev=False)
    parser.add_argument("log", nargs="?", help="saved plain, gzip or ZIP log, or - for piped input")
    parser.add_argument("--member", help="exact ZIP member")
    parser.add_argument("--tail-bytes", type=int)
    parser.add_argument("--manifest", help="explicit saved artifact set JSON")
    parser.add_argument("--before", help="prior explicit manifest for comparison")
    parser.add_argument("--local-labels", action="store_true", help="include explicit caller labels in local JSON")
    parser.add_argument("--local-paths", action="store_true", help="include recognized source paths in local JSON")
    fmt = parser.add_mutually_exclusive_group()
    fmt.add_argument("--json", action="store_true")
    fmt.add_argument("--support", action="store_true")
    args = parser.parse_args(argv)
    if bool(args.log) == bool(args.manifest) or args.manifest and (args.member is not None or args.tail_bytes is not None):
        parser.error("choose a log or manifest")
    if args.before and not args.manifest or (args.local_labels or args.local_paths) and not args.json:
        parser.error("comparison needs manifests and private identifiers require local JSON")
    if args.local_labels and not args.manifest:
        parser.error("caller labels require a manifest")
    try:
        if args.manifest:
            if args.before:
                # Combined resource budget across both sides, not a fresh
                # independent budget per comparison input.
                before_specs, before_meta = _load_manifest(args.before)
                after_specs, after_meta = _load_manifest(args.manifest)
                if len(before_specs) + len(after_specs) > MAX_UNITS:
                    raise DoctorError("Comparison accepts at most 16 total log units.")
                budget = Budget()
                before = _run(before_specs, before_meta, budget, show_labels=args.local_labels, show_paths=args.local_paths)
                after = _run(after_specs, after_meta, budget, show_labels=args.local_labels, show_paths=args.local_paths)
                report = compare_runs(before, after, show_labels=args.local_labels)
            else:
                report = diagnose_manifest(args.manifest, show_labels=args.local_labels, show_paths=args.local_paths).report
        else:
            report = diagnose_file(args.log, member=args.member, tail_bytes=args.tail_bytes,
                                   show_paths=args.local_paths).report
        output = json.dumps(support_report(report) if args.support else report, indent=2, ensure_ascii=True,
                            allow_nan=False) if args.json or args.support else _text(report)
        pipe = _stdout_is_pipe()
        try:
            print(output, flush=True)
        except OSError as exc:
            _discard_failed_stdout()
            if not _broken_stdout_error(exc, pipe):
                print("CI doctor: cannot write report output", file=sys.stderr)
                return 2
        return 0
    except (DoctorError, LogInputError, job_health.InputError) as exc:
        print("CI doctor: " + str(exc), file=sys.stderr)
        return 2
    except (OSError, ValueError, TypeError, OverflowError):
        print("CI doctor: selected evidence could not be processed", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
