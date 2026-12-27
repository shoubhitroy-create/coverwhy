"""Source-aware explicit changed-branch outcome evidence, independent of lines.

No aggregate counts are merged across reports. LCOV uses distinct BRDA
identities; JaCoCo uses native per-sourcefile mb/cb; OpenClover uses the two
recorded outcomes of each condition record. These producer-specific metrics
are not interchangeable, and do not imply statement or line coverage.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
import re
from typing import Any, Optional

from coverwhy import MAX_REPORT_BYTES, Profile, _percent_text, parse_threshold
from coverwhy_line_diff import _checked_source, _path, _relative, _report_paths
from coverwhy_java_line_profiles import parse_java_line_profile
from coverwhy_cobertura_branch import parse_cobertura_branch_lines
from coverwhy_python_branch import parse_python_branch_lines
from lcov import parse_lcov_lines, _is_number, _line_number
from pydiff import parse_git_diff

_BLOCK = re.compile(r"(e?)([0-9]{1,100})")


@dataclass
class BranchProfile:
    profile: Profile
    measured_lines: dict[str, dict[int, bool]]
    branches: dict[str, dict[int, tuple[int, int]]]
    uncertain: frozenset[str]
    metric: str
    coordinates: Optional[dict[str, dict[int, bool]]] = None
    identities: Optional[dict[str, dict[tuple[int, str, str], bool]]] = None
    identity_scope: Optional[dict[str, Any]] = None


def _canonical_branch_id(value: str) -> str:
    if not value or not value.isprintable() or len(value) > 4096:
        raise ValueError("unsupported LCOV branch identifier")
    return str(int(value)) if _is_number(value) else value


def parse_lcov_branch_profile(data: str | bytes, *, retain_identities: bool = False) -> BranchProfile:
    """Read validated LCOV line maps and a complete branch section if available."""
    if isinstance(data, bytes):
        data = data.decode("utf-8-sig")
    profile, lines, uncertain_lines = parse_lcov_lines(data)
    branches: dict[str, dict[int, tuple[int, int]]] = {}
    uncertain = set(uncertain_lines)
    current: Optional[str] = None
    summary: dict[str, int] = {}
    seen: set[tuple[int, str, str]] = set()
    records: dict[int, tuple[int, int]] = {}
    all_ids: dict[str, dict[tuple[int, str, str], bool]] = {}
    ids: dict[tuple[int, str, str], bool] = {}
    checksums: dict[str, dict[int, str]] = {}
    versions: dict[str, str] = {}
    for raw in data.lstrip("\ufeff").split("\n"):
        line = raw.rstrip("\r")
        if line.startswith("SF:"):
            current = line[3:]
            if current in branches:
                # Even disjoint ids from separate sections may refer to different
                # runs or versions. Do not combine branch evidence by OR.
                uncertain.add(current)
            summary, seen, records = {}, set(), {}
            if retain_identities:
                ids = {}
                all_ids[current] = ids
                checksums[current] = {}
        elif line.startswith("BRDA:"):
            if current is None:
                raise ValueError("branch record outside LCOV source section")
            fields = line[5:].rstrip(" \t").split(",")
            if len(fields) < 4:
                raise ValueError("malformed LCOV branch record")
            nr = _line_number(fields[0])
            block = _BLOCK.fullmatch(fields[1])
            taken = fields[-1]
            if nr is None or block is None or (taken != "-" and not _is_number(taken)):
                raise ValueError("invalid LCOV branch number, block, or hits")
            branch_id = _canonical_branch_id(",".join(fields[2:-1]))
            key = (nr, block[1] + str(int(block[2])), branch_id)
            if key in seen:
                raise ValueError("duplicate LCOV branch identity")
            seen.add(key)
            covered = taken != "-" and int(taken) > 0
            if retain_identities:
                ids[key] = covered
            c, m = records.get(nr, (0, 0))
            records[nr] = (c + int(covered), m + int(not covered))
        elif retain_identities and current is not None and line.startswith("DA:"):
            fields = line[3:].rstrip(" \t").split(",")
            if len(fields) == 3:
                nr = int(fields[0])
                checksums[current][nr] = fields[2]
        elif retain_identities and current is not None and line.startswith("VER:"):
            if current in versions:
                raise ValueError("duplicate LCOV source version")
            versions[current] = line[4:]
        elif line.startswith(("BRF:", "BRH:")):
            if current is None:
                raise ValueError("branch summary outside LCOV source section")
            tag, value = line.split(":", 1)
            value = value.rstrip(" \t")
            if tag in summary or not _is_number(value):
                raise ValueError("invalid or duplicate LCOV branch summary")
            summary[tag] = int(value)
        elif line.rstrip(" \t") == "end_of_record":
            assert current is not None  # already validated by line adapter
            covered_total = sum(c for c, _ in records.values())
            total = sum(c + m for c, m in records.values())
            if summary != {"BRF": total, "BRH": covered_total}:
                uncertain.add(current)
            if any(c and lines[current].get(nr) is False for nr, (c, _) in records.items()):
                # A branch may be recorded at a coordinate without a DA row. A
                # covered branch at a DA explicitly recorded as missed contradicts it.
                uncertain.add(current)
            branches[current] = records
            current = None
    return BranchProfile(profile, lines, branches, frozenset(uncertain),
                         "lcov_distinct_branch_outcomes",
                         identities=all_ids if retain_identities else None,
                         identity_scope={"checksums": checksums, "versions": versions} if retain_identities else None)


def _adapter(data: bytes | str, fmt: str, project_prefix: Optional[str],
             report_root: Optional[str], normalize_separators: bool) -> BranchProfile:
    if fmt == "coverage-py":
        if project_prefix is not None:
            raise ValueError("coverage.py uses report root mapping, not a project prefix")
        profile, lines, branches, uncertain, coordinates = parse_python_branch_lines(data)
        return BranchProfile(profile, lines, branches, uncertain, "coverage_py_distinct_branch_arcs", coordinates)
    if fmt == "lcov":
        if project_prefix is not None:
            raise ValueError("LCOV uses report root mapping, not a project prefix")
        return parse_lcov_branch_profile(data)
    if fmt == "cobertura":
        if project_prefix is not None:
            raise ValueError("Cobertura uses report root mapping, not a project prefix")
        profile, lines, branches, uncertain = parse_cobertura_branch_lines(data)
        return BranchProfile(profile, lines, branches, uncertain, "cobertura_condition_outcome_aggregates")
    if fmt not in ("jacoco", "clover"):
        raise ValueError("explicit branch metrics require coverage.py JSON, LCOV, Cobertura, JaCoCo or OpenClover")
    parsed = parse_java_line_profile(data, fmt)
    profile = parsed.profile
    uncertain = parsed.uncertain | parsed.branch_incomplete
    lines, branches = parsed.lines, parsed.branches
    if fmt == "jacoco":
        if project_prefix is None or report_root is not None:
            raise ValueError("JaCoCo requires an explicit project prefix, not a report root")
        prefix = (_relative(_path(project_prefix, normalize_separators)) + "/") if project_prefix else ""
        lines = {prefix + path: values for path, values in lines.items()}
        branches = {prefix + path: values for path, values in branches.items()}
        uncertain = frozenset(prefix + path for path in uncertain)
        profile = profile._replace(incomplete=tuple((prefix + path, reason) for path, reason in profile.incomplete))
    elif project_prefix is not None:
        raise ValueError("Clover uses report root mapping, not a project prefix")
    metric = "jacoco_bytecode_branch_outcomes" if fmt == "jacoco" else "clover_condition_outcomes"
    return BranchProfile(profile, lines, branches, frozenset(uncertain), metric)


def compare_changed_branches(data: bytes | str, fmt: str, diff_text: str, *,
                             source_root: Optional[Path] = None,
                             report_root: Optional[str] = None,
                             project_prefix: Optional[str] = None,
                             normalize_separators: bool = False,
                             diff_include: Optional[tuple[str, ...]] = None,
                             diff_exclude: tuple[str, ...] = ()) -> dict[str, Any]:
    """Count only explicitly recorded branch outcomes on changed candidate lines."""
    parsed = _adapter(data, fmt, project_prefix, report_root, normalize_separators)
    return _compare_branch_profile(parsed, fmt, diff_text, source_root=source_root,
                                   report_root=report_root, normalize_separators=normalize_separators,
                                   diff_include=diff_include, diff_exclude=diff_exclude)


def _compare_branch_profile(parsed: BranchProfile, fmt: str, diff_text: str, *,
                            source_root: Optional[Path] = None,
                            report_root: Optional[str] = None,
                            normalize_separators: bool = False,
                            diff_include: Optional[tuple[str, ...]] = None,
                            diff_exclude: tuple[str, ...] = ()) -> dict[str, Any]:
    if type(normalize_separators) is not bool:
        raise ValueError("normalize_separators must be boolean")
    if not isinstance(diff_text, str) or len(diff_text) > MAX_REPORT_BYTES or len(diff_text.encode("utf-8")) > MAX_REPORT_BYTES:
        raise ValueError("invalid or oversized Git diff")
    profile = parsed.profile
    incomplete = parsed.uncertain | frozenset(path for path, _ in profile.incomplete)
    lines, withheld = _report_paths(parsed.measured_lines, incomplete, report_root, normalize_separators)
    branches, branch_withheld = _report_paths(parsed.branches, incomplete, report_root, normalize_separators)
    withheld |= branch_withheld
    coordinates_by_path, _ = _report_paths(parsed.coordinates or {}, incomplete, report_root, normalize_separators)
    counts = dict(covered=0, missed=0, branchless_lines=0, unmeasured_lines=0, unknown_lines=0, opaque_files=0)
    rows = []
    seen_targets = set()
    source_verified = source_root is not None
    if diff_include is not None or diff_exclude:
        from coverwhy_diff_scope import select_patch
        entries = list(select_patch(diff_text, include=diff_include or (), exclude=diff_exclude,
                                    normalize_separators=normalize_separators).entries)
    else:
        entries = parse_git_diff(diff_text)
    for entry in entries:
        raw_path = entry.new_path if entry.new_path is not None else entry.old_path
        assert raw_path is not None
        path = _relative(_path(raw_path, normalize_separators))
        if entry.new_path is not None:
            if path in seen_targets:
                raise ValueError("duplicate normalized diff target")
            seen_targets.add(path)
        added = sorted({number for hunk in entry.hunks for number, _ in hunk.added_lines})
        row: dict[str, Any] = dict(path=path, status="no_changed_lines", branches=[], branchless=[],
                                  unmeasured=[], unknown=[], reason=None)
        if entry.new_path is None:
            pass
        elif entry.is_binary or entry.status == "copied":
            row.update(status="opaque", unknown=added, reason="binary or copy has no complete candidate identity evidence")
            counts["opaque_files"] += 1
            source_verified = False
        elif added:
            known = lines.get(path)
            outcomes = branches.get(path)
            # Check all branch coordinates, not merely those on instrumented line records.
            coordinates = dict(known or {})
            coordinates.update(coordinates_by_path.get(path, {}))
            coordinates.update({nr: True for nr in outcomes or {}})
            if source_root is None or not _checked_source(Path(source_root), path, entry, coordinates):
                source_verified = False
            if known is None or outcomes is None or path in withheld:
                row.update(status="unknown", unknown=added, reason="missing or incomplete branch evidence or source identity")
            else:
                row["status"] = "observed"
                for nr in added:
                    if nr in outcomes:
                        covered, missed = outcomes[nr]
                        row["branches"].append(dict(line=nr, covered=covered, missed=missed))
                        counts["covered"] += covered
                        counts["missed"] += missed
                    elif nr in known:
                        row["branchless"].append(nr)
                    else:
                        row["unmeasured"].append(nr)
        for repeated, category in (("branchless", "branchless_lines"),
                                   ("unmeasured", "unmeasured_lines"), ("unknown", "unknown_lines")):
            counts[category] += len(row[repeated])
        rows.append(row)
    total = counts["covered"] + counts["missed"]
    if counts["unknown_lines"] or counts["unmeasured_lines"] or counts["opaque_files"] or profile.notes or profile.incomplete:
        status = "inconclusive"
    elif not total:
        status = "no_measured_changed_branches"
    elif not source_verified:
        status = "inconclusive"
    else:
        status = "complete"
    observed_percent = _percent_text(100 * counts["covered"] / total, counts["covered"] in (0, total)) if total else None
    limits = ["Only explicit recorded outcomes on changed candidate lines contribute.",
              "A branchless line is distinct from missing branch or line evidence.",
              "No aggregate branch OR, report provenance, line, or cross-producer equivalence is asserted."]
    if fmt == "coverage-py":
        limits.append("coverage.py branch arcs describe producer-recorded source transitions, including negative exit destinations.")
    if fmt == "cobertura":
        limits.append("Cobertura condition-coverage fractions are per-line aggregates, not unique outcome identities.")
    return dict(format=fmt, metric=parsed.metric, status=status, counts=counts, files=rows,
                coverage_percent=observed_percent if status == "complete" else None,
                observed_coverage_percent=observed_percent,
                source_verified=source_verified, report_note_count=len(profile.notes),
                report_incomplete_count=len(profile.incomplete),
                limits=limits)


def evaluate_changed_branch_threshold(report: dict[str, Any], minimum: str) -> str:
    """Exact rational gate; empty, incomplete or unverified evidence is never a pass."""
    threshold = parse_threshold(minimum, name="minimum changed branch coverage", maximum=100)
    counts = report.get("counts", {})
    keys = ("covered", "missed", "branchless_lines", "unknown_lines", "unmeasured_lines", "opaque_files")
    if any(type(counts.get(k)) is not int or counts[k] < 0 for k in keys):
        raise ValueError("invalid branch evidence counts")
    total = counts["covered"] + counts["missed"]
    if (report.get("status") != "complete" or report.get("source_verified") is not True or not total
            or counts["unknown_lines"] or counts["unmeasured_lines"] or counts["opaque_files"]
            or report.get("report_note_count") != 0 or report.get("report_incomplete_count") != 0):
        return "inconclusive"
    return "passed" if Fraction(100 * counts["covered"], total) >= threshold else "failed"
