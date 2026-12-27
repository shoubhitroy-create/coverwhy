"""Compare explicitly saved source-module dependency graphs. No source execution or scans."""
from __future__ import annotations

import argparse
from collections import Counter, deque
from contextlib import suppress
from dataclasses import dataclass, field
import errno
import json
import os
import re
import stat
import sys
from typing import Any, NoReturn, Optional, Sequence

from coverwhy_workspace.safeio import allowed, directory, validate_root

GRAPH = "coverwhy-source-graph-v1"
POLICY = "coverwhy-source-boundaries-v1"
REPORT = "coverwhy-source-architecture-review-v1"
MAX_BYTES = 8 * 1024 * 1024
MAX_MODULES = 8192
MAX_EDGES = 60_000
MAX_UNKNOWN = 24_576
MAX_RULES = 128
MAX_EXEMPTIONS = 4096
MAX_FINDINGS = 100_000
MAX_RULE_CHECKS = 4_000_000
MAX_ROOTS = 16
MAX_ROWS = 1000
MAX_MEMBERS = 128
_QUALIFIED = re.compile(r"[A-Za-z_][A-Za-z0-9_-]{0,63}(?:\.[A-Za-z_][A-Za-z0-9_-]{0,63}){0,15}\Z", re.ASCII)
_ALIAS = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}\Z", re.ASCII)
_PRIVATE = re.compile(r"secret|credential|password|passwd|access[-_.]?token|api[-_.]?key|private[-_.]?key", re.I)
_UNKNOWN_KINDS = {"unresolved", "dynamic", "outside-scope"}
_LIMITS = [
    "The directed graph records source module relationships (importer to dependency), not runtime import order, dependencies in package registries, code correctness or a circular-import failure.",
    "The graph and completeness/scope declarations must come from the user or a trusted producer. Unknown or absent records are not proof of absence in source code.",
    "A strongly connected component identifies observed mutual reachability, not all individual cycles or a uniquely necessary fix. Candidate paths show possible dependency impact, not actual code execution.",
    "Policy findings use explicit supplied layer/boundary rules and exemptions only; unknown layers or references are not treated as passes. No default build, security or deployment gate.",
    "Default output uses local report ordinals, not module or policy identifiers. Review even aggregate facts before sharing. No source files, packages, configs or tools are discovered or executed.",
]
Edge = tuple[str, str]
Finding = tuple[str, str, str]
Unknown = tuple[str, str]


class ArchitectureInputError(ValueError):
    """Curated private input errors; never echo source identifiers."""


def _obj(raw: Any, required: set[str], optional: Optional[set[str]] = None) -> dict[str, Any]:
    if not isinstance(raw, dict) or not required <= raw.keys() or raw.keys() - required - (optional or set()):
        raise ArchitectureInputError("invalid source graph or policy object schema")
    return raw


def _array(raw: Any, maximum: int, label: str) -> list[Any]:
    if not isinstance(raw, list) or len(raw) > maximum:
        raise ArchitectureInputError(f"{label} must be a bounded list")
    return raw


def _name(value: Any, *, module: bool = False) -> str:
    if (not isinstance(value, str) or len(value) > (192 if module else 64)
            or not (_QUALIFIED if module else _ALIAS).fullmatch(value)
            or _PRIVATE.search(value) or ".." in value or value.endswith(".")):
        raise ArchitectureInputError("use portable logical identifiers, not filesystem paths, URLs, free text or credential-like labels")
    return value


def _insert(mapping: dict[Any, Any], key: Any, value: Any, label: str) -> None:
    if key in mapping:
        raise ArchitectureInputError(f"duplicate {label}")
    mapping[key] = value


@dataclass(frozen=True)
class Graph:
    scope: str = field(repr=False)
    complete: bool
    modules: dict[str, Optional[str]] = field(repr=False)
    edges: frozenset[Edge] = field(repr=False)
    unknown: dict[Unknown, int] = field(repr=False)

    @property
    def internal_unknown(self) -> int:
        return sum(n for (_, kind), n in self.unknown.items() if kind != "outside-scope")

    @property
    def external(self) -> int:
        return sum(n for (_, kind), n in self.unknown.items() if kind == "outside-scope")


@dataclass(frozen=True)
class Boundary:
    key: str = field(repr=False)
    importer: str = field(repr=False)
    dependency: str = field(repr=False)


@dataclass(frozen=True)
class Policy:
    layers: frozenset[str] = field(repr=False)
    allowed: frozenset[Edge] = field(repr=False)
    boundaries: tuple[Boundary, ...] = field(repr=False)
    exemptions: dict[Finding, str] = field(repr=False)


def parse_graph(raw: Any) -> Graph:
    doc = _obj(raw, {"schema", "scope", "modules", "edges", "unknown"})
    if doc["schema"] != GRAPH:
        raise ArchitectureInputError("unsupported source graph schema")
    scope = _obj(doc["scope"], {"id", "complete"})
    if type(scope["complete"]) is not bool:
        raise ArchitectureInputError("scope completeness must be an explicit boolean assertion")
    modules: dict[str, Optional[str]] = {}
    for raw_mode in _array(doc["modules"], MAX_MODULES, "modules"):
        item = _obj(raw_mode, {"id", "layer"})
        _insert(modules, _name(item["id"], module=True), None if item["layer"] is None else _name(item["layer"]), "module identity")
    edges: dict[Edge, None] = {}
    for raw_edge in _array(doc["edges"], MAX_EDGES, "edges"):
        item = _obj(raw_edge, {"importer", "dependency"})
        key = (_name(item["importer"], module=True), _name(item["dependency"], module=True))
        if any(node not in modules for node in key):
            raise ArchitectureInputError("edge endpoints must be listed modules; record unknown relationships separately")
        _insert(edges, key, None, "directed edge")
    unknown: dict[Unknown, int] = {}
    for raw_item in _array(doc["unknown"], MAX_UNKNOWN, "unknown relationships"):
        item = _obj(raw_item, {"module", "kind", "count"})
        name, kind, count = _name(item["module"], module=True), item["kind"], item["count"]
        if name not in modules or not isinstance(kind, str) or kind not in _UNKNOWN_KINDS or type(count) is not int or not 1 <= count <= 1_000_000:
            raise ArchitectureInputError("invalid unknown relationship category, module, or bounded positive count")
        _insert(unknown, (name, kind), count, "unknown relationship record")
    return Graph(_name(scope["id"]), scope["complete"], modules, frozenset(edges), unknown)


def parse_policy(raw: Any) -> Policy:
    doc = _obj(raw, {"schema", "layers", "allowed_directions", "forbidden_boundaries", "exemptions"})
    if doc["schema"] != POLICY:
        raise ArchitectureInputError("unsupported explicit source boundary policy schema")
    layer_map: dict[str, None] = {}
    for layer in _array(doc["layers"], MAX_RULES, "policy layers"):
        _insert(layer_map, _name(layer), None, "policy layer")
    permitted: dict[Edge, None] = {}
    for raw_edge in _array(doc["allowed_directions"], MAX_RULES * MAX_RULES, "allowed layer directions"):
        row = _obj(raw_edge, {"importer_layer", "dependency_layer"})
        key = (_name(row["importer_layer"]), _name(row["dependency_layer"]))
        if any(layer not in layer_map for layer in key):
            raise ArchitectureInputError("allowed layer direction must name two declared policy layers")
        _insert(permitted, key, None, "allowed layer direction")
    rules: dict[str, Boundary] = {}
    pairs: set[Edge] = set()
    for raw_rule in _array(doc["forbidden_boundaries"], MAX_RULES, "forbidden module boundaries"):
        row = _obj(raw_rule, {"id", "importer_prefix", "dependency_prefix"})
        rule_id = _name(row["id"])
        if rule_id == "layer-direction":
            raise ArchitectureInputError("layer-direction is reserved for the explicit layer matrix")
        boundary = Boundary(rule_id, _name(row["importer_prefix"], module=True), _name(row["dependency_prefix"], module=True))
        pair = (boundary.importer, boundary.dependency)
        if pair in pairs:
            raise ArchitectureInputError("duplicate forbidden boundary scope")
        pairs.add(pair)
        _insert(rules, rule_id, boundary, "boundary rule identity")
    exemptions: dict[Finding, str] = {}
    for raw_exemption in _array(doc["exemptions"], MAX_EXEMPTIONS, "exact exemptions"):
        row = _obj(raw_exemption, {"rule", "importer", "dependency", "reason_id"})
        rule = _name(row["rule"])
        if rule not in rules and (rule != "layer-direction" or not layer_map):
            raise ArchitectureInputError("exemption must name an existing explicit boundary or layer rule")
        key2 = (rule, _name(row["importer"], module=True), _name(row["dependency"], module=True))
        _insert(exemptions, key2, _name(row["reason_id"]), "exact rule/edge exemption")
    return Policy(frozenset(layer_map), frozenset(permitted), tuple(rules[k] for k in sorted(rules)), exemptions)


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        _insert(result, key, value, "JSON object key")
    return result


def _integer(raw: str) -> int:
    if len(raw) > 8:
        raise ArchitectureInputError("JSON numeric token exceeds input limit")
    return int(raw)


def _noninteger(_: str) -> NoReturn:
    raise ArchitectureInputError("floating or non-finite JSON numbers are unsupported")


def _read(path: str) -> Any:
    try:
        target = validate_root(path)
        if not allowed(target.name):
            raise ArchitectureInputError("select a local regular saved JSON file with a portable non-private name")
        with directory(target.parent) as parent:
            data = parent.read(target.name, parent.stat(target.name), MAX_BYTES)
        return json.loads(data.decode("utf-8-sig"), object_pairs_hook=_unique, parse_int=_integer,
                          parse_float=_noninteger, parse_constant=_noninteger)
    except ArchitectureInputError:
        raise
    except (OSError, ValueError, OverflowError, RecursionError):
        raise ArchitectureInputError("could not read a bounded, valid local JSON evidence file") from None


@dataclass(frozen=True)
class Adjacency:
    outgoing: dict[str, tuple[str, ...]]
    incoming: dict[str, tuple[str, ...]]


def _adjacency(graph: Graph) -> Adjacency:
    outgoing: dict[str, list[str]] = {node: [] for node in graph.modules}
    incoming: dict[str, list[str]] = {node: [] for node in graph.modules}
    for source, target in graph.edges:
        outgoing[source].append(target)
        incoming[target].append(source)
    return Adjacency({node: tuple(sorted(targets)) for node, targets in outgoing.items()},
                     {node: tuple(sorted(sources)) for node, sources in incoming.items()})


def _cyclic_components(graph: Graph, adj: Adjacency) -> list[tuple[str, ...]]:
    """Deterministic iterative Kosaraju. Never recurse on graph depth."""
    visited: set[str] = set()
    finished: list[str] = []
    for root in sorted(graph.modules):
        if root in visited:
            continue
        visited.add(root)
        stack = [(root, 0)]
        while stack:
            node, next_index = stack[-1]
            targets = adj.outgoing[node]
            if next_index == len(targets):
                stack.pop()
                finished.append(node)
                continue
            target = targets[next_index]
            stack[-1] = (node, next_index + 1)
            if target not in visited:
                visited.add(target)
                stack.append((target, 0))
    seen: set[str] = set()
    groups = []
    for node in reversed(finished):
        if node in seen:
            continue
        group = []
        todo = [node]
        seen.add(node)
        while todo:
            current = todo.pop()
            group.append(current)
            for previous in adj.incoming[current]:
                if previous not in seen:
                    seen.add(previous)
                    todo.append(previous)
        if len(group) > 1 or (node, node) in graph.edges:
            groups.append(tuple(sorted(group)))
    return sorted(groups)


def _prefix(module: str, prefix: str) -> bool:
    return module == prefix or module.startswith(prefix + ".")


@dataclass(frozen=True)
class PolicyEvidence:
    violations: frozenset[Finding] = field(repr=False)
    exemptions: frozenset[Finding] = field(repr=False)
    unreviewed_layers: int
    reviewed_layer_edges: int
    unused_exemptions: int
    boundary_missing_scope: int


def _evaluate(graph: Graph, policy: Policy) -> PolicyEvidence:
    # Fixed policy and work limits prevent overlapping rules from creating an
    # unbounded Cartesian product. Fail explicitly rather than dropping findings.
    if len(graph.edges) * len(policy.boundaries) > MAX_RULE_CHECKS:
        raise ArchitectureInputError("boundary evaluation exceeds work limit; select narrower graph or fewer rules")
    if len(graph.modules) * len(policy.boundaries) > MAX_RULE_CHECKS:
        raise ArchitectureInputError("boundary scope review exceeds work limit")
    violations: set[Finding] = set()
    exempted: set[Finding] = set()
    unchecked, checked, missing = 0, 0, 0
    for rule in policy.boundaries:
        if not any(_prefix(n, rule.importer) for n in graph.modules) or not any(_prefix(n, rule.dependency) for n in graph.modules):
            missing += 1

    def add(key: Finding) -> None:
        if key in policy.exemptions:
            exempted.add(key)
        else:
            violations.add(key)
        if len(violations) + len(exempted) > MAX_FINDINGS:
            raise ArchitectureInputError("boundary findings exceed detail-work limit; select narrower graph or policy")

    for source, target in sorted(graph.edges):
        if policy.layers:
            source_layer, target_layer = graph.modules[source], graph.modules[target]
            if source_layer not in policy.layers or target_layer not in policy.layers:
                unchecked += 1
            else:
                checked += 1
                if (source_layer, target_layer) not in policy.allowed:
                    add(("layer-direction", source, target))
        for rule in policy.boundaries:
            if _prefix(source, rule.importer) and _prefix(target, rule.dependency):
                add((rule.key, source, target))
    return PolicyEvidence(frozenset(violations), frozenset(exempted), unchecked, checked,
                          len(policy.exemptions.keys() - exempted), missing)


class PrivateView:
    def __init__(self, graphs: Sequence[Graph], policy: Optional[Policy], local: bool):
        names = sorted({node for graph in graphs for node in graph.modules})
        if policy:
            names = sorted(set(names) | {n for _, x, y in policy.exemptions for n in (x, y)})
        self.modules = {name: f"m{i}" for i, name in enumerate(names, 1)}
        layers = sorted({x for graph in graphs for x in graph.modules.values() if x is not None}
                        | (set(policy.layers) if policy else set()))
        self.layers = {name: f"l{i}" for i, name in enumerate(layers, 1)}
        self.rules = {rule.key: f"r{i}" for i, rule in enumerate(policy.boundaries, 1)} if policy else {}
        self.local = local

    def module(self, name: str) -> str:
        return self.modules[name]

    def edge(self, edge: Edge) -> dict[str, str]:
        return {"importer": self.module(edge[0]), "dependency": self.module(edge[1])}

    def finding(self, item: Finding) -> dict[str, str]:
        rule, source, target = item
        return {"rule": "layer-direction" if rule == "layer-direction" else self.rules[rule], **self.edge((source, target))}

    def mapping(self) -> dict[str, Any]:
        if not self.local:
            return {}
        # Only explicit private logical identifiers; never source paths or
        # free-form justification text. Opaque exemption reason IDs withheld.
        return {"module_aliases": {v: k for k, v in self.modules.items()},
                "layer_aliases": {v: k for k, v in self.layers.items()},
                "boundary_aliases": {v: k for k, v in self.rules.items()}}


def _bounded(rows: list[Any]) -> dict[str, Any]:
    return {"count": len(rows), "rows": rows[:MAX_ROWS], "omitted": max(0, len(rows) - MAX_ROWS)}


def _summary(graph: Graph) -> dict[str, Any]:
    return {"modules": len(graph.modules), "edges": len(graph.edges),
            "unknown_internal_or_dynamic_references": graph.internal_unknown,
            "declared_outside_scope_references": graph.external,
            "modules_without_layer": sum(layer is None for layer in graph.modules.values()),
            "casefold_collisions": len(graph.modules) - len({name.casefold() for name in graph.modules}),
            "complete_scope_asserted": graph.complete,
            "internal_scope_may_be_incomplete": not graph.complete or bool(graph.internal_unknown) or not graph.modules}


def _scope(a: Graph, b: Graph) -> dict[str, Any]:
    same = a.scope == b.scope
    compatible = same and a.complete and b.complete and not a.internal_unknown and not b.internal_unknown and bool(a.modules and b.modules)
    return {"same_declared_scope_id": same, "complete_comparable_graph_asserted": compatible,
            "scope_proven": False,
            "interpretation": "same supplied scope and completeness claims" if compatible else "observed records only; scope or unresolved relationships limit comparison"}


def _member_list(group: tuple[str, ...], view: PrivateView) -> dict[str, Any]:
    return {"member_count": len(group), "members": [view.module(n) for n in group[:MAX_MEMBERS]],
            "members_omitted": max(0, len(group) - MAX_MEMBERS), "self_cycle": len(group) == 1}


def _cycles_diff(old: list[tuple[str, ...]], new: list[tuple[str, ...]], view: PrivateView) -> dict[str, Any]:
    before, after = set(old), set(new)
    old_nodes = {node for group in old for node in group}
    new_nodes = {node for group in new for node in group}
    rows = []
    for group in new:
        category = "same-component-membership" if group in before else "changed-component-membership" if old_nodes.intersection(group) else "newly-observed-cyclic-component"
        rows.append({"status": category, **_member_list(group, view)})
    removed = sorted(before - after)
    counts = Counter(row["status"] for row in rows)
    return {"baseline_components": len(old), "candidate_components": len(new),
            "persisting_membership_components": counts["same-component-membership"],
            "newly_observed_components": counts["newly-observed-cyclic-component"],
            "changed_membership_components": counts["changed-component-membership"],
            "baseline_only_component_membership": len(removed),
            "newly_observed_cyclic_modules": len(new_nodes - old_nodes),
            "no_longer_observed_cyclic_modules": len(old_nodes - new_nodes),
            "candidate": _bounded(rows), "baseline_only": _bounded([_member_list(group, view) for group in removed])}


def _policy_counts(value: PolicyEvidence) -> dict[str, Any]:
    return {"unexempted_findings": len(value.violations), "edges_with_unexempted_findings": len({(a, b) for _, a, b in value.violations}),
            "exact_exempted_findings": len(value.exemptions), "unused_exemptions": value.unused_exemptions,
            "unreviewed_layer_edges": value.unreviewed_layers, "reviewed_layer_edges": value.reviewed_layer_edges,
            "boundary_rules_missing_observed_scope": value.boundary_missing_scope}


def _policy_report(a: Graph, b: Optional[Graph], policy: Policy, view: PrivateView) -> dict[str, Any]:
    old = _evaluate(a, policy)
    if b is None:
        return {"current": _policy_counts(old), "findings": _bounded([view.finding(r) for r in sorted(old.violations)]),
                "exempted": _bounded([view.finding(r) for r in sorted(old.exemptions)])}
    new = _evaluate(b, policy)
    return {"baseline": _policy_counts(old), "candidate": _policy_counts(new),
            "newly_observed_unexempted": _bounded([view.finding(r) for r in sorted(new.violations - old.violations)]),
            "persistent_unexempted": _bounded([view.finding(r) for r in sorted(new.violations & old.violations)]),
            "no_longer_observed_unexempted": _bounded([view.finding(r) for r in sorted(old.violations - new.violations)]),
            "candidate_exact_exempted": _bounded([view.finding(r) for r in sorted(new.exemptions)])}


def _fan_row(node: str, adj: Adjacency, view: PrivateView) -> dict[str, Any]:
    return {"module": view.module(node), "fan_in": len(adj.incoming[node]), "fan_out": len(adj.outgoing[node])}


def _hot(adj: Adjacency, view: PrivateView) -> dict[str, Any]:
    shared = sorted(adj.incoming, key=lambda node: (-len(adj.incoming[node]), node))
    depends = sorted(adj.outgoing, key=lambda node: (-len(adj.outgoing[node]), node))
    return {"most_observed_dependents": [_fan_row(n, adj, view) for n in shared[:10] if adj.incoming[n]],
            "most_observed_dependencies": [_fan_row(n, adj, view) for n in depends[:10] if adj.outgoing[n]]}


def _fan_changes(common: set[str], a: Adjacency, b: Adjacency, view: PrivateView) -> dict[str, Any]:
    changed: list[tuple[str, dict[str, Any]]] = []
    increased_in = decreased_in = increased_out = decreased_out = 0
    for node in sorted(common):
        before_in, after_in = len(a.incoming[node]), len(b.incoming[node])
        before_out, after_out = len(a.outgoing[node]), len(b.outgoing[node])
        di, do = after_in - before_in, after_out - before_out
        if di or do:
            changed.append((node, {"module": view.module(node), "baseline_fan_in": before_in, "candidate_fan_in": after_in,
                                   "baseline_fan_out": before_out, "candidate_fan_out": after_out, "fan_in_delta": di, "fan_out_delta": do}))
        increased_in += di > 0; decreased_in += di < 0
        increased_out += do > 0; decreased_out += do < 0
    changed.sort(key=lambda item: (-abs(item[1]["fan_in_delta"]) - abs(item[1]["fan_out_delta"]), item[0]))
    return {"common_modules": len(common), "increased_fan_in": increased_in, "decreased_fan_in": decreased_in,
            "increased_fan_out": increased_out, "decreased_fan_out": decreased_out,
            "changed": _bounded([row for _, row in changed]), "candidate_hotspots": _hot(b, view)}


def inspect(graph: Graph, policy: Optional[Policy] = None, *, local: bool = False) -> dict[str, Any]:
    adj = _adjacency(graph)
    view = PrivateView([graph], policy, local)
    components = _cyclic_components(graph, adj)
    result: dict[str, Any] = {"schema": REPORT, "kind": "inspect", "advisory_only": True,
                              "status": "partial-scope" if _summary(graph)["internal_scope_may_be_incomplete"] else "observed-graph",
                              "current": _summary(graph), "cycles": {"cyclic_modules": sum(len(group) for group in components),
                                                                        "components": _bounded([_member_list(g, view) for g in components])},
                              "hotspots": _hot(adj, view), "review_reasons": [], "limitations": _LIMITS, **view.mapping()}
    if components:
        result["review_reasons"].append("Observed cyclic source components: inspect actual module relationships before choosing changes.")
    if result["status"] == "partial-scope":
        result["review_reasons"].append("Incomplete/unknown source graph: other relationships may be missing.")
    if result["current"]["casefold_collisions"]:
        result["review_reasons"].append("Some logical module IDs differ only by case; check the producer identity convention. No case-fold matching is inferred.")
    if policy:
        result["policy"] = _policy_report(graph, None, policy, view)
        summary = result["policy"]["current"]
        if summary["unexempted_findings"]:
            result["review_reasons"].append("Review the observed unexempted layer/boundary findings under the supplied policy.")
        if summary["unreviewed_layer_edges"] or summary["boundary_rules_missing_observed_scope"]:
            result["review_reasons"].append("Some policy scope/layer relationships are unreviewed, not passes.")
    return result


def compare(base: Graph, candidate: Graph, policy: Optional[Policy] = None, *, local: bool = False) -> dict[str, Any]:
    a, b = _adjacency(base), _adjacency(candidate)
    view = PrivateView([base, candidate], policy, local)
    old_nodes, new_nodes = set(base.modules), set(candidate.modules)
    common = old_nodes & new_nodes
    edges_added = sorted(candidate.edges - base.edges)
    edges_removed = sorted(base.edges - candidate.edges)
    layer_changes = sorted(node for node in common if base.modules[node] != candidate.modules[node])
    layer_rows = [{"module": view.module(n), "baseline_layer": view.layers.get(base.modules[n] or ""),
                   "candidate_layer": view.layers.get(candidate.modules[n] or "")} for n in layer_changes]
    unknown_changes = sorted(key for key in base.unknown.keys() | candidate.unknown.keys() if base.unknown.get(key) != candidate.unknown.get(key))
    unknown_rows = [{"module": view.module(key[0]), "kind": key[1], "baseline": base.unknown.get(key),
                     "candidate": candidate.unknown.get(key)} for key in unknown_changes]
    scope = _scope(base, candidate)
    result: dict[str, Any] = {"schema": REPORT, "kind": "compare", "advisory_only": True,
                              "status": "observed-comparison" if scope["complete_comparable_graph_asserted"] else "limited-scope-comparison",
                              "scope": scope, "baseline": _summary(base), "candidate": _summary(candidate),
                              "modules": {"common": len(common), "only_baseline": _bounded([view.module(n) for n in sorted(old_nodes - new_nodes)]),
                                          "only_candidate": _bounded([view.module(n) for n in sorted(new_nodes - old_nodes)]),
                                          "layer_changes": _bounded(layer_rows)},
                              "edges": {"added_observed": _bounded([view.edge(edge) for edge in edges_added]),
                                        "removed_observed": _bounded([view.edge(edge) for edge in edges_removed]),
                                        "common": len(base.edges & candidate.edges)},
                              "unknown_relationship_changes": _bounded(unknown_rows),
                              "cycles": _cycles_diff(_cyclic_components(base, a), _cyclic_components(candidate, b), view),
                              "fan_changes": _fan_changes(common, a, b, view), "review_reasons": [], "limitations": _LIMITS, **view.mapping()}
    review = result["review_reasons"]
    if not scope["complete_comparable_graph_asserted"]:
        review.append("The supplied scope/completeness or unknown relationships differ or are incomplete. Compare observed records, not absence in source.")
    if old_nodes != new_nodes:
        review.append("Module identities enter or leave the saved graph; this may be a scope/export change, not code deletion or creation.")
    if result["baseline"]["casefold_collisions"] or result["candidate"]["casefold_collisions"]:
        review.append("Some logical module IDs differ only by case. Check producer identity conventions; no case-fold matching is inferred.")
    if result["cycles"]["newly_observed_components"] or result["cycles"]["changed_membership_components"]:
        review.append("Review newly observed/changed cyclic component membership; static cycles do not prove runtime failures.")
    if result["fan_changes"]["increased_fan_in"]:
        review.append("Some common modules have more observed importers; check the shared-module change scope using reach.")
    if layer_changes:
        review.append("Declared layer assignments changed; review classification before interpreting policy findings.")
    if policy:
        result["policy"] = _policy_report(base, candidate, policy, view)
        if result["policy"]["newly_observed_unexempted"]["count"]:
            review.append("Newly observed unexempted layer/boundary rule findings under the same supplied policy.")
        if any(result["policy"]["candidate"][key] for key in ("unreviewed_layer_edges", "boundary_rules_missing_observed_scope")):
            review.append("Some policy scope/layer relationships are unreviewed, not passes.")
    return result


def _distances(root: str, edges: dict[str, tuple[str, ...]]) -> dict[str, int]:
    found = {root: 0}
    queue = deque([root])
    while queue:
        current = queue.popleft()
        for target in edges[current]:
            if target not in found:
                found[target] = found[current] + 1
                queue.append(target)
    return found


def reach(graph: Graph, roots: Sequence[str], direction: str = "both", *, local: bool = False) -> dict[str, Any]:
    if not 1 <= len(roots) <= MAX_ROOTS or direction not in {"both", "dependencies", "dependents"}:
        raise ArchitectureInputError("select at most sixteen explicit module roots and a supported direction")
    names = [_name(node, module=True) for node in roots]
    if len(set(names)) != len(names) or any(n not in graph.modules for n in names):
        raise ArchitectureInputError("selected roots must be unique listed module identities")
    adj = _adjacency(graph)
    view = PrivateView([graph], None, local)
    reports = []
    for root in names:
        row: dict[str, Any] = {"root": view.module(root)}
        for label, links in (("dependencies", adj.outgoing), ("dependents", adj.incoming)):
            if direction not in ("both", label):
                continue
            distances = _distances(root, links)
            visited = set(distances)
            found = sorted(((node, d) for node, d in distances.items() if node != root), key=lambda item: (item[1], item[0]))
            relevant = {key: count for key, count in graph.unknown.items() if key[0] in visited}
            unknown = sum(n for (_, kind), n in relevant.items() if kind != "outside-scope")
            row[label] = {"reachable_excluding_root": len(found), "direct": sum(d == 1 for _, d in found),
                          "transitive_only": sum(d > 1 for _, d in found),
                          "max_shortest_observed_path": max((d for _, d in found), default=0),
                          "unknown_internal_refs_in_reached_set": unknown,
                          "declared_outside_scope_refs_in_reached_set": sum(n for (_, kind), n in relevant.items() if kind == "outside-scope"),
                          "unknown_internal_refs_in_whole_graph": graph.internal_unknown,
                          "members": _bounded([{"module": view.module(node), "shortest_observed_steps": d} for node, d in found])}
        reports.append(row)
    return {"schema": REPORT, "kind": "reach", "status": "observed-paths-only", "advisory_only": True,
            "scope": _summary(graph), "direction": direction, "roots": reports,
            "review_reasons": ["Dependency direction follows importer to dependency. Dependents are reverse paths: possible observed blast radius, not impacted execution.",
                               "Unknown relationships anywhere in the graph can add paths, especially reverse dependents; unseen paths are not proof of safety."],
            "limitations": _LIMITS, **view.mapping()}


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        super().error("invalid architecture evidence arguments; review --help")


def _parser() -> _Parser:
    p = _Parser(prog="coverwhy-architecture", description=__doc__, allow_abbrev=False)
    sub = p.add_subparsers(dest="action", required=True)
    ins = sub.add_parser("inspect", help="inspect the current explicit source graph")
    ins.add_argument("graph")
    diff = sub.add_parser("compare", help="compare two saved graphs with same explicit optional policy")
    diff.add_argument("baseline"); diff.add_argument("candidate")
    for cmd in (ins, diff):
        cmd.add_argument("--policy", help="explicit layer/boundary policy JSON")
    paths = sub.add_parser("reach", help="observed forward/reverse reachability from selected module IDs")
    paths.add_argument("graph"); paths.add_argument("roots", nargs="+")
    paths.add_argument("--direction", choices=("both", "dependencies", "dependents"), default="both")
    for cmd in (ins, diff, paths):
        cmd.add_argument("--local-view", action="store_true", help="include private logical identifier mapping")
        cmd.add_argument("--json", action="store_true")
    return p


def _render(result: dict[str, Any]) -> str:
    lines = ["Source architecture evidence: " + result["status"] + " (advisory only)"]
    kind = result["kind"]
    if kind == "compare":
        lines.append(f"Observed modules: {result['baseline']['modules']} -> {result['candidate']['modules']}; "
                     f"edges: {result['baseline']['edges']} -> {result['candidate']['edges']}.")
        lines.append(f"Observed edge additions: {result['edges']['added_observed']['count']}; removals: {result['edges']['removed_observed']['count']}.")
        lines.append(f"Cyclic component membership: {result['cycles']['baseline_components']} -> {result['cycles']['candidate_components']}; "
                     f"newly observed cyclic modules: {result['cycles']['newly_observed_cyclic_modules']}.")
        lines.append(f"Common modules with changed fan-in/out counts: {result['fan_changes']['changed']['count']}.")
        lines.append(f"Changed counts of unknown or outside-scope references: {result['unknown_relationship_changes']['count']}.")
        if "policy" in result:
            lines.append(f"Newly observed unexempted rule findings: {result['policy']['newly_observed_unexempted']['count']}.")
    elif kind == "inspect":
        lines.append(f"Observed modules: {result['current']['modules']}; edges: {result['current']['edges']}; cyclic modules: {result['cycles']['cyclic_modules']}.")
        if "policy" in result:
            lines.append(f"Observed unexempted findings: {result['policy']['current']['unexempted_findings']}.")
    else:
        for root in result["roots"]:
            for side in ("dependencies", "dependents"):
                if side in root:
                    row = root[side]
                    lines.append(f"{root['root']} {side}: {row['direct']} direct, {row['transitive_only']} transitive-only observed modules.")
    for text in result["review_reasons"]:
        lines.append("Review: " + text)
    lines.append("Use --json for exact bounded observation rows; --local-view reveals private logical identifiers.")
    if "module_aliases" in result:
        aliases = result["module_aliases"]
        sample = list(aliases.items())[:20]
        lines.append("Private module mapping: " + json.dumps(dict(sample), ensure_ascii=True))
        if len(aliases) > len(sample):
            lines.append(f"{len(aliases) - len(sample)} more private aliases available with --json.")
    lines.append("Limits: " + " ".join(result["limitations"]))
    return "\n".join(lines)


def _quarantine_stdout() -> None:
    prior = sys.stdout
    with suppress(OSError, ValueError):
        sink = open(os.devnull, "w", encoding="utf-8")
        with suppress(AttributeError, OSError, ValueError):
            os.dup2(sink.fileno(), prior.fileno())
        with suppress(OSError, ValueError):
            prior.flush()
        sys.stdout = sink
        if sys.__stdout__ is prior:
            sys.__stdout__ = sink  # type: ignore[misc]  # preserve a working stream through shutdown
        with suppress(OSError, ValueError):
            prior.close()


def _emit(output: str, status: int) -> int:
    pipe = False
    with suppress(AttributeError, OSError, ValueError):
        pipe = stat.S_ISFIFO(os.fstat(sys.stdout.fileno()).st_mode)
    try:
        print(output, flush=True)
    except OSError as error:
        _quarantine_stdout()
        if not (isinstance(error, BrokenPipeError) or error.errno == errno.EPIPE or os.name == "nt" and pipe and (
                error.errno == errno.EINVAL or getattr(error, "winerror", None) in (109, 232, 233))):
            with suppress(OSError, ValueError):
                print("Architecture evidence: could not write output.", file=sys.stderr, flush=True)
            return 2
    return status


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parser().parse_args(argv)
    try:
        policy = parse_policy(_read(args.policy)) if getattr(args, "policy", None) else None
        if args.action == "inspect":
            result = inspect(parse_graph(_read(args.graph)), policy, local=args.local_view)
        elif args.action == "compare":
            result = compare(parse_graph(_read(args.baseline)), parse_graph(_read(args.candidate)), policy, local=args.local_view)
        else:
            result = reach(parse_graph(_read(args.graph)), args.roots, args.direction, local=args.local_view)
    except ArchitectureInputError as exc:
        return _emit(json.dumps({"schema": REPORT, "kind": args.action, "status": "invalid-input", "advisory_only": True, "error": str(exc)}), 2)
    return _emit(json.dumps(result, ensure_ascii=True, sort_keys=True, indent=2) if args.json else _render(result), 0)


if __name__ == "__main__":
    raise SystemExit(main())
