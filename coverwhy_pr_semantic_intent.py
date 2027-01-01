"""Offline guard of an independently trusted semantic replay receipt and PR projection."""
from __future__ import annotations

from pathlib import Path
import sys
from typing import Optional

import coverwhy_pr_semantic_replay as semantic
import coverwhy_pr_service_preflight as preflight
from coverwhy_evidence_io import EvidenceArgumentParser

MAX_RECEIPT = 32 * 1024
ERROR = "Missing, inconsistent or untrusted semantic replay receipt; no stronger intent."


def guard(replay_pin: Path, replay_sha: str, receipt_pin: Path, receipt_sha: str, intent: Path,
          root: Path, handoff: Path, query: Path, check: Path, comment: Optional[Path], native: int) -> dict:
    """Require an independently pinned receipt; does not repeat its raw replay."""
    pinned = preflight._fields(preflight._decode(preflight._pinned_file(replay_pin, replay_sha, semantic.MAX_PIN), semantic.MAX_PIN),
                               "schema intent_sha256 baseline_inventory diff_mode")
    preflight._need(pinned["schema"] == semantic.SCHEMA and pinned["diff_mode"] in ("none", "merge-base"))
    intent_data = preflight._pinned_file(intent, pinned["intent_sha256"], preflight.MAX_PIN)
    projected = preflight.preflight(intent_data, pinned["intent_sha256"], root, handoff, query, check, comment, native)
    identity = preflight._decode(intent_data, preflight.MAX_PIN)
    doc = preflight._decode(preflight._pinned_file(handoff, identity["handoff_sha256"], preflight.handoff.MAX_MANIFEST_BYTES), preflight.handoff.MAX_MANIFEST_BYTES)
    config = preflight._member(root, doc["config"], preflight.handoff.inventory.MAX_MANIFEST)
    report = preflight._decode(preflight._member(root, doc["policy"], preflight.handoff.MAX_POLICY_BYTES), preflight.handoff.MAX_POLICY_BYTES)
    baseline = preflight.handoff.inventory._manifest(pinned["baseline_inventory"])
    preflight._need(baseline["commit"] == identity["base"] and all(baseline[key] == doc["inventory"][key]
                    for key in ("project", "repository", "scope")))
    semantic._validate_scope(semantic.policy.parse_config(preflight.handoff.inventory._decode(config, preflight.handoff.inventory.MAX_MANIFEST)))
    expected = semantic.receipt_fields(projected, replay_sha, pinned, identity, config, report, doc["policy"]["sha256"])
    provided = preflight._decode(preflight._pinned_file(receipt_pin, receipt_sha, MAX_RECEIPT), MAX_RECEIPT)
    # Exact canonical bytes equality preserves JSON types and rejects every
    # omitted/extra/changed declaration, including complete policy digest.
    preflight._need(preflight.service.canonical(provided) == preflight.service.canonical(expected))
    return {**expected, "schema": "coverwhy-pr-semantic-intent-v1", "semantic_receipt_sha256": receipt_sha,
            "trusted_receipt_pin_matched": True, "raw_policy_reexecuted_by_guard": False}


def main() -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    once = preflight.handoff.inventory._Once
    parser.add_argument("replay_manifest", type=Path)
    parser.add_argument("--expect-replay-sha256", required=True, action=once)
    parser.add_argument("--semantic-receipt", required=True, type=Path, action=once)
    parser.add_argument("--expect-semantic-receipt-sha256", required=True, action=once)
    parser.add_argument("--native-exit", required=True, type=preflight._exit, action=once)
    for name in ("intent", "root", "handoff", "query", "check"):
        parser.add_argument("--" + name, required=True, type=Path, action=once)
    parser.add_argument("--comment", type=Path, action=once)
    a = parser.parse_args()
    try:
        return preflight._emit(guard(a.replay_manifest, a.expect_replay_sha256, a.semantic_receipt,
                                     a.expect_semantic_receipt_sha256, a.intent, a.root, a.handoff,
                                     a.query, a.check, a.comment, a.native_exit), a.native_exit)
    except (ValueError, RuntimeError, OSError, KeyError, TypeError, AttributeError, IndexError, OverflowError, RecursionError):
        print(ERROR, file=sys.stderr)
        return a.native_exit or 2


if __name__ == "__main__":
    sys.exit(main())
