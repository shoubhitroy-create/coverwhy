"""Offline advisory PostgreSQL plan and database schema evidence comparisons.

No database connection, query execution, SQL parser, workload benchmark or gate.
"""
from __future__ import annotations

import argparse
import contextlib
import errno
import json
import os
import re
import stat
import sys
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, localcontext
from typing import Any, NoReturn, Optional, Sequence

MAX_BYTES = 8 * 1024 * 1024
MAX_DEPTH = 48
MAX_NODES = 180_000
MAX_PLAN_NODES = 2_000
MAX_TABLES = 2_000
MAX_SCHEMA_ROWS = 30_000
MAX_OUT = 1_500
MAX_NUMBER = Decimal(10**15)
_MAX_LABEL = 512
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z", re.ASCII)
_URL = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
_NODE_TYPES = frozenset({
    "Seq Scan", "Index Scan", "Index Only Scan", "Bitmap Heap Scan", "Bitmap Index Scan",
    "Tid Scan", "Tid Range Scan", "Subquery Scan", "Function Scan", "Foreign Scan",
    "CTE Scan", "WorkTable Scan", "Values Scan", "Table Function Scan", "Sample Scan",
    "Nested Loop", "Hash Join", "Merge Join", "Hash", "Sort", "Incremental Sort",
    "Aggregate", "Group", "WindowAgg", "Unique", "Limit", "Result", "Append", "Merge Append",
    "Gather", "Gather Merge", "Materialize", "Memoize", "SetOp", "Recursive Union",
    "LockRows", "ModifyTable", "Custom Scan", "ProjectSet", "Named Tuplestore Scan",
})
_JOIN_TYPES = frozenset({"Inner", "Left", "Right", "Full", "Semi", "Anti", "Right Anti", "Right Semi"})
_BUFFERS = tuple(f"{space} {kind} Blocks" for space, kinds in (
    ("Shared", ("Hit", "Read", "Dirtied", "Written")), ("Local", ("Hit", "Read", "Dirtied", "Written")),
    ("Temp", ("Read", "Written"))
) for kind in kinds)
_METRICS = {
    "Startup Cost": "planner_cost_units", "Total Cost": "planner_cost_units",
    "Plan Rows": "estimated_rows_per_invocation", "Plan Width": "estimated_bytes_per_row",
    "Actual Startup Time": "reported_mean_ms_per_loop", "Actual Total Time": "reported_mean_ms_per_loop",
    "Actual Rows": "reported_mean_rows_per_loop", "Actual Loops": "recorded_loops",
    "Workers Planned": "planned_workers", "Workers Launched": "reported_launched_workers",
    **{k: "reported_buffer_blocks_inclusive" for k in _BUFFERS},
}
_INTEGER_METRICS = frozenset({"Plan Width", "Actual Loops", "Workers Planned", "Workers Launched", *_BUFFERS})
_NODE_ID_FIELDS = ("Node Type", "Schema", "Relation Name", "Alias", "Index Name",
                   "Join Type", "Parent Relationship", "Subplan Name", "CTE Name",
                   "Strategy", "Operation", "Scan Direction")
_NODE_FLAG_FIELDS = ("Parallel Aware", "Async Capable")
_IDENTITY_FIELDS = _NODE_ID_FIELDS + _NODE_FLAG_FIELDS
_PLAN_LIMITS = [
    "These are supplied plan records, not executed queries, benchmark results under controlled conditions, or a database diagnosis.",
    "Query/scope labels and comparison scope are caller assertions. Parameters, data/cache, settings, versions and instrumentation can differ.",
    "Planner cost is not elapsed time. Actual time and rows are producer-reported per-loop averages; multiplying them is approximate.",
    "Node time and buffer counters can include descendants and overlap. Never sum node times or buffers as unique query totals.",
    "Zero loops means not executed; absent metrics are unavailable, not zero. Worker detail, predicates and other unmodeled phases are not interpreted.",
    "Structural changes do not prove a cause or justify an index, configuration or SQL change.",
    "Default reports omit raw SQL, predicates, query labels, table/index names and parameters. Review even aggregate evidence before sharing.",
]
_SCHEMA_LIMITS = [
    "Supplied schema inventory records are compared, not live databases, rows, migrations or actual client behavior.",
    "Completeness and scope are caller assertions; absent identifiers in incomplete inventories are unknown.",
    "Declared types, not-null flags, index keys and constraint metadata are not a complete or effective database contract.",
    "SQLite PRAGMA exports do not establish CHECK expressions, view/trigger semantics, generated expressions, index predicates or effective nullability.",
    "Type, uniqueness, nullability and constraint changes are review candidates, not guaranteed compatibility or performance changes.",
    "No database files, SQL execution, server access, or inferred rename/semantic equivalence. Identity labels are hidden by default.",
]


class DatabaseError(ValueError):
    """Curated error messages without SQL, private identifiers or file paths."""


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in items:
        if key in result:
            raise DatabaseError("duplicate JSON object key")
        result[key] = value
    return result


def _parse_int(raw: str) -> int:
    if len(raw) > 20:
        raise DatabaseError("JSON integer too large")
    return int(raw)


def _parse_decimal(raw: str) -> Decimal:
    if len(raw) > 128:
        raise DatabaseError("JSON number too large")
    try:
        result = Decimal(raw)
    except InvalidOperation:
        raise DatabaseError("invalid JSON number") from None
    if not result.is_finite() or abs(result.adjusted()) > 100:
        raise DatabaseError("JSON number outside supported range")
    return result


def _constant(_: str) -> NoReturn:
    raise DatabaseError("non-finite JSON number")


def _json(data: bytes) -> Any:
    if not isinstance(data, bytes) or len(data) > MAX_BYTES:
        raise DatabaseError("expected a bounded UTF-8 JSON input")
    try:
        content = data.decode("utf-8-sig")
        depth = markers = 0
        string = escaped = False
        for char in content:
            if string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    string = False
            elif char == '"':
                string = True
            elif char in "[{":
                depth += 1
                markers += 1
            elif char in "]}":
                depth -= 1
            elif char in ",:":
                markers += 1
            if depth < 0 or depth > MAX_DEPTH or markers > 2 * MAX_NODES:
                raise DatabaseError("JSON structure exceeds limits")
        value = json.loads(content, object_pairs_hook=_pairs, parse_int=_parse_int,
                           parse_float=_parse_decimal, parse_constant=_constant)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise DatabaseError("malformed UTF-8 JSON or excessive nesting") from None
    stack = [value]
    count = 0
    while stack:
        node = stack.pop()
        count += 1
        if count > MAX_NODES:
            raise DatabaseError("JSON structure exceeds node limit")
        if isinstance(node, (dict, list)):
            if len(node) + len(stack) + count > MAX_NODES:
                raise DatabaseError("JSON structure exceeds node limit")
            stack.extend(node.values() if isinstance(node, dict) else node)
    return value


def _read(path: str) -> bytes:
    if (not isinstance(path, str) or not path or path == "-" or _URL.match(path)
            or path.replace("\\", "/").startswith(("//", "/??/"))):
        raise DatabaseError("select an explicit local regular JSON file")
    try:
        before = os.lstat(path)
        if not stat.S_ISREG(before.st_mode) or getattr(before, "st_file_attributes", 0) & getattr(
            stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0
        ):
            raise DatabaseError("select a regular file, not a link or device")
        if before.st_size > MAX_BYTES:
            raise DatabaseError("input exceeds byte limit")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(before, opened):
                raise DatabaseError("input changed while opening")
            data = stream.read(MAX_BYTES + 1)
            end = os.fstat(stream.fileno())
            if (opened.st_size, opened.st_mtime_ns, opened.st_ctime_ns) != (end.st_size, end.st_mtime_ns, end.st_ctime_ns):
                raise DatabaseError("input changed while reading")
        if len(data) > MAX_BYTES:
            raise DatabaseError("input exceeds byte limit")
        return data
    except (OSError, ValueError) as exc:
        if isinstance(exc, DatabaseError):
            raise
        raise DatabaseError("cannot read local JSON input") from None


def _obj(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise DatabaseError("expected object record")
    return value


def _shape(value: Any, required: set[str], optional: set[str], what: str) -> dict[str, Any]:
    obj = _obj(value)
    if not required <= obj.keys() or obj.keys() - required - optional:
        raise DatabaseError("invalid " + what + " fields")
    return obj


def _label(value: Any, *, empty: bool = False) -> str:
    if (not isinstance(value, str) or not value and not empty or len(value) > _MAX_LABEL
            or value and not value.isprintable()):
        raise DatabaseError("invalid or oversized identifier")
    return value


def _id(value: Any) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise DatabaseError("supply an opaque ASCII query/scope identity")
    return value


def _version(value: Any) -> None:
    if type(value) is not int or value != 1:
        raise DatabaseError("unsupported evidence wrapper version")


def _list(value: Any, cap: int = MAX_SCHEMA_ROWS) -> list[Any]:
    if not isinstance(value, list) or len(value) > cap:
        raise DatabaseError("expected a bounded list")
    return value


def _bool(value: Any, unknown: bool = False) -> Optional[bool]:
    if value is None and unknown:
        return None
    if type(value) is not bool:
        raise DatabaseError("expected boolean declaration")
    return value


def _bit(value: Any) -> bool:
    if type(value) is not int or value not in (0, 1):
        raise DatabaseError("invalid SQLite PRAGMA boolean field")
    return bool(value)


def _int(value: Any, lower: int = 0, upper: int = MAX_SCHEMA_ROWS) -> int:
    if type(value) is not int or not lower <= value <= upper:
        raise DatabaseError("invalid integer metadata")
    return value


def _num(value: Any, integer: bool = False) -> Decimal:
    if type(value) not in (int, Decimal):
        raise DatabaseError("invalid plan numeric metric")
    number = Decimal(value)
    exponent = number.as_tuple().exponent
    if (not number.is_finite() or number < 0 or number > MAX_NUMBER
            or not isinstance(exponent, int) or exponent < -18):
        raise DatabaseError("plan numeric metric outside supported range")
    if integer and number != number.to_integral_value():
        raise DatabaseError("expected integral plan counter")
    return number


def _fmt(value: Optional[Decimal]) -> Optional[str]:
    if value is None:
        return None
    # Fixed decimal strings retain exact numbers across JSON consumers.
    rendered = format(value, "f")
    return (rendered.rstrip("0").rstrip(".") if "." in rendered else rendered) or "0"


def _delta(a: Optional[Decimal], b: Optional[Decimal], unit: str) -> dict[str, Any]:
    with localcontext() as ctx:
        ctx.prec = 80
        return dict(base=_fmt(a), candidate=_fmt(b), unit=unit,
                    delta=_fmt(b - a) if a is not None and b is not None else None,
                    direction=("unavailable" if a is None or b is None else
                               "increased" if b > a else "decreased" if b < a else "same"))


@dataclass
class Node:
    slot: int
    path: tuple[int, ...]
    identity: tuple[str, ...] = field(repr=False)
    names: dict[str, str] = field(repr=False)
    node_category: str
    join_category: Optional[str]
    metrics: dict[str, Decimal]
    children: int
    worker_details: bool


@dataclass
class Plan:
    query: str = field(repr=False)
    scope: str = field(repr=False)
    capture: str
    complete: bool
    nodes: dict[tuple[int, ...], Node]
    phases: dict[str, Decimal]
    planning_buffers: dict[str, Decimal]
    issues: list[str]


def parse_plan(data: bytes) -> Plan:
    root = _shape(_json(data), {"schema_version", "producer", "query_id", "scope_id", "capture", "complete", "explain"},
                  set(), "PostgreSQL capture wrapper")
    _version(root["schema_version"])
    if root["producer"] != "postgresql" or root["capture"] not in ("estimate", "analyze"):
        raise DatabaseError("unsupported plan producer or capture kind")
    query, scope = _id(root["query_id"]), _id(root["scope_id"])
    complete = _bool(root["complete"])
    assert complete is not None
    entries = _list(root["explain"], 1)
    if len(entries) != 1:
        raise DatabaseError("supply exactly one PostgreSQL EXPLAIN statement")
    report = _obj(entries[0])
    plan_root = _obj(report.get("Plan"))
    nodes: dict[tuple[int, ...], Node] = {}
    issues: set[str] = set()
    analyzed = root["capture"] == "analyze"
    stack: list[tuple[dict[str, Any], tuple[int, ...]]] = [(plan_root, ())]
    while stack:
        obj, path = stack.pop()
        if len(nodes) >= MAX_PLAN_NODES:
            raise DatabaseError("plan node limit exceeded")
        raw_type = _label(obj.get("Node Type"))
        names = {key: _label(obj[key], empty=True) for key in _NODE_ID_FIELDS if key in obj}
        flags = {}
        for key in _NODE_FLAG_FIELDS:
            if key in obj:
                value = _bool(obj[key])
                assert value is not None
                flags[key] = "true" if value else "false"
        identity = tuple(names.get(key, flags.get(key, "")) for key in _IDENTITY_FIELDS)
        metrics = {key: _num(obj[key], key in _INTEGER_METRICS) for key in _METRICS if key in obj}
        if not analyzed and any(key.startswith("Actual ") or key == "Workers Launched" or key in _BUFFERS for key in metrics):
            raise DatabaseError("estimate capture contains actual execution metrics")
        if "Actual Rows" in metrics and "Actual Loops" not in metrics or "Actual Loops" in metrics and "Actual Rows" not in metrics:
            issues.add("incomplete_actual_node_metrics")
        if analyzed and ("Actual Rows" not in metrics or "Actual Loops" not in metrics):
            issues.add("unavailable_actual_node_metrics")
        if analyzed and "Actual Total Time" not in metrics:
            issues.add("per_node_timing_unavailable")
        if analyzed and not any(key in metrics for key in _BUFFERS):
            issues.add("per_node_buffer_metrics_unavailable")
        if metrics.get("Actual Loops") == 0 and any(metrics.get(k, 0) != 0 for k in (
            "Actual Rows", "Actual Startup Time", "Actual Total Time"
        )):
            raise DatabaseError("nonzero actual work recorded with zero loops")
        if ("Actual Startup Time" in metrics and "Actual Total Time" in metrics
                and metrics["Actual Startup Time"] > metrics["Actual Total Time"]):
            raise DatabaseError("inconsistent recorded actual times")
        if "Startup Cost" in metrics and "Total Cost" in metrics and metrics["Startup Cost"] > metrics["Total Cost"]:
            raise DatabaseError("inconsistent planner costs")
        children = _list(obj.get("Plans", []), MAX_PLAN_NODES)
        worker_details = bool(obj.get("Workers"))
        if "Workers" in obj:
            _list(obj["Workers"], MAX_PLAN_NODES)
        if worker_details:
            issues.add("worker_details_not_compared")
        category = raw_type if raw_type in _NODE_TYPES else "other"
        if category == "other":
            issues.add("unknown_node_kind")
        join = obj.get("Join Type")
        join_category = join if join in _JOIN_TYPES else "other" if join is not None else None
        nodes[path] = Node(len(nodes) + 1, path, identity, names, category, join_category, metrics,
                           len(children), worker_details)
        stack.extend((_obj(child), (*path, i)) for i, child in reversed(list(enumerate(children))))
    if analyzed and any(key not in nodes[()].metrics for key in ("Actual Rows", "Actual Loops")):
        raise DatabaseError("ANALYZE capture lacks actual root rows/loops")
    phases: dict[str, Decimal] = {key: _num(report[key]) for key in ("Planning Time", "Execution Time") if key in report}
    if not analyzed and "Execution Time" in phases:
        raise DatabaseError("estimate capture contains execution time")
    if analyzed and "Execution Time" not in phases:
        issues.add("execution_time_unavailable")
    planning = _obj(report.get("Planning", {}))
    planning_buffers = {key: _num(planning[key], True) for key in _BUFFERS if key in planning}
    if any(k in report for k in ("JIT", "Triggers", "Serialization")):
        issues.add("additional_reported_phases_not_compared")
    if not complete:
        issues.add("caller_declared_incomplete_capture")
    return Plan(query, scope, root["capture"], complete, nodes, phases, planning_buffers, sorted(issues))


def _node_view(node: Optional[Node], show: bool) -> Optional[dict[str, Any]]:
    if node is None:
        return None
    result: dict[str, Any] = dict(slot=f"node-{node.slot}", node_kind=node.node_category,
                                  join_kind=node.join_category, depth=len(node.path), child_count=node.children,
                                  index_reference_reported=bool(node.names.get("Index Name")),
                                  relation_reference_reported=bool(node.names.get("Relation Name")))
    if show:
        result["identifiers"] = dict(node.names)
    return result


def _cardinality(node: Node) -> dict[str, Any]:
    metrics = node.metrics
    expected, actual, loops = (metrics.get(key) for key in ("Plan Rows", "Actual Rows", "Actual Loops"))
    with localcontext() as ctx:
        ctx.prec = 70
        work = actual * loops if actual is not None and loops is not None and loops > 0 else None
        ctx.prec = 12
        ratio = actual / expected if (actual is not None and expected is not None and expected > 0
                                      and loops is not None and loops > 0) else None
    return dict(estimated_rows_per_invocation=_fmt(expected), reported_mean_rows_per_loop=_fmt(actual),
                reported_loops=_fmt(loops), approximate_rows_times_loops=_fmt(work),
                approximate_actual_to_estimate_ratio=_fmt(ratio),
                observation=("not_executed" if loops == 0 else "unavailable" if ratio is None else "observed_ratio"))


def _plan_summary(plan: Plan, show: bool) -> dict[str, Any]:
    root = plan.nodes[()]
    result: dict[str, Any] = dict(capture=plan.capture, declared_complete=plan.complete,
                                  node_count=len(plan.nodes),
                                  node_kinds=dict(sorted(Counter(n.node_category for n in plan.nodes.values()).items())),
                                  root=_node_view(root, show), root_cardinality=_cardinality(root),
                                  phase_ms={key: _fmt(plan.phases.get(key)) for key in ("Planning Time", "Execution Time")},
                                  issues=plan.issues)
    if show:
        result["query_id"], result["scope_id"] = plan.query, plan.scope
    return result


def compare_plans(base: Plan, candidate: Plan, *, same_scope: bool = False,
                  show_identifiers: bool = False) -> dict[str, Any]:
    if type(same_scope) is not bool or type(show_identifiers) is not bool:
        raise DatabaseError("invalid scope or identifier option")
    comparable = same_scope and base.query == candidate.query and base.scope == candidate.scope and base.complete and candidate.complete
    header = dict(schema_version=1, mode="plan", advisory_only=True, scope_verified=False,
                  caller_declared_comparable=same_scope, base=_plan_summary(base, show_identifiers),
                  candidate=_plan_summary(candidate, show_identifiers), evidence_limits=_PLAN_LIMITS)
    if not comparable:
        return dict(header, status="inconclusive", partial=True, comparison=None,
                    note="Query identity, scope or completeness not established; summaries only.")
    mixed = base.capture != candidate.capture
    root_a, root_b = base.nodes[()], candidate.nodes[()]
    def changes(x: dict[str, Decimal], y: dict[str, Decimal], kinds: dict[str, str]) -> dict[str, Any]:
        return {k: _delta(x.get(k), y.get(k), unit) for k, unit in kinds.items() if k in x or k in y}
    phases = {key: _delta(base.phases.get(key), candidate.phases.get(key), "milliseconds")
              for key in ("Planning Time", "Execution Time")}
    actual_keys = {k for k in _METRICS if k.startswith("Actual ") or k == "Workers Launched" or k in _BUFFERS}
    metrics = {k: v for k, v in _METRICS.items() if not mixed or k not in actual_keys}
    root_metrics = changes(root_a.metrics, root_b.metrics, metrics)
    identity_a = Counter(n.identity for n in base.nodes.values())
    identity_b = Counter(n.identity for n in candidate.nodes.values())
    counts: Counter[str] = Counter()
    rows: list[dict[str, Any]] = []
    highlights: dict[str, list[tuple[Decimal, int, dict[str, Any]]]] = {
        key: [] for key in ("Actual Total Time", "Actual Loops", "Shared Read Blocks", "Total Cost", "Plan Rows")
    }
    intended_rows = 0
    for path in sorted(base.nodes.keys() | candidate.nodes.keys()):
        a, b = base.nodes.get(path), candidate.nodes.get(path)
        if a is None:
            status = "candidate_position_only"
        elif b is None:
            status = "base_position_only"
        elif a.identity != b.identity:
            status = "positional_operator_or_reference_changed"
        elif path and (identity_a[a.identity] > 1 or identity_b[b.identity] > 1 or any(
            prefix not in base.nodes or prefix not in candidate.nodes
            or base.nodes[prefix].identity != candidate.nodes[prefix].identity
            for prefix in (path[:i] for i in range(len(path)))
        )):
            status = "ambiguous_identity_or_ancestor"
        else:
            status = "matched_recorded_position"
        counts[status] += 1
        delta = changes(a.metrics, b.metrics, metrics) if a and b and status == "matched_recorded_position" else None
        if path and a and b and delta is not None:
            for metric, ranking in highlights.items():
                item = delta.get(metric)
                if item and item["direction"] == "increased":
                    change = Decimal(item["delta"])
                    ranking.append((change, b.slot, dict(base_slot=f"node-{a.slot}", candidate_slot=f"node-{b.slot}", **item)))
                    ranking.sort(key=lambda entry: (-entry[0], entry[1]))
                    del ranking[5:]
        if (status == "matched_recorded_position" and a and b and a.children == b.children and delta is not None
                and all(v["direction"] == "same" for v in delta.values())):
            continue
        intended_rows += 1
        if len(rows) < MAX_OUT:
            structure = ([field_name for i, field_name in enumerate(_IDENTITY_FIELDS)
                          if a.identity[i] != b.identity[i]] + (["child_count"] if a.children != b.children else [])
                         if a and b else None)
            rows.append(dict(status=status, base=_node_view(a, show_identifiers), candidate=_node_view(b, show_identifiers),
                             structural_fields_changed=structure, metric_changes=delta,
                             base_cardinality=_cardinality(a) if a else None,
                             candidate_cardinality=_cardinality(b) if b else None))
    omitted = intended_rows - len(rows)
    capped = omitted > 0
    return dict(header, status="observed", partial=bool(base.issues or candidate.issues or mixed
                                                          or counts["ambiguous_identity_or_ancestor"] or capped),
                comparison=dict(mixed_capture_modes=mixed, phase_changes=phases,
                                root_statement_metrics=root_metrics,
                                planning_buffer_changes=changes(base.planning_buffers, candidate.planning_buffers,
                                                                {k: "reported_planning_buffer_blocks" for k in _BUFFERS}),
                                node_status_counts=dict(sorted(counts.items())),
                                top_matched_node_increases={k: [item[2] for item in v] for k, v in highlights.items()},
                                node_changes=rows, retention_limited=capped, omitted_rows=omitted,
                                identity_note="Only same positional path, exact recorded identity, unique non-root identity "
                                "and unchanged ancestor identities are paired for metrics. Structural differences do not prove a trace match."))


@dataclass(frozen=True)
class Column:
    declared_type: Optional[str] = field(repr=False)
    not_null: Optional[bool]
    default_present: Optional[bool]
    kind: str
    pk: int


@dataclass(frozen=True)
class Index:
    unique: Optional[bool]
    definition: tuple[Any, ...] = field(repr=False)
    incomplete: bool


@dataclass
class Table:
    columns: dict[str, Column] = field(repr=False)
    indexes: dict[str, Index] = field(repr=False)
    constraints: set[tuple[Any, ...]] = field(repr=False)


@dataclass
class Schema:
    producer: str
    scope: str = field(repr=False)
    complete: bool
    tables: dict[tuple[str, str], Table] = field(repr=False)


def _unique_name(mapping: dict[str, Any], name: str, seen: set[str]) -> None:
    if name.casefold() in seen:
        raise DatabaseError("duplicate or ambiguous schema identifier")
    seen.add(name.casefold())


def _names(value: Any, allow_unknown: bool = False) -> tuple[Optional[str], ...]:
    values = _list(value, 512)
    return tuple(None if v is None and allow_unknown else _label(v) for v in values)


def _explicit(table: dict[str, Any]) -> Table:
    _shape(table, {"schema", "name", "columns", "indexes", "constraints"}, set(), "explicit table")
    columns: dict[str, Column] = {}
    indexes: dict[str, Index] = {}
    constraints = set()
    seen: set[str] = set()
    for raw in _list(table["columns"]):
        col = _shape(raw, {"name", "type", "not_null", "default_present"}, {"kind", "pk_position"}, "column")
        name = _label(col["name"])
        _unique_name(columns, name, seen)
        kind = col.get("kind", "regular")
        if kind not in ("regular", "hidden", "generated", "generated_virtual", "generated_stored", "unknown"):
            raise DatabaseError("unsupported column kind")
        typ = None if col["type"] is None else _label(col["type"], empty=True)
        columns[name] = Column(typ, _bool(col["not_null"], True), _bool(col["default_present"], True),
                               kind, _int(col.get("pk_position", 0)))
    ranks = sorted(c.pk for c in columns.values() if c.pk)
    if ranks != list(range(1, len(ranks) + 1)) or not columns:
        raise DatabaseError("missing columns or ambiguous primary-key ranks")
    seen.clear()
    for raw in _list(table["indexes"]):
        item = _shape(raw, {"name", "columns", "unique", "partial"}, set(), "index")
        name = _label(item["name"])
        _unique_name(indexes, name, seen)
        keys = _names(item["columns"], True)
        if not keys or any(k is not None and k not in columns for k in keys):
            raise DatabaseError("invalid explicit index column reference")
        unique, partial = _bool(item["unique"], True), _bool(item["partial"], True)
        indexes[name] = Index(unique, (keys, partial), partial is not False or None in keys or unique is None)
    for raw in _list(table["constraints"]):
        item = _shape(raw, {"kind", "columns"}, {"name", "target_table", "target_columns", "on_delete", "on_update"}, "constraint")
        kind = item["kind"]
        if kind not in ("primary_key", "unique", "foreign_key", "check", "unknown"):
            raise DatabaseError("unsupported explicit constraint kind")
        keys = _names(item["columns"], True)
        if any(k is not None and k not in columns for k in keys):
            raise DatabaseError("constraint references unknown column")
        constraint_name = _label(item["name"]) if "name" in item else None
        target = _label(item["target_table"]) if "target_table" in item else None
        target_cols = _names(item["target_columns"], True) if "target_columns" in item else ()
        if kind == "foreign_key" and (not keys or target is None or len(target_cols) != len(keys)):
            raise DatabaseError("invalid foreign-key declaration")
        actions = tuple(_label(item[k]) if k in item else None for k in ("on_delete", "on_update"))
        entry = (kind, constraint_name, keys, target, target_cols, actions)
        if entry in constraints:
            raise DatabaseError("duplicate explicit constraint declaration")
        constraints.add(entry)
    return Table(columns, indexes, constraints)


def _sqlite(table: dict[str, Any]) -> Table:
    _shape(table, {"schema", "name", "table_xinfo", "index_list", "index_xinfo", "foreign_key_list"}, set(), "SQLite table")
    columns: dict[str, Column] = {}
    indexes: dict[str, Index] = {}
    constraints: set[tuple[Any, ...]] = set()
    ids: dict[int, str] = {}
    pk: dict[int, str] = {}
    seen: set[str] = set()
    for raw in _list(table["table_xinfo"]):
        item = _shape(raw, {"cid", "name", "type", "notnull", "dflt_value", "pk", "hidden"}, set(), "table_xinfo row")
        name = _label(item["name"])
        _unique_name(columns, name, seen)
        cid, position = _int(item["cid"]), _int(item["pk"])
        if cid in ids or position and position in pk:
            raise DatabaseError("duplicate SQLite column position or primary-key rank")
        ids[cid] = name
        if position:
            pk[position] = name
        if item["dflt_value"] is not None and not isinstance(item["dflt_value"], str):
            raise DatabaseError("invalid SQLite default metadata")
        hidden = _int(item["hidden"], 0, 3)
        columns[name] = Column(_label(item["type"], empty=True), _bit(item["notnull"]),
                               item["dflt_value"] is not None, ("regular", "hidden", "generated_virtual", "generated_stored")[hidden], position)
    if not columns:
        raise DatabaseError("SQLite table_xinfo has no supplied columns")
    if pk:
        if sorted(pk) != list(range(1, len(pk) + 1)):
            raise DatabaseError("invalid SQLite primary-key ranks")
        constraints.add(("primary_key", tuple(pk[k] for k in sorted(pk))))
    details = _obj(table["index_xinfo"])
    seen.clear()
    sequences: set[int] = set()
    for raw in _list(table["index_list"]):
        item = _shape(raw, {"seq", "name", "unique", "origin", "partial"}, set(), "index_list row")
        name = _label(item["name"])
        _unique_name(indexes, name, seen)
        seq = _int(item["seq"])
        if seq in sequences or name not in details or item["origin"] not in ("c", "u", "pk"):
            raise DatabaseError("invalid or missing SQLite index metadata")
        sequences.add(seq)
        unique, partial = _bit(item["unique"]), _bit(item["partial"])
        if item["origin"] in ("u", "pk") and not unique:
            raise DatabaseError("SQLite constraint index is not marked unique")
        keys = {}
        positions = set()
        for iraw in _list(details[name], 512):
            ix = _shape(iraw, {"seqno", "cid", "name", "desc", "coll", "key"}, set(), "index_xinfo row")
            seqno, cid = _int(ix["seqno"]), _int(ix["cid"], -2)
            if seqno in positions:
                raise DatabaseError("duplicate SQLite index position")
            positions.add(seqno)
            key = _bit(ix["key"])
            desc = _bit(ix["desc"])
            coll = _label(ix["coll"], empty=True) if ix["coll"] is not None else None
            if cid >= 0:
                if ids.get(cid) != ix["name"] or cid not in ids:
                    raise DatabaseError("inconsistent SQLite index column reference")
                value: tuple[str, Optional[str]] = ("column", ids[cid])
            elif ix["name"] is None:
                value = ("rowid" if cid == -1 else "expression", None)
            else:
                raise DatabaseError("invalid SQLite index expression reference")
            if key:
                keys[seqno] = (value, desc, coll)
        if not keys:
            raise DatabaseError("SQLite index has no recorded key columns")
        ordered = tuple(keys[k] for k in sorted(keys))
        incomplete = partial or any(k[0][0] != "column" for k in ordered)
        indexes[name] = Index(unique, (ordered, partial, item["origin"]), incomplete)
        if item["origin"] == "u":
            entry = ("unique", ordered)
            if entry in constraints:
                raise DatabaseError("ambiguous duplicate SQLite unique constraint shape")
            constraints.add(entry)
    if set(details) != set(indexes):
        raise DatabaseError("SQLite index-list and index-xinfo records disagree")
    fk: dict[int, dict[int, tuple[Any, ...]]] = {}
    for raw in _list(table["foreign_key_list"]):
        item = _shape(raw, {"id", "seq", "table", "from", "to", "on_update", "on_delete", "match"},
                      set(), "foreign_key_list row")
        num, seq = _int(item["id"]), _int(item["seq"])
        source = _label(item["from"])
        if source not in columns or seq in fk.setdefault(num, {}):
            raise DatabaseError("invalid SQLite foreign-key column or position")
        fk[num][seq] = (source, _label(item["table"]), None if item["to"] is None else _label(item["to"]),
                        _label(item["on_update"]), _label(item["on_delete"]), _label(item["match"]))
    for rows in fk.values():
        if sorted(rows) != list(range(len(rows))):
            raise DatabaseError("inconsistent SQLite foreign-key positions")
        ordered_fk = tuple(rows[k] for k in sorted(rows))
        if len({(r[1], *r[3:]) for r in ordered_fk}) != 1:
            raise DatabaseError("inconsistent SQLite foreign-key metadata")
        entry = ("foreign_key", ordered_fk)
        if entry in constraints:
            raise DatabaseError("ambiguous duplicate foreign-key shape")
        constraints.add(entry)
    return Table(columns, indexes, constraints)


def parse_schema(data: bytes) -> Schema:
    root = _shape(_json(data), {"schema_version", "producer", "scope_id", "complete", "tables"}, set(), "schema inventory")
    _version(root["schema_version"])
    producer = root["producer"]
    if producer not in ("explicit-v1", "sqlite-pragma-v1"):
        raise DatabaseError("unsupported schema inventory producer")
    scope = _id(root["scope_id"])
    complete = _bool(root["complete"])
    assert complete is not None
    tables = {}
    seen = set()
    count = 0
    for raw in _list(root["tables"], MAX_TABLES):
        item = _obj(raw)
        key = (_label(item.get("schema")), _label(item.get("name")))
        canonical = tuple(v.casefold() for v in key)
        if canonical in seen:
            raise DatabaseError("duplicate or ambiguous table identity")
        seen.add(canonical)
        table = _sqlite(item) if producer == "sqlite-pragma-v1" else _explicit(item)
        count += len(table.columns) + len(table.indexes) + len(table.constraints)
        if count > MAX_SCHEMA_ROWS:
            raise DatabaseError("schema inventory record budget exceeded")
        tables[key] = table
    return Schema(producer, scope, complete, tables)


def _schema_stats(schema: Schema) -> dict[str, Any]:
    return dict(producer=schema.producer, declared_complete=schema.complete, tables=len(schema.tables),
                columns=sum(len(t.columns) for t in schema.tables.values()), indexes=sum(len(t.indexes) for t in schema.tables.values()),
                reported_constraints=sum(len(t.constraints) for t in schema.tables.values()),
                incomplete_index_definitions=sum(i.incomplete for t in schema.tables.values() for i in t.indexes.values()),
                unknown_column_declarations=sum(c.not_null is None or c.declared_type is None or c.default_present is None
                                                for t in schema.tables.values() for c in t.columns.values()),
                unverified_constraint_semantics=True)


def compare_schemas(base: Schema, candidate: Schema, *, same_scope: bool = False,
                    show_identifiers: bool = False) -> dict[str, Any]:
    if type(same_scope) is not bool or type(show_identifiers) is not bool:
        raise DatabaseError("invalid scope or identifier option")
    result: dict[str, Any] = dict(schema_version=1, mode="schema", advisory_only=True, scope_verified=False,
                                  base=_schema_stats(base), candidate=_schema_stats(candidate), evidence_limits=_SCHEMA_LIMITS)
    if not same_scope or base.scope != candidate.scope or base.producer != candidate.producer:
        return dict(result, status="inconclusive", partial=True, findings=None, note="Schema scope or producer identity not established.")
    if show_identifiers:
        result["scope_id"] = base.scope
    left, right = base.tables, candidate.tables
    counts: Counter[str] = Counter()
    priorities = ("breaking_candidate", "review", "inconclusive", "additive")
    buckets: dict[str, list[dict[str, Any]]] = {k: [] for k in priorities}

    def emit(status: str, code: str, table_slot: int, key: tuple[str, str], description: str,
             field_slot: Optional[int] = None, identity: Optional[str] = None) -> None:
        counts[status] += 1
        if len(buckets[status]) >= MAX_OUT:
            return
        row: dict[str, Any] = dict(status=status, code=code, table=f"table-{table_slot}", observation=description)
        if field_slot is not None:
            row["field"] = f"{'index' if code.startswith('index_') else 'column'}-{field_slot}"
        if show_identifiers:
            row["identifiers"] = dict(schema=key[0], table=key[1], field=identity)
        buckets[status].append(row)

    left_case = {tuple(p.casefold() for p in k): k for k in left}
    right_case = {tuple(p.casefold() for p in k): k for k in right}
    for table_slot, key in enumerate(sorted(left.keys() | right.keys()), 1):
        a, b = left.get(key), right.get(key)
        if a is None or b is None:
            missing = b is None
            complete = candidate.complete if missing else base.complete
            if tuple(p.casefold() for p in key) in (right_case if missing else left_case):
                emit("inconclusive", "possible_table_spelling_or_identity_change", table_slot, key,
                     "Case-related table identity appears on the other side; no rename inferred.")
                continue
            emit(("breaking_candidate" if missing else "additive") if complete else "inconclusive",
                 "table_removed" if missing and complete else "table_added" if complete else "table_only_in_supplied_inventory",
                 table_slot, key, "Documented table identity is present on only one supplied side; rename and runtime state not inferred.")
            continue
        a_case = {n.casefold() for n in a.columns}
        b_case = {n.casefold() for n in b.columns}
        for field_slot, name in enumerate(sorted(a.columns.keys() | b.columns.keys()), 1):
            old, new = a.columns.get(name), b.columns.get(name)
            def column_note(status: str, code: str, message: str, slot: int = table_slot,
                            table_key: tuple[str, str] = key, fs: int = field_slot, identifier: str = name) -> None:
                emit(status, code, slot, table_key, message, fs, identifier)
            if old is None or new is None:
                missing = new is None
                complete = candidate.complete if missing else base.complete
                if name.casefold() in (b_case if missing else a_case):
                    column_note("inconclusive", "possible_column_spelling_or_identity_change",
                                "Case-related column identity occurs on the other side; no rename inferred.")
                elif not complete:
                    column_note("inconclusive", "column_only_in_supplied_inventory", "Column present on only one incomplete side.")
                elif missing:
                    column_note("breaking_candidate" if old is not None and old.kind == "regular" else "review",
                                "column_removed", "Documented column removed; consumers may depend on it.")
                elif new is not None:
                    if new.kind != "regular" or new.not_null is None or new.default_present is None:
                        status = "inconclusive"
                    elif new.not_null:
                        status = "review" if new.default_present else "breaking_candidate"
                    else:
                        status = "additive"
                    column_note(status, "column_added", "New documented column; generated/default and insert compatibility require review.")
                continue
            if old.declared_type != new.declared_type:
                column_note("inconclusive" if None in (old.declared_type, new.declared_type) else "review",
                            "column_type_changed", "Declared type changed; coercion and effective compatibility not evaluated.")
            if old.not_null != new.not_null:
                column_note("inconclusive" if None in (old.not_null, new.not_null) else
                            "breaking_candidate" if new.not_null else "review",
                            "column_nullability_changed", "Declared not-null flag changed; actual nullability and existing data unverified.")
            if old.pk != new.pk:
                column_note("review", "column_primary_key_position_changed",
                            "Recorded primary-key position changed; runtime integrity and compatibility unverified.")
            if old.default_present != new.default_present or old.kind != new.kind:
                column_note("review", "column_metadata_changed", "Default presence or generated/hidden declaration changed; expression semantics unknown.")
        a_index_case = {n.casefold() for n in a.indexes}
        b_index_case = {n.casefold() for n in b.indexes}
        for field_slot, name in enumerate(sorted(a.indexes.keys() | b.indexes.keys()), 1):
            x, y = a.indexes.get(name), b.indexes.get(name)
            if x is None or y is None:
                complete = candidate.complete if y is None else base.complete
                alias = name.casefold() in (b_index_case if y is None else a_index_case)
                available = x if x is not None else y
                emit("review" if complete and not alias and available and not available.incomplete else "inconclusive",
                     "index_inventory_changed", table_slot, key,
                     "Index identity appears only on one supplied side; actual availability/performance not established.", field_slot, name)
            elif x != y:
                emit("inconclusive" if x.incomplete or y.incomplete else
                     "breaking_candidate" if x.unique is False and y.unique is True else "review",
                     "index_definition_changed", table_slot, key,
                     "Recorded index metadata changed; predicate/expression semantics, uniqueness enforcement and query effects unverified.", field_slot, name)
            elif x.incomplete or y.incomplete:
                emit("inconclusive", "index_definition_partial", table_slot, key,
                     "Recorded index definition is incomplete; unchanged metadata does not establish unchanged index.", field_slot, name)
        if any(c[0] in ("check", "unknown") for c in a.constraints | b.constraints):
            emit("inconclusive", "constraint_semantics_unavailable", table_slot, key,
                 "CHECK or unknown constraint expressions are not represented by this inventory.")
        removed, added = a.constraints - b.constraints, b.constraints - a.constraints
        for kind, items, complete in (("constraint_records_removed", removed, candidate.complete),
                                      ("constraint_records_added", added, base.complete)):
            if items:
                emit("review" if complete else "inconclusive", kind, table_slot, key,
                     f"{len(items)} recorded constraint shapes appear on only one side; effects and equivalence unverified.")
    rows = [row for status in priorities for row in buckets[status]][:MAX_OUT]
    omitted = sum(counts.values()) - len(rows)
    return dict(result, status="observed", partial=bool(omitted or not base.complete or not candidate.complete
                                                         or counts["inconclusive"] or result["base"]["unknown_column_declarations"]
                                                         or result["candidate"]["unknown_column_declarations"]
                                                         or result["base"]["incomplete_index_definitions"]
                                                         or result["candidate"]["incomplete_index_definitions"]),
                finding_counts={s: counts[s] for s in priorities}, findings=rows, omitted_findings=omitted)


class _Parser(argparse.ArgumentParser):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs["allow_abbrev"] = False
        super().__init__(*args, **kwargs)

    def error(self, message: str) -> NoReturn:
        super().error("invalid arguments; see --help (input identifiers withheld)")


def _stdout_is_pipe() -> bool:
    try:
        return stat.S_ISFIFO(os.fstat(sys.stdout.fileno()).st_mode)
    except (AttributeError, OSError, ValueError):
        return False


def _broken_stdout_error(error: OSError, pipe: bool) -> bool:
    # Windows CRT can report EINVAL instead of EPIPE for a closed pipe.
    # Only translate these Windows codes when stdout was a pipe handle.
    return (isinstance(error, BrokenPipeError) or error.errno == errno.EPIPE
            or os.name == "nt" and pipe and (
                error.errno == errno.EINVAL or getattr(error, "winerror", None) in (109, 232, 233)))


def _discard_failed_stdout() -> None:
    """Retire the unusable buffered output before interpreter shutdown."""
    old = sys.stdout
    sink = open(os.devnull, "w", encoding="utf-8")
    with contextlib.suppress(AttributeError, OSError, ValueError):
        os.dup2(sink.fileno(), old.fileno())
    with contextlib.suppress(OSError, ValueError):
        old.flush()
    # On Windows, dup2 alone need not repair the existing wrapper/handle.
    # Replacing both references prevents shutdown from retrying its flush.
    sys.stdout = sink
    if sys.__stdout__ is old:
        sys.__stdout__ = sink  # type: ignore[misc]
    with contextlib.suppress(OSError, ValueError):
        old.close()


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _Parser(prog="coverwhy-database-changes", description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    for mode in ("plan", "schema"):
        cmd = commands.add_parser(mode, help="compare two explicit saved " + mode + " wrappers")
        cmd.add_argument("base")
        cmd.add_argument("candidate")
        cmd.add_argument("--same-scope", action="store_true", help="assert comparable explicit query or schema scope")
        cmd.add_argument("--show-identifiers", action="store_true", help="include selected private object identifiers")
        cmd.add_argument("--json", action="store_true", help="versioned structured evidence")
    args = parser.parse_args(argv)
    try:
        if args.mode == "plan":
            report = compare_plans(parse_plan(_read(args.base)), parse_plan(_read(args.candidate)),
                                   same_scope=args.same_scope, show_identifiers=args.show_identifiers)
        else:
            report = compare_schemas(parse_schema(_read(args.base)), parse_schema(_read(args.candidate)),
                                     same_scope=args.same_scope, show_identifiers=args.show_identifiers)
    except DatabaseError as exc:
        print(f"coverwhy-database-changes: {exc}", file=sys.stderr)
        return 2
    if args.json:
        output = json.dumps(report, ensure_ascii=True, indent=2, allow_nan=False)
    else:
        lines = [f"Advisory saved database {report['mode']} evidence; {report['status']}."]
        if report["mode"] == "plan":
            lines.append(f"Nodes: {report['base']['node_count']} -> {report['candidate']['node_count']}.")
            if args.show_identifiers:
                lines.append(json.dumps({side: {k: report[side][k] for k in ("query_id", "scope_id")} for side in ("base", "candidate")}, ensure_ascii=True))
            comparison = report["comparison"]
            if comparison is not None:
                for phase, item in comparison["phase_changes"].items():
                    lines.append(f"{phase}: {item['base']} -> {item['candidate']} ms ({item['direction']}).")
                for key, item in comparison["root_statement_metrics"].items():
                    if item["direction"] != "same":
                        lines.append(f"Root {key}: {item['base']} -> {item['candidate']} ({item['unit']}).")
                lines.append("Node observations: " + ", ".join(f"{k}={v}" for k, v in comparison["node_status_counts"].items()))
                for row in comparison["node_changes"][:5]:
                    left, right = row["base"], row["candidate"]
                    lines.append(f"- {row['status']}: {left['node_kind'] if left else 'not supplied'} -> "
                                 f"{right['node_kind'] if right else 'not supplied'}.")
                    if args.show_identifiers:
                        lines.append("  " + json.dumps({"base": left.get("identifiers") if left else None,
                                                       "candidate": right.get("identifiers") if right else None}, ensure_ascii=True))
                for metric, rankings in comparison["top_matched_node_increases"].items():
                    if rankings:
                        item = rankings[0]
                        lines.append(f"Largest observed matched-node increase for {metric}: {item['candidate_slot']} "
                                     f"+{item['delta']} {item['unit']} (not an exclusive or causal cost).")
                lines.append(comparison["identity_note"])
        else:
            lines.append(f"Tables: {report['base']['tables']} -> {report['candidate']['tables']}.")
            if report["findings"] is not None:
                lines.append(", ".join(f"{k}={v}" for k, v in report["finding_counts"].items()))
                for row in report["findings"][:20]:
                    line = f"- {row['status']} / {row['table']}: {row['observation']}"
                    if "identifiers" in row:
                        line += " " + json.dumps(row["identifiers"], ensure_ascii=True)
                    lines.append(line)
        if report.get("note"):
            lines.append(report["note"])
        if report["partial"]:
            lines.append("Partial or uncertain evidence; use --json for retained details.")
        lines.extend(report["evidence_limits"])
        output = "\n".join(lines)
    pipe = _stdout_is_pipe()
    try:
        print(output, flush=True)
    except OSError as exc:
        _discard_failed_stdout()
        if not _broken_stdout_error(exc, pipe):
            print("coverwhy-database-changes: Cannot write report output.", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
