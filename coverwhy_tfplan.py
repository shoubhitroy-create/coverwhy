"""Read-only advisory triage of explicitly saved Terraform/OpenTofu JSON plans.

This module never invokes a provider, makes a network request, reads referenced
files or applies infrastructure. Plan JSON can contain secrets even when marked
sensitive. The report permits only fixed categories, numeric record references,
counts and booleans. It is not a deployment gate or outage predictor.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
from dataclasses import dataclass, field
from typing import Any, NoReturn, Optional, Sequence, Union

MAX_BYTES = 16 * 1024 * 1024
MAX_RESOURCES = 20_000
MAX_ID = 4096
MAX_PATHS = 512
MAX_PATH_STEPS = 64
_VERSION = re.compile(r"1\.(?:0|1|2)\Z", re.ASCII)
_PRODUCER = re.compile(r"1\.[0-9]{1,4}\.[0-9]{1,4}(?:[-+][0-9A-Za-z.-]{1,64})?\Z", re.ASCII)
_URL = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
_ACTIONS = {
    ("no-op",): "no_op",
    ("create",): "create",
    ("read",): "read",
    ("update",): "update",
    ("delete",): "delete",
    ("delete", "create"): "destroy_before_create",
    ("create", "delete"): "create_before_destroy",
    ("forget",): "forget",
}
_REPLACEMENTS = {"destroy_before_create", "create_before_destroy"}
_DESTRUCTIVE = _REPLACEMENTS | {"delete"}
_COUNTS = tuple(_ACTIONS.values()) + ("data_state_remove",)
_REASONS = {
    "replace_because_tainted": "tainted",
    "replace_because_cannot_update": "provider_requires_replacement",
    "replace_by_request": "replacement_requested",
    "replace_by_triggers": "replacement_trigger",
    "replace_because_triggers": "replacement_trigger",
    "delete_because_no_resource_config": "no_resource_configuration",
    "delete_because_no_module": "no_module_configuration",
    "delete_because_wrong_repetition": "repetition_mode_changed",
    "delete_because_count_index": "count_index_missing",
    "delete_because_each_key": "each_key_missing",
    "delete_because_no_move_target": "move_target_missing",
    "read_because_config_unknown": "read_configuration_unknown",
    "read_because_dependency_pending": "read_dependency_pending",
    "read_because_check_nested": "read_nested_check",
}
LIMITS = [
    "Recorded plan actions, not an executed operation or outage prediction. Create-before-destroy is not an availability guarantee.",
    "The tool cannot verify workspace, state lineage, provider configuration, target scope, freshness, or that this plan can be applied.",
    "External drift, output changes, provisioners, action invocations, resource values and dependency propagation are not analyzed.",
    "Record references are one-based positions in resource_changes, not line numbers or real-world resource IDs.",
    "No raw values, identifiers, provider names, paths, import IDs or arbitrary reasons are shown. Review even these counts before sharing.",
]

PathStep = Union[str, int]
Identity = tuple[str, Optional[str]]
PrivatePath = tuple[PathStep, ...]


class PlanInputError(ValueError):
    """Curated input error; never contains raw JSON, file names or plan values."""


@dataclass(frozen=True)
class Resource:
    record: int
    address: str = field(repr=False)
    deposed: Optional[str] = field(repr=False)
    previous_address: Optional[str] = field(repr=False)
    mode: str
    resource_type: str = field(repr=False)
    provider: Optional[str] = field(repr=False)
    action: str
    action_sequence: tuple[str, ...]
    reason: Optional[str] = field(repr=False)
    paths: Optional[frozenset[PrivatePath]] = field(repr=False)
    importing: bool
    unknown: str
    sensitive_before: str
    sensitive_after: str


@dataclass(frozen=True)
class Plan:
    resources: dict[Identity, Resource] = field(repr=False)
    format_version: str
    complete: Optional[bool]
    errored: Optional[bool]
    applyable: Optional[bool]
    deferred_count: int
    drift_count: Optional[int]
    issues: tuple[str, ...]


def _read(path: str) -> str:
    if not path or _URL.match(path) or path.replace("\\", "/").startswith(("//", "/??/")):
        raise PlanInputError("select a local saved JSON plan")
    try:
        before = os.lstat(path)
        if not stat.S_ISREG(before.st_mode) or getattr(before, "st_file_attributes", 0) & getattr(
            stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0
        ):
            raise PlanInputError("select a regular file, not a link or device")
        if before.st_size > MAX_BYTES:
            raise PlanInputError("JSON plan exceeds the input size limit")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(before, opened):
                raise PlanInputError("JSON plan changed while opening")
            raw = stream.read(MAX_BYTES + 1)
            end = os.fstat(stream.fileno())
            if (opened.st_size, opened.st_mtime_ns, opened.st_ctime_ns) != (end.st_size, end.st_mtime_ns, end.st_ctime_ns):
                raise PlanInputError("JSON plan changed while reading")
    except PlanInputError:
        raise
    except (OSError, ValueError):
        raise PlanInputError("cannot read local JSON plan; check path and read permissions") from None
    if len(raw) > MAX_BYTES:
        raise PlanInputError("JSON plan exceeds the input size limit")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise PlanInputError("JSON plan must be UTF-8 text") from None


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise PlanInputError("JSON plan contains duplicate object keys")
        out[key] = value
    return out


def _constant(_: str) -> None:
    raise PlanInputError("JSON plan contains an invalid number")


def _integer(raw: str) -> int:
    if len(raw) > 128:
        raise PlanInputError("JSON plan numeric field exceeds its supported length")
    return int(raw)


def _object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise PlanInputError("JSON plan has an invalid object")
    return value


def _flag(obj: dict[str, Any], name: str) -> Optional[bool]:
    if name not in obj:
        return None
    value = obj[name]
    if type(value) is not bool:
        raise PlanInputError("JSON plan has an invalid producer-status flag")
    return value


def _identifier(obj: dict[str, Any], key: str, required: bool = False) -> Optional[str]:
    if key not in obj and not required:
        return None
    value = obj.get(key)
    if not isinstance(value, str) or not value or len(value) > MAX_ID or any(
        ord(c) < 32 or 0xd800 <= ord(c) <= 0xdfff for c in value
    ):
        raise PlanInputError("resource record contains an invalid identity or metadata field")
    return value


def _bounded_array(obj: dict[str, Any], key: str, required: bool = False) -> Optional[list[Any]]:
    if key not in obj and not required:
        return None
    values = obj.get(key)
    if not isinstance(values, list) or len(values) > MAX_RESOURCES:
        raise PlanInputError("plan collection is missing, malformed or exceeds the record limit")
    return values


def _mask(change: dict[str, Any], key: str) -> str:
    """Interpret only producer masks; actual values are never inspected."""
    if key not in change:
        return "not_reported"
    pending = [change[key]]
    marked = False
    while pending:
        value = pending.pop()
        if type(value) is bool:
            marked |= value
        elif value is None:
            # Array masks may have null placeholders at unmarked positions.
            continue
        elif isinstance(value, dict):
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
        else:
            raise PlanInputError("resource record has an invalid unknown/sensitive mask")
    return "marked" if marked else "none_marked"


def _paths(change: dict[str, Any], action: str) -> Optional[frozenset[PrivatePath]]:
    if "replace_paths" not in change:
        return None
    raw = change["replace_paths"]
    if not isinstance(raw, list) or len(raw) > MAX_PATHS:
        raise PlanInputError("resource record has an invalid or oversized replacement-path list")
    if raw and action not in _REPLACEMENTS:
        raise PlanInputError("replacement paths disagree with the recorded action")
    paths: set[PrivatePath] = set()
    for item in raw:
        if not isinstance(item, list) or len(item) > MAX_PATH_STEPS:
            raise PlanInputError("resource record has an invalid replacement path")
        steps: list[PathStep] = []
        for step in item:
            if type(step) is int and 0 <= step <= (1 << 53) - 1:
                steps.append(step)
            elif isinstance(step, str) and len(step) <= MAX_ID:
                steps.append(step)
            else:
                raise PlanInputError("resource record has an invalid replacement-path step")
        paths.add(tuple(steps))
    return frozenset(paths)


def _parse_record(value: Any, n: int) -> Resource:
    obj = _object(value)
    address = _identifier(obj, "address", True)
    resource_type = _identifier(obj, "type", True)
    _identifier(obj, "name", True)  # structural check; name is not returned
    mode = obj.get("mode")
    if mode not in ("managed", "data"):
        raise PlanInputError(f"resource record {n} has an unsupported mode")
    deposed = _identifier(obj, "deposed")
    previous_address = _identifier(obj, "previous_address")
    provider = _identifier(obj, "provider_name")
    reason = _identifier(obj, "action_reason")
    change = _object(obj.get("change"))
    actions = change.get("actions")
    if not isinstance(actions, list) or not 1 <= len(actions) <= 2 or any(
        not isinstance(action, str) or len(action) > 32 for action in actions
    ):
        raise PlanInputError(f"resource record {n} has a missing or unsupported action sequence")
    action = _ACTIONS.get(tuple(actions))
    if action is None:
        raise PlanInputError(f"resource record {n} has an unsupported action sequence")
    if mode == "data":
        # Removing a data source is a state operation, not managed-infra deletion.
        if action in ("delete", "forget"):
            action = "data_state_remove"
        elif action not in ("read", "no_op"):
            raise PlanInputError(f"resource record {n} has an unsupported data-source action")
    importing = change.get("importing") is not None
    if importing and (not isinstance(change["importing"], dict) or mode != "managed"):
        raise PlanInputError(f"resource record {n} has an unsupported import marker")
    assert address is not None and resource_type is not None
    return Resource(n, address, deposed, previous_address, mode, resource_type, provider,
                    action, tuple(actions), reason, _paths(change, action), importing,
                    _mask(change, "after_unknown"), _mask(change, "before_sensitive"),
                    _mask(change, "after_sensitive"))


def parse_plan(text: str) -> Plan:
    """Read the bounded metadata subset of one saved plan; discard all raw values."""
    if len(text) > MAX_BYTES:
        raise PlanInputError("JSON plan exceeds the input size limit")
    try:
        if len(text.encode("utf-8")) > MAX_BYTES:
            raise PlanInputError("JSON plan exceeds the input size limit")
        obj = _object(json.loads(text, object_pairs_hook=_unique, parse_constant=_constant,
                                 parse_int=_integer))
    except PlanInputError:
        raise
    except (ValueError, RecursionError, OverflowError):
        raise PlanInputError("invalid JSON plan") from None
    version = obj.get("format_version")
    producer = obj.get("terraform_version")
    if not isinstance(version, str) or _VERSION.fullmatch(version) is None:
        raise PlanInputError("unsupported JSON plan format version")
    if not isinstance(producer, str) or len(producer) > 128 or _PRODUCER.fullmatch(producer) is None:
        raise PlanInputError("unsupported or missing version-1 plan producer metadata")
    changes = _bounded_array(obj, "resource_changes", True)
    deferred = _bounded_array(obj, "deferred_changes")
    drift = _bounded_array(obj, "resource_drift")
    actions_invoked = _bounded_array(obj, "action_invocations")
    complete = _flag(obj, "complete")
    errored = _flag(obj, "errored")
    applyable = _flag(obj, "applyable")
    issues = []
    if complete is False:
        issues.append("producer_declared_incomplete")
    if errored is True:
        issues.append("producer_declared_error")
    if deferred:
        issues.append("deferred_changes_present")
    if actions_invoked:
        issues.append("unsupported_action_invocations_present")
    assert changes is not None
    resources: dict[Identity, Resource] = {}
    for n, value in enumerate(changes, 1):
        row = _parse_record(value, n)
        key = (row.address, row.deposed)
        if key in resources:
            raise PlanInputError("JSON plan has ambiguous duplicate resource object identities")
        resources[key] = row
    if applyable is False and any(r.action not in ("no_op", "read") or r.importing for r in resources.values()):
        issues.append("producer_declared_nonapplyable_with_changes")
    return Plan(resources, version, complete, errored, applyable, len(deferred or []),
                len(drift) if drift is not None else None, tuple(issues))


def read_plan(path: str) -> Plan:
    return parse_plan(_read(path))


def _reason(reason: Optional[str]) -> str:
    return "not_reported" if reason is None else _REASONS.get(reason, "unrecognized")


def _resource_view(resource: Optional[Resource]) -> Optional[dict[str, Any]]:
    if resource is None:
        return None
    return {
        "record": resource.record,
        "mode": resource.mode,
        "deposed": resource.deposed is not None,
        "recorded_move": resource.previous_address is not None,
        "action": resource.action, "action_sequence": list(resource.action_sequence),
        "action_reason": _reason(resource.reason),
        "replacement_path_count": None if resource.paths is None else len(resource.paths),
        "importing": resource.importing,
        "unknown_fields": resource.unknown,
        "sensitive_before": resource.sensitive_before,
        "sensitive_after": resource.sensitive_after,
    }


def _stats(plan: Plan) -> dict[str, Any]:
    counts = dict.fromkeys(_COUNTS, 0)
    imports = moves = unknown = sensitive = deposed = unknown_unreported = sensitive_unreported = 0
    for row in plan.resources.values():
        counts[row.action] += 1
        imports += int(row.importing)
        moves += int(row.previous_address is not None)
        deposed += int(row.deposed is not None)
        unknown += int(row.unknown == "marked")
        sensitive += int("marked" in (row.sensitive_before, row.sensitive_after))
        unknown_unreported += int(row.unknown == "not_reported")
        sensitive_unreported += int("not_reported" in (row.sensitive_before, row.sensitive_after))
    status = "inconclusive" if plan.issues else "observed"
    return {
        "status": status, "format_version": plan.format_version,
        "producer_complete": plan.complete, "producer_errored": plan.errored,
        "producer_applyable": plan.applyable, "issues": list(plan.issues),
        "counts_scope": "partial_observations_only" if plan.issues else "recorded_resources_only",
        "object_records": len(plan.resources), "counts": counts,
        "managed_destructive_records": sum(counts[key] for key in _DESTRUCTIVE),
        "managed_replacement_records": sum(counts[key] for key in _REPLACEMENTS),
        "reported_import_records": imports, "reported_move_records": moves,
        "deposed_records": deposed, "unknown_marked_records": unknown,
        "sensitive_marked_records": sensitive, "unknown_mask_unreported_records": unknown_unreported,
        "sensitive_mask_unreported_records": sensitive_unreported, "deferred_records": plan.deferred_count,
        "external_drift_records_not_analyzed": plan.drift_count,
    }


def summarize_plan(plan: Plan) -> dict[str, Any]:
    stats = _stats(plan)
    rows = sorted(plan.resources.values(), key=lambda row: row.record)
    return {
        "schema_version": 1, "mode": "inspect", "advisory_only": True,
        "status": stats["status"], "summary": stats,
        "resources": [_resource_view(row) for row in rows],
        "limits": LIMITS,
    }


def _ambiguous(a: Resource, b: Resource) -> bool:
    # Current exact address + deposed key identify records inside these files.
    # Other recorded identity metadata that disagrees makes a pairing ambiguous.
    return (a.mode != b.mode or a.resource_type != b.resource_type or a.provider != b.provider
            or a.previous_address != b.previous_address)


def _row_status(a: Optional[Resource], b: Optional[Resource]) -> str:
    left = a is not None and a.action in _DESTRUCTIVE
    right = b is not None and b.action in _DESTRUCTIVE
    if a is None:
        return "destructive_candidate_only" if right else "candidate_only"
    if b is None:
        return "destructive_base_only" if left else "base_only"
    if _ambiguous(a, b):
        return "ambiguous_identity"
    if right:
        return "also_destructive" if left else "newly_destructive"
    if left:
        return "now_nondestructive_action"
    return "nondestructive_pair"


def _metadata(a: Optional[Resource], b: Optional[Resource]) -> Optional[dict[str, Any]]:
    if a is None or b is None or _ambiguous(a, b):
        return None
    return {
        "action_changed": a.action_sequence != b.action_sequence,
        "reason_changed": a.reason != b.reason,
        "replacement_paths_changed": a.paths != b.paths if a.paths is not None and b.paths is not None else None,
        "replacement_path_reporting_changed": (a.paths is None) != (b.paths is None),
        "new_replacement_path_count": len(b.paths - a.paths) if a.paths is not None and b.paths is not None else None,
        "removed_replacement_path_count": len(a.paths - b.paths) if a.paths is not None and b.paths is not None else None,
        "import_marker_changed": a.importing != b.importing,
        "unknown_marker_changed": a.unknown != b.unknown,
        "sensitive_marker_changed": (a.sensitive_before, a.sensitive_after) != (b.sensitive_before, b.sensitive_after),
    }


def compare_plans(base: Plan, candidate: Plan) -> dict[str, Any]:
    left, right = _stats(base), _stats(candidate)
    result: dict[str, Any] = {
        "schema_version": 1, "mode": "compare", "advisory_only": True,
        "base": left, "candidate": right, "scope_verified": False, "limits": LIMITS + [
            "Newly destructive means a matched record changed to a destructive planned action. Candidate-only records are separate.",
            "Disappearing records are not proof of resolved hazards; different workspaces, targeting, moves, or state can invalidate a comparison.",
        ],
    }
    if base.issues or candidate.issues:
        result.update(status="inconclusive", comparison=None)
        return result
    counts = dict.fromkeys(("newly_destructive", "also_destructive", "now_nondestructive_action",
                            "destructive_candidate_only", "destructive_base_only", "ambiguous_identity",
                            "candidate_only", "base_only", "nondestructive_pair"), 0)
    rows = []
    # Sort by safe record position; never sort keys containing Optional values.
    identities = list(base.resources)
    identities.extend(key for key in candidate.resources if key not in base.resources)
    changed_meta = 0
    for key in identities:
        a, b = base.resources.get(key), candidate.resources.get(key)
        status = _row_status(a, b)
        counts[status] += 1
        metadata = _metadata(a, b)
        changed = metadata is not None and any(metadata[k] is True for k in (
            "action_changed", "reason_changed", "replacement_paths_changed",
            "replacement_path_reporting_changed", "import_marker_changed",
            "unknown_marker_changed", "sensitive_marker_changed",
        ))
        changed_meta += int(changed)
        if status == "nondestructive_pair" and not changed:
            continue
        rows.append({"status": status, "base": _resource_view(a), "candidate": _resource_view(b),
                     "metadata": metadata})
    result.update(status="observed", comparison={"counts": counts, "metadata_changed_pairs": changed_meta,
                                                 "records": rows})
    return result


def _summary_text(stats: dict[str, Any]) -> list[str]:
    counts = stats["counts"]
    lines = [
        f"Recorded managed destruction/replacement: {stats['managed_destructive_records']} "
        f"of {stats['object_records']} object records.",
        f"  Delete: {counts['delete']}; destroy-before-create: {counts['destroy_before_create']}; "
        f"create-before-destroy: {counts['create_before_destroy']}.",
        f"  Create: {counts['create']}; update: {counts['update']}; no-op: {counts['no_op']}; read: {counts['read']}.",
        f"  Forget: {counts['forget']}; data state removal: {counts['data_state_remove']}; "
        f"import markers: {stats['reported_import_records']}; move markers: {stats['reported_move_records']}.",
    ]
    if stats["producer_complete"] is None:
        lines.append("Producer completeness not reported.")
    elif stats["producer_complete"] is False:
        lines.append("Producer declared this plan incomplete.")
    if stats["status"] == "inconclusive":
        lines.append("INCONCLUSIVE: only partial recorded observations are shown.")
        lines.append("  " + ", ".join(stats["issues"]))
    elif not stats["managed_destructive_records"]:
        lines.append("No supported destructive actions observed in the supplied records; not a safety verdict.")
    lines.append(f"Unknown masks marked in {stats['unknown_marked_records']} records "
                 f"({stats['unknown_mask_unreported_records']} unreported); sensitivity masks marked in "
                 f"{stats['sensitive_marked_records']} ({stats['sensitive_mask_unreported_records']} partly/unreported). "
                 "No marks do not prove absence of secrets.")
    return lines


def _text(report: dict[str, Any]) -> str:
    if report["mode"] == "inspect":
        lines = _summary_text(report["summary"])
        destructive = [r for r in report["resources"] if r["action"] in _DESTRUCTIVE]
        for r in destructive[:20]:
            paths = r["replacement_path_count"]
            lines.append(f"- Record #{r['record']}: {r['action']}; reason hint: {r['action_reason']}; "
                         f"replacement paths: {paths if paths is not None else 'not reported'}.")
        if len(destructive) > 20:
            lines.append("Showing first 20 destructive records; --json has the bounded metadata list.")
    else:
        lines = ["Base plan:"] + _summary_text(report["base"]) + ["Candidate plan:"] + _summary_text(report["candidate"])
        comparison = report["comparison"]
        if comparison is None:
            lines.append("INCONCLUSIVE: comparison withheld because at least one plan is incomplete or unsupported.")
        else:
            counts = comparison["counts"]
            lines += [
                f"Matched records newly destructive: {counts['newly_destructive']}; also destructive before: {counts['also_destructive']}.",
                f"Destructive candidate-only: {counts['destructive_candidate_only']}; destructive base-only: {counts['destructive_base_only']}.",
                f"Now nondestructive action: {counts['now_nondestructive_action']}; ambiguous identities: {counts['ambiguous_identity']}.",
                f"Metadata changes in paired records: {comparison['metadata_changed_pairs']}.",
            ]
            for row in comparison["records"][:20]:
                a, b = row["base"], row["candidate"]
                lines.append(f"- Base #{a['record'] if a else '-'} -> candidate #{b['record'] if b else '-'}: {row['status']}.")
            if len(comparison["records"]) > 20:
                lines.append("Showing first 20 comparison records; --json includes the remaining metadata.")
    return "\n".join(lines + report["limits"])


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # argparse's default message can include a private input path or value.
        self.print_usage(sys.stderr)
        self.exit(2, "coverwhy-tfplan: invalid arguments; see --help.\n")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _Parser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    inspect = commands.add_parser("inspect", help="review one saved JSON plan")
    inspect.add_argument("plan")
    compare = commands.add_parser("compare", help="compare two saved JSON plans for the same scope")
    compare.add_argument("base")
    compare.add_argument("candidate")
    for command in (inspect, compare):
        command.add_argument("--json", action="store_true", help="output privacy-bounded metadata only")
    args = parser.parse_args(argv)
    try:
        report = summarize_plan(read_plan(args.plan)) if args.command == "inspect" else compare_plans(
            read_plan(args.base), read_plan(args.candidate))
    except PlanInputError as exc:
        if args.json:
            print(json.dumps({"schema_version": 1, "advisory_only": True,
                              "status": "inconclusive", "error": str(exc)}, ensure_ascii=True))
        else:
            print(f"coverwhy-tfplan: INCONCLUSIVE: {exc}", file=sys.stderr)
        return 2
    try:
        print(json.dumps(report, ensure_ascii=True, indent=2) if args.json else _text(report))
        sys.stdout.flush()
    except BrokenPipeError:
        with open(os.devnull, "w") as stream:
            os.dup2(stream.fileno(), sys.stdout.fileno())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
