"""Offline saved execution receipt and artifact lineage diagnostics. No artifact I/O."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict, deque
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

RECEIPT = "coverwhy-pipeline-receipt-v1"
REPORT = "coverwhy-lineage-review-v1"
MAX_BYTES = 8 * 1024 * 1024
MAX_STAGES = 4096
MAX_ITEMS = 32_768
MAX_PARTITIONS = 100_000
MAX_ROWS = 10**15
DETAILS = 1000
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z", re.ASCII)
_DIGEST = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_PRIVATE = re.compile(r"secret|credential|password|passwd|access[-_.]?token|api[-_.]?key|private[-_.]?key", re.I)
STATUSES = {"succeeded", "failed", "skipped", "not-run", "unknown"}
EXTENTS = {"whole", "subset", "unknown"}
_LIMITS = [
    "Saved user/producer execution receipts only. No actual artifact, data file, schema, partition, workflow, source or external service is opened or executed.",
    "Observed records and digest/schema/row/partition declarations are not independently verified. Contradictory references indicate receipt disagreement, not proof of corrupted data.",
    "Missing records, missing fields and incomplete scope are unknown evidence, not a succeeded run, deleted data or proof that a step did not execute.",
    "Equal output digests beside changed input digests are an observation only (filtering, aggregation, caching, recording errors and other causes remain possible). No automatic staleness or root-cause inference.",
    "Downstream paths are possible explicit declared lineage, including unverified/cross-run edges. They are not actual row-level propagation, proof of impact or a safe-deployment decision.",
    "All findings are private advisory observations; no raw IDs, digests, schema content, partition labels, data values or default gate.",
]
Ref = tuple[Optional[str], str]
Edge = tuple[str, str, str]  # producer, consumer, artifact
OutputKey = tuple[str, str]  # stage, artifact


class LineageInputError(ValueError):
    """Curated private errors."""


def _obj(value: Any, keys: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != keys:
        raise LineageInputError("invalid or unsupported execution receipt object schema")
    return value


def _array(value: Any, maximum: int, label: str) -> list[Any]:
    if not isinstance(value, list) or len(value) > maximum:
        raise LineageInputError(f"{label} must be a bounded list")
    return value


def _id(value: Any, *, optional: bool = False) -> Optional[str]:
    if value is None and optional:
        return None
    if not isinstance(value, str) or not _ID.fullmatch(value) or _PRIVATE.search(value) or ".." in value or value.endswith("."):
        raise LineageInputError("use bounded opaque portable aliases; never paths, URLs, credentials or content")
    return value


def _name(value: Any) -> str:
    result = _id(value)
    assert result is not None
    return result


def _digest(value: Any) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str) or not _DIGEST.fullmatch(value):
        raise LineageInputError("digest and schema evidence must be a lowercase SHA-256 identifier or null")
    return value


def _insert(target: dict[Any, Any], key: Any, value: Any, role: str) -> None:
    if key in target:
        raise LineageInputError(f"duplicate {role}")
    target[key] = value


@dataclass
class Budget:
    items: int = 0
    partitions: int = 0

    def item(self, n: int = 1) -> None:
        self.items += n
        if self.items > MAX_ITEMS:
            raise LineageInputError("receipt exceeds aggregate stage/artifact/edge record limit")

    def part(self, raw: Any) -> Optional[frozenset[str]]:
        if raw is None:
            return None
        items = _array(raw, MAX_PARTITIONS, "partition evidence")
        self.partitions += len(items)
        if self.partitions > MAX_PARTITIONS:
            raise LineageInputError("receipt exceeds aggregate partition evidence limit")
        result = frozenset(_name(value) for value in items)
        if len(result) != len(items):
            raise LineageInputError("duplicate partition identity in a receipt field")
        return result


@dataclass(frozen=True)
class Metadata:
    digest: Optional[str] = field(repr=False)
    schema_digest: Optional[str] = field(repr=False)
    rows: Optional[int]
    partitions: Optional[frozenset[str]] = field(repr=False)


@dataclass(frozen=True)
class Input:
    producer: Optional[str] = field(repr=False)
    artifact: str = field(repr=False)
    producer_run: Optional[str] = field(repr=False)
    extent: str
    value: Metadata = field(repr=False)


@dataclass(frozen=True)
class Stage:
    required: bool
    expected: dict[str, Optional[frozenset[str]]] = field(repr=False)


@dataclass(frozen=True)
class Execution:
    status: str
    inputs: dict[Ref, Input] = field(repr=False)
    outputs: dict[str, Metadata] = field(repr=False)


@dataclass(frozen=True)
class Receipt:
    scope: str = field(repr=False)
    complete: bool
    run_id: str = field(repr=False)
    stages: dict[str, Stage] = field(repr=False)
    edges: dict[Edge, bool] = field(repr=False)
    executions: dict[str, Execution] = field(repr=False)


_META = {"digest", "schema_digest", "rows", "partitions"}


def _metadata(row: dict[str, Any], budget: Budget) -> Metadata:
    count = row["rows"]
    if count is not None and (type(count) is not int or not 0 <= count <= MAX_ROWS):
        raise LineageInputError("row count must be a bounded nonnegative exact integer or null")
    return Metadata(_digest(row["digest"]), _digest(row["schema_digest"]), count, budget.part(row["partitions"]))


def parse_receipt(raw: Any) -> Receipt:
    doc = _obj(raw, {"schema", "scope", "run_id", "stages", "edges", "executions"})
    if doc["schema"] != RECEIPT:
        raise LineageInputError("unsupported saved pipeline receipt schema")
    scope = _obj(doc["scope"], {"id", "complete"})
    if type(scope["complete"]) is not bool:
        raise LineageInputError("scope completeness must be an explicit boolean assertion")
    budget = Budget()
    stages: dict[str, Stage] = {}
    for raw_stage in _array(doc["stages"], MAX_STAGES, "stages"):
        row = _obj(raw_stage, {"id", "required", "expected_outputs"})
        budget.item()
        if type(row["required"]) is not bool:
            raise LineageInputError("required stage status must be an explicit boolean")
        expected: dict[str, Optional[frozenset[str]]] = {}
        for raw_out in _array(row["expected_outputs"], MAX_ITEMS, "expected outputs"):
            output = _obj(raw_out, {"artifact", "required_partitions"})
            budget.item()
            _insert(expected, _name(output["artifact"]), budget.part(output["required_partitions"]), "expected output identity")
        _insert(stages, _name(row["id"]), Stage(row["required"], expected), "declared stage identity")
    edges: dict[Edge, bool] = {}
    for raw_edge in _array(doc["edges"], MAX_ITEMS, "declared edges"):
        edge = _obj(raw_edge, {"producer", "consumer", "artifact", "same_run"})
        budget.item()
        key = (_name(edge["producer"]), _name(edge["consumer"]), _name(edge["artifact"]))
        source, target, artifact = key
        if source not in stages or target not in stages or artifact not in stages[source].expected:
            raise LineageInputError("declared lineage edge must reference listed stages and a declared producer output")
        if type(edge["same_run"]) is not bool:
            raise LineageInputError("edge same-run obligation must be explicit boolean")
        _insert(edges, key, edge["same_run"], "declared lineage edge")
    executions: dict[str, Execution] = {}
    for raw_execution in _array(doc["executions"], MAX_STAGES, "execution records"):
        row = _obj(raw_execution, {"stage", "status", "inputs", "outputs"})
        budget.item()
        stage_id, status = _name(row["stage"]), row["status"]
        if stage_id not in stages or not isinstance(status, str) or status not in STATUSES:
            raise LineageInputError("execution must name a declared stage and a supported explicit outcome")
        inputs: dict[Ref, Input] = {}
        for raw_input in _array(row["inputs"], MAX_ITEMS, "recorded inputs"):
            source_input = _obj(raw_input, {"producer", "artifact", "producer_run", "extent"} | _META)
            budget.item()
            producer = _id(source_input["producer"], optional=True)
            artifact = _name(source_input["artifact"])
            run_id = _id(source_input["producer_run"], optional=True)
            extent = source_input["extent"]
            if not isinstance(extent, str) or extent not in EXTENTS:
                raise LineageInputError("input extent must be whole, subset or unknown")
            _insert(inputs, (producer, artifact), Input(producer, artifact, run_id, extent, _metadata(source_input, budget)), "recorded input identity")
        outputs: dict[str, Metadata] = {}
        for raw_output in _array(row["outputs"], MAX_ITEMS, "recorded outputs"):
            output = _obj(raw_output, {"artifact"} | _META)
            budget.item()
            _insert(outputs, _name(output["artifact"]), _metadata(output, budget), "recorded output identity")
        _insert(executions, stage_id, Execution(status, inputs, outputs), "execution stage identity")
    return Receipt(_name(scope["id"]), scope["complete"], _name(doc["run_id"]), stages, edges, executions)


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        _insert(result, key, value, "JSON object key")
    return result


def _integer(raw: str) -> int:
    if len(raw) > 16:
        raise LineageInputError("JSON numeric token exceeds exact count limit")
    return int(raw)


def _noninteger(_: str) -> NoReturn:
    raise LineageInputError("floating or non-finite JSON numbers are unsupported")


def _read(path: str) -> Receipt:
    try:
        target = validate_root(path)
        if not allowed(target.name):
            raise LineageInputError("select a safe local regular execution receipt JSON file")
        with directory(target.parent) as parent:
            data = parent.read(target.name, parent.stat(target.name), MAX_BYTES)
        doc = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_unique, parse_int=_integer,
                         parse_float=_noninteger, parse_constant=_noninteger)
        return parse_receipt(doc)
    except LineageInputError:
        raise
    except (OSError, ValueError, OverflowError, RecursionError):
        raise LineageInputError("could not read a bounded, valid local receipt JSON file") from None


class View:
    def __init__(self, receipts: Sequence[Receipt]):
        stages = {name for r in receipts for name in r.stages}
        artifacts = {artifact for r in receipts for stage in r.stages.values() for artifact in stage.expected}
        for r in receipts:
            for execution in r.executions.values():
                artifacts.update(execution.outputs)
                for source, artifact in execution.inputs:
                    if source is not None:
                        stages.add(source)
                    artifacts.add(artifact)
        self.stages = {name: f"s{i}" for i, name in enumerate(sorted(stages), 1)}
        self.artifacts = {name: f"a{i}" for i, name in enumerate(sorted(artifacts), 1)}

    def stage(self, name: Optional[str]) -> Optional[str]:
        return None if name is None else self.stages[name]

    def output(self, stage: str, artifact: str) -> dict[str, Any]:
        return {"stage": self.stage(stage), "artifact": self.artifacts[artifact]}

    def edge(self, key: Edge) -> dict[str, Any]:
        a, b, c = key
        return {"producer": self.stage(a), "consumer": self.stage(b), "artifact": self.artifacts[c]}

    def input(self, stage: str, ref: Ref) -> dict[str, Any]:
        return {"consumer": self.stage(stage), "producer": self.stage(ref[0]), "artifact": self.artifacts[ref[1]]}


def _bounded(rows: list[Any]) -> dict[str, Any]:
    return {"count": len(rows), "rows": rows[:DETAILS], "omitted": max(0, len(rows) - DETAILS)}


def _status(receipt: Receipt, stage: str) -> str:
    if stage not in receipt.stages:
        return "undeclared"
    exe = receipt.executions.get(stage)
    return exe.status if exe is not None else "record-missing"


@dataclass(frozen=True)
class OutputEvidence:
    missing: frozenset[OutputKey] = field(repr=False)
    partitions_missing: dict[OutputKey, frozenset[str]] = field(repr=False)
    partitions_unknown: frozenset[OutputKey] = field(repr=False)
    unexpected: frozenset[OutputKey] = field(repr=False)
    no_stage_record: frozenset[OutputKey] = field(repr=False)


def _outputs(receipt: Receipt) -> OutputEvidence:
    missing: set[OutputKey] = set()
    no_record: set[OutputKey] = set()
    unknown: set[OutputKey] = set()
    partition_short: dict[OutputKey, frozenset[str]] = {}
    unexpected: set[OutputKey] = set()
    for name, stage in receipt.stages.items():
        exe = receipt.executions.get(name)
        for output, required in stage.expected.items():
            key = (name, output)
            if exe is None:
                no_record.add(key)
                continue
            recorded = exe.outputs.get(output)
            if recorded is None:
                missing.add(key)
            elif required is not None and required:
                if recorded.partitions is None:
                    unknown.add(key)
                else:
                    absent = required - recorded.partitions
                    if absent:
                        partition_short[key] = absent
        if exe is not None:
            unexpected.update((name, output) for output in exe.outputs.keys() - stage.expected.keys())
    return OutputEvidence(frozenset(missing), partition_short, frozenset(unknown), frozenset(unexpected), frozenset(no_record))


def _output_fields(value: OutputEvidence, view: View) -> dict[str, Any]:
    return {"expected_output_not_recorded": _bounded([view.output(*k) for k in sorted(value.missing)]),
            "expected_output_stage_record_missing": _bounded([view.output(*k) for k in sorted(value.no_stage_record)]),
            "required_partitions_missing": _bounded([{**view.output(*k), "missing_partition_count": len(parts)} for k, parts in sorted(value.partitions_missing.items())]),
            "required_partition_observations_missing": sum(len(v) for v in value.partitions_missing.values()),
            "required_partition_coverage_unknown": _bounded([view.output(*k) for k in sorted(value.partitions_unknown)]),
            "unexpected_recorded_outputs": _bounded([view.output(*k) for k in sorted(value.unexpected)])}


def _digest_state(a: Optional[str], b: Optional[str]) -> str:
    return "unknown" if a is None or b is None else "same" if a == b else "changed"


def _compare_values(a: Metadata, b: Metadata) -> dict[str, Any]:
    return {"digest": _digest_state(a.digest, b.digest), "schema_digest": _digest_state(a.schema_digest, b.schema_digest),
            "rows": {"baseline": a.rows, "candidate": b.rows, "delta": b.rows-a.rows if a.rows is not None and b.rows is not None else None},
            "partitions": {"baseline_count": None if a.partitions is None else len(a.partitions),
                           "candidate_count": None if b.partitions is None else len(b.partitions),
                           "added": None if a.partitions is None or b.partitions is None else len(b.partitions-a.partitions),
                           "removed": None if a.partitions is None or b.partitions is None else len(a.partitions-b.partitions)}}


def _fields(value: Metadata) -> dict[str, Any]:
    return {"digest_recorded": value.digest is not None, "schema_digest_recorded": value.schema_digest is not None,
            "rows": value.rows, "partition_count": None if value.partitions is None else len(value.partitions)}


def _lineage_row(receipt: Receipt, key: Edge) -> dict[str, Any]:
    source, target, artifact = key
    consumer = receipt.executions.get(target)
    producer = receipt.executions.get(source)
    recorded = consumer.inputs.get((source, artifact)) if consumer else None
    out = producer.outputs.get(artifact) if producer else None
    expected = receipt.edges.get(key)
    result: dict[str, Any] = {"same_run_required": expected,
                              "producer_status": _status(receipt, source), "consumer_status": _status(receipt, target)}
    if expected is None:
        state = "unlisted-producer-reference" if source not in receipt.stages else "undeclared-input-reference"
    elif recorded is None:
        state = "consumer-stage-record-missing" if consumer is None else "consumer-input-reference-missing"
    elif recorded.producer_run is None:
        state = "producer-run-reference-unknown"
    elif recorded.producer_run != receipt.run_id:
        state = "different-run-reference" if expected else "prior-or-external-run-unverified"
    elif out is None:
        state = "producer-stage-record-missing" if producer is None else "producer-output-record-missing"
    elif recorded.extent != "whole":
        state = "nonwhole-consumption-unverified"
    else:
        # Exact same-run reference to the whole artifact. We compare the
        # metadata declarations only; unknown fields can never imply a match.
        a, b = out, recorded.value
        pairs = {"digest": (a.digest, b.digest), "schema_digest": (a.schema_digest, b.schema_digest),
                 "rows": (a.rows, b.rows), "partitions": (a.partitions, b.partitions)}
        disagreement = []
        unknown = []
        match = []
        for field_name, (left, right) in pairs.items():
            if left is None or right is None:
                unknown.append(field_name)
            elif left == right:
                match.append(field_name)
            else:
                disagreement.append(field_name)
        state = "contradictory-metadata" if disagreement else "partial-metadata-match" if unknown and match else "metadata-unknown" if unknown else "recorded-metadata-match"
        result.update(contradictory_fields=disagreement, unknown_fields=unknown, matching_fields=match)
    if recorded is not None:
        result["extent"] = recorded.extent
    result["status"] = state
    return result


def _edge_checks(receipt: Receipt) -> dict[Edge, dict[str, Any]]:
    keys = set(receipt.edges)
    keys.update((source, stage, artifact) for stage, execution in receipt.executions.items() for source, artifact in execution.inputs if source is not None)
    return {key: _lineage_row(receipt, key) for key in sorted(keys)}


def _external_count(receipt: Receipt) -> int:
    return sum(source is None for execution in receipt.executions.values() for source, _ in execution.inputs)


def _lineage_summary(receipt: Receipt, rows: dict[Edge, dict[str, Any]], view: View) -> dict[str, Any]:
    return {"recorded_status_counts": dict(sorted(Counter(r["status"] for r in rows.values()).items())),
            "external_inputs_unverified": _external_count(receipt),
            "observations": _bounded([{**view.edge(key), **row} for key, row in sorted(rows.items())])}


def _summary(receipt: Receipt) -> dict[str, Any]:
    stages = [_status(receipt, name) for name in receipt.stages]
    required = [_status(receipt, name) for name, value in receipt.stages.items() if value.required]
    return {"declared_stages": len(stages), "required_stages": len(required), "execution_records": len(receipt.executions),
            "declared_edges": len(receipt.edges), "required_stage_outcome_counts": dict(sorted(Counter(required).items())),
            "all_stage_outcome_counts": dict(sorted(Counter(stages).items())),
            "reported_succeeded_required_stages": required.count("succeeded"),
            "required_stage_records_not_reported_succeeded": len(required) - required.count("succeeded"),
            "complete_scope_asserted": receipt.complete,
            "receipt_evidence_limited": not receipt.complete or not receipt.stages or any(s in {"record-missing", "unknown"} for s in stages)}


_ISSUE_LINEAGE = {"contradictory-metadata", "different-run-reference", "unlisted-producer-reference", "undeclared-input-reference"}


def inspect(receipt: Receipt) -> dict[str, Any]:
    view = View([receipt])
    output = _outputs(receipt)
    lineage = _edge_checks(receipt)
    summary = _summary(receipt)
    review = []
    if summary["required_stage_records_not_reported_succeeded"]:
        review.append("Some required stages are failed, skipped, not-run, unknown or missing records. Check the actual run receipt/log before relying on outputs.")
    if output.missing or output.no_stage_record or output.partitions_missing or output.partitions_unknown:
        review.append("Expected artifact or partition evidence is missing or incomplete. Verify the declared output contract and actual written artifacts independently.")
    if any(row["status"] in _ISSUE_LINEAGE for row in lineage.values()):
        review.append("Review contradictory or different-run/undeclared lineage references against the intended producer and recorded run. This does not prove stale or corrupted data.")
    if any(row["status"] != "recorded-metadata-match" for row in lineage.values()) or _external_count(receipt):
        review.append("Some consumption metadata is unknown, subset, external, different-run or otherwise unmatched; do not assume producer-consumer agreement.")
    return {"schema": REPORT, "kind": "inspect", "status": "limited-receipt" if summary["receipt_evidence_limited"] else "observed-receipt",
            "advisory_only": True, "current": summary, "stages": _bounded([{"stage": view.stage(name), "required": stage.required,
                                                                           "status": _status(receipt, name)} for name, stage in sorted(receipt.stages.items())]),
            "outputs": _output_fields(output, view), "lineage": _lineage_summary(receipt, lineage, view), "review_reasons": review, "limitations": _LIMITS}


def _refsort(ref: Ref) -> tuple[str, str]:
    return (ref[0] or "", ref[1])


def _metadata_changes(base: Receipt, candidate: Receipt, view: View) -> dict[str, Any]:
    output_rows: list[dict[str, Any]] = []
    input_rows: list[dict[str, Any]] = []
    unchanged_output_changed_input: list[dict[str, Any]] = []
    output_digest_changes = 0
    input_digest_changes = 0
    for name in sorted(base.executions.keys() | candidate.executions.keys()):
        old, new = base.executions.get(name), candidate.executions.get(name)
        before = {} if old is None else old.outputs
        after = {} if new is None else new.outputs
        for artifact in sorted(before.keys() | after.keys()):
            x, y = before.get(artifact), after.get(artifact)
            if x is None or y is None:
                output_rows.append({**view.output(name, artifact), "status": "only-candidate-record" if x is None else "only-baseline-record",
                                    "baseline": _fields(x) if x else None, "candidate": _fields(y) if y else None})
            elif x != y:
                changes = _compare_values(x, y)
                output_digest_changes += changes["digest"] == "changed"
                output_rows.append({**view.output(name, artifact), "status": "changed-recorded-metadata", **changes})
        old_inputs = {} if old is None else old.inputs
        new_inputs = {} if new is None else new.inputs
        aligned = old_inputs.keys() == new_inputs.keys() and bool(old_inputs)
        changed = 0
        for ref in sorted(old_inputs.keys() | new_inputs.keys(), key=_refsort):
            i, j = old_inputs.get(ref), new_inputs.get(ref)
            row = view.input(name, ref)
            if i is None or j is None:
                input_rows.append({**row, "status": "only-candidate-record" if i is None else "only-baseline-record",
                                   "baseline": _fields(i.value) if i else None, "candidate": _fields(j.value) if j else None})
            elif i.extent != j.extent or i.extent != "whole":
                aligned = False
                # Different or unknown/subset extents are not comparable artifact
                # metadata. A recorded change may reflect a different selection.
                if i.value != j.value or i.extent != j.extent:
                    input_rows.append({**row, "status": "input-extent-not-comparable", "baseline_extent": i.extent,
                                       "candidate_extent": j.extent, "baseline": _fields(i.value), "candidate": _fields(j.value)})
            elif i.value != j.value:
                changes = _compare_values(i.value, j.value)
                changed += changes["digest"] == "changed"
                input_digest_changes += changes["digest"] == "changed"
                input_rows.append({**row, "status": "changed-recorded-metadata", **changes})
        # Equality of captured output digest sets does not imply a computed
        # result or correct processing. Require nonempty exact output identity
        # sets, all known equal digests, comparable whole-input extents, and an
        # explicit changed input digest. Unknowns never establish equality.
        if (aligned and changed and before and before.keys() == after.keys()
                and all(x.digest is not None and x.digest == after[n].digest for n, x in before.items())):
            unchanged_output_changed_input.append({"stage": view.stage(name), "changed_known_input_digests": changed,
                                                   "equal_recorded_output_digests": len(before),
                                                   "baseline_status": _status(base, name), "candidate_status": _status(candidate, name)})
    return {"inputs": _bounded(input_rows), "outputs": _bounded(output_rows),
            "changed_known_input_digests": input_digest_changes, "changed_known_output_digests": output_digest_changes,
            "changed_input_equal_output_digest_observations": _bounded(unchanged_output_changed_input)}


def _expected_map(receipt: Receipt) -> dict[OutputKey, Optional[frozenset[str]]]:
    return {(stage, artifact): partitions for stage, spec in receipt.stages.items() for artifact, partitions in spec.expected.items()}


def _contract_drift(base: Receipt, candidate: Receipt, view: View) -> dict[str, Any]:
    old, new = _expected_map(base), _expected_map(candidate)
    return {"stages_only_baseline": _bounded([view.stage(n) for n in sorted(base.stages.keys() - candidate.stages.keys())]),
            "stages_only_candidate": _bounded([view.stage(n) for n in sorted(candidate.stages.keys() - base.stages.keys())]),
            "required_stage_flag_changed": _bounded([{"stage": view.stage(n), "baseline_required": base.stages[n].required,
                                                      "candidate_required": candidate.stages[n].required}
                                                     for n in sorted(base.stages.keys() & candidate.stages.keys()) if base.stages[n].required != candidate.stages[n].required]),
            "expected_outputs_only_baseline": _bounded([view.output(*key) for key in sorted(old.keys() - new.keys())]),
            "expected_outputs_only_candidate": _bounded([view.output(*key) for key in sorted(new.keys() - old.keys())]),
            "required_partition_contract_changed": _bounded([{**view.output(*key),
                                                               "baseline_count": None if old[key] is None else len(old[key] or ()),
                                                               "candidate_count": None if new[key] is None else len(new[key] or ()),
                                                               "added_required": None if old[key] is None or new[key] is None else len((new[key] or frozenset()) - (old[key] or frozenset())),
                                                               "removed_required": None if old[key] is None or new[key] is None else len((old[key] or frozenset()) - (new[key] or frozenset()))}
                                                              for key in sorted(old.keys() & new.keys()) if old[key] != new[key]]),
            "declared_edges_only_baseline": _bounded([view.edge(key) for key in sorted(base.edges.keys() - candidate.edges.keys())]),
            "declared_edges_only_candidate": _bounded([view.edge(key) for key in sorted(candidate.edges.keys() - base.edges.keys())]),
            "same_run_obligation_changed": _bounded([{**view.edge(key), "baseline": base.edges[key], "candidate": candidate.edges[key]}
                                                       for key in sorted(base.edges.keys() & candidate.edges.keys()) if base.edges[key] != candidate.edges[key]])}


def _expected_drift(base: Receipt, candidate: Receipt, after: OutputEvidence, view: View) -> dict[str, Any]:
    old, new = _expected_map(base), _expected_map(candidate)
    common_contract = old.keys() & new.keys()
    newly_missing = []
    lost_partition_rows = []
    for key in sorted(common_contract):
        name, artifact = key
        old_record = base.executions.get(name)
        new_record = candidate.executions.get(name)
        old_output = old_record.outputs.get(artifact) if old_record else None
        new_output = new_record.outputs.get(artifact) if new_record else None
        if old_output is not None and key in after.missing:
            newly_missing.append(view.output(*key))
        if (old_output is not None and new_output is not None and old[key] is not None and new[key] is not None
                and old_output.partitions is not None and new_output.partitions is not None):
            common_required = (old[key] or frozenset()) & (new[key] or frozenset())
            lost = common_required & (old_output.partitions - new_output.partitions)
            if lost:
                lost_partition_rows.append({**view.output(*key), "newly_missing_common_required_partitions": len(lost)})
    return {"previously_recorded_common_expected_output_now_missing": _bounded(newly_missing),
            "previously_recorded_common_required_partitions_now_missing": _bounded(lost_partition_rows),
            "newly_missing_common_required_partition_count": sum(row["newly_missing_common_required_partitions"] for row in lost_partition_rows)}


def compare(base: Receipt, candidate: Receipt) -> dict[str, Any]:
    view = View([base, candidate])
    a, b = _outputs(base), _outputs(candidate)
    old_lineage, new_lineage = _edge_checks(base), _edge_checks(candidate)
    old_summary, new_summary = _summary(base), _summary(candidate)
    same_scope = base.scope == candidate.scope
    distinct = base.run_id != candidate.run_id
    contract = _contract_drift(base, candidate, view)
    contracts_same = not any(row["count"] for row in contract.values())
    comparable = same_scope and distinct and contracts_same and not old_summary["receipt_evidence_limited"] and not new_summary["receipt_evidence_limited"]
    stage_transitions = []
    required_succeeded_lost = []
    for name in sorted(base.stages.keys() | candidate.stages.keys()):
        old, new = _status(base, name), _status(candidate, name)
        if old != new:
            row = {"stage": view.stage(name), "baseline": old, "candidate": new}
            stage_transitions.append(row)
            if name in base.stages and name in candidate.stages and base.stages[name].required and candidate.stages[name].required and old == "succeeded" and new != "succeeded":
                required_succeeded_lost.append(row)
    # Compare issue observations by exact edge/status/fields, not raw IDs or
    # digests. A continuing same-category contradiction is a continuing
    # observation; it does not establish the same underlying artifact problem.
    new_issues = []
    persistent = []
    no_longer = []
    lineage_transitions = []
    for key in sorted(old_lineage.keys() | new_lineage.keys()):
        old_view, new_view = old_lineage.get(key), new_lineage.get(key)
        x, y = old_view["status"] if old_view else None, new_view["status"] if new_view else None
        old_issue = x in _ISSUE_LINEAGE; new_issue = y in _ISSUE_LINEAGE
        fields_equal = (old_view or {}).get("contradictory_fields") == (new_view or {}).get("contradictory_fields")
        observation = {**view.edge(key), "baseline": x, "candidate": y,
                       "baseline_contradictory_fields": (old_view or {}).get("contradictory_fields", []),
                       "candidate_contradictory_fields": (new_view or {}).get("contradictory_fields", [])}
        if x != y or not fields_equal:
            lineage_transitions.append(observation)
        if new_issue:
            if old_issue and x == y and fields_equal:
                persistent.append(observation)
            else:
                new_issues.append(observation)
        elif old_issue:
            no_longer.append(observation)
    metadata = _metadata_changes(base, candidate, view)
    expectations = _expected_drift(base, candidate, b, view)
    review = []
    if not comparable:
        review.append("Different/incomplete receipt scope, same run identity, uncertain records or changed declared contract limit baseline/current comparisons.")
    if required_succeeded_lost:
        review.append("Previously recorded succeeded required stages are now not recorded succeeded. Review actual status and missing records, rather than assuming a stage was skipped.")
    if expectations["previously_recorded_common_expected_output_now_missing"]["count"] or expectations["newly_missing_common_required_partition_count"]:
        review.append("Previously recorded common required artifact/partition evidence is absent from the new receipt; check actual written outputs independently.")
    if new_issues or persistent:
        review.append("Review newly observed or continuing contradictory, different-run or undeclared lineage references against the declared producer contract.")
    if metadata["changed_input_equal_output_digest_observations"]["count"]:
        review.append("Some whole-input digests changed while that stage's recorded output digest set stayed equal. This observation does not establish stale output or its cause.")
    if b.missing or b.no_stage_record or b.partitions_missing or b.partitions_unknown:
        review.append("Current expected outputs or partition observations are missing or unknown; inspect the saved run evidence and producer logs.")
    return {"schema": REPORT, "kind": "compare", "status": "observed-comparison" if comparable else "limited-receipt-comparison",
            "advisory_only": True, "scope": {"same_declared_scope": same_scope, "distinct_recorded_run_ids": distinct,
                                               "same_declared_contract": contracts_same, "comparable_receipt_assertions": comparable, "scope_proven": False},
            "baseline": old_summary, "candidate": new_summary, "contract_drift": contract,
            "stage_transitions": _bounded(stage_transitions), "required_previously_succeeded_now_not_succeeded": _bounded(required_succeeded_lost),
            "baseline_outputs": _output_fields(a, view), "candidate_outputs": _output_fields(b, view), "expected_output_drift": expectations,
            "lineage": {"baseline": _lineage_summary(base, old_lineage, view), "candidate": _lineage_summary(candidate, new_lineage, view),
                        "status_transitions": _bounded(lineage_transitions), "new_or_changed_issue_observations": _bounded(new_issues), "continuing_issue_observations": _bounded(persistent),
                        "no_longer_observed_issues": _bounded(no_longer)}, "metadata_changes": metadata,
            "review_reasons": review, "limitations": _LIMITS}


def _cycle_in_edges(nodes: set[str], edges: set[Edge]) -> bool:
    # Kahn's algorithm, no user-controlled recursion; parallel artifact edges
    # are counted consistently in indegree and traversal.
    indegree = {node: 0 for node in nodes}
    targets: dict[str, list[str]] = defaultdict(list)
    for source, target, _ in edges:
        targets[source].append(target)
        indegree[target] += 1
    queue = deque(n for n in sorted(nodes) if not indegree[n])
    done = 0
    while queue:
        node = queue.popleft(); done += 1
        for target in targets[node]:
            indegree[target] -= 1
            if indegree[target] == 0:
                queue.append(target)
    return done != len(nodes)


def impact(receipt: Receipt, root: str, artifact: Optional[str] = None) -> dict[str, Any]:
    stage = _name(root)
    if stage not in receipt.stages:
        raise LineageInputError("selected stage is not in the declared receipt")
    a = _name(artifact) if artifact is not None else None
    if a is not None and a not in receipt.stages[stage].expected:
        raise LineageInputError("selected artifact is not a declared output of the selected stage")
    adj: dict[str, list[Edge]] = defaultdict(list)
    for key in sorted(receipt.edges):
        adj[key[0]].append(key)
    visited = {stage: 0}
    queue = deque([stage])
    edges = set()
    while queue:
        node = queue.popleft()
        for key in adj[node]:
            _, target, output = key
            if node == stage and a is not None and output != a:
                continue
            edges.add(key)
            if target not in visited:
                visited[target] = visited[node] + 1
                queue.append(target)
    view = View([receipt])
    checks = _edge_checks(receipt)
    reached = sorted(((n, distance) for n, distance in visited.items() if n != stage), key=lambda item: (item[1], item[0]))
    edge_rows = [{**view.edge(edge), "declared_same_run_required": receipt.edges[edge], "lineage_observation": checks[edge]["status"],
                  "producer_status": checks[edge]["producer_status"], "consumer_status": checks[edge]["consumer_status"]}
                 for edge in sorted(edges)]
    unknown = sum(row["lineage_observation"] != "recorded-metadata-match" for row in edge_rows)
    # Include unknown/unlisted actual inputs recorded at reached stages; they
    # may disclose relationships missing from the declared graph, but cannot
    # be silently traversed as verified dependencies.
    undeclared = sum(key[1] in visited and key not in receipt.edges for key in checks)
    cycle = _cycle_in_edges(set(visited), edges)
    review = ["Reachability follows explicit declared artifact edges only. After the first selected artifact hop, any downstream declared output could be affected; actual dependence is not inferred."]
    if cycle:
        review.append("Reachable declared lineage contains a cycle; graph paths are not an execution schedule.")
    if unknown or undeclared or not receipt.complete:
        review.append("Some followed references or receipt scope are unverified/incomplete, or a reached stage records undeclared inputs. Other data paths may be unseen.")
    return {"schema": REPORT, "kind": "impact", "status": "possible-declared-impact-only", "advisory_only": True,
            "root": view.stage(stage), "root_recorded_status": _status(receipt, stage), "selected_artifact": view.artifacts[a] if a is not None else None,
            "scope": _summary(receipt), "downstream_stage_count_excluding_root": len(reached),
            "direct_stage_count": sum(d == 1 for _, d in reached), "transitive_only_stage_count": sum(d > 1 for _, d in reached),
            "reachable_declared_cycle": cycle, "traversed_edge_count": len(edges), "traversed_edges_not_full_metadata_match": unknown,
            "undeclared_input_references_at_reached_stages": undeclared,
            "downstream": _bounded([{"stage": view.stage(n), "shortest_declared_steps": d, "recorded_status": _status(receipt, n)} for n, d in reached]),
            "edges": _bounded(edge_rows), "review_reasons": review, "limitations": _LIMITS}


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        super().error("invalid lineage receipt arguments; review --help")


def _parser() -> _Parser:
    p = _Parser(prog="coverwhy-lineage", description=__doc__, allow_abbrev=False)
    sub = p.add_subparsers(dest="action", required=True)
    one = sub.add_parser("inspect", help="inspect saved pipeline receipt/expected outputs/lineage")
    one.add_argument("receipt")
    diff = sub.add_parser("compare", help="compare two explicit saved receipts")
    diff.add_argument("baseline"); diff.add_argument("candidate")
    paths = sub.add_parser("impact", help="follow declared downstream lineage from selected stage/output")
    paths.add_argument("receipt"); paths.add_argument("stage"); paths.add_argument("--artifact")
    for cmd in (one, diff, paths):
        cmd.add_argument("--json", action="store_true")
    return p


def _render(result: dict[str, Any]) -> str:
    lines = ["Pipeline lineage evidence: " + result["status"] + " (advisory only)"]
    if result["kind"] == "inspect":
        current = result["current"]
        lines.append(f"Declared/recorded stages: {current['declared_stages']}/{current['execution_records']}; required stages not recorded succeeded: {current['required_stage_records_not_reported_succeeded']}.")
        lines.append(f"Expected outputs not recorded: {result['outputs']['expected_output_not_recorded']['count']}; required partitions known missing: {result['outputs']['required_partition_observations_missing']}.")
        lines.append("Lineage observations: " + json.dumps(result["lineage"]["recorded_status_counts"], sort_keys=True))
    elif result["kind"] == "compare":
        lines.append(f"Previously recorded succeeded required stages not now recorded succeeded: {result['required_previously_succeeded_now_not_succeeded']['count']}.")
        drift = result["expected_output_drift"]
        lines.append(f"Previously recorded common expected outputs now absent: {drift['previously_recorded_common_expected_output_now_missing']['count']}; common required partitions lost from records: {drift['newly_missing_common_required_partition_count']}.")
        lines.append(f"New/changed lineage issue observations: {result['lineage']['new_or_changed_issue_observations']['count']}.")
        lines.append(f"Changed known output digests: {result['metadata_changes']['changed_known_output_digests']}; whole-input change with equal recorded output digests: {result['metadata_changes']['changed_input_equal_output_digest_observations']['count']}.")
        lines.append("Records with differing metadata (digest, schema, rows, partitions, extent or presence): "
                     f"{result['metadata_changes']['outputs']['count']} outputs, {result['metadata_changes']['inputs']['count']} inputs.")
    else:
        lines.append(f"Possible declared downstream stages: {result['direct_stage_count']} direct + {result['transitive_only_stage_count']} transitive-only; "
                     f"{result['traversed_edges_not_full_metadata_match']} traversed edges lack full matching recorded metadata.")
    lines += ["Review: " + reason for reason in result["review_reasons"]]
    lines.append("Use --json for exact bounded private observation rows. Stage/artifact ordinals follow sorted logical IDs within the selected receipt(s), not published names.")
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
            sys.__stdout__ = sink  # type: ignore[misc]  # functioning stream through shutdown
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
                print("Lineage evidence: could not write report output.", file=sys.stderr, flush=True)
            return 2
    return status


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.action == "inspect":
            result = inspect(_read(args.receipt))
        elif args.action == "compare":
            result = compare(_read(args.baseline), _read(args.candidate))
        else:
            result = impact(_read(args.receipt), args.stage, args.artifact)
    except LineageInputError as exc:
        return _emit(json.dumps({"schema": REPORT, "kind": args.action, "status": "invalid-input", "advisory_only": True, "error": str(exc)}), 2)
    return _emit(json.dumps(result, ensure_ascii=True, sort_keys=True, indent=2) if args.json else _render(result), 0)


if __name__ == "__main__":
    raise SystemExit(main())
