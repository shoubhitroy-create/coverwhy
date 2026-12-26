"""Offline type-checker debt comparison from two explicitly saved reports.

Reuses the frozen coverwhy_quality lexical matching engine for ERROR-level
observations. Adds producer-specific completion, type-information and category
evidence. No checker is executed, source file opened or configuration inferred.
"""
from __future__ import annotations

import argparse
import collections
import dataclasses
import json
import os
import re
import stat
import sys
from typing import Any, NoReturn, Optional

import coverwhy_quality as quality

MAX_BYTES = quality.MAX_BYTES
MAX_RECORDS = quality.MAX_FINDINGS
MAX_LINE_BYTES = 65_536
MAX_TRANSITIONS = 1_000
MAX_PYRIGHT_STRUCTURAL_TOKENS = 600_000
NOTE = (
    "Debt means type-checker error records printed in these reports, not all type errors "
    "or type coverage. Untyped code, missing stubs, failed execution, different checker "
    "settings and omitted files can hide errors. Reported exit codes are supplied by the "
    "user; they are not independently verified. Paths and coordinates are lexical. "
    "Only-in-candidate is not proof of a newly introduced defect."
)
CATEGORIES = (
    "type_constraint", "annotation_or_unknown_type", "missing_type_information",
    "name_or_flow", "syntax_or_check_blocker", "other_reported_diagnostic",
)
_MYPY_CODES = {
    "type_constraint": {
        "assignment", "arg-type", "return-value", "return", "call-arg", "call-overload",
        "operator", "index", "override", "union-attr", "attr-defined", "type-var",
        "valid-type", "type-arg", "list-item", "dict-item", "typeddict-item", "typeddict-unknown-key",
        "redundant-cast", "str-format", "str-bytes-safe", "comparison-overlap", "literal-required",
    },
    "annotation_or_unknown_type": {
        "no-untyped-def", "no-untyped-call", "untyped-decorator", "no-any-return",
        "no-any-unimported", "explicit-any", "no-untyped-decorators", "var-annotated",
    },
    "missing_type_information": {"import", "import-not-found", "import-untyped"},
    "name_or_flow": {
        "name-defined", "used-before-def", "possibly-undefined", "unreachable", "has-type",
    },
    "syntax_or_check_blocker": {"syntax"},
}
_PYRIGHT_CODES = {
    "type_constraint": {
        "reportAssignmentType", "reportArgumentType", "reportReturnType", "reportCallIssue",
        "reportOperatorIssue", "reportAttributeAccessIssue", "reportIndexIssue",
        "reportGeneralTypeIssues", "reportIncompatibleMethodOverride",
        "reportIncompatibleVariableOverride", "reportInvalidTypeForm",
    },
    "annotation_or_unknown_type": {
        "reportUnknownParameterType", "reportUnknownArgumentType", "reportUnknownVariableType",
        "reportUnknownMemberType", "reportUnknownLambdaType", "reportMissingParameterType",
        "reportMissingTypeArgument", "reportUntypedBaseClass", "reportUntypedClassDecorator",
        "reportUntypedFunctionDecorator", "reportUntypedNamedTuple",
    },
    "missing_type_information": {
        "reportMissingImports", "reportMissingModuleSource", "reportMissingTypeStubs",
    },
    "name_or_flow": {
        "reportUndefinedVariable", "reportPossiblyUnboundVariable", "reportUnboundVariable",
        "reportUnreachable",
    },
}


class TypeReportError(quality.QualityError):
    """Curated error, not raw tool content."""


@dataclasses.dataclass(frozen=True)
class TypeReport:
    inventory: quality.Report
    exit_code: Optional[int]
    files_analyzed: Optional[int] = None
    column_basis: str = "producer_native"
    source_format: str = "mypy"
    metadata_notes: tuple[str, ...] = ()

    @property
    def errors(self) -> tuple[quality.Finding, ...]:
        return tuple(f for f in self.inventory.findings if f.level == "error")


def _category(fmt: str, rule: Optional[str], level: str) -> str:
    codes = _MYPY_CODES if fmt == "mypy" else _PYRIGHT_CODES
    if rule is None and level == "error":
        # An uncoded error can be a frontend/check failure; don't assume type
        # constraint semantics or an exhaustive type-check run.
        return "syntax_or_check_blocker"
    for label, members in codes.items():
        if rule in members:
            return label
    return "other_reported_diagnostic"


def _exit(value: Optional[int]) -> Optional[int]:
    if value is None:
        return None
    return quality._integer(value, "recorded exit code", -255, 65535)


def _version(value: Optional[str]) -> Optional[str]:
    return None if value is None else quality._str(value, "recorded producer version", limit=128)


def _coords_mypy(entry: dict[str, Any]) -> tuple[Optional[int], Optional[int], Optional[int], Optional[int]]:
    # mypy JSON uses 1-based lines and 0-based columns. -1 means unavailable.
    def coordinate(key: str, minimum: int, shift: int) -> Optional[int]:
        if key not in entry or entry[key] is None:
            return None
        raw = quality._integer(entry[key], "mypy source coordinate", -1, quality.MAX_COORD - shift)
        if raw == -1:
            return None
        if raw < minimum:
            raise TypeReportError("mypy source coordinate is out of range")
        return raw + shift

    return quality._location(
        coordinate("line", 1, 0), coordinate("column", 0, 1),
        coordinate("end_line", 1, 0), coordinate("end_column", 0, 1),
    )


def _mypy(data: bytes, exit_code: Optional[int], version: Optional[str]) -> TypeReport:
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    if data.count(b"\n") > MAX_RECORDS:
        raise TypeReportError("mypy JSON lines exceed the supported record limit")
    findings: list[quality.Finding] = []
    for n, raw in enumerate(data.split(b"\n"), 1):
        if len(raw) > MAX_LINE_BYTES:
            raise TypeReportError("mypy JSON line exceeds the supported size")
        if not raw.strip():
            continue
        if len(findings) >= MAX_RECORDS:
            raise TypeReportError("mypy report exceeds the supported finding limit")
        try:
            entry = quality._obj(quality._document(raw), "mypy diagnostic")
            file_name = quality._str(entry.get("file"), "mypy source file")
            if "code" not in entry or "line" not in entry or "column" not in entry:
                raise TypeReportError("mypy diagnostic lacks structured code or position fields")
            rule = quality._rule(entry["code"])
            level = entry.get("severity")
            if level not in ("error", "warning", "note"):
                raise TypeReportError("unsupported mypy diagnostic severity")
            coords = _coords_mypy(entry)
            message = quality._message_text(entry.get("message"), "mypy message")
        except quality.QualityError as exc:
            raise TypeReportError(f"mypy record {n}: {exc}") from None
        findings.append(quality.Finding(("", file_name), rule, level, *coords,
                                        (message,), len(findings) + 1))
    return TypeReport(
        quality.Report("mypy", "mypy", version, tuple(findings)), exit_code,
        column_basis="mypy_columns_zero_based_converted_to_one_based",
        source_format="mypy", metadata_notes=("mypy_ndjson_has_no_completion_or_file_count",),
    )


def _pyright_range(value: Any) -> tuple[int, int, int, int]:
    where = quality._obj(value, "Pyright range")
    start = quality._obj(where.get("start"), "Pyright range start")
    end = quality._obj(where.get("end"), "Pyright range end")
    coords = (
        quality._integer(start.get("line"), "Pyright source line", 0, quality.MAX_COORD - 1) + 1,
        quality._integer(start.get("character"), "Pyright source column", 0, quality.MAX_COORD - 1) + 1,
        quality._integer(end.get("line"), "Pyright end source line", 0, quality.MAX_COORD - 1) + 1,
        quality._integer(end.get("character"), "Pyright end source column", 0, quality.MAX_COORD - 1) + 1,
    )
    quality._location(*coords)
    return coords


def _pyright_guard(data: bytes) -> None:
    # Limit allocation by rejecting extremely dense object/array data before
    # the general bounded JSON decoder materializes it.
    in_string = escaped = False
    tokens = 0
    for ch in data:
        if in_string:
            if escaped:
                escaped = False
            elif ch == 92:
                escaped = True
            elif ch == 34:
                in_string = False
        elif ch == 34:
            in_string = True
        elif ch in b"[{,":
            tokens += 1
            if tokens > MAX_PYRIGHT_STRUCTURAL_TOKENS:
                raise TypeReportError("Pyright JSON exceeds the supported structural record limit")


def _pyright(data: bytes, exit_code: Optional[int], version: Optional[str]) -> TypeReport:
    _pyright_guard(data)
    doc = quality._obj(quality._document(data), "Pyright report")
    reported_version = quality._str(doc.get("version"), "Pyright version", limit=128)
    if version is not None and version != reported_version:
        raise TypeReportError("recorded Pyright version disagrees with saved version")
    summary = quality._obj(doc.get("summary"), "Pyright summary")
    files_analyzed = quality._integer(summary.get("filesAnalyzed"), "Pyright files analyzed", 0)
    findings: list[quality.Finding] = []
    seen: collections.Counter[str] = collections.Counter()
    for raw in quality._array(doc.get("generalDiagnostics"), "Pyright diagnostics", MAX_RECORDS):
        entry = quality._obj(raw, "Pyright diagnostic")
        path = quality._str(entry.get("file"), "Pyright source file")
        level = entry.get("severity")
        if level not in ("error", "warning", "information"):
            raise TypeReportError("unsupported Pyright diagnostic severity")
        rule = quality._rule(entry.get("rule"))
        coords = _pyright_range(entry.get("range"))
        message = quality._message_text(entry.get("message"), "Pyright message")
        seen[level] += 1
        findings.append(quality.Finding(
            ("", path), rule, "info" if level == "information" else level, *coords,
            (message,), len(findings) + 1,
        ))
    for field, severity in (("errorCount", "error"), ("warningCount", "warning"),
                            ("informationCount", "information")):
        if quality._integer(summary.get(field), "Pyright diagnostic count") != seen[severity]:
            raise TypeReportError("Pyright summary disagrees with its diagnostic records")
    return TypeReport(
        quality.Report("pyright", "pyright", reported_version, tuple(findings)),
        exit_code, files_analyzed, "pyright_zero_based_positions_converted_to_one_based",
        "pyright", ("pyright_files_analyzed_is_not_a_file_inventory",),
    )


def parse_type_report(
    data: bytes, report_format: str, *, exit_code: Optional[int] = None,
    version: Optional[str] = None,
) -> TypeReport:
    """Parse mypy JSON-lines or Pyright JSON; no tool execution."""
    if len(data) > MAX_BYTES:
        raise TypeReportError("type-check report exceeds 16 MiB")
    exit_code, version = _exit(exit_code), _version(version)
    if report_format == "mypy":
        return _mypy(data, exit_code, version)
    if report_format == "pyright":
        return _pyright(data, exit_code, version)
    raise TypeReportError("unsupported type-check report format")


def _read(path: str) -> bytes:
    try:
        if path == "-":
            if sys.stdin.isatty():
                raise TypeReportError("'-' requires piped or redirected report text")
            data = getattr(sys.stdin, "buffer", sys.stdin).read(MAX_BYTES + 1)
            return data.encode("utf-8") if isinstance(data, str) else data
        if not path or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", path) or path.replace("\\", "/").startswith(("//", "/??/")):
            raise TypeReportError("select a local regular report file or '-'")
        before = os.lstat(path)
        if not stat.S_ISREG(before.st_mode) or getattr(before, "st_file_attributes", 0) & getattr(
            stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0
        ):
            raise TypeReportError("input must be a regular file, not a symlink or device")
        if before.st_size > MAX_BYTES:
            raise TypeReportError("type-check report exceeds 16 MiB")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as handle:
            current = os.fstat(handle.fileno())
            if not stat.S_ISREG(current.st_mode) or not os.path.samestat(before, current):
                raise TypeReportError("report changed while opening")
            data = handle.read(MAX_BYTES + 1)
            final = os.fstat(handle.fileno())
            if (current.st_size != before.st_size or current.st_mtime_ns != before.st_mtime_ns
                    or final.st_size != current.st_size or final.st_mtime_ns != current.st_mtime_ns
                    or len(data) != current.st_size):
                raise TypeReportError("report changed while reading; select a stable saved file")
            return data
    except TypeReportError:
        raise
    except (OSError, ValueError, UnicodeError):
        raise TypeReportError("cannot read the selected local report") from None


def _assessment(report: TypeReport) -> dict[str, Any]:
    categories = collections.Counter(
        _category(report.source_format, f.rule, f.level) for f in report.inventory.findings
    )
    error_categories = collections.Counter(
        _category(report.source_format, f.rule, f.level) for f in report.errors
    )
    levels = collections.Counter(f.level for f in report.inventory.findings)
    errors = levels["error"]
    reasons = list(report.metadata_notes)
    complete = True
    exit_code = report.exit_code
    if exit_code is None:
        status = "completion_unverified"
        reasons.append("recorded_exit_status_missing")
        complete = False
    elif exit_code not in (0, 1):
        status = "recorded_check_failed_or_interrupted"
        reasons.append("recorded_checker_execution_failed")
        complete = False
    elif (exit_code == 0 and errors) or (exit_code == 1 and not errors):
        status = "recorded_status_conflicts_with_error_inventory"
        reasons.append("recorded_exit_status_inconsistent")
        complete = False
    else:
        status = "recorded_completed_with_errors" if errors else "recorded_completed_no_errors"
    if report.files_analyzed == 0:
        complete = False
        reasons.append("pyright_reported_zero_files")
    if categories["syntax_or_check_blocker"]:
        complete = False
        reasons.append("syntax_or_uncoded_error_may_prevent_type_checking")
    if categories["missing_type_information"]:
        complete = False
        reasons.append("explicit_missing_type_information_diagnostics")
    if categories["annotation_or_unknown_type"]:
        reasons.append("explicit_untyped_or_unknown_type_diagnostics")
    return {
        "tool": report.source_format, "recorded_exit_code": exit_code,
        "version_known": report.inventory.version is not None,
        "reported_files_analyzed": report.files_analyzed,
        "position_basis": report.column_basis, "execution_observation": status,
        "error_records": errors, "warning_records": levels["warning"],
        "note_records": levels["note"], "information_records": levels["info"],
        "diagnostic_categories": {code: categories[code] for code in CATEGORIES},
        "error_categories": {code: error_categories[code] for code in CATEGORIES},
        "eligibility_for_attested_budget": complete,
        "typing_scope_verified": False, "caveats": reasons,
    }


def _error_inventory(report: TypeReport, assessment: dict[str, Any]) -> quality.Report:
    return dataclasses.replace(
        report.inventory, findings=report.errors,
        complete=bool(assessment["eligibility_for_attested_budget"]),
        scope_notes=tuple(assessment["caveats"]),
    )


def _code_transitions(
    base: TypeReport, candidate: TypeReport, *, show_paths: bool, show_rules: bool,
) -> tuple[list[dict[str, Any]], int]:
    # Another reported code at a unique identical location can be a changed
    # diagnostic or replacement. No fuzzy cross-location or cross-file pairing.
    def positions(report: TypeReport) -> dict[tuple[Any, ...], list[quality.Finding]]:
        result: dict[tuple[Any, ...], list[quality.Finding]] = collections.defaultdict(list)
        for f in report.errors:
            if f.line is not None:
                result[(f.source, f.line, f.column)].append(f)
        return result

    left, right = positions(base), positions(candidate)
    rows: list[dict[str, Any]] = []
    count = 0
    for key in sorted(set(left) & set(right), key=lambda k: (k[0], k[1], k[2] or 0)):
        a, b = left[key], right[key]
        if len(a) != 1 or len(b) != 1 or a[0].rule == b[0].rule:
            continue
        count += 1
        if len(rows) >= MAX_TRANSITIONS:
            continue
        af, bf = a[0], b[0]
        row: dict[str, Any] = {
            "transition_id": f"transition-{count}",
            "status": "different_reported_code_at_same_location",
            "base_finding": af.ref, "candidate_finding": bf.ref,
            "line": af.line, "column": af.column,
            "base_category": _category(base.source_format, af.rule, af.level),
            "candidate_category": _category(candidate.source_format, bf.rule, bf.level),
        }
        if show_paths:
            row["path"] = af.source[1]
        if show_rules:
            row["base_code"], row["candidate_code"] = af.rule, bf.rule
        rows.append(row)
    return rows, count


def compare_type_reports(
    base: TypeReport, candidate: TypeReport, *, show_paths: bool = False,
    show_rules: bool = False, confirm_comparable: bool = False,
    max_new_errors: Optional[int] = None,
) -> dict[str, Any]:
    """Reuse quality's exact matcher for error debt, adding type-specific limits."""
    left, right = _assessment(base), _assessment(candidate)
    a, b = _error_inventory(base, left), _error_inventory(candidate, right)
    comp = quality.compare_reports(
        a, b, show_paths=show_paths, show_rules=show_rules,
        confirm_comparable=confirm_comparable, max_new=max_new_errors,
    )
    transitions, transition_count = (
        _code_transitions(base, candidate, show_paths=show_paths, show_rules=show_rules)
        if comp["identity_comparison_performed"] else ([], 0)
    )
    checks = []
    if base.files_analyzed is not None and candidate.files_analyzed is not None:
        if base.files_analyzed != candidate.files_analyzed:
            checks.append("pyright_reported_file_count_changed")
    if transition_count:
        checks.append("different_codes_at_same_location_can_be_replacements")
    comp["comparability_limits"].extend(checks)
    if max_new_errors is not None and checks:
        comp["budget"]["status"] = "inconclusive"
        comp["budget"]["basis"] = None
    # Replace generic summaries/interpretation with the full typed inventories,
    # while keeping the tested matcher, exact counters and evidence rows.
    comp["base"], comp["candidate"] = left, right
    comp["interpretation"] = NOTE
    comp["mode"] = "type_checker_error_debt"
    comp["error_category_trends"] = [
        {"category": name, "base": left["error_categories"][name],
         "candidate": right["error_categories"][name],
         "delta": right["error_categories"][name] - left["error_categories"][name]}
        for name in CATEGORIES
    ] if comp["identity_comparison_performed"] else []
    comp["code_transitions_at_same_location"] = transitions
    comp["code_transition_count"] = transition_count
    comp["omitted_code_transition_rows"] = transition_count - len(transitions)
    comp["budget_note"] = (
        "Budget is advisory only for error records observed only in candidate. "
        "Requires consistent recorded completion status for both reports, user-attested "
        "equivalent scope/configuration/version, and no known matching ambiguity or "
        "type-information/check blocker. No total type-coverage guarantee."
    )
    return comp


def _render(result: dict[str, Any]) -> str:
    a, b = result["base"], result["candidate"]
    lines = [
        f"Reported type-check errors: base {a['error_records']}, candidate {b['error_records']}.",
        f"Base check: {a['execution_observation']}. Candidate check: {b['execution_observation']}.",
    ]
    for name, report in (("base", a), ("candidate", b)):
        if report["reported_files_analyzed"] is not None:
            lines.append(f"{name} reported files analyzed: {report['reported_files_analyzed']}.")
        if report["caveats"]:
            lines.append(f"{name} caveats: " + ", ".join(report["caveats"]) + ".")
    if result["identity_comparison_performed"]:
        counts = result["counts"]
        lines.append(f"Only in candidate: {counts['only_in_candidate']}; only in base: "
                     f"{counts['only_in_base']}; changed at location: {counts['changed_at_location']}; "
                     f"ambiguous groups: {counts['ambiguous_groups']}.")
        for trend in result["error_category_trends"]:
            if trend["base"] or trend["candidate"]:
                lines.append(f"- {trend['category']}: {trend['base']} -> {trend['candidate']} errors.")
        paths = {entry["id"]: json.dumps(entry["path"], ensure_ascii=True)
                 for entry in result["files"] if "path" in entry}
        codes = {entry["id"]: json.dumps(entry["rule"], ensure_ascii=True)
                 for entry in result["rules"] if "rule" in entry}
        for row in result["changes"][:8]:
            file_id, rule_id = row["file_id"], row["rule_id"]
            reference = (row["candidate_refs"] or row["base_refs"])[0]
            lines.append(f"- {row['status']}: {paths.get(file_id, file_id)}, "
                         f"{codes.get(rule_id, rule_id)}, source line {reference['line']}, "
                         f"{'candidate' if row['candidate_refs'] else 'base'} finding #{reference['finding']}.")
        if result["code_transition_count"]:
            lines.append(f"Possible replacements at same source location: {result['code_transition_count']}; "
                         "see --json for code/category evidence.")
        for key, label, names in (("file_trends", "file_id", paths), ("rule_trends", "rule_id", codes)):
            for row in result[key][:3]:
                lines.append(f"- {names.get(row[label], row[label])}: {row['base']} -> "
                             f"{row['candidate']} reported errors.")
    else:
        lines.append("Known checker mismatch: identity comparison and trends withheld.")
    if result["comparability_limits"]:
        lines.append("Comparison limits: " + ", ".join(result["comparability_limits"]) + ".")
    status = result["budget"]["status"]
    if status != "not_requested":
        lines.append(f"Advisory new reported-error budget: {status} (limit {result['budget']['limit']}).")
    lines.extend([NOTE, result["budget_note"], result["privacy"]])
    return "\n".join(lines)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, "coverwhy-typechanges: invalid arguments; see --help\n")


def main(argv: Optional[list[str]] = None) -> int:
    parser = _Parser(prog="coverwhy-typechanges", description="Compare saved mypy or Pyright type-error reports.")
    parser.add_argument("base")
    parser.add_argument("candidate")
    parser.add_argument("--format", choices=("mypy", "pyright"), required=True)
    parser.add_argument("--base-exit-code", type=int, help="recorded checker exit status for baseline")
    parser.add_argument("--candidate-exit-code", type=int, help="recorded checker exit status for candidate")
    parser.add_argument("--base-version", help="optional recorded checker version")
    parser.add_argument("--candidate-version", help="optional recorded checker version")
    parser.add_argument("--show-paths", action="store_true")
    parser.add_argument("--show-rules", action="store_true", help="include reported diagnostic codes (private)")
    parser.add_argument("--confirm-comparable", action="store_true")
    parser.add_argument("--max-new-errors", type=int)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.base == args.candidate == "-":
            raise TypeReportError("only one input may come from stdin")
        a = parse_type_report(_read(args.base), args.format, exit_code=args.base_exit_code, version=args.base_version)
        b = parse_type_report(_read(args.candidate), args.format,
                              exit_code=args.candidate_exit_code, version=args.candidate_version)
        report = compare_type_reports(
            a, b, show_paths=args.show_paths, show_rules=args.show_rules,
            confirm_comparable=args.confirm_comparable, max_new_errors=args.max_new_errors,
        )
    except quality.QualityError as exc:
        print("coverwhy-typechanges: " + str(exc), file=sys.stderr)
        return 2
    output = json.dumps(report, ensure_ascii=True, indent=2) if args.json else _render(report)
    try:
        print(output, flush=True)
    except BrokenPipeError:
        with open(os.devnull, "w", encoding="utf-8") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
