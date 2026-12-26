"""Offline build-rebuild and cache evidence diagnostic for saved Ninja v5 logs.

No build execution, filesystem target inspection, build script parsing, cache
access, network, inference of causation, or default gate. Optional graph and
cache observations are explicit caller-normalized saved manifests.
"""
from __future__ import annotations

import argparse
from collections import Counter
import contextlib
from dataclasses import dataclass
import errno
import json
from math import gcd
import os
import re
import stat
import sys
from typing import Any, NoReturn, Optional, Sequence

from job_health import InputError as JsonInputError, load_json
from log_input import LogInputError
from log_input_extended import _bounded_read, _open_regular

MAX_BYTES = 8 * 1024 * 1024
MAX_ROWS = 100_000
MAX_OUTPUTS = 40_000
MAX_LINE_BYTES = 8_192
MAX_ID_BYTES = 2_048
MAX_MS = (1 << 31) - 1
MAX_TIMESTAMP = (1 << 63) - 1
MIN_TIMESTAMP = -(1 << 63)
MAX_GRAPH_TARGETS = 20_000
MAX_GRAPH_INPUTS = 40_000
MAX_EDGES = 100_000
MAX_CACHE_RECORDS = 100_000
TOP = 30
_UINT = re.compile(r"[0-9]{1,10}\Z", re.ASCII)
_TIMESTAMP = re.compile(r"-?[0-9]{1,19}\Z", re.ASCII)
_HASH = re.compile(r"[0-9a-fA-F]{1,16}\Z", re.ASCII)
_EDGE_KINDS = {"explicit", "implicit", "order_only"}
_CACHE_STATES = ("hit", "miss", "invalidated", "bypassed", "unknown")
_BASIS = (
    "Ninja v5 records are output records from saved logs, not invocation boundaries, build commands, or unique executions. "
    "Logs may append, recompact or be replaced; only an exact prefix with caller-declared same lineage permits appended-record observations. "
    "An absent output record is not proof that a target was deleted, skipped, cached, or failed. "
    "Command hash values are opaque; comparisons across explicitly compatible producer/hash context are observations, not command or cause proof. "
    "Per-output elapsed milliseconds are recorded relative times; multi-output commands may repeat intervals and distinct commands may coincide. "
    "No interval sum is CPU work or full-build wall time. A single-invocation timeline needs caller attestation and consistent records. "
    "Graph and cache data are separate caller-declared evidence; no graph, missing file, cache hit/miss or invalidation is inferred from log absence. "
    "No private target names, paths, hashes, cache keys, producer IDs or scope IDs are rendered. Review counts before sharing."
)


class InputError(ValueError):
    """Fixed safe diagnostics."""


@dataclass(frozen=True)
class Record:
    start_ms: int
    end_ms: int
    restat: int
    output: str
    command_hash: int
    line: int

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms

    def identity(self) -> tuple[int, int, int, str, int]:
        return self.start_ms, self.end_ms, self.restat, self.output, self.command_hash


@dataclass
class BuildLog:
    records: list[Record]
    outputs: dict[str, list[Record]]


@dataclass
class Graph:
    complete: bool
    targets: dict[str, list[tuple[str, str]]]
    inputs: dict[str, Optional[bool]]


@dataclass(frozen=True)
class CacheRecord:
    id: str
    target: str
    outcome: str
    key_id: Optional[str]
    position: int


@dataclass
class Cache:
    complete: bool
    source_id: str
    schema_id: str
    records: dict[str, CacheRecord]


@dataclass
class Metadata:
    scope_id: str
    complete_log: bool
    single_invocation: bool
    lineage_id: Optional[str]
    hash_context_id: Optional[str]
    graph: Optional[Graph]
    cache: Optional[Cache]


def _require(valid: bool, message: str) -> None:
    if not valid:
        raise InputError(message)


def _object(value: Any, required: set[str], optional: Optional[set[str]] = None) -> dict[str, Any]:
    if not isinstance(value, dict) or not required <= set(value) <= required | (optional or set()):
        raise InputError("Unexpected normalized build evidence fields.")
    return value


def _identifier(value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_ID_BYTES or any(
        ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in value
    ):
        raise InputError("Output or private identity must be bounded nonblank text without controls.")
    if len(value.encode("utf-8")) > MAX_ID_BYTES:
        raise InputError("Private identity exceeds byte limit.")
    return value


def _boolean(value: Any) -> bool:
    if type(value) is not bool:
        raise InputError("Expected explicit boolean evidence declaration.")
    return value


def _ms(value: str) -> int:
    if not _UINT.fullmatch(value):
        raise InputError("Ninja start/end milliseconds must be bounded nonnegative integers.")
    result = int(value)
    if result > MAX_MS:
        raise InputError("Ninja elapsed field exceeds signed 32-bit range.")
    return result


def _restat(value: str) -> int:
    if not _TIMESTAMP.fullmatch(value):
        raise InputError("Ninja restat/mtime field must be a bounded signed integer.")
    result = int(value)
    if not MIN_TIMESTAMP <= result <= MAX_TIMESTAMP:
        raise InputError("Ninja restat/mtime field exceeds signed 64-bit range.")
    return result


def parse_ninja(raw: bytes) -> BuildLog:
    if len(raw) > MAX_BYTES:
        raise InputError("Ninja log exceeds 8 MiB.")
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        raise InputError("Expected a UTF-8 Ninja v5 log.") from None
    # Native writes newline-terminated tab-separated records. A truncated tail
    # is not silently ignored because it would misstate the inventory.
    if not text.endswith("\n"):
        raise InputError("Ninja log has no complete final record/header.")
    if text.count("\n") > MAX_ROWS+1:
        raise InputError("Ninja log exceeds 100,000 records.")
    lines = text[:-1].split("\n")
    if not lines or lines[0].removesuffix("\r") != "# ninja log v5":
        raise InputError("Only explicitly versioned Ninja log v5 is supported.")
    if len(lines)-1 > MAX_ROWS:
        raise InputError("Ninja log exceeds 100,000 records.")
    records = []
    outputs: dict[str, list[Record]] = {}
    for index, row in enumerate(lines[1:], 2):
        line = row.removesuffix("\r")
        if len(line.encode("utf-8")) > MAX_LINE_BYTES:
            raise InputError("Ninja record exceeds line byte limit.")
        parts = line.split("\t")
        if len(parts) != 5:
            raise InputError("Ninja v5 requires five tab-separated fields.")
        start, end = _ms(parts[0]), _ms(parts[1])
        if end < start:
            raise InputError("Ninja end precedes start; no partial result.")
        stamp = _restat(parts[2])
        name = _identifier(parts[3])
        if not _HASH.fullmatch(parts[4]):
            raise InputError("Ninja command hash must be bounded hexadecimal.")
        rec = Record(start, end, stamp, name, int(parts[4], 16), index)
        outputs.setdefault(name, []).append(rec)
        if len(outputs) > MAX_OUTPUTS:
            raise InputError("Ninja log exceeds unique output limit.")
        records.append(rec)
    return BuildLog(records, outputs)


def read_ninja(path: str) -> BuildLog:
    if path == "-":
        if sys.stdin.isatty():
            raise InputError("Redirect a saved Ninja log to standard input.")
        stream = getattr(sys.stdin, "buffer", None)
        if stream is None:
            raise InputError("Expected piped log bytes.")
        raw = _bounded_read(stream, MAX_BYTES)
    else:
        with _open_regular(path) as (stream, info):
            if info.st_size > MAX_BYTES:
                raise LogInputError("Ninja log exceeds 8 MiB.")
            raw = _bounded_read(stream, MAX_BYTES)
    return parse_ninja(raw)


def _parse_graph(value: Any) -> Graph:
    root = _object(value, {"complete", "targets", "inputs"})
    complete = _boolean(root["complete"])
    rows, nodes = root["targets"], root["inputs"]
    _require(isinstance(rows, list) and len(rows) <= MAX_GRAPH_TARGETS, "Graph target count exceeds limit.")
    _require(isinstance(nodes, list) and len(nodes) <= MAX_GRAPH_INPUTS, "Graph input count exceeds limit.")
    targets: dict[str, list[tuple[str, str]]] = {}
    edges = 0
    for raw in rows:
        row = _object(raw, {"output", "dependencies"})
        output = _identifier(row["output"])
        _require(output not in targets, "Duplicate declared graph target identity.")
        deps = row["dependencies"]
        _require(isinstance(deps, list) and len(deps) <= MAX_EDGES, "Invalid declared dependency list.")
        selected = []
        seen: set[str] = set()
        for val in deps:
            item = _object(val, {"input", "kind"})
            dep = _identifier(item["input"])
            kind = item["kind"]
            _require(isinstance(kind, str) and kind in _EDGE_KINDS, "Unsupported declared dependency kind.")
            _require(dep not in seen, "Duplicate or ambiguous dependency identity on one target.")
            seen.add(dep)
            selected.append((dep, kind))
            edges += 1
            _require(edges <= MAX_EDGES, "Graph edge count exceeds limit.")
        targets[output] = selected
    inputs: dict[str, Optional[bool]] = {}
    for raw in nodes:
        row = _object(raw, {"input", "present"})
        name = _identifier(row["input"])
        _require(name not in inputs and name not in targets, "Duplicate or ambiguous graph input identity.")
        present = row["present"]
        inputs[name] = None if present is None else _boolean(present)
    return Graph(complete, targets, inputs)


def _parse_cache(value: Any) -> Cache:
    root = _object(value, {"complete", "source_id", "schema_id", "records"})
    complete = _boolean(root["complete"])
    source, schema = _identifier(root["source_id"]), _identifier(root["schema_id"])
    rows = root["records"]
    _require(isinstance(rows, list) and len(rows) <= MAX_CACHE_RECORDS, "Cache record count exceeds limit.")
    records = {}
    for position, raw in enumerate(rows, 1):
        row = _object(raw, {"id", "target", "outcome"}, {"key_id"})
        identity, target = _identifier(row["id"]), _identifier(row["target"])
        _require(identity not in records, "Duplicate cache observation identity.")
        outcome = row["outcome"]
        _require(isinstance(outcome, str) and outcome in _CACHE_STATES, "Unsupported explicit cache outcome.")
        key = _identifier(row["key_id"]) if "key_id" in row else None
        records[identity] = CacheRecord(identity, target, outcome, key, position)
    return Cache(complete, source, schema, records)


def parse_metadata(value: Any) -> Metadata:
    obj = _object(value, {"version", "scope_id", "log_complete", "single_invocation"},
                  {"lineage_id", "hash_context_id", "graph", "cache"})
    _require(type(obj["version"]) is int and obj["version"] == 1, "Expected build evidence manifest version 1.")
    return Metadata(_identifier(obj["scope_id"]), _boolean(obj["log_complete"]), _boolean(obj["single_invocation"]),
                    _identifier(obj["lineage_id"]) if "lineage_id" in obj else None,
                    _identifier(obj["hash_context_id"]) if "hash_context_id" in obj else None,
                    _parse_graph(obj["graph"]) if "graph" in obj else None,
                    _parse_cache(obj["cache"]) if "cache" in obj else None)


def _slots(a: BuildLog, b: BuildLog, am: Optional[Metadata], bm: Optional[Metadata]) -> dict[str, int]:
    names = dict.fromkeys((*a.outputs, *b.outputs))
    for meta in (am, bm):
        if meta is None:
            continue
        if meta.graph is not None:
            for target, deps in meta.graph.targets.items():
                names.setdefault(target, None)
                for dep, _ in deps:
                    names.setdefault(dep, None)
            for name in meta.graph.inputs:
                names.setdefault(name, None)
        if meta.cache is not None:
            for item in meta.cache.records.values():
                names.setdefault(item.target, None)
    return {name: i for i, name in enumerate(names, 1)}


def _rank(records: list[Record], slots: dict[str, int]) -> dict[str, Any]:
    result = sorted(records, key=lambda row: (-row.duration_ms, row.line))
    return {"total_available": len(result), "rows": [
        {"output_slot": slots[r.output], "log_line": r.line, "start_ms": r.start_ms,
         "end_ms": r.end_ms, "elapsed_ms": r.duration_ms} for r in result[:TOP]
    ]}


def _timeline(log: BuildLog, meta: Optional[Metadata]) -> dict[str, Any]:
    base: dict[str, Any] = {"status": "single_invocation_unverified", "span_ms": None, "covered_interval_ms": None,
                            "overlapping_output_interval_ms": None, "peak_overlapping_output_records": None}
    if meta is None or not meta.single_invocation:
        return base
    if any(len(rows) > 1 for rows in log.outputs.values()) or any(
        a.end_ms > b.end_ms for a, b in zip(log.records, log.records[1:])
    ):
        base["status"] = "single_invocation_declaration_conflicts_with_record_order_or_repeats"
        return base
    if not log.records:
        base["status"] = "no_observed_output_intervals"
        return base
    start = min(row.start_ms for row in log.records)
    end = max(row.end_ms for row in log.records)
    events: dict[int, int] = {}
    for record in log.records:
        if record.start_ms != record.end_ms:
            events[record.start_ms] = events.get(record.start_ms, 0) + 1
            events[record.end_ms] = events.get(record.end_ms, 0) - 1
    previous = start
    union = overlap = active = peak = 0
    for stamp in sorted(events):
        if active:
            union += stamp - previous
        if active >= 2:
            overlap += stamp - previous
        active += events[stamp]
        peak = max(peak, active)
        previous = stamp
    return {"status": "caller_attested_observed_output_intervals", "span_ms": end-start, "covered_interval_ms": union,
            "overlapping_output_interval_ms": overlap, "peak_overlapping_output_records": peak,
            "caller_declared_complete_log": meta.complete_log,
            "basis": "Intervals are output records, not distinct independent commands or a complete build duration."}


def _coincident(log: BuildLog) -> int:
    # Distinct outputs can share command hash/time/restat values from one
    # multi-output edge or from coincident independent commands. Do not merge.
    group: dict[tuple[int, int, int, int], set[str]] = {}
    for row in log.records:
        group.setdefault((row.start_ms, row.end_ms, row.restat, row.command_hash), set()).add(row.output)
    return sum(len(names) > 1 for names in group.values())


def _summarize(log: BuildLog, metadata: Optional[Metadata], slots: dict[str, int]) -> dict[str, Any]:
    recent = [rows[-1] for rows in log.outputs.values()]
    repeated = [rows for rows in log.outputs.values() if len(rows) > 1]
    repeated_same_row = sum(len(rows)-len({r.identity() for r in rows}) for rows in repeated)
    return {"records": len(log.records), "unique_observed_outputs": len(log.outputs),
            "outputs_with_repeated_records": len(repeated), "extra_records_for_repeated_outputs": len(log.records)-len(log.outputs),
            "indistinguishable_repeated_rows": repeated_same_row,
            "coincident_distinct_output_record_groups": _coincident(log),
            "caller_declared_complete_log": metadata.complete_log if metadata is not None else None,
            "longest_latest_output_intervals": _rank(recent, slots),
            "timeline": _timeline(log, metadata)}


def _append_report(a: BuildLog, b: BuildLog, am: Optional[Metadata], bm: Optional[Metadata], slots: dict[str, int]) -> dict[str, Any]:
    exact_prefix = len(a.records) <= len(b.records) and all(
        x.identity() == y.identity() for x, y in zip(a.records, b.records))
    attested = am is not None and bm is not None and am.scope_id == bm.scope_id and am.lineage_id is not None and am.lineage_id == bm.lineage_id
    result: dict[str, Any] = {"exact_record_prefix": exact_prefix, "caller_declared_same_lineage": bool(attested),
                            "status": "lineage_unverified", "appended_records": None,
                            "newly_observed_output_slots": None, "previously_observed_output_slots": None,
                            "outputs_repeated_within_suffix": None, "longest_appended_records": None}
    if not attested:
        return result
    if not exact_prefix:
        result["status"] = "prefix_conflict_rewrite_compaction_or_different_history"
        return result
    suffix = b.records[len(a.records):]
    counts = Counter(row.output for row in suffix)
    previously = [slots[name] for name in counts if name in a.outputs]
    newly = [slots[name] for name in counts if name not in a.outputs]
    result.update(status="caller_attested_exact_prefix_observed_suffix", appended_records=len(suffix),
                  newly_observed_output_slots={"count": len(newly), "slots": sorted(newly)[:TOP]},
                  previously_observed_output_slots={"count": len(previously), "slots": sorted(previously)[:TOP]},
                  outputs_repeated_within_suffix=sum(count > 1 for count in counts.values()),
                  longest_appended_records=_rank(suffix, slots))
    return result


def _scope(am: Optional[Metadata], bm: Optional[Metadata]) -> str:
    if am is None or bm is None:
        return "scope_unverified"
    return "caller_declared_scope_agrees" if am.scope_id == bm.scope_id else "declared_scope_conflict"


def _hash_context(am: Optional[Metadata], bm: Optional[Metadata]) -> bool:
    return bool(am is not None and bm is not None and am.scope_id == bm.scope_id and am.hash_context_id is not None and
                am.hash_context_id == bm.hash_context_id)


def _output_comparison(a: BuildLog, b: BuildLog, slots: dict[str, int], scope: str, compatible_hash: bool) -> dict[str, Any]:
    counts: Counter[str] = Counter({key: 0 for key in ("present_in_both", "only_before_records", "only_after_records",
                                                      "scope_conflict_pairs", "latest_record_hash_value_changed",
                                                      "compatible_hash_value_changed", "latest_duration_increased",
                                                      "latest_duration_decreased", "latest_duration_equal")})
    changes = []
    for name in dict.fromkeys((*a.outputs, *b.outputs)):
        left, right = a.outputs.get(name), b.outputs.get(name)
        row: dict[str, Any] = {"output_slot": slots[name], "before_record_count": len(left) if left is not None else 0,
                               "after_record_count": len(right) if right is not None else 0}
        if left is None:
            row["presence"] = "only_after_records"
        elif right is None:
            row["presence"] = "only_before_records"
        else:
            row["presence"] = "present_in_both"
        counts[row["presence"]] += 1
        if left is not None:
            row["before_latest_line"] = left[-1].line
            row["before_latest_duration_ms"] = left[-1].duration_ms
        if right is not None:
            row["after_latest_line"] = right[-1].line
            row["after_latest_duration_ms"] = right[-1].duration_ms
        if left is not None and right is not None:
            if scope == "declared_scope_conflict":
                counts["scope_conflict_pairs"] += 1
                row["comparison_status"] = "scope_conflict_no_pair_comparison"
            else:
                x, y = left[-1], right[-1]
                changed_hash = x.command_hash != y.command_hash
                delta = y.duration_ms-x.duration_ms
                row.update(comparison_status=scope, latest_duration_delta_ms=delta,
                           recorded_hash_values_differ=changed_hash,
                           compatible_hash_context=compatible_hash,
                           recorded_opaque_restat_fields_differ=x.restat != y.restat)
                counts["latest_record_hash_value_changed"] += changed_hash
                counts["compatible_hash_value_changed"] += changed_hash and compatible_hash
                counts["latest_duration_increased" if delta > 0 else "latest_duration_decreased" if delta < 0 else "latest_duration_equal"] += 1
        changes.append(row)
    comparable = [r for r in changes if "latest_duration_delta_ms" in r]
    slower = sorted((r for r in comparable if r["latest_duration_delta_ms"] > 0),
                    key=lambda r: (-r["latest_duration_delta_ms"], r["output_slot"]))
    faster = sorted((r for r in comparable if r["latest_duration_delta_ms"] < 0),
                    key=lambda r: (r["latest_duration_delta_ms"], r["output_slot"]))
    hashes = [r for r in comparable if r["recorded_hash_values_differ"]]
    counts_rows = [r for r in changes if r["before_record_count"] != r["after_record_count"]]
    return {"counts": dict(counts), "longest_latest_output_slowdowns": {"total_available": len(slower), "rows": slower[:TOP]},
            "longest_latest_output_speedups": {"total_available": len(faster), "rows": faster[:TOP]},
            "hash_drift_records": {"total_available": len(hashes), "rows": hashes[:TOP]},
            "record_inventory_changes": {"total_available": len(counts_rows), "rows": counts_rows[:TOP]},
            "basis": "Latest record per exact output path; records may be historical. Presence and durations are observations, not target deletion, cache hit or active work."}


def _cycle_groups(graph: Graph) -> list[list[str]]:
    # Iterative Kosaraju avoids recursion depth for long build graphs and
    # distinguishes real SCC cycles from downstream nodes blocked by cycles.
    adjacency = {name: [dep for dep, _ in deps if dep in graph.targets]
                 for name, deps in graph.targets.items()}
    reverse: dict[str, list[str]] = {name: [] for name in graph.targets}
    for source, targets in adjacency.items():
        for target in targets:
            reverse[target].append(source)
    seen: set[str] = set()
    order = []
    for start in adjacency:
        if start in seen:
            continue
        stack = [(start, 0)]
        seen.add(start)
        while stack:
            node, idx = stack[-1]
            if idx < len(adjacency[node]):
                dest = adjacency[node][idx]
                stack[-1] = (node, idx+1)
                if dest not in seen:
                    seen.add(dest)
                    stack.append((dest, 0))
            else:
                order.append(node)
                stack.pop()
    seen.clear()
    cycles = []
    for start in reversed(order):
        if start in seen:
            continue
        stack_nodes = [start]
        component = []
        seen.add(start)
        while stack_nodes:
            node = stack_nodes.pop()
            component.append(node)
            for dest in reverse[node]:
                if dest not in seen:
                    seen.add(dest)
                    stack_nodes.append(dest)
        if len(component) > 1 or start in adjacency[start]:
            cycles.append(component)
    return cycles


def _graph_edges(graph: Graph) -> dict[tuple[str, str], str]:
    return {(target, dep): kind for target, deps in graph.targets.items() for dep, kind in deps}


def _graph_summary(graph: Graph, log: BuildLog, slots: dict[str, int]) -> dict[str, Any]:
    edges = _graph_edges(graph)
    cycles = _cycle_groups(graph)
    missing = {dep for _, dep in edges if dep in graph.inputs and graph.inputs[dep] is False}
    unknown = {dep for _, dep in edges if dep in graph.inputs and graph.inputs[dep] is None}
    unresolved = {dep for _, dep in edges if dep not in graph.inputs and dep not in graph.targets}
    missing_targets = {target for target, dep in edges if dep in missing}
    unresolved_targets = {target for target, dep in edges if dep in unresolved}
    positions = {name:i for i,name in enumerate(graph.targets,1)}
    input_positions = {name:i for i,name in enumerate(graph.inputs,1)}
    cyc_slots = sorted((sorted(component, key=slots.__getitem__) for component in cycles), key=lambda row: slots[row[0]])
    return {"caller_declared_complete_graph": graph.complete, "declared_targets": len(graph.targets),
            "declared_external_inputs": len(graph.inputs), "declared_edges": len(edges),
            "edge_kinds": dict(Counter(edges.values())),
            "cyclic_target_groups": len(cycles), "targets_in_cycles": sum(len(c) for c in cycles),
            "cycle_groups": [{"target_slots": [slots[name] for name in group[:TOP]],
                              "target_positions": [positions[name] for name in group[:TOP]],
                              "target_count": len(group)} for group in cyc_slots[:TOP]],
            "explicitly_missing_referenced_inputs": len(missing),
            "missing_input_slots": sorted(slots[name] for name in missing)[:TOP],
            "missing_input_positions": sorted(input_positions[name] for name in missing)[:TOP],
            "targets_referencing_explicitly_missing_inputs": len(missing_targets),
            "targets_missing_input_slots": sorted(slots[name] for name in missing_targets)[:TOP],
            "targets_missing_input_positions": sorted(positions[name] for name in missing_targets)[:TOP],
            "referenced_inputs_presence_unknown": len(unknown),
            "unresolved_dependency_identities": len(unresolved),
            "unresolved_dependency_slots": sorted(slots[name] for name in unresolved)[:TOP],
            "targets_referencing_unresolved_dependencies": len(unresolved_targets),
            "declared_targets_with_no_saved_log_record": len(set(graph.targets)-set(log.outputs)),
            "saved_outputs_not_declared_as_graph_targets": len(set(log.outputs)-set(graph.targets)),
            "basis": "Only explicit supplied graph and input-presence records. Unlisted references are unknown, not missing files. No graph inferred from Ninja log."}


def _edge_row(edge: tuple[str, str], kind: str, slots: dict[str, int],
              positions: dict[tuple[str,str],tuple[int,int]]) -> dict[str, Any]:
    target_position, dependency_position = positions[edge]
    return {"target_slot": slots[edge[0]], "dependency_slot": slots[edge[1]], "kind": kind,
            "target_position": target_position, "dependency_position": dependency_position}


def _graph_compare(a: Optional[Graph], b: Optional[Graph], al: BuildLog, bl: BuildLog,
                   scope: str, slots: dict[str, int]) -> dict[str, Any]:
    result: dict[str, Any] = {"before": _graph_summary(a, al, slots) if a is not None else None,
                            "after": _graph_summary(b, bl, slots) if b is not None else None,
                            "comparison": None}
    if a is None or b is None:
        result["status"] = "both_graphs_required"
        return result
    if scope != "caller_declared_scope_agrees":
        result["status"] = "graph_scope_not_agreeing"
        return result
    ae, be = _graph_edges(a), _graph_edges(b)
    ap = {(name,dep):(i,j) for i,(name,deps) in enumerate(a.targets.items(),1)
          for j,(dep,_) in enumerate(deps,1)}
    bp = {(name,dep):(i,j) for i,(name,deps) in enumerate(b.targets.items(),1)
          for j,(dep,_) in enumerate(deps,1)}
    def key_order(edge: tuple[str,str]) -> tuple[int,int]:
        return slots[edge[0]], slots[edge[1]]
    added = sorted(set(be)-set(ae), key=key_order)
    absent = sorted(set(ae)-set(be), key=key_order)
    kinds = sorted((edge for edge in ae.keys() & be.keys() if ae[edge] != be[edge]), key=key_order)
    inputs = sorted((name for name in a.inputs.keys() & b.inputs.keys() if a.inputs[name] != b.inputs[name]), key=slots.__getitem__)
    result["status"] = "caller_declared_complete_graphs" if a.complete and b.complete else "partial_declared_graph_observations"
    result["comparison"] = {
        "newly_observed_target_slots": {"count": len(set(b.targets)-set(a.targets)),
                                         "slots": sorted(slots[n] for n in set(b.targets)-set(a.targets))[:TOP]},
        "targets_only_in_before_graph": {"count": len(set(a.targets)-set(b.targets)),
                                         "slots": sorted(slots[n] for n in set(a.targets)-set(b.targets))[:TOP]},
        "newly_observed_edges": {"count": len(added), "rows": [_edge_row(e, be[e], slots, bp) for e in added[:TOP]]},
        "edges_only_in_before_graph": {"count": len(absent), "rows": [_edge_row(e, ae[e], slots, ap) for e in absent[:TOP]]},
        "edge_kind_changes": {"count": len(kinds), "rows": [{"target_slot": slots[e[0]], "dependency_slot": slots[e[1]],
                                                               "before_kind": ae[e], "after_kind": be[e],
                                                               "before_positions": list(ap[e]), "after_positions": list(bp[e])} for e in kinds[:TOP]]},
        "input_presence_changes": {"count": len(inputs), "rows": [{"input_slot": slots[n], "before_present": a.inputs[n],
                                                                    "after_present": b.inputs[n]} for n in inputs[:TOP]]},
        "present_to_explicitly_missing_inputs": sum(a.inputs[n] is True and b.inputs[n] is False for n in inputs),
        "basis": "Only supplied edge and presence declarations are compared; absent edges/targets may reflect export scope."
    }
    return result


def _cache_summary(cache: Cache, log: BuildLog, slots: dict[str, int]) -> dict[str, Any]:
    counts = Counter({key: 0 for key in _CACHE_STATES})
    counts.update(row.outcome for row in cache.records.values())
    lookup = counts["hit"] + counts["miss"]
    targets = Counter(row.target for row in cache.records.values() if row.outcome in {"miss", "invalidated"})
    costly = sorted(targets.items(), key=lambda item: (-item[1], slots[item[0]]))
    first: dict[str,int] = {}
    for row in cache.records.values():
        if row.outcome in {"miss","invalidated"}:
            first.setdefault(row.target,row.position)
    return {"caller_declared_complete_cache_records": cache.complete, "records": len(cache.records),
            "outcome_counts": dict(counts), "observed_hit_fraction_of_hit_and_miss":
            {"numerator": counts["hit"], "denominator": lookup} if lookup else None,
            "miss_or_invalidation_targets": {"count": len(targets), "rows": [
                {"output_slot": slots[name], "observations": count, "first_cache_record_position": first[name],
                 "has_saved_output_record": name in log.outputs,
                 "latest_log_line": log.outputs[name][-1].line if name in log.outputs else None}
                for name, count in costly[:TOP]]},
            "records_for_outputs_not_in_saved_log": sum(row.target not in log.outputs for row in cache.records.values()),
            "basis": "Only caller-normalized explicit outcomes; invalidated/bypassed/unknown are not hits or misses. "
                     "Cache records and output log rows do not establish a causal link."}


def _cache_compare(a: Optional[Cache], b: Optional[Cache], al: BuildLog, bl: BuildLog,
                   scope: str, slots: dict[str, int]) -> dict[str, Any]:
    before = _cache_summary(a, al, slots) if a is not None else None
    after = _cache_summary(b, bl, slots) if b is not None else None
    result: dict[str, Any] = {"before": before, "after": after, "comparison": None}
    if a is None or b is None:
        result["status"] = "both_cache_exports_required"
        return result
    if scope != "caller_declared_scope_agrees" or (a.source_id, a.schema_id) != (b.source_id, b.schema_id):
        result["status"] = "cache_source_schema_or_scope_conflict"
        return result
    assert before is not None and after is not None
    paired: list[dict[str, Any]] = []
    unknown_target_pairs = 0
    hit_to_miss = miss_to_hit = key_drift = matched = 0
    for identity in a.records.keys() & b.records.keys():
        x, y = a.records[identity], b.records[identity]
        if x.target != y.target:
            unknown_target_pairs += 1
            continue
        matched += 1
        outcome_changed = x.outcome != y.outcome
        changed_key = x.key_id != y.key_id if x.key_id is not None and y.key_id is not None else None
        hit_to_miss += x.outcome == "hit" and y.outcome == "miss"
        miss_to_hit += x.outcome == "miss" and y.outcome == "hit"
        key_drift += changed_key is True
        if outcome_changed or changed_key is True:
            paired.append({"before_position": x.position, "after_position": y.position, "output_slot": slots[x.target],
                           "before_outcome": x.outcome, "after_outcome": y.outcome, "explicit_key_id_changed": changed_key})
    paired.sort(key=lambda row: row["before_position"])
    count_delta = fraction_delta = None
    if a.complete and b.complete:
        count_delta = {key: after["outcome_counts"][key]-before["outcome_counts"][key] for key in _CACHE_STATES}
        aa, bb = before["observed_hit_fraction_of_hit_and_miss"], after["observed_hit_fraction_of_hit_and_miss"]
        if aa is not None and bb is not None:
            numerator = bb["numerator"]*aa["denominator"]-aa["numerator"]*bb["denominator"]
            denominator = aa["denominator"]*bb["denominator"]
            divisor = gcd(numerator, denominator)
            fraction_delta = {"numerator": numerator//divisor, "denominator": denominator//divisor}
    result["status"] = "caller_declared_complete_compatible_cache_exports" if a.complete and b.complete else "partial_compatible_cache_observations"
    result["comparison"] = {
        "outcome_count_deltas": count_delta, "hit_fraction_delta_of_observed_hit_and_miss": fraction_delta,
        "matched_explicit_cache_observations": matched, "target_conflict_pairs": unknown_target_pairs,
        "observations_only_in_before": len(a.records.keys()-b.records.keys()),
        "observations_only_in_after": len(b.records.keys()-a.records.keys()),
        "explicit_hit_to_miss": hit_to_miss, "explicit_miss_to_hit": miss_to_hit, "explicit_key_id_changed": key_drift,
        "changed_paired_records": {"count": len(paired), "rows": paired[:TOP]},
        "basis": "Outcome and key changes require supplied source/schema/scope agreement; aggregate deltas also require both completeness declarations. "
                 "Absent records are not hits. Hit fraction is among explicit hit/miss outcomes only."
    }
    return result


def _coobservations(a: BuildLog, b: BuildLog, am: Optional[Metadata], bm: Optional[Metadata],
                    append: dict[str,Any], slots: dict[str,int], compatible_hash: bool) -> Optional[dict[str,Any]]:
    if append["appended_records"] is None:
        return None
    suffix = b.records[len(a.records):]
    observed = {row.output for row in suffix}
    hash_drift = {name for name in observed if name in a.outputs and compatible_hash and
                  a.outputs[name][-1].command_hash != b.outputs[name][-1].command_hash}
    graph_targets: Optional[set[str]] = None
    cache_targets: Optional[set[str]] = None
    if am is not None and bm is not None and am.graph is not None and bm.graph is not None:
        ae, be = _graph_edges(am.graph), _graph_edges(bm.graph)
        changed_edges = {edge for edge in ae.keys()|be.keys() if ae.get(edge)!=be.get(edge)}
        graph_targets = observed & {target for target,_ in changed_edges}
    if bm is not None and bm.cache is not None:
        cache_targets = observed & {rec.target for rec in bm.cache.records.values() if rec.outcome in {"miss","invalidated"}}
    def summary(names: set[str]) -> dict[str,Any]:
        return {"count":len(names),"output_slots": sorted(slots[name] for name in names)[:TOP],
                "latest_appended_log_lines":[b.outputs[name][-1].line for name in sorted(names,key=slots.__getitem__)[:TOP]]}
    return {"appended_distinct_outputs":len(observed),
            "compatible_latest_hash_value_change":summary(hash_drift) if compatible_hash else None,
            "declared_dependency_edge_change":summary(graph_targets) if graph_targets is not None else None,
            "explicit_after_cache_miss_or_invalidation":summary(cache_targets) if cache_targets is not None else None,
            "basis":"Co-observation by exact output identity only. The records may concern different invocations; no causal link or cache explanation is inferred."}


def compare(a: BuildLog, b: BuildLog, am: Optional[Metadata] = None, bm: Optional[Metadata] = None) -> dict[str, Any]:
    slots = _slots(a, b, am, bm)
    scope = _scope(am, bm)
    compatible_hash = _hash_context(am, bm)
    output = _output_comparison(a, b, slots, scope, compatible_hash)
    append = _append_report(a, b, am, bm, slots)
    coobservations = _coobservations(a,b,am,bm,append,slots,compatible_hash)
    graph = _graph_compare(am.graph if am is not None else None, bm.graph if bm is not None else None, a,b,scope,slots)
    cache = _cache_compare(am.cache if am is not None else None,bm.cache if bm is not None else None,a,b,scope,slots)
    actions = []
    if append["status"] == "prefix_conflict_rewrite_compaction_or_different_history":
        actions.append("Check whether the Ninja log was compacted, rewritten, or captured from another history; do not infer appended builds.")
    if not compatible_hash and output["counts"]["latest_record_hash_value_changed"]:
        actions.append("Confirm the same producer/hash context before treating recorded command hash drift as comparable.")
    if output["counts"]["compatible_hash_value_changed"]:
        actions.append("Inspect the build configuration and recorded command inputs for the output slots with changed hashes; a hash change is not a proven rebuild cause.")
    if output["counts"]["latest_duration_increased"]:
        actions.append("Review the longest changed latest output intervals with the original records; compare actual single invocations and workload.")
    after_graph = graph["after"]
    if after_graph is not None and (after_graph["cyclic_target_groups"] or after_graph["explicitly_missing_referenced_inputs"] or after_graph["unresolved_dependency_identities"]):
        actions.append("Inspect declared dependency cycles, explicitly missing input observations and unresolved graph references separately.")
    if graph["comparison"] is not None and graph["comparison"]["newly_observed_edges"]["count"]:
        actions.append("Inspect newly observed dependency edges; graph export changes are not proven invalidation causes.")
    if cache["comparison"] is not None and cache["comparison"]["explicit_hit_to_miss"]:
        actions.append("Check the cache producer's supplied miss/key records for the changed observations; do not infer hits from an absent build record.")
    if cache["after"] is None:
        actions.append("Obtain explicit cache producer hit/miss evidence if cache behavior is relevant; Ninja output records alone cannot measure it.")
    if not actions:
        actions.append("Inspect the original build logs and capture complete comparable invocations before explaining why outputs rebuilt.")
    return {"schema_version": 1, "kind": "coverwhy-build-changes", "advisory_only": True, "scope_status": scope,
            "compatible_hash_context_declared": compatible_hash,
            "before": _summarize(a, am, slots), "after": _summarize(b, bm, slots),
            "output_comparison": output, "append_evidence": append, "appended_output_coobservations": coobservations,
            "graph_evidence": graph, "cache_evidence": cache,
            "identity_slots": {"count": len(slots), "basis": "First output observation before then after; supplemental graph and cache identities follow. No paths or names rendered."},
            "suggested_local_checks": actions, "basis": _BASIS}


def _text(report: dict[str, Any]) -> str:
    a, b = report["before"], report["after"]
    out = report["output_comparison"]
    c = out["counts"]
    lines = ["Build rebuild and cache diagnostic (saved evidence, advisory only)",
             f"Output records {a['records']} -> {b['records']}; unique observed outputs "
             f"{a['unique_observed_outputs']} -> {b['unique_observed_outputs']}.",
             f"Outputs only in before records {c['only_before_records']}; only in after records {c['only_after_records']}; "
             f"in both {c['present_in_both']}. Repeated-record outputs {a['outputs_with_repeated_records']} -> {b['outputs_with_repeated_records']}.",
             "Scope: " + report["scope_status"].replace("_", " ") + ".",
             f"Hash-value drift {c['latest_record_hash_value_changed']} observed, "
             f"{c['compatible_hash_value_changed']} under caller-declared compatible hash context."]
    append = report["append_evidence"]
    if append["appended_records"] is not None:
        lines.append(f"Exact attested lineage prefix: {append['appended_records']} appended output records; "
                     f"{append['previously_observed_output_slots']['count']} previously observed outputs and "
                     f"{append['newly_observed_output_slots']['count']} newly observed outputs represented.")
    else:
        lines.append("Append evidence unavailable: " + append["status"].replace("_", " ") + ".")
    coobserved = report["appended_output_coobservations"]
    if coobserved is not None:
        fields = (("compatible_latest_hash_value_change","compatible hash value drift"),
                  ("declared_dependency_edge_change","declared edge change"),
                  ("explicit_after_cache_miss_or_invalidation","explicit miss/invalidation"))
        known = [f"{label}: {coobserved[key]['count']}" for key,label in fields if coobserved[key] is not None]
        if known:
            lines.append("Co-observed on appended output identities (not cause): "+", ".join(known)+".")
    for row in out["longest_latest_output_slowdowns"]["rows"][:3]:
        lines.append(f"- Output slot {row['output_slot']}: latest observed {row['before_latest_duration_ms']} -> "
                     f"{row['after_latest_duration_ms']} ms (+{row['latest_duration_delta_ms']} ms); "
                     f"log lines {row['before_latest_line']} -> {row['after_latest_line']}.")
    for side, snapshot in (("Before", a), ("After", b)):
        t = snapshot["timeline"]
        if t["span_ms"] is not None:
            lines.append(f"{side} observed output interval span {t['span_ms']} ms; union {t['covered_interval_ms']} ms; "
                         f"overlap {t['overlapping_output_interval_ms']} ms (not command concurrency or full wall time).")
        else:
            lines.append(f"{side} timeline unavailable: {t['status'].replace('_', ' ')}.")
    graph = report["graph_evidence"]
    if graph["after"] is not None:
        x = graph["after"]
        lines.append(f"Declared after graph: {x['cyclic_target_groups']} cyclic groups, "
                     f"{x['explicitly_missing_referenced_inputs']} explicitly missing referenced inputs, "
                     f"{x['unresolved_dependency_identities']} unresolved identities.")
    if graph["comparison"] is not None:
        x = graph["comparison"]
        lines.append(f"Declared edges newly observed {x['newly_observed_edges']['count']}; "
                     f"only before {x['edges_only_in_before_graph']['count']}; kind changed {x['edge_kind_changes']['count']}.")
    cache = report["cache_evidence"]
    if cache["after"] is not None:
        counts = cache["after"]["outcome_counts"]
        lines.append("Explicit after cache observations: " + ", ".join(f"{k} {v}" for k,v in counts.items()) + ".")
    if cache["comparison"] is not None:
        x = cache["comparison"]
        lines.append(f"Explicit paired cache hits-to-misses {x['explicit_hit_to_miss']}; misses-to-hits {x['explicit_miss_to_hit']}.")
        if x["outcome_count_deltas"] is None:
            lines.append("Aggregate cache deltas unavailable from incomplete exports.")
    else:
        lines.append("Cache comparison unavailable: " + cache["status"].replace("_", " ") + ".")
    lines.append("Suggested local checks:")
    lines.extend("- "+action for action in report["suggested_local_checks"][:4])
    lines.append(report["basis"])
    return "\n".join(lines)


def _stdout_is_pipe() -> bool:
    try:
        return stat.S_ISFIFO(os.fstat(sys.stdout.fileno()).st_mode)
    except (AttributeError,OSError,ValueError):
        return False


def _broken_stdout_error(error: OSError, pipe: bool) -> bool:
    return (isinstance(error,BrokenPipeError) or error.errno==errno.EPIPE or os.name=="nt" and pipe and (
        error.errno==errno.EINVAL or getattr(error,"winerror",None) in (109,232,233)))


def _discard_failed_stdout() -> None:
    old = sys.stdout
    sink = open(os.devnull, "w", encoding="utf-8")
    with contextlib.suppress(AttributeError,OSError,ValueError):
        os.dup2(sink.fileno(), old.fileno())
    with contextlib.suppress(OSError,ValueError):
        old.flush()
    sys.stdout = sink
    if sys.__stdout__ is old:
        sys.__stdout__ = sink  # type: ignore[misc]  # keep live sink through interpreter shutdown
    with contextlib.suppress(OSError,ValueError):
        old.close()


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        super().error("invalid arguments; see --help (input values withheld)")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = Parser(description=__doc__.split("\n\n",1)[0],allow_abbrev=False)
    parser.add_argument("before")
    parser.add_argument("after")
    parser.add_argument("--before-meta")
    parser.add_argument("--after-meta")
    parser.add_argument("--json",action="store_true")
    args = parser.parse_args(argv)
    sources = [args.before,args.after,args.before_meta,args.after_meta]
    if sources.count("-") > 1 or "-" in sources and sys.stdin.isatty():
        parser.error("at most one redirected saved input")
    try:
        a,b = read_ninja(args.before),read_ninja(args.after)
        am = parse_metadata(load_json(args.before_meta)) if args.before_meta is not None else None
        bm = parse_metadata(load_json(args.after_meta)) if args.after_meta is not None else None
        report = compare(a,b,am,bm)
        output = json.dumps(report,indent=2,ensure_ascii=True,allow_nan=False) if args.json else _text(report)
        pipe = _stdout_is_pipe()
        try:
            print(output,flush=True)
        except OSError as exc:
            _discard_failed_stdout()
            if not _broken_stdout_error(exc,pipe):
                print("Build changes: cannot write report output",file=sys.stderr)
                return 2
        return 0
    except (InputError,JsonInputError,LogInputError) as exc:
        print("Build changes: "+str(exc),file=sys.stderr)
        return 2
    except (OSError,ValueError,TypeError,OverflowError):
        print("Build changes: selected saved evidence could not be processed",file=sys.stderr)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
