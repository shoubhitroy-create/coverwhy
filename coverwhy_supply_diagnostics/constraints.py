"""Exact numeric-release interval evidence, not a dependency resolver."""

from __future__ import annotations

import re
from typing import Any

from . import common as c

V = re.compile(r"(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\Z")
BASE = 1_000_000
LIMIT = BASE**3 - 1


def version(value: Any) -> int:
    if not isinstance(value, str) or not V.fullmatch(value):
        raise c.EvidenceError(
            "only explicit numeric major.minor.patch release versions supported"
        )
    a, b, z = map(int, value.split("."))
    return a * BASE**2 + b * BASE + z


def bounds(value: Any) -> tuple[int, int]:
    row = c.obj(value, {"lower", "upper", "include_lower", "include_upper"})
    low = 0 if row["lower"] is None else version(row["lower"])
    high = LIMIT if row["upper"] is None else version(row["upper"])
    inclusive_low = c.boolean(row["include_lower"])
    inclusive_high = c.boolean(row["include_upper"])
    return low + (row["lower"] is not None and not inclusive_low), high - (
        row["upper"] is not None and not inclusive_high
    )


def analyze(data: Any) -> dict[str, Any]:
    d = c.obj(data, {"schema", "contexts", "cross_context"})
    if d["schema"] != "coverwhy-resolution-contract-v1":
        raise c.EvidenceError("unsupported resolution contract")
    report = c.Report("constraints")
    contexts = c.index(c.array(d["contexts"], 32))
    if not contexts:
        raise c.EvidenceError("at least one explicit context required")
    selections: dict[str, dict[str, tuple[int, dict[str, Any]]]] = {}
    work = 0
    for context_id, (ci, raw) in contexts.items():
        context = c.obj(
            raw,
            {
                "id",
                "complete",
                "selected",
                "requests",
                "catalogs",
                "peer_groups",
                "forbidden_pairs",
            },
        )
        complete = c.boolean(context["complete"])
        if not complete:
            report.add("context_scope_incomplete", ci, unknown=True)
        selected = c.index(c.array(context["selected"], 512))
        selections[context_id] = selected
        for _, item in selected.values():
            c.obj(item, {"id", "package", "version", "source", "features"})
            c.ident(item["package"])
            version(item["version"])
            if item["source"] is not None:
                c.ident(item["source"])
            if item["features"] is not None:
                c.unique(c.array(item["features"], 128))
        requests = c.index(c.array(context["requests"], 1000))
        grouped: dict[str, list[tuple[int, str, tuple[int, int]]]] = {}
        for ri, raw_request in requests.values():
            request = c.obj(
                raw_request, {"id", "slot", "package", "range", "source", "features"}
            )
            slot, name = c.ident(request["slot"]), c.ident(request["package"])
            low, high = bounds(request["range"])
            grouped.setdefault(slot, []).append((ri, name, (low, high)))
            src = None if request["source"] is None else c.ident(request["source"])
            features = c.unique(c.array(request["features"], 128))
            if slot not in selected:
                report.add("selection_not_recorded", ci, ri, unknown=not complete)
                continue
            si, item = selected[slot]
            if item["package"] != name:
                report.add("wrong_selected_package_identity", ci, ri, si)
                continue  # version/features from a different package not comparable
            if not low <= version(item["version"]) <= high:
                report.add("selected_version_outside_required_interval", ci, ri, si)
            if src is not None:
                if item["source"] is None:
                    report.add("selected_source_unknown", ci, ri, si, unknown=True)
                elif item["source"] != src:
                    report.add(
                        "selected_source_conflicts_with_declared_source", ci, ri, si
                    )
            if features:
                if item["features"] is None:
                    report.add("selected_features_unknown", ci, ri, si, unknown=True)
                elif features - set(item["features"]):
                    report.add(
                        "required_features_not_recorded_in_selection", ci, ri, si
                    )
        intersections = {}
        for slot, requirements in grouped.items():
            names = {name for _, name, _ in requirements}
            if len(names) != 1:
                report.add(
                    "shared_slot_has_incompatible_package_identities",
                    ci,
                    requirements[0][0],
                )
                continue
            low = max(pair[0] for _, _, pair in requirements)
            high = min(pair[1] for _, _, pair in requirements)
            intersections[slot] = next(iter(names)), low, high
            if low > high:
                report.add(
                    "shared_slot_requirements_have_disjoint_intersection",
                    ci,
                    requirements[0][0],
                )
        catalogs = c.index(c.array(context["catalogs"], 512), "slot")
        for slot, (ai, raw_catalog) in catalogs.items():
            catalog = c.obj(raw_catalog, {"slot", "package", "complete", "versions"})
            name = c.ident(catalog["package"])
            full = c.boolean(catalog["complete"])
            available = [version(v) for v in c.array(catalog["versions"], 512)]
            if len(set(available)) != len(available):
                raise c.EvidenceError("duplicate catalog version")
            work += len(available)
            if work > 100_000:
                raise c.EvidenceError("catalog work limit exceeded")
            if slot in selected:
                si, item = selected[slot]
                if item["package"] != name:
                    report.add(
                        "catalog_identity_not_comparable", ci, ai, si, unknown=True
                    )
                    continue
                if version(item["version"]) not in available:
                    report.add(
                        "selected_version_absent_from_complete_supplied_catalog"
                        if full
                        else "partial_catalog_selection_unknown",
                        ci,
                        ai,
                        si,
                        unknown=not full,
                    )
            if slot in intersections:
                requested_name, low, high = intersections[slot]
                if requested_name != name:
                    report.add("catalog_identity_not_comparable", ci, ai, unknown=True)
                    continue
                # Empty mathematical intersection is independently reported;
                # a catalog absence with a nonempty interval is distinct.
                if low <= high and not any(low <= v <= high for v in available):
                    report.add(
                        "supplied_complete_catalog_has_no_admissible_version"
                        if full
                        else "partial_catalog_availability_unknown",
                        ci,
                        ai,
                        unknown=not full,
                    )
        for gi, raw_group in enumerate(c.array(context["peer_groups"], 128), 1):
            group = c.obj(raw_group, {"slots"})
            slots = c.unique(c.array(group["slots"], 32))
            if len(slots) < 2:
                raise c.EvidenceError("peer group needs multiple selected slots")
            if slots - selected.keys():
                report.add("peer_selection_unknown", ci, gi, unknown=True)
            else:
                found = {
                    (
                        selected[s][1]["package"],
                        selected[s][1]["version"],
                        selected[s][1]["source"],
                    )
                    for s in slots
                }
                if (
                    len({(package, ver) for package, ver, _ in found}) > 1
                    or len({source for _, _, source in found if source is not None}) > 1
                ):
                    report.add("explicit_peer_group_selection_disagrees", ci, gi)
                elif any(source is None for _, _, source in found):
                    report.add("peer_source_identity_unknown", ci, gi, unknown=True)
        for pi, raw_pair in enumerate(c.array(context["forbidden_pairs"], 128), 1):
            pair = c.obj(raw_pair, {"first", "second"})
            first, second = c.ident(pair["first"]), c.ident(pair["second"])
            if first == second:
                raise c.EvidenceError("forbidden pair must contain distinct slots")
            if first in selected and second in selected:
                report.add("explicitly_forbidden_coinstall_pair_observed", ci, pi)
            elif not complete:
                report.add("coinstall_pair_scope_partial", ci, pi, unknown=True)
    for gi, raw in enumerate(c.array(d["cross_context"], 128), 1):
        group = c.obj(raw, {"contexts", "slot"})
        ids = c.unique(c.array(group["contexts"], 32))
        slot = c.ident(group["slot"])
        if len(ids) < 2 or ids - contexts.keys():
            raise c.EvidenceError("cross-context group references unknown context")
        if any(slot not in selections[ctx] for ctx in ids):
            report.add("cross_context_selection_unknown", gi, unknown=True)
        else:
            values = {
                (
                    selections[ctx][slot][1]["package"],
                    selections[ctx][slot][1]["version"],
                )
                for ctx in ids
            }
            if len(values) > 1:
                report.add("explicit_cross_context_lockstep_disagrees", gi)
    return report.output()
