"""Source-only offline bridge: pinned CI artifacts to local service evidence.

No producer, test, CI shell or Git command is run. The trusted operator supplies
an independently obtained expected handoff SHA-256. This is byte consistency,
not authentication, freshness proof or provenance. Exit 0 means valid evidence
built (even a failed CI run); exit 2 means no evidence. Query the service gate
separately; never replace a job's actual exit with this builder's exit.
"""
from __future__ import annotations

from collections import Counter
import hashlib
import importlib
from pathlib import Path
import sys
from typing import Any, Optional

import coverwhy_ingest as inventory
import coverwhy_service_contract as service
from coverwhy_evidence_io import EvidenceArgumentParser, emit_stdout, read_selected_bytes
from coverwhy_policy_lock import policy_sha256
from coverwhy_service import MAX_POLICY_BYTES, MAX_JUNIT_BYTES, MAX_JUNIT_TOTAL, MAX_JUNIT_FILES
from coverwhy_workspace.safeio import validate_root

SCHEMA = "coverwhy-provider-service-handoff-v1"
RESULT = "coverwhy-provider-service-receipt-v1"
MAX_MANIFEST_BYTES = 2 * 1024 * 1024
ERROR = "Invalid or inconsistent trusted CI handoff; no evidence built."
# Reuse the existing offline provider-status contract rather than quietly
# accepting status.json with different exit precedence. Source checkout only.
_provider = importlib.import_module("integrations.portability-receipt.compare_receipts")


class HandoffError(ValueError):
    pass


def require(ok: bool) -> None:
    if not ok:
        raise HandoffError(ERROR)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fields(obj: Any, expected: str) -> dict:
    require(type(obj) is dict and set(obj) == set(expected.split()))
    return obj


def code(value: Any, maximum: int = 255) -> int:
    require(type(value) is int and 0 <= value <= maximum)
    return value


def build(pin: bytes, expected_sha: str, root: Path) -> dict:
    """Build from exact, bounded, independently pinned local input bytes."""
    require(type(expected_sha) is str and inventory._DIGEST.fullmatch(expected_sha) is not None
            and sha256(pin) == expected_sha)
    doc = fields(inventory._decode(pin, MAX_MANIFEST_BYTES),
                 "schema inventory provider status policy config policy_exit baseline_commit native_exit junit observed_at")
    require(doc["schema"] == SCHEMA)
    root = validate_root(root)
    seen_paths: set[str] = set()
    seen_digests: set[str] = set()

    def reserve(entry: dict) -> dict:
        fields(entry, "path size sha256")
        path = inventory._relative(entry["path"])
        digest = inventory._hex(entry["sha256"], inventory._DIGEST)
        require(inventory._alias(path) not in seen_paths and digest not in seen_digests)
        seen_paths.add(inventory._alias(path))
        seen_digests.add(digest)
        return entry

    def read(entry: dict, cap: int) -> bytes:
        entry = reserve(entry)
        size = inventory._number(entry["size"], 1, cap)
        data = read_selected_bytes(root / entry["path"], cap)
        require(len(data) == size and sha256(data) == entry["sha256"])
        return data

    manifest = inventory._manifest(doc["inventory"])
    # Reuse the same immutable bytes validator as coverwhy_ingest; no
    # derived coverage or JUnit comparison JSON may substitute for raw input.
    report_inventory = inventory.validate_manifest(inventory._canonical(manifest), root)
    require(report_inventory.complete)
    for flag in manifest["flags"].values():
        for entry in flag["reports"].values():
            reserve(entry)

    status_bytes = read(doc["status"], _provider.MAX_STATUS)
    status = _provider.parse_status(status_bytes)
    native_exit = code(doc["native_exit"])
    baseline = inventory._hex(doc["baseline_commit"], inventory._COMMIT)
    require(status["provider"] == doc["provider"]
            and status["native_exit_code"] == native_exit
            and status["baseline_ref"] == baseline
            and status["diagnostic_status"] in ("ok", "coverage_failed", "junit_failed")
            and not status["errors"])

    config_bytes = read(doc["config"], inventory.MAX_MANIFEST)
    # Narrow exact path binding: configuration at spool root, relative
    # literal paths only; arbitrary glob expansion is not an inventory.
    require(doc["config"]["path"] == "coverwhy.json")
    config = inventory._decode(config_bytes, inventory.MAX_MANIFEST)
    require(type(config.get("schema_version")) is int and config["schema_version"] == 1)
    require(type(config.get("flags")) is dict and set(config["flags"]) == set(manifest["flags"]))
    policy_data = read(doc["policy"], MAX_POLICY_BYTES)
    policy = inventory._decode(policy_data, MAX_POLICY_BYTES)
    policy_exit = code(doc["policy_exit"], 1)
    require(policy.get("tool") == "coverwhy-check" and policy.get("commit") == manifest["commit"]
            and policy.get("baseline_commit") == baseline
            and type(policy.get("exit_code")) is int and policy["exit_code"] == policy_exit
            and type(policy.get("flags")) is dict and set(policy["flags"]) == set(manifest["flags"]))
    trust = fields(policy.get("trust"), "policy_sha256 policy_commit tested_commit")
    require(trust["tested_commit"] == manifest["commit"] and trust["policy_sha256"] == policy_sha256(config_bytes))
    if trust["policy_commit"] is not None:
        inventory._hex(trust["policy_commit"], inventory._COMMIT)

    raw_rows: list[dict] = []
    for flag, declaration in manifest["flags"].items():
        cf = config["flags"][flag]
        pf = fields(policy["flags"][flag], "format reports carried historical_reference_only")
        require(type(cf) is dict and cf.get("format") == declaration["format"] == pf["format"]
                and type(cf.get("reports")) is list and all(type(p) is str for p in cf["reports"])
                and not cf.get("carryforward", False)
                and pf["carried"] is None and pf["historical_reference_only"] is None
                and type(pf["reports"]) is list)
        raw = declaration["reports"]
        require(Counter(cf["reports"]) == Counter(entry["path"] for entry in raw.values()))
        # expected_reports may be omitted for a list of exact paths.
        expected = cf.get("expected_reports", len(raw))
        require(type(expected) is int and expected == declaration["expected_reports"])
        wanted = Counter((Path(entry["path"]).name, entry["sha256"], entry["size"]) for entry in raw.values())
        actual: Counter = Counter()
        for row in pf["reports"]:
            fields(row, "file sha256 bytes")
            require(type(row["file"]) is str and type(row["bytes"]) is int)
            inventory._hex(row["sha256"], inventory._DIGEST)
            actual[(row["file"], row["sha256"], row["bytes"])] += 1
        require(actual == wanted)
        raw_rows.extend({"flag": flag, "id": ident, "sha256": entry["sha256"], "bytes": entry["size"],
                         "format": declaration["format"]} for ident, entry in raw.items())

    # The caller pins exactly the expected named raw head JUnit shard set.
    junit = doc["junit"]
    fields(junit, "expected reports")
    reports = junit["reports"]
    require(type(reports) is dict and 1 <= len(reports) <= MAX_JUNIT_FILES
            and type(junit["expected"]) is int and junit["expected"] == len(reports))
    junit_data = []
    junit_rows = []
    ids: set[str] = set()
    total = 0
    for ident, entry in sorted(reports.items()):
        inventory._token(ident)
        require(inventory._alias(ident) not in ids)
        ids.add(inventory._alias(ident))
        data = read(entry, MAX_JUNIT_BYTES)
        total += len(data)
        require(total <= MAX_JUNIT_TOTAL)
        junit_data.append(data)
        junit_rows.append({"id": ident, "sha256": entry["sha256"], "bytes": len(data)})

    identity = {key: manifest[key] for key in ("project", "repository", "branch", "commit", "run_id")}
    # Service shard field specifically represents the count of caller-required
    # coverage reports, not test identities or combined coverage+JUnit counts.
    evidence = service.build_evidence(
        policy_report=policy_data, policy_exit=policy_exit, mode="strict", junit_reports=junit_data,
        identity=identity, observed_at=doc["observed_at"],
        native={"status": "failed" if native_exit else "passed", "exit_code": native_exit},
        shards={"state": "complete", "expected": len(raw_rows), "received": len(raw_rows)})
    # This bridge is stricter than the generic store: incomplete JUnit is
    # not complete source evidence. Refuse even if the generic gate is green.
    require(evidence["tests"] is not None and evidence["tests"]["state"] == "observed")
    return {
        "schema": RESULT,
        "handoff_sha256": expected_sha,
        "inventory_sha256": report_inventory.receipt["inventory_sha256"],
        "provider": status["provider"], "native_exit_code": native_exit,
        "provider_effective_exit_code": status["effective_exit_code"], "policy_exit_code": policy_exit,
        "policy_config_sha256": doc["config"]["sha256"], "policy_report_sha256": doc["policy"]["sha256"],
        "provider_status_sha256": doc["status"]["sha256"], "baseline_commit": baseline,
        "declared_scope": manifest["scope"], "raw_coverage_reports": raw_rows, "raw_junit_reports": junit_rows,
        "service_evidence_sha256": service.evidence_digest(evidence), "service_gate": service.gate(evidence),
        "identity_authenticated": False, "report_provenance_verified": False,
        "hosted_provider_verified": False, "evidence": evidence,
    }


def main(argv: Optional[list[str]] = None) -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    parser.add_argument("handoff", help="saved exact pinned handoff JSON")
    parser.add_argument("--expect-sha256", required=True, action=inventory._Once, help="separately trusted expected handoff SHA-256")
    parser.add_argument("--root", required=True, type=Path, action=inventory._Once, help="private local spool with exact artifacts")
    parser.add_argument("--emit-evidence", action="store_true", help="emit unwrapped service evidence for local import")
    args = parser.parse_args(argv)
    try:
        result = build(read_selected_bytes(args.handoff, MAX_MANIFEST_BYTES), args.expect_sha256, args.root)
        return emit_stdout(service.canonical(result["evidence"] if args.emit_evidence else result).decode("ascii"))
    except (ValueError, RuntimeError, OSError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
        print(ERROR, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
