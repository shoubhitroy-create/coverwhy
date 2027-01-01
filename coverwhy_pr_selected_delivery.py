"""Offline check of one saved operator-selected PR delivery target and receipt.

No publisher, journal, network, or live freshness verification. The selection
pin and semantic guard pin must be independently retained by the operator.
"""
from __future__ import annotations

from pathlib import Path
import sys

import coverwhy_pr_service_preflight as preflight
import coverwhy_pr_simulated_publisher as simulator
from coverwhy_evidence_io import EvidenceArgumentParser, emit_stdout

SCHEMA = "coverwhy-pr-selected-delivery-v1"
RESULT = "coverwhy-pr-selected-delivery-receipt-v1"
ERROR = "Selected PR delivery blocked: saved target or pinned receipt does not match."
IDENTITY = "project repository branch head base pull_request workflow_id run_number run_attempt author_id"
PINS = "intent_sha256 query_sha256 evidence_sha256"


def select(selection_path: Path, selection_pin: str, guard_path: Path, guard_pin: str,
           intent_path: Path, query_path: Path, check_path: Path, comment_path: Path | None = None) -> dict:
    """Validate selection and receipt bytes; never initiate simulated or real delivery."""
    need = preflight._need
    selected = preflight._fields(
        preflight._decode(preflight._pinned_file(selection_path, selection_pin, preflight.MAX_PIN), preflight.MAX_PIN),
        f"schema state observed_at {IDENTITY} {PINS}",
    )
    need(selected["schema"] == SCHEMA and selected["state"] == "open")
    observed = preflight.service._time(selected["observed_at"])
    for name in PINS.split():
        preflight._hex(selected[name], preflight._DIGEST)
    # Read the exact independently retained guard first, then prepare the plan
    # using that same pin. Neither path may change to different bytes unnoticed.
    guard = preflight._decode(preflight._pinned_file(guard_path, guard_pin, 32768), 32768)
    need(guard["manifest_sha256"] == selected["intent_sha256"]
         and guard["service_query_sha256"] == selected["query_sha256"]
         and guard["service_evidence_sha256"] == selected["evidence_sha256"])
    plan = simulator.prepare(guard_path, guard_pin, intent_path, check_path, comment_path)
    intent = preflight._decode(preflight._pinned_file(intent_path, selected["intent_sha256"], preflight.MAX_PIN), preflight.MAX_PIN)
    # Exact types matter: true must not compare equal to numeric ID 1.
    for name in IDENTITY.split():
        need(type(selected[name]) is type(intent[name]) and selected[name] == intent[name])
    for name in ("pull_request", "workflow_id", "run_number", "run_attempt", "author_id"):
        preflight._num(selected[name], 1, preflight.MAX_ID)
    run_id = f"gh-{selected['workflow_id']}-{selected['run_number']}-{selected['run_attempt']}"
    saved = preflight.dashboard.load([selected["project"], selected["repository"], selected["branch"],
                                      selected["head"], run_id, "total", selected["evidence_sha256"],
                                      selected["query_sha256"], str(query_path)])
    need(saved["conflicts"] == 0 and saved["gate"] == guard["service_gate"]
         and saved["native"]["exit_code"] == plan["native_exit"])
    # This is only an ordering of pinned caller assertions, never an age/freshness
    # test against a remote clock. Do not accept a selected observation predating
    # the evidence it purports to select.
    need(observed >= saved["observed_at"])
    success = guard["eligible_success_intent"]
    if success:
        tests = saved["tests"]
        need(saved["gate"] == "passed" and not saved["shared_sources"]
             and saved["native"]["status"] == "passed" and saved["shards"]["state"] == "complete"
             and tests is not None and tests["state"] == "observed" and tests["passed"] > 0
             and tests["failed"] == tests["error"] == tests["unknown"] == 0)
    else:
        need(saved["gate"] != "passed")
    return {"schema": RESULT, "selected_target_matches": True, "selected_query_matches": True,
            "selected_observation_at": observed, "service_observation_at": saved["observed_at"],
            "selection_sha256": selection_pin, "guard_sha256": guard_pin,
            "plan_sha256": simulator.digest(plan), "intent_sha256": selected["intent_sha256"],
            "service_query_sha256": selected["query_sha256"], "service_evidence_sha256": selected["evidence_sha256"],
            "check_sha256": plan["check_sha256"], "comment_sha256": plan["comment_sha256"],
            "check_conclusion": guard["check_conclusion"], "native_exit": plan["native_exit"],
            "service_gate": saved["gate"], "exit_code": plan["exit_code"],
            "identity_authenticated": False, "remote_freshness_verified": False,
            "publisher_authorized": False, "network_used": False, "journal_read_or_written": False}


def main(argv=None):
    parser = EvidenceArgumentParser(description=__doc__)
    once = preflight.handoff.inventory._Once
    for name in ("selection", "guard", "intent", "query", "check"):
        parser.add_argument("--" + name, type=Path, required=True, action=once)
    parser.add_argument("--expect-selection-sha256", required=True, action=once)
    parser.add_argument("--expect-guard-sha256", required=True, action=once)
    parser.add_argument("--comment", type=Path, action=once)
    args = parser.parse_args(argv)
    try:
        receipt = select(args.selection, args.expect_selection_sha256, args.guard, args.expect_guard_sha256,
                         args.intent, args.query, args.check, args.comment)
        return emit_stdout(preflight.service.canonical(receipt).decode("ascii")) or receipt["exit_code"]
    except (ValueError, OSError, RuntimeError, AttributeError, KeyError, TypeError, RecursionError, OverflowError):
        print(ERROR, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
