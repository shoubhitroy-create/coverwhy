"""Strict offline composition of independently pinned local-run and selected-delivery receipts.

Revalidates both original inputs, never reruns native tests, reads/writes a
publisher journal, contacts a service or establishes live freshness.
"""
from __future__ import annotations

from pathlib import Path
import sys

import coverwhy_local_run_proof as local
import coverwhy_pr_selected_delivery as selected
import coverwhy_pr_service_preflight as preflight
from coverwhy_evidence_io import EvidenceArgumentParser, emit_stdout

RESULT = "coverwhy-pr-composed-delivery-v1"
ERROR = "Composed PR delivery blocked: independent local-run and selected-delivery evidence do not match."
MAX_RECEIPT = 32 * 1024
LOCAL_FIELDS = (
    "trusted_local_receipt_pin_matched trusted_local_process_observed local_run_request_sha256 "
    "local_run_receipt_sha256 run_nonce local_process_reexecuted_by_verifier"
).split()


def _pinned_receipt(path: Path, pin: str) -> dict:
    return preflight._decode(preflight._pinned_file(path, pin, MAX_RECEIPT), MAX_RECEIPT)


def compose(verified_path: Path, verified_pin: str, selected_path: Path, selected_pin: str,
            nonce: str, native: int, request: Path, proof: Path, replay: Path, semantic: Path,
            selection: Path, guard: Path, intent: Path, root: Path, handoff: Path,
            query: Path, check: Path, comment: Path | None = None) -> dict:
    """Reverify independently pinned receipts and exact shared original artifacts."""
    need = preflight._need
    canonical = preflight.service.canonical
    need(type(native) is int and native in (0, 1))  # supported fixed local runner
    trusted_local = _pinned_receipt(verified_path, verified_pin)
    trusted_selected = _pinned_receipt(selected_path, selected_pin)
    need(trusted_local["schema"] == "coverwhy-pr-local-run-proof-v1"
         and trusted_selected["schema"] == selected.RESULT)
    need(trusted_local["run_nonce"] == preflight._hex(nonce, preflight._DIGEST))
    # Both independently pinned receipts commit to the original input pins;
    # never recompute expected input pins from files supplied to this composer.
    # Rechecking both implementations also rejects coherent changes to a spool
    # even if an altered receipt was accepted merely as a JSON document.
    checked_local = local.verify(request, trusted_local["local_run_request_sha256"], nonce,
                                proof, trusted_local["local_run_receipt_sha256"],
                                replay, trusted_local["replay_manifest_sha256"],
                                semantic, trusted_local["semantic_receipt_sha256"],
                                intent, root, handoff, query, check, comment, native)
    need(canonical(checked_local) == canonical(trusted_local))
    checked_selected = selected.select(selection, trusted_selected["selection_sha256"],
                                       guard, trusted_selected["guard_sha256"], intent, query, check, comment)
    need(canonical(checked_selected) == canonical(trusted_selected))
    # Both checks consume the exact same original intent/query/check files, but
    # their output schemas differ. Compare the entire ordinary semantic guard
    # projection rather than equating partial percentage counts or just gate.
    ordinary = _pinned_receipt(guard, checked_selected["guard_sha256"])
    expected_ordinary = {key: value for key, value in checked_local.items() if key not in LOCAL_FIELDS}
    expected_ordinary["schema"] = "coverwhy-pr-semantic-intent-v1"
    need(canonical(expected_ordinary) == canonical(ordinary))
    need(checked_local["native_raw_facts_reconciled"] == {"format": "coverage-py", "unit": "lines"}
         and checked_local["trusted_local_receipt_pin_matched"] is True
         and checked_local["trusted_local_process_observed"] is True
         and checked_local["local_process_reexecuted_by_verifier"] is False
         and checked_selected["selected_target_matches"] is True
         and checked_selected["selected_query_matches"] is True)
    for key in ("service_query_sha256", "service_evidence_sha256", "check_sha256", "comment_sha256",
                "native_exit", "exit_code", "service_gate", "check_conclusion"):
        need(checked_local[key] == checked_selected[key])
    need(checked_local["manifest_sha256"] == checked_selected["intent_sha256"]
         and checked_local["native_exit"] == native)
    return {"schema": RESULT, "status": checked_local["status"],
            "eligible_success_intent": checked_local["eligible_success_intent"],
            "verified_local_proof_sha256": verified_pin, "selected_delivery_receipt_sha256": selected_pin,
            "local_run_request_sha256": checked_local["local_run_request_sha256"],
            "local_run_receipt_sha256": checked_local["local_run_receipt_sha256"], "run_nonce": nonce,
            "semantic_receipt_sha256": checked_local["semantic_receipt_sha256"],
            "selection_sha256": checked_selected["selection_sha256"], "guard_sha256": checked_selected["guard_sha256"],
            "plan_sha256": checked_selected["plan_sha256"], "intent_sha256": checked_selected["intent_sha256"],
            "handoff_sha256": checked_local["handoff_sha256"],
            "service_query_sha256": checked_selected["service_query_sha256"],
            "service_evidence_sha256": checked_selected["service_evidence_sha256"],
            "check_sha256": checked_selected["check_sha256"], "comment_sha256": checked_selected["comment_sha256"],
            "raw_policy_sha256": checked_local["raw_policy_sha256"],
            "canonical_policy_sha256": checked_local["canonical_policy_sha256"],
            "native_exit": native, "policy_exit": checked_local["policy_exit"],
            "check_conclusion": checked_local["check_conclusion"], "service_gate": checked_local["service_gate"],
            "exit_code": checked_local["exit_code"], "local_proof_receipt_reverified": True,
            "selected_delivery_receipt_reverified": True, "trusted_local_process_observed": True,
            "local_process_reexecuted_by_composer": False, "identity_authenticated": False,
            "remote_freshness_verified": False, "publisher_authorized": False,
            "network_used": False, "journal_read_or_written": False}


def main(argv=None):
    parser = EvidenceArgumentParser(description=__doc__)
    once = preflight.handoff.inventory._Once
    for name in ("verified-local-proof", "selected-receipt", "request", "proof", "replay-manifest",
                 "semantic-receipt", "selection", "guard", "intent", "root", "handoff", "query", "check"):
        parser.add_argument("--" + name, type=Path, required=True, action=once)
    for name in ("expect-verified-local-proof-sha256", "expect-selected-receipt-sha256", "expect-nonce"):
        parser.add_argument("--" + name, required=True, action=once)
    parser.add_argument("--native-exit", required=True, type=preflight._exit, action=once)
    parser.add_argument("--comment", type=Path, action=once)
    a = parser.parse_args(argv)
    try:
        receipt = compose(a.verified_local_proof, a.expect_verified_local_proof_sha256,
                          a.selected_receipt, a.expect_selected_receipt_sha256, a.expect_nonce, a.native_exit,
                          a.request, a.proof, a.replay_manifest, a.semantic_receipt, a.selection,
                          a.guard, a.intent, a.root, a.handoff, a.query, a.check, a.comment)
        return emit_stdout(preflight.service.canonical(receipt).decode("ascii")) or receipt["exit_code"]
    except (ValueError, OSError, RuntimeError, AttributeError, KeyError, TypeError, IndexError, OverflowError, RecursionError):
        print(ERROR, file=sys.stderr)
        return a.native_exit or 2


if __name__ == "__main__":
    sys.exit(main())
