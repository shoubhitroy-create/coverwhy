"""Review literal operation IDs in selected inline OpenAPI path definitions."""
from __future__ import annotations

import re
from typing import Any

from .common import EvidenceError, Report, identity, json_object, obj

METHODS = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}
VERSION = re.compile(r"3\.[01]\.[0-9]{1,5}\Z")


def parse(raw: bytes) -> tuple[dict[tuple[str, str], tuple[int, str | None]], int]:
    doc = json_object(raw)
    if not isinstance(doc.get("openapi"), str) or not VERSION.fullmatch(doc["openapi"]):
        raise EvidenceError("unsupported OpenAPI version")
    info = obj(doc.get("info"))
    identity(info.get("title"))
    identity(info.get("version"))
    paths = obj(doc.get("paths"))
    result: dict[tuple[str, str], tuple[int, str | None]] = {}
    unknown = int(bool(doc.get("webhooks")))
    if "components" in doc:
        components = obj(doc["components"])
        unknown += int(bool(components.get("pathItems"))) + int(bool(components.get("callbacks")))
    for path, value in paths.items():
        if path.startswith("x-"):
            continue
        if not identity(path).startswith("/"):
            raise EvidenceError("invalid path identity")
        item = obj(value)
        if "$ref" in item:
            unknown += 1
            continue  # never follow path references
        for method, operation in item.items():
            if method not in METHODS:
                if method not in ("summary", "description", "servers", "parameters") and not method.startswith("x-"):
                    raise EvidenceError("unsupported path field")
                continue
            op = obj(operation)
            if "callbacks" in op and op["callbacks"]:
                unknown += 1
            value = identity(op["operationId"]) if "operationId" in op else None
            result[path, method] = len(result) + 1, value
            if len(result) > 20_000:
                raise EvidenceError("operation count")
    return result, unknown


def analyze(old_raw: bytes, new_raw: bytes, same: bool) -> dict[str, Any]:
    old, unknown_old = parse(old_raw)
    new, unknown_new = parse(new_raw)
    r = Report("openapi-ids")
    for side, operations, unknown in ((1, old, unknown_old), (2, new, unknown_new)):
        names: dict[str, int] = {}
        for _, (slot, name) in operations.items():
            if name is None:
                r.add("inline_operation_has_no_explicit_operation_id", side, slot, uncertain=True)
            elif name in names:
                r.add("duplicate_exact_operation_id_in_inline_paths", side, names[name], slot)
            else:
                names[name] = slot
        for _ in range(unknown):
            r.add("non_inline_or_non_path_operation_scope_not_reviewed", side, uncertain=True)
    if not same:
        r.add("operation_comparison_scope_unattested", 1, 2, uncertain=True)
    else:
        for key, (slot, name) in old.items():
            if key not in new:
                r.add("prior_operation_not_observed_in_candidate_inline_paths", slot, uncertain=True)
                continue
            other_slot, other_name = new[key]
            if name != other_name:
                if name is None:
                    code = "matched_operation_now_declares_operation_id"
                elif other_name is None:
                    code = "matched_operation_no_longer_declares_operation_id"
                else:
                    code = "matched_operation_exact_operation_id_changed"
                r.add(code, slot, other_slot)
        for key, (slot, _) in new.items():
            if key not in old:
                r.add("candidate_operation_not_observed_in_prior_inline_paths", slot, uncertain=True)
    return r.result(inline_operation_counts=[len(old), len(new)], scope_attested_by_caller=same,
                    generated_client_behavior_verified=False)
