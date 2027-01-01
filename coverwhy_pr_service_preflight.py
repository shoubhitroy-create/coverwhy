"""Source-only offline preflight for a pinned PR intent and aggregate run.

No API, publisher, credentials, process launch or live service request.
A success receipt means selected bytes are consistent, not an authenticated
attempt, authorization, current PR state or proof of remote freshness.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
from pathlib import Path
import re
import sys
from typing import Any, Optional

import coverwhy_policy as policy_engine
import coverwhy_pr_check_preview as preview
import coverwhy_provider_handoff as handoff
import coverwhy_service_dashboard as dashboard
import coverwhy_service_contract as service
from coverwhy_evidence_io import EvidenceArgumentParser, emit_stdout, read_selected_bytes
from coverwhy_pr_check_receipt import _request_plan
from coverwhy_workspace.safeio import validate_root

SCHEMA = "coverwhy-pr-service-preflight-v1"
RESULT = "coverwhy-pr-service-preflight-receipt-v1"
MAX_PIN = 16 * 1024
MAX_CHECK = 64 * 1024
MAX_COMMENT = 256 * 1024
MAX_ID = 2**63 - 1
ERROR = "Inconsistent, incomplete or unavailable pinned PR evidence; no eligible intent."
_DIGEST = re.compile(r"[0-9a-f]{64}")
_COMMIT = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
_comment = importlib.import_module("integrations.github-pr-comment.plan_comment")


def _need(ok: bool) -> None:
    if not ok:
        raise ValueError(ERROR)


def _fields(obj: Any, fields: str) -> dict:
    _need(type(obj) is dict and set(obj) == set(fields.split()))
    return obj


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _hex(value: Any, regex: re.Pattern) -> str:
    _need(type(value) is str and regex.fullmatch(value) is not None)
    return value


def _num(value: Any, minimum: int, maximum: int) -> int:
    _need(type(value) is int and minimum <= value <= maximum)
    return value


def _pinned_file(path: Path, pin: str, size: int) -> bytes:
    raw = read_selected_bytes(path, size)
    _need(_sha(raw) == _hex(pin, _DIGEST))
    return raw


def _decode(raw: bytes, limit: int) -> dict:
    return service._load(raw, limit, 24, ERROR)


def _member(root: Path, entry: dict, cap: int) -> bytes:
    # Re-reading separately is safe for the byte-consistency claim only because
    # the exact path, size and digest have already been pinned and are checked
    # again. This is not a cross-file atomic filesystem snapshot.
    data = _pinned_file(root / handoff.inventory._relative(entry["path"]), entry["sha256"], cap)
    _need(len(data) == entry["size"])
    return data


def _verify_configured_gates(raw_config: dict, report: dict) -> None:
    """Require the report to describe exactly the pinned configuration's gates.

    Reuse the producer's pure config parser and exact threshold text. This
    validates gate identities and declarations; it does not recompute source
    coverage, baseline comparisons or patch metrics from report bytes.
    """
    config = policy_engine.parse_config(raw_config)
    scope_gates = {"total": config["gates"]}
    scope_gates.update({f"flag:{name}": flag["gates"] for name, flag in config["flags"].items()})
    scope_gates.update({f"component:{name}": component["gates"]
                        for name, component in config["components"].items()})
    scopes = report["scopes"]
    _need(type(scopes) is dict and set(scopes) == set(scope_gates)
          and type(report["flags"]) is dict and set(report["flags"]) == set(config["flags"]))
    selected = {f"component:{name}": sorted(component["flags"])
                for name, component in config["components"].items() if component["flags"] is not None}
    expected: dict[tuple[str, str, str], str] = {}
    for scope, gates in scope_gates.items():
        row = scopes[scope]
        _need(type(row) is dict)
        if scope in selected:
            _need(type(row.get("selected_flags")) is list and row["selected_flags"] == selected[scope])
        else:
            _need("selected_flags" not in row)
        for kind, rule in gates.items():
            if kind in ("project", "patch"):
                for name, threshold in rule.items():
                    expected[(scope, kind, name)] = threshold
            else:
                for mode, threshold in rule.items():
                    expected[(scope, preview.METRIC_ROWS[(kind, mode)], "min")] = threshold["min"]
    if config["max_lost"] is not None:
        expected[("total", "indirect", "max_lost_lines")] = str(config["max_lost"])
    checks = report["checks"]
    _need(type(checks) is list and type(report["gates_configured"]) is int
          and len(checks) == report["gates_configured"] == len(expected) <= preview.MAX_GATES)
    actual: dict[tuple[str, str, str], str] = {}
    for check in checks:
        _need(type(check) is dict)
        key = (check["scope"], check["kind"], check["rule"])
        _need(all(type(part) is str for part in key) and key not in actual
              and type(check["threshold"]) is str)
        actual[key] = check["threshold"]
    _need(actual == expected)


def _verify_comment(data: dict, p: dict, check_plan: dict, check_digest: str) -> None:
    a = argparse.Namespace(repository=p["repository"], pr=p["pull_request"], head=p["head"],
                           policy_commit=p["base"], workflow_id=p["workflow_id"], run_number=p["run_number"],
                           run_attempt=p["run_attempt"], author_id=p["author_id"], native_exit=p["native_exit"])
    expected = _comment.empty_plan(a)
    _need(set(data) == set(expected))
    for key in ("schema", "repository", "pull_request", "tested_head", "trusted_policy_commit",
                "workflow_id", "run_number", "run_attempt", "expected_author_id", "managed_key", "native_exit"):
        _need(type(data[key]) is type(expected[key]) and data[key] == expected[key])
    _need(data["publisher_authorized"] is False)
    native, policy = check_plan["native_exit"], check_plan["policy_exit"]
    result = check_plan["policy_result"]
    effective = native or policy or int(result != "passed")
    _need(type(data["check_effective_exit"]) is int and type(data["exit_code"]) is int
          and data["check_effective_exit"] == data["exit_code"] == effective)
    _num(data["ignored_other_author_markers"], 0, _comment.MAX_COMMENTS)
    request = _fields(data["request_body"], "body")
    status = {"native_exit": native, "policy_exit": policy, "policy_result": result,
              "result": check_plan["reason"], "exit_code": effective}
    body = _comment.make_body(a, status, check_digest, expected["managed_key"])
    _need(request["body"] == body)
    if data["action"] == "create":
        _need(data["reason"] == "no_managed_comment" and data["comment_id"] is None
              and data["expected_previous_body_sha256"] is None)
    elif data["action"] == "update":
        _need(data["reason"] == "newer_managed_run")
        _num(data["comment_id"], 1, MAX_ID)
        _hex(data["expected_previous_body_sha256"], _DIGEST)
    else:
        # A noop is not a write intent. Reconcile it separately against the
        # independently saved comment inventory; never authorize a mutation.
        raise ValueError(ERROR)


def preflight(pin: bytes, expected_sha: str, root: Path, handoff_path: Path,
              query_path: Path, check_path: Path, comment_path: Optional[Path], native: int) -> dict:
    """Compare exact saved intents with independently pinned local run evidence."""
    _need(_sha(pin) == _hex(expected_sha, _DIGEST))
    p = _fields(_decode(pin, MAX_PIN), "schema project repository branch head base pull_request workflow_id "
                "run_number run_attempt author_id native_exit handoff_sha256 query_sha256 evidence_sha256 "
                "check_sha256 comment_sha256")
    _need(p["schema"] == SCHEMA and _num(p["native_exit"], 0, 255) == native)
    _need(_comment.lower_repo(p["repository"]) == p["repository"])
    for key in ("head", "base"):
        _hex(p[key], _COMMIT)
    for key in ("pull_request", "workflow_id", "run_number", "run_attempt", "author_id"):
        _num(p[key], 1, MAX_ID)
    # Distinct attempts must have distinct service keys. The provider handoff
    # itself accepts opaque run IDs; this PR adapter intentionally reserves a
    # documented, unambiguous key rather than guessing any existing run ID.
    run_id = f"gh-{p['workflow_id']}-{p['run_number']}-{p['run_attempt']}"
    identity = service._identity({"project": p["project"], "repository": p["repository"],
                                  "branch": p["branch"], "commit": p["head"], "run_id": run_id})
    root = validate_root(root)
    raw_handoff = _pinned_file(handoff_path, p["handoff_sha256"], handoff.MAX_MANIFEST_BYTES)
    receipt = handoff.build(raw_handoff, p["handoff_sha256"], root)
    evidence = receipt["evidence"]
    _need(evidence["identity"] == identity and receipt["baseline_commit"] == p["base"]
          and receipt["native_exit_code"] == native
          and receipt["service_evidence_sha256"] == _hex(p["evidence_sha256"], _DIGEST))
    doc = _decode(raw_handoff, handoff.MAX_MANIFEST_BYTES)
    policy = _decode(_member(root, doc["policy"], handoff.MAX_POLICY_BYTES), handoff.MAX_POLICY_BYTES)
    config = _decode(_member(root, doc["config"], handoff.inventory.MAX_MANIFEST), handoff.inventory.MAX_MANIFEST)
    _verify_configured_gates(config, policy)
    status = handoff._provider.parse_status(_member(root, doc["status"], handoff._provider.MAX_STATUS))
    # Unlike the generic provider bridge, PR approval requires the stronger
    # explicit reviewed base policy lock, not only a caller-provided config hash.
    _need(policy["trust"]["policy_commit"] == p["base"] and policy["trust"]["tested_commit"] == p["head"])
    saved = dashboard.load([p["project"], p["repository"], p["branch"], p["head"], run_id, "total",
                            p["evidence_sha256"], _hex(p["query_sha256"], _DIGEST), str(query_path)])
    # Dashboard reconstructs all fields (including source digests) and verifies
    # canonical digest + saved raw query pin. Rebuilt provider evidence must be
    # the same canonical aggregate, never just equal coverage counts.
    _need(saved["conflicts"] == 0 and saved["gate"] == receipt["service_gate"])
    raw_check = _pinned_file(check_path, p["check_sha256"], MAX_CHECK)
    check = _request_plan(_decode(raw_check, MAX_CHECK), p["head"])
    policy_summary = evidence["policy"]
    _need(policy_summary is not None and policy_summary["mode"] == "strict"
          and policy_summary["baseline_commit"] == p["base"]
          and check["native_exit"] == native and check["policy_exit"] == policy_summary["exit_code"]
          and check["gates"] == policy_summary["checks"] and check["problem_count"] == policy_summary["problems"])
    if p["comment_sha256"] is None:
        _need(comment_path is None)
    else:
        _need(comment_path is not None)
        if comment_path is None:
            raise ValueError(ERROR)
        _verify_comment(_decode(_pinned_file(comment_path, p["comment_sha256"], MAX_COMMENT), MAX_COMMENT),
                        p, check, p["check_sha256"])
    verdict = check["conclusion"]
    if verdict == "success":
        # No positive verdict from unknown/partial shard declarations, all
        # skipped tests, unresolved outcomes, stale shared-source evidence or
        # contradictory native/JUnit facts. The generic service may still
        # store such evidence; storing successfully is never a gate.
        tests = evidence["tests"]
        _need(native == 0 and receipt["native_exit_code"] == 0
              and receipt["provider_effective_exit_code"] == 0
              and status["diagnostic_status"] == "ok"
              and evidence["shards"]["state"] == "complete" and bool(receipt["raw_coverage_reports"])
              and bool(receipt["raw_junit_reports"]) and tests is not None
              and tests["state"] == "observed" and tests["passed"] > 0
              and tests["failed"] == tests["error"] == tests["unknown"] == 0
              and saved["gate"] == "passed" and not saved["shared_sources"])
    else:
        _need(saved["gate"] != "passed")
    effective = native or check["policy_exit"] or int(verdict != "success")
    return {"schema": RESULT, "status": "matched_success" if verdict == "success" else "matched_failure",
            "eligible_success_intent": verdict == "success", "exit_code": effective,
            "check_conclusion": verdict, "check_sha256": p["check_sha256"], "comment_sha256": p["comment_sha256"],
            "manifest_sha256": expected_sha, "handoff_sha256": p["handoff_sha256"],
            "service_query_sha256": p["query_sha256"], "service_evidence_sha256": p["evidence_sha256"],
            "native_exit": native, "policy_exit": check["policy_exit"], "service_gate": saved["gate"],
            "identity_authenticated": False, "remote_freshness_verified": False,
            "publisher_authorized": False}


def _exit(raw: str) -> int:
    _need(bool(re.fullmatch(r"0|[1-9][0-9]{0,2}", raw)))
    return _num(int(raw), 0, 255)


def main(argv: Optional[list[str]] = None) -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    once = handoff.inventory._Once
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--expect-sha256", required=True, action=once)
    parser.add_argument("--native-exit", required=True, action=once, type=_exit)
    for name in ("root", "handoff", "query", "check"):
        parser.add_argument("--" + name, required=True, action=once, type=Path)
    parser.add_argument("--comment", action=once, type=Path)
    a = parser.parse_args(argv)
    try:
        result = preflight(read_selected_bytes(a.manifest, MAX_PIN), a.expect_sha256, a.root, a.handoff,
                           a.query, a.check, a.comment, a.native_exit)
        # Even failure receipts are emitted; the actual native failure
        # always takes precedence over export errors or local veto.
        return _emit(result, a.native_exit)
    except (ValueError, RuntimeError, OSError, KeyError, TypeError, AttributeError, IndexError, OverflowError, RecursionError):
        print(ERROR, file=sys.stderr)
        return a.native_exit or 2


def _emit(result: dict, native: int) -> int:
    rc = emit_stdout(service.canonical(result).decode("ascii"))
    return native or rc or result["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
