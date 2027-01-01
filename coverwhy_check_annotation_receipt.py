"""Reconcile final saved Check Run annotations with the offline assembly, locally."""
from __future__ import annotations

from collections import Counter
import json
import re
import sys
from hashlib import sha256
from typing import Any, Optional

from coverwhy_annotations import _KINDS, _safe_path, GITHUB_CHECK_BATCH_LIMIT, MAX_ANNOTATIONS, MAX_COORD
from coverwhy_check_annotation_plan import MAX_ASSEMBLY
from coverwhy_evidence_io import EvidenceArgumentParser, emit_stdout, read_selected_bytes
from coverwhy_pr_check_preview import MAX_RENDERED_OUTPUT
from coverwhy_pr_check_receipt import _Once, _expected_id, _request_plan, _response_id, MAX_RESPONSE

ERROR = "Unable to reconcile complete saved annotation listings with the expected Check Run assembly. No receipt emitted."
MAX_LIST_BYTES = MAX_RESPONSE
MAX_PER_PAGE = 100
_ASSEMBLY_FIELDS = {
    "schema", "expected_head", "expected_patch_sha256", "check_body_sha256", "annotation_plan_sha256",
    "annotation_count", "create_body", "update_bodies", "updates_require_real_check_run_id",
    "report_provenance_verified", "network_verified", "posted", "limits",
}
_ASSEMBLY_LIMITS = (
    "Offline bodies only. The caller must independently bind the trusted receipts and patch to the expected head. "
    "Updates append annotations; preserve the validated check conclusion and do not blindly retry."
)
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


def _decode(data: bytes) -> Any:
    return json.loads(data.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_invalid)


def _digest(raw: Any) -> bool:
    return type(raw) is str and re.fullmatch(r"[0-9a-f]{64}", raw) is not None


def _page_size(raw: str) -> int:
    _need(re.fullmatch(r"[1-9][0-9]{0,2}", raw) is not None)
    value = int(raw)
    _need(value <= MAX_PER_PAGE)
    return value


def _annotation_key(item: Any, *, listed: bool) -> tuple:
    _need(type(item) is dict)
    if listed:
        _need(_ANNOTATION_FIELDS <= set(item))
        # No columns, title, or raw details were requested. A server listing
        # may return omitted optional fields as null (or empty text).
        _need(item.get("start_column") is None and item.get("end_column") is None
              and item.get("title") in (None, "") and item.get("raw_details") in (None, ""))
    else:
        _need(set(item) == _ANNOTATION_FIELDS)
    path = _safe_path(item["path"])
    line, end = item["start_line"], item["end_line"]
    _need(type(line) is int and type(end) is int and 1 <= line == end <= MAX_COORD)
    message = item["message"]
    _need(type(message) is str and message in _MESSAGE_KINDS and item["annotation_level"] == "warning")
    # All sent fields have been checked; this key preserves their exact
    # identity (end == start, level == warning, and kind fixes the message).
    return path, line, _MESSAGE_KINDS[message]


def _expected(assembly: Any, head: str, patch_digest: str) -> tuple:
    _need(type(assembly) is dict and set(assembly) == _ASSEMBLY_FIELDS and
          assembly["schema"] == "coverwhy-check-annotation-assembly-v1" and
          assembly["expected_head"] == head and assembly["expected_patch_sha256"] == patch_digest and
          _digest(assembly["check_body_sha256"]) and _digest(assembly["annotation_plan_sha256"]) and
          assembly["limits"] == _ASSEMBLY_LIMITS and
          assembly["report_provenance_verified"] is False and assembly["network_verified"] is False
          and assembly["posted"] is False)
    count = assembly["annotation_count"]
    _need(type(count) is int and 0 <= count <= MAX_ANNOTATIONS)
    sizes = [min(GITHUB_CHECK_BATCH_LIMIT, count-i) for i in range(0, count, GITHUB_CHECK_BATCH_LIMIT)]
    create = assembly["create_body"]
    _need(type(create) is dict and type(create.get("output")) is dict)
    output = create["output"]
    _need(set(output) == ({"title", "summary", "annotations"} if sizes else {"title", "summary"}))
    fixed = {"title": output["title"], "summary": output["summary"]}
    original = {**create, "output": fixed}
    _request_plan(original, head)
    updates = assembly["update_bodies"]
    _need(type(updates) is list and len(updates) == max(0, len(sizes)-1)
          and assembly["updates_require_real_check_run_id"] is bool(updates))
    batches = [output["annotations"]] if sizes else []
    for update in updates:
        _need(type(update) is dict and set(update) == {"output"} and type(update["output"]) is dict)
        changed = update["output"]
        _need(set(changed) == {"title", "summary", "annotations"} and
              all(changed[key] == fixed[key] for key in fixed))
        batches.append(changed["annotations"])
    _need(len(batches) == len(sizes))
    keys: list[tuple] = []
    for index, size in enumerate(sizes):
        rows = batches[index]
        _need(type(rows) is list and len(rows) == size)
        for row in rows:
            key = _annotation_key(row, listed=False)
            _need(not keys or keys[-1] < key)  # assembler's order and global deduplication
            keys.append(key)
    _need(len(keys) == count)
    return original, keys, len(updates)


def _listed(pages: list[str], per_page: int, count: int) -> Counter:
    # API arrays do not carry page numbers, check IDs or head SHAs. The
    # caller declares these to be the ordered, complete pages for that
    # endpoint/run; verify size/count/inventory, not an HTTP Link header.
    sizes = [min(per_page, count-i) for i in range(0, count, per_page)] or [0]
    _need(len(pages) == len(sizes) and len(set(pages)) == len(pages))
    result: Counter = Counter()
    remaining = MAX_LIST_BYTES
    for index, size in enumerate(sizes):
        _need(remaining > 0)
        raw = read_selected_bytes(pages[index], remaining)
        remaining -= len(raw)
        rows = _decode(raw)
        _need(type(rows) is list and len(rows) == size)
        for row in rows:
            result[_annotation_key(row, listed=True)] += 1
    return result


def main(argv: Optional[list[str]] = None) -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    parser.add_argument("--assembly", required=True, action=_Once, help="original trusted assembly JSON file")
    parser.add_argument("--expected-assembly-sha256", required=True, action=_Once,
                        help="exact byte digest captured by the trusted assembly producer")
    parser.add_argument("--head", required=True, action=_Once, help="independently expected tested immutable head")
    parser.add_argument("--expected-patch-sha256", required=True, action=_Once,
                        help="exact intended patch digest from the trusted producer")
    parser.add_argument("--expect-id", required=True, type=_expected_id, action=_Once,
                        help="independently expected Check Run numeric ID")
    parser.add_argument("--response", required=True, action=_Once, help="final single Check Run response after intended updates")
    parser.add_argument("--per-page", required=True, type=_page_size, action=_Once,
                        help="recorded List check run annotations per_page setting, 1..100")
    parser.add_argument("--page", required=True, action="append",
                        help="saved raw List check run annotations JSON array, repeat in page order")
    parser.add_argument("--pages-complete", required=True, action="store_true",
                        help="caller declares all pages for this run captured; no next page remained")
    args = parser.parse_args(argv)
    try:
        _need(re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", args.head) is not None and
              _digest(args.expected_patch_sha256) and _digest(args.expected_assembly_sha256)
              and args.pages_complete is True)
        raw = read_selected_bytes(args.assembly, MAX_ASSEMBLY)
        _need(sha256(raw).hexdigest() == args.expected_assembly_sha256)
        original, keys, updates = _expected(_decode(raw), args.head, args.expected_patch_sha256)
        response = _decode(read_selected_bytes(args.response, MAX_RESPONSE))
        _need(type(response) is dict)
        identifier = _response_id(response, original, args.expect_id)
        stated_count = response["output"].get("annotations_count")
        _need(type(stated_count) is int and stated_count == len(keys))
        _need(_listed(args.page, args.per_page, len(keys)) == Counter(keys))
        exit_code = int(original["conclusion"] != "success")
        result = {
            "schema_version": 1, "kind": "coverwhy-check-annotation-receipt",
            "consistency": "match", "head_sha": args.head, "check_run_id": identifier,
            "assembly_sha256": args.expected_assembly_sha256, "patch_sha256": args.expected_patch_sha256,
            "status": "completed", "conclusion": original["conclusion"],
            "annotation_count": len(keys), "planned_update_count": updates,
            "page_count": len(args.page), "per_page": args.per_page,
            "pagination_completeness_declared": True,
            "individual_batches_verified": False, "report_provenance_verified": False,
            "authenticity_verified": False, "network_verified": False, "exit_code": exit_code,
        }
        return emit_stdout(json.dumps(result, sort_keys=True), limit_bytes=MAX_RENDERED_OUTPUT) or exit_code
    except (ValueError, KeyError, TypeError, OSError, RecursionError, OverflowError, IndexError):
        print(ERROR, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
