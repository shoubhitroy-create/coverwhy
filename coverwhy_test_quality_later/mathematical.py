"""Bounded explicit numeric and test-history checks; never execute the test target."""
from __future__ import annotations

from collections import defaultdict
from fractions import Fraction
import math
import re
import struct
from typing import Any

from .core import Report, boolean, choice, integer, label, need, obj, seq, unique_labels


_HEX = re.compile(r"-?0x[01]\.[0-9a-f]{13}p[+-][0-9]{1,4}")


def binary64(raw: Any) -> float:
    need(isinstance(raw, str) and len(raw) <= 28)
    if raw in ("nan", "inf", "-inf"):
        return float(raw)
    # Python float.hex() canonical finite representation, including zeros
    # (hex() emits a single zero mantissa for zero).
    if raw in ("0x0.0p+0", "-0x0.0p+0"):
        return float.fromhex(raw)
    need(_HEX.fullmatch(raw) is not None)
    try:
        value = float.fromhex(raw)
    except (OverflowError, ValueError):
        need(False)
        raise AssertionError("unreachable") from None
    need(math.isfinite(value) and value.hex() == raw)
    return value


def _rank(f: float) -> int:
    bits = struct.unpack(">Q", struct.pack(">d", f))[0]
    mag = bits & ((1 << 63) - 1)
    return -mag if bits >> 63 else mag  # signed zero normalized to same rank


def approx_assertion(data: dict[str, Any], r: Report) -> None:
    d = obj(data, "receipts")
    rows = seq(d["receipts"])
    r.metrics["numeric_receipts"] = len(rows)
    records = []
    for slot, raw in enumerate(rows, 1):
        p = obj(raw, "expected_hex", "actual_hex", "abs_tol_hex", "rel_tol_hex", "max_ulp", "declared_rule", "observed_outcome")
        x, y, atol, rtol = (binary64(p[k]) for k in ("expected_hex", "actual_hex", "abs_tol_hex", "rel_tol_hex"))
        need(math.isfinite(atol) and atol >= 0 and math.isfinite(rtol) and 0 <= rtol < 1)
        ulp_limit = integer(p["max_ulp"], 0, 10**6)
        rule = choice(p["declared_rule"], ("exact_abs_relative", "finite_ulp"))
        claimed = choice(p["observed_outcome"], ("match", "nonmatch", "unknown"))
        finite = math.isfinite(x) and math.isfinite(y)
        abs_ok = rel_ok = approx = ulp_ok = None
        if finite:
            a, b = Fraction.from_float(x), Fraction.from_float(y)
            difference = abs(a - b)
            abs_ok = difference <= Fraction.from_float(atol)
            rel_ok = difference <= Fraction.from_float(rtol) * max(abs(a), abs(b))
            approx = abs_ok or rel_ok
            ulp_ok = abs(_rank(x) - _rank(y)) <= ulp_limit
        elif math.isnan(x) or math.isnan(y):
            approx = False  # declared special behavior; finite ULP unsupported
        else:
            approx = x == y
        selected = approx if rule == "exact_abs_relative" else ulp_ok
        if not r.same_scope:
            selected = approx = abs_ok = rel_ok = ulp_ok = None
        if selected is None or claimed == "unknown":
            r.add("numeric_assertion_outcome_unverified", slot, uncertain=True)
        elif selected != (claimed == "match"):
            r.add("recorded_numeric_assertion_disagrees_with_declared_exact_rule", slot)
        if approx is not None and ulp_ok is not None and approx != ulp_ok:
            r.add("declared_approximate_rules_disagree_for_recorded_values", slot)
        records.append({"slot": slot, "both_values_finite": finite, "absolute_threshold_satisfied": abs_ok,
                        "relative_threshold_satisfied": rel_ok, "exact_abs_relative_satisfied": approx,
                        "finite_ulp_threshold_satisfied": ulp_ok, "selected_rule_satisfied": selected,
                        "recorded_outcome": claimed})
    r.metrics["records"] = records[:1000]
    r.metrics["omitted_records"] = max(0, len(records) - 1000)


def decision_influence(data: dict[str, Any], r: Report) -> None:
    d = obj(data, "condition_ids", "observations")
    conditions = unique_labels(d["condition_ids"], 16)
    need(bool(conditions))
    values: dict[tuple[bool, ...], set[bool]] = defaultdict(set)
    rows = seq(d["observations"])
    for raw in rows:
        p = obj(raw, "conditions", "decision")
        vector = tuple(boolean(v) for v in seq(p["conditions"], 16))
        need(len(vector) == len(conditions))
        values[vector].add(boolean(p["decision"]))
    ambiguous = sum(len(v) != 1 for v in values.values())
    r.metrics.update(condition_count=len(conditions), listed_observations=len(rows), distinct_listed_condition_vectors=len(values),
                     conflicting_decisions_for_same_literal_vector=ambiguous if r.same_scope else None)
    if ambiguous and r.same_scope:
        r.add("same_condition_vector_has_conflicting_decision_results", uncertain=True)
    witness_counts = [0] * len(conditions)
    if r.same_scope:
        for v, decisions in values.items():
            if len(decisions) != 1:
                continue
            for i in range(len(v)):
                # Each unique-cause pair counted once, from false side.
                if v[i]:
                    continue
                other = v[:i] + (True,) + v[i + 1:]
                candidate = values.get(other)
                if candidate is not None and len(candidate) == 1 and candidate != decisions:
                    witness_counts[i] += 1
    r.metrics["condition_slots"] = [{"slot": i, "observed_unique_cause_pair_count": n if r.same_scope else None}
                                    for i, n in enumerate(witness_counts, 1)]
    r.metrics["conditions_with_observed_unique_cause_pair"] = sum(n > 0 for n in witness_counts) if r.same_scope else None
    for i, n in enumerate(witness_counts, 1):
        if not n:
            r.add("no_observed_unique_cause_decision_pair", i, uncertain=not r.comparable or bool(ambiguous))
    if not rows:
        r.add("no_observed_decision_vectors", uncertain=True)


def register_history(data: dict[str, Any], r: Report) -> None:
    d = obj(data, "initial_value", "operations")
    initial = label(d["initial_value"])
    rows = seq(d["operations"], 12)
    ops = []
    ids = set()
    pending = 0
    for raw in rows:
        p = obj(raw, "id", "kind", "start", "end", "value")
        ident, kind = label(p["id"]), choice(p["kind"], ("read", "write"))
        need(ident not in ids)
        ids.add(ident)
        a = integer(p["start"])
        b = integer(p["end"], a) if p["end"] is not None else None
        if b is None:
            pending += 1
            if kind == "write" or p["value"] is not None:
                label(p["value"])
            continue
        ops.append((kind, a, b, label(p["value"])))
    r.metrics.update(listed_operations=len(rows), completed_operation_records=len(ops), pending_operations=pending,
                     bounded_model_result="unverified", witness_operation_slots=None)
    if pending or not r.comparable or not rows:
        r.add("register_history_incomplete_or_scope_unverified", uncertain=True)
        return
    # Real-time precedence only for strictly earlier completion; tied clocks
    # do not assert an event order. Single register and no failed operations.
    prec = [sum(1 << j for j, (_, _, end, _) in enumerate(ops) if i != j and end < start)
            for i, (_, start, _, _) in enumerate(ops)]
    total = (1 << len(ops)) - 1
    failed: set[tuple[int, str]] = set()
    def search(used: int, current: str) -> list[int] | None:
        if used == total:
            return []
        state = (used, current)
        if state in failed:
            return None
        for i, (kind, _, _, value) in enumerate(ops):
            bit = 1 << i
            if used & bit or prec[i] & ~used or (kind == "read" and value != current):
                continue
            rest = search(used | bit, value if kind == "write" else current)
            if rest is not None:
                return [i + 1] + rest
        failed.add(state)
        return None
    witness = search(0, initial)
    if witness is None:
        r.metrics["bounded_model_result"] = "no_consistent_serial_register_witness"
        r.add("recorded_complete_single_register_history_has_no_realtime_consistent_serialization")
    else:
        r.metrics.update(bounded_model_result="serial_register_witness_found", witness_operation_slots=witness)


def conflict_serialization(data: dict[str, Any], r: Report) -> None:
    d = obj(data, "committed_transactions", "operations")
    transaction_ids = unique_labels(d["committed_transactions"], 128)
    indices = {t: i for i, t in enumerate(transaction_ids)}
    rows = seq(d["operations"])
    previous: dict[str, tuple[set[int], set[int]]] = {}
    links: set[tuple[int, int]] = set()
    observed_tx: set[int] = set()
    for raw in rows:
        p = obj(raw, "transaction", "key", "kind")
        tx, key, kind = label(p["transaction"]), label(p["key"]), choice(p["kind"], ("read", "write"))
        need(tx in indices)
        i = indices[tx]
        observed_tx.add(i)
        readers, writers = previous.setdefault(key, (set(), set()))
        conflicting = writers if kind == "read" else writers | readers
        links.update((j, i) for j in conflicting if j != i)
        (readers if kind == "read" else writers).add(i)
    r.metrics.update(listed_committed_transactions=len(indices), listed_operations=len(rows),
                     committed_transactions_with_no_listed_operation=len(indices) - len(observed_tx),
                     directed_conflict_edges=None, bounded_model_result="unverified", one_serial_order_slots=None)
    if not r.comparable or not rows or len(observed_tx) != len(indices):
        r.add("transaction_access_order_scope_or_receipts_unverified", uncertain=True)
        return
    # Conflict-serializability of the complete declared read/write schedule,
    # not MVCC semantics, recovery or every possible database schedule.
    degrees = [0] * len(indices)
    graph: dict[int, set[int]] = defaultdict(set)
    for a, b in links:
        graph[a].add(b)
        degrees[b] += 1
    order: list[int] = []
    zero = sorted(i for i, n in enumerate(degrees) if n == 0)
    while zero:
        a = zero.pop(0)
        order.append(a + 1)
        for b in sorted(graph[a]):
            degrees[b] -= 1
            if degrees[b] == 0:
                zero.append(b)
        zero.sort()
    r.metrics["directed_conflict_edges"] = len(links)
    if len(order) != len(indices):
        r.metrics["bounded_model_result"] = "conflict_graph_contains_cycle"
        r.add("complete_recorded_transaction_schedule_not_conflict_serializable")
    else:
        r.metrics.update(bounded_model_result="conflict_graph_acyclic", one_serial_order_slots=order)
