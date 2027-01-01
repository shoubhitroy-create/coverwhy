"""Compare an intended Check Run create body with a saved REST response, offline."""
from __future__ import annotations

import argparse
from datetime import datetime
import json
import re
import sys
from typing import Any, Optional

from coverwhy_evidence_io import EvidenceArgumentParser, emit_stdout, read_selected_bytes
from coverwhy_pr_check_preview import MAX_GATES, MAX_RENDERED_OUTPUT, MAX_REPORT, _summary

CHECK_NAME = "CoverWhy / native tests and coverage policy"
MAX_RESPONSE = 4 * 1024 * 1024
MAX_ID = 2**63 - 1
CONCLUSIONS = ("success", "failure")
ERROR = "Unable to match a consistent completed Check Run receipt to the requested head. No receipt emitted."


def _need(ok: bool) -> None:
    if not ok:
        raise ValueError(ERROR)


def _pairs(items: list) -> dict:
    result: dict = {}
    for key, value in items:
        _need(key not in result)
        result[key] = value
    return result


def _invalid(_: str) -> Any:
    raise ValueError(ERROR)


class _Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            parser.error("duplicate metadata")
        setattr(namespace, self.dest, values)


def _load(path: str, limit: int) -> dict:
    obj = json.loads(read_selected_bytes(path, limit).decode("utf-8"),
                     object_pairs_hook=_pairs, parse_constant=_invalid)
    _need(type(obj) is dict)
    return obj


def _integer(raw: str, maximum: int) -> int:
    _need(bool(re.fullmatch(r"0|[1-9][0-9]{0,18}", raw)))
    result = int(raw)
    _need(result <= maximum)
    return result


def _expected_id(raw: str) -> int:
    result = _integer(raw, MAX_ID)
    _need(result > 0)
    return result


def _number(line: str, before: str, after: str, maximum: int) -> int:
    # This is a projection of the fixed formatter's numeric fields, not a
    # generic Markdown parser. Reconstruct the complete summary below.
    match = re.fullmatch(re.escape(before) + r"(0|[1-9][0-9]{0,18})" + re.escape(after), line)
    if match is None:
        raise ValueError(ERROR)
    return _integer(match.group(1), maximum)


def _request_plan(request: dict, head: str) -> dict:
    """Recognize our exact create-body projection and its outcome semantics."""
    _need(set(request) == {"name", "head_sha", "status", "conclusion", "output"})
    _need(request["name"] == CHECK_NAME and request["head_sha"] == head and
          request["status"] == "completed" and request["conclusion"] in CONCLUSIONS)
    output = request["output"]
    _need(type(output) is dict and set(output) == {"title", "summary"} and
          output["title"] == f"CoverWhy check: {request['conclusion']}" and type(output["summary"]) is str)
    lines = output["summary"].split("\n")
    _need(len(lines) in (10, 17))
    native = _number(lines[5], "- Native test exit code: ", "", 255)
    policy = _number(lines[6], "- Policy process exit code: ", "", 255)
    counts = None
    problems = None
    if policy > 1:
        _need(len(lines) == 10)
        result = "policy_execution_error"
    else:
        _need(len(lines) == 17)
        counts = {}
        for i, (status, label) in enumerate((("pass", "Passed"), ("fail", "Failed"),
                                             ("inconclusive", "Inconclusive"), ("not_applicable", "Not applicable")), 11):
            counts[status] = _number(lines[i], f"| {label} | ", " |", MAX_GATES)
        _need(sum(counts.values()) <= MAX_GATES)
        problems = _number(lines[16], "Reported policy problems: ", "", MAX_REPORT)
        result = ("failed_policy" if counts["fail"] else "inconclusive" if problems or counts["inconclusive"]
                  else "passed" if counts["pass"] else "no_applicable_gate")
        _need(policy == int(result in ("failed_policy", "inconclusive")))
    reason = "native_failed" if native else result
    conclusion = "failure" if native or policy or result != "passed" else "success"
    plan = {"head_sha": head, "native_exit": native, "policy_exit": policy,
            "policy_result": result, "reason": reason, "conclusion": conclusion,
            "gates": counts, "problem_count": problems}
    _need(request["conclusion"] == conclusion and output["summary"] == _summary(plan))
    return plan


def _timestamp(value: Any) -> datetime:
    if type(value) is not str or re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", value) is None:
        raise ValueError(ERROR)
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")


def _response_id(response: dict, request: dict, expected_id: Optional[int]) -> int:
    # Validate only the documented single-run projection this adapter binds.
    # GitHub returns additional app, URL, annotation and PR metadata, none of
    # which are authenticated, followed, or copied into the local receipt.
    _need({"id", "head_sha", "name", "status", "conclusion", "started_at", "completed_at", "output"}
          <= set(response))
    identifier = response["id"]
    _need(type(identifier) is int and 0 < identifier <= MAX_ID)
    _need(expected_id is None or identifier == expected_id)
    for key in ("head_sha", "name", "status", "conclusion"):
        _need(response[key] == request[key])
    completed = _timestamp(response["completed_at"])
    if response["started_at"] is not None:
        _need(_timestamp(response["started_at"]) <= completed)
    output = response["output"]
    _need(type(output) is dict and {"title", "summary"} <= set(output))
    for key in ("title", "summary"):
        _need(type(output[key]) is str and output[key] == request["output"][key])
    return identifier


def main(argv: Optional[list[str]] = None) -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    parser.add_argument("--head", required=True, action=_Once, help="independently expected full lowercase Git object ID")
    parser.add_argument("--request", required=True, action=_Once, help="private original coverwhy_pr_check_preview create body")
    parser.add_argument("--response", required=True, action=_Once, help="private saved single Check Run REST response object")
    parser.add_argument("--expect-id", action=_Once, type=_expected_id, help="separately trusted Check Run numeric ID")
    parser.add_argument("--expect-name", action=_Once, choices=(CHECK_NAME,))
    parser.add_argument("--expect-status", action=_Once, choices=("completed",))
    parser.add_argument("--expect-conclusion", action=_Once, choices=CONCLUSIONS)
    args = parser.parse_args(argv)
    try:
        _need(bool(re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", args.head)))
        request = _load(args.request, MAX_RENDERED_OUTPUT)
        plan = _request_plan(request, args.head)
        for key in ("name", "status", "conclusion"):
            expected = getattr(args, "expect_" + key)
            _need(expected is None or request[key] == expected)
        response = _load(args.response, MAX_RESPONSE)
        identifier = _response_id(response, request, args.expect_id)
        exit_code = int(plan["conclusion"] != "success")
        receipt = {
            "schema_version": 1, "kind": "coverwhy-pr-check-receipt",
            "consistency": "match", "head_sha": args.head, "check_run_id": identifier,
            "expected_id_bound": args.expect_id is not None,
            "name": CHECK_NAME, "status": "completed", "conclusion": plan["conclusion"],
            "request_native_exit": plan["native_exit"], "request_policy_exit": plan["policy_exit"],
            "authenticity_verified": False, "network_verified": False, "exit_code": exit_code,
        }
        return emit_stdout(json.dumps(receipt, sort_keys=True), limit_bytes=MAX_RENDERED_OUTPUT) or exit_code
    except (ValueError, KeyError, TypeError, OSError, RecursionError, OverflowError, IndexError):
        print(ERROR, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
