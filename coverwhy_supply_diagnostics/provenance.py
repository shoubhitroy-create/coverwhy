"""Inspect saved in-toto/SLSA statement evidence against explicit expectations."""

from __future__ import annotations

import datetime as dt
import json
import re
from typing import Any

from . import common as c

TYPE = "https://in-toto.io/Statement/v1"
PREDICATE = "https://slsa.dev/provenance/v1"
HEX40 = re.compile(r"[0-9a-f]{40}\Z")
CLOCK = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\Z")


def text(value: Any) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 2048
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)
    ):
        raise c.EvidenceError("expected bounded declared evidence text")
    return value


def mapping(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise c.EvidenceError("expected saved statement object")
    return value


def rows(value: Any) -> list[dict[str, Any]]:
    return [mapping(item) for item in c.array([] if value is None else value, 1024)]


def hash_value(alg: str, value: Any) -> str:
    if alg == "sha256":
        return c.digest(value)
    if (
        alg == "gitCommit"
        and isinstance(value, str)
        and (HEX40.fullmatch(value) or c.SHA256.fullmatch(value))
    ):
        return value
    raise c.EvidenceError("unsupported expected digest algorithm or value")


def descriptors(
    report: c.Report, actual: Any, expected: Any, field: str, family: str
) -> None:
    observed = rows(actual)
    indexed: dict[str, list[dict[str, Any]]] = {}
    for entry in observed:
        identity = entry.get(field)
        if identity in (None, ""):
            continue
        key = text(identity)
        indexed.setdefault(key, []).append(entry)
    seen = set()
    for i, raw in enumerate(c.array(expected, 512), 1):
        row = c.obj(raw, {field, "algorithm", "digest"})
        key = text(row[field])
        alg = c.label(row["algorithm"], ("sha256", "gitCommit"))
        wanted = hash_value(alg, row["digest"])
        if key in seen:
            raise c.EvidenceError("ambiguous duplicate contract descriptor")
        seen.add(key)
        matches = indexed.get(key, [])
        if len(matches) != 1:
            report.add(
                f"{family}_expected_descriptor_not_unambiguously_recorded",
                i,
                unknown=True,
            )
            continue
        hashes = mapping(matches[0].get("digest"))
        value = hashes.get(alg)
        if value in (None, ""):
            report.add(f"{family}_digest_not_recorded", i, unknown=True)
            continue
        observed_hash = hash_value(alg, value)
        if observed_hash != wanted:
            report.add(f"{family}_recorded_digest_conflicts_with_expectation", i)


def analyze(data: Any) -> dict[str, Any]:
    d = c.obj(data, {"schema", "statement", "contract"})
    if d["schema"] != "coverwhy-provenance-review-v1":
        raise c.EvidenceError("unsupported provenance wrapper")
    report = c.Report("provenance")
    statement = mapping(d["statement"])
    if statement.get("_type") != TYPE or statement.get("predicateType") != PREDICATE:
        raise c.EvidenceError(
            "only in-toto Statement v1 and SLSA provenance v1 supported"
        )
    predicate = mapping(statement.get("predicate"))
    definition = mapping(predicate.get("buildDefinition"))
    run = mapping(predicate.get("runDetails"))
    builder = mapping(run.get("builder"))
    metadata = mapping(run.get("metadata"))
    contract = c.obj(
        d["contract"],
        {
            "subjects",
            "builder_ids",
            "build_type",
            "external_parameters",
            "materials",
            "builder_dependencies",
            "invocation_id",
            "max_duration_seconds",
        },
    )
    descriptors(
        report, statement.get("subject"), contract["subjects"], "name", "subject"
    )
    allowed = [text(x) for x in c.array(contract["builder_ids"], 128)]
    if not allowed or len(set(allowed)) != len(allowed):
        raise c.EvidenceError("expected unique explicit builder allowlist")
    for wanted, found, code in (
        (allowed, builder.get("id"), "recorded_builder_outside_explicit_allowlist"),
        (
            [text(contract["build_type"])],
            definition.get("buildType"),
            "recorded_build_type_differs_from_contract",
        ),
        (
            [text(contract["invocation_id"])],
            metadata.get("invocationId"),
            "recorded_invocation_identity_differs_from_contract",
        ),
    ):
        if found in (None, ""):
            report.add("required_provenance_field_not_recorded", unknown=True)
        elif text(found) not in wanted:
            report.add(code)
    expected_params = mapping(contract["external_parameters"])
    actual_params = definition.get("externalParameters")
    if actual_params is None:
        report.add("external_parameters_not_recorded", unknown=True)
    elif json.dumps(mapping(actual_params), sort_keys=True) != json.dumps(
        expected_params, sort_keys=True
    ):
        report.add("recorded_external_parameter_object_differs")
    descriptors(
        report,
        definition.get("resolvedDependencies"),
        contract["materials"],
        "uri",
        "material",
    )
    # Builder dependency receipt differs from source/material dependency list.
    # One combined builder-dependency contract workflow, not format padding.
    sub = c.Report("provenance-builder")
    descriptors(
        sub,
        builder.get("builderDependencies"),
        contract["builder_dependencies"],
        "uri",
        "builder_dependency",
    )
    for item in sub.findings:
        report.add(
            "builder_dependency_contract_evidence_missing_or_conflicting",
            *item["slots"],
            unknown=item["uncertain"],
        )
    max_duration = c.integer(contract["max_duration_seconds"], 0, 365 * 24 * 3600)
    start, end = metadata.get("startedOn"), metadata.get("finishedOn")
    if (
        not isinstance(start, str)
        or not isinstance(end, str)
        or not CLOCK.fullmatch(start)
        or not CLOCK.fullmatch(end)
    ):
        report.add("build_duration_evidence_not_supported_or_missing", unknown=True)
    else:
        try:
            seconds = (
                dt.datetime.strptime(end, "%Y-%m-%dT%H:%M:%SZ")
                - dt.datetime.strptime(start, "%Y-%m-%dT%H:%M:%SZ")
            ).total_seconds()
        except ValueError:
            report.add("build_duration_timestamp_invalid", unknown=True)
        else:
            if seconds < 0:
                report.add("build_duration_timestamp_invalid", unknown=True)
            elif seconds > max_duration:
                report.add("recorded_build_duration_exceeds_review_contract")
    return report.output()
