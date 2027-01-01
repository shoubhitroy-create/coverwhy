"""Local advisory preview for native JaCoCo group display aliases.

An explicit caller mapping identifies report display hierarchies, not source
roots, CI runs, or provenance. No report is rewritten, and this output is not
a coverage report or policy input.
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from hashlib import sha256
from fractions import Fraction
from pathlib import Path

from coverwhy import MAX_REPORT_BYTES, _decode_json
from coverwhy_evidence_io import EvidenceArgumentParser, emit_stdout, read_selected_bytes
from coverwhy_java_line_profiles import _GROUP, _Reader, _number, _parse_java_line_profile

SCHEMA = "coverwhy-jacoco-group-aliases-preview-v1"
COMPARE_SCHEMA = "coverwhy-jacoco-group-comparison-preview-v1"
MAPPING_SCHEMA = "coverwhy-jacoco-display-alias-map-v1"
MAX_MAPPING_BYTES = 64 * 1024
MAX_GROUPS = 256
MAX_DEPTH = 32


def _mapping(data: bytes) -> dict[tuple[str, ...], tuple[str, ...]]:
    if not isinstance(data, bytes) or len(data) > MAX_MAPPING_BYTES:
        raise ValueError("invalid display alias mapping size")
    raw = _decode_json(data.decode("utf-8"))
    if (type(raw) is not dict or set(raw) != {"schema", "groups"}
            or raw["schema"] != MAPPING_SCHEMA or type(raw["groups"]) is not list
            or not 1 <= len(raw["groups"]) <= MAX_GROUPS):
        raise ValueError("expected explicit JaCoCo display alias mapping")
    by_label = {}
    reserved = set()
    for entry in raw["groups"]:
        if type(entry) is not dict or set(entry) != {"display", "alias"}:
            raise ValueError("each mapping needs display and alias hierarchies")
        display, alias = entry["display"], entry["alias"]
        if (type(display) is not list or type(alias) is not list
                or not 1 <= len(display) == len(alias) <= MAX_DEPTH
                or not all(type(x) is str and 0 < len(x) <= 128 and x.isprintable()
                           and x == x.strip() for x in display)
                or not all(type(x) is str and _GROUP.fullmatch(x) for x in alias)):
            raise ValueError("expected a display hierarchy and portable alias hierarchy")
        display, alias = tuple(display), tuple(alias)
        portable_identity = tuple(part.casefold() for part in alias)
        if display in by_label or portable_identity in reserved:
            raise ValueError("display and alias hierarchies must be unique")
        by_label[display] = alias
        reserved.add(portable_identity)
    for display, alias in by_label.items():
        if len(display) > 1 and by_label.get(display[:-1]) != alias[:-1]:
            raise ValueError("each alias hierarchy must preserve its mapped parent")
    return by_label


@dataclass
class _MethodFrame:
    kind: str
    summary: tuple[int, int] | None = None
    rows: tuple[int, int] = (0, 0)
    complete: bool = True
    seen: bool = False


_METHOD_PARENTS = {
    "report": (None,), "group": ("report", "group"), "package": ("group",),
    "class": ("package",), "method": ("class",),
}


class _AliasReader(_Reader):
    def __init__(self, aliases, *, include_execution_metrics=False):
        super().__init__("jacoco", grouped_paths=True)
        self.aliases = aliases
        self.display_stack: tuple[str, ...] = ()
        self.used = set()
        self.include_execution_metrics = include_execution_metrics
        self.method_stack: list[_MethodFrame] = []
        self.group_methods: dict[tuple[str, ...], dict] = {}
        self.report_methods = _unavailable()

    def _method_start(self, name, attrs, parent):
        if name in _METHOD_PARENTS:
            self.method_stack.append(_MethodFrame(
                name, complete=parent in _METHOD_PARENTS[name]))
        elif (name == "counter" and parent in _METHOD_PARENTS
              and attrs.get("type") == "METHOD"):
            frame = self.method_stack[-1]
            if frame.kind != parent or frame.seen:
                frame.complete = False
                return
            frame.seen = True
            try:
                covered = _number(attrs.get("covered"))
                missed = _number(attrs.get("missed"))
            except ValueError:
                frame.complete = False
                return
            frame.summary = covered, covered + missed

    def _method_end(self, name):
        if name not in _METHOD_PARENTS:
            return
        frame = self.method_stack.pop()
        if name == "method":
            # A native method element represents one method, not an
            # instruction count or a source-line projection.
            valid = (frame.complete and frame.summary is not None
                     and frame.summary[1] == 1)
            counts = frame.summary if valid else (0, 0)
        else:
            counts = frame.rows
            valid = frame.complete and frame.summary == counts
        if self.method_stack:
            parent = self.method_stack[-1]
            parent.rows = (parent.rows[0] + counts[0],
                           parent.rows[1] + counts[1])
            parent.complete = parent.complete and valid
        # Keep method evidence at native declared group/report scope. Do
        # not invent per-source method counts from source line instructions.
        if name == "group":
            self.group_methods[self.groups] = (
                _totals(*counts) if valid else _unavailable())
        elif name == "report":
            self.report_methods = _totals(*counts) if valid else _unavailable()

    def jacoco(self, name, attrs, parent):
        if name == "group":
            display = self.display_stack + (attrs.get("name"),)
            alias = self.aliases.get(display)
            if alias is None or display in self.used:
                self.fail("group display hierarchy lacks a unique explicit alias")
            if alias[:-1] != self.groups:
                self.fail("inconsistent explicit alias parent hierarchy")
            self.display_stack = display
            self.used.add(display)
            # Feed only the explicitly supplied portable logical label into
            # the existing group counter and path grammar. Raw display names
            # are never joined to a source path; the XML remains unchanged.
            attrs = {**attrs, "name": alias[-1]}
        super().jacoco(name, attrs, parent)
        if self.include_execution_metrics:
            self._method_start(name, attrs, parent)

    def end(self, name):
        if self.include_execution_metrics:
            self._method_end(name)
        super().end(name)
        if name == "group":
            self.display_stack = self.display_stack[:-1]


def _totals(covered, measured):
    return {"covered": covered, "measured": measured,
            "status": "observed" if measured else "not_applicable"}


def _unavailable():
    return {"covered": None, "measured": None, "status": "unavailable"}


def analyze(data: bytes, mapping_data: bytes, *, include_execution_metrics: bool = False) -> dict:
    """Project intact native report aggregate counts using declared aliases."""
    aliases = _mapping(mapping_data)
    if not isinstance(data, bytes):
        raise ValueError("expected native JaCoCo report bytes")
    reader = _AliasReader(aliases, include_execution_metrics=include_execution_metrics)
    result = _parse_java_line_profile(data, "jacoco", grouped_paths=True, reader=reader)
    if reader.used != set(aliases):
        raise ValueError("mapping contains a group hierarchy absent from the report")
    if (result.profile.notes or result.profile.incomplete or result.uncertain
            or not result.instruction_scope_complete
            or not result.grouped_branch_scope_complete or result.branch_incomplete):
        raise ValueError("native line, branch or group coverage counters are incomplete")
    mapping_rows = [{"display": list(display), "alias": list(alias)}
                    for display, alias in sorted(aliases.items())]
    canonical = json.dumps({"schema": MAPPING_SCHEMA, "groups": mapping_rows},
                           ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")
    files = []
    group_counts = {alias: [0, 0, 0, 0, 0, 0] for alias in aliases.values()}
    lines_covered = lines_measured = branches_covered = branches_measured = 0
    instructions_covered = instructions_measured = 0
    for logical, (covered, measured) in sorted(result.profile.files.items()):
        group, source = logical.removeprefix("@group/").split("/@source/", 1)
        branch = result.branches[logical]
        bc, bm = sum(c for c, _ in branch.values()), sum(c+m for c,m in branch.values())
        parts = group.split("/")
        row = {"group_alias": parts, "source_label": source,
               "lines": _totals(covered, measured), "branches": _totals(bc, bm)}
        instructions = result.detail[logical]
        ic = sum(c for c, _ in instructions.values())
        im = sum(c+m for c,m in instructions.values())
        if include_execution_metrics:
            row["instructions"] = _totals(ic, im)
        files.append(row)
        for depth in range(1, len(parts) + 1):
            subtotal = group_counts[tuple(parts[:depth])]
            for index, count in enumerate((covered, measured, bc, bm, ic, im)):
                subtotal[index] += count
        lines_covered += covered
        lines_measured += measured
        branches_covered += bc
        branches_measured += bm
        instructions_covered += ic
        instructions_measured += im
    groups = []
    for row in mapping_rows:
        alias = tuple(row["alias"])
        c, m, bc, bm, ic, im = group_counts[alias]
        group_row = {**row, "lines": _totals(c, m), "branches": _totals(bc, bm)}
        if include_execution_metrics:
            group_row["instructions"] = _totals(ic, im)
            group_row["methods"] = reader.group_methods[alias]
        groups.append(group_row)
    totals = {"lines": _totals(lines_covered, lines_measured),
              "branches": _totals(branches_covered, branches_measured)}
    if include_execution_metrics:
        totals["instructions"] = _totals(instructions_covered, instructions_measured)
        totals["methods"] = reader.report_methods
    return {"schema": SCHEMA, "advisory_only": True, "policy_evaluated": False,
            "report_sha256": sha256(data).hexdigest(),
            "mapping_sha256": sha256(canonical).hexdigest(),
            "mapping_provenance": "caller_declared_exact_display_hierarchies",
            "source_root_verified": False, "execution_isolation_verified": False,
            "groups": groups, "files": files,
            "totals": totals}


_METRICS = ("lines", "branches", "instructions", "methods")


def _scope(report, alias=()):
    groups = {tuple(row["alias"]) for row in report["groups"]
              if tuple(row["alias"][:len(alias)]) == alias}
    files = {(tuple(row["group_alias"]), row["source_label"]) for row in report["files"]
             if tuple(row["group_alias"][:len(alias)]) == alias}
    return groups, files


def _scope_difference(base, head, alias=()):
    bg, bf = _scope(base, alias)
    hg, hf = _scope(head, alias)
    return {"status": ("same_declared_members" if bg == hg and bf == hf
                       else "changed_declared_members"),
            "base_group_count": len(bg), "head_group_count": len(hg),
            "base_only_group_count": len(bg - hg), "head_only_group_count": len(hg - bg),
            "base_file_count": len(bf), "head_file_count": len(hf),
            "base_only_file_count": len(bf - hf), "head_only_file_count": len(hf - bf)}


def _metric_change(base, head, scope):
    row = {"before": base, "after": head, "covered_change": None,
           "measured_change": None, "denominator_changed": None,
           "percentage_point_change": None}
    if base is None or head is None:
        return {**row, "status": "base_only" if head is None else "head_only"}
    if "unavailable" in (base["status"], head["status"]):
        return {**row, "status": "unavailable"}
    # Native counts are independently observed. Count changes may be
    # useful even across different selected members, but no percentage
    # comparison is asserted when the selected group/file scope differs.
    row["covered_change"] = head["covered"] - base["covered"]
    row["measured_change"] = head["measured"] - base["measured"]
    row["denominator_changed"] = bool(row["measured_change"])
    if scope != "same_declared_members":
        return {**row, "status": "scope_changed"}
    if "not_applicable" in (base["status"], head["status"]):
        return {**row, "status": "not_applicable"}
    delta = 100 * (Fraction(head["covered"], head["measured"])
                   - Fraction(base["covered"], base["measured"]))
    row["percentage_point_change"] = {"numerator": delta.numerator, "denominator": delta.denominator}
    return {**row, "status": "denominator_changed" if row["denominator_changed"] else "observed"}


def compare(base_data: bytes, base_mapping: bytes, head_data: bytes, head_mapping: bytes) -> dict:
    """Compare the declared logical group labels in two independent reports."""
    base = analyze(base_data, base_mapping, include_execution_metrics=True)
    head = analyze(head_data, head_mapping, include_execution_metrics=True)
    bg = {tuple(row["alias"]): row for row in base["groups"]}
    hg = {tuple(row["alias"]): row for row in head["groups"]}
    rows = []
    for alias in sorted(bg.keys() | hg.keys()):
        before, after = bg.get(alias), hg.get(alias)
        presence = "both" if before is not None and after is not None else (
            "base_only" if before is not None else "head_only")
        scope = _scope_difference(base, head, alias)
        rows.append({"alias": list(alias), "presence": presence,
                     "base_display": None if before is None else before["display"],
                     "head_display": None if after is None else after["display"],
                     "scope": scope,
                     "metrics": {metric: _metric_change(
                         before[metric] if before is not None else None,
                         after[metric] if after is not None else None,
                         scope["status"]) for metric in _METRICS}})
    scope = _scope_difference(base, head)
    return {"schema": COMPARE_SCHEMA, "advisory_only": True,
            "policy_evaluated": False, "source_root_verified": False,
            "execution_isolation_verified": False, "scope_identity_verified": False,
            "mapping_provenance": "caller_declared_exact_display_hierarchies",
            "baseline": {k: base[k] for k in ("report_sha256", "mapping_sha256")},
            "candidate": {k: head[k] for k in ("report_sha256", "mapping_sha256")},
            "base_only_groups": [list(alias) for alias in sorted(bg.keys() - hg.keys())],
            "head_only_groups": [list(alias) for alias in sorted(hg.keys() - bg.keys())],
            "groups": rows, "scope": scope,
            "totals": {metric: _metric_change(base["totals"][metric], head["totals"][metric],
                                             scope["status"]) for metric in _METRICS},
            "limits": [
                "Matching aliases and reported source labels are caller assertions, not verified source identity.",
                "Root and group metrics describe independent declared report counts; percentage changes are withheld for changed group/file membership.",
                "Changed denominators are explicitly reported, not evidence of improvement or a fixed measurement population.",
                "No policy gate, report provenance, source mapping or module-isolated execution is established.",
            ]}


def main(argv=None):
    parser = EvidenceArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="saved native grouped JaCoCo XML")
    parser.add_argument("mapping", type=Path, help="explicit saved display alias mapping JSON")
    parser.add_argument("--execution-metrics", action="store_true",
                        help="also show native instruction and method coverage (method counts are group/root only)")
    parser.add_argument("--baseline-report", type=Path, help="saved baseline grouped JaCoCo XML")
    parser.add_argument("--baseline-mapping", type=Path, help="explicit baseline display aliases")
    args = parser.parse_args(argv)
    if (args.baseline_report is None) != (args.baseline_mapping is None):
        parser.error("provide both --baseline-report and --baseline-mapping for comparison")
    try:
        report = read_selected_bytes(args.report, MAX_REPORT_BYTES)
        mapping = read_selected_bytes(args.mapping, MAX_MAPPING_BYTES)
        if args.baseline_report is not None:
            result = compare(read_selected_bytes(args.baseline_report, MAX_REPORT_BYTES),
                             read_selected_bytes(args.baseline_mapping, MAX_MAPPING_BYTES),
                             report, mapping)
        else:
            result = analyze(report, mapping, include_execution_metrics=args.execution_metrics)
        return emit_stdout(json.dumps(result, ensure_ascii=True, sort_keys=True))
    except (ValueError, OSError, UnicodeError):
        print("Unable to interpret the complete grouped report and explicit display alias mapping.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
