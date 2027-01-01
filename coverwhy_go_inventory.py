"""Opt-in Go report block inventory equality against an independent native reference.

No native completeness, source provenance, freshness or coverage threshold
claim. Reference must be independently known complete for the same selected
source and instrumentation scope. Source-only local preview.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import re
import sys

import coverwhy_policy as policy
import coverwhy_service_contract as contract
from coverwhy_evidence_io import EvidenceArgumentParser, emit_stdout, read_selected_bytes

SCHEMA = "coverwhy-go-block-reference-v1"
RESULT = "coverwhy-go-block-inventory-receipt-v1"
ERROR = "Unusable independently pinned Go reference or candidate inventory."
MAX_MANIFEST = 16 * 1024
_DIGEST = re.compile(r"[0-9a-f]{64}")
_COMMIT = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")


def _need(ok: bool) -> None:
    if not ok:
        raise ValueError(ERROR)


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _pinned(path: Path, expected: str, limit: int) -> bytes:
    _need(type(expected) is str and _DIGEST.fullmatch(expected) is not None)
    raw = read_selected_bytes(path, limit)
    _need(_sha(raw) == expected)
    return raw


def _inventory(raw: bytes) -> tuple[str, dict]:
    # Reuse the existing native Go parser and its exact block coordinates,
    # statement validation and duplicate identity normalization. Never infer
    # expected block layout from source syntax or coverage percentage.
    files, problems = policy._parse_report(raw, "go")
    _need(not problems)
    mode = raw.decode("utf-8-sig").splitlines()[0].strip()
    _need(mode in ("mode: set", "mode: count", "mode: atomic"))
    return mode.removeprefix("mode: "), files


def verify(manifest_path: Path, manifest_pin: str, reference_path: Path, candidate_path: Path,
           candidate_pin: str, tested_commit: str) -> dict:
    """Compare exact selected native block identities and statement counts."""
    _need(type(tested_commit) is str and _COMMIT.fullmatch(tested_commit) is not None)
    raw = _pinned(manifest_path, manifest_pin, MAX_MANIFEST)
    manifest = contract._load(raw, MAX_MANIFEST, 4, ERROR)
    _need(type(manifest) is dict and set(manifest) == {"schema", "tested_commit", "reference_sha256"})
    _need(manifest["schema"] == SCHEMA and manifest["tested_commit"] == tested_commit)
    reference = _pinned(reference_path, manifest["reference_sha256"], policy.MAX_REPORT_BYTES)
    candidate = _pinned(candidate_path, candidate_pin, policy.MAX_REPORT_BYTES)
    reference_mode, expected = _inventory(reference)
    candidate_mode, actual = _inventory(candidate)
    missing_files = expected.keys() - actual.keys()
    extra_files = actual.keys() - expected.keys()
    missing_blocks = sum(len(expected[path]) for path in missing_files)
    extra_blocks = sum(len(actual[path]) for path in extra_files)
    changed_counts = 0
    # Per-file comparison avoids allocating another flattened report-sized map.
    for path in expected.keys() & actual.keys():
        old, new = expected[path], actual[path]
        missing_blocks += len(old.keys() - new.keys())
        extra_blocks += len(new.keys() - old.keys())
        changed_counts += sum(old[key][0] != new[key][0] for key in old.keys() & new.keys())
    matches = (not missing_files and not extra_files and not missing_blocks and not extra_blocks
               and not changed_counts and reference_mode == candidate_mode)
    return {"schema": RESULT, "tested_commit": tested_commit, "manifest_sha256": manifest_pin,
            "reference_sha256": manifest["reference_sha256"], "candidate_sha256": candidate_pin,
            "reference_mode": reference_mode, "candidate_mode": candidate_mode,
            "reference_files": len(expected), "candidate_files": len(actual),
            "reference_blocks": sum(len(blocks) for blocks in expected.values()),
            "candidate_blocks": sum(len(blocks) for blocks in actual.values()),
            "missing_files": len(missing_files), "extra_files": len(extra_files),
            "missing_blocks": missing_blocks, "extra_blocks": extra_blocks,
            "changed_statement_count_blocks": changed_counts,
            "selected_reference_inventory_matched": matches, "exit_code": 0 if matches else 1,
            "native_profile_completeness_proven": False, "report_to_commit_provenance_verified": False,
            "native_execution_verified": False, "remote_freshness_verified": False}


def main(argv=None):
    parser = EvidenceArgumentParser(description=__doc__)
    # Explicit unique input flags; repeated selection is never silently replaced.
    from coverwhy_ingest import _Once
    for name in ("reference-manifest", "reference", "candidate"):
        parser.add_argument("--" + name, type=Path, required=True, action=_Once)
    for name in ("expect-manifest-sha256", "expect-candidate-sha256", "expect-tested-commit"):
        parser.add_argument("--" + name, required=True, action=_Once)
    a = parser.parse_args(argv)
    try:
        receipt = verify(a.reference_manifest, a.expect_manifest_sha256, a.reference, a.candidate,
                         a.expect_candidate_sha256, a.expect_tested_commit)
        return emit_stdout(contract.canonical(receipt).decode("ascii")) or receipt["exit_code"]
    except (ValueError, OSError, RuntimeError, KeyError, TypeError, IndexError, AttributeError, RecursionError, OverflowError):
        print(ERROR, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
