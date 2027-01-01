"""Assemble offline Check Run request bodies, never call a forge or post."""
from __future__ import annotations

import argparse
import json
import re
import sys
from hashlib import sha256
from typing import Any, Optional

from coverwhy_annotations import (
    _KINDS,
    GITHUB_CHECK_BATCH_LIMIT,
    MAX_ANNOTATIONS,
    MAX_COORD,
    _safe_path,
)
from coverwhy_evidence_io import (
    EvidenceArgumentParser,
    emit_stdout,
    read_selected_bytes,
)
from coverwhy_pr_check_preview import MAX_RENDERED_OUTPUT
from coverwhy_pr_check_receipt import _request_plan

MAX_ANNOTATION_PLAN = 2 * 1024 * 1024
MAX_ASSEMBLY = MAX_ANNOTATION_PLAN + 2 * MAX_RENDERED_OUTPUT
ERROR = "Unable to assemble consistent trusted-input Check Run annotation requests. No request emitted."
_FIELDS = {
    "schema", "batch_limit", "annotation_count", "omitted_annotations", "source_report_omitted_rows",
    "withheld_observed_targets", "withheld_metrics", "annotated_hunks_verified", "report_provenance_verified",
    "supplied_patch_sha256", "batches", "limits",
}
_ANNOTATION_FIELDS = {"path", "start_line", "end_line", "annotation_level", "message"}
_MESSAGE_KINDS = {message: kind for kind, message in _KINDS.items()}


def _need(ok: bool) -> None:
    if not ok:
        raise ValueError(ERROR)


def _pairs(items: list) -> dict:
    obj: dict = {}
    for key, value in items:
        _need(key not in obj)
        obj[key] = value
    return obj


def _invalid(_: str) -> Any:
    raise ValueError(ERROR)


def _digest(value: Any) -> bool:
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _integer(value: Any, maximum: int, minimum: int = 0) -> int:
    _need(type(value) is int and minimum <= value <= maximum)
    return value


class _Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            parser.error("duplicate metadata")
        setattr(namespace, self.dest, values)


def _load(data: bytes, digest: str, maximum: int) -> dict:
    _need(type(data) is bytes and len(data) <= maximum and _digest(digest)
          and sha256(data).hexdigest() == digest)
    result = json.loads(data.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_invalid)
    _need(type(result) is dict)
    return result


def _validated_batches(plan: dict, patch_digest: str) -> list[list[dict]]:
    _need(set(plan) == _FIELDS and plan["schema"] == "coverwhy-github-check-annotations-v1"
          and type(plan["batch_limit"]) is int and plan["batch_limit"] == GITHUB_CHECK_BATCH_LIMIT
          and plan["supplied_patch_sha256"] == patch_digest and plan["report_provenance_verified"] is False
          and plan["limits"] == "Advisory only; paths are disclosed. No gate verdict, source text, checked head commit, or posting.")
    declared = _integer(plan["annotation_count"], MAX_ANNOTATIONS)
    # This stricter assembly route does not conceal withheld or truncated
    # observations behind an apparently complete server-side review.
    _need(all(_integer(plan[key], MAX_COORD) == 0 for key in (
        "omitted_annotations", "source_report_omitted_rows", "withheld_observed_targets"))
        and type(plan["withheld_metrics"]) is list and not plan["withheld_metrics"])
    _need(plan["annotated_hunks_verified"] is bool(declared))
    batches = plan["batches"]
    _need(type(batches) is list and len(batches) <= MAX_ANNOTATIONS // GITHUB_CHECK_BATCH_LIMIT)
    expected_sizes = [min(GITHUB_CHECK_BATCH_LIMIT, declared-i)
                      for i in range(0, declared, GITHUB_CHECK_BATCH_LIMIT)]
    _need(len(batches) == len(expected_sizes))
    previous = None
    validated = []
    for batch, size in zip(batches, expected_sizes):
        _need(type(batch) is dict and set(batch) == {"annotations"})
        rows = batch["annotations"]
        _need(type(rows) is list and len(rows) == size)
        accepted = []
        for item in rows:
            _need(type(item) is dict and set(item) == _ANNOTATION_FIELDS)
            path = _safe_path(item["path"])
            line = _integer(item["start_line"], MAX_COORD, 1)
            _need(_integer(item["end_line"], MAX_COORD, 1) == line and item["annotation_level"] == "warning")
            message = item["message"]
            _need(type(message) is str and message in _MESSAGE_KINDS)
            key = (path, line, _MESSAGE_KINDS[message])
            # Preserve the exact producer ordering and reject duplicates
            # across batch boundaries rather than silently dropping findings.
            _need(previous is None or previous < key)
            previous = key
            accepted.append({"path": path, "start_line": line, "end_line": line,
                             "annotation_level": "warning", "message": message})
        validated.append(accepted)
    return validated


def assemble_requests(
    body_bytes: bytes, annotation_bytes: bytes, *, expected_head: str,
    expected_patch_sha256: str, expected_body_sha256: str, expected_annotation_sha256: str,
) -> dict:
    """Match caller-trusted byte receipts; do not attest producer provenance."""
    _need(type(expected_head) is str and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", expected_head) is not None
          and _digest(expected_patch_sha256))
    body = _load(body_bytes, expected_body_sha256, MAX_RENDERED_OUTPUT)
    _request_plan(body, expected_head)
    plan = _load(annotation_bytes, expected_annotation_sha256, MAX_ANNOTATION_PLAN)
    batches = _validated_batches(plan, expected_patch_sha256)
    fixed_output = {"title": body["output"]["title"], "summary": body["output"]["summary"]}
    create = {**body, "output": dict(fixed_output)}
    if batches:
        create["output"]["annotations"] = batches[0]
    # Update output is separate and omits conclusion/status: annotations may
    # only append advisory observations, never change the native/gate decision.
    updates = [{"output": {**fixed_output, "annotations": rows}} for rows in batches[1:]]
    return {
        "schema": "coverwhy-check-annotation-assembly-v1",
        "expected_head": expected_head,
        "expected_patch_sha256": expected_patch_sha256,
        "check_body_sha256": expected_body_sha256,
        "annotation_plan_sha256": expected_annotation_sha256,
        "annotation_count": plan["annotation_count"],
        "create_body": create, "update_bodies": updates,
        "updates_require_real_check_run_id": bool(updates),
        "report_provenance_verified": False, "network_verified": False, "posted": False,
        "limits": (
            "Offline bodies only. The caller must independently bind the trusted receipts and patch to the expected head. "
            "Updates append annotations; preserve the validated check conclusion and do not blindly retry."
        ),
    }


def main(argv: Optional[list[str]] = None) -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    parser.add_argument("body", help="trusted saved original Check Run create body")
    parser.add_argument("annotations", help="trusted saved github-checks annotation plan")
    parser.add_argument("--expected-head", required=True, action=_Once, help="independently expected immutable head")
    parser.add_argument("--expected-patch-sha256", required=True, action=_Once,
                        help="digest of exact patch bytes captured by trusted producer for that head")
    parser.add_argument("--expected-body-sha256", required=True, action=_Once,
                        help="digest captured from trusted check body at production time")
    parser.add_argument("--expected-annotation-sha256", required=True, action=_Once,
                        help="digest captured from trusted annotation plan at production time")
    args = parser.parse_args(argv)
    try:
        result = assemble_requests(
            read_selected_bytes(args.body, MAX_RENDERED_OUTPUT),
            read_selected_bytes(args.annotations, MAX_ANNOTATION_PLAN),
            expected_head=args.expected_head, expected_patch_sha256=args.expected_patch_sha256,
            expected_body_sha256=args.expected_body_sha256, expected_annotation_sha256=args.expected_annotation_sha256,
        )
        return emit_stdout(json.dumps(result, ensure_ascii=True, sort_keys=True), limit_bytes=MAX_ASSEMBLY)
    except (ValueError, TypeError, KeyError, OSError, RecursionError, OverflowError, IndexError):
        print(ERROR, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
