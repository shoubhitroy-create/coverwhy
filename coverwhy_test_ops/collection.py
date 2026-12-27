"""Collection, selection and sharding contracts (not test execution results)."""
from __future__ import annotations
from collections import Counter
from itertools import combinations, product
from typing import Any
from .common import (MAX_DETAIL, MAX_ROWS, array, boolean, choice, detail, envelope,
                     fields, identifier, ids, integer, note, require, result, snapshot)


def collection_diff(body: dict[str, Any]) -> dict[str, Any]:
    w = "collection-diff"
    x = envelope(body, w, ("baseline", "candidate", "same_collection_scope"))
    bc, before = snapshot(x["baseline"]); ac, after = snapshot(x["candidate"])
    comparable = boolean(x["same_collection_scope"]) and bc and ac
    old, new = set(before), set(after)
    gone, added = old - new, new - old
    return result(w, {"baseline_listed": len(old), "candidate_listed": len(new), "matched": len(old & new),
                      "baseline_only": len(gone), "candidate_only": len(added), "comparable_complete": comparable},
                  ["collection_decreased"] if comparable and gone else [],
                  [] if comparable else ["collection_scope_or_completion_unverified"],
                  {"baseline_only_slots": detail(before, gone), "candidate_only_slots": detail(after, added)})


def inventory_contract(body: dict[str, Any]) -> dict[str, Any]:
    w = "inventory-contract"
    x = envelope(body, w, ("required", "permitted_optional", "observed"))
    req, opt = ids(x["required"]), ids(x["permitted_optional"])
    require(not set(req) & set(opt), "required and optional inventory overlap")
    complete, observed = snapshot(x["observed"]); found = set(observed)
    missing, unexpected = set(req) - found, found - set(req) - set(opt)
    review: list[str] = []
    note(review, missing and complete, "required_test_not_collected")
    note(review, unexpected, "test_outside_declared_inventory")
    return result(w, {"required": len(req), "required_observed": len(set(req) & found),
                      "required_not_observed": len(missing), "unexpected_observed": len(unexpected),
                      "optional_observed": len(set(opt) & found)}, review,
                  [] if complete else ["collection_incomplete"], {"required_missing_slots": detail(req, missing),
                                                                  "unexpected_slots": detail(observed, unexpected)})


def _shards(value: Any, *, receipts: bool = False) -> tuple[list[str], dict[str, tuple[bool, list[str]]]]:
    names: list[str] = []; out: dict[str, tuple[bool, list[str]]] = {}
    for raw in array(value):
        row = fields(raw, ("id", "tests", "complete") if receipts else ("id", "tests"))
        name = identifier(row["id"])
        require(name not in out, "duplicate shard identity")
        names.append(name); out[name] = (boolean(row["complete"]) if receipts else True, ids(row["tests"]))
    return names, out


def shard_plan(body: dict[str, Any]) -> dict[str, Any]:
    w = "shard-plan"
    x = envelope(body, w, ("inventory", "shards"))
    inv = ids(x["inventory"]); shard_names, shards = _shards(x["shards"])
    require(shard_names, "no declared shards")
    counts = Counter(t for _, rows in shards.values() for t in rows)
    missing = set(inv) - set(counts); overlaps = {k for k, n in counts.items() if n > 1}
    outside = set(counts) - set(inv)
    review: list[str] = []
    note(review, missing, "unassigned_test")
    note(review, overlaps, "test_assigned_to_multiple_shards")
    note(review, outside, "assignment_outside_inventory")
    return result(w, {"shards": len(shards), "inventory": len(inv), "unassigned": len(missing),
                      "overlap_identities": len(overlaps), "outside_inventory": len(outside)}, review, [],
                  {"unassigned_inventory_slots": detail(inv, missing), "overlapping_inventory_slots": detail(inv, overlaps)})


def shard_selection(body: dict[str, Any]) -> dict[str, Any]:
    w = "shard-selection"
    x = envelope(body, w, ("plan", "receipts", "same_invocation_scope"))
    names, plan = _shards(x["plan"]); received, receipts = _shards(x["receipts"], receipts=True)
    scope = boolean(x["same_invocation_scope"])
    review: list[str] = []; unknown: list[str] = []; details: list[dict[str, Any]] = []
    absent = misplaced = omitted = unexpected_shards = partial = 0
    for i, name in enumerate(names, 1):
        if name not in receipts:
            absent += 1; continue
        complete, actual = receipts[name]
        expected = set(plan[name][1]); missing = expected - set(actual); extra = set(actual) - expected
        misplaced += len(extra); omitted += len(missing) if complete and scope else 0
        partial += int(not complete)
        if (missing or extra) and len(details) < MAX_DETAIL:
            details.append({"plan_shard_slot": i, "expected_not_observed": len(missing),
                            "outside_assignment_observed": len(extra), "receipt_complete": complete})
    unexpected_shards = len(set(received) - set(names))
    note(review, scope and (misplaced or unexpected_shards), "observed_selection_outside_assignment")
    note(review, omitted, "complete_shard_omitted_assigned_test")
    note(unknown, absent or partial or not scope, "selection_evidence_incomplete_or_scope_unverified")
    return result(w, {"planned_shards": len(names), "missing_receipts": absent if scope else None,
                      "partial_receipts": partial if scope else None,
                      "unexpected_shards": unexpected_shards if scope else None,
                      "observed_outside_assignment": misplaced if scope else None,
                      "confirmed_complete_omissions": omitted if scope else None}, review, unknown,
                  {"shards": details if scope else []})


def _matrix(value: Any) -> tuple[list[str], list[list[str]]]:
    axes: list[str] = []; options: list[list[str]] = []
    for raw in array(value):
        row = fields(raw, ("axis", "values")); axis = identifier(row["axis"])
        require(axis not in axes, "duplicate parameter axis")
        opts = ids(row["values"]); require(opts, "empty parameter axis")
        axes.append(axis); options.append(opts)
    require(1 <= len(axes) <= 10, "unsupported number of parameter axes")
    return axes, options


def _cells(value: Any, options: list[list[str]]) -> tuple[set[tuple[str, ...]], int]:
    seen: set[tuple[str, ...]] = set(); duplicates = 0
    allowed = [set(v) for v in options]
    for raw in array(value):
        row = tuple(ids(raw, unique=False))
        require(len(row) == len(options) and all(x in allowed[i] for i, x in enumerate(row)), "cell outside declared parameter axes")
        duplicates += int(row in seen); seen.add(row)
    return seen, duplicates


def parameter_matrix(body: dict[str, Any]) -> dict[str, Any]:
    w = "parameter-matrix"
    x = envelope(body, w, ("axes", "observed_cells", "complete"))
    _, opts = _matrix(x["axes"]); complete = boolean(x["complete"])
    count = 1
    for axis in opts:
        count *= len(axis); require(count <= MAX_ROWS, "declared matrix exceeds supported cells")
    observed, dup = _cells(x["observed_cells"], opts)
    missing = count - len(observed)
    expected = list(product(*opts))
    return result(w, {"expected_cells": count, "observed_unique_cells": len(observed), "missing_cells": missing,
                      "duplicate_observations": dup}, ["parameter_combinations_missing"] if complete and missing else [],
                  [] if complete else ["parameter_collection_incomplete"],
                  {"missing_cell_slots": [i for i, cell in enumerate(expected, 1) if cell not in observed][:MAX_DETAIL]})


def pairwise_matrix(body: dict[str, Any]) -> dict[str, Any]:
    w = "pairwise-matrix"
    x = envelope(body, w, ("axes", "observed_cells", "complete"))
    _, opts = _matrix(x["axes"]); require(len(opts) >= 2, "pairwise analysis needs at least two axes")
    complete = boolean(x["complete"]); observed, dup = _cells(x["observed_cells"], opts)
    expected = sum(len(opts[i]) * len(opts[j]) for i, j in combinations(range(len(opts)), 2))
    require(expected <= MAX_ROWS, "declared pair space exceeds supported size")
    require(len(observed) * (len(opts) * (len(opts)-1) // 2) <= 160_000, "observed pair expansion exceeds work bound")
    seen = {(i, j, cell[i], cell[j]) for cell in observed for i, j in combinations(range(len(opts)), 2)}
    missing = expected - len(seen)
    pair_counts = Counter((i,j) for i,j,_,_ in seen)
    gaps = [{"axis_slots": [i + 1, j + 1],
             "missing_pairs": len(opts[i]) * len(opts[j]) - pair_counts[i,j]}
            for i, j in combinations(range(len(opts)), 2)]
    return result(w, {"required_value_pairs": expected, "observed_value_pairs": len(seen), "missing_pairs": missing,
                      "duplicate_observed_cells": dup}, ["pairwise_interactions_missing"] if complete and missing else [],
                  [] if complete else ["parameter_collection_incomplete"], {"axis_pair_gaps": gaps[:MAX_DETAIL]})


def selection_policy(body: dict[str, Any]) -> dict[str, Any]:
    w = "selection-policy"
    x = envelope(body, w, ("test_inventory", "selected", "required_labels", "excluded_labels", "complete"))
    required, excluded = set(ids(x["required_labels"])), set(ids(x["excluded_labels"]))
    require(not required & excluded, "required and excluded labels overlap")
    labels: dict[str, set[str]] = {}; names: list[str] = []
    for raw in array(x["test_inventory"]):
        r = fields(raw, ("id", "labels")); name = identifier(r["id"])
        require(name not in labels, "duplicate test identity")
        labels[name] = set(ids(r["labels"])); names.append(name)
    selected = set(ids(x["selected"])); complete = boolean(x["complete"])
    should = {n for n, ls in labels.items() if required & ls}
    forbidden = {n for n, ls in labels.items() if excluded & ls}
    conflict = should & forbidden
    missing = (should - conflict) - selected; prohibited = (forbidden - conflict) & selected
    unclassified = selected - set(names)
    review: list[str] = []; unknown: list[str] = []
    note(review, missing and complete, "required_label_test_not_selected")
    note(review, prohibited, "excluded_label_test_selected")
    note(unknown, conflict, "conflicting_selection_rules")
    note(unknown, unclassified or not complete, "selection_or_inventory_incomplete")
    return result(w, {"required_not_observed": len(missing), "excluded_selected": len(prohibited),
                      "rule_conflicts": len(conflict), "unknown_selected": len(unclassified)}, review, unknown,
                  {"required_missing_slots": detail(names, missing), "excluded_selected_slots": detail(names, prohibited)})


def collector_health(body: dict[str, Any]) -> dict[str, Any]:
    w = "collector-health"
    x = envelope(body, w, ("expected_collectors", "receipts"))
    expected = ids(x["expected_collectors"]); known: dict[str, str] = {}; totals: Counter[str] = Counter()
    for raw in array(x["receipts"]):
        row = fields(raw, ("id", "status", "collected"))
        name = identifier(row["id"]); require(name not in known, "duplicate collector receipt")
        state = choice(row["status"], ("completed", "error", "cancelled", "partial"))
        collected = integer(row["collected"], hi=MAX_ROWS)
        known[name] = state; totals[state] += 1
        if state == "completed" and collected == 0:
            totals["completed_empty"] += 1
    missing = len(set(expected)-set(known)); unexpected = len(set(known)-set(expected))
    return result(w, {"expected_collectors": len(expected), "missing_receipts": missing,
                      "unexpected_receipts": unexpected, "reported_errors": totals["error"],
                      "reported_empty_completed": totals["completed_empty"], "reported_partial_or_cancelled": totals["cancelled"]+totals["partial"]},
                  ["collector_reported_error"] if totals["error"] else [],
                  ["collection_evidence_missing_or_incomplete"] if missing or unexpected or totals["cancelled"] or totals["partial"] else [],
                  {"missing_collector_slots": detail(expected, set(expected)-set(known))})


def identity_migration(body: dict[str, Any]) -> dict[str, Any]:
    w = "identity-migration"
    x = envelope(body, w, ("baseline", "candidate", "rename_map"))
    bc, before = snapshot(x["baseline"]); ac, after = snapshot(x["candidate"])
    old, new = set(before), set(after); edges: list[tuple[str,str]] = []
    for raw in array(x["rename_map"]):
        r = fields(raw, ("old", "new")); edges.append((identifier(r["old"]), identifier(r["new"])))
    left, right = Counter(a for a,b in edges), Counter(b for a,b in edges)
    valid = {(a,b) for a,b in edges if left[a]==right[b]==1 and a in old-new and b in new-old}
    collision = sum(1 for a,b in edges if left[a]>1 or right[b]>1)
    unmapped_gone=(old-new)-{a for a,b in valid}; unmapped_added=(new-old)-{b for a,b in valid}
    review: list[str] = []; unknown: list[str] = []
    note(review, len(edges)!=len(valid), "rename_map_conflicts_or_unbound")
    note(unknown, not (bc and ac), "collection_evidence_incomplete")
    return result(w, {"declared_mappings": len(edges), "validated_one_to_one": len(valid),
                      "conflicting_mapping_rows": collision, "unmapped_baseline_only": len(unmapped_gone),
                      "unmapped_candidate_only": len(unmapped_added)}, review, unknown,
                  {"unmapped_baseline_slots": detail(before, unmapped_gone), "unmapped_candidate_slots": detail(after, unmapped_added)})


def shard_balance(body: dict[str, Any]) -> dict[str, Any]:
    w = "shard-balance"
    x = envelope(body, w, ("plan", "historical_durations_ms", "same_measurement_context"))
    names, plan = _shards(x["plan"]); require(names, "no declared shards")
    durations: dict[str,int] = {}
    for raw in array(x["historical_durations_ms"]):
        row=fields(raw, ("id","ms")); name=identifier(row["id"])
        require(name not in durations, "duplicate duration observation")
        durations[name]=integer(row["ms"],hi=10**9)
    context=boolean(x["same_measurement_context"])
    loads: list[dict[str,Any]]=[]
    for i,name in enumerate(names,1):
        tests=plan[name][1]; missing=sum(t not in durations for t in tests)
        loads.append({"shard_slot":i,"observed_duration_sum_ms":sum(durations.get(t,0) for t in tests),
                      "missing_duration_observations":missing})
    comparable=context and all(r["missing_duration_observations"]==0 for r in loads)
    spread=max(r["observed_duration_sum_ms"] for r in loads)-min(r["observed_duration_sum_ms"] for r in loads) if comparable else None
    return result(w, {"planned_shards":len(names),"all_duration_observations_available":comparable,
                      "historical_load_spread_ms":spread, "duration_records":len(durations)}, [],
                  [] if comparable else ["load_estimate_incomplete_or_context_unverified"], {"shard_loads":loads[:MAX_DETAIL]})


WORKFLOWS = {
    "collection-diff": collection_diff, "inventory-contract": inventory_contract, "shard-plan": shard_plan,
    "shard-selection": shard_selection, "parameter-matrix": parameter_matrix, "pairwise-matrix": pairwise_matrix,
    "selection-policy": selection_policy, "collector-health": collector_health, "identity-migration": identity_migration,
    "shard-balance": shard_balance,
}
