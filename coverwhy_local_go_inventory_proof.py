"""Optional fixed local Go run proof plus independent selected native inventory."""
from __future__ import annotations

from pathlib import Path
import sys

import coverwhy_go_inventory as inventory
import coverwhy_local_go_run_proof as local_run
import coverwhy_pr_service_preflight as pf
from coverwhy_evidence_io import EvidenceArgumentParser, emit_stdout

SCHEMA = "coverwhy-local-go-reference-context-v1"
RESULT = "coverwhy-verified-local-go-inventory-run-v1"
SCOPE = "root-dot-count-no-cgo-local-toolchain-v1"
MAX_CONTEXT = 16 * 1024
MAX_INVENTORY_RECEIPT = 16 * 1024
ERROR = "Missing or inconsistent independently pinned Go run and reference inventory evidence."


def reference_context(verified: dict, reference_manifest_sha: str) -> dict:
    """Exact required external context assertion, not reference provenance."""
    pf._hex(reference_manifest_sha, pf._DIGEST)
    pf._need(verified["producer"]["runner"] == local_run.RUNNER)
    return {"schema": SCHEMA, "tested_commit": verified["head"], "module_path": verified["module_path"],
            "module_sha256": verified["module_sha256"], "producer": verified["producer"], "scope": SCOPE,
            "reference_manifest_sha256": reference_manifest_sha}


def verify(request: Path, request_sha: str, nonce: str, receipt: Path, receipt_sha: str, output_parent: Path, native: int,
           context: Path, context_sha: str, reference_manifest: Path, reference_report: Path,
           inventory_receipt: Path, inventory_receipt_sha: str) -> dict:
    """Revalidate the trusted observed-run bytes and selected inventory equality."""
    proof = local_run.verify(request, request_sha, nonce, receipt, receipt_sha, output_parent, native)
    context_doc = pf._decode(pf._pinned_file(context, context_sha, MAX_CONTEXT), MAX_CONTEXT)
    expected_context = reference_context(proof, context_doc["reference_manifest_sha256"])
    pf._need(pf.service.canonical(context_doc) == pf.service.canonical(expected_context))
    member = proof["artifacts"]["coverage"]
    path = Path(output_parent) / ("run-" + nonce) / member["path"]
    # Existing local proof checked selected raw path/size/hash; the second
    # read must match that exact digest, not an atomic filesystem snapshot.
    result = inventory.verify(reference_manifest, expected_context["reference_manifest_sha256"], reference_report,
                              path, member["sha256"], proof["head"])
    provided = pf._decode(pf._pinned_file(inventory_receipt, inventory_receipt_sha, MAX_INVENTORY_RECEIPT), MAX_INVENTORY_RECEIPT)
    pf._need(result["selected_reference_inventory_matched"] is True and
             pf.service.canonical(result) == pf.service.canonical(provided))
    return {**proof, "schema": RESULT, "reference_context_sha256": context_sha,
            "reference_manifest_sha256": expected_context["reference_manifest_sha256"],
            "reference_sha256": result["reference_sha256"], "inventory_receipt_sha256": inventory_receipt_sha,
            "selected_reference_inventory_matched": True, "selected_native_candidate_sha256": member["sha256"],
            "reference_scope_assertion_matched": True, "reference_capture_authenticated": False,
            "reference_completeness_proven": False, "native_profile_completeness_proven": False,
            "semantic_pr_lineage_verified": False, "publisher_authorized": False}


def main() -> int:
    parser = EvidenceArgumentParser(description=__doc__); once = pf.handoff.inventory._Once
    for name in ("request", "receipt", "output-parent", "reference-context", "reference-manifest", "reference-report", "inventory-receipt"):
        parser.add_argument("--"+name, required=True, type=Path, action=once)
    for name in ("expect-request-sha256", "expect-nonce", "expect-receipt-sha256", "expect-reference-context-sha256", "expect-inventory-receipt-sha256"):
        parser.add_argument("--"+name, required=True, action=once)
    parser.add_argument("--expect-native-exit", required=True, type=pf._exit, action=once, choices=(0,1))
    a = parser.parse_args()
    try:
        result = verify(a.request, a.expect_request_sha256, a.expect_nonce, a.receipt, a.expect_receipt_sha256,
                        a.output_parent, a.expect_native_exit, a.reference_context, a.expect_reference_context_sha256,
                        a.reference_manifest, a.reference_report, a.inventory_receipt, a.expect_inventory_receipt_sha256)
        return emit_stdout(pf.service.canonical(result).decode("ascii")) or result["native_exit"]
    except (ValueError, RuntimeError, OSError, KeyError, TypeError, AttributeError, IndexError, OverflowError, RecursionError):
        print(ERROR, file=sys.stderr)
        return a.expect_native_exit or 2


if __name__ == "__main__":
    sys.exit(main())
