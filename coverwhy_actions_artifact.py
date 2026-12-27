"""Offline consistency review of saved GitHub Actions artifact and run receipts."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from coverwhy_evidence_io import (
    EvidenceArgumentParser,
    emit_stdout,
    read_selected_bytes,
)
from coverwhy_workspace.safeio import printable

SCHEMA = "coverwhy-actions-artifact-review-v1"
EXPECTATION = "coverwhy-actions-artifact-expectation-v1"
MAX_RECEIPT = 2 * 1024 * 1024
MAX_EXPECTATION = 64 * 1024
MAX_ARCHIVE = 64 * 1024 * 1024
MAX_ROWS = 1000
MAX_DEPTH = 32
MAX_NODES = 100_000
MAX_INT = 2**63 - 1
SHA256 = re.compile(r"[0-9a-fA-F]{64}\Z")
REVISION = re.compile(r"(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})\Z")
ERROR = "Select valid, bounded local artifact/run receipts and an independently reviewed expectation."
LIMITATIONS = [
    "Saved metadata consistency only; no receipt authenticity, artifact provenance, CI completion or merge safety established.",
    "Native artifact workflow_run metadata does not bind an artifact to a run attempt; a matching run receipt attempt is separate evidence.",
    "A saved listing's count and expired flag are historical observations, not live service availability or authenticated pagination.",
    "A local hash is compared only to a caller-supplied independent exact-file digest with explicit scope confirmation; never infer archive scope from a native digest.",
    "Selected files are read separately, not an atomic filesystem snapshot. No URLs, names, identifiers, paths, credentials, hashes or contents are emitted or followed.",
    "No extraction, project execution or network.",
]


class ReceiptError(ValueError):
    """Fixed local validation failure."""


def _depth(text: str) -> None:
    depth = count = 0
    quoted = escaped = False
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in "[{":
            depth += 1
            count += 1
            if depth > MAX_DEPTH:
                raise ReceiptError("JSON depth")
        elif char == ",":
            count += 1
        elif char in "]}":
            depth -= 1
            if depth < 0:
                raise ReceiptError("JSON structure")
        if count > MAX_NODES:
            raise ReceiptError("JSON structure limit")


def _integer(text: str) -> int:
    if len(text) > 20:
        raise ReceiptError("JSON number size")
    value = int(text)
    if not -MAX_INT <= value <= MAX_INT:
        raise ReceiptError("JSON number range")
    return value


def _unsupported_number(_: str) -> Any:
    # The supported native identity/size/count fields use integer JSON tokens.
    # No float/NaN coercion anywhere in this deliberately bounded receipt subset.
    raise ReceiptError("unsupported JSON number")


def _unique(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(items)
    if len(result) != len(items):
        raise ReceiptError("duplicate JSON member")
    return result


def _load(data: bytes, limit: int) -> dict[str, Any]:
    if not data or len(data) > limit:
        raise ReceiptError("JSON byte limit")
    text = data.decode("utf-8-sig")
    _depth(text)
    doc = json.loads(text, object_pairs_hook=_unique, parse_int=_integer,
                     parse_float=_unsupported_number, parse_constant=_unsupported_number)
    count = 0
    pending = [doc]
    while pending:
        item = pending.pop()
        count += 1
        if count > MAX_NODES:
            raise ReceiptError("JSON node limit")
        if isinstance(item, dict):
            if any(len(k) > 1024 or not printable(k) for k in item):
                raise ReceiptError("unsupported JSON member")
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, str) and (len(item) > 64 * 1024 or any(
                "\ud800" <= char <= "\udfff" for char in item)):
            raise ReceiptError("JSON string limit")
    if not isinstance(doc, dict):
        raise ReceiptError("expected JSON object")
    return doc


def _id(value: Any, *, optional: bool = False, zero: bool = False) -> int | None:
    if value is None and optional:
        return None
    if type(value) is not int or not (0 if zero else 1) <= value <= MAX_INT:
        raise ReceiptError("invalid integer field")
    return value


def _required_id(doc: dict[str, Any], key: str, *, zero: bool = False) -> int:
    value = _id(doc.get(key), zero=zero)
    assert value is not None
    return value


def _name(value: Any, *, optional: bool = False) -> str | None:
    if value is None and optional:
        return None
    if not isinstance(value, str) or not 0 < len(value) <= 512 or not printable(value):
        raise ReceiptError("invalid opaque name")
    return value


def _sha(value: Any, pattern: re.Pattern[str], *, optional: bool = False) -> str | None:
    if value is None and optional:
        return None
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ReceiptError("invalid digest or revision")
    return value.lower()


@dataclass(frozen=True)
class ExpectedDigest:
    sha256: str
    receipt_same_scope: bool


@dataclass(frozen=True)
class Expected:
    run_id: int
    artifact_id: int | None
    artifact_name: str | None
    head_sha: str | None
    repository_id: int | None
    run_attempt: int | None
    digest: ExpectedDigest | None


def parse_expectation(raw: bytes) -> Expected:
    doc = _load(raw, MAX_EXPECTATION)
    if doc.get("schema") != EXPECTATION or not set(doc) <= {
            "schema", "run_id", "artifact_id", "artifact_name", "head_sha",
            "repository_id", "run_attempt", "download_digest"}:
        raise ReceiptError("unsupported expectation schema")
    artifact_id = _id(doc.get("artifact_id"), optional=True)
    artifact_name = _name(doc.get("artifact_name"), optional=True)
    if artifact_id is None and artifact_name is None:
        raise ReceiptError("expected artifact selector required")
    digest = None
    if "download_digest" in doc:
        item = doc["download_digest"]
        if (not isinstance(item, dict) or set(item) != {"sha256", "scope", "receipt_same_scope"}
                or item["scope"] != "exact-downloaded-file-bytes"
                or type(item["receipt_same_scope"]) is not bool):
            raise ReceiptError("unsupported digest expectation scope")
        value = _sha(item["sha256"], SHA256)
        assert value is not None
        digest = ExpectedDigest(value, item["receipt_same_scope"])
    return Expected(_required_id(doc, "run_id"), artifact_id, artifact_name,
                    _sha(doc.get("head_sha"), REVISION, optional=True),
                    _id(doc.get("repository_id"), optional=True),
                    _id(doc.get("run_attempt"), optional=True), digest)


@dataclass(frozen=True)
class RunLink:
    run_id: int | None
    head_sha: str | None
    repository_id: int | None


@dataclass(frozen=True)
class Artifact:
    artifact_id: int
    name: str
    link: RunLink
    expired: bool | None
    size: int | None
    digest: str | None
    digest_kind: str


@dataclass(frozen=True)
class Listing:
    kind: str
    rows: tuple[Artifact, ...]
    count_matches_page: bool | None
    duplicate_ids: bool


@dataclass(frozen=True)
class Run:
    run_id: int
    head_sha: str | None
    repository_id: int | None
    attempt: int | None


def _link(raw: Any) -> RunLink:
    if raw is None:
        return RunLink(None, None, None)
    if not isinstance(raw, dict):
        raise ReceiptError("invalid native run linkage")
    # Only these documented artifact.workflow_run fields are meaningful.
    # Ignore other bounded JSON fields; an added run_attempt here is NOT a
    # documented binding and must never be interpreted by this analyzer.
    return RunLink(_id(raw.get("id"), optional=True),
                   _sha(raw.get("head_sha"), REVISION, optional=True),
                   _id(raw.get("repository_id"), optional=True))


def _artifact(raw: Any) -> Artifact:
    if not isinstance(raw, dict) or not set(raw) <= {
            "id", "node_id", "name", "size_in_bytes", "url", "archive_download_url",
            "expired", "created_at", "expires_at", "updated_at", "digest", "workflow_run"}:
        raise ReceiptError("unsupported native artifact shape")
    name = _name(raw.get("name"))
    assert name is not None
    expired = raw.get("expired")
    if expired is not None and type(expired) is not bool:
        raise ReceiptError("invalid recorded expiry")
    digest_raw = raw.get("digest")
    digest = None
    digest_kind = "not_recorded"
    if digest_raw is not None:
        if not isinstance(digest_raw, str) or not digest_raw or len(digest_raw) > 256:
            raise ReceiptError("invalid native digest field")
        if digest_raw.startswith("sha256:"):
            digest = _sha(digest_raw[len("sha256:"):], SHA256)
            digest_kind = "recorded_sha256"
        else:
            # The presence of another declared algorithm is evidence, not a
            # supported SHA-256 scope or an inferred match.
            digest_kind = "unsupported_digest"
    return Artifact(_required_id(raw, "id"), name, _link(raw.get("workflow_run")),
                    expired, _id(raw.get("size_in_bytes"), optional=True, zero=True),
                    digest, digest_kind)


def parse_listing(raw: bytes) -> Listing:
    doc = _load(raw, MAX_RECEIPT)
    if "artifacts" not in doc and "total_count" not in doc:
        return Listing("single_artifact_receipt", (_artifact(doc),), None, False)
    if set(doc) != {"artifacts", "total_count"} or not isinstance(doc["artifacts"], list):
        raise ReceiptError("unsupported native listing shape")
    count = _required_id(doc, "total_count", zero=True)
    if len(doc["artifacts"]) > MAX_ROWS or count < len(doc["artifacts"]):
        raise ReceiptError("listing count inconsistent")
    rows = tuple(_artifact(item) for item in doc["artifacts"])
    return Listing("artifact_list_receipt", rows, count == len(rows),
                   len({r.artifact_id for r in rows}) != len(rows))


def parse_run(raw: bytes) -> Run:
    doc = _load(raw, MAX_RECEIPT)
    # REST workflow-run objects contain many evolving ancillary fields (actor,
    # URLs, jobs, commit messages, referenced workflows). The fixed projection
    # below is the only interpreted surface; no field is followed or echoed.
    if (set(doc) & {"artifacts", "total_count", "archive_download_url",
                    "workflow_run", "expired", "digest", "size_in_bytes"}
            or not set(doc) & {"run_attempt", "run_number", "workflow_id"}):
        raise ReceiptError("unsupported native workflow run shape")
    attempt = _id(doc.get("run_attempt"), optional=True)
    if attempt is None and not set(doc) & {"run_number", "workflow_id"}:
        raise ReceiptError("missing native run marker")
    for key in ("run_number", "workflow_id"):
        if key in doc:
            _required_id(doc, key)
    repo = doc.get("repository")
    if repo is not None and not isinstance(repo, dict):
        raise ReceiptError("invalid repository metadata")
    return Run(_required_id(doc, "id"),
               _sha(doc.get("head_sha"), REVISION, optional=True),
               _id(repo.get("id"), optional=True) if repo is not None else None,
               attempt)


def _select(listing: Listing, expected: Expected) -> tuple[Artifact | None, str]:
    if listing.duplicate_ids:
        return None, "duplicate_artifact_ids"
    if expected.artifact_id is not None:
        rows = [r for r in listing.rows if r.artifact_id == expected.artifact_id]
    else:
        rows = [r for r in listing.rows if r.name == expected.artifact_name]
    if not rows:
        if listing.kind == "single_artifact_receipt":
            return None, "wrong_single_artifact_receipt"
        return None, ("not_observed_in_saved_list" if listing.count_matches_page
                      else "not_observed_in_saved_page")
    if len(rows) > 1:
        return None, "ambiguous_artifact_name"
    if expected.artifact_id is None and listing.count_matches_page is False:
        return None, "name_uniqueness_unverified_partial_page"
    return rows[0], "selected_by_id" if expected.artifact_id is not None else "selected_by_name_only"


def _match(expected: Any, observed: Any, *, no_expectation: str = "not_requested") -> str:
    if expected is None:
        return no_expectation
    if observed is None:
        return "not_recorded"
    return "matches" if expected == observed else "differs"


def _agree(first: Any, second: Any) -> str:
    if first is None or second is None:
        return "not_recorded"
    return "matches" if first == second else "differs"


def _size(value: int | None) -> int | str | None:
    # Do not round large JSON integers in JS readers.
    return str(value) if value is not None and value > 2**53 - 1 else value


def review(listing: Listing, expected: Expected, run: Run | None, *,
           archive: str | Path | None = None, confirm_digest: bool = False) -> tuple[dict[str, Any], int]:
    artifact, selector = _select(listing, expected)
    same_name_other_ids = (sum(row.name == expected.artifact_name and row.artifact_id != expected.artifact_id
                               for row in listing.rows)
                           if expected.artifact_name is not None and expected.artifact_id is not None else None)
    link = artifact.link if artifact is not None else RunLink(None, None, None)
    checks = {
        "artifact_id": _match(expected.artifact_id, artifact.artifact_id if artifact else None),
        "artifact_name": _match(expected.artifact_name, artifact.name if artifact else None),
        "artifact_run_id": _match(expected.run_id, link.run_id),
        "artifact_head_sha": _match(expected.head_sha, link.head_sha),
        "artifact_repository_id": _match(expected.repository_id, link.repository_id),
        "saved_run_id": _match(expected.run_id, run.run_id if run else None),
        "saved_run_head_sha": _match(expected.head_sha, run.head_sha if run else None),
        "saved_run_repository_id": _match(expected.repository_id, run.repository_id if run else None),
        "saved_run_attempt": _match(expected.run_attempt, run.attempt if run else None),
        "artifact_and_saved_run_id": _agree(link.run_id, run.run_id) if run else "not_supplied",
        "artifact_and_saved_run_head_sha": _agree(link.head_sha, run.head_sha) if run else "not_supplied",
        "artifact_and_saved_run_repository_id": _agree(link.repository_id, run.repository_id) if run else "not_supplied",
    }
    expiry = ("not_selected" if artifact is None else
              "receipt_reports_expired" if artifact.expired is True else
              "receipt_reports_not_expired" if artifact.expired is False else "not_recorded")
    digest_kind = artifact.digest_kind if artifact is not None else "not_selected"
    # Required independently expected identity comparisons must be recorded
    # and match. The artifact attempt is intentionally NEVER bound. Separate
    # attempt metadata may disagree, but agreement is not an artifact link.
    core = ("artifact_id", "artifact_name", "artifact_run_id",
            "artifact_head_sha", "artifact_repository_id")
    identity_ready = (artifact is not None and all(checks[key] in ("matches", "not_requested") for key in core)
                      and "differs" not in checks.values())
    digest_relation = "not_compared_unestablished_byte_scope"
    downloaded = "not_requested"
    downloaded_size: int | None = None
    rc = 0
    if archive is not None or expected.digest is not None:
        if expected.digest is None:
            downloaded = "independent_expected_digest_not_supplied"
        elif archive is None:
            downloaded = "downloaded_file_not_supplied"
        elif not confirm_digest:
            downloaded = "independent_exact_byte_scope_confirmation_required"
        elif not identity_ready:
            downloaded = "selected_artifact_identity_unresolved"
        else:
            # The independent expectation (not the saved native receipt's
            # digest or size) authorizes the exact-file byte comparison.
            try:
                content = read_selected_bytes(archive, MAX_ARCHIVE)
                downloaded_size = len(content)
                downloaded = ("matches_independent_expected_sha256"
                              if hmac.compare_digest(hashlib.sha256(content).hexdigest(), expected.digest.sha256)
                              else "differs_from_independent_expected_sha256")
            except (OSError, ValueError):
                downloaded = "selected_downloaded_file_unavailable"
                rc = 2
    if (artifact is not None and expected.digest is not None and confirm_digest
            and expected.digest.receipt_same_scope):
        if not identity_ready:
            digest_relation = "selected_artifact_identity_unresolved"
        elif artifact.digest is None:
            digest_relation = "native_sha256_not_recorded"
        else:
            digest_relation = ("matches_independent_expected_sha256"
                               if hmac.compare_digest(artifact.digest, expected.digest.sha256)
                               else "differs_from_independent_expected_sha256")
    known_problem = ("differs" in checks.values() or
                     selector in {"duplicate_artifact_ids", "wrong_single_artifact_receipt", "ambiguous_artifact_name"} or
                     expiry == "receipt_reports_expired" or
                     "differs_from_independent_expected_sha256" in (downloaded, digest_relation))
    # A matching artifact name alone, page count, saved run attempt, or
    # caller-supplied digest is not authenticated identity or run scope.
    missing = (artifact is None or expected.artifact_id is None or expected.head_sha is None
               or listing.count_matches_page is False or run is None
               or expected.run_attempt is not None or expiry != "receipt_reports_not_expired"
               or "not_recorded" in checks.values()
               or downloaded not in {"not_requested", "matches_independent_expected_sha256"}
               or digest_relation == "native_sha256_not_recorded")
    status = "review_needed" if known_problem else "inconclusive" if missing else "recorded_checks_match"
    return {
        "schema": SCHEMA, "status": status, "advisory_only": True,
        "receipt_kind": listing.kind, "saved_artifact_records": len(listing.rows),
        "recorded_total_matches_page_count": listing.count_matches_page,
        "artifact_selection": selector, "metadata_checks": checks,
        "saved_same_name_other_id_records": same_name_other_ids,
        "saved_run_receipt": "supplied" if run else "not_supplied",
        "artifact_attempt_binding": "not_established_by_native_receipt",
        "artifact_expiry": expiry, "live_availability": "unverified",
        "native_artifact_digest": digest_kind,
        "native_digest_relation_to_independent_expected_sha256": digest_relation,
        "caller_confirmed_independent_exact_file_digest": bool(expected.digest and confirm_digest),
        "caller_declared_native_digest_same_byte_scope": bool(
            expected.digest and confirm_digest and expected.digest.receipt_same_scope),
        "downloaded_file_sha256": downloaded,
        "receipt_reported_size_bytes": _size(artifact.size if artifact else None),
        "downloaded_file_bytes_checked": downloaded_size,
        "receipt_size_scope": "not_compared_to_downloaded_bytes",
        "receipt_authenticity": "unverified", "artifact_provenance": "unverified",
        "whole_run_completeness": "unverified", "limits": LIMITATIONS,
    }, rc


def _human(result: dict[str, Any]) -> str:
    lines = ["Saved Actions artifact review: " + result["status"].replace("_", " "),
             "Artifact selector: " + result["artifact_selection"].replace("_", " "),
             "Run attempt is not linked by the native artifact receipt.",
             "Saved expiry: " + result["artifact_expiry"].replace("_", " "),
             "Local file SHA-256: " + result["downloaded_file_sha256"].replace("_", " "),
             "Native receipt SHA-256: " +
             result["native_digest_relation_to_independent_expected_sha256"].replace("_", " ")]
    if result["saved_same_name_other_id_records"]:
        lines.append("  Other saved records with the expected name but a different ID: " +
                     str(result["saved_same_name_other_id_records"]))
    lines.extend("  " + key.replace("_", " ") + ": " + state.replace("_", " ")
                 for key, state in result["metadata_checks"].items() if state != "not_requested")
    lines.extend(("  Receipt authenticity, artifact provenance, current availability and run completeness are unverified.",
                  "This is advisory evidence, not a release/CI gate."))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = EvidenceArgumentParser(prog="python -m coverwhy_actions_artifact",
        description="Review explicit saved GitHub Actions artifact metadata and independently expected exact-file bytes offline.")
    parser.add_argument("artifacts", help="Saved Get artifact or List artifacts REST JSON")
    parser.add_argument("expectation", help="Private independently reviewed expectation JSON")
    parser.add_argument("--run", help="Explicit saved Get workflow run REST JSON")
    parser.add_argument("--archive", help="Explicit local downloaded file; not extracted")
    parser.add_argument("--confirm-independent-digest", action="store_true",
                        help="Confirm expected SHA-256 is independent and applies to the exact downloaded file bytes")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        expected = parse_expectation(read_selected_bytes(args.expectation, MAX_EXPECTATION))
        listing = parse_listing(read_selected_bytes(args.artifacts, MAX_RECEIPT))
        run = parse_run(read_selected_bytes(args.run, MAX_RECEIPT)) if args.run else None
        result, code = review(listing, expected, run, archive=args.archive,
                              confirm_digest=args.confirm_independent_digest)
        text = json.dumps(result, ensure_ascii=True, sort_keys=True, allow_nan=False) if args.json else _human(result)
    except (OSError, ValueError, KeyError, TypeError, OverflowError, MemoryError, RecursionError):
        try:
            sys.stderr.write(ERROR + "\n")
            sys.stderr.flush()
        except (OSError, ValueError, UnicodeError):
            pass
        return 2
    return code if emit_stdout(text) == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
