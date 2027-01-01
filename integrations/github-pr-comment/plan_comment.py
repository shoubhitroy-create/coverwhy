#!/usr/bin/env python3
"""Offline deterministic PR comment create/update intent; never post anything."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from typing import Any

SHA = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
REPOSITORY = re.compile(r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}\Z")
MAX_ID = 2**63 - 1
MAX_EVENT = 1024 * 1024
MAX_INVENTORY = 8 * 1024 * 1024
MAX_CHECK = 64 * 1024
MAX_COMMENTS = 500
MAX_BODY = 128 * 1024
CHECK_NAME = "CoverWhy / native tests and coverage policy"
MARKER = re.compile(r"<!-- coverwhy-pr-summary-v1 key=([0-9a-f]{64}) run=([1-9][0-9]{0,18}) "
                    r"attempt=([1-9][0-9]{0,18}) head=((?:[0-9a-f]{40}|[0-9a-f]{64})) "
                    r"receipt=([0-9a-f]{64}) body=([0-9a-f]{64}) -->\Z")
ACTIVE_ACTIONS = {"opened", "synchronize", "reopened", "ready_for_review"}
POLICY_RESULTS = {"passed", "failed_policy", "inconclusive", "no_applicable_gate"}


class Invalid(ValueError):
    pass


def require(ok: bool, reason: str) -> None:
    if not ok:
        raise Invalid(reason)


def lower_repo(value: Any) -> str:
    require(type(value) is str and bool(REPOSITORY.fullmatch(value)) and all(p not in (".", "..") for p in value.split("/")), "invalid_repository")
    return value.lower()


def repo_arg(value: str) -> str:
    try:
        return lower_repo(value)
    except Invalid:
        raise argparse.ArgumentTypeError("expected canonical owner/repository") from None


def commit_arg(value: str) -> str:
    if not SHA.fullmatch(value):
        raise argparse.ArgumentTypeError("expected full lowercase commit ID")
    return value


def digest_arg(value: str) -> str:
    if not DIGEST.fullmatch(value):
        raise argparse.ArgumentTypeError("expected lowercase SHA-256")
    return value


def integer_arg(value: str) -> int:
    if not re.fullmatch(r"[1-9][0-9]{0,18}", value) or int(value) > MAX_ID:
        raise argparse.ArgumentTypeError("expected positive bounded integer")
    return int(value)


def exit_arg(value: str) -> int:
    if not re.fullmatch(r"0|[1-9][0-9]{0,2}", value) or int(value) > 255:
        raise argparse.ArgumentTypeError("expected native exit code 0–255")
    return int(value)


def valid_id(value: Any) -> bool:
    return type(value) is int and 0 < value <= MAX_ID


class Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            parser.error("duplicate trusted metadata")
        setattr(namespace, self.dest, values)


def unique(items: list[tuple[str, Any]]) -> dict:
    result: dict = {}
    for key, value in items:
        require(key not in result, "duplicate_json_key")
        result[key] = value
    return result


def invalid_constant(_: str) -> Any:
    raise Invalid("invalid_json")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def identity(st: os.stat_result) -> tuple:
    return (st.st_dev, st.st_ino, st.st_mode, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def read_json(path: Path, limit: int) -> tuple[dict, bytes]:
    # Explicit regular file in a trusted local directory; no link following
    # at final component. A caller selects previously saved local evidence.
    try:
        before = path.lstat()
        require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1 and 0 < before.st_size <= limit, "unsafe_or_oversize_input")
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(fd, "rb") as f:
            current = os.fstat(f.fileno())
            require(identity(before) == identity(current) and stat.S_ISREG(current.st_mode), "input_changed")
            raw = f.read(limit + 1)
            require(len(raw) == before.st_size and identity(current) == identity(os.fstat(f.fileno())), "input_changed")
        require(identity(before) == identity(path.lstat()), "input_changed")
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=invalid_constant)
        require(type(data) is dict, "invalid_json")
        return data, raw
    except Invalid:
        raise
    except (OSError, ValueError, UnicodeError, RecursionError, OverflowError):
        raise Invalid("unreadable_or_invalid_input") from None


def validated_check(a: argparse.Namespace) -> tuple[dict, str]:
    status, _ = read_json(a.status, MAX_CHECK)
    body, raw = read_json(a.check_body, MAX_CHECK)
    fields = {"schema_version", "kind", "tested_commit", "policy_commit", "native_exit", "policy_exit",
              "exit_code", "result", "check_ready", "check_payload_sha256", "policy_result"}
    require(set(status) == fields and type(status["schema_version"]) is int and status["schema_version"] == 1
            and status["kind"] == "coverwhy-offline-check-handoff" and status["check_ready"] is True,
            "check_not_ready")
    require(status["tested_commit"] == a.head, "check_head_mismatch")
    require(status["policy_commit"] == a.policy_commit, "check_policy_commit_mismatch")
    seen_digest = sha(raw)
    require(seen_digest == a.expect_body_sha256 == status["check_payload_sha256"], "check_digest_mismatch")
    native, policy, result = status["native_exit"], status["policy_exit"], status["policy_result"]
    require(type(native) is int and native == a.native_exit and type(policy) is int and policy in (0, 1)
            and type(result) is str and result in POLICY_RESULTS, "check_exit_mismatch")
    require(policy == int(result in ("failed_policy", "inconclusive")), "check_exit_mismatch")
    effective = native or policy or int(result != "passed")
    reason = "native_failed" if native else result
    conclusion = "failure" if effective else "success"
    require(type(status["exit_code"]) is int and status["exit_code"] == effective and status["result"] == reason,
            "check_exit_mismatch")
    require(set(body) == {"name", "head_sha", "status", "conclusion", "output"}
            and body["name"] == CHECK_NAME and body["head_sha"] == a.head
            and body["status"] == "completed" and body["conclusion"] == conclusion
            and type(body["output"]) is dict and set(body["output"]) == {"title", "summary"}
            and body["output"]["title"] == f"CoverWhy check: {conclusion}"
            and type(body["output"]["summary"]) is str and bool(body["output"]["summary"]), "invalid_check_body")
    return status, seen_digest


def event_state(a: argparse.Namespace, event: dict) -> str | None:
    try:
        pr = event["pull_request"]
        require(lower_repo(event["repository"]["full_name"]) == a.repository
                and lower_repo(pr["base"]["repo"]["full_name"]) == a.repository
                and type(event["number"]) is int and event["number"] == a.pr
                and type(pr["number"]) is int and pr["number"] == a.pr, "event_target_mismatch")
        require(pr["base"]["sha"] == a.policy_commit, "event_policy_commit_mismatch")
        head = pr["head"]["sha"]
        require(type(head) is str and bool(SHA.fullmatch(head)), "invalid_event")
        require(type(event["action"]) is str and type(pr["state"]) is str, "invalid_event")
        if head != a.head:
            return "stale_event_head"
        if pr["state"] != "open" or event["action"] not in ACTIVE_ACTIONS:
            return "inactive_event"
        return None
    except Invalid:
        raise
    except (KeyError, TypeError):
        raise Invalid("invalid_event") from None


def issue_url_matches(value: Any, a: argparse.Namespace) -> bool:
    # GitHub API issue comment list item. No URL is opened or fetched.
    return type(value) is str and value.lower() == f"https://api.github.com/repos/{a.repository}/issues/{a.pr}"


def inventory(a: argparse.Namespace, saved: dict) -> list[dict]:
    keys = {"schema", "repository", "pull_request", "current_head_sha", "complete", "comments"}
    require(set(saved) == keys and saved["schema"] == "coverwhy-saved-pr-comment-inventory-v1", "invalid_inventory")
    require(lower_repo(saved["repository"]) == a.repository and type(saved["pull_request"]) is int
            and saved["pull_request"] == a.pr, "inventory_target_mismatch")
    require(saved["current_head_sha"] == a.head, "stale_inventory_head")
    require(saved["complete"] is True, "incomplete_comment_inventory")
    comments = saved["comments"]
    require(type(comments) is list and len(comments) <= MAX_COMMENTS, "inventory_count_limit")
    seen = set()
    for c in comments:
        require(type(c) is dict and valid_id(c.get("id")) and type(c.get("body")) is str
                and len(c["body"].encode("utf-8")) <= MAX_BODY and type(c.get("user")) is dict
                and valid_id(c["user"].get("id")) and issue_url_matches(c.get("issue_url"), a),
                "invalid_comment_item")
        require(c["id"] not in seen, "duplicate_comment_id")
        seen.add(c["id"])
    return comments


def key(a: argparse.Namespace) -> str:
    return sha(f"coverwhy-pr-summary-v1|github.com|{a.repository}|{a.pr}|{a.workflow_id}".encode("ascii"))


def make_body(a: argparse.Namespace, status: dict, receipt: str, marker_key: str) -> str:
    # Rebuild a small fixed summary solely from validated enum/numeric data;
    # never copy report contents, saved comment body or requested body summary.
    text = (
        "### CoverWhy coverage check\n\n"
        f"Tested commit: `{a.head}`\n\n"
        f"- Native test exit: {status['native_exit']}\n"
        f"- Strict policy: `{status['policy_result']}` (exit {status['policy_exit']})\n"
        f"- Result: `{status['result']}` (exit {status['exit_code']})\n\n"
        "This summarizes selected local report evidence, not a hosted coverage dashboard.\n"
    )
    marker = (f"<!-- coverwhy-pr-summary-v1 key={marker_key} run={a.run_number} "
              f"attempt={a.run_attempt} head={a.head} receipt={receipt} body={sha(text.encode('utf-8'))} -->")
    return marker + "\n" + text


def existing_match(a: argparse.Namespace, comments: list[dict], marker_key: str) -> tuple[list[dict], int]:
    matching, spoofed = [], 0
    for c in comments:
        prefix = f"coverwhy-pr-summary-v1 key={marker_key}"
        if prefix not in c["body"]:
            continue
        if c["user"]["id"] != a.author_id:
            spoofed += 1
            continue
        first, newline, content = c["body"].partition("\n")
        m = MARKER.fullmatch(first)
        require(bool(newline and m and m[1] == marker_key), "managed_marker_malformed")
        assert m is not None
        run, attempt = int(m[2]), int(m[3])
        require(valid_id(run) and valid_id(attempt) and sha(content.encode("utf-8")) == m[6],
                "managed_body_modified")
        matching.append({"comment_id": c["id"], "run": run, "attempt": attempt, "head": m[4],
                         "receipt": m[5], "previous_body_sha256": sha(c["body"].encode("utf-8"))})
    require(len(matching) <= 1, "multiple_managed_comments")
    return matching, spoofed


def empty_plan(a: argparse.Namespace) -> dict:
    return {"schema": "coverwhy-pr-comment-plan-v1", "action": "block", "reason": "invalid_input",
            "repository": a.repository, "pull_request": a.pr, "tested_head": a.head,
            "trusted_policy_commit": a.policy_commit, "workflow_id": a.workflow_id, "run_number": a.run_number, "run_attempt": a.run_attempt,
            "expected_author_id": a.author_id, "managed_key": key(a),
            "native_exit": a.native_exit, "check_effective_exit": None, "exit_code": a.native_exit or 2,
            "comment_id": None, "expected_previous_body_sha256": None, "request_body": None,
            "ignored_other_author_markers": 0, "publisher_authorized": False}


def plan(a: argparse.Namespace) -> dict:
    p = empty_plan(a)
    try:
        require(a.confirm_trusted_inputs, "trusted_inputs_not_confirmed")
        status, receipt = validated_check(a)
        p["check_effective_exit"] = status["exit_code"]
        p["exit_code"] = status["exit_code"]
        # Current-head inventory confirmation required even for retry/noop.
        event, _ = read_json(a.event, MAX_EVENT)
        saved, _ = read_json(a.inventory, MAX_INVENTORY)
        skip = event_state(a, event)
        if skip:
            p.update(action="skip", reason=skip, exit_code=a.native_exit or status["exit_code"] or 2)
            return p
        comments = inventory(a, saved)
        body = make_body(a, status, receipt, p["managed_key"])
        matching, spoofed = existing_match(a, comments, p["managed_key"])
        p["ignored_other_author_markers"] = spoofed
        if not matching:
            p.update(action="create", reason="no_managed_comment", request_body={"body":body})
            return p
        old = matching[0]
        seq = (a.run_number, a.run_attempt)
        previous = (old["run"], old["attempt"])
        if seq < previous:
            p.update(action="skip", reason="newer_managed_run_exists", exit_code=a.native_exit or status["exit_code"] or 2)
            return p
        if seq == previous:
            require(old["head"] == a.head and old["receipt"] == receipt
                    and old["previous_body_sha256"] == sha(body.encode("utf-8")), "same_run_conflicting_body")
            p.update(action="noop", reason="already_exact_comment", comment_id=old["comment_id"],
                     expected_previous_body_sha256=old["previous_body_sha256"])
            return p
        # A later run/attempt from this same workflow targets current trusted
        # PR head. Publisher must re-read before applying this conditional update.
        p.update(action="update", reason="newer_managed_run", comment_id=old["comment_id"],
                 expected_previous_body_sha256=old["previous_body_sha256"], request_body={"body":body})
        return p
    except Invalid as error:
        p.update(action="block", reason=str(error), exit_code=a.native_exit or 2, comment_id=None,
                 expected_previous_body_sha256=None, request_body=None)
        return p
    except (OSError, ValueError, TypeError, UnicodeError, OverflowError, RecursionError, KeyError):
        p.update(action="block", reason="invalid_input", exit_code=a.native_exit or 2, comment_id=None,
                 expected_previous_body_sha256=None, request_body=None)
        return p


def main() -> int:
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repository", type=repo_arg, required=True, action=Once, help="trusted current owner/repo")
    p.add_argument("--pr", type=integer_arg, required=True, action=Once)
    p.add_argument("--head", type=commit_arg, required=True, action=Once, help="trusted current tested PR head")
    p.add_argument("--policy-commit", type=commit_arg, required=True, action=Once, help="trusted reviewed policy/base commit")
    p.add_argument("--workflow-id", type=integer_arg, required=True, action=Once, help="trusted workflow identity")
    p.add_argument("--run-number", type=integer_arg, required=True, action=Once, help="trusted monotonic run number within this workflow")
    p.add_argument("--run-attempt", type=integer_arg, required=True, action=Once)
    p.add_argument("--author-id", type=integer_arg, required=True, action=Once, help="trusted designated publisher numeric account ID")
    p.add_argument("--native-exit", type=exit_arg, required=True, action=Once, help="trusted actual native process exit")
    p.add_argument("--expect-body-sha256", type=digest_arg, required=True, action=Once, help="trusted expected minimized check-body digest")
    for name in ("event","inventory","status","check-body"):
        p.add_argument("--"+name, type=Path, required=True, action=Once)
    p.add_argument("--confirm-trusted-inputs", action="store_true", help="caller reviewed current repository/head, event, complete comment inventory and check artifact provenance")
    a=p.parse_args()
    result=plan(a)
    print(json.dumps(result,sort_keys=True,ensure_ascii=True))
    return result["exit_code"]


if __name__=="__main__":
    raise SystemExit(main())
