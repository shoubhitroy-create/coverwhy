"""Optional offline composition of a pinned semantic receipt and two Go inventories."""
from __future__ import annotations

from pathlib import Path
import sys
from typing import NamedTuple, Optional

import coverwhy_go_inventory as go
import coverwhy_pr_semantic_intent as semantic_intent
import coverwhy_pr_semantic_replay as semantic
import coverwhy_pr_service_preflight as preflight
from coverwhy_evidence_io import EvidenceArgumentParser

ERROR = "Missing, unsupported or inconsistent pinned Go inventory and semantic evidence; no stronger intent."
MAX_INVENTORY_RECEIPT = 16 * 1024


class Reference(NamedTuple):
    manifest: Path
    manifest_sha256: str
    report: Path
    receipt: Path
    receipt_sha256: str


def _one(manifest: dict) -> dict:
    selected = preflight.handoff.inventory._manifest(manifest)
    preflight._need(selected["expected_flags"] == 1)
    group = next(iter(selected["flags"].values()))
    preflight._need(group["format"] == "go" and group["expected_reports"] == 1)
    return next(iter(group["reports"].values()))


def _verify_side(manifest: dict, root: Path, ref: Reference) -> dict:
    entry = _one(manifest)
    # Check exact selected path, size and digest from semantic raw inventory.
    # Subsequent rereads must match that same digest, not an atomic snapshot.
    preflight._member(root, entry, semantic.inventory.MAX_REPORT_BYTES)
    expected = go.verify(ref.manifest, ref.manifest_sha256, ref.report,
                         root / entry["path"], entry["sha256"], manifest["commit"])
    provided = preflight._decode(preflight._pinned_file(ref.receipt, ref.receipt_sha256, MAX_INVENTORY_RECEIPT), MAX_INVENTORY_RECEIPT)
    preflight._need(expected["selected_reference_inventory_matched"] is True and
                    preflight.service.canonical(provided) == preflight.service.canonical(expected))
    return {"receipt_sha256": ref.receipt_sha256, "reference_manifest_sha256": ref.manifest_sha256,
            "reference_sha256": expected["reference_sha256"], "candidate_sha256": entry["sha256"],
            "tested_commit": manifest["commit"]}


def guard(replay_manifest: Path, replay_sha: str, semantic_receipt: Path, semantic_sha: str,
          intent: Path, root: Path, handoff: Path, query: Path, check: Path,
          comment: Optional[Path], native: int, baseline_root: Path, baseline: Reference,
          current: Reference) -> dict:
    """Require two actual reference equality checks and existing semantic guard."""
    result = semantic_intent.guard(replay_manifest, replay_sha, semantic_receipt, semantic_sha,
                                   intent, root, handoff, query, check, comment, native)
    preflight._need(result["native_raw_facts_reconciled"] == {"format": "go", "unit": "statements"})
    replay = preflight._decode(preflight._pinned_file(replay_manifest, replay_sha, semantic.MAX_PIN), semantic.MAX_PIN)
    identity = preflight._decode(preflight._pinned_file(intent, replay["intent_sha256"], preflight.MAX_PIN), preflight.MAX_PIN)
    doc = preflight._decode(preflight._pinned_file(handoff, identity["handoff_sha256"], preflight.handoff.MAX_MANIFEST_BYTES),
                            preflight.handoff.MAX_MANIFEST_BYTES)
    bm, hm = replay["baseline_inventory"], doc["inventory"]
    preflight._need(bm["commit"] == result["base_commit"] and hm["commit"] == result["head_commit"])
    preflight._need(preflight._sha(preflight.handoff.inventory._canonical(preflight.handoff.inventory._manifest(bm))) == result["baseline_inventory_sha256"])
    both = {"baseline": _verify_side(bm, baseline_root, baseline), "current": _verify_side(hm, root, current)}
    return {**result, "schema": "coverwhy-pr-go-inventory-intent-v1", "selected_go_inventory_receipts": both,
            "selected_reference_inventory_matched_on_both_sides": True,
            "native_profile_completeness_proven": False, "report_to_commit_provenance_verified": False,
            "native_execution_verified": False, "remote_freshness_verified": False}


def main() -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    once = preflight.handoff.inventory._Once
    parser.add_argument("replay_manifest", type=Path)
    for option in ("expect-replay-sha256", "expect-semantic-receipt-sha256"):
        parser.add_argument("--" + option, required=True, action=once)
    parser.add_argument("--native-exit", required=True, action=once, type=preflight._exit)
    for option in ("semantic-receipt", "intent", "root", "handoff", "query", "check", "baseline-root"):
        parser.add_argument("--" + option, required=True, action=once, type=Path)
    parser.add_argument("--comment", action=once, type=Path)
    for side in ("baseline", "current"):
        for field in ("reference-manifest", "reference-report", "inventory-receipt"):
            parser.add_argument(f"--{side}-{field}", required=True, action=once, type=Path)
        for field in ("expect-reference-manifest-sha256", "expect-inventory-receipt-sha256"):
            parser.add_argument(f"--{side}-{field}", required=True, action=once)
    a = parser.parse_args()
    def ref(side):
        return Reference(*(getattr(a, side + "_" + key) for key in
                           ("reference_manifest", "expect_reference_manifest_sha256", "reference_report",
                            "inventory_receipt", "expect_inventory_receipt_sha256")))
    try:
        return preflight._emit(guard(a.replay_manifest, a.expect_replay_sha256, a.semantic_receipt,
                                     a.expect_semantic_receipt_sha256, a.intent, a.root, a.handoff, a.query,
                                     a.check, a.comment, a.native_exit, a.baseline_root, ref("baseline"), ref("current")), a.native_exit)
    except (ValueError, RuntimeError, OSError, KeyError, TypeError, AttributeError, IndexError, OverflowError, RecursionError):
        print(ERROR, file=sys.stderr)
        return a.native_exit or 2


if __name__ == "__main__":
    sys.exit(main())
