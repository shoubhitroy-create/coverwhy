"""Offline next-action preflight for one intended Check Run; never send a request."""
from __future__ import annotations

from collections import Counter
import json
import re
import sys
from hashlib import sha256
from typing import Any, Optional

from coverwhy_check_annotation_plan import MAX_ASSEMBLY
from coverwhy_check_annotation_receipt import _expected, _listed, _decode, _digest, _page_size
from coverwhy_evidence_io import EvidenceArgumentParser, emit_stdout, read_selected_bytes
from coverwhy_pr_check_receipt import CHECK_NAME, MAX_RESPONSE, _Once, _expected_id, _request_plan, _response_id
from coverwhy_annotations import MAX_ANNOTATIONS

ERROR = "Unable to plan an unambiguous current-run action from the saved inputs. No request emitted."
MAX_PLAN = MAX_ASSEMBLY + 8192


def _need(ok: bool) -> None:
    if not ok:
        raise ValueError(ERROR)


def _repository_name(raw: str) -> str:
    _need(re.fullmatch(r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}", raw) is not None
          and all(p not in (".", "..") for p in raw.split("/")))
    return raw


def _same_id(value: Any, expected: int) -> bool:
    return type(value) is int and value == expected


def _repo(obj: Any, name: str, identifier: int) -> None:
    _need(type(obj) is dict and obj.get("full_name") == name and _same_id(obj.get("id"), identifier))


def _pr_context(event: Any, repository: str, repo_id: int, pr_number: int, head: str) -> None:
    _need(type(event) is dict and _same_id(event.get("number"), pr_number)
          and type(event.get("action")) is str and bool(event["action"]) and event["action"] != "closed")
    _repo(event["repository"], repository, repo_id)
    pr = event["pull_request"]
    _need(type(pr) is dict and _same_id(pr.get("number"), pr_number) and pr.get("state") == "open")
    base, candidate = pr["base"], pr["head"]
    _need(type(base) is dict and type(candidate) is dict and candidate.get("sha") == head)
    _repo(base["repo"], repository, repo_id)
    # The local preflight deliberately refuses cross-repository/fork context.
    # Same-repository checks are commit-scoped; this is not association proof.
    _repo(candidate["repo"], repository, repo_id)


def _one_run(pages: list[str], per_page: int) -> Optional[dict]:
    # Exact-name, all-status, filter=all query: only zero or one run is
    # admissible. A complete zero/one result requires exactly one page.
    _need(len(pages) == 1)
    page = _decode(read_selected_bytes(pages[0], MAX_RESPONSE))
    _need(type(page) is dict and type(page.get("total_count")) is int and page["total_count"] in (0, 1))
    rows = page.get("check_runs")
    _need(type(rows) is list and len(rows) == page["total_count"] <= per_page)
    if not rows:
        return None
    _need(type(rows[0]) is dict)
    return rows[0]


def _existing_core(run: dict, *, head: str, identifier: int, app_id: int,
                   repo_id: int, pr_number: int) -> tuple:
    _need(run.get("head_sha") == head and run.get("name") == CHECK_NAME and run.get("status") == "completed")
    _need(type(run.get("app")) is dict and _same_id(run["app"].get("id"), app_id))
    # A Check Run belongs to a commit, not exclusively a PR. Empty
    # associations are not proof of association; contradictory or multiple
    # claimed PR associations are refused by this conservative preflight.
    associated = run.get("pull_requests")
    _need(type(associated) is list and len(associated) <= 1)
    if associated:
        pr = associated[0]
        _need(type(pr) is dict and _same_id(pr.get("number"), pr_number)
              and type(pr.get("head")) is dict and pr["head"].get("sha") == head
              and _same_id(pr["head"]["repo"]["id"], repo_id)
              and _same_id(pr["base"]["repo"]["id"], repo_id))
    output: Any = run.get("output")
    _need(type(output) is dict and output.get("text") in (None, ""))
    old = {key: run[key] for key in ("head_sha", "name", "status", "conclusion")}
    old["output"] = {key: output[key] for key in ("title", "summary")}
    _request_plan(old, head)  # Previous core must match our fixed projection too.
    _response_id(run, old, identifier)
    count = output.get("annotations_count")
    _need(type(count) is int and 0 <= count <= MAX_ANNOTATIONS)
    return old, count


def _next(assembly: dict, desired: dict, keys: list[tuple], run: Optional[dict],
          args: Any) -> tuple:
    create = assembly["create_body"]
    first = create["output"].get("annotations", [])
    batches = ([first] if first else []) + [x["output"]["annotations"] for x in assembly["update_bodies"]]
    boundaries = [0]
    for rows in batches:
        boundaries.append(boundaries[-1]+len(rows))
    _need(boundaries[-1] == len(keys))
    if run is None:
        # An expected existing ID cannot silently become a new Check Run.
        _need(args.expect_id is None and not args.annotation_page
              and args.annotation_per_page is None and not args.annotations_complete)
        return "create", None, None, (0 if batches else None), len(first), create

    _need(args.expect_id is not None and args.annotation_page and args.annotation_per_page is not None
          and args.annotations_complete is True)
    old, count = _existing_core(run, head=args.head, identifier=args.expect_id,
                                app_id=args.expected_app_id, repo_id=args.expected_repository_id,
                                pr_number=args.expected_pr_number)
    _need(count in boundaries)
    # Do not infer completeness from count; require an exact complete list
    # matching a whole prefix of previously intended batches, or refuse.
    _need(_listed(args.annotation_page, args.annotation_per_page, count) == Counter(keys[:count]))
    next_index = boundaries.index(count) if count < len(keys) else None
    if next_index is None and old == desired:
        return "noop", args.expect_id, count, None, count, None

    # Updating a previously completed success after a failing rerun must
    # reassert the NEW conclusion immediately. Append at most the next
    # known absent whole batch; subsequent batches require fresh preflight.
    output = dict(desired["output"])
    after = count
    if next_index is not None:
        output["annotations"] = batches[next_index]
        after = boundaries[next_index+1]
    payload = {"status": "completed", "conclusion": desired["conclusion"], "output": output}
    return "update", args.expect_id, count, next_index, after, payload


def main(argv: Optional[list[str]] = None) -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    parser.add_argument("--event", required=True, action=_Once, help="saved direct open pull_request event JSON")
    parser.add_argument("--repository", required=True, action=_Once, type=_repository_name,
                        help="independently expected canonical owner/name")
    parser.add_argument("--expected-repository-id", required=True, type=_expected_id, action=_Once)
    parser.add_argument("--expected-pr-number", required=True, type=_expected_id, action=_Once)
    parser.add_argument("--head", required=True, action=_Once, help="independently expected current tested head")
    parser.add_argument("--expected-check-name", required=True, choices=(CHECK_NAME,), action=_Once)
    parser.add_argument("--expected-app-id", required=True, type=_expected_id, action=_Once)
    parser.add_argument("--expect-id", type=_expected_id, action=_Once,
                        help="independently bound existing run ID, required to update or noop")
    parser.add_argument("--assembly", required=True, action=_Once)
    parser.add_argument("--expected-assembly-sha256", required=True, action=_Once)
    parser.add_argument("--expected-patch-sha256", required=True, action=_Once)
    parser.add_argument("--run-page", required=True, action="append",
                        help="saved List check runs page(s) for exact repo/head/name, no status/App filter")
    parser.add_argument("--run-per-page", required=True, type=_page_size, action=_Once)
    parser.add_argument("--runs-filter-all", required=True, action="store_true",
                        help="caller declares exact-name/head query used filter=all, no status/App filter")
    parser.add_argument("--runs-complete", required=True, action="store_true",
                        help="caller declares complete relevant inventory (including any API listing cap)")
    parser.add_argument("--annotation-page", action="append", help="saved list annotations pages for known existing run")
    parser.add_argument("--annotation-per-page", type=_page_size, action=_Once)
    parser.add_argument("--annotations-complete", action="store_true",
                        help="caller declares complete final annotation pagination for known existing run")
    args = parser.parse_args(argv)
    try:
        _need(re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", args.head) is not None
              and _digest(args.expected_assembly_sha256) and _digest(args.expected_patch_sha256)
              and args.runs_filter_all is True and args.runs_complete is True)
        _pr_context(_decode(read_selected_bytes(args.event, MAX_RESPONSE)), args.repository,
                    args.expected_repository_id, args.expected_pr_number, args.head)
        raw = read_selected_bytes(args.assembly, MAX_ASSEMBLY)
        _need(sha256(raw).hexdigest() == args.expected_assembly_sha256)
        assembly = _decode(raw)
        desired, keys, _ = _expected(assembly, args.head, args.expected_patch_sha256)
        policy = _request_plan(desired, args.head)
        run = _one_run(args.run_page, args.run_per_page)
        action, identifier, current, batch, after, body = _next(assembly, desired, keys, run, args)
        exit_code = policy["native_exit"] or policy["policy_exit"] or int(policy["conclusion"] != "success")
        plan = {
            "schema_version": 1, "kind": "coverwhy-check-run-retry-preflight", "action": action,
            "repository": args.repository, "repository_id": args.expected_repository_id,
            "pr_number": args.expected_pr_number, "head_sha": args.head, "check_name": CHECK_NAME,
            "expected_app_id": args.expected_app_id, "check_run_id": identifier,
            "assembly_sha256": args.expected_assembly_sha256, "patch_sha256": args.expected_patch_sha256,
            "conclusion": desired["conclusion"], "request_native_exit": policy["native_exit"],
            "request_policy_exit": policy["policy_exit"], "exit_code": exit_code,
            "saved_annotation_count": current, "target_annotation_count": len(keys),
            "next_batch_index": batch, "expected_annotation_count_after_request": after,
            "request_body": body, "runs_filter_all_declared": True, "runs_completeness_declared": True,
            "annotations_completeness_declared": run is not None, "authenticity_verified": False,
            "current_server_verified": False, "network_verified": False, "posted": False,
        }
        return emit_stdout(json.dumps(plan, ensure_ascii=True, sort_keys=True), limit_bytes=MAX_PLAN) or exit_code
    except (ValueError, KeyError, TypeError, OSError, RecursionError, OverflowError, IndexError):
        print(ERROR, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
