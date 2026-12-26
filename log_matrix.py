"""Offline triage of explicitly supplied saved CI job logs (advisory only)."""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import stat
import sys
from collections import Counter
from typing import Any, Mapping, NoReturn, Optional, Sequence

from log_classify import MARKERS, classify
from log_compare import compare
from log_input import MAX_BYTES, LogInputError, _read

SCHEMA_VERSION = 1
MAX_FILES = 32                  # Both sides combined for comparisons.
MAX_TOTAL_BYTES = 32 * 1024 * 1024
MAX_TOTAL_LINES = 250_000
MAX_TOP_MARKERS = 5
_WINDOWS_IO = os.name == "nt"
_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", re.ASCII)
_URL = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")
_LIMITS = [
    "Counts describe matching lines, not failed tests or failed jobs.",
    "Repeated output, multiple failures and retries can share a marker family.",
    "A marker not observed in supplied logs is not proof of absence, a fix or a passing job.",
    "Job correspondence and group labels come from the caller; scope and final job outcomes are unverified.",
    "Line references are local to each file. The earliest marker is not necessarily the cause.",
    "Review the report before sharing: even marker counts and line references can be sensitive.",
]


class MatrixInputError(ValueError):
    """Safe user-facing error without an input path or label."""


class _Budget:
    def __init__(self) -> None:
        self.bytes = MAX_TOTAL_BYTES
        self.lines = MAX_TOTAL_LINES


class _BudgetReader(io.BufferedReader):
    """Enforce the aggregate cap during actual reads, not just preflight stat."""

    def __init__(self, fd: int, budget: _Budget) -> None:
        super().__init__(io.FileIO(fd, "rb", closefd=True))
        self.budget = budget

    def readline(self, size: Optional[int] = -1, /) -> bytes:
        # Read at most one extra byte to distinguish exhaustion from EOF.
        # A buffered read may fetch a small additional block internally, but
        # bytes passed to the parser never exceed the aggregate limit.
        allowance = self.budget.bytes + 1
        data = super().readline(allowance if size is None or size < 0 else min(size, allowance))
        if len(data) > self.budget.bytes:
            raise MatrixInputError("combined byte limit reached")
        if data:
            if self.budget.lines == 0:
                raise MatrixInputError("combined line limit reached")
            self.budget.lines -= 1
        self.budget.bytes -= len(data)
        return data


def _valid_label(value: Any) -> bool:
    return isinstance(value, str) and bool(_LABEL.fullmatch(value))


def _validate_maps(
    maps: Sequence[Mapping[str, str]], groups: Mapping[str, str],
) -> list[str]:
    if any(not isinstance(m, Mapping) or not m for m in maps):
        raise MatrixInputError("each input map must contain at least one job")
    if sum(map(len, maps)) > MAX_FILES:
        raise MatrixInputError(f"supply at most {MAX_FILES} files in total")
    order = []
    seen: set[str] = set()
    for m in maps:
        for job, path in m.items():
            if not _valid_label(job):
                raise MatrixInputError("job labels must be 1-64 ASCII letters, digits, dots, underscores or hyphens")
            if (not isinstance(path, str) or not path or path == "-" or _URL.match(path)
                    or path.replace("\\", "/").startswith(("//", "/??/")) or "\0" in path):
                raise MatrixInputError("supply explicit local log paths, not stdin, URLs or network/device namespaces")
            if job not in seen:
                order.append(job)
                seen.add(job)
    if not isinstance(groups, Mapping) or len(groups) > len(seen):
        raise MatrixInputError("supply at most one explicit group per supplied job")
    if any(job not in seen or not _valid_label(group) for job, group in groups.items()):
        raise MatrixInputError("each group must identify a supplied job and use a safe label")
    return order


def _stat(path: str) -> os.stat_result:
    result = os.lstat(path)
    if not stat.S_ISREG(result.st_mode) or getattr(result, "st_file_attributes", 0) & getattr(
        stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0
    ):
        raise MatrixInputError("select a regular file, not a link, directory or device")
    if result.st_size > MAX_BYTES:
        raise MatrixInputError("individual file byte limit exceeded")
    return result


def _manifest(m: Mapping[str, str], slots: Mapping[str, int], side: str) -> dict[str, os.stat_result]:
    result = {}
    ids: set[tuple[int, int]] = set()
    for job, path in m.items():
        try:
            info = _stat(path)
            # Reject the same physical file supplied as two distinct jobs on
            # one side. Separate copies may still contain identical logs.
            identity = (info.st_dev, info.st_ino)
            if identity in ids and info.st_ino != 0:
                raise MatrixInputError("same physical file supplied for more than one job")
            ids.add(identity)
            result[job] = info
        except (OSError, ValueError) as exc:
            message = str(exc) if isinstance(exc, MatrixInputError) else "cannot inspect file"
            raise MatrixInputError(f"{side} job-{slots[job]}: {message}") from None
    return result


def _same_regular_file(a: os.stat_result, b: os.stat_result) -> bool:
    return (stat.S_ISREG(b.st_mode) and not (getattr(b, "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))
            and os.path.samestat(a, b) and a.st_size == b.st_size
            and a.st_nlink == b.st_nlink)


def _stable_file(a: os.stat_result, b: os.stat_result) -> bool:
    return (_same_regular_file(a, b) and a.st_mtime_ns == b.st_mtime_ns
            and a.st_ctime_ns == b.st_ctime_ns)


def _read_job(path: str, expected: os.stat_result, budget: _Budget) -> dict[str, Any]:
    if _WINDOWS_IO:
        # Use the workspace reader's native no-write/no-delete share mode and
        # OPEN_REPARSE_POINT. A fresh Windows file's lstat and fstat timestamps
        # may differ even when both APIs identify the same unchanged file.
        from coverwhy_workspace.safeio import _windows_lock
        fd = _windows_lock(path, False)
    else:
        flags = (os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
                 | getattr(os, "O_NONBLOCK", 0))
        fd = os.open(path, flags)
    with _BudgetReader(fd, budget) as stream:
        opened = os.fstat(stream.fileno())
        if _WINDOWS_IO:
            # Compare identity/size across APIs, but timestamps within each
            # API under the held file handle. Revalidate the named entry as
            # well as the descriptor after reading.
            stable = _same_regular_file(expected, opened) and _stable_file(expected, _stat(path))
        else:
            stable = _stable_file(expected, opened)
        if not stable:
            raise MatrixInputError("file changed while opening")
        # Reuse exactly the PR62 UTF-8, control handling, redaction and
        # per-file limit implementation. Do not duplicate that parser.
        lines = _read(stream)
        if (not _stable_file(opened, os.fstat(stream.fileno()))
                or not _stable_file(expected, _stat(path))):
            raise MatrixInputError("file changed during reading")
    if not lines or not any(line.strip() for line in lines):
        raise MatrixInputError("log contains no nonblank text")
    return classify(lines)


def _read_side(m: Mapping[str, str], manifest: Mapping[str, os.stat_result],
               budget: _Budget, slots: Mapping[str, int], side: str) -> dict[str, dict[str, Any]]:
    result = {}
    for job, path in m.items():
        try:
            result[job] = _read_job(path, manifest[job], budget)
        except (OSError, ValueError) as exc:
            message = str(exc) if isinstance(exc, (LogInputError, MatrixInputError)) else "cannot read file"
            raise MatrixInputError(f"{side} job-{slots[job]}: {message}") from None
    return result


def _safe_clusters(summary: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        dict(signature=row["signature"], category=MARKERS[row["signature"]][0],
             count=row["count"], line_numbers=row["line_numbers"])
        for row in summary["clusters"]
    ]


def _job_slot(n: int) -> str:
    return f"job-{n}"


def _group_slot(n: int) -> str:
    return f"group-{n}"


def _view(jobs: Mapping[str, dict[str, Any]], slots: Mapping[str, int],
          groups: Mapping[str, str], group_slots: Mapping[str, int], show_labels: bool) -> dict[str, Any]:
    rows = []
    families: dict[str, list[dict[str, Any]]] = {}
    categories: dict[str, Counter[str]] = {}
    member_names: dict[str, list[str]] = {}
    for job in sorted(jobs, key=lambda j: slots[j]):
        data = jobs[job]
        slot = _job_slot(slots[job])
        clusters = sorted(_safe_clusters(data), key=lambda c: (-c["count"], c["line_numbers"][0], c["signature"]))
        earliest = min(clusters, default=None, key=lambda c: c["line_numbers"][0])
        row = dict(slot=slot, matched_lines=data["matched_lines"], unmatched_lines=data["unmatched_lines"],
                   uninspected_lines=data["uninspected_lines"], partial=data["limited"],
                   earliest_marker=(None if earliest is None else dict(signature=earliest["signature"],
                                                                       category=earliest["category"],
                                                                       line=earliest["line_numbers"][0])),
                   markers=clusters)
        if job in groups:
            group = _group_slot(group_slots[groups[job]])
            row["group"] = group
            member_names.setdefault(group, []).append(slot)
        if show_labels:
            row["label"] = job
        rows.append(row)
        for cluster in clusters:
            sig, cat = cluster["signature"], cluster["category"]
            families.setdefault(sig, []).append(dict(slot=slot, count=cluster["count"],
                                                     line_numbers=cluster["line_numbers"]))
            categories.setdefault(cat, Counter())[slot] += cluster["count"]

    def _family(sig: str, records: list[dict[str, Any]]) -> dict[str, Any]:
        return dict(signature=sig, category=MARKERS[sig][0], observed_in_jobs=len(records),
                    observed_in_every_supplied_job=len(records) == len(jobs),
                    supplied_jobs=len(jobs), matching_lines=sum(r["count"] for r in records), evidence=records)

    family_rows = sorted((_family(key, records) for key, records in families.items()),
                         key=lambda item: (-item["observed_in_jobs"], -item["matching_lines"], item["signature"]))
    category_rows: list[dict[str, Any]] = sorted([
        dict(category=cat, observed_in_jobs=len(counts), supplied_jobs=len(jobs),
             observed_in_every_supplied_job=len(counts) == len(jobs),
             support="single_job" if len(counts) == 1 else "multiple_jobs",
             matching_lines=sum(counts.values()),
             evidence=[dict(slot=slot, count=n) for slot, n in counts.items()])
        for cat, counts in categories.items()
    ], key=lambda item: (-item["observed_in_jobs"], -item["matching_lines"], item["category"]))

    partial_slots = {r["slot"] for r in rows if r["partial"]}
    group_rows: list[dict[str, Any]] = []
    reverse = {v: k for k, v in group_slots.items()}
    for n in range(1, len(group_slots) + 1):
        group = _group_slot(n)
        members = member_names.get(group, [])
        if members:
            group_row: dict[str, Any] = dict(group=group, job_slots=members, supplied_jobs=len(members),
                                             partial_jobs=sum(s in partial_slots for s in members))
            if show_labels:
                group_row["label"] = reverse[n]
            group_rows.append(group_row)
    def _group_differences(observations: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
        differences = []
        for item in observations:
            observed = {r["slot"] for r in item["evidence"]}
            by_group = [
                dict(group=r["group"], observed_in_jobs=sum(s in observed for s in r["job_slots"]),
                     supplied_jobs=r["supplied_jobs"])
                for r in group_rows
            ]
            # Proportions, not raw counts: 1/2 and 2/4 have equal support.
            # Do not infer prevalence in jobs not supplied or omitted lines.
            if any(r["observed_in_jobs"] * by_group[0]["supplied_jobs"]
                   != by_group[0]["observed_in_jobs"] * r["supplied_jobs"] for r in by_group[1:]):
                differences.append({key: item[key], "groups": by_group})
        return differences
    return dict(
        jobs=rows, supplied_jobs=len(jobs), partial=any(r["partial"] for r in rows),
        common_markers=[r for r in family_rows if r["observed_in_jobs"] >= 2],
        single_job_markers=[r for r in family_rows if r["observed_in_jobs"] == 1],
        top_repeated_markers=sorted([r for r in family_rows if r["matching_lines"] >= 2],
                                    key=lambda r: (-r["matching_lines"], r["signature"]))[:MAX_TOP_MARKERS],
        categories=category_rows, groups=group_rows,
        ungrouped_jobs=sum("group" not in r for r in rows),
        group_observation_differences=_group_differences(family_rows, "signature"),
        category_group_observation_differences=_group_differences(category_rows, "category"),
    )


def _prepare(maps: Sequence[Mapping[str, str]], groups: Optional[Mapping[str, str]],
             show_labels: bool) -> tuple[list[dict[str, dict[str, Any]]], dict[str, int], dict[str, int], Mapping[str, str]]:
    if type(show_labels) is not bool:
        raise MatrixInputError("show_labels must be a boolean")
    selected_groups = groups if groups is not None else {}
    names = _validate_maps(maps, selected_groups)
    slots = {job: i for i, job in enumerate(names, 1)}
    ordered_groups = list(dict.fromkeys(selected_groups[job] for job in names if job in selected_groups))
    group_slots = {group: i for i, group in enumerate(ordered_groups, 1)}
    sides = ["matrix"] if len(maps) == 1 else ["base", "candidate"]
    manifests = [_manifest(m, slots, sides[i]) for i, m in enumerate(maps)]
    if sum(info.st_size for manifest in manifests for info in manifest.values()) > MAX_TOTAL_BYTES:
        raise MatrixInputError("combined byte limit exceeded")
    budget = _Budget()
    logs = [_read_side(m, manifests[i], budget, slots, sides[i]) for i, m in enumerate(maps)]
    return logs, slots, group_slots, selected_groups


def _header(mode: str, show_labels: bool) -> dict[str, Any]:
    return dict(schema_version=SCHEMA_VERSION, mode=mode, advisory_only=True,
                scope_verified=False, labels_included=show_labels, evidence_limits=list(_LIMITS) + (
                    ["Caller chose to include explicit job and group labels. They may contain private information."]
                    if show_labels else []))


def summarize_jobs(jobs: Mapping[str, str], groups: Optional[Mapping[str, str]] = None,
                   *, show_labels: bool = False) -> dict[str, Any]:
    """Summarize a caller-supplied job ID -> local saved log mapping."""
    logs, slots, group_slots, selected_groups = _prepare([jobs], groups, show_labels)
    return dict(_header("summarize", show_labels),
                matrix=_view(logs[0], slots, selected_groups, group_slots, show_labels))


def compare_jobs(base: Mapping[str, str], candidate: Mapping[str, str],
                 groups: Optional[Mapping[str, str]] = None,
                 *, show_labels: bool = False) -> dict[str, Any]:
    """Compare exact job IDs; do not infer matches, job outcomes or missing files."""
    logs, slots, group_slots, selected_groups = _prepare([base, candidate], groups, show_labels)
    left, right = logs
    jobs = []
    for job, n in slots.items():
        row: dict[str, Any] = {"slot": _job_slot(n)}
        if job not in left:
            row["presence"] = "only_in_candidate_map"
        elif job not in right:
            row["presence"] = "only_in_base_map"
        else:
            row["presence"] = "both_supplied"
            result = compare(left[job], right[job])
            old_refs = {c["signature"]: c["line_numbers"] for c in _safe_clusters(left[job])}
            new_refs = {c["signature"]: c["line_numbers"] for c in _safe_clusters(right[job])}
            for item in result["changes"]:
                item["base_line_numbers"] = old_refs.get(item["signature"], [])
                item["candidate_line_numbers"] = new_refs.get(item["signature"], [])
            row["comparison"] = result
        if show_labels:
            row["label"] = job
        jobs.append(row)
    return dict(_header("compare", show_labels), jobs=jobs,
                base=_view(left, slots, selected_groups, group_slots, show_labels),
                candidate=_view(right, slots, selected_groups, group_slots, show_labels),
                job_map_note=("A job missing from one supplied map is unknown, not necessarily deleted, "
                              "skipped, successful or failed."))


class _Parser(argparse.ArgumentParser):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs["allow_abbrev"] = False
        super().__init__(*args, **kwargs)

    def error(self, message: str) -> NoReturn:
        # argparse normally echoes arbitrary invalid values and extra arguments.
        super().error("invalid arguments; see --help (input names withheld)")


def _pairs(items: list[str]) -> dict[str, str]:
    result = {}
    for item in items:
        key, sep, value = item.partition("=")
        if not sep or not key or not value:
            raise MatrixInputError("use NAME=VALUE for each job or group")
        if key in result:
            raise MatrixInputError("duplicate job label in the same map")
        result[key] = value
    return result


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="python -m log_matrix", description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    triage = commands.add_parser("summarize", help="summarize selected jobs")
    triage.add_argument("--job", action="append", required=True, metavar="ID=LOCAL_FILE")
    delta = commands.add_parser("compare", help="compare two selected job maps")
    delta.add_argument("--base-job", action="append", required=True, metavar="ID=LOCAL_FILE")
    delta.add_argument("--candidate-job", action="append", required=True, metavar="ID=LOCAL_FILE")
    for command in (triage, delta):
        command.add_argument("--group", action="append", default=[], metavar="ID=GROUP")
        command.add_argument("--show-labels", action="store_true",
                             help="include explicit ASCII job/group labels; never paths")
        command.add_argument("--json", action="store_true", help="print full structured evidence")
    return parser


def _text(report: dict[str, Any]) -> str:
    rows = ["Advisory CI matrix observations; not a job-status or merge gate."]
    blocks = [("Matrix", report["matrix"])] if report["mode"] == "summarize" else [
        ("Base", report["base"]), ("Candidate", report["candidate"])]
    for name, view in blocks:
        rows.append(f"{name}: {view['supplied_jobs']} supplied job(s)")
        for job in view["jobs"]:
            label = f" ({job['label']})" if "label" in job else ""
            first = job["earliest_marker"]
            detail = f"first {first['signature']} at line {first['line']}" if first else "no recognized markers"
            rows.append(f"- {job['slot']}{label}: {job['matched_lines']} matching lines; {detail}; "
                        f"{job['uninspected_lines']} uninspected lines.")
        for field, label in (("common_markers", "Seen in multiple jobs"),
                             ("single_job_markers", "Seen in one supplied job"),
                             ("top_repeated_markers", "Top repeated markers")):
            records = view[field]
            rows.append(f"{label}: {len(records)}")
            for marker in records[:MAX_TOP_MARKERS]:
                refs = ", ".join(f"{e['slot']} line {e['line_numbers'][0]}" for e in marker["evidence"])
                rows.append(f"  {marker['signature']}: {marker['observed_in_jobs']}/{marker['supplied_jobs']} jobs, "
                            f"{marker['matching_lines']} matching lines ({refs})")
        for category in view["categories"][:MAX_TOP_MARKERS]:
            rows.append(f"  Category {category['category']}: {category['observed_in_jobs']}/"
                        f"{category['supplied_jobs']} jobs, {category['matching_lines']} matching lines")
        for group in view["groups"]:
            label = f" ({group['label']})" if "label" in group else ""
            rows.append(f"{group['group']}{label}: " + ", ".join(group["job_slots"]))
        for diff in view["group_observation_differences"][:MAX_TOP_MARKERS]:
            counts = ", ".join(f"{g['group']}: {g['observed_in_jobs']}/{g['supplied_jobs']} jobs"
                               for g in diff["groups"])
            rows.append(f"  {diff['signature']} observed proportions differ ({counts})")
        if view["partial"]:
            rows.append("Partial observations: some input lines were not inspected.")
        rows.append("Full category, marker, group and line evidence: use --json.")
    if report["mode"] == "compare":
        for job in report["jobs"]:
            if "comparison" not in job:
                rows.append(f"{job['slot']}: {job['presence'].replace('_', ' ')} (unknown on other side)")
            else:
                comp = job["comparison"]
                changed = [c for c in comp["changes"] if c["status"] != "same_count"]
                rows.append(f"{job['slot']}: {len(changed)} observed marker-count differences.")
                for change in changed[:MAX_TOP_MARKERS]:
                    old_ref = ", ".join(map(str, change["base_line_numbers"])) or "none"
                    new_ref = ", ".join(map(str, change["candidate_line_numbers"])) or "none"
                    rows.append(f"  {change['signature']}: {change['base_count']} -> {change['candidate_count']}; "
                                f"base lines: {old_ref}; candidate lines: {new_ref}")
        rows.append(report["job_map_note"])
    rows.extend(report["evidence_limits"])
    return "\n".join(rows)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parser().parse_args(argv)
    try:
        groups = _pairs(args.group)
        report = (summarize_jobs(_pairs(args.job), groups, show_labels=args.show_labels) if args.mode == "summarize"
                  else compare_jobs(_pairs(args.base_job), _pairs(args.candidate_job), groups,
                                    show_labels=args.show_labels))
    except MatrixInputError as exc:
        print(f"log_matrix: {exc}", file=sys.stderr)
        return 2
    try:
        print(json.dumps(report, indent=2, allow_nan=False) if args.json else _text(report))
        sys.stdout.flush()
    except BrokenPipeError:
        with open(os.devnull, "w") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
    return 0


if __name__ == "__main__":
    sys.exit(main())
